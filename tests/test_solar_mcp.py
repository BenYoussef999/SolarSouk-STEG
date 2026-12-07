"""The SolarGridMCP server speaks real MCP: tools and resource templates are discoverable and callable."""
import asyncio

import pytest

from mcp_server import solarsouk_mcp as srv

pytest.importorskip("mcp.server.fastmcp")


def test_server_exposes_expected_tools_and_resources():
    assert hasattr(srv.mcp, "list_tools"), "FastMCP shim in use - install 'mcp<2'"
    tools = {t.name for t in asyncio.run(srv.mcp.list_tools())}
    assert tools == {"analyze_solar_telemetry", "forecast_and_optimize_pumps", "optimize_pump_schedule"}
    templates = {t.uriTemplate for t in asyncio.run(srv.mcp.list_resource_templates())}
    assert "solar://governorate/{governorate}/net-metering-policy" in templates
    resources = {str(r.uri) for r in asyncio.run(srv.mcp.list_resources())}
    assert "solar://track07/operating-envelope" in resources


def test_operating_envelope_matches_the_spec_thresholds():
    env = srv.get_solar_operating_envelope()
    assert env["nominal_voltage_v"] == 220.0 and env["voltage_tolerance_pct"] == 6.0
    assert env["voltage_min_v"] == pytest.approx(206.8) and env["voltage_max_v"] == pytest.approx(233.2)
    assert env["critical_feeder_load_pct"] == 92.0


def test_policy_resource_normalizes_and_flags_defaults():
    assert srv.get_net_metering_policy("tozeur")["policy_source"] == "course-illustrative"
    assert srv.get_net_metering_policy("Atlantis")["policy_source"] == "default-illustrative"


def test_a_tool_can_be_called_through_the_mcp_protocol():
    sched = [{"timestamp": f"2026-06-01T{h:02d}:00:00", "generation_kwh": 5.0 if 10 <= h <= 15 else 0.1}
             for h in range(6, 22)]
    result = asyncio.run(srv.mcp.call_tool("optimize_pump_schedule", {"node_code": "TOZ-SOLAR-01", "forecasts": sched}))
    content = result[0] if isinstance(result, tuple) else result
    assert "schedule" in content[0].text
