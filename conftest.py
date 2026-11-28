# Makes the repo root importable for pytest (agent.*, backend.*)

import os
os.environ['SETTLEMENT_MODE'] = 'simulated'  # tests never touch the chain

import os
os.environ['SETTLEMENT_MODE'] = 'simulated'  # tests never touch the chain
