"""Agent checkpointing. PostgreSQL by default (state saved after EVERY node); an in-memory saver
is available for local experiments and tests via AGENT_CHECKPOINTER=memory."""
import os
from contextlib import contextmanager

from agent.graph import build_graph


def get_db_uri() -> str:
    user = os.getenv("POSTGRES_USER", "postgres")
    pwd = os.getenv("POSTGRES_PASSWORD", "postgres")
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    db = os.getenv("POSTGRES_DB", "tunisovereign_db")
    return os.getenv("CHECKPOINT_DB_URI", f"postgresql://{user}:{pwd}@{host}:{port}/{db}")


@contextmanager
def postgres_agent():
    """with postgres_agent() as app:  app.invoke(...)   (creates the checkpoint tables if needed)"""
    from langgraph.checkpoint.postgres import PostgresSaver
    with PostgresSaver.from_conn_string(get_db_uri()) as saver:
        saver.setup()
        yield build_graph(checkpointer=saver)


@contextmanager
def memory_agent():
    from langgraph.checkpoint.memory import MemorySaver
    yield build_graph(checkpointer=MemorySaver())


def agent_context():
    """Chooses the checkpointer from AGENT_CHECKPOINTER (postgres | memory)."""
    return memory_agent() if os.getenv("AGENT_CHECKPOINTER", "postgres").lower() == "memory" else postgres_agent()
