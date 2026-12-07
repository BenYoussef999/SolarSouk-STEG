"""
Django 6 REST API layer (Django REST Framework + SimpleJWT)

  POST /api/auth/register/        self-service signup (always creates a COOP_MEMBER)
  POST /api/auth/login/           JWT with custom claims: role, governorate, wallet_address
  POST /api/auth/refresh/         refresh the access token
  /api/v1/cooperatives|nodes|telemetry|solar-telemetry|anomalies|solar-analyses|
          agent-executions|zk-receipts/
  POST /api/v1/darja-intent/      authenticated trigger of the LangGraph agent loop

Access rules (4 roles):
  COOP_MEMBER       read own governorate; post telemetry for nodes they own; trigger the agent for them
  REGIONAL_AUDITOR  read own governorate incl. anomalies / analyses / agent executions
  NATIONAL_ADMIN    full access, all governorates
  AGENT_SERVICE     system account: reads everything, writes anomalies / telemetry, triggers the agent
"""
import re
import uuid

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import (
    AgentLoopExecution,
    AnomalyAndForecastEvent,
    CooperativeUnit,
    OnChainZKReceipt,
    ResourceNodePlot,
    SolarMLAnalysisEvent,
    SolarTelemetryReading,
    StakeholderUser,
    TelemetryReading,
)

Role = StakeholderUser.Role
SCOPED_ROLES = (Role.COOP_MEMBER, Role.REGIONAL_AUDITOR)  # roles limited to their own governorate
WALLET_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")
BOOLEAN_LOOKUPS = ("is_anomaly", "is_known_anomaly", "is_verified_on_chain")


# ============================================================================
# 1. JWT with custom claims
# ============================================================================
class SovereignTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user: StakeholderUser):
        token = super().get_token(user)
        token["role"] = user.role
        token["governorate"] = user.governorate
        token["wallet_address"] = user.wallet_address or ""
        token["preferred_dialect"] = user.preferred_dialect
        return token


class SovereignTokenObtainPairView(TokenObtainPairView):
    serializer_class = SovereignTokenObtainPairSerializer


# ============================================================================
# 2. Role permission classes
# ============================================================================
class IsCoopMember(permissions.BasePermission):
    """Any authenticated stakeholder (every role is at least coop-level)."""

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated)


class IsRegionalAuditor(permissions.BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated
                    and u.role in (Role.REGIONAL_AUDITOR, Role.NATIONAL_ADMIN, Role.AGENT_SERVICE))


class IsNationalAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and u.role == Role.NATIONAL_ADMIN)


class IsAgentOrAdmin(permissions.BasePermission):
    """System writes (anomalies, ingestion gateways)."""

    def has_permission(self, request, view):
        u = request.user
        return bool(u and u.is_authenticated and u.role in (Role.AGENT_SERVICE, Role.NATIONAL_ADMIN))


# ============================================================================
# 3. ViewSet mixins: role gating, governorate scoping, safe query-param filtering
# ============================================================================
class RoleGatedMixin:
    """Reads need `read_permission_classes`; writes need `write_permission_classes`.
    `permission_by_action` overrides both for a specific DRF action (e.g. "create")."""
    read_permission_classes = [IsCoopMember]
    write_permission_classes = [IsNationalAdmin]
    permission_by_action: dict = {}

    def get_permissions(self):
        classes = self.permission_by_action.get(getattr(self, "action", None))
        if classes is None:
            safe = self.request.method in permissions.SAFE_METHODS
            classes = self.read_permission_classes if safe else self.write_permission_classes
        return [c() for c in classes]


class GovernorateScopedMixin:
    """COOP_MEMBER / REGIONAL_AUDITOR only see rows of their own governorate."""
    governorate_lookup = None  # ORM path to the governorate, e.g. "node__coop__governorate"

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if self.governorate_lookup and user.is_authenticated and user.role in SCOPED_ROLES:
            qs = qs.filter(**{self.governorate_lookup: user.governorate})
        return qs


class QueryParamFilterMixin:
    """Whitelisted ?param=value filtering (no extra dependency). Bad values give HTTP 400, not 500."""
    filter_fields: dict = {}  # query param -> ORM lookup

    def get_queryset(self):
        qs = super().get_queryset()
        for param, lookup in self.filter_fields.items():
            value = self.request.query_params.get(param)
            if value in (None, ""):
                continue
            if lookup.endswith(BOOLEAN_LOOKUPS) and value.lower() in ("true", "false"):
                value = value.lower() == "true"
            try:
                qs = qs.filter(**{lookup: value})
                str(qs.query)  # force lookup/type validation now
            except (ValueError, TypeError, DjangoValidationError):
                raise serializers.ValidationError({param: f"Invalid value: {value!r}"})
        return qs


def _require_node_access(user, node: ResourceNodePlot):
    """COOP_MEMBER: own nodes only. REGIONAL_AUDITOR: own governorate. Others: unrestricted."""
    if user.role == Role.COOP_MEMBER and node.owner_id != user.id:
        raise PermissionDenied("You can only act on nodes you own.")
    if user.role == Role.REGIONAL_AUDITOR and node.coop.governorate != user.governorate:
        raise PermissionDenied("This node belongs to another governorate.")


# ============================================================================
# 4. Serializers
# ============================================================================
class CooperativeUnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = CooperativeUnit
        fields = "__all__"


class ResourceNodePlotSerializer(serializers.ModelSerializer):
    class Meta:
        model = ResourceNodePlot
        fields = "__all__"


class TelemetryReadingSerializer(serializers.ModelSerializer):
    class Meta:
        model = TelemetryReading
        fields = "__all__"


class SolarTelemetryReadingSerializer(serializers.ModelSerializer):
    class Meta:
        model = SolarTelemetryReading
        fields = "__all__"

    def validate_battery_soc_pct(self, v):
        if not 0 <= v <= 100:
            raise serializers.ValidationError("battery_soc_pct must be between 0 and 100.")
        return v

    def validate(self, attrs):
        for name in ("generation_kwh", "pump_load_kw", "irradiance_wm2", "feeder_load_pct"):
            if name in attrs and attrs[name] < 0:
                raise serializers.ValidationError({name: "Must be >= 0."})
        if attrs.get("voltage_v", 220.0) <= 0:
            raise serializers.ValidationError({"voltage_v": "Must be > 0."})
        return attrs


class AnomalyAndForecastEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnomalyAndForecastEvent
        fields = "__all__"


class SolarMLAnalysisEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = SolarMLAnalysisEvent
        fields = "__all__"


class OnChainZKReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = OnChainZKReceipt
        fields = "__all__"


class AgentLoopExecutionSerializer(serializers.ModelSerializer):
    zk_receipt = OnChainZKReceiptSerializer(read_only=True)

    class Meta:
        model = AgentLoopExecution
        fields = "__all__"


# ============================================================================
# 5. ViewSets
# ============================================================================
class CooperativeUnitViewSet(RoleGatedMixin, GovernorateScopedMixin, QueryParamFilterMixin,
                             viewsets.ModelViewSet):
    queryset = CooperativeUnit.objects.all().order_by("-created_at")
    serializer_class = CooperativeUnitSerializer
    governorate_lookup = "governorate"
    filter_fields = {"governorate": "governorate", "track_domain": "track_domain"}


class ResourceNodePlotViewSet(RoleGatedMixin, GovernorateScopedMixin, QueryParamFilterMixin,
                              viewsets.ModelViewSet):
    queryset = ResourceNodePlot.objects.select_related("coop").order_by("node_code")
    serializer_class = ResourceNodePlotSerializer
    governorate_lookup = "coop__governorate"
    filter_fields = {"coop": "coop_id", "node_code": "node_code", "governorate": "coop__governorate"}


class OwnedNodeIngestMixin:
    """Create: members may post for their own nodes; admins/agents for any. Update/delete: admin only."""
    permission_by_action = {"create": [IsCoopMember]}

    def perform_create(self, serializer):
        _require_node_access(self.request.user, serializer.validated_data["node"])
        serializer.save()


class TelemetryReadingViewSet(OwnedNodeIngestMixin, RoleGatedMixin, GovernorateScopedMixin,
                              QueryParamFilterMixin, viewsets.ModelViewSet):
    queryset = TelemetryReading.objects.select_related("node").order_by("-timestamp")
    serializer_class = TelemetryReadingSerializer
    governorate_lookup = "node__coop__governorate"
    filter_fields = {"node": "node_id", "node_code": "node__node_code", "metric_type": "metric_type",
                     "from": "timestamp__gte", "to": "timestamp__lte"}


class SolarTelemetryReadingViewSet(OwnedNodeIngestMixin, RoleGatedMixin, GovernorateScopedMixin,
                                   QueryParamFilterMixin, viewsets.ModelViewSet):
    queryset = SolarTelemetryReading.objects.select_related("node").order_by("-timestamp")
    serializer_class = SolarTelemetryReadingSerializer
    governorate_lookup = "node__coop__governorate"
    filter_fields = {"node": "node_id", "node_code": "node__node_code", "from": "timestamp__gte",
                     "to": "timestamp__lte", "is_known_anomaly": "is_known_anomaly"}


class AnomalyAndForecastEventViewSet(RoleGatedMixin, GovernorateScopedMixin, QueryParamFilterMixin,
                                     viewsets.ModelViewSet):
    queryset = AnomalyAndForecastEvent.objects.select_related("node").order_by("-detected_at")
    serializer_class = AnomalyAndForecastEventSerializer
    read_permission_classes = [IsRegionalAuditor]
    write_permission_classes = [IsAgentOrAdmin]
    governorate_lookup = "node__coop__governorate"
    filter_fields = {"node": "node_id", "node_code": "node__node_code", "severity": "severity",
                     "anomaly_type": "anomaly_type", "from": "detected_at__gte", "to": "detected_at__lte"}


class SolarMLAnalysisEventViewSet(RoleGatedMixin, GovernorateScopedMixin, QueryParamFilterMixin,
                                  viewsets.ReadOnlyModelViewSet):
    queryset = SolarMLAnalysisEvent.objects.select_related("node").order_by("-analyzed_at")
    serializer_class = SolarMLAnalysisEventSerializer
    read_permission_classes = [IsRegionalAuditor]
    governorate_lookup = "node__coop__governorate"
    filter_fields = {"node": "node_id", "node_code": "node__node_code", "severity": "severity",
                     "is_anomaly": "is_anomaly"}


class AgentLoopExecutionViewSet(RoleGatedMixin, GovernorateScopedMixin, QueryParamFilterMixin,
                                viewsets.ReadOnlyModelViewSet):
    queryset = AgentLoopExecution.objects.select_related("zk_receipt", "node").order_by("-created_at")
    serializer_class = AgentLoopExecutionSerializer
    read_permission_classes = [IsRegionalAuditor]
    governorate_lookup = "node__coop__governorate"
    filter_fields = {"thread_id": "thread_id", "node_code": "node__node_code",
                     "trigger_source": "trigger_source"}


class OnChainZKReceiptViewSet(RoleGatedMixin, QueryParamFilterMixin, viewsets.ReadOnlyModelViewSet):
    """Receipts only hold salted commitments and public inputs, so every stakeholder may verify them."""
    queryset = OnChainZKReceipt.objects.select_related("agent_execution__node__coop").order_by("-block_number")
    serializer_class = OnChainZKReceiptSerializer
    permission_by_action = {"verify": [IsRegionalAuditor]}
    filter_fields = {"tx_hash": "tx_hash", "network_name": "network_name",
                     "thread_id": "agent_execution__thread_id",
                     "is_verified_on_chain": "is_verified_on_chain"}

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        """POST /api/v1/zk-receipts/<id>/verify/  (auditors / admins): selective disclosure.
        The server rebuilds the private witness (node code, salt) and asks TuniSovereignLedger.verifyDisclosure
        to recompute the commitment on-chain. In Track 7 the anchored cap IS the window's metered total,
        so reading == max_quota_units."""
        from agent.settlement import verify_on_chain

        receipt = self.get_object()
        node = receipt.agent_execution.node
        if node is None:
            return Response({"detail": "Execution has no node; witness cannot be rebuilt."},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        _require_node_access(request.user, node)
        pub = receipt.public_inputs_json or {}
        try:
            allocated, cap = float(pub["allocated_units"]), float(pub["max_quota_units"])
        except (KeyError, TypeError, ValueError):
            return Response({"detail": "Receipt has no public inputs to verify against."},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        result = verify_on_chain(receipt.zk_commitment_hash, node.node_code, cap, allocated, cap,
                                 receipt.agent_execution.thread_id)
        return Response({"receipt_id": receipt.pk, "tx_hash": receipt.tx_hash,
                         "commitment": receipt.zk_commitment_hash, **result})


# ============================================================================
# 6. Registration
# ============================================================================
class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, validators=[validate_password])

    class Meta:
        model = StakeholderUser
        fields = ("username", "password", "email", "governorate", "wallet_address", "preferred_dialect")
        extra_kwargs = {"wallet_address": {"required": False, "allow_null": True, "allow_blank": True}}

    def validate_wallet_address(self, value):
        if value and not WALLET_RE.match(value):
            raise serializers.ValidationError("Must be a 0x-prefixed 40-hex-character address.")
        return value

    def create(self, validated_data):
        # The role is NEVER taken from the request: self-registration always yields a COOP_MEMBER.
        return StakeholderUser.objects.create_user(role=Role.COOP_MEMBER, **validated_data)


class RegisterView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes: list = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "register"

    def post(self, request):
        ser = RegisterSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = ser.save()
        token = SovereignTokenObtainPairSerializer.get_token(user)
        return Response({
            "user": {"id": user.id, "username": user.username, "role": user.role,
                     "governorate": user.governorate, "wallet_address": user.wallet_address},
            "refresh": str(token), "access": str(token.access_token),
        }, status=status.HTTP_201_CREATED)


# ============================================================================
# 7. Agent trigger webhook (authenticated, validated)
# ============================================================================
class AgentIntentSerializer(serializers.Serializer):
    node_code = serializers.CharField(max_length=32)
    darja_input = serializers.CharField(required=False, allow_blank=True, max_length=1000, default="")
    claimed_green_kwh = serializers.FloatField(required=False, min_value=0)
    thread_id = serializers.CharField(required=False, max_length=64)


@api_view(["POST"])
@permission_classes([IsCoopMember])
def darja_intent_webhook(request):
    """
    POST /api/v1/darja-intent/
    Runs the stateful LangGraph loop (anomaly check -> forecast -> MCP policy -> pump schedule ->
    policy gate -> ZK green-kWh proof -> on-chain settlement) for one node using its stored telemetry.
    Optional `darja_input` (Tunisian Darja text) is parsed for the governorate / urgency.
    """
    from agent.runner import InsufficientTelemetry, build_state_for_node, run_agent, summarize_run

    ser = AgentIntentSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data

    node = get_object_or_404(ResourceNodePlot.objects.select_related("coop"), node_code=data["node_code"])
    _require_node_access(request.user, node)
    if data.get("thread_id") and AgentLoopExecution.objects.filter(thread_id=data["thread_id"]).exists():
        return Response({"detail": "thread_id already used; every agent run needs a unique thread_id."},
                        status=status.HTTP_409_CONFLICT)

    try:
        state = build_state_for_node(
            node, thread_id=data.get("thread_id") or f"api-{uuid.uuid4().hex[:8]}",
            darja_input=data["darja_input"], claimed_green_kwh=data.get("claimed_green_kwh"))
    except InsufficientTelemetry as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

    final_state, execution = run_agent(state, trigger_source="api")
    return Response(summarize_run(final_state, execution), status=status.HTTP_200_OK)
