"""Tests for agent/settlement.py. Offline: SETTLEMENT_MODE=simulated, no chain needed."""
import pytest

from agent.settlement import (_to_uint, build_commitment, settle_on_chain,
                              verify_commitment)

ARGS = dict(node_id="SOL-TOZ-PLOT-01", reading=71.5, allocated=3100.0,
            max_quota=4200.0, thread_id="t-zk-1")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("SETTLEMENT_MODE", "simulated")
    monkeypatch.setenv("ZK_SALT_SECRET", "test-secret")


def test_commitment_is_bytes32_hex_and_hides_inputs():
    c = build_commitment(**ARGS)
    assert c.startswith("0x") and len(c) == 66
    assert "SOL-TOZ" not in c and "3100" not in c


def test_commitment_is_deterministic_and_thread_specific():
    assert build_commitment(**ARGS) == build_commitment(**ARGS)
    other = dict(ARGS, thread_id="t-zk-2")
    assert build_commitment(**ARGS) != build_commitment(**other)


def test_salt_secret_changes_commitment(monkeypatch):
    a = build_commitment(**ARGS)
    monkeypatch.setenv("ZK_SALT_SECRET", "another-secret")
    assert build_commitment(**ARGS) != a


def test_range_violation_is_rejected():
    with pytest.raises(ValueError):
        build_commitment(**dict(ARGS, allocated=5000.0))


def test_verify_commitment_roundtrip_and_tamper():
    c = build_commitment(**ARGS)
    assert verify_commitment(c, **ARGS)
    assert not verify_commitment(c, **dict(ARGS, reading=10.0))
    assert not verify_commitment(c, **dict(ARGS, allocated=9999.0))


def test_unit_scaling_for_uint256():
    assert _to_uint(3150.25) == 315025


def test_settle_returns_the_contract_the_agent_expects():
    r = settle_on_chain(ARGS["node_id"], ARGS["reading"], ARGS["allocated"],
                        ARGS["max_quota"], "Tozeur", ARGS["thread_id"])
    assert r["commitment_hash"].startswith("0x") and r["tx_hash"].startswith("0x")
    assert r["simulated"] is True
    assert r["public_inputs"]["range_valid"] is True
    assert "node_id" not in r["public_inputs"] and "reading" not in r["public_inputs"]
