"""Real-time Server-Sent Events stream for the command-center dashboard.

    GET /api/v1/stream/                       (Authorization: Bearer <access JWT>)
    GET /api/v1/stream/?access_token=<JWT>    (browser EventSource cannot set headers)
        &replay=N   first send the last N events of each kind (0-100, default 0 = only new ones)
        &once=1     one poll, then close (for curl / tests); omit for a long-lived stream

Event names: anomaly | solar_analysis | agent_execution | zk_receipt
Each event carries `id: <kind>:<pk>` and a JSON `data:` payload that contains only fields that are
already exposed by the REST API (no raw telemetry, no private witness). COOP_MEMBER and
REGIONAL_AUDITOR streams are scoped to their own governorate, exactly like the REST endpoints.

It runs on the ASGI stack (Daphne), so a slow client never blocks a worker thread.
"""
import asyncio
import json
import os
import time

from asgiref.sync import sync_to_async
from django.db.models import Max
from django.http import JsonResponse, StreamingHttpResponse
from rest_framework_simplejwt.authentication import JWTAuthentication

from .api_rest import SCOPED_ROLES
from .models import AgentLoopExecution, AnomalyAndForecastEvent, OnChainZKReceipt, SolarMLAnalysisEvent

POLL_SECONDS = float(os.getenv("SSE_POLL_SECONDS", "2"))
HEARTBEAT_SECONDS = 15.0
MAX_STREAM_SECONDS = float(os.getenv("SSE_MAX_SECONDS", "3600"))  # the browser reconnects automatically

# kind -> (model, ORM path to the governorate, fields to expose)
STREAMS = {
    "anomaly": (AnomalyAndForecastEvent, "node__coop__governorate",
                ("node__node_code", "detected_at", "anomaly_type", "severity",
                 "isolation_forest_score", "forecasted_deficit_24h")),
    "solar_analysis": (SolarMLAnalysisEvent, "node__coop__governorate",
                       ("node__node_code", "analyzed_at", "is_anomaly", "severity", "anomaly_type",
                        "isolation_forest_score", "rolling_z_score", "voltage_out_of_range",
                        "evening_feeder_overload")),
    "agent_execution": (AgentLoopExecution, "node__coop__governorate",
                        ("node__node_code", "thread_id", "trigger_source", "final_recommendation",
                         "confidence_score", "created_at", "mcp_tools_invoked", "skills_executed")),
    "zk_receipt": (OnChainZKReceipt, "agent_execution__node__coop__governorate",
                   ("agent_execution__thread_id", "zk_commitment_hash", "tx_hash", "block_number",
                    "network_name", "is_verified_on_chain", "public_inputs_json")),
}


def _authenticate(request):
    """Returns the user, or None. Header first, ?access_token= as the EventSource fallback."""
    auth = JWTAuthentication()
    raw = None
    header = auth.get_header(request)
    if header is not None:
        raw = auth.get_raw_token(header)
    if raw is None:
        raw = (request.GET.get("access_token") or "").encode() or None
    if raw is None:
        return None
    try:
        return auth.get_user(auth.get_validated_token(raw))
    except Exception:  # noqa: BLE001 - any failure (bad, expired or malformed token) means "not authenticated"
        return None


def _scope(user, kind):
    model, gov_path, _ = STREAMS[kind]
    qs = model.objects.all()
    if user.role in SCOPED_ROLES:
        qs = qs.filter(**{gov_path: user.governorate})
    return qs


def _clean(row: dict) -> dict:
    out = {}
    for key, value in row.items():
        key = key.replace("__node_code", "").replace("agent_execution__", "")
        out[key] = value.isoformat() if hasattr(value, "isoformat") else value
    return out


def format_event(kind: str, pk: int, payload: dict) -> str:
    return f"id: {kind}:{pk}\nevent: {kind}\ndata: {json.dumps(payload, default=str)}\n\n"


async def _initial_cursors(user, replay: int) -> dict:
    cursors = {}
    for kind in STREAMS:
        qs = _scope(user, kind)
        if replay > 0:
            ids = [pk async for pk in qs.order_by("-pk").values_list("pk", flat=True)[:replay]]
            cursors[kind] = (min(ids) - 1) if ids else 0
        else:
            cursors[kind] = (await qs.aaggregate(m=Max("pk")))["m"] or 0
    return cursors


async def _poll(user, cursors: dict) -> list[str]:
    chunks = []
    for kind, (_, _, fields) in STREAMS.items():
        qs = _scope(user, kind).filter(pk__gt=cursors[kind]).order_by("pk").values("pk", *fields)
        async for row in qs[:100]:
            pk = row.pop("pk")
            cursors[kind] = max(cursors[kind], pk)
            chunks.append(format_event(kind, pk, _clean(row)))
    return chunks


async def _event_stream(user, replay: int, once: bool):
    # Baseline BEFORE the first byte is sent: anything created after the client sees the stream
    # open must be delivered, never swallowed into the baseline.
    cursors = await _initial_cursors(user, replay)
    yield "retry: 3000\n\n"
    started = last_beat = time.monotonic()
    while True:
        for chunk in await _poll(user, cursors):
            yield chunk
            last_beat = time.monotonic()
        if once or time.monotonic() - started > MAX_STREAM_SECONDS:
            return
        if time.monotonic() - last_beat > HEARTBEAT_SECONDS:
            yield ": keep-alive\n\n"  # keeps proxies from closing an idle connection
            last_beat = time.monotonic()
        await asyncio.sleep(POLL_SECONDS)


async def stream_events(request):
    user = await sync_to_async(_authenticate)(request)
    if user is None or not user.is_active:
        return JsonResponse({"detail": "Authentication credentials were not provided or are invalid."},
                            status=401)
    try:
        replay = max(0, min(int(request.GET.get("replay", 0)), 100))
    except ValueError:
        return JsonResponse({"replay": "must be an integer between 0 and 100"}, status=400)
    once = request.GET.get("once") == "1"
    response = StreamingHttpResponse(_event_stream(user, replay, once), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"  # disable nginx buffering if a proxy is ever put in front
    return response
