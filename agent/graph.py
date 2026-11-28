"""Cyclic LangGraph for Track 07:
intake -> anomaly_check -> forecast -> mcp_policy -> pump_optimizer -> policy_gate
policy_gate routes to: zk_prover -> settlement | replan -> policy_gate (loop) | alert_auditor | no_settlement
"""
from langgraph.graph import END, START, StateGraph

from agent.nodes import (
    MAX_RETRIES,
    alert_auditor_node,
    anomaly_node,
    forecast_node,
    intake_node,
    mcp_policy_node,
    no_settlement_node,
    policy_gate_node,
    pump_optimizer_node,
    replan_node,
    settlement_node,
    zk_prover_node,
)
from agent.state import AgentState


def route_after_gate(state: AgentState) -> str:
    """Conditional routing after the deterministic policy gate."""
    if state.get("nothing_to_settle"):
        return "skip"
    if state["within_policy"]:
        return "zk"
    if not state.get("policy_fixable", False) or state.get("retries", 0) >= MAX_RETRIES:
        return "alert"
    return "replan"


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)
    g.add_node("intake", intake_node)
    g.add_node("anomaly_check", anomaly_node)
    g.add_node("forecast", forecast_node)
    g.add_node("mcp_policy", mcp_policy_node)
    g.add_node("pump_optimizer", pump_optimizer_node)
    g.add_node("policy_gate", policy_gate_node)
    g.add_node("replan", replan_node)
    g.add_node("alert_auditor", alert_auditor_node)
    g.add_node("no_settlement", no_settlement_node)
    g.add_node("zk_prover", zk_prover_node)
    g.add_node("settlement", settlement_node)

    g.add_edge(START, "intake")
    g.add_edge("intake", "anomaly_check")
    g.add_edge("anomaly_check", "forecast")
    g.add_edge("forecast", "mcp_policy")
    g.add_edge("mcp_policy", "pump_optimizer")
    g.add_edge("pump_optimizer", "policy_gate")
    g.add_conditional_edges("policy_gate", route_after_gate,
                            {"zk": "zk_prover", "replan": "replan", "alert": "alert_auditor",
                             "skip": "no_settlement"})
    g.add_edge("replan", "policy_gate")   # <- the cyclic self-correction loop
    g.add_edge("zk_prover", "settlement")
    g.add_edge("settlement", END)
    g.add_edge("alert_auditor", END)
    g.add_edge("no_settlement", END)
    return g.compile(checkpointer=checkpointer)
