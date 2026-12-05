"""Run the Track 07 LangGraph agent end-to-end on a named scenario and record it in Django.

    python run_scenario.py ok        honest claim                    -> settled on-chain, 0 corrections
    python run_scenario.py overclaim claim = 130 % of generation     -> self-correction loop, then settled
    python run_scenario.py voltage   voltage outside 220 V +/- 6 %   -> unfixable -> AUDITOR ALERT, nothing anchored

In Docker:  docker compose exec web python run_scenario.py overclaim
Needs a migrated database (and `manage.py seed_demo` so the node row exists); with SETTLEMENT_MODE=chain
the receipt is a real Anvil transaction, otherwise it is a clearly-labelled simulated one.
"""
import os
import sys
import uuid

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from agent.runner import run_agent  # noqa: E402  (needs django.setup() first)
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset  # noqa: E402

NODE, GOVERNORATE = "TOZ-NEFTA-SOLAR-01", "Tozeur"  # seeded by manage.py seed_demo
FIELDS = ("generation_kwh", "battery_soc_pct", "pump_load_kw", "irradiance_wm2", "voltage_v", "feeder_load_pct")
DARJA = "Ya khouya fi Tozeur el panneaux wallou yatlaou barcha, nheb nbi3 el courant el khadhra"


def noon_readings(**last_overrides) -> list[dict]:
    """72 clean ten-minute readings ending at 12:00 (same window the test-suite uses)."""
    df = generate_solar_dataset(days=2, seed=21, inject_anomalies=False).iloc[145:217]
    rows = [{"timestamp": r.timestamp.isoformat(), **{f: float(getattr(r, f)) for f in FIELDS}}
            for r in df.itertuples()]
    rows[-1].update(last_overrides)
    return rows


SCENARIOS = {
    "ok": {},
    "overclaim": {"claim_factor": 1.3},
    "voltage": {"last_reading": {"voltage_v": 246.0}},
}

if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "ok"
    if name not in SCENARIOS:
        sys.exit(f"Unknown scenario {name!r}. Choose one of: {', '.join(SCENARIOS)}")
    spec = SCENARIOS[name]
    readings = noon_readings(**spec.get("last_reading", {}))
    state = {"thread_id": f"scenario-{name}-{uuid.uuid4().hex[:6]}", "node_code": NODE,
             "governorate": GOVERNORATE, "darja_input": DARJA, "readings": readings, "skills_trace": []}
    if "claim_factor" in spec:
        state["claimed_green_kwh"] = round(sum(r["generation_kwh"] for r in readings) * spec["claim_factor"], 2)
    final, execution = run_agent(state, trigger_source="run_scenario")
    print("scenario        :", name)
    print("corrections     :", final.get("retries", 0))
    print("policy violation:", final.get("policy_violations") or "none")
    print("auditor alert   :", bool(final.get("auditor_alert")))
    receipt = final.get("zk_receipt")
    print("tx / network    :", f"{receipt['tx_hash']} / {receipt['network']}" if receipt else "nothing anchored")
    print("explanation     :", final["final_explanation"])
    print("Django          : AgentLoopExecution id =", execution.id)
