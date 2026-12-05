# Personne 3 — SolarSouk-STEG ML + FastMCP delivery

This implementation targets **Track 07: SolarSouk-STEG** and the S2 delivery (18–24 Nov): ML anomaly detection, forecasting, Precision/Recall/F1, FastMCP, two ML-backed skills and unit tests.

## 1. What is implemented

| File | Responsibility |
|---|---|
| `backend/tunisovereign_core/solar_ml_synthetic.py` | Reproducible 10-minute solar telemetry with labelled synthetic anomalies |
| `backend/tunisovereign_core/solar_ml.py` | Isolation Forest, causal rolling Z-score and Track 07 operating rules |
| `backend/tunisovereign_core/solar_forecasting.py` | Random Forest forecasts for solar generation and pump load |
| `backend/tunisovereign_core/solar_ml_evaluation.py` | Precision, Recall, F1 and confusion matrix benchmark |
| `agent/skills/solar_anomaly.py` | Skill 1: `SolarGridAnomalySkill` |
| `agent/skills/solar_forecast.py` | Skill 2: `IrradianceAndLoadForecasterSkill` + pump-window recommendation |
| `mcp_server/solarsouk_mcp.py` | Real FastMCP server named `SolarGridMCP`, two tools and one resource |
| `backend/tunisovereign_core/solar_ml_services.py` | Django ORM integration and result persistence |
| `tests/test_solar_ml.py` | Tests for detector, metrics, forecasting, both skills and FastMCP |

## 2. Track 07 rules used

The project specification states nominal inverter voltage **220 V ± 6%**, normal pump alignment with the solar peak **10:00–15:00**, and a critical feeder overload **above 92%** during a low-irradiance evening peak. The code implements:

- Voltage outside **206.8–233.2 V** as a critical physical rule.
- Feeder load above **92%**, irradiance below **150 W/m²**, and local time 17:00–22:00 as a critical evening overload rule. The 150 W/m² cut-off is an implementation parameter (the PDF says “low irradiance” but does not give a numeric value).
- Rolling Z-score uses `shift(1)`, so the current observation is not included in its own rolling baseline.
- Final anomaly decision is `physical rule OR (Isolation Forest AND rolling Z-score)`. This consensus avoids flagging every isolated statistical outlier as a confirmed anomaly.

## 3. Forecasting approach and limitation

`RandomForestRegressor` is the proposed baseline implementation; the project PDF requires forecasting but does not prescribe a specific forecasting algorithm. The forecaster predicts generation (kWh per interval) and pump demand (kW). It is evaluated with a chronological holdout and rolling one-step-ahead predictions. For future exogenous variables not separately forecast, the short-horizon baseline holds the latest irradiance and battery SoC constant. For production, replace this persistence assumption with a weather/irradiance forecast and actual inverter history.

## 4. Install and run

From the repository root, in the same Python environment used by the project:

```bash
python -m pip install -r requirements.txt
python -m backend.tunisovereign_core.solar_ml_evaluation
python -m pytest -q tests/test_solar_ml.py
```

Expected anomaly report fields: `precision`, `recall`, `f1_score`, and confusion matrix. Forecast evaluation reports `mae`, `rmse`, and `r2` for both targets.

Run the FastMCP server:

```bash
python -m mcp_server.solarsouk_mcp
```

Inspect it with MCP Inspector:

```bash
npx @modelcontextprotocol/inspector python -m mcp_server.solarsouk_mcp
```

FastMCP exposes:

- `analyze_solar_telemetry(node_code, readings)` — calls `SolarGridAnomalySkill`.
- `forecast_and_optimize_pumps(node_code, readings, horizon_steps)` — calls `IrradianceAndLoadForecasterSkill` and returns forecasts plus the 10:00–15:00 recommended pump window.
- Resource `solar://track07/operating-envelope` — publishes the voltage/feeder/pump reference values.

The MCP SDK is already declared in `requirements.txt` as `mcp>=1.9,<2`. The server must be run in an environment where this dependency is installed; it intentionally does not provide a fake fallback server.

## 5. Django integration

Two models were added to `backend/tunisovereign_core/models.py`:

- `SolarTelemetryReading`: timestamped generation, battery SoC, pump load, irradiance, voltage and feeder load.
- `SolarMLAnalysisEvent`: persisted anomaly details and forecast JSON.

`analyze_solar_node(node)` in `solar_ml_services.py` reads the latest 12 hours (minimum 20 rows), runs both ML skills and persists a result. Call it after a telemetry batch has been ingested, not on every individual row.

The provided first-week archive has no `manage.py`, Django settings module, or migration package. Therefore migrations cannot be generated/executed from this archive alone. After merging these model classes into the group's configured Django app, run:

```bash
python manage.py makemigrations tunisovereign_core
python manage.py migrate
```

If the Django app label differs, replace `tunisovereign_core` with the actual app label.

## 6. Benchmark honesty

The benchmark uses synthetic, deliberately labelled data. Its scores prove that the pipeline and evaluation harness execute; they are **not** real STEG field performance. Use labelled inverter/battery/pump telemetry to report operational precision, recall and F1. The numeric low-irradiance cutoff and the Random Forest model are implementation choices, not values mandated by the project PDF.

### Reference run from the included synthetic benchmark

With the default seeds and thresholds (`contamination=0.01`, `z_threshold=3.5`, plus the pump-overload rule), the current run produced anomaly Precision **0.9545**, Recall **1.0000**, and F1 **0.9767** (21 true positives, 1 false positive, 0 false negatives). Over 8 independent synthetic test seeds (`SolarAnomalyEvaluation().run_multi_seed()`) the mean is Precision **0.895 ± 0.039**, Recall **1.000**, F1 **0.944 ± 0.021**. Earlier defaults (`contamination=0.04`, `z_threshold=3.0`) gave Precision 0.5312 / Recall 0.8095 / F1 0.6415: the rolling z-score fired on scheduled pump on/off transitions and the contamination assumed a 4 % anomaly rate against a real ~1 %. Chronological one-step forecasting produced generation MAE **0.358 kWh**, RMSE **0.476 kWh**, R² **0.990**; pump-load MAE **0.319 kW**, RMSE **0.485 kW**, R² **0.947**. Multi-hour forecasts now blend persistence with an hour-of-day climatology, so they follow the day/night cycle. The physical rules (voltage, feeder, pump overload) mirror the fault types the generator injects, so recall is optimistic. These are synthetic-data results and can change if parameters or library versions change.
