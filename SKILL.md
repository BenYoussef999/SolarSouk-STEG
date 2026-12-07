# SKILL.md — Agent Skills & MCP tools (Track 7)

Progressive-disclosure catalogue: each entry says **when to use it**, its **contract**, its **guarantees**
and **where it is tested**. All skills extend `agent/skills/base.py::BaseAgentSkill`
(`run(dict) -> dict`: validate input -> `execute` -> validate output) and are instantiated through
`agent/skills/solar_registry.py` (cached) where they train a model.

## 1. DarjaDialectParserSkill — `darja_dialect_parser`
- **Use when:** free text / SMS / voice transcript (Tunisian Darja, French, Arabic script) arrives with a request.
- **In:** `text` (1-1000 chars), `default_governorate`, (Track 7 vocabulary only).
- **Out:** `governorate` (whitelisted), `intent_type` (solar: `SELL_GREEN_ENERGY` | `PUMP_SCHEDULE_REQUEST` |
  `FAULT_REPORT` | `STATUS_QUERY`), `requested_units` + `unit` (kWh; 0 = not stated), `urgent`, `reported_voltage_v`,
  `reported_battery_pct`, `detected_dialect`, `confidence`, `source` (`groq` | `fallback`), `raw_excerpt`.
- **Guarantees:** the LLM (Groq `llama-3.3-70b`) only fills a fixed schema; any bad output, missing key or
  network failure falls back to deterministic rules. Text is treated as untrusted input.
- **Limit:** the fallback is keyword-based (Arabizi, French, Arabic script); unusual phrasing relies on the LLM path.
- **Tests:** `tests/test_darja.py`

## 2. IrradianceAndLoadForecasterSkill — `irradiance_and_load_forecaster`
- **Use when:** you need expected generation and pump load for the next hours.
- **In:** `node_code`, `readings` (>= 7 rows with generation, battery, pump load, irradiance), `horizon_steps` (1-144, 10-min steps).
- **Out:** `forecasts[{timestamp, generation_kwh, pump_load_kw}]`, `recommended_pump_windows`, `scheduling_reason`.
- **Guarantees:** Random Forest, recursive. Future irradiance/battery blend persistence (short term) with the
  learned hour-of-day climatology (long term), so a 16 h forecast crosses the night correctly. Outputs are >= 0.
- **Tests:** `tests/test_solar_ml.py`, `tests/test_hardening_and_fixes.py`

## 3. SolarGridAnomalySkill — `solar_grid_anomaly_detection`  (exposed as MCP tool `analyze_solar_telemetry`)
- **Use when:** a telemetry window must be classified before anything is settled.
- **In:** `node_code`, `readings` (>= 20 rows incl. voltage and feeder load).
- **Out:** `is_anomaly`, `severity` (NONE/LOW/MEDIUM/CRITICAL), `anomaly_type` (e.g. `PUMP_OVERLOAD`),
  `isolation_forest_score`, `rolling_z_score`, `voltage_out_of_range`, `evening_feeder_overload`.
- **Logic:** physical rules fire immediately (voltage outside 220 V +/- 6 %, feeder > 92 % at low evening
  irradiance, pump > 125 % of rated); otherwise IsolationForest AND rolling z-score must agree.
  Defaults: `contamination=0.01`, `z_threshold=3.5`.
- **Tests:** `tests/test_solar_ml.py`, `tests/test_hardening_and_fixes.py`

## 4. PumpPeakShavingOptimizerSkill — `pump_peak_shaving_optimizer`  (MCP tool `optimize_pump_schedule`)
- **Use when:** you have a forecast and must choose pump hours.
- **In:** `forecasts` (>= 6 steps), `required_pump_hours` (default 5), `pump_power_kw` (default 7).
- **Out:** `schedule`, `recommended_pump_windows`, `solar_coverage_pct`, `forecast_evening_pump_kwh_shifted`,
  `fully_scheduled`, `reason`.
- **Guarantees:** deterministic, no LLM; never schedules inside 17:00-22:59 local; only hours >= 20 % of the peak solar rate.
- **Tests:** `tests/test_pump_optimizer.py`

## 5. ZKGreenEnergyOriginProverSkill — `zk_green_energy_origin_prover`
- **Use when:** the policy gate accepted a claim and it must be committed before settlement.
- **In:** `node_id`, `thread_id`, `generated_kwh`, `claimed_green_kwh`.
- **Out:** `compliant`, `commitment_hash` (`0x`+64 hex, or `None` if violating), `statement`, `public_inputs`.
- **Statement proven:** `claimed_green_kwh <= generated_kwh` via `C = SHA256(node|reading|claimed|cap|thread|salt)`;
  salt = HMAC(`ZK_SALT_SECRET`, node|thread). `ZKGreenEnergyOriginProverSkill.verify(...)` lets an auditor recompute it.
- **Tests:** `tests/test_zk_green.py`, `tests/test_settlement.py`

## MCP server — `SolarGridMCP` (`mcp_server/solarsouk_mcp.py`, official `mcp` SDK, FastMCP)
| Kind | Name | Purpose |
|---|---|---|
| resource | `solar://track07/operating-envelope` | voltage band, feeder limit, solar-peak window, evening blackout |
| resource | `solar://governorate/{governorate}/net-metering-policy` | tariff + carbon factor for valuing a settlement |
| tool | `analyze_solar_telemetry` | skill 3 |
| tool | `forecast_and_optimize_pumps` | skill 2 (forecast) |
| tool | `optimize_pump_schedule` | skill 4 |
Run: `python -m mcp_server.solarsouk_mcp` (stdio). Tests: `tests/test_mcp.py`, `tests/test_solar_ml.py`.

## Adding a skill
1. Create Pydantic `Input`/`Output` models and a `BaseAgentSkill` subclass with `name`, `description`, `execute`.
2. If it trains a model, expose a cached getter in `solar_registry.py`.
3. Call it from an `agent/nodes.py` node (append its name to `skills_trace`) or wrap it as `@mcp.tool()`.
4. Add a test, then update this file.
