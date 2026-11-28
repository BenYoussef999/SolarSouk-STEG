"""Track 07 FastMCP server: SolarGridMCP with two ML-backed tools.

Run from repository root: python -m mcp_server.solarsouk_mcp
Inspect: npx @modelcontextprotocol/inspector python -m mcp_server.solarsouk_mcp
Requires mcp>=1.9,<2 (official SDK; no fake server fallback).
"""
from mcp.server.fastmcp import FastMCP
from agent.skills.solar_anomaly import SolarGridAnomalySkill
from agent.skills.solar_forecast import IrradianceAndLoadForecasterSkill

mcp = FastMCP("SolarGridMCP")
_anomaly_skill = SolarGridAnomalySkill()
_forecast_skill = IrradianceAndLoadForecasterSkill()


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
    }


@mcp.tool()
def analyze_solar_telemetry(node_code: str, readings: list[dict]) -> dict:
    """Run Isolation Forest + rolling Z-score and Track 07 voltage/feeder rules."""
    return _anomaly_skill.run({"node_code": node_code, "readings": readings})


@mcp.tool()
def forecast_and_optimize_pumps(node_code: str, readings: list[dict], horizon_steps: int = 6) -> dict:
    """Forecast generation/pump demand and recommend a solar-aligned pump window."""
    return _forecast_skill.run({"node_code": node_code, "readings": readings,
                                "horizon_steps": horizon_steps})


if __name__ == "__main__":
    mcp.run(transport="stdio")
