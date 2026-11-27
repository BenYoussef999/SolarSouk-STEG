"""Noeuds du graphe LangGraph. Chaque noeud : lit l'etat, retourne UNIQUEMENT les champs modifies."""
from agent.skills.darja_parser import DarjaDialectParserSkill
from agent.skills.tunisovereign_skills import TelemetryAnomalySkill
from agent.settlement import settle_on_chain
from agent.state import AgentState
from mcp_server.tunisovereign_mcp import calculate_evapotranspiration_budget

MAX_RETRIES = 3
REDUCTION_FACTOR = 0.8  # chaque re-plan reduit la demande de 20 %


def _trace(state: AgentState, entry: str) -> list:
    return list(state.get("skills_trace", [])) + [entry]


def intake_node(state: AgentState) -> dict:
    """Darija -> intention structuree (Groq, ou regles de secours si pas de cle)."""
    skill = DarjaDialectParserSkill()
    intent = skill.run({"text": state["darja_input"]})
    return {
        "parsed_intent": intent,
        "requested_units": intent["requested_units"],
        "confidence": intent["confidence"],
        "retries": 0,
        "skills_trace": _trace(state, skill.name),
    }
def mcp_context_node(state: AgentState) -> dict:
    """Appel de l'outil FastMCP : budget ET + quota officiel du gouvernorat."""
    res = calculate_evapotranspiration_budget(
        governorate=state["parsed_intent"]["governorate"],
        current_moisture_pct=state["moisture_pct"],
        ambient_temp_c=state["temp_c"],
        requested_units=state["requested_units"],
    )
    return {
        "mcp_allocation": res,
        "max_quota": res["max_daily_quota"],
        "skills_trace": _trace(state, "FastMCP::calculate_evapotranspiration_budget"),
    }


def ml_verification_node(state: AgentState) -> dict:
    """Verification ML de la telemetrie (anomalie)."""
    skill = TelemetryAnomalySkill()
    report = skill.execute(state["moisture_pct"], state["temp_c"], state["flow_l_min"])
    return {"anomaly_report": report, "skills_trace": _trace(state, skill.skill_name)}


def policy_gate_node(state: AgentState) -> dict:
    """Code deterministe (PAS de LLM). Compare la DEMANDE BRUTE au quota.
    On ne compare pas l'approved du MCP : il est deja plafonne par min(...)."""
    within = state["requested_units"] <= state["max_quota"]
    update = {"within_quota": within}
    if within:
        update["approved_units"] = min(state["requested_units"],
                                       state["mcp_allocation"]["approved_units"])
    return update


def replan_node(state: AgentState) -> dict:
    """Boucle d'auto-correction : reduit la demande et compte l'essai."""
    return {
        "requested_units": round(state["requested_units"] * REDUCTION_FACTOR, 2),
        "retries": state.get("retries", 0) + 1,
    }


def alert_auditor_node(state: AgentState) -> dict:
    """Apres MAX_RETRIES echecs : on n'ancre rien, on alerte l'auditeur."""
    return {
        "auditor_alert": True,
        "approved_units": 0.0,
        "confidence": 0.3,
        "final_explanation": (
            f"[Thread {state['thread_id']}] ALERTE AUDITEUR : demande toujours > quota "
            f"({state['max_quota']}) apres {state['retries']} corrections. Aucun ancrage."
        ),
    }


def zk_settlement_node(state: AgentState) -> dict:
    """Appelle settle_on_chain (stub maintenant, vrai code par M5) puis redige le resume."""
    receipt = settle_on_chain(
        node_id=state["node_code"],
        reading=state["moisture_pct"],
        allocated=state["approved_units"],
        max_quota=state["max_quota"],
        governorate=state["parsed_intent"]["governorate"],
        thread_id=state["thread_id"],
    )
    explanation = (
        f"[Thread {state['thread_id']}] {state['parsed_intent']['governorate']} "
        f"(noeud {state['node_code']}) : anomalie {state['anomaly_report']['severity']}, "
        f"{state['approved_units']} unites approuvees (quota {state['max_quota']}, "
        f"{state.get('retries', 0)} correction(s)). "
        f"Commitment {receipt['commitment_hash'][:18]}... Tx {receipt['tx_hash'][:18]}..."
    )
    return {
        "zk_receipt": receipt,
        "final_explanation": explanation,
        "skills_trace": _trace(state, "settle_on_chain"),
    }