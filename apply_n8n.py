"""Adds the n8n boundary automation to SolarSouk-STEG (run from the project root)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "backend" / "tunisovereign_core"


def read(p):
    return p.read_text(encoding="utf-8")


def write(p, text):
    p.write_text(text, encoding="utf-8", newline="\n")


# 1. model ---------------------------------------------------------------
models = read(CORE / "models.py")
if "ExternalWeatherContext" not in models:
    models = models.rstrip("\n") + '''


class ExternalWeatherContext(models.Model):
    """Open-Meteo weather / evapotranspiration snapshot pushed by the n8n scheduled workflow."""
    governorate = models.CharField(max_length=64, db_index=True)
    et0_mm = models.FloatField(help_text="FAO-56 reference evapotranspiration (mm/day)")
    temp_max_c = models.FloatField()
    source = models.CharField(max_length=32, default="open-meteo")
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]
'''
    write(CORE / "models.py", models)

# 2. bridge: inbound endpoint + outbound webhook signals -------------------
write(CORE / "n8n_bridge.py", '''"""n8n boundary automation.

Inbound  (n8n -> Django): POST /api/v1/external-context/  (Open-Meteo weather / ET0, shared-secret header)
Outbound (Django -> n8n): webhook fired when a CRITICAL anomaly is stored or a ZK receipt is anchored.
The core (gRPC ingestion, LangGraph, FastMCP, Web3) never goes through n8n.

Env: N8N_SHARED_SECRET (inbound), N8N_WEBHOOK_URL (outbound; empty = disabled, e.g. in tests).
"""
import hmac
import logging
import os

import requests
from django.db.models.signals import post_save
from django.dispatch import receiver
from rest_framework import serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import AnomalyAndForecastEvent, ExternalWeatherContext, OnChainZKReceipt

log = logging.getLogger(__name__)
HEATWAVE_TEMP_C = 38.0


class ExternalContextSerializer(serializers.Serializer):
    governorate = serializers.CharField(max_length=64)
    et0_mm = serializers.FloatField(min_value=0, max_value=30)
    temp_max_c = serializers.FloatField(min_value=-10, max_value=60)


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def external_context(request):
    """POST /api/v1/external-context/ - called by the n8n Open-Meteo workflow (X-N8N-Secret header)."""
    expected = os.getenv("N8N_SHARED_SECRET", "change-me-n8n")
    given = request.headers.get("X-N8N-Secret", "")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        return Response({"detail": "invalid n8n secret"}, status=status.HTTP_403_FORBIDDEN)
    ser = ExternalContextSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    obj = ExternalWeatherContext.objects.create(**ser.validated_data)
    return Response({"id": obj.pk, "governorate": obj.governorate, "et0_mm": obj.et0_mm,
                     "temp_max_c": obj.temp_max_c,
                     "heatwave_alert": obj.temp_max_c >= HEATWAVE_TEMP_C},
                    status=status.HTTP_201_CREATED)


def emit_n8n_event(payload: dict) -> None:
    """Best-effort outbound webhook to n8n. Never raises: n8n being down must not break the core."""
    url = os.getenv("N8N_WEBHOOK_URL", "")
    if not url:
        return
    try:
        requests.post(url, json=payload, timeout=3)
    except Exception as exc:  # noqa: BLE001
        log.warning("n8n webhook failed: %s", exc)


@receiver(post_save, sender=AnomalyAndForecastEvent)
def on_critical_anomaly(sender, instance, created, **kwargs):
    if not created or instance.severity != AnomalyAndForecastEvent.Severity.CRITICAL:
        return
    emit_n8n_event({
        "event": "critical_anomaly", "severity": "CRITICAL",
        "node_code": instance.node.node_code, "governorate": instance.node.coop.governorate,
        "anomaly_type": instance.anomaly_type,
        "isolation_forest_score": instance.isolation_forest_score,
    })


@receiver(post_save, sender=OnChainZKReceipt)
def on_receipt_anchored(sender, instance, created, **kwargs):
    if not created:
        return
    execution = instance.agent_execution
    node = execution.node
    emit_n8n_event({
        "event": "zk_receipt_anchored", "severity": "INFO",
        "node_code": node.node_code if node else None,
        "governorate": node.coop.governorate if node else instance.public_inputs_json.get("governorate"),
        "thread_id": execution.thread_id, "tx_hash": instance.tx_hash,
        "commitment_hash": instance.zk_commitment_hash,
        "block_number": instance.block_number, "network": instance.network_name,
    })
''')

# 3. apps.py: register the signals ----------------------------------------
apps = read(CORE / "apps.py")
if "n8n_bridge" not in apps:
    apps = apps.rstrip("\n") + '''

    def ready(self):
        from . import n8n_bridge  # noqa: F401  (registers the n8n webhook signals)
'''
    write(CORE / "apps.py", apps)

# 4. urls.py ---------------------------------------------------------------
urls = read(ROOT / "config" / "urls.py")
if "external_context" not in urls:
    urls = urls.replace(
        "from backend.tunisovereign_core.schema_graphql import",
        "from backend.tunisovereign_core.n8n_bridge import external_context\n"
        "from backend.tunisovereign_core.schema_graphql import", 1)
    urls = urls.replace(
        '    path("api/v1/darja-intent/", darja_intent_webhook),',
        '    path("api/v1/darja-intent/", darja_intent_webhook),\n'
        '    path("api/v1/external-context/", external_context),', 1)
    write(ROOT / "config" / "urls.py", urls)

# 5. docker-compose.yml: webhook URL for web / grpc / dashboard -------------
compose_path = ROOT / "docker-compose.yml"
compose = read(compose_path)
if "N8N_WEBHOOK_URL" not in compose:
    compose = compose.replace(
        "      REDIS_URL: redis://redis:6379/0\n",
        "      REDIS_URL: redis://redis:6379/0\n"
        "      N8N_WEBHOOK_URL: http://n8n-boundary:5678/webhook/tunisovereign-zk-event\n", 1)
    write(compose_path, compose)

# 6. .env.example ------------------------------------------------------------
env_path = ROOT / ".env.example"
env = read(env_path)
if "N8N_SHARED_SECRET" not in env:
    write(env_path, env.rstrip("\n") + "\n\n# n8n boundary automation\n"
          "N8N_SHARED_SECRET=change-me-n8n\n"
          "# Django -> n8n webhook (set automatically in docker-compose); empty = disabled\n"
          "N8N_WEBHOOK_URL=\n")

# 7. n8n workflow --------------------------------------------------------------
GOVS = [("Tozeur", 33.92, 8.13), ("Kebili", 33.70, 8.97), ("Tataouine", 32.93, 10.45), ("Sfax", 34.74, 10.76)]
gov_js = ",\n".join(f'  {{ governorate: "{g}", lat: {la}, lon: {lo} }}' for g, la, lo in GOVS)


def node(name, ntype, version, pos, params, **extra):
    return {"id": name.lower().replace(" ", "-"), "name": name, "type": ntype, "typeVersion": version,
            "position": pos, "parameters": params, **extra}


def link(*names):
    return {"main": [[{"node": n, "type": "main", "index": 0} for n in names]]}


workflow = {
    "name": "SolarSouk-STEG Boundary Automation (Open-Meteo in, ZK audit alerts out)",
    "nodes": [
        # --- A. inbound: scheduled open-data sync -> Django REST
        node("Daily 06h00 Trigger", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 0],
             {"rule": {"interval": [{"field": "cronExpression", "expression": "0 6 * * *"}]}}),
        node("Manual Trigger (demo)", "n8n-nodes-base.manualTrigger", 1, [0, 180], {}),
        node("Governorates", "n8n-nodes-base.code", 2, [240, 90], {"jsCode":
             "const govs = [\n" + gov_js + "\n];\nreturn govs.map(g => ({ json: g }));"}),
        node("Open-Meteo ET0 + Tmax", "n8n-nodes-base.httpRequest", 4.2, [480, 90], {
            "method": "GET",
            "url": "=https://api.open-meteo.com/v1/forecast?latitude={{ $json.lat }}&longitude={{ $json.lon }}"
                   "&daily=et0_fao_evapotranspiration,temperature_2m_max&forecast_days=1&timezone=Africa%2FTunis"}),
        node("Shape Payload", "n8n-nodes-base.code", 2, [720, 90], {"jsCode":
             "const gov = $('Governorates').all()[$itemIndex].json.governorate;\n"
             "const d = $json.daily;\n"
             "return [{ json: { governorate: gov,\n"
             "  et0_mm: d.et0_fao_evapotranspiration[0],\n"
             "  temp_max_c: d.temperature_2m_max[0] } }];"}),
        node("POST to Django external-context", "n8n-nodes-base.httpRequest", 4.2, [960, 90], {
            "method": "POST", "url": "http://web:8000/api/v1/external-context/",
            "sendHeaders": True,
            "headerParameters": {"parameters": [{"name": "X-N8N-Secret", "value": "change-me-n8n"}]},
            "sendBody": True, "contentType": "json", "specifyBody": "json",
            "jsonBody": "={{ JSON.stringify($json) }}"}),
        # --- B. outbound: Django webhook -> escalation
        node("Django ZK Event Webhook", "n8n-nodes-base.webhook", 2, [0, 420],
             {"httpMethod": "POST", "path": "tunisovereign-zk-event", "responseMode": "onReceived"},
             webhookId="6b0f1c2e-5a7d-4e55-9c1a-solarsouk0001"),
        node("Is CRITICAL anomaly?", "n8n-nodes-base.if", 1, [240, 420], {"conditions": {"string": [
            {"value1": "={{ $json.body.event }}", "value2": "critical_anomaly"}]}}),
        node("Darja SMS to field operator", "n8n-nodes-base.code", 2, [480, 340], {"jsCode":
             "const e = $json.body;\n"
             "return [{ json: { channel: 'SMS/Telegram (Darja)', to: 'field operator ' + e.governorate,\n"
             "  message: `Tanbih! Anomalie CRITICAL fi ${e.node_code} (${e.governorate}): ${e.anomaly_type}. "
             "Verifi el pompe w el feeder.`,\n  node_code: e.node_code } }];"}),
        node("Audit slip to regional auditor", "n8n-nodes-base.code", 2, [480, 500], {"jsCode":
             "const e = $json.body;\n"
             "return [{ json: { channel: 'Email (PDF audit receipt)', to: 'regional auditor ' + e.governorate,\n"
             "  subject: `ZK settlement anchored - ${e.node_code}`,\n"
             "  tx_hash: e.tx_hash, commitment_hash: e.commitment_hash, block_number: e.block_number,\n"
             "  network: e.network, private_data_on_chain: 'none (salted SHA-256 commitment only)' } }];"}),
    ],
    "connections": {
        "Daily 06h00 Trigger": link("Governorates"),
        "Manual Trigger (demo)": link("Governorates"),
        "Governorates": link("Open-Meteo ET0 + Tmax"),
        "Open-Meteo ET0 + Tmax": link("Shape Payload"),
        "Shape Payload": link("POST to Django external-context"),
        "Django ZK Event Webhook": link("Is CRITICAL anomaly?"),
        "Is CRITICAL anomaly?": {"main": [[{"node": "Darja SMS to field operator", "type": "main", "index": 0}],
                                          [{"node": "Audit slip to regional auditor", "type": "main", "index": 0}]]},
    },
    "settings": {"executionOrder": "v1"},
}
wf_path = ROOT / "workflows" / "tunisovereign_n8n_boundary_workflow.json"
wf_path.write_text(json.dumps(workflow, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
print("OK: n8n bridge, model, urls, compose, .env.example and workflow updated.")