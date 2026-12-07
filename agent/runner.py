"""Runs the agent for one node and records the execution + receipt in Django."""
from agent.checkpoint import agent_context
from agent.recorder import record_execution


class InsufficientTelemetry(Exception):
    pass


def build_state_for_node(node, thread_id: str, darja_input: str = "", claimed_green_kwh=None,
                         hours: int = 12) -> dict:
    """Initial agent state from the node's stored SolarTelemetryReading rows (last `hours`)."""
    from backend.tunisovereign_core.solar_ml_services import MIN_ROWS, recent_solar_rows

    rows = recent_solar_rows(node, hours)
    if len(rows) < MIN_ROWS:
        raise InsufficientTelemetry(
            f"Node {node.node_code} has {len(rows)} readings in the analysis window; at least {MIN_ROWS} are required.")
    state = {
        "thread_id": thread_id, "node_code": node.node_code, "governorate": node.coop.governorate,
        "darja_input": darja_input,
        "readings": [{**r, "timestamp": r["timestamp"].isoformat()} for r in rows],
        "skills_trace": [],
    }
    if claimed_green_kwh is not None:
        state["claimed_green_kwh"] = float(claimed_green_kwh)
    return state


def run_agent(initial_state: dict, trigger_source: str = "cli"):
    thread_id = initial_state["thread_id"]
    initial_state.setdefault("skills_trace", [])
    config = {"configurable": {"thread_id": thread_id}}
    with agent_context() as app:
        final_state = app.invoke(initial_state, config=config)
    execution = record_execution(final_state, trigger_source)
    return final_state, execution


def summarize_run(final_state: dict, execution) -> dict:
    """Compact JSON-safe summary for API / gRPC callers (no raw readings)."""
    receipt = final_state.get("zk_receipt")
    anomaly = final_state.get("anomaly_report", {})
    sched = final_state.get("pump_schedule", {})
    return {
        "thread_id": final_state["thread_id"], "execution_id": execution.pk,
        "node_code": final_state["node_code"], "governorate": final_state.get("governorate"),
        "anomaly": {k: anomaly.get(k) for k in ("is_anomaly", "severity", "anomaly_type")},
        "pump_schedule": {k: sched.get(k) for k in ("recommended_pump_windows", "fully_scheduled",
                                                    "solar_coverage_pct", "forecast_evening_pump_kwh_shifted")},
        "generated_kwh": final_state.get("generated_kwh"),
        "claimed_green_kwh": final_state.get("claimed_green_kwh"),
        "retries": final_state.get("retries", 0),
        "graph_path": [t[len("node::"):] for t in final_state.get("skills_trace", []) if t.startswith("node::")],
        "policy_violations": final_state.get("policy_violations", []),
        "auditor_alert": bool(final_state.get("auditor_alert")),
        "zk_receipt": None if not receipt else {
            k: receipt.get(k) for k in ("commitment_hash", "tx_hash", "block_number", "network",
                                        "simulated", "public_inputs")},
        "final_explanation": final_state.get("final_explanation", ""),
        "final_reply_darja": final_state.get("final_reply_darja", ""),
    }
