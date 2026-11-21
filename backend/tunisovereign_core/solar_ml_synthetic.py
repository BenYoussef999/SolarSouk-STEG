"""Reproducible synthetic SolarSouk-STEG telemetry (10-minute intervals)."""
import numpy as np
import pandas as pd


def generate_solar_dataset(days: int = 14, seed: int = 42, inject_anomalies: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n = days * 24 * 6
    ts = pd.date_range("2026-07-01", periods=n, freq="10min")
    hour = ts.hour.to_numpy() + ts.minute.to_numpy() / 60.0
    daylight = np.maximum(0.0, np.sin(np.pi * (hour - 6.0) / 12.0))
    irradiance = np.maximum(0.0, 850.0 * daylight + rng.normal(0, 22, n))
    generation = np.maximum(0.0, 0.82 * irradiance / 1000.0 * 18.0 + rng.normal(0, 0.22, n))
    pump_schedule = ((hour >= 10) & (hour < 15)).astype(float)
    pump_load = np.maximum(0.2, 2.0 + 5.0 * pump_schedule + rng.normal(0, 0.35, n))
    battery = np.clip(58 + 20 * np.sin(2 * np.pi * (hour - 8) / 24) + rng.normal(0, 2.0, n), 12, 98)
    voltage = 220 + rng.normal(0, 1.7, n)
    feeder = np.clip(45 + 28 * pump_schedule + 8 * (1 - daylight) + rng.normal(0, 3, n), 5, 90)
    label = np.zeros(n, dtype=int)
    event_type = np.full(n, "", dtype=object)

    if inject_anomalies and n > 300:
        # Feeder overload during a low-irradiance evening period (Track 07 critical case).
        evening_candidates = np.flatnonzero((ts.hour.to_numpy() >= 17) & (ts.hour.to_numpy() <= 22))
        second_evening = int(evening_candidates[np.searchsorted(evening_candidates, int(n * 0.68))])
        for start in (int(n * 0.28), second_evening):
            idx = np.arange(start, min(start + 6, n))
            feeder[idx] = 96.0 + rng.normal(0, 0.8, len(idx))
            irradiance[idx] = 45.0 + rng.normal(0, 5, len(idx))
            pump_load[idx] += 2.0
            label[idx] = 1
            event_type[idx] = "EVENING_FEEDER_OVERLOAD"
        # Voltage excursions outside the stated 220 V +/- 6% operating band.
        start = int(n * 0.48)
        idx = np.arange(start, min(start + 4, n))
        voltage[idx] = 246.0 + rng.normal(0, 1, len(idx))
        label[idx] = 1
        event_type[idx] = "VOLTAGE_OUT_OF_RANGE"
        # An unusual pump-load surge.
        start = int(n * 0.82)
        idx = np.arange(start, min(start + 5, n))
        pump_load[idx] += 6.0
        label[idx] = 1
        event_type[idx] = "PUMP_LOAD_SURGE"

    return pd.DataFrame({
        "timestamp": ts,
        "generation_kwh": generation,
        "battery_soc_pct": battery,
        "pump_load_kw": pump_load,
        "irradiance_wm2": irradiance,
        "voltage_v": voltage,
        "feeder_load_pct": feeder,
        "label": label,
        "event_type": event_type,
    })
