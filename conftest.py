# Makes the repo root importable for pytest (agent.*, backend.*) and keeps tests offline.
import os

os.environ["SETTLEMENT_MODE"] = "simulated"  # tests never touch the chain
os.environ.setdefault("ZK_SALT_SECRET", "test-secret")
os.environ["AGENT_CHECKPOINTER"] = "memory"  # tests never need PostgreSQL for the agent checkpointer
