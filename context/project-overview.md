# Energy Operations Data Dashboard

## Overview

A registry-driven, multi-schema command-line Python pipeline that ingests raw
renewable-energy SCADA data — **wind turbine**, **solar plant**, or
**hydro turbine** — from CSV files, cleans and validates it, runs
structured analysis (summary statistics, per-row efficiency ratios,
time-series resampling, distribution analysis) plus statistical and
rolling-window anomaly detection, and exports two deliverables: a
seven-base-sheet Excel report and a self-contained single-file HTML report,
both with embedded charts and a plain-English narrative summary.

Every schema's columns, labels, thresholds, analysis interval, and
distribution method live in one `SCHEMA_REGISTRY` in `config.py` —
adding a schema requires only column constants and a registry entry;
no pipeline module changes.

Built as a self-directed portfolio project demonstrating practical
ETL, data cleaning, analysis, anomaly detection, and reporting skills
against industry datasets, with an append-only quality log providing
full run lineage.

## Goals

1. Process a valid SCADA CSV end-to-end — any registered schema — and
   produce timestamped `.xlsx` and/or `.html` reports with a single
   command.
2. Log every data quality decision (dropped rows, coerced types,
   duplicates) to an append-only quality log with full run lineage,
   and surface that log in both report formats.
3. Produce summaries readable by someone unfamiliar with Python or
   data tooling — plain-English labels, no raw column keys.
4. Support batch mode: process a folder of CSVs of the same schema
   into one consolidated report; every source file's quality-log
   entries appear in the report.
5. Keep every schema-specific behaviour registry-driven — proven by
   the third schema (hydro) requiring zero pipeline-module changes.
6. Serve as a portfolio artefact and practical operations tool with a
   green CI gate (ruff lint + 176-test core suite across Python
   3.11/3.12 + 13-test Streamlit `AppTest` UI job on Python 3.12) and a
   reproducible Docker run (`python:3.12-slim`).

## Core User Flow

1. Place one or more SCADA CSV files in `data/`.
2. Run: `python main.py --file data/turbine.csv --schema wind`
   (schema choices come from the registry).
3. Script prints stage confirmations in order:
   `[LOAD] → [CLEAN] → [ANALYSE] → [DETECT] → [VISUALISE] → [EXPORT]`
   (batch mode prefixes per-file stages with `[BATCH]` and skips
   unusable files with `[SKIP]`).
4. Cleaning decisions are printed to the terminal and appended to
   `logs/data_quality.log` with a run timestamp and run ID.
5. Script prints on completion:
   `Report saved → output/report_2026-05-07.xlsx` (and `.html` with
   `--format html|both`). Same-day reruns never overwrite — a
   `_1`, `_2…` suffix is added.
6. User opens the report — all sheets/sections, charts, narrative,
   anomaly highlights, and the run's data-quality note are present
   and labelled in plain English.

## Schemas

Each registered schema defines: required columns, datetime format,
critical/median-fill columns, primary/secondary/reference power
columns, ratio name, operational thresholds, plain-English labels and
display names, row interval in minutes, scatter reference kind
(`column` = shipped theoretical curve, `identity` = ideal 1:1 line),
and a distribution spec (`bins` or `group_mean`).

| Schema | Dataset shape | Ratio | Distribution | Interval |
| ------ | ------------- | ----- | ------------ | -------- |
| `wind` | Wind Turbine SCADA (5 columns) | efficiency vs theoretical power curve + IEC 61400-12-1:2022 centred 0.5 m/s measured curve | 16 fixed `0–360°` wind-direction bins | 10 min |
| `solar` | Solar Power Generation (7 columns, per-inverter) | DC→AC conversion (with plausibility flagging & explicit `--dc-scale`) | mean/count per inverter | 15 min |
| `solar_weather` | Two-file solar generation + plant weather sensors (joined on `PLANT_ID`, `DATE_TIME`) | plant irradiance-normalized output (kW per W/m²); gated PR when `nameplate_kw` is set | mean/count per inverter | 15 min |
| `hydro` | Hydro turbine SCADA (4 columns) | generated vs theoretical potential | flow-rate bins | 10 min |

## Features

### Data Ingestion
- Load a single CSV via `--file`, a generation + weather pair via
  `--file` + `--weather-file` (`solar_weather`), or all CSVs in a folder
  via `--folder` (batch mode; malformed files skipped with `[SKIP]`).
- Validate required columns per schema before any processing;
  plain-English error listing missing columns on failure.

### Data Cleaning
- Deduplicate → coerce numerics → explicit `--dc-scale` (solar schemas
  only, audited) → null strategy (drop critical, median-fill scalar
  non-critical, flag circular/cumulative nulls without filling) → strict
  registered-format datetime parse (no silent `mixed` guessing) → solar
  AC/DC plausibility check.
- All decisions appended to the append-only quality log (`--log-path`,
  defaulting to `logs/data_quality.log`) with `run_id` and
  `run_timestamp`.

### Analysis
- Summary statistics (all-interval and operational-only means), per-row
  efficiency/conversion ratio (computed only on operational rows —
  excluded count printed), IEC 61400-12-1:2022 centred 0.5 m/s measured
  power curve (wind), plant-interval aggregation (`solar_weather`),
  monthly mean power (kW), daily total energy (kWh), daily mean power
  (kW), and registry-dispatched distribution analysis.

### Anomaly Detection
- Registry-driven via `SCHEMA_REGISTRY[schema]["anomaly"]` with two
  strategies and non-negative `lost_energy_kwh = max(0, expected - actual) * interval_hours`:
  - `power_curve_residual` (`wind`, `hydro`): interpolates expected
    power from `results["power_curve"]` (when sufficient IEC bins exist)
    or `reference_col`; flags `curtailment_or_downtime` (skipping wind
    3.0–3.9 m/s cut-in hysteresis via `curtailment_min_secondary = 4.0`),
    centered-MAD `point_underperformance` / `point_overperformance`
    (`k = 3.5 × 1.4826 * MAD`, ≥15% deviation, `expected >= 100 kW`),
    and time-indexed `"6h"` rolling `sustained_underperformance` (>20%
    shortfall, `min_periods >= half window`, isolated by `source_file`
    so gaps/files are never bridged).
  - `inverter_peer` (`solar`, `solar_weather`): grouped by
    `(PLANT_ID, DATE_TIME)` (and `source_file` in batch mode) when ≥3
    inverters report and peer median AC ≥ 50 kW; flags
    `inverter_offline` and `peer_underperformance` (>25% below peer
    median). `solar_weather` enables `irradiance_residual: True` to
    catch `Plant-wide` curtailment and irradiance-residual outliers
    (`G > 50 W/m²`), deduplicated against peer-flagged intervals.

### Visualisation
- Four charts per run: daily energy trend (kWh), scatter with registry
  reference line (measured IEC curve for wind, theoretical column for
  hydro, 1:1 line for solar, irradiance slope on plant summary for
  `solar_weather`), monthly mean bars, and a color-coded anomaly
  timeline drawn on the daily mean with fault-category legend counts.
- Saved as `.png` under the output directory's `charts/` folder.

### Export
- **Excel**: seven base sheets — Summary (narrative + headline stats,
  including Anomalies Flagged and Estimated Lost Energy), Clean Data,
  Trend Analysis, Efficiency Analysis, Charts (embedded), Anomaly
  Report (with Expected Power, Fault Category, Power Deviation, and
  Estimated Lost Energy), Data Quality Log (filtered to this run's IDs)
  — plus optional `Plant Summary` (`solar_weather`) and `Power Curve
  (IEC 61400-12-1)` (wind, $\le$ 31 chars).
- **HTML**: single self-contained file, charts base64-embedded,
  HTML-escaped data fields, narrative, KPI cards, daily Plant Summary
  roll-up for large runs, structured fault-breakdown anomaly summary
  table, data-quality note, measured power curve, and charts — opens
  offline, deployable to GitHub Pages.
- Batch reports carry every source file's run ID; the Summary adds a
  Source Files Processed row.

### Tooling
- CLI: `--file`, `--folder`, `--weather-file`, `--dc-scale`,
  `--log-path`, `--output`, `--schema` (registry-driven choices),
  `--format excel|html|both`.
- Web UI: optional thin Streamlit (`>=1.66`) interface at `ui/app.py`
  (`requirements-ui.txt`) deriving all controls and views from
  `config.SCHEMA_REGISTRY`, `pipeline.py`, and `narrative.py` inside
  per-run temporary directories.
- Docker: single reproducible container, host volumes for
  data/output/logs (`requirements.txt` remains Streamlit-free).
- CI: ruff lint job gating a Streamlit-free pytest matrix on Python
  3.11/3.12 (`--ignore=tests/test_ui_app.py`), a dedicated Python 3.12
  `ui` job running `tests/test_ui_app.py`, plus a scoped demo-freshness
  workflow (Python 3.10 reached EOL in October 2026 and is no longer
  supported).

## Scope

### In Scope
- Wind, solar, solar_weather, and hydro SCADA ingestion (single file and batch)
- Registry-driven schema validation, cleaning, analysis, and export
- Append-only quality logging with run lineage, surfaced in reports
- Anomaly detection with report sheets
- Matplotlib/Seaborn chart generation (four charts per run)
- Excel + self-contained HTML export
- Programmatic orchestration facade (`pipeline.py`) and thin CLI wrapper (`main.py`)
- Thin presentation-only Streamlit web UI (`ui/app.py` + `requirements-ui.txt`)
- pytest suite (189 tests: 176 core + 13 UI `AppTest`, fully synthetic data) with ruff gate in CI
- Docker packaging (`python:3.12-slim`); `context/` reference documents

### Out of Scope
- Live data feeds, API integrations, or database connectors
- User accounts, authentication, or access control
- Automated scheduling or task runners
- Unverified IEC 61724 performance-ratio claims when nameplate capacity
  or sensor orientation is undocumented (calculation stays gated behind
  `nameplate_kw`)
- ML forecasting models (confirmed as a separate future companion repo
  post-Streamlit UI so this repo stays lean and focused on ETL + reporting)

### Pending Human Step
- Manual Streamlit Community Cloud deployment (`ui/app.py`, Python 3.12, auto-discovered `ui/requirements.txt`) and adding the live app link to `README.md`

### Planned Outside the Scope (Separate Companion Repo)
- Wind/solar power forecasting benchmark consuming this pipeline's
  cleaned output (ultra-short-term SCADA LightGBM vs. Persistence /
  Smart Persistence and/or NWP-backed day-ahead forecasting) — deferred
  until after the Streamlit UI ships.

## Success Criteria

1. `python main.py --file data/turbine.csv` produces a valid `.xlsx`
   in `output/` without errors — same for solar and hydro inputs.
2. Script exits with a plain-English error (not a traceback) when a
   required column is missing or the datetime column is unparseable.
3. `logs/data_quality.log` gains new entries after every run, each
   with a unique `run_id` and `run_timestamp`; reports show the
   current run's entries only (all files' entries in batch mode).
4. The narrative summary is readable by a peer unfamiliar with
   Python — no raw column keys, no unexplained numbers; hours
   derived from the schema's true interval.
5. Batch mode processes a folder, skips malformed files with a
   warning, and produces one consolidated report with a
   `source_file` column and every file's run ID in the quality log.
6. Every function in every module has a docstring; `ruff check .`
   is clean in CI.
7. No column names, paths, thresholds, or labels appear outside
   `config.py`; no schema-name branching exists outside it (grep
   verifies both).
8. A same-day rerun never overwrites a previous report (Invariant 6).
