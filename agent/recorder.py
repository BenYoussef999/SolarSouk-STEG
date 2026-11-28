import os

import django


def _setup_django():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()


def record_execution(final_state: dict, trigger_source: str = "cli"):
    """Crée UNE ligne AgentLoopExecution à partir de l'état final du graphe."""
    _setup_django()
    from backend.tunisovereign_core.models import AgentLoopExecution

    trace = final_state.get("skills_trace", [])
    return AgentLoopExecution.objects.create(
        thread_id=final_state["thread_id"],
        trigger_source=trigger_source,
        darja_transcript=final_state.get("darja_input", ""),
        parsed_intent_json=final_state.get("parsed_intent", {}),
        mcp_tools_invoked=[t for t in trace if t.startswith("FastMCP::")],
        skills_executed=[t for t in trace if not t.startswith("FastMCP::")],
        final_recommendation=final_state.get("final_explanation", ""),
        confidence_score=final_state.get("confidence", 0.0),
    )