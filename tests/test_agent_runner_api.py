"""Runner + authenticated agent webhook, and the agent's results flowing into REST and GraphQL."""
import json

import pytest
from django.test import Client

from agent.runner import InsufficientTelemetry, build_state_for_node, run_agent, summarize_run
from backend.tunisovereign_core.models import AgentLoopExecution, OnChainZKReceipt
from tests.conftest import PASSWORD, make_solar_rows

URL = "/api/v1/darja-intent/"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def post(api, user, body):
    api.force_authenticate(user)
    return api.post(URL, body, format="json")


# ---------------------------------------------------------------- runner
def test_build_state_uses_the_nodes_governorate_and_iso_timestamps(world):
    make_solar_rows(world.node_toz, n=72)
    state = build_state_for_node(world.node_toz, "t-1", darja_input="salam")
    assert state["governorate"] == "Tozeur" and len(state["readings"]) == 72
    assert isinstance(state["readings"][0]["timestamp"], str) and "claimed_green_kwh" not in state


def test_build_state_needs_enough_telemetry(world):
    make_solar_rows(world.node_toz, n=5)
    with pytest.raises(InsufficientTelemetry):
        build_state_for_node(world.node_toz, "t-1")


def test_run_agent_records_execution_and_receipt_linked_to_the_node(world):
    make_solar_rows(world.node_toz, n=72)
    final, execution = run_agent(build_state_for_node(world.node_toz, "t-rec"), trigger_source="test")
    assert execution.node == world.node_toz and execution.thread_id == "t-rec"
    assert "FastMCP::optimize_pump_schedule" in execution.mcp_tools_invoked
    assert "zk_green_energy_origin_prover" in execution.skills_executed
    assert execution.graph_path[0] == "intake" and execution.graph_path[-1] == "settlement"
    assert not any(t.startswith("node::") for t in execution.skills_executed)
    receipt = execution.zk_receipt
    assert receipt.tx_hash == final["zk_receipt"]["tx_hash"] and receipt.is_verified_on_chain is False  # simulated
    assert summarize_run(final, execution)["zk_receipt"]["public_inputs"]["carbon_credit_kg"] > 0


# ---------------------------------------------------------------- webhook
def test_webhook_requires_authentication(api, world):
    assert api.post(URL, {"node_code": "TOZ-SOLAR-01"}, format="json").status_code == 401


def test_webhook_validates_the_payload(api, world):
    for bad in ({}, {"node_code": "TOZ-SOLAR-01", "claimed_green_kwh": -5},
                {"node_code": "TOZ-SOLAR-01", "claimed_green_kwh": "abc"},
                {"node_code": "TOZ-SOLAR-01", "darja_input": "x" * 1001}):
        assert post(api, world.admin, bad).status_code == 400, bad


def test_webhook_unknown_node_is_404(api, world):
    assert post(api, world.admin, {"node_code": "GHOST"}).status_code == 404


def test_member_cannot_trigger_the_agent_for_someone_elses_node(api, world):
    make_solar_rows(world.node_keb, n=72)
    assert post(api, world.farmer_toz, {"node_code": "KEB-SOLAR-01"}).status_code == 403
    assert post(api, world.auditor_toz, {"node_code": "KEB-SOLAR-01"}).status_code == 403


def test_webhook_needs_enough_telemetry(api, world):
    r = post(api, world.farmer_toz, {"node_code": "TOZ-SOLAR-01"})
    assert r.status_code == 422 and "at least" in r.json()["detail"]


def test_webhook_happy_path_and_results_visible_in_the_api(api, world):
    make_solar_rows(world.node_toz, n=72)
    r = post(api, world.farmer_toz, {"node_code": "TOZ-SOLAR-01", "thread_id": "api-1",
                                     "darja_input": "Ya khouya el pompa urgent fi Tozeur"})
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["thread_id"] == "api-1" and body["zk_receipt"]["tx_hash"].startswith("0x")
    assert body["auditor_alert"] is False and "readings" not in body
    # auditor sees the execution and the public receipt through REST
    api.force_authenticate(world.auditor_toz)
    ex = api.get("/api/v1/agent-executions/?thread_id=api-1").json()["results"][0]
    assert ex["zk_receipt"]["tx_hash"] == body["zk_receipt"]["tx_hash"]
    assert api.get(f"/api/v1/zk-receipts/?tx_hash={body['zk_receipt']['tx_hash']}").json()["count"] == 1


def test_inflated_claim_is_corrected_by_the_loop(api, world):
    make_solar_rows(world.node_toz, n=72)
    base = post(api, world.admin, {"node_code": "TOZ-SOLAR-01", "thread_id": "api-base"}).json()
    r = post(api, world.admin, {"node_code": "TOZ-SOLAR-01", "thread_id": "api-inflated",
                                "claimed_green_kwh": base["generated_kwh"] * 1.3}).json()
    assert r["retries"] == 2 and r["claimed_green_kwh"] <= r["generated_kwh"] and r["zk_receipt"]


def test_absurd_claim_alerts_the_auditor_and_anchors_nothing(api, world):
    make_solar_rows(world.node_toz, n=72)
    r = post(api, world.admin, {"node_code": "TOZ-SOLAR-01", "claimed_green_kwh": 1e9}).json()
    assert r["auditor_alert"] is True and r["zk_receipt"] is None and r["retries"] == 3
    assert OnChainZKReceipt.objects.count() == 0


def test_duplicate_thread_id_is_refused(api, world):
    make_solar_rows(world.node_toz, n=72)
    assert post(api, world.admin, {"node_code": "TOZ-SOLAR-01", "thread_id": "dup"}).status_code == 200
    assert post(api, world.admin, {"node_code": "TOZ-SOLAR-01", "thread_id": "dup"}).status_code == 409
    assert AgentLoopExecution.objects.filter(thread_id="dup").count() == 1


def test_graphql_shows_the_agent_execution_and_receipt_after_a_run(api, world):
    make_solar_rows(world.node_toz, n=72)
    post(api, world.admin, {"node_code": "TOZ-SOLAR-01", "thread_id": "gql-1"})
    c = Client()
    tok = c.post("/api/auth/login/", json.dumps({"username": "admin", "password": PASSWORD}),
                 content_type="application/json").json()["access"]
    q = '{ cooperatives(governorate:"Tozeur") { nodes { recentAgentExecutions { threadId zkReceipt { txHash } } } } }'
    out = c.post("/graphql/", json.dumps({"query": q}), content_type="application/json",
                 HTTP_AUTHORIZATION=f"Bearer {tok}").json()
    ex = out["data"]["cooperatives"][0]["nodes"][0]["recentAgentExecutions"][0]
    assert ex["threadId"] == "gql-1" and ex["zkReceipt"]["txHash"].startswith("0x")


# ---------------------------------------------------------------- on-chain disclosure endpoint
def test_receipt_verify_endpoint_is_for_auditors_and_checks_the_commitment(api, world, monkeypatch):
    monkeypatch.setenv("SETTLEMENT_MODE", "simulated")
    make_solar_rows(world.node_toz, n=72)
    make_solar_rows(world.node_keb, n=72)
    assert post(api, world.farmer_toz, {"node_code": "TOZ-SOLAR-01", "thread_id": "v-1"}).status_code == 200
    assert post(api, world.farmer_keb, {"node_code": "KEB-SOLAR-01", "thread_id": "v-2"}).status_code == 200
    rid = OnChainZKReceipt.objects.get(agent_execution__thread_id="v-1").pk
    rid_keb = OnChainZKReceipt.objects.get(agent_execution__thread_id="v-2").pk

    api.force_authenticate(world.farmer_toz)
    assert api.post(f"/api/v1/zk-receipts/{rid}/verify/").status_code == 403       # members cannot open it
    api.force_authenticate(world.auditor_toz)
    r = api.post(f"/api/v1/zk-receipts/{rid}/verify/")
    assert r.status_code == 200 and r.json()["valid"] is True and r.json()["checked_on"] == "local"
    assert api.post(f"/api/v1/zk-receipts/{rid_keb}/verify/").status_code == 403   # other governorate

    OnChainZKReceipt.objects.filter(pk=rid).update(zk_commitment_hash="0x" + "11" * 32)  # tampered record
    assert api.post(f"/api/v1/zk-receipts/{rid}/verify/").json()["valid"] is False
