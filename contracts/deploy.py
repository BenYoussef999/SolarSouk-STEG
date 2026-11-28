"""Compile TuniSovereignLedger.sol and deploy it to Anvil / an L2 testnet.

Run from the repo root (Anvil must be up:  docker compose up -d anvil-blockchain):
    python -m contracts.deploy

Writes contracts/deployment.json (address + ABI + chain id), read by agent/settlement.py.
Env: WEB3_RPC_URL (default http://localhost:8545), WEB3_PRIVATE_KEY (optional; Anvil's
unlocked account 0 is used when absent).
"""
import json
import os
from pathlib import Path

from solcx import compile_source, install_solc
from web3 import Web3

SOLC_VERSION = "0.8.24"
CONTRACT_DIR = Path(__file__).resolve().parent
SOURCE = CONTRACT_DIR / "TuniSovereignLedger.sol"
DEPLOYMENT_FILE = CONTRACT_DIR / "deployment.json"


def deploy() -> dict:
    rpc = os.getenv("WEB3_RPC_URL", "http://localhost:8545")
    w3 = Web3(Web3.HTTPProvider(rpc))
    if not w3.is_connected():
        raise SystemExit(f"Cannot reach the chain at {rpc}. Is Anvil running?")

    install_solc(SOLC_VERSION)
    compiled = compile_source(
        SOURCE.read_text(encoding="utf-8"),
        output_values=["abi", "bin"],
        solc_version=SOLC_VERSION,
    )
    _, iface = next(iter(compiled.items()))
    contract = w3.eth.contract(abi=iface["abi"], bytecode=iface["bin"])

    key = os.getenv("WEB3_PRIVATE_KEY")
    if key:
        acct = w3.eth.account.from_key(key)
        tx = contract.constructor().build_transaction({
            "from": acct.address,
            "nonce": w3.eth.get_transaction_count(acct.address),
        })
        tx_hash = w3.eth.send_raw_transaction(acct.sign_transaction(tx).raw_transaction)
    else:
        tx_hash = contract.constructor().transact({"from": w3.eth.accounts[0]})

    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=60)
    info = {
        "address": receipt["contractAddress"],
        "abi": iface["abi"],
        "chain_id": w3.eth.chain_id,
        "deploy_tx_hash": tx_hash.hex(),
    }
    DEPLOYMENT_FILE.write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"TuniSovereignLedger deployed at {info['address']} (chain {info['chain_id']})")
    return info


if __name__ == "__main__":
    deploy()
