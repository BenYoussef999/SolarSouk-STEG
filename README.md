# SolarSouk-STEG: DS2 Track 7 (TuniSovereign-AI, 2026–2027)

Autonomous agrivoltaic micro-grid balancing with verified green-kWh settlement on a blockchain.
Farms and SMEs in Tozeur, Kebili, Tataouine and Sfax stream solar telemetry; the platform detects grid faults,
forecasts generation, schedules irrigation pumps into the solar peak, and anchors a privacy-preserving
commitment for every verified green-kWh claim.

**Stack:** Python 3.12 · Django 6 · DRF + SimpleJWT · Strawberry GraphQL (DataLoader) · gRPC (proto3) ·
Django Channels/SSE · scikit-learn · LangGraph (PostgreSQL checkpoints) · FastMCP · Groq (llama-3.3-70b) ·
Solidity 0.8 · Web3.py · Foundry Anvil · n8n · vanilla-JS SPA.

## Architecture

```text
simulator ──gRPC (HMAC-signed)──► grpc_service ──► Django 6 hub (REST · GraphQL · SSE) ──► PostgreSQL / Redis
                                                        │ CRITICAL anomaly
                                                        ▼
        LangGraph:  intake → anomaly_check → forecast → mcp_policy → pump_optimizer → policy_gate
                    policy_gate ─ compliant ─► zk_prover → settlement (Web3.py → TuniSovereignLedger.sol on Anvil)
                    policy_gate ─ fixable ───► replan ──► policy_gate        (self-correction loop, max 3)
                    policy_gate ─ otherwise ─► alert_auditor | no_settlement
        FastMCP server SolarGridMCP (2 resources, 3 tools) ◄── called by the graph nodes
        n8n: daily Open-Meteo poll → /api/v1/external-context/ ;  Django webhooks → n8n alerts / audit receipts
```

The three Track 7 agent skills (all `BaseAgentSkill`, Pydantic in/out, unit-tested):
`IrradianceAndLoadForecasterSkill`, `PumpPeakShavingOptimizerSkill`, `ZKGreenEnergyOriginProverSkill`.
Helpers around them: solar anomaly detector, `DarjaDialectParserSkill` (Groq with rule-based fallback) and a
template-based Darja reply composer.

## Run it

```bash
cp .env.example .env            # set your own secrets; never commit .env
docker compose up --build       # db, redis, anvil, web, grpc, n8n
```

| URL | What |
|---|---|
| http://localhost:8000/ | user app: telemetry chart, "ask the agent", recent runs |
| http://localhost:8000/console/ | command center: **governorate map**, **agent-loop trace inspector**, endpoint health, live SSE log, **on-chain receipt verifier** |
| http://localhost:8000/graphql/ | GraphQL gateway |
| localhost:50051 | gRPC ingestion (`protos/tunisovereign.proto`) |
| http://localhost:5678 | n8n (import `workflows/tunisovereign_n8n_boundary_workflow.json`) |

```bash
python simulator/tunisian_simulator.py --scenario evening-overload   # normal | voltage | evening-overload
python run_scenario.py overclaim                                     # agent scenarios: ok | overclaim | voltage
python -m backend.tunisovereign_core.solar_ml_evaluation             # precision / recall / F1
python -m pytest                                                     # whole suite, offline, no Docker
```

Without Docker: `pip install -r requirements.txt`, `python manage.py migrate && python manage.py seed_demo`,
start Anvil (`anvil`), `python -m contracts.deploy`, then `daphne config.asgi:application`.
Set `SETTLEMENT_MODE=chain` for demos so a down chain fails loudly instead of producing a simulated receipt.

## Zero-knowledge layer: what it is and is not

A salted SHA-256 **commitment with a range check**, not a zk-SNARK.
`C = sha256(sha256(nodeId) ‖ reading ‖ claimed ‖ cap ‖ sha256(threadId) ‖ salt)`; the salt is an HMAC of a
server secret. On-chain: `C`, governorate, thread id, claimed and cap units (the cap is the window's metered total,
so that total is public). Off-chain: node identity, salt, raw 10-minute telemetry.

* `anchorZKSettlement` rejects `claimed > cap` and double anchoring.
* `verifyDisclosure` (read-only `eth_call`) lets an auditor open a commitment: the contract recomputes the SHA-256
  **on-chain** and checks it against the anchored values and `claimed ≤ cap ≤ reading`.
  Driven by `POST /api/v1/zk-receipts/<id>/verify/` (auditor/admin) and the console's *Verify* button.

## Where each rubric item lives

| Rubric (20 pts) | Code | Tests |
|---|---|---|
| 1 REST / GraphQL / gRPC (3.5) | `backend/tunisovereign_core/api_rest.py`, `schema_graphql.py`, `grpc_service/`, `protos/` | `test_graphql.py`, grpc and REST tests |
| 2 Models, UML, 4-role JWT (2.5) | `models.py`, `api_rest.py` (claims, permissions), `config/settings.py` | auth / permission tests |
| 3 Simulator + ML (2.0) | `simulator/`, `solar_ml*.py`, `solar_ml_evaluation.py` | `test_solar_ml.py`, `test_solar_services.py` |
| 4 LangGraph + MCP + skills (4.0) | `agent/graph.py`, `nodes.py`, `checkpoint.py`, `mcp_server/solarsouk_mcp.py`, `agent/skills/` | `test_agent_graph.py`, `test_solar_mcp.py`, skill tests |
| 5 Contract + ZK (1.5) | `contracts/TuniSovereignLedger.sol`, `agent/settlement.py` | `test_ledger_contract.py`, `test_settlement.py`, `test_zk_green.py` |
| 6 Dashboard, SSE, n8n, Docker (1.5) | `frontend/`, `sse.py`, `n8n_bridge.py`, `workflows/`, `docker-compose.yml` | SSE / n8n tests |

## Honest limitations

* ML metrics come from a synthetic generator whose fault types match the detector's physical rules, so recall is
  optimistic. Use them as a regression guard, not field performance.
* Net-metering tariff (0.25 TND/kWh) and carbon factor (0.5 kg/kWh) are course-illustrative, not STEG/ANME figures.
* The pump-overload rule assumes a 7 kW pump (`solar_ml.PUMP_RATED_KW`).
* The map outline is schematic. Marker positions are governorate centres, not node GPS coordinates.

See `AGENTS.md` for invariants and conventions, `SKILL.md` for the skill and MCP contracts.
