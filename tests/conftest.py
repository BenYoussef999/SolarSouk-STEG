"""Shared fixtures for the Django-backed tests (in-memory SQLite, no Postgres/Docker)."""
from datetime import datetime, timedelta, timezone as dt_tz
from types import SimpleNamespace

import pytest
from django.core.cache import cache

from backend.tunisovereign_core.models import (
    CooperativeUnit, ResourceNodePlot, SolarTelemetryReading, StakeholderUser,
)

PASSWORD = "Str0ng!Pass-2026"
Role = StakeholderUser.Role


@pytest.fixture(autouse=True)
def _clear_throttle_cache():
    cache.clear()


@pytest.fixture
def world(db):
    """Two governorates (Tozeur, Kebili), one node each, one user per role."""
    U = StakeholderUser.objects
    admin = U.create_user("admin", password=PASSWORD, role=Role.NATIONAL_ADMIN, governorate="Tunis")
    agent = U.create_user("agent", password=PASSWORD, role=Role.AGENT_SERVICE, governorate="Tunis")
    farmer_toz = U.create_user("farmer_toz", password=PASSWORD, role=Role.COOP_MEMBER, governorate="Tozeur",
                               wallet_address="0x" + "ab" * 20)
    farmer_keb = U.create_user("farmer_keb", password=PASSWORD, role=Role.COOP_MEMBER, governorate="Kebili")
    auditor_toz = U.create_user("auditor_toz", password=PASSWORD, role=Role.REGIONAL_AUDITOR,
                                governorate="Tozeur")
    coop_toz = CooperativeUnit.objects.create(name="Tozeur Solar Co-op", governorate="Tozeur",
                                              daily_quota_limit=5000, track_domain="Track_07_SolarSouk_STEG")
    coop_keb = CooperativeUnit.objects.create(name="Kebili Solar Co-op", governorate="Kebili",
                                              daily_quota_limit=4000, track_domain="Track_07_SolarSouk_STEG")
    node_toz = ResourceNodePlot.objects.create(coop=coop_toz, owner=farmer_toz, node_code="TOZ-SOLAR-01",
                                               crop_or_sector_type="Agrivoltaic")
    node_keb = ResourceNodePlot.objects.create(coop=coop_keb, owner=farmer_keb, node_code="KEB-SOLAR-01",
                                               crop_or_sector_type="Agrivoltaic")
    return SimpleNamespace(admin=admin, agent=agent, farmer_toz=farmer_toz, farmer_keb=farmer_keb,
                           auditor_toz=auditor_toz, coop_toz=coop_toz, coop_keb=coop_keb,
                           node_toz=node_toz, node_keb=node_keb)


@pytest.fixture
def api(db):
    from rest_framework.test import APIClient
    return APIClient()


def make_solar_rows(node, n=72, end=None, **overrides):
    """n consecutive 10-minute rows ending at `end` (default: a fixed noon, local time ~13:00)."""
    end = end or datetime(2026, 7, 10, 12, 0, tzinfo=dt_tz.utc)
    rows = []
    for i in range(n):
        ts = end - timedelta(minutes=10 * (n - 1 - i))
        vals = dict(generation_kwh=8.0, battery_soc_pct=60.0, pump_load_kw=6.0, irradiance_wm2=800.0,
                    voltage_v=220.0, feeder_load_pct=50.0)
        vals.update(overrides)
        rows.append(SolarTelemetryReading(node=node, timestamp=ts, **vals))
    return SolarTelemetryReading.objects.bulk_create(rows)
