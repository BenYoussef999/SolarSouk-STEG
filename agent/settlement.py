"""Real settle_on_chain (M5): salted commitment + Web3.py anchoring on TuniSovereignLedger.

Same signature and return keys as M4's stub, plus extra keys (network, public_inputs, simulated).

SETTLEMENT_MODE:
  auto       (default) real chain if contracts/deployment.json exists and the RPC answers,
             otherwise a clearly-labelled simulated receipt (keeps unit tests offline)
  chain      strict: raise if the chain is not usable
  simulated  never touch the chain
"""
import hashlib
import hmac
import json
import os
from pathlib import Path

from config.env_secrets import get_secret

DEPLOYMENT_FILE = Path(__file__).resolve().parent.parent / "contracts" / "deployment.json"
UNIT_SCALE = 100  # contract stores uint256; 1 unit = 0.01 kWh-equivalent / litre


def _to_uint(value: float) -> int:
    if value < 0:
        raise ValueError("values committed on-chain must be >= 0")
    return int(round(value * UNIT_SCALE))


def _salt(node_id: str, thread_id: str) -> bytes:
    """Per-settlement 32-byte salt derived from a server-side secret. Unguessable without the secret,
    never written on-chain, and recomputable by the operator to audit a commitment."""
    secret = get_secret("ZK_SALT_SECRET", "dev-only-change-me").encode()
    return hmac.new(secret, f"{node_id}|{thread_id}".encode(), hashlib.sha256).digest()


def _u256(units: int) -> bytes:
    return units.to_bytes(32, "big")


def _preimage(node_id: str, reading: float, allocated: float, max_quota: float, thread_id: str) -> bytes:
    """Fixed-width preimage, byte-for-byte what TuniSovereignLedger.verifyDisclosure rebuilds on-chain:
    sha256(nodeId) | uint256 reading | uint256 allocated | uint256 maxQuota | sha256(threadId) | bytes32 salt."""
    return (hashlib.sha256(node_id.encode()).digest() + _u256(_to_uint(reading)) + _u256(_to_uint(allocated))
            + _u256(_to_uint(max_quota)) + hashlib.sha256(thread_id.encode()).digest()
            + _salt(node_id, thread_id))


def build_commitment(node_id: str, reading: float, allocated: float, max_quota: float,
                     thread_id: str) -> str:
    """C = SHA256(preimage) as 0x + 64 hex. node_id and the salt stay off-chain; only C goes on-chain."""
    if allocated > max_quota:
        raise ValueError(f"Range constraint violated: allocated {allocated} > quota {max_quota}")
    return "0x" + hashlib.sha256(_preimage(node_id, reading, allocated, max_quota, thread_id)).hexdigest()


def verify_commitment(commitment: str, node_id: str, reading: float, allocated: float,
                      max_quota: float, thread_id: str) -> bool:
    """Audit helper: recompute the commitment from the private witness and compare (off-chain)."""
    try:
        return hmac.compare_digest(
            build_commitment(node_id, reading, allocated, max_quota, thread_id), commitment)
    except ValueError:
        return False


def _web3():
    from web3 import Web3  # lazy: unit tests do not need web3 installed
    return Web3(Web3.HTTPProvider(os.getenv("WEB3_RPC_URL", "http://localhost:8545")))


def _contract(w3, info):
    from web3 import Web3
    return w3.eth.contract(address=Web3.to_checksum_address(info["address"]), abi=info["abi"])


def verify_on_chain(commitment: str, node_id: str, reading: float, allocated: float,
                    max_quota: float, thread_id: str) -> dict:
    """Selective disclosure: the auditor reveals the witness to the contract (an eth_call, no transaction,
    nothing is written) and TuniSovereignLedger.verifyDisclosure recomputes sha256 ON-CHAIN, checks that it
    matches the anchored commitment and public inputs, and re-checks allocated <= maxQuota <= reading.
    Falls back to the local recomputation (checked_on='local') when no chain is reachable, unless
    SETTLEMENT_MODE=chain, which raises instead."""
    local = verify_commitment(commitment, node_id, reading, allocated, max_quota, thread_id)
    if os.getenv("SETTLEMENT_MODE", "auto").lower() == "simulated":
        return {"valid": local, "checked_on": "local", "local_match": local}
    try:
        info = json.loads(DEPLOYMENT_FILE.read_text(encoding="utf-8"))
        w3 = _web3()
        if not w3.is_connected():
            raise ConnectionError("blockchain RPC unreachable")
        ok = _contract(w3, info).functions.verifyDisclosure(
            bytes.fromhex(commitment[2:]), node_id, _to_uint(reading), _to_uint(allocated),
            _to_uint(max_quota), thread_id, _salt(node_id, thread_id)).call()
        return {"valid": bool(ok), "checked_on": "chain", "local_match": local}
    except Exception:
        if os.getenv("SETTLEMENT_MODE", "auto").lower() == "chain":
            raise
        return {"valid": local, "checked_on": "local", "local_match": local}


def _public_inputs(governorate: str, allocated: float, max_quota: float) -> dict:
    return {"governorate": governorate, "allocated_units": allocated,
            "max_quota_units": max_quota, "range_valid": allocated <= max_quota}


def _simulated(commitment, governorate, thread_id, allocated, max_quota) -> dict:
    tx = "0x" + hashlib.sha256(f"{commitment}|{governorate}|{thread_id}".encode()).hexdigest()
    return {"commitment_hash": commitment, "tx_hash": tx, "block_number": 0,
            "network": "simulated-offline", "simulated": True,
            "public_inputs": _public_inputs(governorate, allocated, max_quota)}


def _anchor_on_chain(commitment, governorate, thread_id, allocated, max_quota) -> dict:
    info = json.loads(DEPLOYMENT_FILE.read_text(encoding="utf-8"))
    w3 = _web3()
    if not w3.is_connected():
        raise ConnectionError("blockchain RPC unreachable")
    contract = _contract(w3, info)
    fn = contract.functions.anchorZKSettlement(
        bytes.fromhex(commitment[2:]), governorate, thread_id,
        _to_uint(allocated), _to_uint(max_quota))

    key = os.getenv("WEB3_PRIVATE_KEY")
    if key:
        acct = w3.eth.account.from_key(key)
        tx = fn.build_transaction({"from": acct.address,
                                   "nonce": w3.eth.get_transaction_count(acct.address)})
        tx_hash = w3.eth.send_raw_transaction(acct.sign_transaction(tx).raw_transaction)
    else:
        tx_hash = fn.transact({"from": w3.eth.accounts[0]})  # Anvil unlocked account

    rcpt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)
    if rcpt["status"] != 1:
        raise RuntimeError("anchorZKSettlement reverted on-chain")
    return {"commitment_hash": commitment, "tx_hash": tx_hash.hex() if tx_hash.hex().startswith("0x")
            else "0x" + tx_hash.hex(),
            "block_number": rcpt["blockNumber"], "network": f"anvil-{w3.eth.chain_id}",
            "simulated": False,
            "public_inputs": _public_inputs(governorate, allocated, max_quota)}


def settle_on_chain(node_id: str, reading: float, allocated: float,
                    max_quota: float, governorate: str, thread_id: str) -> dict:
    commitment = build_commitment(node_id, reading, allocated, max_quota, thread_id)
    mode = os.getenv("SETTLEMENT_MODE", "auto").lower()
    if mode == "simulated":
        return _simulated(commitment, governorate, thread_id, allocated, max_quota)
    try:
        return _anchor_on_chain(commitment, governorate, thread_id, allocated, max_quota)
    except Exception:
        if mode == "chain":
            raise
        return _simulated(commitment, governorate, thread_id, allocated, max_quota)
