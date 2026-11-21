"""SolarSouk-STEG modular ML skill used by the agent/MCP layer."""
from datetime import datetime
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field

from agent.skills.base import BaseAgentSkill
from backend.tunisovereign_core.solar_forecasting import SolarLoadForecaster
from backend.tunisovereign_core.solar_ml import SolarAnomalyDetector
from backend.tunisovereign_core.solar_synthetic import generate_solar_dataset


class SolarReading(BaseModel):
    timestamp: datetime
    solar_generation_kwh: float = Field(ge=0)
    battery_soc_pct: float = Field(ge=0, le=100)
    pump_load_kw: float = Field(ge=0)
    irradiance_wm2: float = Field(ge=0, le=1400)
    grid_load_kw: float = Field(ge=0)
    feeder_load_pct: float = Field(ge=0)
    voltage_v: float = Field(gt=0)


class SolarMLInput(BaseModel):
    node_code: str
    readings: list[SolarReading] = Field(min_length=40)
    horizon_hours: int = Field(default=6, ge=1, le=48)


class SolarMLOutput(BaseModel):
    node_code: str
    is_anomaly: bool
    severity: Literal["NORMAL", "MEDIUM", "CRITICAL"]
    anomaly_score: float
    z_score: float
    anomaly_reasons: list[str]
    forecast: list[dict]


class SolarEnergyMLSkill(BaseAgentSkill):
    name = "solar_energy_ml"
    description = "Detects SolarSouk feeder/voltage anomalies and forecasts solar generation and irrigation pump load."
    input_model, output_model = SolarMLInput, SolarMLOutput

    def __init__(self, detector=None):
        self.detector = detector or SolarAnomalyDetector().fit(
            generate_solar_dataset(days=45, seed=42, n_events=0)
        )

    def execute(self, data: SolarMLInput) -> SolarMLOutput:
        frame = pd.DataFrame([reading.model_dump() for reading in data.readings]).sort_values("timestamp").reset_index(drop=True)
        scored = self.detector.score(frame)
        latest = scored.iloc[-1]
        forecaster = SolarLoadForecaster().fit(frame)
        forecast = forecaster.forecast(frame, horizon_hours=data.horizon_hours)
        reasons = []
        if bool(latest["critical_feeder_rule"]):
            reasons.append("FEEDER_OVER_92_PERCENT_DURING_LOW_IRRADIANCE_EVENING")
        if bool(latest["voltage_rule"]):
            reasons.append("VOLTAGE_OUTSIDE_220V_PLUS_MINUS_6_PERCENT")
        if bool(latest["if_flag"]):
            reasons.append("ISOLATION_FOREST_OUTLIER")
        if bool(latest["z_flag"]):
            reasons.append("ROLLING_Z_SCORE_DEVIATION")
        return SolarMLOutput(
            node_code=data.node_code,
            is_anomaly=bool(latest["is_anomaly"]),
            severity=str(latest["severity"]),
            anomaly_score=float(latest["if_score"]),
            z_score=float(latest["z_score"]),
            anomaly_reasons=reasons,
            forecast=forecast,
        )
