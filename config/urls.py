from django.urls import path

from backend.tunisovereign_core.api_rest import darja_intent_webhook

urlpatterns = [
    path("api/v1/darja-intent/", darja_intent_webhook),
]
