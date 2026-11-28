from agent.checkpoint import postgres_agent
from agent.recorder import record_execution


def run_agent(initial_state: dict, trigger_source: str = "cli"):
    thread_id = initial_state["thread_id"]
    initial_state.setdefault("skills_trace", [])
    config = {"configurable": {"thread_id": thread_id}}
    with postgres_agent() as app:
        final_state = app.invoke(initial_state, config=config)
    execution = record_execution(final_state, trigger_source)
    return final_state, execution