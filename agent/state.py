from typing import List, TypedDict


class AgentState(TypedDict, total=False):
    # --- inputs ---
    thread_id: str
    node_code: str
    governorate: str          # authoritative: taken from the node's cooperative, never from free text
    darja_input: str          # optional Darja text (prosumer message / alert reason)
    readings: list            # recent solar telemetry rows (ISO timestamps), oldest first
    claimed_green_kwh: float  # green energy the prosumer asks to settle (defaults to metered generation)
    # --- derived ---
    generated_kwh: float      # metered generation over the window
    parsed_intent: dict
    anomaly_report: dict
    forecast: dict
    policy: dict              # net-metering policy from the MCP resource
    pump_schedule: dict
    policy_violations: List[str]
    policy_fixable: bool
    within_policy: bool
    retries: int
    auditor_alert: bool
    nothing_to_settle: bool
    zk_proof: dict
    zk_receipt: dict
    skills_trace: List[str]
    final_explanation: str
    final_reply_darja: str    # same verified outcome, in Tunisian Darja (agent/skills/darja_reply.py)
    confidence: float
