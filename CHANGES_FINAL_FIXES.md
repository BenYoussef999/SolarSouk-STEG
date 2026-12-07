# Final fixes (Dec 7)

* **Track 1 removed.** Deleted `agent/langgraph_agent.py`, `agent/skills/{tunisovereign_skills,soil_anomaly,zk_water_compliance}.py`,
  `mcp_server/tunisovereign_mcp.py`, `ml_anomaly/ml_detector/ml_synthetic/ml_services`, `contracts/web3_zk_client.py`,
  the Streamlit starter dashboard (service, file, `streamlit`/`plotly` requirements, port 8501), `Pipfile*`.
  Darja parser is Track 7 only (water vocabulary and `domain` parameter removed). Model defaults are Track 7
  (`Tozeur`, `Track_07_SolarSouk_STEG`). Tests for the removed code replaced by `test_solar_mcp.py` etc.
* **README, AGENTS.md, SKILL.md** rewritten for Track 7.
* **Dashboard.** `/console/` gained a governorate map (marker = worst recent anomaly), an agent-loop trace inspector
  (replays the exact LangGraph path incl. each replan pass, MCP calls, skills, parsed intent) and a per-receipt
  *Verify* button. New model field `AgentLoopExecution.graph_path` (migration 0004): add it to the UML class diagram.
* **ZK.** Commitment preimage is now fixed-width and reproducible in Solidity. `verifyDisclosure` recomputes it
  on-chain; `agent.settlement.verify_on_chain` and `POST /api/v1/zk-receipts/<id>/verify/` use it.
  `contracts/deployment.json` was removed (stale ABI): `python -m contracts.deploy` (run by compose) regenerates it.
* **Not changed:** the layer is still a commitment, not a zk-SNARK, and is described that way everywhere.
