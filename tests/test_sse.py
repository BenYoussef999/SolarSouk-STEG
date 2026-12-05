"""Server-Sent Events stream: auth, governorate scoping, replay, payload hygiene."""
import json

import pytest
from asgiref.sync import async_to_sync
from django.test import AsyncClient
from rest_framework_simplejwt.tokens import RefreshToken

from backend.tunisovereign_core.models import (
    AgentLoopExecution, AnomalyAndForecastEvent, OnChainZKReceipt,
)

URL = "/api/v1/stream/"


def _token(user):
    return str(RefreshToken.for_user(user).access_token)


def _get(url, token=None, header=True):
    async def go():
        client = AsyncClient()
        kwargs = {"headers": {"Authorization": f"Bearer {token}"}} if token and header else {}
        resp = await client.get(url, **kwargs)
        if resp.status_code != 200:
            return resp.status_code, b""
        return resp.status_code, b"".join([c async for c in resp.streaming_content])
    return async_to_sync(go)()


def _events(body: bytes):
    out = []
    for block in body.decode().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            out.append((fields["event"], fields["id"], json.loads(fields["data"])))
    return out


@pytest.fixture
def events(world):
    AnomalyAndForecastEvent.objects.create(node=world.node_toz, anomaly_type="EVENING_FEEDER_OVERLOAD",
                                           severity="CRITICAL", isolation_forest_score=0.4)
    AnomalyAndForecastEvent.objects.create(node=world.node_keb, anomaly_type="VOLTAGE_OUT_OF_RANGE",
                                           severity="CRITICAL", isolation_forest_score=0.3)
    ex = AgentLoopExecution.objects.create(node=world.node_toz, thread_id="t-1", trigger_source="test",
                                           final_recommendation="ok", confidence_score=0.9)
    OnChainZKReceipt.objects.create(agent_execution=ex, zk_commitment_hash="0x" + "a" * 64,
                                    tx_hash="0x" + "b" * 64, block_number=7, network_name="anvil-31337",
                                    public_inputs_json={"range_valid": True})
    return world


def test_requires_authentication(events):
    assert _get(URL + "?once=1")[0] == 401
    assert _get(URL + "?once=1", token="not-a-jwt")[0] == 401


def test_admin_replay_receives_all_event_kinds(events):
    status, body = _get(URL + "?once=1&replay=10", _token(events.admin))
    assert status == 200
    kinds = [k for k, _, _ in _events(body)]
    assert kinds.count("anomaly") == 2
    assert "agent_execution" in kinds and "zk_receipt" in kinds


def test_default_is_only_new_events(events):
    status, body = _get(URL + "?once=1", _token(events.admin))
    assert status == 200 and _events(body) == []  # everything already existed before connecting


def test_member_only_sees_own_governorate(events):
    _, body = _get(URL + "?once=1&replay=10", _token(events.farmer_keb))
    evs = _events(body)
    assert [d["node"] for k, _, d in evs if k == "anomaly"] == ["KEB-SOLAR-01"]
    assert not any(k in ("zk_receipt", "agent_execution") for k, _, _ in evs)  # those are Tozeur's


def test_access_token_query_param_works_for_eventsource(events):
    status, body = _get(URL + f"?once=1&replay=1&access_token={_token(events.auditor_toz)}")
    assert status == 200 and _events(body)


def test_receipt_payload_exposes_only_public_fields(events):
    _, body = _get(URL + "?once=1&replay=10", _token(events.admin))
    receipt = next(d for k, _, d in _events(body) if k == "zk_receipt")
    assert receipt["tx_hash"] == "0x" + "b" * 64 and receipt["block_number"] == 7
    assert set(receipt) == {"thread_id", "zk_commitment_hash", "tx_hash", "block_number",
                            "network_name", "is_verified_on_chain", "public_inputs_json"}


def test_invalid_replay_is_400_not_500(events):
    assert _get(URL + "?once=1&replay=abc", _token(events.admin))[0] == 400


def test_open_stream_pushes_an_event_created_after_connecting(world, monkeypatch):
    """The real long-lived mode: connect first, create the anomaly afterwards, receive it live."""
    import asyncio
    from asgiref.sync import sync_to_async
    from backend.tunisovereign_core import sse
    monkeypatch.setattr(sse, "POLL_SECONDS", 0.05)

    async def go():
        resp = await AsyncClient().get(URL, headers={"Authorization": f"Bearer {_token(world.admin)}"})
        stream = resp.streaming_content.__aiter__()
        assert (await stream.__anext__()).decode().startswith("retry:")
        await sync_to_async(AnomalyAndForecastEvent.objects.create)(
            node=world.node_toz, anomaly_type="PUMP_OVERLOAD", severity="MEDIUM", isolation_forest_score=0.1)
        chunk = await asyncio.wait_for(stream.__anext__(), timeout=5)
        await stream.aclose()
        return chunk.decode()

    chunk = async_to_sync(go)()
    assert "event: anomaly" in chunk and "PUMP_OVERLOAD" in chunk
