"""Short-horizon solar generation and pump-load forecasting with Random Forest."""
from __future__ import annotations
import numpy as np
import pandas as pd

from backend.tunisovereign_core.timeutil import to_local_naive
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

TARGETS = ("generation_kwh", "pump_load_kw")


EXOGENOUS = ("irradiance_wm2", "battery_soc_pct")
PERSISTENCE_TAU_STEPS = 9.0   # persistence weight exp(-k/9): ~0.9 one step ahead, ~0.05 after 4.5 h
CLEARNESS_WINDOW = 6          # recent steps used to estimate how clear today is vs. the climatology
CLEARNESS_MAX = 1.2


def _slot(ts: pd.Series) -> pd.Series:
    """10-minute slot of the local day (0..143)."""
    return ts.dt.hour * 6 + ts.dt.minute // 10


class SolarLoadForecaster:
    """Recursive Random Forest forecaster.

    Future irradiance / battery are NOT known, so they are estimated as a blend: persistence of the
    last observation for the next few steps (very accurate short-term), fading into the hour-of-day
    climatology learned at fit() time for long horizons. Without that, a 16 h forecast issued at noon
    assumed noon-level sun all night."""
    def __init__(self, n_estimators: int = 180, random_state: int = 42, lag_steps: int = 6):
        self.n_estimators, self.random_state, self.lag_steps = n_estimators, random_state, lag_steps
        self.models = {}
        self.fitted = False
        self.feature_columns = []
        self.climatology = {}

    def _features(self, df: pd.DataFrame) -> pd.DataFrame:
        missing = set(TARGETS + ("irradiance_wm2", "battery_soc_pct")) - set(df.columns)
        if missing:
            raise ValueError(f"Missing forecasting columns: {sorted(missing)}")
        data = df.copy()
        if "timestamp" in data:
            ts = to_local_naive(data["timestamp"])
        else:
            ts = pd.date_range("2026-01-01", periods=len(data), freq="10min")
        hour = ts.dt.hour + ts.dt.minute / 60.0
        data["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
        data["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
        data["day_sin"] = np.sin(2 * np.pi * ts.dt.day_of_year / 365.25)
        data["day_cos"] = np.cos(2 * np.pi * ts.dt.day_of_year / 365.25)
        for target in TARGETS:
            for lag in (1, 2, 3, self.lag_steps):
                data[f"{target}_lag_{lag}"] = data[target].shift(lag)
        return data

    def _training_frame(self, df: pd.DataFrame):
        f = self._features(df)
        cols = ["irradiance_wm2", "battery_soc_pct", "hour_sin", "hour_cos", "day_sin", "day_cos"]
        cols += [f"{target}_lag_{lag}" for target in TARGETS for lag in (1, 2, 3, self.lag_steps)]
        f = f.dropna(subset=cols + list(TARGETS))
        return f, cols

    def fit(self, df: pd.DataFrame) -> "SolarLoadForecaster":
        f, cols = self._training_frame(df)
        if len(f) < 50:
            raise ValueError("At least 50 usable time steps are required to train the forecaster")
        self.feature_columns = cols
        ts = to_local_naive(df["timestamp"]) if "timestamp" in df else pd.Series(
            pd.date_range("2026-01-01", periods=len(df), freq="10min"))
        slots = _slot(ts).to_numpy()
        self.climatology = {
            col: pd.Series(df[col].to_numpy(), index=slots).groupby(level=0).mean() for col in EXOGENOUS}
        for target in TARGETS:
            self.models[target] = RandomForestRegressor(
                n_estimators=self.n_estimators, min_samples_leaf=2,
                random_state=self.random_state, n_jobs=-1)
            self.models[target].fit(f[cols], f[target])
        self.fitted = True
        return self

    def forecast(self, history: pd.DataFrame, horizon_steps: int = 6, step_minutes: int = 10) -> list[dict]:
        if not self.fitted:
            raise RuntimeError("Call fit() before forecast()")
        if horizon_steps < 1 or horizon_steps > 144:
            raise ValueError("horizon_steps must be between 1 and 144")
        data = history.copy()
        if len(data) < self.lag_steps + 1:
            raise ValueError(f"At least {self.lag_steps + 1} historical rows are required")
        data["timestamp"] = to_local_naive(data["timestamp"])  # forecast timestamps are Tunis local time
        # How clear is today relative to the usual day? (scales the irradiance climatology.)
        recent = data.tail(CLEARNESS_WINDOW)
        recent_slots = _slot(recent["timestamp"]).to_numpy()
        clim_recent = self.climatology["irradiance_wm2"].reindex(recent_slots).to_numpy()
        usable = clim_recent > 100.0
        clearness = (float(np.clip(recent["irradiance_wm2"].to_numpy()[usable].mean() / clim_recent[usable].mean(),
                                   0.0, CLEARNESS_MAX)) if usable.any() else 1.0)
        last = {c: float(data[c].iloc[-1]) for c in EXOGENOUS}
        last_slot = int(recent_slots[-1])
        batt_offset = last["battery_soc_pct"] - float(self.climatology["battery_soc_pct"].get(last_slot, last["battery_soc_pct"]))
        result = []
        for k in range(1, horizon_steps + 1):
            future_ts = data["timestamp"].iloc[-1] + pd.Timedelta(minutes=step_minutes)
            hour = future_ts.hour + future_ts.minute / 60.0
            slot = future_ts.hour * 6 + future_ts.minute // 10
            w = float(np.exp(-k / PERSISTENCE_TAU_STEPS))  # persistence weight, fades with the horizon
            clim_irr = float(self.climatology["irradiance_wm2"].get(slot, last["irradiance_wm2"])) * clearness
            clim_bat = float(self.climatology["battery_soc_pct"].get(slot, last["battery_soc_pct"])) + batt_offset * w
            row = {
                "timestamp": future_ts,
                "irradiance_wm2": max(0.0, w * last["irradiance_wm2"] + (1 - w) * clim_irr),
                "battery_soc_pct": float(np.clip(w * last["battery_soc_pct"] + (1 - w) * clim_bat, 0.0, 100.0)),
                "hour_sin": float(np.sin(2 * np.pi * hour / 24.0)),
                "hour_cos": float(np.cos(2 * np.pi * hour / 24.0)),
                "day_sin": float(np.sin(2 * np.pi * future_ts.day_of_year / 365.25)),
                "day_cos": float(np.cos(2 * np.pi * future_ts.day_of_year / 365.25)),
            }
            for target in TARGETS:
                for lag in (1, 2, 3, self.lag_steps):
                    row[f"{target}_lag_{lag}"] = float(data[target].iloc[-lag])
            x = pd.DataFrame([row])[self.feature_columns]
            pred = {target: max(0.0, float(self.models[target].predict(x)[0])) for target in TARGETS}
            result.append({"timestamp": future_ts.isoformat(), **pred})
            data = pd.concat([data, pd.DataFrame([{
                "timestamp": future_ts,
                "irradiance_wm2": row["irradiance_wm2"],
                "battery_soc_pct": row["battery_soc_pct"], **pred,
            }])], ignore_index=True)
        return result

    @classmethod
    def evaluate_temporal_split(cls, df: pd.DataFrame, test_fraction: float = 0.2) -> dict:
        if not 0.1 <= test_fraction <= 0.5:
            raise ValueError("test_fraction must be between 0.1 and 0.5")
        split = int(len(df) * (1 - test_fraction))
        train, test = df.iloc[:split].copy(), df.iloc[split:].copy()
        model = cls().fit(train)
        # One-step-ahead rolling evaluation; each prediction uses only observations before its target.
        predictions = {target: [] for target in TARGETS}
        actuals = {target: [] for target in TARGETS}
        for idx in range(split + model.lag_steps, len(df)):
            hist = df.iloc[:idx].tail(model.lag_steps + 1)
            pred = model.forecast(hist, horizon_steps=1)[0]
            for target in TARGETS:
                predictions[target].append(pred[target])
                actuals[target].append(float(df.iloc[idx][target]))
        metrics = {}
        for target in TARGETS:
            y, p = np.asarray(actuals[target]), np.asarray(predictions[target])
            metrics[target] = {"mae": round(float(mean_absolute_error(y, p)), 4),
                               "rmse": round(float(np.sqrt(mean_squared_error(y, p))), 4),
                               "r2": round(float(r2_score(y, p)), 4) if len(y) > 1 else None,
                               "evaluated_samples": int(len(y))}
        return {"split_index": split, "train_samples": len(train), "test_samples": len(test),
                "evaluation": "chronological one-step-ahead rolling holdout", "metrics": metrics}
