"""Django ORM adapter for Track 07. Call after a telemetry batch is ingested.

All windows are measured back from the node's LATEST reading (not from the wall clock), so the
analysis also works for replayed / delayed data and for the simulator."""
from datetime import timedelta

import pandas as pd
from django.db.models import Max

from agent.skills.solar_registry import get_anomaly_skill, get_forecast_skill

READING_FIELDS = ("timestamp", "generation_kwh", "battery_soc_pct", "pump_load_kw",
                  "irradiance_wm2", "voltage_v", "feeder_load_pct")
SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "CRITICAL": 3}
MIN_ROWS = 20


def recent_solar_rows(node, hours: int = 12) -> list[dict]:
    """Rows of the `hours` before (and including) the node's latest reading, oldest first."""
    from backend.tunisovereign_core.models import SolarTelemetryReading
    qs = SolarTelemetryReading.objects.filter(node=node)
    latest = qs.aggregate(m=Max("timestamp"))["m"]
    if latest is None:
        return []
    return list(qs.filter(timestamp__gte=latest - timedelta(hours=hours))
                .order_by("timestamp").values(*READING_FIELDS))


def _iso(rows: list[dict]) -> list[dict]:
    return [{**r, "timestamp": r["timestamp"].isoformat()} for r in rows]


def analyze_solar_node(node, hours: int = 12, horizon_steps: int = 6):
    """Analyze the latest reading + forecast, and persist one SolarMLAnalysisEvent."""
    from backend.tunisovereign_core.models import SolarMLAnalysisEvent
    rows = recent_solar_rows(node, hours)
    if len(rows) < MIN_ROWS:
        return None
    readings = _iso(rows)
    anomaly = get_anomaly_skill().run({"node_code": node.node_code, "readings": readings})
    forecast = get_forecast_skill().run({
        "node_code": node.node_code, "horizon_steps": horizon_steps,
        "readings": [{k: r[k] for k in ("timestamp", "generation_kwh", "battery_soc_pct",
                                         "pump_load_kw", "irradiance_wm2")} for r in readings]})
    return SolarMLAnalysisEvent.objects.create(
        node=node, is_anomaly=anomaly["is_anomaly"], severity=anomaly["severity"],
        anomaly_type=anomaly["anomaly_type"],
        isolation_forest_score=anomaly["isolation_forest_score"],
        rolling_z_score=anomaly["rolling_z_score"],
        voltage_out_of_range=anomaly["voltage_out_of_range"],
        evening_feeder_overload=anomaly["evening_feeder_overload"],
        forecast_json=forecast["forecasts"])


def detect_recent_anomalies(node, since, hours: int = 12):
    """Scan EVERY reading at/after `since` (e.g. a freshly ingested batch), not just the last one.
    Returns {count, severity, anomaly_type, max_if_score, first_timestamp} or None."""
    rows = recent_solar_rows(node, hours)
    if len(rows) < MIN_ROWS:
        return None
    scored = get_anomaly_skill().detector.score(pd.DataFrame(rows))
    flagged = scored[scored["is_anomaly"] & (pd.to_datetime(scored["timestamp"], utc=True) >= since)]
    if flagged.empty:
        return None
    types = []
    for col, name in (("evening_overload_rule_flag", "EVENING_FEEDER_OVERLOAD"),
                      ("voltage_rule_flag", "VOLTAGE_OUT_OF_RANGE"),
                      ("pump_overload_rule_flag", "PUMP_OVERLOAD"),
                      ("if_flag", "ISOLATION_FOREST_OUTLIER"), ("z_flag", "ROLLING_Z_SCORE_DEVIATION")):
        if flagged[col].any():
            types.append(name)
    worst = max(flagged["severity"], key=lambda s: SEVERITY_RANK.get(s, 0))
    return {"count": int(len(flagged)), "severity": str(worst), "anomaly_type": "+".join(types)[:64],
            "max_if_score": float(flagged["if_score"].max()),
            "first_timestamp": pd.Timestamp(flagged["timestamp"].min()).isoformat()}
