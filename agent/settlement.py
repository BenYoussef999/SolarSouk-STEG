
"""STUB de settle_on_chain. Le Membre 5 remplacera le corps par le vrai code Web3.py
en gardant EXACTEMENT la meme signature et le meme format de retour."""
import hashlib
 
 
def settle_on_chain(node_id: str, reading: float, allocated: float,
                    max_quota: float, governorate: str,
                    thread_id: str) -> dict:
    # retourne {"commitment_hash": "0x...", "tx_hash": "0x...", "block_number": int}
    if allocated > max_quota:
        raise ValueError("Quota breach rejected")
    witness = f"{node_id}|{reading:.2f}|{max_quota:.2f}|stub-salt"
    commitment = "0x" + hashlib.sha256(witness.encode()).hexdigest()
    tx = "0x" + hashlib.sha256(f"{commitment}|{governorate}|{thread_id}".encode()).hexdigest()
    return {"commitment_hash": commitment, "tx_hash": tx, "block_number": 1024}