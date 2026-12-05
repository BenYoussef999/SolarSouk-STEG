"""
gRPC telemetry ingestion service (grpcio + proto3), Track 07 (SolarSouk-STEG).

  StreamTelemetry (client-streaming)  signed single-metric packets -> SolarTelemetryReading rows,
                                      then ML anomaly scan; a CRITICAL anomaly triggers the LangGraph agent
  TriggerUrgentAudit (unary)          runs the agent for a node on demand (needs x-api-key metadata)

Metric types:  GENERATION_KWH  BATTERY_SOC_PCT  PUMP_LOAD_KW  IRRADIANCE_WM2  (required per timestamp)
               VOLTAGE_V  FEEDER_LOAD_PCT                                       (optional, defaults apply)

Run:   python manage.py rungrpc
"""
import hmac
import logging
import math
import os
import uuid
from collections import defaultdict
from concurrent import futures
from datetime import datetime, timezone

import grpc

from grpc_service.proto_loader import load_stubs
from grpc_service.signing import verify as verify_signature
from config.env_secrets import get_secret

log = logging.getLogger("grpc_service")
pb2, pb2_grpc = load_stubs()

SOLAR_METRIC_FIELDS = {
    "GENERATION_KWH": "generation_kwh", "BATTERY_SOC_PCT": "battery_soc_pct",
    "PUMP_LOAD_KW": "pump_load_kw", "IRRADIANCE_WM2": "irradiance_wm2",
    "VOLTAGE_V": "voltage_v", "FEEDER_LOAD_PCT": "feeder_load_pct",
}
REQUIRED_FIELDS = {"generation_kwh", "battery_soc_pct", "pump_load_kw", "irradiance_wm2"}
MAX_PACKETS_PER_STREAM = 200_000


def _ensure_django():
    import django
    from django.apps import apps
    if not apps.ready:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
        django.setup()


def _valid(field: str, value: float) -> bool:
    if not math.isfinite(value) or value < 0:
        return False
    if field in ("battery_soc_pct",) and value > 100:
        return False
    if field == "voltage_v" and value == 0:
        return False
    return True


def _parse_ts(text: str):
    ts = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts).astimezone(timezone.utc)


def _check_api_key(context):
    expected = get_secret("GRPC_API_KEY", "dev-grpc-key")
    got = dict(context.invocation_metadata()).get("x-api-key", "")
    if not hmac.compare_digest(got, expected):
        context.abort(grpc.StatusCode.UNAUTHENTICATED, "invalid or missing x-api-key metadata")


class TelemetryIngestServicer(pb2_grpc.TelemetryIngestServiceServicer):
    # ------------------------------------------------------------------ StreamTelemetry
    def StreamTelemetry(self, request_iterator, context):
        _ensure_django()
        from django.db import close_old_connections
        close_old_connections()
        try:
            groups, rejected = defaultdict(dict), 0
            for count, pkt in enumerate(request_iterator, start=1):
                if count > MAX_PACKETS_PER_STREAM:
                    context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "too many packets in one stream")
                field = SOLAR_METRIC_FIELDS.get(pkt.metric_type)
                if field is None or not _valid(field, pkt.value) or not verify_signature(
                        pkt.node_code, pkt.governorate, pkt.metric_type, pkt.value,
                        pkt.iso_timestamp, pkt.signature_hmac):
                    rejected += 1
                    continue
                try:
                    ts = _parse_ts(pkt.iso_timestamp)
                except ValueError:
                    rejected += 1
                    continue
                groups[(pkt.node_code, ts)][field] = pkt.value

            stored = self._persist(groups)
            triggered, thread_id = self._analyze(stored)
            log.info("StreamTelemetry: stored=%s rejected=%s anomaly=%s", stored["packets"], rejected, triggered)
            return pb2.IngestAck(accepted_count=stored["packets"], anomaly_triggered=triggered,
                                 agent_thread_id=thread_id)
        finally:
            close_old_connections()

    @staticmethod
    def _persist(groups) -> dict:
        """Fold single-metric packets into one SolarTelemetryReading per (node, timestamp)."""
        from backend.tunisovereign_core.models import ResourceNodePlot, SolarTelemetryReading
        nodes = {n.node_code: n for n in ResourceNodePlot.objects.filter(
            node_code__in={code for code, _ in groups})}
        rows, packets, first_ts = [], 0, {}
        for (code, ts), values in groups.items():
            node = nodes.get(code)
            if node is None or not REQUIRED_FIELDS <= values.keys():
                continue  # unknown node or incomplete reading: not stored, not counted
            rows.append(SolarTelemetryReading(node=node, timestamp=ts, **values))
            packets += len(values)
            first_ts[node.pk] = min(ts, first_ts.get(node.pk, ts))
        if rows:
            SolarTelemetryReading.objects.bulk_create(
                rows, update_conflicts=True, unique_fields=["node", "timestamp"],
                update_fields=[f for f in SOLAR_METRIC_FIELDS.values()])
        return {"packets": packets, "nodes": {n.pk: n for n in nodes.values() if n.pk in first_ts},
                "first_ts": first_ts}

    @staticmethod
    def _analyze(stored: dict):
        """ML scan of the freshly stored rows; a CRITICAL anomaly runs the LangGraph agent."""
        from agent.runner import build_state_for_node, run_agent
        from backend.tunisovereign_core.models import AnomalyAndForecastEvent
        from backend.tunisovereign_core.solar_ml_services import analyze_solar_node, detect_recent_anomalies

        triggered, thread_id = False, ""
        for pk, node in stored["nodes"].items():
            try:
                analyze_solar_node(node)  # latest-state analysis + forecast for the dashboard
                found = detect_recent_anomalies(node, since=stored["first_ts"][pk])
                if not found:
                    continue
                triggered = True
                AnomalyAndForecastEvent.objects.create(
                    node=node, anomaly_type=found["anomaly_type"], severity=found["severity"],
                    isolation_forest_score=found["max_if_score"])
                if found["severity"] == "CRITICAL":
                    tid = f"grpc-{uuid.uuid4().hex[:10]}"
                    state = build_state_for_node(node, thread_id=tid)
                    run_agent(state, trigger_source="gRPC_Anomaly")
                    thread_id = tid
            except Exception:  # ingestion must never fail because analysis/agent failed
                log.exception("post-ingest analysis failed for node %s", node.node_code)
        return triggered, thread_id

    # ------------------------------------------------------------------ TriggerUrgentAudit
    def TriggerUrgentAudit(self, request, context):
        _ensure_django()
        _check_api_key(context)
        from django.db import close_old_connections
        close_old_connections()
        try:
            from agent.runner import InsufficientTelemetry, build_state_for_node, run_agent
            from backend.tunisovereign_core.models import ResourceNodePlot
            node = ResourceNodePlot.objects.select_related("coop").filter(node_code=request.node_code).first()
            if node is None:
                context.abort(grpc.StatusCode.NOT_FOUND, f"unknown node_code {request.node_code!r}")
            try:
                state = build_state_for_node(node, thread_id=f"grpc-audit-{uuid.uuid4().hex[:8]}",
                                             darja_input=request.reason[:1000])
            except InsufficientTelemetry as exc:
                context.abort(grpc.StatusCode.FAILED_PRECONDITION, str(exc))
            final_state, _ = run_agent(state, trigger_source="gRPC_UrgentAudit")
            receipt = final_state.get("zk_receipt")
            status = ("VERIFIED_AND_ANCHORED" if receipt else
                      "AUDITOR_ALERTED" if final_state.get("auditor_alert") else "NOTHING_TO_SETTLE")
            return pb2.AuditResponse(status=status, tx_hash=receipt["tx_hash"] if receipt else "")
        finally:
            close_old_connections()


def serve(port: int = 50051, max_workers: int = 8, block: bool = True):
    """Starts the server. port=0 picks a free port. Returns (server, bound_port)."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=max_workers))
    pb2_grpc.add_TelemetryIngestServiceServicer_to_server(TelemetryIngestServicer(), server)
    bound = server.add_insecure_port(f"[::]:{port}")
    server.start()
    log.info("gRPC TelemetryIngestService listening on :%s", bound)
    if block:
        server.wait_for_termination()
    return server, bound


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    _ensure_django()
    serve(int(os.getenv("GRPC_PORT", "50051")))
