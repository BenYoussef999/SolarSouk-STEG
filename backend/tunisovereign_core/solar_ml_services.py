"""Django ORM adapter for Track 07. Call after a telemetry batch is ingested."""
from datetime import timedelta
from django.utils import timezone
from agent.skills.solar_anomaly import SolarGridAnomalySkill
from agent.skills.solar_forecast import IrradianceAndLoadForecasterSkill


def analyze_solar_node(node, hours: int = 12, horizon_steps: int = 6):
    """Analyze recent SolarTelemetryReading rows and persist one SolarMLAnalysisEvent."""
    from backend.tunisovereign_core.models import SolarTelemetryReading, SolarMLAnalysisEvent
    since = timezone.now() - timedelta(hours=hours)
    qs = SolarTelemetryReading.objects.filter(node=node, timestamp__gte=since).order_by("timestamp")
    rows = list(qs.values("timestamp", "generation_kwh", "battery_soc_pct", "pump_load_kw",
                          "irradiance_wm2", "voltage_v", "feeder_load_pct"))
    if len(rows) < 20:
        return None
    anomaly_readings = [{**r, "timestamp": r["timestamp"].isoformat()} for r in rows]
    anomaly = SolarGridAnomalySkill().run({"node_code": node.node_code, "readings": anomaly_readings})
    forecast_readings = [{k: r[k] for k in ("timestamp", "generation_kwh", "battery_soc_pct",
                                               "pump_load_kw", "irradiance_wm2")} for r in rows]
    forecast = IrradianceAndLoadForecasterSkill().run({"node_code": node.node_code,
        "readings": [{**r, "timestamp": r["timestamp"].isoformat()} for r in forecast_readings],
        "horizon_steps": horizon_steps})
    return SolarMLAnalysisEvent.objects.create(
        node=node, is_anomaly=anomaly["is_anomaly"], severity=anomaly["severity"],
        anomaly_type=anomaly["anomaly_type"],
        isolation_forest_score=anomaly["isolation_forest_score"],
        rolling_z_score=anomaly["rolling_z_score"],
        voltage_out_of_range=anomaly["voltage_out_of_range"],
        evening_feeder_overload=anomaly["evening_feeder_overload"],
        forecast_json=forecast["forecasts"])
