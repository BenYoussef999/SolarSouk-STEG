"""Checkpointing PostgreSQL : sauvegarde l'etat du graphe apres CHAQUE noeud."""
import os
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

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
    """Donne un agent (graphe compile) branche sur PostgreSQL.
    Usage :  with postgres_agent() as app:  app.invoke(...)"""
    with PostgresSaver.from_conn_string(get_db_uri()) as saver:
        saver.setup()  # cree les tables de checkpoints si elles n'existent pas
        yield build_graph(checkpointer=saver)
