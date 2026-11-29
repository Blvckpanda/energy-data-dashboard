# Architecture Context

## Stack

| Layer        | Technology           | Role                                           |
| ------------ | -------------------- | ---------------------------------------------- |
| Language     | Python 3.11+         | Runtime, orchestration, all pipeline logic     |
| Data         | Pandas 2.x           | DataFrame loading, cleaning, grouping, stats   |
| Charting     | Matplotlib + Seaborn | Figure generation and `.png` export            |
| Excel export | openpyxl 3.1+        | Workbook assembly, sheet writing, image embed  |
| HTML export  | base64 (stdlib)      | Self-contained single-file report generation   |
| Web UI       | Streamlit >= 1.66    | Optional presentation-only UI (`ui/app.py`)    |
| CLI          | argparse (stdlib)    | Argument parsing — no extra dependency         |
| Linting      | ruff (E/F/W/I)       | CI lint gate, same command runs locally        |
| Testing      | pytest               | 198-test suite (181 core + 17 UI), synthetic   |
| Environment  | venv / Docker        | Dependency isolation and reproducibility       |

## System Boundaries

- `main.py` — Thin CLI entry point. Parses CLI args (`--schema`
  choices derive from the registry), configures UTF-8 stdio, and
  delegates execution to `pipeline.py` with `log=print` and an
  `on_analyse` head-preview printer.

- `ui/app.py` — Thin, presentation-only Streamlit web UI (`ui/__init__.py`
  marks the package). Imports only `config.py`, `narrative.py`, and
  `pipeline.py` (never stage modules) and contains zero analysis logic or
  schema-name branches. Derives all controls from `config.SCHEMA_REGISTRY`,
  caches uploaded CSV bytes with `@st.cache_data` (SHA-256 keyed), runs
  every pipeline invocation inside an isolated `tempfile.TemporaryDirectory`
  (`output_dir` and `log_path`), materializes charts/reports/quality rows
  into `st.session_state` before cleanup, and surfaces `(SystemExit,
  Exception)` as plain-English `st.error` messages.

- `pipeline.py` — Shared full-chain orchestration facade (`LOAD →
  MERGE → CLEAN → ANALYSE → DETECT → VISUALISE → EXPORT`). Exposes
  `run_from_frames`, `run_from_paths`, `run_post_clean`, and
  `run_batch`, returning a `PipelineResult` dataclass (`clean_df`,
  `results`, `chart_paths`, `report_paths`, `run_ids`, `messages`).
  Single place where run IDs are normalised to `list[str]`, where
  per-session `log_path` is threaded to `clean.py` and both exporters,
  where stage messages are captured via an optional `log` callback
  (silent by default when `log=None`), and where unexpected stage
  exceptions are caught and wrapped as plain-English `SystemExit`
  messages.

- `ingest.py` — Owns CSV loading and schema validation. Checks for
  all required SCADA columns of the active registry schema before
  returning a raw DataFrame. For `solar_weather` it also parses both
  files' timestamps strictly, rejects plants that appear in only one
  file, and joins plant weather onto each inverter row by
  `(PLANT_ID, DATE_TIME)`. Malformed input raises a plain-English
  error; partial weather coverage is reported and excluded, never
  filled.

- `clean.py` — Owns deduplication, type coercion, explicit `--dc-scale`
  scaling, null handling, strict registered-format date parsing, and
  solar AC/DC plausibility flagging, all driven by registry keys.
  Returns a clean DataFrame and a quality-log run ID. Appends the
  quality log to `log_path` (`logs/data_quality.log` by default,
  creating parent directories on first write). Does not compute
  analysis.

- `analyse.py` — Owns summary statistics, power curve efficiency
  ratios, IEC 61400-12-1:2022 centred 0.5 m/s binned power curves,
  GroupBy aggregations, and time-series resampling (monthly mean power
  in kW, daily total energy in kWh via `interval_minutes / 60`, and
  daily mean power in kW). Returns a named dict of result DataFrames.
  Distribution analysis dispatches on the registry's distribution spec
  (`bins` with optional fixed `edges` / `group_mean`), never the schema
  name. Schemas with `plant_col` also get a plant-interval summary
  (including ambient and module temperature means). A
  capacity-normalized ratio is produced only when the registry holds a
  positive `nameplate_kw`; absent that value, no such result exists.
  Does not touch files or produce output.

- `detect.py` — Owns operations-grade anomaly detection driven by
  `SCHEMA_REGISTRY[schema]["anomaly"]`: `power_curve_residual` (using
  optional `results["power_curve"]` passed by `pipeline.py` so `detect.py`
  never imports `analyse.py` — Invariant 7) and `inverter_peer` (with
  optional `irradiance_residual` for `solar_weather`). Returns flagged
  rows with `expected_power`, `anomaly_type`, signed `deviation`, and
  non-negative `lost_energy_kwh`. Does not mutate its input.

- `visualise.py` — Owns chart generation and `.png` export. Axis
  labels and the scatter reference kind come from the registry; the
  charts directory is the caller's `charts_dir` parameter (default
  `config.CHARTS_DIR`). Returns saved image file paths.

- `export.py` — Owns Excel workbook assembly (seven base sheets, plus
  a Plant Summary sheet for `solar_weather` and the power-curve sheet
  where enabled). Sheet headers come from registry display names or
  the shared builders in `narrative.py`. Accepts `run_ids: list`.

- `html_export.py` — Owns self-contained HTML report generation
  (base64-embedded charts, HTML-escaped data fields, data-quality note,
  daily Plant Summary roll-up when interval rows exceed
  `HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS`). Accepts `run_ids: list` and
  optional `log_path`; per-day unique filenames (Invariant 6).

- `narrative.py` — Shared narrative text for both exporters. One
  parameterized builder driven by the registry: interval-based
  operational hours and a notable-pattern sentence dispatched on the
  distribution kind. No side effects.

- `config.py` — Single source of truth for all constants and the
  `SCHEMA_REGISTRY`. Contains column names, file paths, date formats,
  numeric thresholds, log field names, and every per-schema key
  (columns, labels, display names, interval, scatter reference,
  distribution spec). Also hosts pure registry-contract helpers such
  as `efficiency_columns()` (with no I/O or runtime state). Imported by
  all other modules. A single-file schema touches only this file; the two-file
  `solar_weather` contract is also registry-driven, with one CLI flag
  (`--weather-file`) shared by any future two-file schema.

- `data/` — Input CSV files only. Treated as immutable. No script
  ever writes to this directory.

- `output/` — Timestamped `.xlsx` / `.html` reports. Sub-folder
  `output/charts/` holds `.png` chart files.

- `logs/` — Contains `data_quality.log`. Appended by `clean.py`
  after every run. Never truncated or overwritten.

- `context/` — Living reference documents (`project-overview.md`,
  `architecture.md`, `code-standards.md`, `decisions.md`). Never
  modified by the pipeline. Historical build documents live in
  `docs/archive/`.

## Storage Model

- **Memory (DataFrames)**: All intermediate pipeline data. Nothing
  is persisted mid-pipeline. Each run starts clean.

- **File input (`data/`)**: Source SCADA CSV files. Immutable input.
  Never modified by any script.

- **File output (`output/`)**: Timestamped `.xlsx` and `.html`
  reports. Sub-folder `output/charts/` for `.png` chart figures.

- **Append-only log (`logs/data_quality.log`)**: Written by
  `clean.py` after every run. Each entry includes `run_id` (UUID),
  `run_timestamp` (ISO 8601), `column`, `issue_type`, `row_count`,
  and `action_taken`. Never overwritten — append only. In batch
  mode each source file gets its own `run_id`; reports receive all
  of them.

- **No database**: Data volumes do not justify persistence beyond
  flat files. No SQLite, no external database.

## Auth and Access Model

- No authentication. This is a local CLI tool with an optional
  single-session Streamlit web UI (`ui/app.py`).
- The filesystem (or uploaded CSV session) is the access boundary.
- No user model, no persistent accounts, no permissions layer.

## SCADA Column Reference

Column references throughout the codebase use the constants defined
in `config.py`, never raw strings. Each schema's full column set,
critical/fill split, labels, and thresholds live in its registry
entry — see the `SCHEMA_REGISTRY` docstring in `config.py` for the
authoritative key list.

### Wind (`COL_*` constants)

| Constant Name        | Raw Column Name                 | Type     | Critical | Notes |
| -------------------- | ------------------------------- | -------- | -------- | ----- |
| `COL_DATETIME`       | `Date/Time`                     | datetime | Yes      | Primary: `%d %m %Y %H:%M` (Kaggle format). Alternate: `%Y-%m-%d %H:%M:%S`. Strict per-file parse (no `mixed` guessing). 10-min intervals. |
| `COL_ACTIVE_POWER`   | `LV ActivePower (kW)`           | float    | Yes      | Rows with `<= 0` are non-operational. Drop nulls. |
| `COL_WIND_SPEED`     | `Wind Speed (m/s)`              | float    | No       | Fill nulls with column median. |
| `COL_THEORETICAL`    | `Theoretical_Power_Curve (KWh)` | float    | No       | Rows where `== 0` are non-operational. Fill nulls with median. Displayed as `Theoretical Power (kW)` (raw header mislabels instantaneous kW). |
| `COL_WIND_DIRECTION` | `Wind Direction (°)`            | float    | No       | Circular angle (`0–360°`, fixed 16-sector edges). Coerced to float; nulls flagged and kept as NaN (never scalar-median filled). |

### Solar (`COL_SOLAR_*` / `COL_PLANT_ID` / `COL_SOURCE_KEY` / `COL_AC_POWER` / `COL_DC_POWER`)

Datetime `%d-%m-%Y %H:%M` (alternate `%Y-%m-%d %H:%M:%S`), 15-minute
intervals, `DATE_TIME` and `AC_POWER` critical, `DC_POWER` median-filled,
cumulative yield counters (`DAILY_YIELD`, `TOTAL_YIELD`) coerced and
flagged on null without median fill. Conversion ratio is
`AC_POWER / DC_POWER`; active daylight ratios outside
`[AC_DC_RATIO_MIN_PLAUSIBLE, AC_DC_RATIO_MAX_PLAUSIBLE]` are warned and
flagged (operators can pass explicit `--dc-scale 0.1` for Kaggle Plant 1's
10× DC export scaling). The scatter reference is the ideal 1:1 line
(`identity`); distribution groups mean AC power per inverter
(`SOURCE_KEY`).

### Solar weather (`solar_weather`)

The generation file uses the solar columns above. The weather file is
plant-level: `DATE_TIME`, `PLANT_ID`, `SOURCE_KEY` (sensor), and the
three weather measures. The join is on `(PLANT_ID, DATE_TIME)` only,
never `SOURCE_KEY`. Generation is summed per plant interval, weather
(irradiance, ambient and module temperature) is averaged, and inverter
counts expose under-populated intervals. The scatter chart plots plant AC
power against sensor irradiance with a `ratio_slope` reference line.

The real files mix timestamp layouts: Plant 1 generation is
day-first, while Plant 2 generation and both weather files are ISO.
Each file is parsed completely under one known format. Sensor
`IRRADIATION` is recorded in kW/m² (0 to about 1.22) and is converted
to W/m² using `irradiance_scale_to_wm2`, so the 50 W/m² threshold
(named `IRRADIANCE_MIN_FOR_RATIO`) and the kW per W/m² label are
truthful. Sensor tilt/orientation and `nameplate_kw` are undocumented
(`nameplate_kw` is `None`), so the report reports Irradiance-Normalized
Output and makes no IEC 61724 claim.

### Hydro (`COL_HYDRO_*` constants)

Datetime `%Y-%m-%d %H:%M:%S`, 10-minute intervals, `Timestamp` and
`Generated_Power (kW)` critical, flow and theoretical potential
median-filled. Conversion ratio is generated / theoretical; the
scatter reference is the shipped theoretical column (`column`);
distribution bins the flow rate. Hydro has no real dataset — tests
use synthetic frames only.

**Operational period definition:** a row represents normal operation
only when the primary power column AND the reference column exceed
their registry minimums (`min_primary`, `min_reference` — all zero,
exclusive). Rows outside this definition must be excluded from
ratio calculations — not filled, not zeroed, excluded.

## Invariants

1. **Input files are never modified.** The script reads from `data/`
   and writes only to `output/` and `logs/`. These are strictly
   one-way paths.

2. **No hardcoded strings in logic.** Column names, file paths, date
   formats, and numeric thresholds live exclusively in `config.py`.
   A string literal referencing a data column or path anywhere else
   in the codebase is a violation.

3. **No logic at module level.** Every module is importable without
   side effects. Nothing executes on import. `pipeline.py` / `main.py`
   drive all execution.

4. **No silent failures.** Every dropped row, coerced value, or
   skipped file must be counted, printed to the terminal (or captured
   via the `log` callback), and appended to the quality log. Python
   tracebacks must not reach the user — catch at the pipeline/CLI
   boundary (`pipeline.py` / `main.py`) and surface a plain-English
   message.

5. **The quality log is append-only.** `logs/data_quality.log` is
   never truncated or overwritten. Every entry must include a
   `run_id` and `run_timestamp` so entries from different runs
   remain traceable.

6. **Output filenames include a timestamp and never overwrite.**
   Format: `report_YYYY-MM-DD.xlsx` / `.html`. Same-day reruns add
   a `_1`, `_2…` counter suffix (enforced for both formats).

7. **Modules do not import each other laterally.** `pipeline.py` is
   the shared orchestration facade imported by `main.py` and
   `ui/app.py`; `pipeline.py` imports the pipeline stage modules. Stage
   modules import only from `config.py` and standard library /
   third-party packages. The sanctioned exceptions: both exporters
   (`export.py` and `html_export.py`) import `narrative.py` (shared
   text builder), and `ui/app.py` imports `config.py`, `narrative.py`,
   and `pipeline.py`.

8. **Efficiency is computed only on operational rows.** Any row at
   or below the registry's `min_primary` / `min_reference` must be
   excluded before computing ratios. These are non-operational
   periods by industry definition. The excluded row count must be
   logged to the terminal.

9. **Schemas are registry-only.** Schema names never appear as
   branches or literals outside `config.py` (the CLI default is the
   one sanctioned string). Behaviour varies only through registry
   keys; a new schema requires a registry entry and nothing else.
