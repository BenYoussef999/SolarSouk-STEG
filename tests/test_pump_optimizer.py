import pytest
from pydantic import ValidationError

from agent.skills.pump_optimizer import PumpPeakShavingOptimizerSkill
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset

skill = PumpPeakShavingOptimizerSkill()


def day_forecast(**kw):
    df = generate_solar_dataset(days=1, seed=3, inject_anomalies=False)
    return [{"timestamp": r.timestamp.isoformat(), "generation_kwh": float(r.generation_kwh),
             "pump_load_kw": float(r.pump_load_kw)} for r in df.itertuples()]


def test_schedules_the_sunniest_hours_and_covers_the_pump_with_solar():
    out = skill.run({"node_code": "N", "forecasts": day_forecast(), "required_pump_hours": 5})
    assert out["fully_scheduled"] and out["scheduled_pump_hours"] == 5.0
    hours = sorted(int(s["hour_start"][11:13]) for s in out["schedule"])
    assert all(10 <= h <= 14 for h in hours)           # solar peak, not shoulders
    assert out["recommended_pump_windows"] == ["10:00-15:00"]
    assert out["solar_coverage_pct"] == 100.0


def test_never_schedules_inside_the_evening_blackout_even_if_sunny():
    steps = day_forecast()
    for s in steps:                                       # make the evening the "best" solar hours
        if 17 <= int(s["timestamp"][11:13]) <= 22:
            s["generation_kwh"] = 99.0
    out = skill.run({"node_code": "N", "forecasts": steps, "required_pump_hours": 5})
    assert all(not (17 <= int(s["hour_start"][11:13]) <= 22) for s in out["schedule"])
    assert out["evening_blackout_respected"] is True


def test_reports_forecast_evening_pump_load_that_was_shifted():
    out = skill.run({"node_code": "N", "forecasts": day_forecast()})
    assert out["forecast_evening_pump_kwh_shifted"] > 0


def test_partial_schedule_when_few_solar_hours_exist():
    steps = [s for s in day_forecast() if 9 <= int(s["timestamp"][11:13]) < 11]   # only 2 sunny hours
    out = skill.run({"node_code": "N", "forecasts": steps, "required_pump_hours": 5})
    assert out["fully_scheduled"] is False and out["scheduled_pump_hours"] == pytest.approx(2.0, abs=0.01)
    assert "wait for the next solar window" in out["reason"]


def test_night_only_forecast_defers():
    steps = [{**s, "generation_kwh": 0.0} for s in day_forecast()]
    out = skill.run({"node_code": "N", "forecasts": steps})
    assert out["schedule"] == [] and out["recommended_pump_windows"] == [] and "defer" in out["reason"]


def test_utc_timestamps_are_converted_to_tunis_local_time():
    steps = [{"timestamp": f"2026-07-10T09:{m:02d}:00+00:00", "generation_kwh": 5.0, "pump_load_kw": 1.0}
             for m in range(0, 60, 10)]
    out = skill.run({"node_code": "N", "forecasts": steps, "required_pump_hours": 1})
    assert out["schedule"][0]["hour_start"].startswith("2026-07-10T10:")   # 09:00 UTC = 10:00 Tunis


def test_input_validation():
    with pytest.raises(ValidationError):
        skill.run({"node_code": "N", "forecasts": day_forecast()[:3]})
    with pytest.raises(ValidationError):
        skill.run({"node_code": "N", "forecasts": day_forecast(), "required_pump_hours": 0})
