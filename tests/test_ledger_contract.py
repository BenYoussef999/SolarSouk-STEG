"""TuniSovereignLedger on an in-memory EVM (eth-tester): the contract itself checks quota and re-computes
the commitment ON-CHAIN. Needs a Solidity compiler: py-solc-x (downloads solc 0.8.24 once), or a prebuilt
{"abi","bin"} JSON in LEDGER_ARTIFACT_JSON. Skipped when neither is available."""
import json
import os
from pathlib import Path

import pytest

pytest.importorskip("eth_tester")
from web3 import EthereumTesterProvider, Web3  # noqa: E402

from agent import settlement  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent / "contracts" / "TuniSovereignLedger.sol"
ARGS = dict(node_id="TOZ-SOLAR-01", reading=540.25, allocated=480.0, max_quota=540.25, thread_id="t-chain-1")


def _compile():
    artifact = os.getenv("LEDGER_ARTIFACT_JSON")
    if artifact:
        data = json.loads(Path(artifact).read_text())
        return data["abi"], data["bin"]
    try:
        from solcx import compile_source, install_solc
        install_solc("0.8.24")
        iface = next(iter(compile_source(SOURCE.read_text(encoding="utf-8"), output_values=["abi", "bin"],
                                         solc_version="0.8.24").values()))
        return iface["abi"], iface["bin"]
    except Exception as exc:  # no compiler / offline
        pytest.skip(f"Solidity compiler unavailable: {exc}")


@pytest.fixture(scope="module")
def chain():
    abi, bin_ = _compile()
    w3 = Web3(EthereumTesterProvider())
    tx = w3.eth.contract(abi=abi, bytecode=bin_).constructor().transact({"from": w3.eth.accounts[0]})
    address = w3.eth.wait_for_transaction_receipt(tx)["contractAddress"]
    return w3, w3.eth.contract(address=address, abi=abi), abi, address


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("ZK_SALT_SECRET", "test-secret")


def _anchor(contract, w3, commitment, thread_id=ARGS["thread_id"], allocated=480.0, cap=540.25):
    h = contract.functions.anchorZKSettlement(bytes.fromhex(commitment[2:]), "Tozeur", thread_id,
                                              settlement._to_uint(allocated), settlement._to_uint(cap)
                                              ).transact({"from": w3.eth.accounts[0]})
    assert w3.eth.wait_for_transaction_receipt(h)["status"] == 1


def _disclose(contract, commitment, **over):
    a = {**ARGS, **over}
    return contract.functions.verifyDisclosure(
        bytes.fromhex(commitment[2:]), a["node_id"], settlement._to_uint(a["reading"]),
        settlement._to_uint(a["allocated"]), settlement._to_uint(a["max_quota"]), a["thread_id"],
        settlement._salt(ARGS["node_id"], ARGS["thread_id"])).call()


def test_python_commitment_equals_the_one_the_contract_recomputes(chain):
    w3, contract, *_ = chain
    c = settlement.build_commitment(**ARGS)
    _anchor(contract, w3, c)
    assert _disclose(contract, c) is True


def test_wrong_witness_is_rejected_on_chain(chain):
    w3, contract, *_ = chain
    c = settlement.build_commitment(**dict(ARGS, thread_id="t-chain-2"))
    _anchor(contract, w3, c, thread_id="t-chain-2")
    salt = settlement._salt(ARGS["node_id"], "t-chain-2")

    def call(**over):
        a = {**ARGS, "thread_id": "t-chain-2", **over}
        return contract.functions.verifyDisclosure(
            bytes.fromhex(c[2:]), a["node_id"], settlement._to_uint(a["reading"]),
            settlement._to_uint(a["allocated"]), settlement._to_uint(a["max_quota"]), a["thread_id"],
            over.get("salt", salt)).call()
    assert call() is True
    assert call(node_id="OTHER-NODE") is False
    assert call(reading=999.0) is False
    assert call(allocated=481.0) is False
    assert call(salt=b"\x00" * 32) is False


def test_unanchored_commitment_is_rejected(chain):
    _, contract, *_ = chain
    c = settlement.build_commitment(**dict(ARGS, thread_id="never-anchored"))
    assert _disclose(contract, c, thread_id="never-anchored") is False


def test_contract_refuses_quota_breach_and_double_anchor(chain):
    w3, contract, *_ = chain
    c = settlement.build_commitment(**dict(ARGS, thread_id="t-chain-3"))
    with pytest.raises(Exception, match="Quota breach"):
        contract.functions.anchorZKSettlement(bytes.fromhex(c[2:]), "Tozeur", "t-chain-3", 600_00, 540_25
                                              ).transact({"from": w3.eth.accounts[0]})
    _anchor(contract, w3, c, thread_id="t-chain-3")
    with pytest.raises(Exception, match="already anchored"):
        _anchor(contract, w3, c, thread_id="t-chain-3")


def test_verify_on_chain_helper_uses_the_contract(chain, monkeypatch, tmp_path):
    w3, contract, abi, address = chain
    dep = tmp_path / "deployment.json"
    dep.write_text(json.dumps({"address": address, "abi": abi}))
    monkeypatch.setattr(settlement, "DEPLOYMENT_FILE", dep)
    monkeypatch.setattr(settlement, "_web3", lambda: w3)
    monkeypatch.setenv("SETTLEMENT_MODE", "chain")
    args = dict(ARGS, thread_id="t-chain-4")
    c = settlement.build_commitment(**args)
    _anchor(contract, w3, c, thread_id="t-chain-4")
    assert settlement.verify_on_chain(c, **args) == {"valid": True, "checked_on": "chain", "local_match": True}
    bad = settlement.verify_on_chain(c, **dict(args, node_id="FORGED"))
    assert bad["valid"] is False and bad["checked_on"] == "chain"
