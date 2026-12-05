"""Regression tests for the final-review fixes: config hardening, forecaster night behaviour,
pump-overload rule, multi-seed ML evaluation."""
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from agent.skills.pump_optimizer import PumpPeakShavingOptimizerSkill
from backend.tunisovereign_core.solar_forecasting import SolarLoadForecaster
from backend.tunisovereign_core.solar_ml import SolarAnomalyDetector
from backend.tunisovereign_core.solar_ml_evaluation import SolarAnomalyEvaluation
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset
from config.env_secrets import get_secret

ROOT = Path(__file__).resolve().parent.parent
GOOD_KEY = "k" * 40


# ------------------------------------------------------------------ settings / secrets
def _settings(**env):
    """Import config.settings in a clean subprocess with exactly the given environment."""
    base = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT)}
    code = "import config.settings as s; print(s.DEBUG, s.ALLOWED_HOSTS, len(s.SECRET_KEY))"
    return subprocess.run([sys.executable, "-c", code], env={**base, **env}, cwd=ROOT,
                          capture_output=True, text=True)


def test_settings_refuse_to_start_without_a_secret_when_not_debug():
    r = _settings()
    assert r.returncode != 0 and "DJANGO_SECRET_KEY is not set" in r.stderr


def test_settings_reject_a_short_secret():
    r = _settings(DJANGO_SECRET_KEY="short")
    assert r.returncode != 0 and "at least 32" in r.stderr


def test_settings_are_secure_by_default_with_a_real_key():
    r = _settings(DJANGO_SECRET_KEY=GOOD_KEY)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("False")   # DEBUG off by default
    assert "'*'" not in r.stdout           # no wildcard host


def test_debug_mode_gets_a_dev_key_that_is_long_enough_for_hs256():
    r = _settings(DJANGO_DEBUG="1")
    assert r.returncode == 0, r.stderr
    assert int(r.stdout.split()[-1]) >= 32


def test_get_secret_prefers_env_then_dev_default_only_in_debug(monkeypatch):
    monkeypatch.setenv("DJANGO_DEBUG", "0")
    monkeypatch.delenv("SOME_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="SOME_SECRET is not set"):
        get_secret("SOME_SECRET", "dev")
    monkeypatch.setenv("SOME_SECRET", "real")
    assert get_secret("SOME_SECRET", "dev") == "real"
    monkeypatch.delenv("SOME_SECRET")
    monkeypatch.setenv("DJANGO_DEBUG", "1")
    assert get_secret("SOME_SECRET", "dev") == "dev"


# ------------------------------------------------------------------ forecaster / scheduler
@pytest.fixture(scope="module")
def noon_forecast():
    df = generate_solar_dataset(days=14, seed=42, inject_anomalies=False)
    model = SolarLoadForecaster().fit(df)
    test = generate_solar_dataset(days=2, seed=21, inject_anomalies=False).iloc[145:217]  # ends 12:00
    out = pd.DataFrame(model.forecast(test, horizon_steps=96))  # 16 h ahead, crossing the night
    out["hour"] = pd.to_datetime(out["timestamp"]).dt.hour
    return out


def test_long_horizon_forecast_follows_the_day_night_cycle(noon_forecast):
    by_hour = noon_forecast.groupby("hour")["generation_kwh"].mean()
    assert by_hour.loc[12] > 5.0                       # still sunny just after noon
    night = by_hour.loc[[21, 22, 23, 0, 1, 2, 3]]
    assert (night < 1.0).all(), night.to_dict()         # was ~12 kWh all night before the fix


def test_pump_schedule_from_a_noon_forecast_is_daylight_only(noon_forecast):
    forecasts = [{"timestamp": r.timestamp, "generation_kwh": r.generation_kwh, "pump_load_kw": r.pump_load_kw}
                 for r in noon_forecast.itertuples()]
    out = PumpPeakShavingOptimizerSkill().run({"node_code": "N", "forecasts": forecasts})
    hours = [int(s["hour_start"][11:13]) for s in out["schedule"]]
    assert hours and all(7 <= h <= 17 for h in hours), hours


# ------------------------------------------------------------------ anomaly detection
def test_pump_overload_rule_flags_a_sustained_overdraw():
    train = generate_solar_dataset(seed=42, inject_anomalies=False)
    det = SolarAnomalyDetector().fit(train)
    df = generate_solar_dataset(seed=3, inject_anomalies=False).iloc[400:520].copy().reset_index(drop=True)
    df.loc[100:104, "pump_load_kw"] = 13.0
    scored = det.score(df)
    assert scored.loc[100:104, "pump_overload_rule_flag"].all()
    assert scored.loc[100:104, "is_anomaly"].all()
    assert not scored.loc[:90, "pump_overload_rule_flag"].any()


def test_multi_seed_evaluation_is_reported_and_not_a_lucky_seed():
    report = SolarAnomalyEvaluation().run_multi_seed()
    assert len(report["test_seeds"]) >= 5
    assert report["precision"]["mean"] >= 0.80
    assert report["recall"]["mean"] >= 0.90
    assert report["f1_score"]["mean"] >= 0.85
