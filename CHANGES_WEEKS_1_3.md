# Changes to Weeks 1-3 (review fixes)

Run everything offline with `pipenv run python -m pytest` (in-memory SQLite, no Postgres/Docker needed).

## Week 1: API layer
- **REST** (`api_rest.py`): `/api/auth/register/` (always creates COOP_MEMBER, strong-password + wallet validation,
  throttled), real role permissions, governorate scoping, `?param=` filtering (bad values -> 400), pagination,
  members can only post telemetry / trigger the agent for nodes they own, `/darja-intent/` now authenticated + validated.
  New endpoints: `nodes`, `solar-telemetry`, `solar-analyses`, `agent-executions`.
- **GraphQL** (`schema_graphql.py`): reads the database; JWT auth + governorate scoping; DataLoaders
  (constant 4 nested queries regardless of data size; asserted by a test).
- **gRPC** (`grpc_service/`): real servicer (signed packets -> `SolarTelemetryReading`, ML scan, agent on CRITICAL),
  `TriggerUrgentAudit` guarded by `x-api-key`. Stubs are generated on first use. Run: `python manage.py rungrpc`.
- **Simulator**: Track 07 solar telemetry, 3 scenarios. **`manage.py seed_demo`** creates users + nodes.
- **Models** (migration 0002): `AgentLoopExecution.node` FK (needed for the nested query) and a unique
  `(node, timestamp)` constraint on `SolarTelemetryReading`. -> update the UML class diagram.
- `Pipfile` duplicate key removed; `pytest-django` added (run `pipenv lock`).

## Week 2
- `PumpPeakShavingOptimizerSkill`, `ZKGreenEnergyOriginProverSkill` (the 2 missing Track 07 skills).
- `SolarGridMCP`: 2nd resource (net-metering policy) + 3rd tool (`optimize_pump_schedule`).
- Skills are cached per process (`solar_registry.py`); analysis windows are relative to the latest reading;
  evening/pump hours use Tunis local time (was UTC). Removed dead duplicates `solar_energy.py`, `solar_synthetic.py`.

## Week 3
- Agent rewritten for Track 07 with the same cyclic structure: intake -> anomaly -> forecast -> MCP policy ->
  pump optimizer -> policy gate -> (ZK prover -> settlement | replan loop | auditor alert | nothing-to-settle).
  The ML result now influences the decision (out-of-band voltage blocks settlement).
- Checkpointer: Postgres by default, `AGENT_CHECKPOINTER=memory` for tests/experiments.

## Not touched (Week 4)
Dashboard, n8n workflow, Dockerfile/compose, README, Channels (SSE/WebSockets).
`agent/langgraph_agent.py` (old sequential Track 1 function) is kept only because the dashboard still imports it.
