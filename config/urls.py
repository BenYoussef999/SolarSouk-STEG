from django.contrib import admin
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from backend.tunisovereign_core.api_rest import (
    AgentLoopExecutionViewSet,
    AnomalyAndForecastEventViewSet,
    CooperativeUnitViewSet,
    OnChainZKReceiptViewSet,
    RegisterView,
    ResourceNodePlotViewSet,
    SolarMLAnalysisEventViewSet,
    SolarTelemetryReadingViewSet,
    SovereignTokenObtainPairView,
    TelemetryReadingViewSet,
    darja_intent_webhook,
)
from backend.tunisovereign_core.n8n_bridge import external_context
from backend.tunisovereign_core.sse import stream_events
from backend.tunisovereign_core.ui import asset, page
from backend.tunisovereign_core.schema_graphql import AuthenticatedGraphQLView, schema

router = DefaultRouter()
router.register("cooperatives", CooperativeUnitViewSet, basename="cooperatives")
router.register("nodes", ResourceNodePlotViewSet, basename="nodes")
router.register("telemetry", TelemetryReadingViewSet, basename="telemetry")
router.register("solar-telemetry", SolarTelemetryReadingViewSet, basename="solar-telemetry")
router.register("anomalies", AnomalyAndForecastEventViewSet, basename="anomalies")
router.register("solar-analyses", SolarMLAnalysisEventViewSet, basename="solar-analyses")
router.register("agent-executions", AgentLoopExecutionViewSet, basename="agent-executions")
router.register("zk-receipts", OnChainZKReceiptViewSet, basename="zk-receipts")

urlpatterns = [
    path("", page("user.html")),
    path("console/", page("console.html")),
    path("ui/<str:name>", asset),
    path("admin/", admin.site.urls),
    path("api/auth/register/", RegisterView.as_view()),
    path("api/auth/login/", SovereignTokenObtainPairView.as_view()),
    path("api/auth/refresh/", TokenRefreshView.as_view()),
    path("api/v1/darja-intent/", darja_intent_webhook),
    path("api/v1/external-context/", external_context),
    path("api/v1/stream/", stream_events),
    path("api/v1/", include(router.urls)),
    path("graphql/", csrf_exempt(AuthenticatedGraphQLView.as_view(schema=schema))),
]
