from __future__ import annotations
import numpy as np
import pandas as pd

from backend.tunisovereign_core.timeutil import to_local_naive
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATURES = ["generation_kwh", "battery_soc_pct", "pump_load_kw", "irradiance_wm2", "voltage_v", "feeder_load_pct"]
VOLTAGE_MIN = 220.0 * 0.94
VOLTAGE_MAX = 220.0 * 1.06
# Pump overload rule: sustained draw above 125 % of the rated pump power is a physical fault
# (blocked impeller, short, runaway load) regardless of what the statistics say.
PUMP_RATED_KW = 7.0
PUMP_OVERLOAD_FACTOR = 1.25


class SolarAnomalyDetector:
    def __init__(self, contamination: float = 0.01, random_state: int = 42,
                 z_window: int = 36, z_threshold: float = 3.5, z_min_periods: int = 12,
                 low_irradiance_wm2: float = 150.0):
        if not 0 < contamination <= 0.5:
            raise ValueError("contamination must be in (0, 0.5]")
        if z_window < 2 or z_min_periods < 2 or z_min_periods > z_window:
            raise ValueError("Invalid rolling window configuration")
        self.contamination = contamination
        self.random_state = random_state
        self.z_window = z_window
        self.z_threshold = z_threshold
        self.z_min_periods = z_min_periods
        self.low_irradiance_wm2 = low_irradiance_wm2
        self.model = make_pipeline(StandardScaler(), IsolationForest(
            n_estimators=250, contamination=contamination, random_state=random_state))
        self.fitted = False

    @staticmethod
    def _validate(df: pd.DataFrame) -> pd.DataFrame:
        missing = set(FEATURES) - set(df.columns)
        if missing:
            raise ValueError(f"Missing solar telemetry columns: {sorted(missing)}")
        out = df.copy()
        for col in FEATURES:
            out[col] = pd.to_numeric(out[col], errors="coerce")
        if out[FEATURES].isna().any().any() or not np.isfinite(out[FEATURES].to_numpy()).all():
            raise ValueError("Solar telemetry contains missing or non-finite feature values")
        if "timestamp" in out:
            out = out.sort_values("timestamp", kind="stable")
        return out.reset_index(drop=True)

    def fit(self, normal_df: pd.DataFrame) -> "SolarAnomalyDetector":
        data = self._validate(normal_df)
        if len(data) < 20:
            raise ValueError("At least 20 telemetry rows are required to train Isolation Forest")
        # Train only on rows labelled normal when labels are provided.
        if "label" in data and (data["label"] == 0).sum() >= 20:
            data = data.loc[data["label"] == 0]
        self.model.fit(data[FEATURES])
        self.fitted = True
        return self

    def score(self, df: pd.DataFrame) -> pd.DataFrame:
        if not self.fitted:
            raise RuntimeError("Call fit() before score()")
        out = self._validate(df)
        out["if_score"] = -self.model.decision_function(out[FEATURES])  # larger = more unusual
        out["if_flag"] = self.model.predict(out[FEATURES]) == -1

        # shift(1) ensures the current reading is not included in its own baseline.
        z_flags = []
        for col in FEATURES:
            baseline = out[col].shift(1).rolling(self.z_window, min_periods=self.z_min_periods)
            mean = baseline.mean()
            std = baseline.std(ddof=0).replace(0, np.nan)
            z = ((out[col] - mean) / std).replace([np.inf, -np.inf], np.nan).fillna(0.0)
            out[f"{col}_z_score"] = z
            z_flags.append(z.abs() > self.z_threshold)
        out["z_score"] = out[[f"{c}_z_score" for c in FEATURES]].abs().max(axis=1)
        out["z_flag"] = np.logical_or.reduce([s.to_numpy() for s in z_flags])

        hour = to_local_naive(out["timestamp"]).dt.hour if "timestamp" in out else pd.Series(np.zeros(len(out)))
        evening = (hour >= 17) & (hour <= 22)
        voltage_bad = (out["voltage_v"] < VOLTAGE_MIN) | (out["voltage_v"] > VOLTAGE_MAX)
        evening_overload = (out["feeder_load_pct"] > 92.0) & (out["irradiance_wm2"] < self.low_irradiance_wm2) & evening
        pump_overload = out["pump_load_kw"] > PUMP_RATED_KW * PUMP_OVERLOAD_FACTOR
        out["voltage_rule_flag"] = voltage_bad
        out["pump_overload_rule_flag"] = pump_overload
        out["evening_overload_rule_flag"] = evening_overload
        out["rule_flag"] = voltage_bad | evening_overload | pump_overload
        # Avoid noisy OR fusion: accept a physical Track 07 rule immediately, or require
        # agreement between both statistical detectors for an otherwise unexplained point.
        out["is_anomaly"] = out["rule_flag"] | (out["if_flag"] & out["z_flag"])
        out["severity"] = np.select(
            [evening_overload, voltage_bad, out["rule_flag"] | out["if_flag"], out["z_flag"]],
            ["CRITICAL", "CRITICAL", "MEDIUM", "LOW"], default="NONE")
        return out
