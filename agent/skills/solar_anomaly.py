"""Skill 1: Solar anomaly detection using Isolation Forest and rolling Z-score."""
from datetime import datetime
from typing import Literal
import pandas as pd
from pydantic import BaseModel, Field
from agent.skills.base import BaseAgentSkill
from backend.tunisovereign_core.solar_ml import SolarAnomalyDetector
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset


class SolarReading(BaseModel):
    timestamp: datetime
    generation_kwh: float = Field(ge=0)
    battery_soc_pct: float = Field(ge=0, le=100)
    pump_load_kw: float = Field(ge=0)
    irradiance_wm2: float = Field(ge=0)
    voltage_v: float = Field(gt=0)
    feeder_load_pct: float = Field(ge=0, le=150)


class SolarAnomalyInput(BaseModel):
    node_code: str
    readings: list[SolarReading] = Field(min_length=20)


class SolarAnomalyOutput(BaseModel):
    node_code: str
    is_anomaly: bool
    severity: Literal["NONE", "LOW", "MEDIUM", "CRITICAL"]
    anomaly_type: str
    isolation_forest_score: float
    rolling_z_score: float
    voltage_out_of_range: bool
    evening_feeder_overload: bool


class SolarGridAnomalySkill(BaseAgentSkill):
    name = "solar_grid_anomaly_detection"
    description = "Detects abnormal solar generation, battery, pump, irradiance, voltage and feeder telemetry."
    input_model, output_model = SolarAnomalyInput, SolarAnomalyOutput

    def __init__(self, detector: SolarAnomalyDetector | None = None):
        if detector is None:
            baseline = generate_solar_dataset(days=14, seed=42, inject_anomalies=False)
            detector = SolarAnomalyDetector().fit(baseline)
        self.detector = detector

    def execute(self, data: SolarAnomalyInput) -> SolarAnomalyOutput:
        frame = pd.DataFrame([r.model_dump() for r in data.readings]).sort_values("timestamp")
        scored = self.detector.score(frame)
        last = scored.iloc[-1]
        severity = str(last["severity"])
        flags = []
        if bool(last["evening_overload_rule_flag"]): flags.append("EVENING_FEEDER_OVERLOAD")
        if bool(last["voltage_rule_flag"]): flags.append("VOLTAGE_OUT_OF_RANGE")
        if bool(last["pump_overload_rule_flag"]): flags.append("PUMP_OVERLOAD")
        if bool(last["if_flag"]): flags.append("ISOLATION_FOREST_OUTLIER")
        if bool(last["z_flag"]): flags.append("ROLLING_Z_SCORE_DEVIATION")
        return SolarAnomalyOutput(
            node_code=data.node_code, is_anomaly=bool(last["is_anomaly"]), severity=severity,
            anomaly_type="+".join(flags) if flags else "NORMAL",
            isolation_forest_score=float(last["if_score"]), rolling_z_score=float(last["z_score"]),
            voltage_out_of_range=bool(last["voltage_rule_flag"]),
            evening_feeder_overload=bool(last["evening_overload_rule_flag"]),
        )
