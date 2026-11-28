"""Short-horizon solar generation and pump-load forecasting with Random Forest."""
from __future__ import annotations
import numpy as np
import pandas as pd

from backend.tunisovereign_core.timeutil import to_local_naive
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

TARGETS = ("generation_kwh", "pump_load_kw")


class SolarLoadForecaster:
    """One-step recursive baseline; future irradiance/battery are persistence estimates."""
    def __init__(self, n_estimators: int = 180, random_state: int = 42, lag_steps: int = 6):
        self.n_estimators, self.random_state, self.lag_steps = n_estimators, random_state, lag_steps
        self.models = {}
        self.fitted = False
        self.feature_columns = []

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
        result = []
        for _ in range(horizon_steps):
            future_ts = data["timestamp"].iloc[-1] + pd.Timedelta(minutes=step_minutes)
            hour = future_ts.hour + future_ts.minute / 60.0
            row = {
                "timestamp": future_ts,
                # Persistence is an explicit baseline for exogenous values not forecast here.
                "irradiance_wm2": float(data["irradiance_wm2"].iloc[-1]),
                "battery_soc_pct": float(data["battery_soc_pct"].iloc[-1]),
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
