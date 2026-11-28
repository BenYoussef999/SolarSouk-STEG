"""Track 07 FastMCP server: SolarGridMCP.

Resources
  solar://track07/operating-envelope                          voltage band, feeder limit, solar-peak window
  solar://governorate/{governorate}/net-metering-policy       tariff + carbon factor used for settlement
Tools
  analyze_solar_telemetry         Isolation Forest + rolling z-score + Track 07 voltage / feeder rules
  forecast_and_optimize_pumps     Random Forest generation / pump-load forecast
  optimize_pump_schedule          deterministic peak-shaving schedule (PumpPeakShavingOptimizerSkill)

Run from repository root: python -m mcp_server.solarsouk_mcp
Requires mcp>=1.9,<2 (official SDK; no fake server fallback).
"""
from mcp.server.fastmcp import FastMCP

from agent.skills.solar_registry import get_anomaly_skill, get_forecast_skill

mcp = FastMCP("SolarGridMCP")

# ILLUSTRATIVE course parameters, NOT official STEG/ANME figures: replace them with the real
# tariff / grid emission factor before presenting numbers as facts.
NET_METERING_POLICY = {
    "Tozeur": {"tariff_tnd_per_kwh": 0.25, "carbon_factor_kg_per_kwh": 0.5},
    "Kebili": {"tariff_tnd_per_kwh": 0.25, "carbon_factor_kg_per_kwh": 0.5},
    "Tataouine": {"tariff_tnd_per_kwh": 0.25, "carbon_factor_kg_per_kwh": 0.5},
    "Sfax": {"tariff_tnd_per_kwh": 0.25, "carbon_factor_kg_per_kwh": 0.5},
}
DEFAULT_POLICY = {"tariff_tnd_per_kwh": 0.25, "carbon_factor_kg_per_kwh": 0.5}


def _normalize(governorate: str) -> str:
    return governorate.strip().title().replace(" ", "_")


@mcp.resource("solar://track07/operating-envelope")
def get_solar_operating_envelope() -> dict:
    """Track 07 reference operating limits from the project specification."""
    return {
        "nominal_voltage_v": 220.0,
        "voltage_tolerance_pct": 6.0,
        "voltage_min_v": 206.8,
        "voltage_max_v": 233.2,
        "critical_feeder_load_pct": 92.0,
        "critical_context": "evening peak with low irradiance",
        "normal_pump_solar_peak_window": "10:00-15:00",
        "evening_blackout_hours_local": "17:00-22:59",
    }


@mcp.resource("solar://governorate/{governorate}/net-metering-policy")
def get_net_metering_policy(governorate: str) -> dict:
    """Net-metering tariff and carbon factor used to value a verified green-kWh settlement."""
    gov = _normalize(governorate)
    policy = NET_METERING_POLICY.get(gov)
    return {"governorate": gov, **(policy or DEFAULT_POLICY),
            "policy_source": "course-illustrative" if policy else "default-illustrative"}


@mcp.tool()
def analyze_solar_telemetry(node_code: str, readings: list[dict]) -> dict:
    """Run Isolation Forest + rolling Z-score and Track 07 voltage/feeder rules."""
    return get_anomaly_skill().run({"node_code": node_code, "readings": readings})


@mcp.tool()
def forecast_and_optimize_pumps(node_code: str, readings: list[dict], horizon_steps: int = 6) -> dict:
    """Forecast generation/pump demand and recommend a solar-aligned pump window."""
    return get_forecast_skill().run({"node_code": node_code, "readings": readings,
                                     "horizon_steps": horizon_steps})


@mcp.tool()
def optimize_pump_schedule(node_code: str, forecasts: list[dict], required_pump_hours: float = 5.0,
                           pump_power_kw: float = 7.0, step_minutes: int = 10) -> dict:
    """Pick the sunniest pump hours from a forecast; never schedule inside the evening blackout."""
    from agent.skills.pump_optimizer import PumpPeakShavingOptimizerSkill
    return PumpPeakShavingOptimizerSkill().run({
        "node_code": node_code, "forecasts": forecasts, "required_pump_hours": required_pump_hours,
        "pump_power_kw": pump_power_kw, "step_minutes": step_minutes})


if __name__ == "__main__":
    mcp.run(transport="stdio")
