"""
Track 07 solar micro-grid telemetry simulator -> gRPC client.

Generates diurnal inverter generation, irradiance, battery SoC, irrigation-pump load, voltage and
feeder load for four Tunisian governorates, signs every packet (HMAC-SHA256) and streams them to
the Django gRPC service. Scenarios inject reproducible, labelled anomalies:

  normal             clean telemetry
  voltage            last readings leave the 220 V +/-6 % band
  evening-overload   evening (19:30 local) low-irradiance feeder overload > 92 %

Examples (server running via `python manage.py rungrpc`, nodes created via `python manage.py seed_demo`):
  python -m simulator.tunisian_simulator --scenario normal
  python -m simulator.tunisian_simulator --scenario evening-overload --nodes 1
  python -m simulator.tunisian_simulator --dry-run
"""
import argparse
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset

TUNIS = ZoneInfo("Africa/Tunis")
UTC = ZoneInfo("UTC")

SOLAR_NODES = [
    {"node_code": "TOZ-NEFTA-SOLAR-01", "governorate": "Tozeur", "sector": "Agrivoltaic oasis pumping"},
    {"node_code": "KEB-DOUZ-SOLAR-02", "governorate": "Kebili", "sector": "Rooftop solar + irrigation"},
    {"node_code": "TAT-GHOMR-SOLAR-03", "governorate": "Tataouine", "sector": "Rooftop solar + irrigation"},
    {"node_code": "SFX-SKHIRA-SOLAR-04", "governorate": "Sfax", "sector": "SME rooftop solar"},
]
METRICS = {"GENERATION_KWH": "generation_kwh", "BATTERY_SOC_PCT": "battery_soc_pct",
           "PUMP_LOAD_KW": "pump_load_kw", "IRRADIANCE_WM2": "irradiance_wm2",
           "VOLTAGE_V": "voltage_v", "FEEDER_LOAD_PCT": "feeder_load_pct"}
SCENARIOS = ("normal", "voltage", "evening-overload")
STEP_MIN = 10


def default_end_local(scenario: str, now: datetime | None = None) -> datetime:
    """Naive Tunis local time the series ends at."""
    now = (now or datetime.now(TUNIS)).astimezone(TUNIS).replace(tzinfo=None)
    if scenario == "evening-overload":  # the rule only applies 17:00-22:59 local
        return now.replace(hour=19, minute=30, second=0, microsecond=0)
    return now.replace(minute=now.minute // STEP_MIN * STEP_MIN, second=0, microsecond=0)


def build_series(seed: int, end_local: datetime, hours: int = 12, scenario: str = "normal"):
    """`hours` of 10-minute readings ending at `end_local`, with the scenario's anomaly on the last rows.
    Returns a DataFrame with columns: ts_local, + the six metrics, + label."""
    if scenario not in SCENARIOS:
        raise ValueError(f"scenario must be one of {SCENARIOS}")
    n = hours * 60 // STEP_MIN
    df = generate_solar_dataset(days=3, seed=seed, inject_anomalies=False)
    end_idx = 288 + end_local.hour * 6 + end_local.minute // STEP_MIN      # day 3, same time of day
    out = df.iloc[end_idx - n + 1:end_idx + 1].copy().reset_index(drop=True)
    out["ts_local"] = [end_local - timedelta(minutes=STEP_MIN * (n - 1 - i)) for i in range(n)]
    out["label"] = 0
    if scenario == "voltage":
        out.loc[out.index[-3:], "voltage_v"] = 246.0
        out.loc[out.index[-3:], "label"] = 1
    elif scenario == "evening-overload":
        last = out.index[-4:]
        out.loc[last, "feeder_load_pct"] = 96.0
        out.loc[last, "irradiance_wm2"] = 45.0
        out.loc[last, "pump_load_kw"] += 2.0
        out.loc[last, "label"] = 1
    return out[["ts_local", *METRICS.values(), "label"]]


def build_packets(node: dict, series) -> list[dict]:
    """One signed packet per (timestamp, metric), time-ordered."""
    from grpc_service.signing import sign
    packets = []
    for row in series.itertuples():
        iso = row.ts_local.replace(tzinfo=TUNIS).astimezone(UTC).isoformat()
        for metric, column in METRICS.items():
            value = round(float(getattr(row, column)), 4)
            packets.append({"node_code": node["node_code"], "governorate": node["governorate"],
                            "metric_type": metric, "value": value, "iso_timestamp": iso,
                            "signature_hmac": sign(node["node_code"], node["governorate"], metric, value, iso)})
    return packets


def stream(target: str, packets: list[dict]):
    """Client-streams the packets to the gRPC service and returns the IngestAck."""
    import grpc
    from grpc_service.proto_loader import load_stubs
    pb2, pb2_grpc = load_stubs()
    with grpc.insecure_channel(target) as channel:
        stub = pb2_grpc.TelemetryIngestServiceStub(channel)
        return stub.StreamTelemetry(iter(pb2.TelemetryPacket(**p) for p in packets), timeout=300)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", default=os.getenv("GRPC_TARGET", "localhost:50051"))
    ap.add_argument("--scenario", choices=SCENARIOS, default="normal")
    ap.add_argument("--hours", type=int, default=12)
    ap.add_argument("--nodes", type=int, default=len(SOLAR_NODES), help="how many of the 4 nodes to simulate")
    ap.add_argument("--dry-run", action="store_true", help="build packets, do not send")
    args = ap.parse_args()

    end_local = default_end_local(args.scenario)
    for i, node in enumerate(SOLAR_NODES[:args.nodes]):
        # only the first node gets the anomaly; the others stay clean
        scenario = args.scenario if i == 0 else "normal"
        packets = build_packets(node, build_series(100 + i, end_local, args.hours, scenario))
        if args.dry_run:
            print(f"{node['node_code']:<22} {len(packets):>5} packets, scenario={scenario}, ends {end_local}")
            continue
        ack = stream(args.target, packets)
        print(f"{node['node_code']:<22} sent={len(packets)} accepted={ack.accepted_count} "
              f"anomaly={ack.anomaly_triggered} agent_thread={ack.agent_thread_id or '-'}")


if __name__ == "__main__":
    main()
