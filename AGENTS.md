# AGENTS.md — SolarSouk-STEG (DS2 Track 7)

Context file for any AI coding agent (and for humans) working in this repository. Read this first;
open `SKILL.md` only when you touch a skill or the MCP server (progressive disclosure).

## What this project is
Track 7 of DS2 "TuniSovereign-AI": solar micro-grid telemetry from Tozeur / Kebili / Tataouine / Sfax
-> anomaly detection + forecasting -> a cyclic LangGraph agent that schedules irrigation pumps into the
solar peak and settles *verified green kWh* on-chain through a salted-commitment ZK-style proof.

```
simulator (HMAC-signed gRPC packets) -> grpc_service -> SolarTelemetryReading (Django ORM)
   -> ML scan (IsolationForest + rolling z + physical rules) -> CRITICAL => agent.runner.run_agent
agent/graph.py: intake -> anomaly -> forecast -> mcp_policy -> pump_optimizer -> policy_gate
   gate -> zk_prover -> settlement (Web3.py -> TuniSovereignLedger.sol on Anvil)
   gate -> replan -> gate   (self-correction loop, max 3)   | -> alert_auditor | -> no_settlement
REST (DRF + JWT) / GraphQL (Strawberry + DataLoader) / SSE (/api/v1/stream/) -> dashboard
Django signals -> n8n webhook (CRITICAL anomaly, anchored receipt); n8n cron -> /api/v1/external-context/
```

## Layout (Track 7 code you should edit)
| Path | Role |
|---|---|
| `config/` | settings (secure by default), urls, asgi, `env_secrets.get_secret` |
| `backend/tunisovereign_core/models.py` | `StakeholderUser` (4 roles), `CooperativeUnit`, `ResourceNodePlot`, `SolarTelemetryReading`, `SolarMLAnalysisEvent`, `AnomalyAndForecastEvent`, `AgentLoopExecution`, `OnChainZKReceipt`, `ExternalWeatherContext` |
| `backend/tunisovereign_core/api_rest.py` | DRF viewsets, JWT claims, role + governorate scoping |
| `backend/tunisovereign_core/schema_graphql.py` | Strawberry schema, DataLoaders (query count asserted constant) |
| `backend/tunisovereign_core/sse.py` | async Server-Sent Events stream, same scoping rules as REST |
| `backend/tunisovereign_core/solar_ml*.py`, `solar_forecasting.py` | detector, services, synthetic data, evaluation |
| `grpc_service/`, `protos/`, `simulator/` | contract-first ingestion + signed telemetry generator |
| `agent/` | graph, nodes, state, checkpointer, settlement, runner, `skills/` |
| `mcp_server/solarsouk_mcp.py` | FastMCP server `SolarGridMCP` (Track 7) |
| `contracts/` | `TuniSovereignLedger.sol` (anchor + `verifyDisclosure`), `deploy.py` |
| `frontend/` | `user.html` (farmers), `console.html` (governorate map, agent-loop trace inspector, live stream, receipt verifier) |
| `tests/` | everything; runs offline |

The Track 1 (water) starter code has been removed; nothing in this repository is Track 1 any more.

## Commands
```bash
pip install -r requirements.txt
python -m pytest                                # full suite, in-memory SQLite, no Docker or env vars needed
docker compose up --build                       # db, redis, anvil, web(:8000), grpc(:50051), n8n(:5678)   # UI: http://localhost:8000/ (users) and /console/ (map, trace inspector, receipt verifier)
python manage.py seed_demo                      # demo users (one per role) + 4 solar nodes
python manage.py rungrpc                        # gRPC ingestion server
python simulator/tunisian_simulator.py --scenario evening-overload   # normal | voltage | evening-overload
python run_scenario.py overclaim                # agent scenarios: ok | overclaim | voltage
python -m backend.tunisovereign_core.solar_ml_evaluation            # precision / recall / F1 (single + multi-seed)
curl -N -H "Authorization: Bearer $JWT" "http://localhost:8000/api/v1/stream/?replay=5"   # live SSE
```

## Configuration and secrets (hard rules)
- `DJANGO_DEBUG` defaults to **0**. With DEBUG off the app refuses to start without `DJANGO_SECRET_KEY`
  (>= 32 chars; it signs the JWTs). Never commit `.env`.
- `ZK_SALT_SECRET`, `GRPC_HMAC_SECRET`, `GRPC_API_KEY`, `N8N_SHARED_SECRET` go through
  `config.env_secrets.get_secret`: a public dev default exists **only** when `DJANGO_DEBUG=1`.
- Use `SETTLEMENT_MODE=chain` for demos. `auto` silently falls back to a *labelled* simulated receipt
  (`is_verified_on_chain=False`) if the chain is down; `simulated` never touches the chain (tests).

## Invariants — do not break these
1. **`policy_gate_node` is deterministic code, never an LLM.** It re-verifies claim <= generation,
   voltage band and evening blackout independently of upstream skills.
2. **A violating claim is never committed or anchored.** `ZKGreenEnergyOriginProverSkill` returns
   `compliant=False, commitment_hash=None`; the contract also reverts if `allocated > max`.
3. **Privacy:** node id, raw readings and the salt stay off-chain. Only the commitment, governorate,
   thread id and the claimed/cap units go on-chain (the cap is the window's metered total, so that total is public). SSE/REST must not expose raw telemetry or witnesses.
4. **Scoping:** `COOP_MEMBER` and `REGIONAL_AUDITOR` only see their own governorate in REST, GraphQL and SSE.
5. **Skills** subclass `BaseAgentSkill`, take/return Pydantic models, are cached per process via
   `solar_registry.py` (training a model takes seconds), and have a unit test.
6. Time: stored timestamps are UTC; "evening" and pump hours use Tunis local time (`timeutil.to_local_naive`).
7. Every executed graph node (including each replan pass) is recorded as `node::<name>` in `skills_trace` and stored in
   `AgentLoopExecution.graph_path`; the console's trace inspector replays it.
8. The LangGraph state is checkpointed to PostgreSQL after every node (`AGENT_CHECKPOINTER=memory` only for tests).

## Honest scope / known limitations (say these in the defense before being asked)
- The "ZK" layer is a **salted SHA-256 commitment with a range check**, not a zk-SNARK. The contract sees the
  claimed and cap units. The commitment is opened by *selective disclosure*: `verifyDisclosure` (an `eth_call`, no
  transaction) recomputes the SHA-256 on-chain and checks `allocated <= maxQuota <= reading` against the anchored
  public inputs; `POST /api/v1/zk-receipts/<id>/verify/` (auditors/admins) drives it. `max_quota` is the metered
  generation of the window, supplied by the agent: trust rests on the HMAC-signed gRPC telemetry.
- Net-metering tariff (0.25 TND/kWh) and carbon factor (0.5 kg/kWh) are **course-illustrative**, not official STEG/ANME values.
- ML metrics come from a **synthetic** generator. The physical rules (voltage, feeder, pump overload) were
  written from the spec's thresholds and the generator injects those same fault types, so recall is optimistic;
  treat the multi-seed numbers as a regression guard, not field performance.
- `DarjaDialectParserSkill` parses solar requests (`SELL_GREEN_ENERGY`, `PUMP_SCHEDULE_REQUEST`, `FAULT_REPORT`,
  `STATUS_QUERY`; kWh, voltage, battery %). Its output only feeds `parsed_intent`/`confidence`: the text never sets the
  claim, the gate and prover use signed telemetry. Replies in Darja come from `skills/darja_reply.py` (templates built
  from verified numbers) and from the n8n boundary alerts.
- Pump-overload rule assumes a 7 kW rated pump (`solar_ml.PUMP_RATED_KW`); change it per site.

## Conventions
Python 3.12, type hints, Pydantic v2 at every skill/tool boundary, no network in tests, no bare `except`
in new code, comments explain *why*. When you change behaviour, add or update a test in `tests/`.
