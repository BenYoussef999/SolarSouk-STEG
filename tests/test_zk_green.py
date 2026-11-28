from agent.settlement import build_commitment
from agent.skills.zk_green_energy import ZKGreenEnergyOriginProverSkill as Z

ARGS = {"node_id": "TOZ-SOLAR-01", "thread_id": "t-1", "generated_kwh": 540.25, "claimed_green_kwh": 480.0}


def test_compliant_claim_is_committed_and_matches_settlement_layer():
    out = Z().run(ARGS)
    assert out["compliant"] and out["commitment_hash"].startswith("0x") and len(out["commitment_hash"]) == 66
    assert out["commitment_hash"] == build_commitment("TOZ-SOLAR-01", 540.25, 480.0, 540.25, "t-1")


def test_claim_above_generation_is_never_committed():
    out = Z().run({**ARGS, "claimed_green_kwh": 600.0})
    assert out["compliant"] is False and out["commitment_hash"] is None
    assert out["public_inputs"]["range_valid"] is False


def test_claim_equal_to_generation_is_allowed():
    assert Z().run({**ARGS, "claimed_green_kwh": 540.25})["compliant"] is True


def test_commitment_hides_identity_and_numbers():
    c = Z().run(ARGS)["commitment_hash"]
    assert "TOZ" not in c and "540" not in c and "480" not in c


def test_commitment_is_bound_to_thread_and_values():
    base = Z().run(ARGS)["commitment_hash"]
    assert base != Z().run({**ARGS, "thread_id": "t-2"})["commitment_hash"]
    assert base != Z().run({**ARGS, "claimed_green_kwh": 481.0})["commitment_hash"]


def test_auditor_can_verify_from_the_private_witness():
    c = Z().run(ARGS)["commitment_hash"]
    assert Z.verify(c, "TOZ-SOLAR-01", "t-1", 540.25, 480.0)
    assert not Z.verify(c, "TOZ-SOLAR-01", "t-1", 540.25, 479.0)
    assert not Z.verify(c, "OTHER-NODE", "t-1", 540.25, 480.0)


def test_public_inputs_do_not_leak_the_node():
    pi = Z().run(ARGS)["public_inputs"]
    assert "node_id" not in pi and "TOZ" not in str(pi)
