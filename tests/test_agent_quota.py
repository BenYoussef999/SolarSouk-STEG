import pytest
from langgraph.checkpoint.memory import MemorySaver

from agent.graph import build_graph


@pytest.fixture(autouse=True)
def sans_groq(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def _run(texte, thread_id):
    app = build_graph(checkpointer=MemorySaver())
    state = {
        "thread_id": thread_id,
        "node_code": "KAS-SBEITLA-PLOT-04",
        "darja_input": texte,
        "moisture_pct": 28.4,
        "temp_c": 37.2,
        "flow_l_min": 182.0,
        "skills_trace": [],
    }
    cfg = {"configurable": {"thread_id": thread_id}}
    return app.invoke(state, config=cfg)


def test_quota_respecte_sans_correction():
    out = _run("Kasserine urgent 3000 litres", "t-ok")
    assert out["retries"] == 0
    assert out["within_quota"] is True
    assert out["approved_units"] <= out["max_quota"]
    assert "tx_hash" in out["zk_receipt"]


def test_quota_depasse_declenche_la_boucle():
    out = _run("Kasserine urgent 6000 litres", "t-depasse")
    assert out["retries"] == 2          # 6000 -> 4800 -> 3840
    assert out["within_quota"] is True
    assert out["approved_units"] <= out["max_quota"]
    assert "tx_hash" in out["zk_receipt"]


def test_quota_toujours_depasse_alerte_auditeur():
    out = _run("Kasserine urgent 20000 litres", "t-alerte")
    assert out["retries"] == 3
    assert out["auditor_alert"] is True
    assert out["approved_units"] == 0.0
    assert "zk_receipt" not in out