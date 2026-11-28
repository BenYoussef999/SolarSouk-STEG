from typing import TypedDict, List


class AgentState(TypedDict, total=False):
    thread_id: str
    node_code: str
    darja_input: str
    moisture_pct: float
    temp_c: float
    flow_l_min: float
    parsed_intent: dict
    anomaly_report: dict
    mcp_allocation: dict
    requested_units: float
    approved_units: float
    max_quota: float
    within_quota: bool
    retries: int
    auditor_alert: bool
    zk_receipt: dict
    skills_trace: List[str]
    final_explanation: str
    confidence: float
