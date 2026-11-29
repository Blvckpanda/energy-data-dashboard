# Streamlit UI Spec

Status: implemented (PR #20 `feat/streamlit-ui`, hardened for Cloud deployment in PR #21 `fix/audit-polish-and-cloud-deploy` with 17 UI `AppTest` tests; manual Community Cloud deployment pending).
Date: 2026-11-29 (originally proposed 2026-11-07).

This is the spec for the confirmed next unit: a thin Streamlit UI in
this repository, layered over the existing pipeline. It is not code.
Its job is to settle the decisions that would otherwise be revisited
mid-implementation, above all the Python version floor.

## Goal

Give the pipeline a web face that a recruiter or reviewer can use
without a terminal:

- pick a schema (wind, solar, hydro) from the registry,
- upload a CSV, or load the local demo dataset when present,
- run the existing pipeline and see the same numbers the CLI produces,
- read the narrative, KPI statistics, anomalies, quality note and
  power curve, view the four charts,
- download the Excel and self-contained HTML reports.

The UI is a presentation layer. It contains no analysis logic and no
schema-specific branches; everything comes from `config.SCHEMA_REGISTRY`
and the pipeline modules.

## Decision 1: Python floor (settled here)

Streamlit 1.66 (released 2026-10-14) requires Python >= 3.11 because
Python 3.10 reached end of life in October 2026. Community Cloud
defaults to Python 3.12 and only offers versions still receiving
security updates.

**Decision: raise the project floor to Python >= 3.11 and move the CI
matrix to 3.11 and 3.12.** Implementation details:

- `pyproject.toml`: `requires-python = ">=3.11"` (and any classifier
  updates).
- CI: replace the 3.10 leg with 3.12, keeping 3.11 as the floor.
- `Dockerfile`: base image `python:3.12-slim`.
- `context/architecture.md` stack row changes from "Python 3.10+" to
  "Python 3.11+".

Alternatives considered and rejected:

- **Pin Streamlit 1.65.x** to keep 3.10: keeps a dead runtime alive,
  loses security fixes, and leaves Cloud out of reach because Cloud
  only supports maintained Python versions.
- **Separate UI-only environment on 3.11+** while core stays on 3.10:
  two environments to install, test and document, for no user benefit;
  the pipeline itself runs unchanged on 3.11 and 3.12.

Consequence to state in the README: Python 3.10 users lose support.
Nothing in the codebase requires 3.10.

## Prerequisite unit: the pipeline facade (Implemented in PR 3)

Previously `main._run_pipeline(df, run_id, output_dir, schema, fmt)` printed
progress, wrote reports and returned `None`. The UI cannot read those
values, and importing `main` to trigger prints is wrong for a web app.

`pipeline.py` now provides the shared full-chain orchestration facade
(`LOAD → MERGE → CLEAN → ANALYSE → DETECT → VISUALISE → EXPORT`) with:

- `PipelineResult` dataclass (`clean_df`, `results`, `chart_paths`,
  `report_paths`, `run_ids`, `messages`);
- `run_from_frames(...)`, `run_from_paths(...)`, `run_post_clean(...)`,
  and `run_batch(...)`, with per-session `log_path` threading and
  optional `log: Callable[[str], None] | None = None` callbacks across
  `ingest.py`, `clean.py`, `analyse.py`, and `detect.py` (silent by
  default when `log=None`, collecting all messages into
  `PipelineResult.messages`).

`main.py` is now a thin CLI wrapper around `pipeline.py` passing
`log=print` and printing DataFrame head previews, preserving identical
CLI behaviour, files, order, and terminal messages. This extraction
shipped in PR 3 (`feat/python-311-and-pipeline-facade`) with no Streamlit
dependency.

## Decision 2: dependencies

Streamlit stays out of the core `requirements.txt`:

- `requirements-ui.txt`: `streamlit>=1.66,<2.0`, plus `-r requirements.txt` for local and CI installs.
- `ui/requirements.txt`: explicit pinned package list matching `requirements.txt` + `requirements-ui.txt`, placed alongside `ui/app.py` for Streamlit Community Cloud auto-discovery (Community Cloud ignores custom dependency filenames like `requirements-ui.txt`).
- `.streamlit/config.toml`: repo-root configuration disabling telemetry (`gatherUsageStats = false`).
- Core installs keep working for CLI and Docker users exactly as today.
- The UI-only CI job installs the UI requirements.

## UI design

Single file, `ui/app.py`, plus `ui/__init__.py`. No other UI modules
until one file becomes unwieldy.

- **Sidebar**: schema select from `config.SCHEMA_REGISTRY` keys, file
  uploader (`st.file_uploader`, CSV), "Use local demo data" checkbox
  enabled only when `data/turbine.csv` (`config.DEMO_DATA_FILENAME`)
  exists and `wind` (`config.DEMO_SCHEMA`) is selected, output format
  picker (Excel / HTML / both), Run button.
- **Main area**, after a run: KPI cards from the shared headline
  statistics builder, narrative paragraph, then tabs: Overview,
  Anomalies, Data Quality, Power Curve (shown only when `"power_curve"`
  is in `results`), Plant Summary (shown only when `"plant_summary"`
  is in `results`, with daily roll-up above
  `HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS`), and Charts.
- **Downloads**: `st.download_button` for the generated `.xlsx` and
  `.html` files.
- **State**: the parsed upload is cached with `st.cache_data` keyed on
  file hash plus schema; a run writes into a per-session
  `tempfile.TemporaryDirectory`, so nothing lands in the repository.
- **Errors**: validation and pipeline errors surface through
  `st.error` with the pipeline's existing plain-English messages.
  No tracebacks in the UI.

No JavaScript, no custom components, no external assets. Charts are the
pipeline's own PNGs shown with `st.image`; the downloadable HTML keeps
its base64 embedding.

## Testing

- `tests/test_pipeline_facade.py`: facade returns results, chart paths
  and report paths for a synthetic frame; `main` behaviour unchanged.
- `tests/test_ui_app.py` using `streamlit.testing.v1.AppTest`: schema
  list renders, invalid upload shows a plain error, a synthetic valid
  run reaches the KPI section. AppTest needs no browser.
- CI gains one `ui` job (Python 3.12) running
  `pip install -r requirements-ui.txt && pytest tests/test_ui_app.py`.
  The core jobs stay as they are, at 3.11 and 3.12 after the floor
  change.

## Deployment

Streamlit Community Cloud, public repository, public app. Verified
limits and behaviour as of 2026-11-07:

- 690 MB minimum / 2.7 GB maximum RAM, 0.078 to 2 CPU cores;
- the app sleeps after 12 hours without visitors and wakes on a click;
- one private app per account, no custom domains;
- Debian 11 environment, Python 3.12 by default, version selectable
  from maintained releases;
- dependencies come from `requirements.txt` (never custom filenames like
  `requirements-ui.txt`). When the entrypoint is `ui/app.py`, Community
  Cloud checks `ui/requirements.txt` first before falling back to root
  `requirements.txt`, so `ui/requirements.txt` pins the core packages
  plus Streamlit while root `requirements.txt` stays Streamlit-free.
  Repo-root `.streamlit/config.toml` sets `gatherUsageStats = false`.

Deployment is a human step: create the app from the repository, set
`ui/app.py` as the entrypoint, Python 3.12, and note the sleep caveat
in the README. The memory profile of a full wind run (50,530 rows,
four PNGs) fits the 2.7 GB ceiling; local Windows
`K32GetProcessMemoryInfo` measurement recorded **319.8 MB peak RSS**
(`pipeline.run_from_paths`, `548.6 MB` commit) and **346.1 MB peak RSS**
(`AppTest.from_file("ui/app.py")`, `575.6 MB` commit, `168.1 MB`
post-GC RSS).

## Deliverables, in order

1. Python floor change (3.11+), CI matrix 3.11/3.12, Docker 3.12 — **done (PR 3)**.
2. Pipeline facade extraction (`pipeline.py`), no CLI behaviour change — **done (PR 3)**.
3. UI implementation (`ui/app.py`, `ui/__init__.py`), `requirements-ui.txt`, `ui/requirements.txt`, `.streamlit/config.toml`, `tests/test_ui_app.py` (17 `AppTest` tests), CI `ui` job, peak RAM verification, Cloud deployment hardening, README & context sync — **done (PR #20 / PR #21)**.
4. Community Cloud deployment, human step, link added to README.

## Acceptance criteria

- `streamlit run ui/app.py` opens locally and runs each schema on
  synthetic input without touching the repository working tree.
- For the same CSV, the UI's headline numbers match the CLI's report.
- Downloads match the CLI's generated files in content.
- Core suite green at 3.11 and 3.12, ruff clean, UI tests green.
- Failure paths show readable messages, never tracebacks.
- The deployed app wakes from sleep and runs within Cloud limits.

## Out of scope

Authentication, user accounts, persistence, multi-user sessions,
scheduled runs, cloud storage, forecasting, and any restructuring of
the pipeline beyond the facade extraction.
