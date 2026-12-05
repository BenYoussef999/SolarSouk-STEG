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
    return int(round(value * UNIT_SCALE))


def _salt(node_id: str, thread_id: str) -> str:
    """Per-settlement salt derived from a server-side secret. Unguessable without the secret,
    never written on-chain, and recomputable by the operator to audit a commitment."""
    secret = get_secret("ZK_SALT_SECRET", "dev-only-change-me").encode()
    return hmac.new(secret, f"{node_id}|{thread_id}".encode(), hashlib.sha256).hexdigest()


def build_commitment(node_id: str, reading: float, allocated: float, max_quota: float,
                     thread_id: str) -> str:
    """C = SHA256(node_id | reading | allocated | quota | thread_id | salt) as 0x + 64 hex.
    node_id and the raw reading stay off-chain; only C goes on-chain."""
    if allocated > max_quota:
        raise ValueError(f"Range constraint violated: allocated {allocated} > quota {max_quota}")
    witness = f"{node_id}|{reading:.2f}|{allocated:.2f}|{max_quota:.2f}|{thread_id}|{_salt(node_id, thread_id)}"
    return "0x" + hashlib.sha256(witness.encode()).hexdigest()


def verify_commitment(commitment: str, node_id: str, reading: float, allocated: float,
                      max_quota: float, thread_id: str) -> bool:
    """Audit helper: recompute the commitment from the private witness and compare."""
    try:
        return hmac.compare_digest(
            build_commitment(node_id, reading, allocated, max_quota, thread_id), commitment)
    except ValueError:
        return False


def _public_inputs(governorate: str, allocated: float, max_quota: float) -> dict:
    return {"governorate": governorate, "allocated_units": allocated,
            "max_quota_units": max_quota, "range_valid": allocated <= max_quota}


def _simulated(commitment, governorate, thread_id, allocated, max_quota) -> dict:
    tx = "0x" + hashlib.sha256(f"{commitment}|{governorate}|{thread_id}".encode()).hexdigest()
    return {"commitment_hash": commitment, "tx_hash": tx, "block_number": 0,
            "network": "simulated-offline", "simulated": True,
            "public_inputs": _public_inputs(governorate, allocated, max_quota)}


def _anchor_on_chain(commitment, governorate, thread_id, allocated, max_quota) -> dict:
    from web3 import Web3  # lazy: unit tests do not need web3 installed

    info = json.loads(DEPLOYMENT_FILE.read_text(encoding="utf-8"))
    w3 = Web3(Web3.HTTPProvider(os.getenv("WEB3_RPC_URL", "http://localhost:8545")))
    if not w3.is_connected():
        raise ConnectionError("blockchain RPC unreachable")
    contract = w3.eth.contract(address=Web3.to_checksum_address(info["address"]), abi=info["abi"])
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
