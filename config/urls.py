from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from strawberry.django.views import GraphQLView

from backend.tunisovereign_core.api_rest import (
    AnomalyAndForecastEventViewSet,
    CooperativeUnitViewSet,
    OnChainZKReceiptViewSet,
    SovereignTokenObtainPairView,
    TelemetryReadingViewSet,
    darja_intent_webhook,
)
from backend.tunisovereign_core.schema_graphql import schema

router = DefaultRouter()
router.register("cooperatives", CooperativeUnitViewSet, basename="cooperatives")
router.register("telemetry", TelemetryReadingViewSet, basename="telemetry")
router.register("anomalies", AnomalyAndForecastEventViewSet, basename="anomalies")
router.register("zk-receipts", OnChainZKReceiptViewSet, basename="zk-receipts")

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/auth/login/", SovereignTokenObtainPairView.as_view()),
    path("api/auth/refresh/", TokenRefreshView.as_view()),
    path("api/v1/darja-intent/", darja_intent_webhook),
    path("api/v1/", include(router.urls)),
    path("graphql/", GraphQLView.as_view(schema=schema)),
]
