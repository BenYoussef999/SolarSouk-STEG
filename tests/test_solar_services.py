"""Django adapters around the solar ML: windows are relative to the latest reading."""
from datetime import datetime, timedelta, timezone

from backend.tunisovereign_core.models import SolarMLAnalysisEvent, SolarTelemetryReading
from backend.tunisovereign_core.solar_ml_services import (
    analyze_solar_node, detect_recent_anomalies, recent_solar_rows,
)
from tests.conftest import make_solar_rows

END = datetime(2026, 7, 10, 12, 0, tzinfo=timezone.utc)


def test_window_is_measured_back_from_the_latest_reading_not_the_wall_clock(world):
    make_solar_rows(world.node_toz, n=300, end=END)            # 50 hours of data, years in the past
    rows = recent_solar_rows(world.node_toz, hours=12)
    assert len(rows) == 73                                      # 12 h * 6 + the latest reading
    assert rows[-1]["timestamp"] == END and rows[0]["timestamp"] == END - timedelta(hours=12)


def test_no_rows_gives_empty_window(world):
    assert recent_solar_rows(world.node_toz) == []


def test_analyze_persists_an_event_with_a_forecast(world):
    make_solar_rows(world.node_toz, n=72, end=END)
    ev = analyze_solar_node(world.node_toz, horizon_steps=6)
    assert isinstance(ev, SolarMLAnalysisEvent) and len(ev.forecast_json) == 6
    assert SolarMLAnalysisEvent.objects.filter(node=world.node_toz).count() == 1


def test_too_little_data_returns_none(world):
    make_solar_rows(world.node_toz, n=10, end=END)
    assert analyze_solar_node(world.node_toz) is None


def test_detect_recent_anomalies_finds_a_voltage_excursion_anywhere_in_the_batch(world):
    make_solar_rows(world.node_toz, n=72, end=END)
    bad = SolarTelemetryReading.objects.filter(node=world.node_toz).order_by("timestamp")[40:43]
    SolarTelemetryReading.objects.filter(pk__in=[r.pk for r in bad]).update(voltage_v=246.0)  # mid-stream
    found = detect_recent_anomalies(world.node_toz, since=END - timedelta(hours=6))
    assert found["severity"] == "CRITICAL" and "VOLTAGE_OUT_OF_RANGE" in found["anomaly_type"]
    assert found["count"] == 3


def test_detect_ignores_anomalies_before_the_batch_start(world):
    make_solar_rows(world.node_toz, n=72, end=END)
    old = SolarTelemetryReading.objects.filter(node=world.node_toz).order_by("timestamp")[5]
    SolarTelemetryReading.objects.filter(pk=old.pk).update(voltage_v=246.0)
    assert detect_recent_anomalies(world.node_toz, since=END - timedelta(hours=1)) is None


def test_clean_data_has_no_anomaly(world):
    make_solar_rows(world.node_toz, n=72, end=END)
    assert detect_recent_anomalies(world.node_toz, since=END - timedelta(hours=12)) is None
