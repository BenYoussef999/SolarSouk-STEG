"""PumpPeakShavingOptimizerSkill (Track 07, skill 2 of 3).

Deterministic, explainable scheduler (no LLM): given a generation / pump-load forecast it picks the
sunniest hours for irrigation, never schedules pumps inside the evening blackout (low-irradiance
feeder peak), and reports how much of the pumping is covered by solar and how much forecast
evening pump load was shifted away."""
from datetime import datetime

import pandas as pd
from pydantic import BaseModel, Field

from agent.skills.base import BaseAgentSkill
from backend.tunisovereign_core.timeutil import to_local_naive

MIN_SOLAR_FRACTION = 0.2  # an hour must reach >=20% of the peak solar rate to count as "solar"


class ForecastStep(BaseModel):
    timestamp: datetime
    generation_kwh: float = Field(ge=0)
    pump_load_kw: float = Field(default=0.0, ge=0)


class PumpOptimizerInput(BaseModel):
    node_code: str
    forecasts: list[ForecastStep] = Field(min_length=6)
    step_minutes: int = Field(default=10, ge=1, le=60)
    required_pump_hours: float = Field(default=5.0, gt=0, le=24)
    pump_power_kw: float = Field(default=7.0, gt=0)
    evening_blackout_start_hour: int = Field(default=17, ge=0, le=23)
    evening_blackout_end_hour: int = Field(default=22, ge=0, le=23)  # inclusive, as in the detector


class ScheduledHour(BaseModel):
    hour_start: str
    pump_hours: float
    pump_kw: float
    expected_solar_kwh: float


class PumpOptimizerOutput(BaseModel):
    node_code: str
    fully_scheduled: bool
    scheduled_pump_hours: float
    recommended_pump_windows: list[str]
    schedule: list[ScheduledHour]
    solar_coverage_pct: float
    forecast_evening_pump_kwh_shifted: float
    evening_blackout_respected: bool
    reason: str


def _windows(hours: list[pd.Timestamp]) -> list[str]:
    """Merge consecutive hour starts into 'HH:00-HH:00' strings."""
    out, start, prev = [], None, None
    for h in sorted(hours):
        if start is None:
            start = prev = h
        elif h - prev == pd.Timedelta(hours=1):
            prev = h
        else:
            out.append(f"{start:%H}:00-{(prev + pd.Timedelta(hours=1)):%H}:00")
            start = prev = h
    if start is not None:
        out.append(f"{start:%H}:00-{(prev + pd.Timedelta(hours=1)):%H}:00")
    return out


class PumpPeakShavingOptimizerSkill(BaseAgentSkill):
    name = "pump_peak_shaving_optimizer"
    description = "Schedules irrigation pumps into the solar peak and out of the evening feeder peak."
    input_model, output_model = PumpOptimizerInput, PumpOptimizerOutput

    def execute(self, data: PumpOptimizerInput) -> PumpOptimizerOutput:
        df = pd.DataFrame([s.model_dump() for s in data.forecasts])
        df["ts"] = to_local_naive(df["timestamp"])
        df["hour"] = df["ts"].dt.floor("h")
        step_h = data.step_minutes / 60.0

        blackout = df["ts"].dt.hour.between(data.evening_blackout_start_hour, data.evening_blackout_end_hour)
        shifted_kwh = float((df.loc[blackout, "pump_load_kw"] * step_h).sum())

        buckets = df.groupby("hour").agg(solar_kwh=("generation_kwh", "sum"), steps=("generation_kwh", "size"))
        buckets["capacity_h"] = buckets["steps"] * step_h          # < 1 h for partial hours
        buckets["rate"] = buckets["solar_kwh"] / buckets["capacity_h"]
        buckets = buckets[~buckets.index.hour.to_series(index=buckets.index)
                          .between(data.evening_blackout_start_hour, data.evening_blackout_end_hour)]
        peak = float(buckets["rate"].max()) if len(buckets) else 0.0
        candidates = buckets[buckets["rate"] >= MIN_SOLAR_FRACTION * peak] if peak > 0 else buckets.iloc[0:0]
        candidates = candidates.sort_values(["rate"], ascending=False, kind="stable")

        remaining, schedule, chosen = data.required_pump_hours, [], []
        covered_kwh = pump_kwh = 0.0
        for hour, row in candidates.iterrows():
            if remaining <= 1e-9:
                break
            alloc = min(float(row["capacity_h"]), remaining)
            remaining -= alloc
            chosen.append(hour)
            solar_share = float(row["solar_kwh"]) * alloc / float(row["capacity_h"])
            need = alloc * data.pump_power_kw
            covered_kwh += min(need, solar_share)
            pump_kwh += need
            schedule.append(ScheduledHour(hour_start=hour.isoformat(), pump_hours=round(alloc, 3),
                                          pump_kw=data.pump_power_kw, expected_solar_kwh=round(solar_share, 3)))
        schedule.sort(key=lambda s: s.hour_start)
        scheduled = data.required_pump_hours - max(0.0, remaining)
        fully = remaining <= 1e-9

        if not schedule:
            reason = "No usable solar hour in the forecast horizon outside the evening blackout; defer to the next solar window."
        elif fully:
            reason = (f"Scheduled {scheduled:.1f} pump-hours in the sunniest hours, none inside the "
                      f"{data.evening_blackout_start_hour}:00-{data.evening_blackout_end_hour}:59 evening blackout.")
        else:
            reason = (f"Only {scheduled:.1f} of {data.required_pump_hours:.1f} required pump-hours fit in the "
                      "forecast horizon's solar hours; the rest must wait for the next solar window.")

        return PumpOptimizerOutput(
            node_code=data.node_code, fully_scheduled=fully, scheduled_pump_hours=round(scheduled, 3),
            recommended_pump_windows=_windows(chosen), schedule=schedule,
            solar_coverage_pct=round(100.0 * covered_kwh / pump_kwh, 1) if pump_kwh else 0.0,
            forecast_evening_pump_kwh_shifted=round(shifted_kwh, 3),
            evening_blackout_respected=True, reason=reason)
