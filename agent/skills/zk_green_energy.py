"""ZKGreenEnergyOriginProverSkill (Track 07, skill 3 of 3).

Statement proven:  claimed_green_kwh <= generated_kwh  (you cannot sell more green energy than
your inverter generated). Uses the same salted-hash commitment as the settlement layer, so the
commitment produced here is exactly the one anchored on-chain.

Honest scope: this is a hash COMMITMENT with a range check, not a zk-SNARK. The contract sees the
claimed kWh and the cap (the window's metered total), because it enforces claim <= cap itself. What
stays off-chain: the node identity, the salt and the raw 10-minute telemetry. An auditor can open the
commitment on-chain with TuniSovereignLedger.verifyDisclosure (see agent.settlement.verify_on_chain)."""
from pydantic import BaseModel, Field

from agent.settlement import build_commitment, verify_commitment
from agent.skills.base import BaseAgentSkill


class ZKGreenInput(BaseModel):
    node_id: str
    thread_id: str
    generated_kwh: float = Field(ge=0)
    claimed_green_kwh: float = Field(ge=0)


class ZKGreenOutput(BaseModel):
    compliant: bool
    commitment_hash: str | None
    statement: str
    public_inputs: dict


class ZKGreenEnergyOriginProverSkill(BaseAgentSkill):
    name = "zk_green_energy_origin_prover"
    description = "Proves claimed green kWh <= metered generation via a salted commitment."
    input_model, output_model = ZKGreenInput, ZKGreenOutput

    def execute(self, data: ZKGreenInput) -> ZKGreenOutput:
        compliant = data.claimed_green_kwh <= data.generated_kwh
        public = {"claimed_green_kwh": data.claimed_green_kwh, "max_green_kwh": data.generated_kwh,
                  "range_valid": compliant}
        statement = "claimed_green_kwh <= generated_kwh"
        if not compliant:  # a violating claim is never committed
            return ZKGreenOutput(compliant=False, commitment_hash=None, statement=statement, public_inputs=public)
        commitment = build_commitment(data.node_id, reading=data.generated_kwh,
                                      allocated=data.claimed_green_kwh, max_quota=data.generated_kwh,
                                      thread_id=data.thread_id)
        return ZKGreenOutput(compliant=True, commitment_hash=commitment, statement=statement, public_inputs=public)

    @staticmethod
    def verify(commitment: str, node_id: str, thread_id: str, generated_kwh: float, claimed_green_kwh: float) -> bool:
        """Auditor-side recomputation from the private witness."""
        return verify_commitment(commitment, node_id, generated_kwh, claimed_green_kwh, generated_kwh, thread_id)
