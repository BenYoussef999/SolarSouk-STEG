"""gRPC service: signed single-metric packets -> readings -> ML scan -> agent. Includes a real
client/server round trip over a local port."""
from datetime import datetime

import grpc
import pytest

from backend.tunisovereign_core.models import (
    AgentLoopExecution, AnomalyAndForecastEvent, OnChainZKReceipt, ResourceNodePlot,
    SolarTelemetryReading,
)
from grpc_service import server as srv
from grpc_service.signing import sign
from simulator.tunisian_simulator import build_packets, build_series, default_end_local
from tests.conftest import make_solar_rows

pb2 = srv.pb2
NOON = datetime(2026, 7, 10, 12, 0)
NODE = {"node_code": "TOZ-SOLAR-01", "governorate": "Tozeur"}


class Aborted(Exception):
    def __init__(self, code, details):
        self.code, self.details = code, details


class FakeContext:
    def __init__(self, metadata=()):
        self._md = metadata

    def invocation_metadata(self):
        return self._md

    def abort(self, code, details):
        raise Aborted(code, details)


def stream(packets):
    return srv.TelemetryIngestServicer().StreamTelemetry(iter(pb2.TelemetryPacket(**p) for p in packets),
                                                          FakeContext())


def packets(scenario="normal", hours=6, end=NOON, node=NODE):
    return build_packets(node, build_series(1, end, hours=hours, scenario=scenario))


# ---------------------------------------------------------------- ingestion
def test_valid_stream_is_stored_one_row_per_timestamp(world):
    ack = stream(packets())
    assert ack.accepted_count == 36 * 6 and ack.anomaly_triggered is False and ack.agent_thread_id == ""
    assert SolarTelemetryReading.objects.filter(node=world.node_toz).count() == 36


def test_replaying_the_same_stream_does_not_duplicate_rows(world):
    stream(packets())
    stream(packets())
    assert SolarTelemetryReading.objects.count() == 36


def test_tampered_value_is_rejected(world):
    pk = packets()
    pk[0]["value"] += 5.0                       # signature no longer matches
    ack = stream(pk)
    assert SolarTelemetryReading.objects.count() == 35          # the tampered timestamp is incomplete


def test_forged_signature_is_rejected(world):
    pk = packets()
    for p in pk:
        p["signature_hmac"] = "0" * 64
    assert stream(pk).accepted_count == 0 and SolarTelemetryReading.objects.count() == 0


@pytest.mark.parametrize("patch", [
    {"metric_type": "NOT_A_METRIC"}, {"value": -1.0}, {"iso_timestamp": "yesterday-ish"},
    {"value": float("nan")}])
def test_invalid_packets_are_rejected(world, patch):
    pk = packets(hours=1)
    bad = {**pk[0], **patch}
    bad["signature_hmac"] = sign(bad["node_code"], bad["governorate"], bad["metric_type"],
                                 bad["value"], bad["iso_timestamp"])   # validly signed but invalid content
    ack = stream([bad])
    assert ack.accepted_count == 0 and SolarTelemetryReading.objects.count() == 0


def test_battery_over_100_percent_is_rejected(world):
    pk = [p for p in packets(hours=1) if p["metric_type"] != "BATTERY_SOC_PCT"][:5]
    bad = {**packets(hours=1)[1], "metric_type": "BATTERY_SOC_PCT", "value": 140.0}
    bad["signature_hmac"] = sign(bad["node_code"], bad["governorate"], "BATTERY_SOC_PCT", 140.0, bad["iso_timestamp"])
    assert stream(pk + [bad]).accepted_count == 0


def test_unknown_node_is_ignored(world):
    pk = packets(node={"node_code": "GHOST-NODE", "governorate": "Tozeur"})
    assert stream(pk).accepted_count == 0 and SolarTelemetryReading.objects.count() == 0


def test_incomplete_readings_are_not_stored(world):
    pk = [p for p in packets(hours=1) if p["metric_type"] != "GENERATION_KWH"]
    assert stream(pk).accepted_count == 0 and SolarTelemetryReading.objects.count() == 0


def test_optional_metrics_may_be_missing(world):
    pk = [p for p in packets(hours=1) if p["metric_type"] not in ("VOLTAGE_V", "FEEDER_LOAD_PCT")]
    assert stream(pk).accepted_count == 6 * 4
    row = SolarTelemetryReading.objects.first()
    assert row.voltage_v == 220.0 and row.feeder_load_pct == 0.0     # model defaults


# ---------------------------------------------------------------- anomaly -> agent
def test_voltage_anomaly_is_detected_stored_and_triggers_the_agent(world):
    ack = stream(packets("voltage"))
    assert ack.anomaly_triggered and ack.agent_thread_id.startswith("grpc-")
    ev = AnomalyAndForecastEvent.objects.get(node=world.node_toz)
    assert ev.severity == "CRITICAL" and "VOLTAGE_OUT_OF_RANGE" in ev.anomaly_type
    ex = AgentLoopExecution.objects.get(thread_id=ack.agent_thread_id)
    assert ex.node == world.node_toz and ex.trigger_source == "gRPC_Anomaly"
    assert not OnChainZKReceipt.objects.exists()          # unreliable voltage data: auditor alert, no settlement
    assert "AUDITOR ALERT" in ex.final_recommendation


def test_evening_overload_triggers_agent_which_still_settles_the_clean_claim(world):
    end = default_end_local("evening-overload")
    ack = stream(packets("evening-overload", end=end))
    assert ack.anomaly_triggered and ack.agent_thread_id
    ev = AnomalyAndForecastEvent.objects.get(node=world.node_toz)
    assert "EVENING_FEEDER_OVERLOAD" in ev.anomaly_type
    receipt = OnChainZKReceipt.objects.get(agent_execution__thread_id=ack.agent_thread_id)
    assert receipt.tx_hash.startswith("0x") and receipt.public_inputs_json["carbon_credit_kg"] > 0


def test_ingestion_survives_an_agent_failure(world, monkeypatch):
    import agent.runner
    monkeypatch.setattr(agent.runner, "run_agent", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    ack = stream(packets("voltage"))
    assert ack.accepted_count > 0 and SolarTelemetryReading.objects.count() == 36


# ---------------------------------------------------------------- TriggerUrgentAudit
KEY = (("x-api-key", "dev-grpc-key"),)


def audit(node_code, metadata=KEY, reason=""):
    return srv.TelemetryIngestServicer().TriggerUrgentAudit(
        pb2.AuditRequest(node_code=node_code, reason=reason), FakeContext(metadata))


def test_audit_requires_the_api_key(world):
    for md in ((), (("x-api-key", "wrong"),)):
        with pytest.raises(Aborted) as e:
            audit("TOZ-SOLAR-01", md)
        assert e.value.code == grpc.StatusCode.UNAUTHENTICATED


def test_audit_unknown_node_and_no_data(world):
    with pytest.raises(Aborted) as e:
        audit("NOPE")
    assert e.value.code == grpc.StatusCode.NOT_FOUND
    with pytest.raises(Aborted) as e:
        audit("TOZ-SOLAR-01")
    assert e.value.code == grpc.StatusCode.FAILED_PRECONDITION


def test_audit_runs_the_agent_and_returns_the_tx_hash(world):
    make_solar_rows(world.node_toz, n=72)
    resp = audit("TOZ-SOLAR-01", reason="Ya khouya el pompa urgent")
    assert resp.status == "VERIFIED_AND_ANCHORED" and resp.tx_hash.startswith("0x")
    assert AgentLoopExecution.objects.filter(trigger_source="gRPC_UrgentAudit", node=world.node_toz).exists()


# ---------------------------------------------------------------- real client/server round trip
@pytest.mark.django_db(transaction=True)
def test_real_grpc_round_trip_over_a_local_port(transactional_db):
    from backend.tunisovereign_core.models import CooperativeUnit, StakeholderUser
    from simulator.tunisian_simulator import stream as client_stream
    owner = StakeholderUser.objects.create_user("o", password="x" * 12)
    coop = CooperativeUnit.objects.create(name="C", governorate="Tozeur", daily_quota_limit=1)
    ResourceNodePlot.objects.create(coop=coop, owner=owner, node_code="TOZ-SOLAR-01", crop_or_sector_type="x")

    server, port = srv.serve(port=0, block=False)
    try:
        ack = client_stream(f"localhost:{port}", packets())
        assert ack.accepted_count == 216 and ack.anomaly_triggered is False
        assert SolarTelemetryReading.objects.count() == 36

        with grpc.insecure_channel(f"localhost:{port}") as ch:
            stub = srv.pb2_grpc.TelemetryIngestServiceStub(ch)
            with pytest.raises(grpc.RpcError) as e:
                stub.TriggerUrgentAudit(pb2.AuditRequest(node_code="TOZ-SOLAR-01"))      # no api key
            assert e.value.code() == grpc.StatusCode.UNAUTHENTICATED
            with pytest.raises(grpc.RpcError) as e:
                stub.TriggerUrgentAudit(pb2.AuditRequest(node_code="NOPE"), metadata=KEY)
            assert e.value.code() == grpc.StatusCode.NOT_FOUND
    finally:
        server.stop(0)
