"""
Strawberry GraphQL gateway (async) with DataLoader batching: no N+1 queries.

One round-trip returns:
  Cooperative -> Resource Nodes -> latest 10 Anomalies
                               -> latest 5 Agent Loop Executions -> verified On-Chain ZK Receipt
                               -> latest solar reading / ML analysis
Always 4 SQL queries for the nested part, however many cooperatives/nodes are returned.

Authentication: `Authorization: Bearer <access token>` (same JWT as REST). COOP_MEMBER and
REGIONAL_AUDITOR only see their own governorate.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

import strawberry
from asgiref.sync import sync_to_async
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from strawberry.dataloader import DataLoader
from strawberry.django.views import AsyncGraphQLView
from strawberry.permission import BasePermission
from strawberry.scalars import JSON
from strawberry.types import Info

from .models import (
    AgentLoopExecution,
    AnomalyAndForecastEvent,
    CooperativeUnit,
    OnChainZKReceipt,
    ResourceNodePlot,
    SolarMLAnalysisEvent,
    SolarTelemetryReading,
    StakeholderUser,
)

SCOPED_ROLES = (StakeholderUser.Role.COOP_MEMBER, StakeholderUser.Role.REGIONAL_AUDITOR)
ANOMALIES_PER_NODE = 10
EXECUTIONS_PER_NODE = 5


# ----------------------------------------------------------------------------
# Output types
# ----------------------------------------------------------------------------
@strawberry.type
class ZKReceiptType:
    zk_commitment_hash: str
    tx_hash: str
    block_number: int
    network_name: str
    is_verified_on_chain: bool
    public_inputs: JSON


@strawberry.type
class AnomalyType:
    id: strawberry.ID
    anomaly_type: str
    severity: str
    isolation_forest_score: float
    forecasted_deficit_24h: float
    detected_at: datetime


@strawberry.type
class AgentExecutionType:
    id: strawberry.ID
    thread_id: str
    trigger_source: str
    darja_transcript: str
    final_recommendation: str
    confidence_score: float
    created_at: datetime
    mcp_tools_invoked: JSON
    skills_executed: JSON
    zk_receipt: Optional[ZKReceiptType]


@strawberry.type
class SolarReadingType:
    timestamp: datetime
    generation_kwh: float
    battery_soc_pct: float
    pump_load_kw: float
    irradiance_wm2: float
    voltage_v: float
    feeder_load_pct: float


@strawberry.type
class SolarAnalysisType:
    analyzed_at: datetime
    is_anomaly: bool
    severity: str
    anomaly_type: str
    isolation_forest_score: float
    rolling_z_score: float
    voltage_out_of_range: bool
    evening_feeder_overload: bool
    forecast: JSON


def _receipt(r: OnChainZKReceipt) -> ZKReceiptType:
    return ZKReceiptType(zk_commitment_hash=r.zk_commitment_hash, tx_hash=r.tx_hash,
                         block_number=r.block_number, network_name=r.network_name,
                         is_verified_on_chain=r.is_verified_on_chain, public_inputs=r.public_inputs_json)


def _anomaly(a: AnomalyAndForecastEvent) -> AnomalyType:
    return AnomalyType(id=strawberry.ID(str(a.pk)), anomaly_type=a.anomaly_type, severity=a.severity,
                       isolation_forest_score=a.isolation_forest_score,
                       forecasted_deficit_24h=a.forecasted_deficit_24h, detected_at=a.detected_at)


def _execution(e: AgentLoopExecution) -> AgentExecutionType:
    receipt = getattr(e, "zk_receipt", None)
    return AgentExecutionType(
        id=strawberry.ID(str(e.pk)), thread_id=e.thread_id, trigger_source=e.trigger_source,
        darja_transcript=e.darja_transcript, final_recommendation=e.final_recommendation,
        confidence_score=e.confidence_score, created_at=e.created_at,
        mcp_tools_invoked=e.mcp_tools_invoked, skills_executed=e.skills_executed,
        zk_receipt=_receipt(receipt) if receipt else None)


# ----------------------------------------------------------------------------
# DataLoaders: ONE query per relation per request, whatever the number of parents
# ----------------------------------------------------------------------------
def _latest_per_node(model, order_field: str, node_ids, limit: int, **extra):
    """Latest `limit` rows per node in a single query (window function)."""
    return (model.objects.filter(node_id__in=node_ids)
            .annotate(_rn=Window(RowNumber(), partition_by=F("node_id"), order_by=F(order_field).desc()))
            .filter(_rn__lte=limit).order_by("node_id", f"-{order_field}"))


def _group(rows, keys, per_key_limit=None, single=False):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.node_id if hasattr(row, "node_id") else row.coop_id].append(row)
    if single:
        return [(grouped[k][0] if grouped[k] else None) for k in keys]
    return [grouped[k] for k in keys]


class Loaders:
    def __init__(self):
        async def nodes_by_coop(coop_ids):
            rows = await sync_to_async(lambda: list(
                ResourceNodePlot.objects.filter(coop_id__in=coop_ids).order_by("node_code")))()
            return _group(rows, coop_ids)

        async def anomalies_by_node(node_ids):
            rows = await sync_to_async(lambda: list(_latest_per_node(
                AnomalyAndForecastEvent, "detected_at", node_ids, ANOMALIES_PER_NODE)))()
            return _group(rows, node_ids)

        async def executions_by_node(node_ids):
            rows = await sync_to_async(lambda: list(
                _latest_per_node(AgentLoopExecution, "created_at", node_ids, EXECUTIONS_PER_NODE)
                .select_related("zk_receipt")))()
            return _group(rows, node_ids)

        async def latest_reading_by_node(node_ids):
            rows = await sync_to_async(lambda: list(
                _latest_per_node(SolarTelemetryReading, "timestamp", node_ids, 1)))()
            return _group(rows, node_ids, single=True)

        async def latest_analysis_by_node(node_ids):
            rows = await sync_to_async(lambda: list(
                _latest_per_node(SolarMLAnalysisEvent, "analyzed_at", node_ids, 1)))()
            return _group(rows, node_ids, single=True)

        self.nodes = DataLoader(load_fn=nodes_by_coop)
        self.anomalies = DataLoader(load_fn=anomalies_by_node)
        self.executions = DataLoader(load_fn=executions_by_node)
        self.latest_reading = DataLoader(load_fn=latest_reading_by_node)
        self.latest_analysis = DataLoader(load_fn=latest_analysis_by_node)


# ----------------------------------------------------------------------------
# Nested object types (resolved through the loaders)
# ----------------------------------------------------------------------------
@strawberry.type
class NodeType:
    node_code: str
    crop_or_sector_type: str
    allocated_share_pct: float
    is_valve_or_dispatch_active: bool
    _pk: strawberry.Private[int]

    @strawberry.field
    async def recent_anomalies(self, info: Info) -> list[AnomalyType]:
        return [_anomaly(a) for a in await info.context.loaders.anomalies.load(self._pk)]

    @strawberry.field
    async def recent_agent_executions(self, info: Info) -> list[AgentExecutionType]:
        return [_execution(e) for e in await info.context.loaders.executions.load(self._pk)]

    @strawberry.field
    async def latest_solar_reading(self, info: Info) -> Optional[SolarReadingType]:
        r = await info.context.loaders.latest_reading.load(self._pk)
        return None if r is None else SolarReadingType(
            timestamp=r.timestamp, generation_kwh=r.generation_kwh, battery_soc_pct=r.battery_soc_pct,
            pump_load_kw=r.pump_load_kw, irradiance_wm2=r.irradiance_wm2, voltage_v=r.voltage_v,
            feeder_load_pct=r.feeder_load_pct)

    @strawberry.field
    async def latest_solar_analysis(self, info: Info) -> Optional[SolarAnalysisType]:
        a = await info.context.loaders.latest_analysis.load(self._pk)
        return None if a is None else SolarAnalysisType(
            analyzed_at=a.analyzed_at, is_anomaly=a.is_anomaly, severity=a.severity,
            anomaly_type=a.anomaly_type, isolation_forest_score=a.isolation_forest_score,
            rolling_z_score=a.rolling_z_score, voltage_out_of_range=a.voltage_out_of_range,
            evening_feeder_overload=a.evening_feeder_overload, forecast=a.forecast_json)


@strawberry.type
class CooperativeType:
    id: strawberry.ID
    name: str
    governorate: str
    track_domain: str
    daily_quota_limit: float
    contract_address: str
    created_at: datetime
    _pk: strawberry.Private[Any]

    @strawberry.field
    async def nodes(self, info: Info) -> list[NodeType]:
        return [NodeType(node_code=n.node_code, crop_or_sector_type=n.crop_or_sector_type,
                         allocated_share_pct=n.allocated_share_pct,
                         is_valve_or_dispatch_active=n.is_valve_or_dispatch_active, _pk=n.pk)
                for n in await info.context.loaders.nodes.load(self._pk)]


def _coop(c: CooperativeUnit) -> CooperativeType:
    return CooperativeType(id=strawberry.ID(str(c.id)), name=c.name, governorate=c.governorate,
                           track_domain=c.track_domain, daily_quota_limit=c.daily_quota_limit,
                           contract_address=c.contract_address, created_at=c.created_at, _pk=c.id)


# ----------------------------------------------------------------------------
# Auth + context
# ----------------------------------------------------------------------------
@dataclass
class GQLContext:
    request: Any
    response: Any
    user: Any
    loaders: Loaders


class IsAuthenticated(BasePermission):
    message = "Authentication required: send 'Authorization: Bearer <access token>'."

    def has_permission(self, source, info: Info, **kwargs) -> bool:
        return info.context.user is not None


def _authenticate(request):
    try:
        result = JWTAuthentication().authenticate(request)
    except (InvalidToken, TokenError):
        return None
    return result[0] if result else None


class AuthenticatedGraphQLView(AsyncGraphQLView):
    async def get_context(self, request, response):
        user = await sync_to_async(_authenticate)(request)
        return GQLContext(request=request, response=response, user=user, loaders=Loaders())


def _scoped_governorate(user) -> Optional[str]:
    return user.governorate if user.role in SCOPED_ROLES else None


# ----------------------------------------------------------------------------
# Queries
# ----------------------------------------------------------------------------
@strawberry.type
class Query:
    @strawberry.field(permission_classes=[IsAuthenticated])
    async def cooperatives(self, info: Info, governorate: Optional[str] = None) -> list[CooperativeType]:
        scope = _scoped_governorate(info.context.user)
        if scope is not None:
            if governorate and governorate != scope:
                return []
            governorate = scope

        def fetch():
            qs = CooperativeUnit.objects.all().order_by("name")
            if governorate:
                qs = qs.filter(governorate=governorate)
            return list(qs)
        return [_coop(c) for c in await sync_to_async(fetch)()]

    @strawberry.field(permission_classes=[IsAuthenticated])
    async def cooperative(self, info: Info, id: strawberry.ID) -> Optional[CooperativeType]:
        scope = _scoped_governorate(info.context.user)

        def fetch():
            qs = CooperativeUnit.objects.filter(pk=id)
            if scope:
                qs = qs.filter(governorate=scope)
            return qs.first()
        try:
            c = await sync_to_async(fetch)()
        except (ValueError, TypeError):  # malformed UUID
            return None
        return _coop(c) if c else None

    @strawberry.field(permission_classes=[IsAuthenticated])
    async def zk_receipts(self, info: Info, limit: int = 20, tx_hash: Optional[str] = None) -> list[ZKReceiptType]:
        """Public, privacy-preserving receipts (commitments only): any stakeholder may verify them."""
        limit = max(1, min(limit, 100))

        def fetch():
            qs = OnChainZKReceipt.objects.order_by("-block_number")
            if tx_hash:
                qs = qs.filter(tx_hash=tx_hash)
            return list(qs[:limit])
        return [_receipt(r) for r in await sync_to_async(fetch)()]


schema = strawberry.Schema(query=Query)
