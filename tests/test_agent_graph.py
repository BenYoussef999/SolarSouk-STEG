"""Tests du graphe LangGraph (S3) : chemin direct, boucle de correction, alerte auditeur.
Pas de PostgreSQL ni de Groq : MemorySaver + règles de secours du parser."""
import pytest
from langgraph.checkpoint.memory import MemorySaver

from agent.graph import build_graph
from agent.nodes import MAX_RETRIES


@pytest.fixture(autouse=True)
def no_real_groq(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def run(thread_id: str, text: str) -> dict:
    app = build_graph(checkpointer=MemorySaver())
    state = {
        "thread_id": thread_id, "node_code": "KAS-SBEITLA-PLOT-04",
        "darja_input": text, "moisture_pct": 28.4, "temp_c": 37.2,
        "flow_l_min": 182.0, "skills_trace": [],
    }
    return app.invoke(state, config={"configurable": {"thread_id": thread_id}})


def test_quota_respected_direct_path():
    out = run("t-ok", "Kasserine urgent 3000 litres")
    assert out["within_quota"] is True
    assert out["retries"] == 0                       # aucune correction
    assert out["approved_units"] <= out["max_quota"]
    assert out["zk_receipt"]["commitment_hash"].startswith("0x")
    assert "settle_on_chain" in out["skills_trace"]


def test_quota_exceeded_triggers_correction_loop():
    out = run("t-loop", "Kasserine urgent 6000 litres")   # quota Kasserine = 4200
    assert out["retries"] >= 1                       # la boucle s'est déclenchée
    assert out["within_quota"] is True               # puis la demande est devenue valide
    assert out["requested_units"] <= out["max_quota"]
    assert out["zk_receipt"]["tx_hash"].startswith("0x")


def test_quota_never_fixed_alerts_auditor():
    out = run("t-alert", "Kasserine urgent 20000 litres")
    assert out["retries"] == MAX_RETRIES             # la boucle s'arrête après 3 essais
    assert out["auditor_alert"] is True
    assert out["approved_units"] == 0.0
    assert "zk_receipt" not in out                   # rien n'est ancré