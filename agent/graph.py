"""Graphe LangGraph cyclique : Intake -> MCP -> ML -> Policy Gate -> (ZK | Re-plan | Alerte)."""
from langgraph.graph import StateGraph, START, END

from agent.state import AgentState
from agent.nodes import (
    MAX_RETRIES,
    intake_node,
    mcp_context_node,
    ml_verification_node,
    policy_gate_node,
    replan_node,
    alert_auditor_node,
    zk_settlement_node,
)


def route_after_gate(state: AgentState) -> str:
    """Routage conditionnel apres le Policy Gate."""
    if state["within_quota"]:
        return "zk"
    if state.get("retries", 0) >= MAX_RETRIES:
        return "alert"
    return "replan"


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)

    g.add_node("intake", intake_node)
    g.add_node("mcp_context", mcp_context_node)
    g.add_node("ml_verification", ml_verification_node)
    g.add_node("policy_gate", policy_gate_node)
    g.add_node("replan", replan_node)
    g.add_node("alert_auditor", alert_auditor_node)
    g.add_node("zk_settlement", zk_settlement_node)

    g.add_edge(START, "intake")
    g.add_edge("intake", "mcp_context")
    g.add_edge("mcp_context", "ml_verification")
    g.add_edge("ml_verification", "policy_gate")

    g.add_conditional_edges(
        "policy_gate",
        route_after_gate,
        {"zk": "zk_settlement", "replan": "replan", "alert": "alert_auditor"},
    )
    g.add_edge("replan", "policy_gate")   # <- la boucle cyclique

    g.add_edge("zk_settlement", END)
    g.add_edge("alert_auditor", END)

    return g.compile(checkpointer=checkpointer)