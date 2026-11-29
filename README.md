# Energy Operations Data Dashboard

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![Pandas](https://img.shields.io/badge/Pandas-2.x-150458?style=flat-square&logo=pandas&logoColor=white)
![Matplotlib](https://img.shields.io/badge/Matplotlib-3.x-11557C?style=flat-square)
![openpyxl](https://img.shields.io/badge/openpyxl-3.x-217346?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-lightgrey?style=flat-square)
![Tests](https://github.com/Blvckpanda/energy-data-dashboard/actions/workflows/tests.yml/badge.svg)

**[▶ View the live demo report](https://blvckpanda.github.io/energy-data-dashboard/)**: a real 50,530-row wind-turbine SCADA run (IEC 61400-12-1-style 0.5 m/s binned power curve, all charts embedded), served on GitHub Pages.

This registry-driven Python pipeline ingests operational SCADA CSV files (Wind Turbine, Solar Power Generation with plant weather sensors, or Hydro Turbine). It cleans and validates each file, runs anomaly detection, and exports a multi-sheet Excel workbook and a self-contained HTML report with embedded charts and plain-English summaries.

The pipeline computes efficiency against reference benchmarks, measures a wind power curve on IEC 61400-12-1:2022 centred 0.5 m/s bins (`[v - 0.25, v + 0.25)`), converts interval power to daily energy (kWh), flags implausible solar AC/DC scaling (with an explicit `--dc-scale` option), and writes an append-only audit log keyed by run ID. Its power-curve binning arithmetic is cross-checked against an independent OpenOA-style numpy implementation and a separate pandas reference on the same operational frame (0.000% mean absolute difference across all 43 bins with 6+ samples, 0 to 25 m/s; SCADA deviations from a full IEC test campaign are disclosed in `context/power-curve-crosscheck.md`).

---

## Output Preview

![Summary Sheet](docs/screenshots/summary_sheet.png)
![Sample Chart](docs/screenshots/chart_sample.png)
![Terminal Output](docs/screenshots/terminal_output.png)

---

## Live Demo

The **[live demo](https://blvckpanda.github.io/energy-data-dashboard/)** is the pipeline's self-contained HTML report for the real wind SCADA dataset, committed at `docs/index.html` and served by GitHub Pages (branch `main`, path `/docs`). Refresh it with one command (requires the gitignored dataset in `data/turbine.csv`):

```bash
python scripts/refresh_demo.py        # regenerate, stamp and overwrite
```

The script runs the CLI in a temporary folder with an isolated quality log, copies the HTML report over `docs/index.html`, and stamps it with the producing git SHA without touching `output/` or `logs/data_quality.log`. GitHub Actions CI fails any commit that changes report-producing code without regenerating the demo.

## Stack

| Layer        | Technology            | Role                                          |
| ------------ | ---------------------- | --------------------------------------------- |
| Language     | Python 3.11+           | Runtime, orchestration, all pipeline logic    |
| Data         | Pandas 2.x              | Loading, cleaning, grouping, aggregation      |
| Charting     | Matplotlib + Seaborn   | Figure generation and `.png` export           |
| Excel export | openpyxl 3.x            | Workbook assembly, sheet writing, image embed |
| HTML export  | base64 (stdlib)         | Self-contained single-file report generation  |
| Web UI       | Streamlit >= 1.66       | Optional presentation-only web UI (`ui/app.py`) |
| Testing      | pytest                  | Automated regression + AppTest UI coverage    |
| CLI          | argparse (stdlib)      | Argument parsing (no extra dependency)        |

---

## Install

**1. Clone the repo**

```bash
git clone https://github.com/Blvckpanda/energy-data-dashboard.git
cd energy-data-dashboard
```

**2. Create and activate a virtual environment (Python 3.11+)**

> **Note:** Python 3.11 or newer is required (tested on Python 3.11 and 3.12 in CI, and Python 3.12 in Docker). Python 3.10 reached end of life in October 2026 and is no longer supported.

```bash
# Using venv
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # macOS / Linux

# Or using Anaconda
conda create -n energy-dashboard python=3.11
conda activate energy-dashboard
```

**3. Install dependencies**

Core CLI & pipeline dependencies:

```bash
pip install -r requirements.txt
```

Optional Streamlit web UI dependencies (kept separate so CLI and Docker installs stay lean):

```bash
pip install -r requirements-ui.txt   # or: pip install -r ui/requirements.txt
```

**4. Add your dataset**

Place a SCADA CSV file in the `data/` folder. Four schemas are
supported:

**Wind Turbine schema (`--schema wind`, the default):**

| Column | Type |
| ------ | ---- |
| `Date/Time` | datetime |
| `LV ActivePower (kW)` | float |
| `Wind Speed (m/s)` | float |
| `Theoretical_Power_Curve (KWh)` | float |
| `Wind Direction (°)` | float |

Dataset: [Wind Turbine SCADA Dataset](https://www.kaggle.com/datasets/berkerisen/wind-turbine-scada-dataset)

**Solar Power schema:**

| Column | Type |
| ------ | ---- |
| `DATE_TIME` | datetime |
| `PLANT_ID` | string |
| `SOURCE_KEY` | string |
| `DC_POWER` | float |
| `AC_POWER` | float |
| `DAILY_YIELD` | float |
| `TOTAL_YIELD` | float |

Dataset: [Solar Power Generation Data](https://www.kaggle.com/datasets/anikannal/solar-power-generation-data)

**Solar plant weather schema (`--schema solar_weather`):**

Uses the dataset's generation file plus the matching plant-level
weather sensor file:

| Weather column | Type |
| -------------- | ---- |
| `DATE_TIME` | datetime |
| `PLANT_ID` | string |
| `SOURCE_KEY` | string (sensor ID) |
| `IRRADIATION` | float (recorded kW/m², converted to W/m²) |
| `AMBIENT_TEMPERATURE` | float (°C) |
| `MODULE_TEMPERATURE` | float (°C) |

The real files are mixed: Plant 1 generation timestamps are
day-first (`15-05-2020 00:00`), while Plant 2 generation and both
weather files are ISO (`2020-05-15 00:00:00`). Each file must parse
completely under one known layout. The sensor files record
`IRRADIATION` on a 0 to about 1.22 scale, which is kW/m²; the ingest
converts it to W/m² with the explicit `irradiance_scale_to_wm2`
registry value, so the 50 W/m² threshold and the report's unit label
are truthful. A source already in W/m² sets that value to `1.0`.

The two files are joined on `(PLANT_ID, DATE_TIME)` only. Generation
`SOURCE_KEY` values are inverter IDs and weather `SOURCE_KEY` values
are sensor IDs, so joining on `SOURCE_KEY` would match nothing.
Generation is aggregated to plant intervals for the headline metric,
while the Clean Data and Efficiency sheets keep per-inverter rows.

The dataset documents no nameplate capacity, so the report labels its
metric **Irradiance-Normalized Output (kW per W/m²)** and makes no
IEC 61724 performance-ratio claim. Setting a documented
`nameplate_kw` in the schema registry enables the gated
capacity-normalized calculation.

**Hydro Turbine schema (`--schema hydro`):**

| Column | Type |
| ------ | ---- |
| `Timestamp` | datetime |
| `Water_Flow_Rate (m3/s)` | float |
| `Generated_Power (kW)` | float |
| `Theoretical_Potential (kW)` | float |

No public dataset is bundled. Synthetic hydro CSVs (10-minute intervals, ISO timestamps, with wind's day-first layout also accepted) work out of the box. Hydro exists to prove the registry design: adding it required zero changes to any pipeline module.

## Run with Docker

No local Python setup required.

**Build:**

```bash
docker build -t energy-dashboard .
```

**Run (PowerShell):**

```powershell
docker run --rm `
  -v ${PWD}/data:/app/data `
  -v ${PWD}/output:/app/output `
  -v ${PWD}/logs:/app/logs `
  energy-dashboard --file data/turbine.csv
```

**Run (bash):**

```bash
docker run --rm \
  -v $(pwd)/data:/app/data \
  -v $(pwd)/output:/app/output \
  -v $(pwd)/logs:/app/logs \
  energy-dashboard --file data/turbine.csv
```

---

## Usage

**Single file (wind schema, default):**

```bash
python main.py --file data/turbine.csv
```

**Solar or hydro schema:**

```bash
python main.py --file data/solar.csv --schema solar
python main.py --file data/solar.csv --schema solar --dc-scale 0.1  # explicit scale for Kaggle Plant 1's 10x DC export
python main.py --file data/hydro.csv --schema hydro
```

**Solar plant weather schema (two files):**

```bash
python main.py \
  --file data/Plant_1_Generation_Data.csv \
  --weather-file data/Plant_1_Weather_Sensor_Data.csv \
  --schema solar_weather
```

**Batch mode (process all CSVs in a folder):**

```bash
python main.py --folder data/ --schema wind
```

**Choose report format:**

```bash
python main.py --file data/turbine.csv --format html   # HTML only
python main.py --file data/turbine.csv --format both   # Excel + HTML
```

**Help:**

```bash
python main.py --help
```

### Run the Web UI (Streamlit)

```bash
pip install -r requirements-ui.txt
streamlit run ui/app.py
```

The web UI is strictly a presentation layer over `pipeline.py`, `config.py`, and `narrative.py`. Sidebar controls (schema list, conditional weather CSV upload, conditional DC power scale input, and local demo option enabled only when `data/turbine.csv` exists and the `wind` schema is selected) derive dynamically from `config.SCHEMA_REGISTRY`. Each run executes inside an isolated `tempfile.TemporaryDirectory`, surfaces errors as plain-English messages without tracebacks, renders KPI cards matching the CLI/HTML report, displays dynamic tabs (`Overview`, `Anomalies`, `Data Quality`, conditional `Power Curve` / `Plant Summary`, `Charts`), and provides `.xlsx` / `.html` download buttons without modifying `output/` or `logs/data_quality.log`.

### Deploy to Streamlit Community Cloud (Manual)

1. Open [Streamlit Community Cloud](https://share.streamlit.io/) and create a new app pointing to `Blvckpanda/energy-data-dashboard` on branch `main`.
2. Set **Main file path** to `ui/app.py` and **Python version** to `3.12`.
3. Dependencies are auto-discovered by Community Cloud from `ui/requirements.txt` (next to `ui/app.py`), which pins the exact same packages as `requirements.txt` + `requirements-ui.txt` (`pandas`, `matplotlib`, `seaborn`, `openpyxl`, and `streamlit>=1.66,<2.0`). Community Cloud ignores custom filenames such as `requirements-ui.txt`, so `ui/requirements.txt` is kept in sync for Cloud deploys while `requirements-ui.txt` remains at the repo root for local/CI installs and `requirements.txt` + `Dockerfile` remain Streamlit-free. Repo-root `.streamlit/config.toml` disables usage telemetry (`gatherUsageStats = false`).
4. **Operational notes**:
   - **12-hour inactivity sleep**: Community Cloud puts idle public apps to sleep after 12 hours without visitors and wakes them on the next click.
   - **Memory headroom**: Local Windows `K32GetProcessMemoryInfo` measurement on the full 50,530-row wind dataset (`data/turbine.csv`, `fmt="both"`) peaked at **346.1 MB RSS** via `AppTest` (**319.8 MB RSS** pipeline-only), well within Community Cloud's 690 MB–2.7 GB RAM limits.

**Example terminal output (real `data/turbine.csv` run):**

```
[LOAD] 50,530 rows × 5 columns
[CLEAN] 50,530 rows in → 50,530 rows clean (0 dropped)
[ANALYSE] 11,263 rows excluded from efficiency_ratio (zero reference or non-positive output)
[ANALYSE] Measured power curve: 45 bins of 0.5 (m/s); 43 meet the data-sufficiency minimum (3+ samples)
[ANALYSE]
...
[DETECT] 3,387 anomalies flagged (612.8 MWh estimated lost energy: 1,788 Curtailment / Downtime, 267 Sustained Underperformance, 957 Point Underperformance, 375 Point Overperformance)
[VISUALISE]
  Chart saved → output\charts\power_trend.png
  Chart saved → output\charts\wind_scatter.png
  Chart saved → output\charts\monthly_bar.png
  Chart saved → output\charts\anomaly_timeline.png
[EXPORT]
Report saved → output\report_2026-11-29.xlsx
Report saved → output\report_2026-11-29.html
```

(Timestamps are parsed strictly against each schema's registered date formats — never silently guessed with `format="mixed"`. A second run on the same day writes `report_2026-11-28_1.xlsx` so existing reports are never overwritten. Pass `--log-path` to direct audit entries to a custom log file.)

---

## Output

**`output/report_YYYY-MM-DD.xlsx`**: Excel workbook with seven base sheets (plus `Power Curve (IEC 61400-12-1)` for wind and `Plant Summary` for `solar_weather`):

| Sheet | Contents |
| ----- | -------- |
| Summary | Narrative paragraph + headline statistics |
| Clean Data | Full cleaned dataset, plain-English headers |
| Trend Analysis | Monthly mean power (kW) and daily energy output (kWh) |
| Efficiency Analysis | Per-row efficiency/conversion ratios |
| Plant Summary | Per-plant interval sums, mean irradiance, temperatures, inverter count and normalized output (solar_weather only) |
| Power Curve (IEC 61400-12-1) | Measured binned power curve on centred 0.5 m/s bins (wind schema) |
| Charts | All four embedded chart images |
| Anomaly Report | Flagged anomalies with expected power, fault category, deviation, and estimated lost energy (kWh) |
| Data Quality Log | Cleaning decisions for this run, keyed by `run_id` |

**`output/report_YYYY-MM-DD.html`**: self-contained single-file report with HTML-escaped data fields, narrative, KPI cards (including Anomalies Flagged and Estimated Lost Energy), daily Plant Summary roll-up for large runs, structured fault-breakdown anomaly table, data quality note, measured power-curve table (where enabled), and charts embedded as base64 images. Opens offline, shareable as one file, deployable to GitHub Pages.

**`output/charts/`**: four standalone chart images:

| File | Chart |
| ---- | ----- |
| `power_trend.png` | Daily energy output (kWh) over time |
| `wind_scatter.png` | Output vs driver metric, with reference line |
| `monthly_bar.png` | Monthly mean power output |
| `anomaly_timeline.png` | Power trend with color-coded anomalies highlighted by fault category |

**`logs/data_quality.log`**: append-only CSV audit log, keyed by `run_id` and `run_timestamp` across every run.

---

## Pipeline Architecture

The pipeline is registry-driven and multi-schema, driven by a
`SCHEMA_REGISTRY` in
`config.py` that tells every module which columns, thresholds,
labels, analysis interval, scatter reference, and distribution
method apply for the active `--schema`. Adding a schema (hydro was
third) costs one registry entry with no pipeline module changes. Each
module owns exactly one responsibility and is independently
importable. `pipeline.py` is the shared orchestration facade (used by
`main.py` for the CLI and reusable by programmatic/UI callers).

```
CSV file(s)
    │
    ▼
ingest.py ──── Schema validation against SCHEMA_REGISTRY
    │
    ▼
clean.py ───── Dedup → type coercion → null handling → date parse
    │                └── logs/data_quality.log (append-only)
    ▼
analyse.py ─── Stats · Efficiency · Monthly · Daily · Distribution
    │
    ▼
detect.py ──── Operational anomaly detection (power-curve residuals / inverter peer)
    │
    ▼
visualise.py ── Trend · Scatter · Bar · Anomaly timeline → *.png
    │
    ├──▶ export.py ──────▶ output/report_YYYY-MM-DD.xlsx
    └──▶ html_export.py ─▶ output/report_YYYY-MM-DD.html
              (both use narrative.py for shared summary text)
```

**Invariants the codebase never violates:**
- Input files in `data/` are never modified
- `logs/data_quality.log` is append-only (never truncated)
- No column name, path, threshold, label, or schema branch exists
  outside `config.py`
- No Python traceback ever reaches the user
- Output filenames always include an ISO date timestamp and never
  overwrite a same-day report
- Adding a schema touches only `config.py`

---

## Testing

```bash
pip install -r requirements-dev.txt
pytest --ignore=tests/test_ui_app.py   # core pipeline suite (no Streamlit needed)

# Optional UI suite (requires requirements-ui.txt)
pip install -r requirements-ui.txt
pytest tests/test_ui_app.py
```

198 tests (181 core tests + 17 Streamlit `AppTest` UI tests) cover schema validation (including registry integrity and Excel
sheet-title limits), strict date parsing, cleaning rules, solar AC/DC
plausibility and explicit scaling, daily energy kWh conversion, IEC-centred
power-curve binning, operations-grade anomaly detection (power-curve
residuals, curtailment/downtime, 6h sustained drops, inverter peer &
irradiance residuals), narrative construction, chart generation, HTML
escaping and both report exporters, batch mode, pipeline facade / import
hygiene, Streamlit UI controls/parity/error handling, and end-to-end runs
for every registered schema (all on synthetic data, no dataset required).
In CI, the Python 3.11 and 3.12 `test` jobs stay Streamlit-free (`--ignore=tests/test_ui_app.py`), while a dedicated `ui` job on Python 3.12 installs `requirements-ui.txt` and runs `tests/test_ui_app.py`.

## Linting

```bash
pip install -r requirements-dev.txt
ruff check .
```

Ruff (E/F/W/I, line-length 100) gates CI via a dedicated lint job;
the same command runs locally. Per-file E402 exemptions (`visualise.py`
for matplotlib's Agg backend ordering, `scripts/refresh_demo.py`,
`scripts/crosscheck_power_curve.py`, and `ui/app.py` for `sys.path`
bootstrapping) are documented in `pyproject.toml`.

---

## Project Structure

```
energy-data-dashboard/
│
├── main.py               # Thin CLI entry point delegating to pipeline.py
├── pipeline.py           # Shared full-chain pipeline orchestration facade
├── ingest.py             # CSV loading and schema validation
├── clean.py              # Data cleaning and quality logging
├── analyse.py            # Statistics, aggregations, efficiency
├── detect.py             # Operational anomaly detection & lost-energy calc
├── visualise.py          # Chart generation (.png export)
├── export.py             # Excel workbook assembly
├── html_export.py        # Self-contained HTML report assembly
├── narrative.py          # Shared narrative text generation
├── config.py             # All constants + SCHEMA_REGISTRY
├── pyproject.toml        # ruff and pytest configuration
├── requirements.txt      # Pinned core runtime dependencies
├── requirements-ui.txt   # Optional Streamlit UI dependencies (-r requirements.txt)
├── requirements-dev.txt  # Test and lint dependencies
├── LICENSE               # MIT
├── CLAUDE.md             # Canonical AI agent rules
│
├── ui/
│   ├── __init__.py       # Streamlit presentation package
│   ├── app.py            # Thin Streamlit web UI over pipeline.py & narrative.py
│   └── requirements.txt  # Pinned Cloud dependencies (synced with requirements-ui.txt)
├── .streamlit/
│   └── config.toml       # Streamlit browser settings (gatherUsageStats = false)
├── scripts/
│   ├── crosscheck_power_curve.py  # IEC power-curve parity check
│   └── refresh_demo.py            # Regenerates + stamps docs/index.html
├── tests/                # pytest suite (synthetic data + AppTest UI tests)
├── data/                 # Input CSV files (gitignored)
├── output/               # Generated reports and charts (gitignored)
├── logs/                 # data_quality.log (gitignored)
├── docs/screenshots/     # README images
├── docs/index.html       # Live demo report (GitHub Pages artefact)
├── docs/archive/         # Historical build docs (unit specs, tracker)
│
└── context/              # Living architecture and reference docs
    ├── project-overview.md
    ├── architecture.md
    ├── code-standards.md
    ├── decisions.md
    ├── power-curve-crosscheck.md
    ├── solar-weather-ingest-plan.md
    └── streamlit-ui-spec.md
```

---

## Development Process

This project was built using a spec-driven, incremental workflow:
fourteen build units, each fully specified before any code was
written, with explicit done-when checklists and architecture
invariants enforced throughout. The original unit specs, workflow
rules, and progress tracker are archived under `docs/archive/` as
historical record; the living documents in `context/` describe the
system as it is today, and `context/decisions.md` carries the full
decisions log.

---

## License

MIT (see [LICENSE](LICENSE)).
