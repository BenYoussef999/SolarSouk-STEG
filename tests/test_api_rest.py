"""REST layer: registration, JWT claims, role-based access, scoping, filtering, validation."""
import jwt
import pytest

from backend.tunisovereign_core.models import (
    AnomalyAndForecastEvent, CooperativeUnit, SolarTelemetryReading,
)
from tests.conftest import PASSWORD

REG = {"username": "newbie", "password": "Str0ng!Pass-2026", "governorate": "Tozeur"}


def login(api, username):
    r = api.post("/api/auth/login/", {"username": username, "password": PASSWORD}, format="json")
    assert r.status_code == 200, r.content
    return r.json()["access"]


def as_user(api, user):
    api.force_authenticate(user)
    return api


# ---------------------------------------------------------------- registration
def test_register_creates_coop_member_and_returns_tokens(api):
    r = api.post("/api/auth/register/", REG, format="json")
    assert r.status_code == 201
    body = r.json()
    assert body["user"]["role"] == "COOP_MEMBER" and body["access"] and body["refresh"]
    claims = jwt.decode(body["access"], options={"verify_signature": False})
    assert claims["role"] == "COOP_MEMBER" and claims["governorate"] == "Tozeur"


def test_register_cannot_choose_a_privileged_role(api):
    r = api.post("/api/auth/register/", {**REG, "role": "NATIONAL_ADMIN"}, format="json")
    assert r.status_code == 201 and r.json()["user"]["role"] == "COOP_MEMBER"


@pytest.mark.parametrize("patch", [{"password": "123"}, {"password": "password"},
                                   {"wallet_address": "not-a-wallet"}, {"username": ""}])
def test_register_rejects_bad_input(api, patch):
    assert api.post("/api/auth/register/", {**REG, **patch}, format="json").status_code == 400


def test_register_rejects_duplicate_username(api, world):
    assert api.post("/api/auth/register/", {**REG, "username": "admin"}, format="json").status_code == 400


def test_register_accepts_valid_wallet(api):
    r = api.post("/api/auth/register/", {**REG, "wallet_address": "0x" + "1f" * 20}, format="json")
    assert r.status_code == 201


# ---------------------------------------------------------------- JWT
def test_login_token_carries_role_governorate_wallet(api, world):
    tok = login(api, "farmer_toz")
    claims = jwt.decode(tok, options={"verify_signature": False})
    assert claims["role"] == "COOP_MEMBER" and claims["governorate"] == "Tozeur"
    assert claims["wallet_address"] == "0x" + "ab" * 20


def test_refresh_endpoint_issues_new_access_token(api, world):
    r = api.post("/api/auth/login/", {"username": "admin", "password": PASSWORD}, format="json").json()
    r2 = api.post("/api/auth/refresh/", {"refresh": r["refresh"]}, format="json")
    assert r2.status_code == 200 and r2.json()["access"]


def test_wrong_password_is_rejected(api, world):
    assert api.post("/api/auth/login/", {"username": "admin", "password": "nope"}, format="json").status_code == 401


def test_every_endpoint_requires_a_token(api, world):
    for url in ("cooperatives", "nodes", "telemetry", "solar-telemetry", "anomalies",
                "solar-analyses", "agent-executions", "zk-receipts"):
        assert api.get(f"/api/v1/{url}/").status_code == 401, url


def test_bearer_token_works_end_to_end(api, world):
    tok = login(api, "farmer_toz")
    r = api.get("/api/v1/cooperatives/", HTTP_AUTHORIZATION=f"Bearer {tok}")
    assert r.status_code == 200


# ---------------------------------------------------------------- scoping, pagination, filtering
def test_member_sees_only_own_governorate_admin_sees_all(api, world):
    as_user(api, world.farmer_toz)
    names = [c["name"] for c in api.get("/api/v1/cooperatives/").json()["results"]]
    assert names == ["Tozeur Solar Co-op"]
    as_user(api, world.admin)
    assert api.get("/api/v1/cooperatives/").json()["count"] == 2


def test_filtering_by_governorate(api, world):
    as_user(api, world.admin)
    r = api.get("/api/v1/cooperatives/?governorate=Kebili").json()
    assert r["count"] == 1 and r["results"][0]["name"] == "Kebili Solar Co-op"


@pytest.mark.parametrize("url", ["/api/v1/nodes/?coop=not-a-uuid",
                                 "/api/v1/solar-telemetry/?from=not-a-date",
                                 "/api/v1/telemetry/?node=abc"])
def test_bad_filter_values_return_400_not_500(api, world, url):
    as_user(api, world.admin)
    assert api.get(url).status_code == 400


def test_unknown_filter_values_just_return_nothing(api, world):
    as_user(api, world.admin)
    assert api.get("/api/v1/anomalies/?severity=NOPE").json()["count"] == 0


# ---------------------------------------------------------------- write permissions
def test_member_cannot_create_modify_or_delete_cooperatives(api, world):
    as_user(api, world.farmer_toz)
    body = {"name": "evil", "governorate": "Tozeur", "daily_quota_limit": 999999}
    assert api.post("/api/v1/cooperatives/", body, format="json").status_code == 403
    assert api.delete(f"/api/v1/cooperatives/{world.coop_toz.id}/").status_code == 403
    assert api.patch(f"/api/v1/cooperatives/{world.coop_toz.id}/", {"daily_quota_limit": 1}, format="json").status_code == 403
    assert CooperativeUnit.objects.count() == 2


def test_admin_can_manage_cooperatives(api, world):
    as_user(api, world.admin)
    r = api.post("/api/v1/cooperatives/", {"name": "New", "governorate": "Sfax", "daily_quota_limit": 10}, format="json")
    assert r.status_code == 201
    assert api.delete(f"/api/v1/cooperatives/{r.json()['id']}/").status_code == 204


SOLAR = {"timestamp": "2026-07-10T12:00:00Z", "generation_kwh": 8.5, "battery_soc_pct": 60,
         "pump_load_kw": 6, "irradiance_wm2": 800, "voltage_v": 220, "feeder_load_pct": 50}


def test_member_posts_telemetry_for_own_node_only(api, world):
    as_user(api, world.farmer_toz)
    assert api.post("/api/v1/solar-telemetry/", {**SOLAR, "node": world.node_toz.id}, format="json").status_code == 201
    assert api.post("/api/v1/solar-telemetry/", {**SOLAR, "node": world.node_keb.id}, format="json").status_code == 403


def test_auditor_cannot_post_telemetry_for_another_governorate(api, world):
    as_user(api, world.auditor_toz)
    assert api.post("/api/v1/solar-telemetry/", {**SOLAR, "node": world.node_keb.id}, format="json").status_code == 403


@pytest.mark.parametrize("patch", [{"battery_soc_pct": 140}, {"generation_kwh": -1}, {"voltage_v": 0}])
def test_solar_telemetry_validation(api, world, patch):
    as_user(api, world.admin)
    r = api.post("/api/v1/solar-telemetry/", {**SOLAR, "node": world.node_toz.id, **patch}, format="json")
    assert r.status_code == 400


def test_duplicate_node_timestamp_is_rejected(api, world):
    as_user(api, world.admin)
    body = {**SOLAR, "node": world.node_toz.id}
    assert api.post("/api/v1/solar-telemetry/", body, format="json").status_code == 201
    assert api.post("/api/v1/solar-telemetry/", body, format="json").status_code == 400
    assert SolarTelemetryReading.objects.count() == 1


def test_member_cannot_modify_or_delete_telemetry(api, world):
    as_user(api, world.farmer_toz)
    r = api.post("/api/v1/solar-telemetry/", {**SOLAR, "node": world.node_toz.id}, format="json")
    assert api.delete(f"/api/v1/solar-telemetry/{r.json()['id']}/").status_code == 403


def test_anomalies_need_auditor_role_and_are_scoped(api, world):
    for node in (world.node_toz, world.node_keb):
        AnomalyAndForecastEvent.objects.create(node=node, anomaly_type="X", severity="CRITICAL",
                                               isolation_forest_score=0.5)
    as_user(api, world.farmer_toz)
    assert api.get("/api/v1/anomalies/").status_code == 403
    as_user(api, world.auditor_toz)
    assert api.get("/api/v1/anomalies/").json()["count"] == 1
    as_user(api, world.admin)
    assert api.get("/api/v1/anomalies/").json()["count"] == 2


def test_only_agent_or_admin_can_write_anomalies(api, world):
    body = {"node": world.node_toz.id, "anomaly_type": "X", "severity": "LOW", "isolation_forest_score": 0.1}
    as_user(api, world.auditor_toz)
    assert api.post("/api/v1/anomalies/", body, format="json").status_code == 403
    as_user(api, world.agent)
    assert api.post("/api/v1/anomalies/", body, format="json").status_code == 201


def test_zk_receipts_are_read_only(api, world):
    as_user(api, world.farmer_toz)
    assert api.get("/api/v1/zk-receipts/").status_code == 200
    assert api.post("/api/v1/zk-receipts/", {}, format="json").status_code == 403   # members: no writes
    as_user(api, world.admin)
    assert api.post("/api/v1/zk-receipts/", {}, format="json").status_code == 405   # nobody: read-only endpoint
