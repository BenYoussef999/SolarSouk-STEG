"""Reproducible synthetic SolarSouk-STEG telemetry (hourly samples).

The generated labels are benchmark ground truth, not production labels.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def generate_solar_dataset(days: int = 45, seed: int = 42, n_events: int = 12) -> pd.DataFrame:
    """Return hourly solar, battery, pump, grid and electrical telemetry.

    Columns: timestamp, solar_generation_kwh, battery_soc_pct, pump_load_kw,
    irradiance_wm2, grid_load_kw, feeder_load_pct, voltage_v, label, event_type.
    Injected critical events are evening feeder overloads under low irradiance;
    some events also include abnormal feeder voltage.
    """
    if days < 3:
        raise ValueError("days must be at least 3")
    rng = np.random.default_rng(seed)
    timestamps = pd.date_range("2026-06-01", periods=days * 24, freq="h")
    hour = timestamps.hour.to_numpy()
    day_index = np.arange(len(timestamps)) / 24.0

    daylight = np.maximum(0.0, np.sin(np.pi * (hour - 6) / 12.0))
    cloud_factor = np.clip(0.88 + 0.10 * np.sin(day_index / 3.2) + rng.normal(0, 0.045, len(hour)), 0.55, 1.05)
    irradiance = np.clip(900.0 * daylight * cloud_factor + rng.normal(0, 12, len(hour)), 0, 1000)
    generation = np.clip(irradiance / 1000.0 * 42.0 + rng.normal(0, 0.8, len(hour)), 0, None)

    # Pumps are preferentially scheduled during the solar production window.
    normal_pump = np.where((hour >= 10) & (hour < 15), 17.0,
                  np.where((hour >= 6) & (hour < 9), 7.0,
                  np.where((hour >= 17) & (hour < 21), 11.0, 3.0)))
    pump_load = np.clip(normal_pump + rng.normal(0, 1.4, len(hour)), 0, None)
    base_load = 18.0 + 2.5 * np.sin(2 * np.pi * (hour - 8) / 24) + rng.normal(0, 1.0, len(hour))
    grid_load = np.clip(base_load + pump_load - generation * 0.20, 5, None)
    feeder_pct = np.clip(48.0 + grid_load * 1.25 + rng.normal(0, 2.0, len(hour)), 20, 90)

    battery = np.empty(len(hour), dtype=float)
    battery[0] = 62.0
    for i in range(1, len(hour)):
        charge = max(0.0, generation[i - 1] - pump_load[i - 1] - 5.0) * 0.75
        discharge = max(0.0, pump_load[i - 1] - generation[i - 1]) * 0.55
        battery[i] = np.clip(battery[i - 1] + charge - discharge + rng.normal(0, 0.7), 8, 98)

    voltage = 220.0 - np.maximum(0, feeder_pct - 70) * 0.12 + rng.normal(0, 1.1, len(hour))
    label = np.zeros(len(hour), dtype=int)
    event_type = np.full(len(hour), "", dtype=object)

    # Inject events only in the evening, when solar irradiance is naturally low.
    eligible = np.flatnonzero((hour >= 18) & (hour <= 21))
    if n_events and len(eligible):
        chosen = rng.choice(eligible, size=min(n_events, len(eligible)), replace=False)
        for j, idx in enumerate(chosen):
            feeder_pct[idx] = rng.uniform(93.0, 99.0)
            grid_load[idx] += rng.uniform(12.0, 22.0)
            voltage[idx] = rng.choice([-1, 1]) * rng.uniform(7.0, 13.0) + 220.0
            pump_load[idx] += rng.uniform(8.0, 15.0)
            label[idx] = 1
            event_type[idx] = "evening_low_irradiance_feeder_overload"

    return pd.DataFrame({
        "timestamp": timestamps,
        "solar_generation_kwh": generation,
        "battery_soc_pct": battery,
        "pump_load_kw": pump_load,
        "irradiance_wm2": irradiance,
        "grid_load_kw": grid_load,
        "feeder_load_pct": feeder_pct,
        "voltage_v": voltage,
        "label": label,
        "event_type": event_type,
    })
