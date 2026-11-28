import asyncio
import pytest
from backend.tunisovereign_core.solar_ml import SolarAnomalyDetector
from backend.tunisovereign_core.solar_ml_evaluation import SolarAnomalyEvaluation
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset
from backend.tunisovereign_core.solar_forecasting import SolarLoadForecaster
from agent.skills.solar_anomaly import SolarGridAnomalySkill
from agent.skills.solar_forecast import IrradianceAndLoadForecasterSkill


def _records(df, columns):
    out = df[columns].copy()
    out["timestamp"] = out["timestamp"].astype(str)
    return out.to_dict("records")


def test_solar_synthetic_data_is_reproducible_and_labelled():
    a = generate_solar_dataset(seed=3)
    b = generate_solar_dataset(seed=3)
    assert a.equals(b)
    assert a["label"].sum() > 0
    assert {"EVENING_FEEDER_OVERLOAD", "VOLTAGE_OUT_OF_RANGE", "PUMP_LOAD_SURGE"} <= set(a.event_type)


def test_detector_finds_track07_evening_overload_and_voltage_rule():
    train = generate_solar_dataset(seed=1, inject_anomalies=False)
    test = generate_solar_dataset(seed=2, inject_anomalies=True)
    detector = SolarAnomalyDetector().fit(train)
    scored = detector.score(test)
    overload = test.event_type == "EVENING_FEEDER_OVERLOAD"
    voltage = test.event_type == "VOLTAGE_OUT_OF_RANGE"
    assert scored.loc[overload, "evening_overload_rule_flag"].all()
    assert scored.loc[voltage, "voltage_rule_flag"].all()
    assert scored.loc[overload | voltage, "is_anomaly"].all()


def test_rolling_zscore_is_causal_and_available():
    df = generate_solar_dataset(seed=4, inject_anomalies=False)
    detector = SolarAnomalyDetector().fit(df)
    scored = detector.score(df)
    assert "generation_kwh_z_score" in scored
    assert scored.iloc[0]["z_score"] == 0.0


def test_anomaly_evaluation_returns_precision_recall_f1():
    metrics = SolarAnomalyEvaluation().run()
    assert 0 <= metrics["precision"] <= 1
    assert 0 <= metrics["recall"] <= 1
    assert 0 <= metrics["f1_score"] <= 1
    assert sum(metrics["confusion_matrix"].values()) == metrics["samples"]


def test_forecaster_trains_and_returns_requested_horizon():
    df = generate_solar_dataset(days=14, seed=5, inject_anomalies=False)
    model = SolarLoadForecaster().fit(df.iloc[:1500])
    forecast = model.forecast(df.iloc[1500 - 7:1500], horizon_steps=4)
    assert len(forecast) == 4
    assert all(x["generation_kwh"] >= 0 and x["pump_load_kw"] >= 0 for x in forecast)


def test_forecaster_temporal_evaluation_reports_mae_rmse_r2():
    df = generate_solar_dataset(days=14, seed=8, inject_anomalies=False)
    report = SolarLoadForecaster.evaluate_temporal_split(df)
    for target in ("generation_kwh", "pump_load_kw"):
        assert {"mae", "rmse", "r2"} <= set(report["metrics"][target])


def test_anomaly_skill_uses_ml_and_track07_rules():
    df = generate_solar_dataset(seed=11, inject_anomalies=False)
    # Create a final evening low-irradiance overload point.
    tail = df.iloc[-24:].copy().reset_index(drop=True)
    import pandas as pd
    tail["timestamp"] = pd.date_range("2026-07-14 15:10", periods=len(tail), freq="10min")
    tail.loc[tail.index[-1], ["feeder_load_pct", "irradiance_wm2"]] = [97.0, 40.0]
    skill = SolarGridAnomalySkill()
    readings = _records(tail, ["timestamp", "generation_kwh", "battery_soc_pct", "pump_load_kw",
                               "irradiance_wm2", "voltage_v", "feeder_load_pct"])
    result = skill.run({"node_code": "TOZ-ROOF-01", "readings": readings})
    assert result["is_anomaly"] and result["evening_feeder_overload"]


def test_forecast_skill_returns_pump_scheduling_recommendation():
    df = generate_solar_dataset(days=14, seed=12, inject_anomalies=False).tail(30)
    readings = _records(df, ["timestamp", "generation_kwh", "battery_soc_pct", "pump_load_kw", "irradiance_wm2"])
    result = IrradianceAndLoadForecasterSkill().run({"node_code": "TOZ-ROOF-01", "readings": readings,
                                                       "horizon_steps": 3})
    assert len(result["forecasts"]) == 3
    assert result["recommended_pump_windows"] == ["10:00-15:00"]


def test_solarsouk_fastmcp_exposes_three_tools_and_two_resources():
    pytest.importorskip("mcp.server.fastmcp")
    from mcp_server import solarsouk_mcp as server
    tools = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert tools == {"analyze_solar_telemetry", "forecast_and_optimize_pumps", "optimize_pump_schedule"}
    resources = asyncio.run(server.mcp.list_resources())
    assert {str(r.uri) for r in resources} == {"solar://track07/operating-envelope"}
    templates = asyncio.run(server.mcp.list_resource_templates())
    assert {t.uriTemplate for t in templates} == {"solar://governorate/{governorate}/net-metering-policy"}
    policy = server.get_net_metering_policy("tozeur")
    assert policy["governorate"] == "Tozeur" and policy["carbon_factor_kg_per_kwh"] > 0
    envelope = server.get_solar_operating_envelope()
    assert envelope["voltage_min_v"] == pytest.approx(206.8)
    assert envelope["voltage_max_v"] == pytest.approx(233.2)


def test_fastmcp_tool_call_runs_ml_skill():
    pytest.importorskip("mcp.server.fastmcp")
    from mcp_server import solarsouk_mcp as server
    df = generate_solar_dataset(days=14, seed=15, inject_anomalies=False).tail(30)
    readings = _records(df, ["timestamp", "generation_kwh", "battery_soc_pct", "pump_load_kw",
                             "irradiance_wm2", "voltage_v", "feeder_load_pct"])
    result = asyncio.run(server.mcp.call_tool("analyze_solar_telemetry",
                    {"node_code": "N1", "readings": readings}))
    assert result is not None
