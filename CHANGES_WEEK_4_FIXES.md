# Final-review fixes (own code only; starter-template files intentionally untouched)

Suite: 191 tests pass offline (`python -m pytest`, no env vars needed). Was 174.

## Added
- **Real-time SSE stream** `GET /api/v1/stream/` (`backend/tunisovereign_core/sse.py`): async, JWT (header or
  `?access_token=`), governorate-scoped like REST, events `anomaly | solar_analysis | agent_execution | zk_receipt`,
  `?replay=N`, `?once=1`. `tests/test_sse.py` (8 tests, incl. an open stream receiving an event created afterwards).
- `AGENTS.md` and `SKILL.md` (context harness requested by the course email).
- `config/env_secrets.py::get_secret` — one rule for every secret.
- Pump-overload physical rule (`PUMP_OVERLOAD`, > 125 % of 7 kW rated) in `solar_ml.py`.
- `SolarAnomalyEvaluation.run_multi_seed()` (mean +/- std over 8 seeds).
- `tests/test_hardening_and_fixes.py` (9 tests).

## Fixed
- **Forecaster assumed noon sun all night** on long horizons (persisted last irradiance/battery). Now blends
  persistence with a learned hour-of-day climatology. Effect: night generation ~12 kWh -> < 1 kWh; the pump
  scheduler no longer proposes 23:00 and no longer reports 100 % solar coverage for it. One-step R^2 unchanged (0.99).
- **ML precision**: `contamination` 0.04 -> 0.01 (the benchmark's real anomaly rate is ~1 %), `z_threshold`
  3.0 -> 3.5, plus the pump rule. Single seed: P 0.53 / R 0.81 / F1 0.64 -> P 0.95 / R 1.00 / F1 0.98.
  8-seed mean: F1 0.944 +/- 0.021. (Synthetic data; see AGENTS.md for the caveat.)
- **Secrets / config**: `DEBUG` off by default; `DJANGO_SECRET_KEY` required (>= 32 chars) when DEBUG is off;
  `ALLOWED_HOSTS` no longer `*`; `ZK_SALT_SECRET`, `GRPC_HMAC_SECRET`, `GRPC_API_KEY`, `N8N_SHARED_SECRET`
  have no public fallback outside DEBUG. `docker-compose.yml` passes labelled demo defaults and `SETTLEMENT_MODE=chain`.
- `run_scenario.py` rewritten for Track 07 (it still built a Track 1 state and crashed in `intake_node`).
- SSE race found by test: baseline cursor is now taken before the first byte is sent.

## Removed
- `apply_n8n.py` — one-shot patcher that would overwrite `n8n_bridge.py`, `urls.py`, `apps.py` and the compose file if re-run.
- `agent/skills/solar_energy.py`, `backend/tunisovereign_core/solar_synthetic.py` — dead duplicates the
  Week 1-3 changelog already claimed were removed.

## Still open (not touched on purpose)
Starter-owned: `dashboard/streamlit_command_center.py`, `README.md`, `contracts/web3_zk_client.py`, Track 1
leftovers, `:latest` image tags.  Own: Darja parser still water-oriented; update UML for the 3 added
models/fields; refresh the stale "67 passed" and "scenarios" screenshots; slides, video.
