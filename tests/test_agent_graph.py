"""Track 07 LangGraph agent: direct path, self-correction loop, auditor alert, unfixable data,
nothing-to-settle, checkpointing. Offline: MemorySaver + simulated settlement + Darja fallback."""
import pytest
from langgraph.checkpoint.memory import MemorySaver

from agent.graph import build_graph, route_after_gate
from agent.nodes import MAX_RETRIES
from agent.settlement import verify_commitment
from backend.tunisovereign_core.solar_ml_synthetic import generate_solar_dataset

FIELDS = ["generation_kwh", "battery_soc_pct", "pump_load_kw", "irradiance_wm2", "voltage_v", "feeder_load_pct"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)


def noon_readings(**last_overrides):
    """72 clean ten-minute readings ending 12:00 local; optional overrides apply to the LAST reading."""
    df = generate_solar_dataset(days=2, seed=21, inject_anomalies=False).iloc[145:217]
    rows = [{"timestamp": r.timestamp.isoformat(), **{f: float(getattr(r, f)) for f in FIELDS}}
            for r in df.itertuples()]
    rows[-1].update(last_overrides)
    return rows


def run(thread_id, readings=None, graph=None, **extra):
    app = graph or build_graph(checkpointer=MemorySaver())
    state = {"thread_id": thread_id, "node_code": "TOZ-SOLAR-01", "governorate": "Tozeur",
             "readings": readings or noon_readings(), "skills_trace": [], **extra}
    out = app.invoke(state, config={"configurable": {"thread_id": thread_id}})
    return out, app


def test_direct_path_settles_the_honest_claim():
    out, _ = run("t-ok")
    assert out["retries"] == 0 and out["within_policy"] is True
    assert out["claimed_green_kwh"] == out["generated_kwh"] > 0
    r = out["zk_receipt"]
    assert r["tx_hash"].startswith("0x") and r["public_inputs"]["carbon_credit_kg"] > 0
    assert verify_commitment(r["commitment_hash"], "TOZ-SOLAR-01", out["generated_kwh"],
                             out["claimed_green_kwh"], out["generated_kwh"], "t-ok")
    for step in ("FastMCP::analyze_solar_telemetry", "FastMCP::forecast_and_optimize_pumps",
                 "FastMCP::resource:net-metering-policy", "FastMCP::optimize_pump_schedule",
                 "zk_green_energy_origin_prover", "settle_on_chain"):
        assert step in out["skills_trace"]


def test_pump_schedule_avoids_the_evening_blackout():
    out, _ = run("t-sched")
    hours = [int(s["hour_start"][11:13]) for s in out["pump_schedule"]["schedule"]]
    assert hours and not any(17 <= h <= 22 for h in hours)


def test_inflated_claim_triggers_the_correction_loop_then_settles():
    base, _ = run("t-base")
    generated = base["generated_kwh"]
    out, _ = run("t-loop", claimed_green_kwh=generated * 1.3)    # 1.3 -> 1.04 -> 0.832 of generated
    assert out["retries"] == 2 and out["within_policy"] is True
    assert out["claimed_green_kwh"] <= generated
    assert out["zk_receipt"]["tx_hash"].startswith("0x")


def test_hopeless_claim_alerts_the_auditor_and_anchors_nothing():
    base, _ = run("t-base2")
    out, _ = run("t-alert", claimed_green_kwh=base["generated_kwh"] * 3)
    assert out["retries"] == MAX_RETRIES and out["auditor_alert"] is True
    assert "CLAIM_EXCEEDS_GENERATION" in out["final_explanation"]
    assert "zk_receipt" not in out


def test_out_of_band_voltage_is_not_retried_it_alerts_immediately():
    out, _ = run("t-volt", readings=noon_readings(voltage_v=246.0))
    assert out["anomaly_report"]["voltage_out_of_range"] is True
    assert out["retries"] == 0 and out["auditor_alert"] is True
    assert "VOLTAGE_OUT_OF_BAND_DATA_UNRELIABLE" in out["policy_violations"]
    assert "zk_receipt" not in out


def test_no_generation_means_nothing_to_settle_not_an_alert():
    rows = noon_readings()
    for r in rows:
        r["generation_kwh"], r["irradiance_wm2"] = 0.0, 0.0
    out, _ = run("t-night", readings=rows)
    assert out.get("auditor_alert") is not True and "zk_receipt" not in out
    assert "nothing to settle" in out["final_explanation"]


def test_darja_text_is_parsed_but_cannot_change_the_governorate():
    out, _ = run("t-darja", darja_input="Ya khouya fi Gafsa el pompa urgent 3ajel!")
    assert out["parsed_intent"]["source"] == "fallback" and out["parsed_intent"]["urgent"] is True
    assert out["governorate"] == "Tozeur"                    # the node's governorate wins over free text
    assert "darja_dialect_parser" in out["skills_trace"]


def test_state_is_checkpointed_per_thread():
    out, app = run("t-ckpt")
    saved = app.get_state({"configurable": {"thread_id": "t-ckpt"}})
    assert saved.values["thread_id"] == "t-ckpt" and saved.values["zk_receipt"]["tx_hash"] == out["zk_receipt"]["tx_hash"]
    assert list(app.get_state_history({"configurable": {"thread_id": "t-ckpt"}}))  # one checkpoint per node


def test_too_few_readings_is_rejected():
    with pytest.raises(ValueError):
        run("t-short", readings=noon_readings()[:5])


@pytest.mark.parametrize("state,expected", [
    ({"nothing_to_settle": True, "within_policy": False}, "skip"),
    ({"within_policy": True}, "zk"),
    ({"within_policy": False, "policy_fixable": True, "retries": 0}, "replan"),
    ({"within_policy": False, "policy_fixable": True, "retries": MAX_RETRIES}, "alert"),
    ({"within_policy": False, "policy_fixable": False, "retries": 0}, "alert"),
])
def test_routing_after_policy_gate(state, expected):
    assert route_after_gate(state) == expected


def test_agent_replies_in_darja_on_every_outcome():
    ok, _ = run("t-darja-ok", darja_input="nheb nbi3 el courant el khadhra")
    assert "Barka 3lik ya khouya" in ok["final_reply_darja"] and ok["zk_receipt"]["tx_hash"][:12] in ok["final_reply_darja"]
    assert "Tozeur" in ok["final_reply_darja"]

    arabic, _ = run("t-darja-ar", darja_input="نحب نبيع الكهرباء في توزر")
    assert "بركة عليك" in arabic["final_reply_darja"]  # answers in the script the user wrote in

    alert, _ = run("t-darja-alert", readings=noon_readings(voltage_v=246.0))
    assert alert["final_reply_darja"].startswith("Tanbih!") and "voltage" in alert["final_reply_darja"]
    assert "zk_receipt" not in alert

    rows = noon_readings()
    for r in rows:
        r["generation_kwh"], r["irradiance_wm2"] = 0.0, 0.0
    night, _ = run("t-darja-night", readings=rows)
    assert "ma tawallad" in night["final_reply_darja"]


def test_graph_path_replays_the_self_correction_loop():
    base, _ = run("t-path-base")
    path = [t[len("node::"):] for t in base["skills_trace"] if t.startswith("node::")]
    assert path == ["intake", "anomaly_check", "forecast", "mcp_policy", "pump_optimizer",
                    "policy_gate", "zk_prover", "settlement"]
    out, _ = run("t-path-loop", claimed_green_kwh=base["generated_kwh"] * 1.3)
    path = [t[len("node::"):] for t in out["skills_trace"] if t.startswith("node::")]
    assert path.count("replan") == 2 and path.count("policy_gate") == 3
    assert path[-2:] == ["zk_prover", "settlement"]
