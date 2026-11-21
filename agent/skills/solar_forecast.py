"""Skill 2: Forecast solar generation and irrigation-pump demand."""
from datetime import datetime
import pandas as pd
from pydantic import BaseModel, Field
from agent.skills.base import BaseAgentSkill
from backend.tunisovereign_core.solar_forecasting import SolarLoadForecaster
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset


class ForecastReading(BaseModel):
    timestamp: datetime
    generation_kwh: float = Field(ge=0)
    battery_soc_pct: float = Field(ge=0, le=100)
    pump_load_kw: float = Field(ge=0)
    irradiance_wm2: float = Field(ge=0)


class SolarForecastInput(BaseModel):
    node_code: str
    readings: list[ForecastReading] = Field(min_length=20)
    horizon_steps: int = Field(default=6, ge=1, le=144)


class SolarForecastOutput(BaseModel):
    node_code: str
    horizon_steps: int
    forecasts: list[dict]
    recommended_pump_windows: list[str]
    scheduling_reason: str


class IrradianceAndLoadForecasterSkill(BaseAgentSkill):
    name = "irradiance_and_load_forecaster"
    description = "Forecasts solar generation and pump load, then suggests shifting pumps toward the solar peak."
    input_model, output_model = SolarForecastInput, SolarForecastOutput

    def __init__(self, forecaster: SolarLoadForecaster | None = None):
        if forecaster is None:
            baseline = generate_solar_dataset(days=14, seed=42, inject_anomalies=False)
            forecaster = SolarLoadForecaster().fit(baseline)
        self.forecaster = forecaster

    def execute(self, data: SolarForecastInput) -> SolarForecastOutput:
        frame = pd.DataFrame([r.model_dump() for r in data.readings]).sort_values("timestamp")
        forecasts = self.forecaster.forecast(frame, horizon_steps=data.horizon_steps)
        # Scheduling recommendation is deterministic: use the Track 07 10:00-15:00 solar-peak window.
        windows = ["10:00-15:00"]
        reason = "Prefer pumping during the expected solar-generation peak to reduce evening feeder stress."
        return SolarForecastOutput(node_code=data.node_code, horizon_steps=data.horizon_steps,
                                   forecasts=forecasts, recommended_pump_windows=windows,
                                   scheduling_reason=reason)
