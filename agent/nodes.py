"""LangGraph nodes for Track 07 (SolarSouk-STEG). Each node reads the state and returns ONLY the
fields it changes.

Flow:  intake -> anomaly_check -> forecast -> mcp_policy -> pump_optimizer -> policy_gate
         policy_gate -> zk_prover -> settlement          (compliant)
         policy_gate -> replan -> policy_gate            (claim too high: self-correction loop)
         policy_gate -> alert_auditor                    (unfixable, or loop exhausted)
         policy_gate -> no_settlement                    (no generation in the window)
"""
from agent.settlement import settle_on_chain
from agent.skills.darja_parser import DarjaDialectParserSkill
from agent.skills.darja_reply import reply_auditor_alert, reply_nothing_to_settle, reply_settled
from agent.skills.zk_green_energy import ZKGreenEnergyOriginProverSkill
from agent.state import AgentState
from mcp_server.solarsouk_mcp import (
    analyze_solar_telemetry,
    forecast_and_optimize_pumps,
    get_net_metering_policy,
    optimize_pump_schedule,
)

MAX_RETRIES = 3
REDUCTION_FACTOR = 0.8        # every re-plan lowers the claim by 20 %
FORECAST_HORIZON_STEPS = 96   # 16 h of 10-minute steps
MIN_READINGS = 20
BLACKOUT_HOURS = range(17, 23)  # local evening feeder peak (17:00-22:59)


def _trace(state: AgentState, entry: str) -> list:
    return list(state.get("skills_trace", [])) + [entry]


def intake_node(state: AgentState) -> dict:
    readings = state.get("readings") or []
    if len(readings) < MIN_READINGS:
        raise ValueError(f"At least {MIN_READINGS} readings are required, got {len(readings)}")
    governorate = state.get("governorate") or "Tozeur"
    update = {"governorate": governorate, "retries": 0, "parsed_intent": {}, "confidence": 0.9}
    trace = list(state.get("skills_trace", []))

    text = (state.get("darja_input") or "").strip()
    if text:
        skill = DarjaDialectParserSkill()
        intent = skill.run({"text": text, "default_governorate": governorate})
        update["parsed_intent"] = intent
        update["confidence"] = intent["confidence"]
        trace.append(skill.name)

    generated = round(sum(float(r["generation_kwh"]) for r in readings), 2)
    claimed = state.get("claimed_green_kwh")
    update["generated_kwh"] = generated
    update["claimed_green_kwh"] = round(float(claimed), 2) if claimed is not None else generated
    update["skills_trace"] = trace
    return update


def anomaly_node(state: AgentState) -> dict:
    report = analyze_solar_telemetry(state["node_code"], state["readings"])
    return {"anomaly_report": report, "skills_trace": _trace(state, "FastMCP::analyze_solar_telemetry")}


def forecast_node(state: AgentState) -> dict:
    result = forecast_and_optimize_pumps(state["node_code"], state["readings"], FORECAST_HORIZON_STEPS)
    return {"forecast": {"horizon_steps": result["horizon_steps"], "forecasts": result["forecasts"]},
            "skills_trace": _trace(state, "FastMCP::forecast_and_optimize_pumps")}


def mcp_policy_node(state: AgentState) -> dict:
    policy = get_net_metering_policy(state["governorate"])
    return {"policy": policy, "skills_trace": _trace(state, "FastMCP::resource:net-metering-policy")}


def pump_optimizer_node(state: AgentState) -> dict:
    schedule = optimize_pump_schedule(state["node_code"], state["forecast"]["forecasts"])
    return {"pump_schedule": schedule, "skills_trace": _trace(state, "FastMCP::optimize_pump_schedule")}


def policy_gate_node(state: AgentState) -> dict:
    """Deterministic code (NO LLM). Verifies independently of the upstream skills."""
    violations = []
    claimed, generated = state["claimed_green_kwh"], state["generated_kwh"]
    if generated <= 0:
        return {"policy_violations": [], "within_policy": False, "policy_fixable": False,
                "nothing_to_settle": True}
    if claimed > generated:
        violations.append("CLAIM_EXCEEDS_GENERATION")
    if state["anomaly_report"].get("voltage_out_of_range"):
        violations.append("VOLTAGE_OUT_OF_BAND_DATA_UNRELIABLE")
    for slot in state["pump_schedule"]["schedule"]:
        if int(slot["hour_start"][11:13]) in BLACKOUT_HOURS:
            violations.append("PUMP_SCHEDULED_IN_EVENING_BLACKOUT")
            break
    fixable = all(v == "CLAIM_EXCEEDS_GENERATION" for v in violations)
    return {"policy_violations": violations, "within_policy": not violations,
            "policy_fixable": fixable, "nothing_to_settle": False}


def replan_node(state: AgentState) -> dict:
    """Self-correction: lower the claim by 20 % and count the attempt."""
    return {"claimed_green_kwh": round(state["claimed_green_kwh"] * REDUCTION_FACTOR, 2),
            "retries": state.get("retries", 0) + 1}


def alert_auditor_node(state: AgentState) -> dict:
    return {
        "auditor_alert": True, "confidence": 0.3,
        "final_explanation": (
            f"[Thread {state['thread_id']}] AUDITOR ALERT for node {state['node_code']} "
            f"({state['governorate']}): {', '.join(state['policy_violations'])} "
            f"after {state.get('retries', 0)} correction(s). Nothing was anchored on-chain."),
        "final_reply_darja": reply_auditor_alert(state),
    }


def no_settlement_node(state: AgentState) -> dict:
    return {"final_explanation": (
        f"[Thread {state['thread_id']}] Node {state['node_code']}: no green energy was generated in the "
        "analysis window, so there is nothing to settle."),
        "final_reply_darja": reply_nothing_to_settle(state), "confidence": 0.9}


def zk_prover_node(state: AgentState) -> dict:
    skill = ZKGreenEnergyOriginProverSkill()
    proof = skill.run({"node_id": state["node_code"], "thread_id": state["thread_id"],
                       "generated_kwh": state["generated_kwh"],
                       "claimed_green_kwh": state["claimed_green_kwh"]})
    if not proof["compliant"]:  # the gate guarantees this cannot happen; fail loudly if it ever does
        raise RuntimeError("ZK prover refused a claim that the policy gate accepted")
    return {"zk_proof": proof, "skills_trace": _trace(state, skill.name)}


def settlement_node(state: AgentState) -> dict:
    claimed, generated = state["claimed_green_kwh"], state["generated_kwh"]
    receipt = settle_on_chain(node_id=state["node_code"], reading=generated, allocated=claimed,
                              max_quota=generated, governorate=state["governorate"],
                              thread_id=state["thread_id"])
    if receipt["commitment_hash"] != state["zk_proof"]["commitment_hash"]:
        raise RuntimeError("Settled commitment differs from the proven commitment")

    policy = state["policy"]
    carbon = round(claimed * policy["carbon_factor_kg_per_kwh"], 2)
    value = round(claimed * policy["tariff_tnd_per_kwh"], 2)
    receipt["public_inputs"] = {**receipt["public_inputs"], "claimed_green_kwh": claimed,
                                "carbon_credit_kg": carbon, "net_metering_value_tnd": value,
                                "valuation_source": policy["policy_source"]}
    anomaly = state["anomaly_report"]
    sched = state["pump_schedule"]
    explanation = (
        f"[Thread {state['thread_id']}] {state['governorate']} node {state['node_code']}: "
        f"anomaly {anomaly['severity']} ({anomaly['anomaly_type']}); pump windows "
        f"{', '.join(sched['recommended_pump_windows']) or 'none'} "
        f"(solar coverage {sched['solar_coverage_pct']}%, {sched['forecast_evening_pump_kwh_shifted']} kWh "
        f"of evening pump load shifted); settled {claimed} of {generated} kWh generated "
        f"({state.get('retries', 0)} correction(s)), {carbon} kg CO2e ({policy['policy_source']} factor). "
        f"Commitment {receipt['commitment_hash'][:18]}... Tx {receipt['tx_hash'][:18]}...")
    return {"zk_receipt": receipt, "final_explanation": explanation,
            "final_reply_darja": reply_settled(state, claimed, carbon, receipt["tx_hash"]),
            "skills_trace": _trace(state, "settle_on_chain"),
            "confidence": 0.8 if anomaly["is_anomaly"] else 0.95}
