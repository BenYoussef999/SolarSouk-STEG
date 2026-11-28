from datetime import datetime

import pytest

from grpc_service.signing import verify
from simulator.tunisian_simulator import (
    METRICS, SOLAR_NODES, build_packets, build_series, default_end_local,
)

NOON = datetime(2026, 7, 10, 12, 0)
NODE = {"node_code": "TOZ-SOLAR-01", "governorate": "Tozeur"}


def test_node_codes_fit_the_model_field():
    assert all(len(n["node_code"]) <= 32 for n in SOLAR_NODES) and len(SOLAR_NODES) == 4


def test_series_is_ten_minute_resolution_and_ends_where_asked():
    s = build_series(1, NOON, hours=6)
    assert len(s) == 36 and s["ts_local"].iloc[-1] == NOON
    assert (s["ts_local"].diff().dropna() == s["ts_local"].iloc[1] - s["ts_local"].iloc[0]).all()


def test_series_follows_the_sun():
    noon = build_series(1, NOON, hours=1)["generation_kwh"].mean()
    night = build_series(1, datetime(2026, 7, 10, 2, 0), hours=1)["generation_kwh"].mean()
    assert noon > 5 and night < 1


def test_series_is_reproducible():
    assert build_series(5, NOON).equals(build_series(5, NOON))


def test_voltage_scenario_injects_labelled_out_of_band_readings():
    s = build_series(1, NOON, scenario="voltage")
    assert s["label"].sum() == 3 and (s.loc[s["label"] == 1, "voltage_v"] > 233.2).all()


def test_evening_overload_scenario_meets_the_track07_rule():
    end = default_end_local("evening-overload")
    assert (end.hour, end.minute) == (19, 30)
    s = build_series(1, end, scenario="evening-overload")
    bad = s[s["label"] == 1]
    assert len(bad) == 4 and (bad["feeder_load_pct"] > 92).all() and (bad["irradiance_wm2"] < 150).all()


def test_unknown_scenario_is_rejected():
    with pytest.raises(ValueError):
        build_series(1, NOON, scenario="meteor")


def test_packets_are_complete_signed_and_utc():
    packets = build_packets(NODE, build_series(1, NOON, hours=1))
    assert len(packets) == 6 * len(METRICS)
    p = packets[0]
    assert verify(p["node_code"], p["governorate"], p["metric_type"], p["value"], p["iso_timestamp"],
                  p["signature_hmac"])
    assert p["iso_timestamp"].endswith("+00:00")
    assert not verify(p["node_code"], p["governorate"], p["metric_type"], p["value"] + 1,
                      p["iso_timestamp"], p["signature_hmac"])
