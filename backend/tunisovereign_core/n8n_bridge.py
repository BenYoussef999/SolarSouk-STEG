"""n8n boundary automation.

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
from config.env_secrets import get_secret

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
    expected = get_secret("N8N_SHARED_SECRET", "change-me-n8n")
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
