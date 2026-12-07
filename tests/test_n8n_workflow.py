"""The n8n boundary workflow must stay importable and keep its outbound fan-out wired."""
import json
from pathlib import Path

WF = Path(__file__).resolve().parent.parent / "workflows" / "tunisovereign_n8n_boundary_workflow.json"


def _load():
    wf = json.loads(WF.read_text(encoding="utf-8"))
    return wf, {n["name"]: n for n in wf["nodes"]}


def test_every_connection_points_at_an_existing_node():
    wf, nodes = _load()
    for src, outs in wf["connections"].items():
        assert src in nodes
        for branch in outs["main"]:
            for link in branch:
                assert link["node"] in nodes


def test_receipt_event_reaches_auditor_and_farmer_but_not_the_critical_sms():
    wf, _ = _load()
    true_branch, false_branch = wf["connections"]["Is CRITICAL anomaly?"]["main"]
    assert [l["node"] for l in true_branch] == ["Darja SMS to field operator"]
    assert {l["node"] for l in false_branch} == {"Audit slip to regional auditor", "Darja confirmation to farmer"}


def test_farmer_confirmation_is_darja_and_carries_the_tx_hash():
    _, nodes = _load()
    code = nodes["Darja confirmation to farmer"]["parameters"]["jsCode"]
    assert "ya khouya" in code and "tx_hash" in code and "e.node_code" in code
