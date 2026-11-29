# Code Standards

## General

- Keep modules small and single-purpose. One module, one job.
  If a module needs a comment to explain what a section of it
  does, that section should be its own function.
- Fix root causes. Do not layer workarounds on top of bad data
  or broken logic.
- Do not mix unrelated concerns in one function or module.
- Explicit over implicit. If something is dropped, coerced, or
  skipped — print it to the terminal and record it in the log.
- Never mutate a caller's DataFrame; return new frames or work on
  an explicit `.copy()` (tests assert non-mutation for analyse and
  detect).
- `ruff check .` must pass (E/F/W/I, line-length 100) — it gates
  CI. Per-file E402 exemptions (`visualise.py` for matplotlib's
  Agg-before-pyplot ordering, `scripts/*.py` and `ui/app.py` for
  `sys.path` bootstrapping) are documented in `pyproject.toml`.

## Python

- Target Python 3.11+ (Python 3.10 reached end of life in October 2026
  and is no longer supported). Use type hints on all function signatures.
- Avoid bare `except`. Catch specific exception types and re-raise
  with a plain-English message at the module boundary.
- Validate all external input (CSV content, CLI arguments, facade inputs)
  at the system boundary — in `ingest.py`, `pipeline.py`, and `main.py` —
  before passing data downstream.
- Do not use mutable default arguments. Do not use global state.
- Do not modify DataFrames in place. Return new DataFrames or
  explicit `.copy()` where mutation is necessary.

## Functions

- Every function must have a docstring. Minimum content:
  - What the function does (one sentence)
  - Parameters: name, type, and meaning
  - Return value: type and meaning
  - Assumptions: what the function expects to be true about
    its inputs
- Functions must do one thing. A function that needs an internal
  comment to explain a section should split that section out.
- Functions must not produce side effects beyond their documented
  return value, with two explicit exceptions:
  - `clean.py` functions append to `logs/data_quality.log`
  - `export.py` and `visualise.py` functions write to `output/`
  Both are documented in their respective module docstrings.

## Configuration and the Schema Registry

- All column names, file paths, numeric thresholds, date format
  strings, and log field names live in `config.py` only.
- Reference column names using their constant:
  `config.COL_ACTIVE_POWER`, not `"LV ActivePower (kW)"`.
- When adding a new constant, add it to `config.py` first, then
  reference the constant. Never the other way around.
- Do not rename existing constants without updating every reference
  across all modules.
- Every per-schema behaviour is a registry key — labels, display
  names, `interval_minutes`, `scatter_reference`, and the
  `distribution` spec. Modules must not branch on schema names; a
  new schema is a registry entry plus column constants and nothing
  else. Registry integrity is enforced by `tests/test_config.py`.
- CLI choices (`--schema`) derive from `SCHEMA_REGISTRY.keys()` —
  never a literal list.

## Quality Log Standards

- Every log entry written by `clean.py` must include:
  - `run_id`: a UUID generated once at the start of each run
  - `run_timestamp`: ISO 8601 datetime of the run start
  - `column`: the column the issue was found in (or `"row"` for
    whole-row operations like deduplication)
  - `issue_type`: one of `duplicate`, `null`, `type_coercion`,
    `date_parse_failure`, `alternate_date_format`, `scale_plausibility`,
    `unit_scaling`
  - `row_count`: number of rows affected
  - `action_taken`: one of `dropped`, `filled_median`, `coerced`,
    `flagged`, `scaled`
- Log entries are appended as CSV rows to `logs/data_quality.log`.
  The file is never truncated. If the file does not exist, create
  it with a header row on first write.

## CLI and Terminal Output

- Use `argparse` for all CLI argument handling. Do not read
  `sys.argv` directly outside of `main.py`.
- Print stage markers in this exact format:
  `[LOAD]`, `[CLEAN]`, `[ANALYSE]`, `[DETECT]`, `[VISUALISE]`,
  `[EXPORT]`; batch mode adds `[BATCH]` and `[SKIP]` lines.
- Print counts on a single line immediately after each stage:
  `[CLEAN] 52,608 rows in → 51,943 rows clean (665 dropped)`
- Print the full output path on successful completion:
  `Report saved → output/report_2026-05-07.xlsx`
- Never let a Python traceback reach the user. Catch at the
  pipeline/CLI boundary (`pipeline.py` / `main.py`) and surface a
  plain-English message with enough context to diagnose the problem.

## Date Parsing

- Parse strictly per file against the schema's registered `date_format`
  first, then each layout in `alternate_date_formats` (using
  `pd.to_datetime(series, format=fmt, errors="coerce")` and accepting a
  layout only when every row parses cleanly).
- Never fall back to `format="mixed"` or `infer_datetime_format`: silent
  inference swaps day and month on day-first dates (`01`–`12`), corrupting
  time-series order and monthly aggregates.
- If an alternate registered format is used, print a `[CLEAN]` notice
  and log `issue_type="alternate_date_format"` with the full row count.
- If no registered format fits the entire column, raise a descriptive
  `SystemExit` listing the attempted formats and sample raw values. Do
  not silently drop or produce `NaT` values.
- After parsing, the schema's `datetime_col` must be dtype `datetime64`
  before the DataFrame is passed to any downstream module.

## Efficiency Calculations

- Before computing any efficiency/conversion ratio, filter the
  working DataFrame to operational rows using the registry
  minimums: primary power > `min_primary` AND reference >
  `min_reference` (both zero, exclusive, for every current schema).
- Do not replace zero values with NaN or a sentinel — exclude the
  rows entirely so they cannot affect any downstream statistic.
- Print the excluded count immediately after filtering:
  `[ANALYSE] N rows excluded from efficiency (zero theoretical or non-positive output)`
- Never compute a ratio on a DataFrame that has not had this filter
  applied.
- Operational hours in narratives derive from the registry's
  `interval_minutes` — never a hardcoded 10-minute assumption.

## Summary Sheet Narrative

- The Summary sheet must open with a narrative paragraph before any
  tables or numbers appear.
- The paragraph must be generated programmatically from real computed
  values — not hardcoded placeholder text.
- Minimum content: total operational hours analysed, mean active power
  output (kW), overall efficiency ratio (%), and one notable pattern
  derived from the data (e.g. peak output month, dominant wind
  direction quadrant).
- Length: 3–5 sentences. Written for a non-technical reader.
- No raw column key names, Python variable names, or numeric indices
  may appear anywhere on the Summary sheet. Use plain-English labels.

## File Organisation

- `main.py` — Project root. Thin CLI entry point delegating to `pipeline.py`.
- `pipeline.py` — Project root. Shared full-chain orchestration facade.
- `ui/__init__.py` / `ui/app.py` — `ui/` package. Presentation-only Streamlit web UI over `pipeline.py`, `config.py`, and `narrative.py`.
- `ingest.py` — Project root. Load and validate.
- `clean.py` — Project root. Clean and log.
- `analyse.py` — Project root. Statistics and aggregations.
- `detect.py` — Project root. Anomaly detection.
- `visualise.py` — Project root. Chart generation.
- `export.py` — Project root. Excel assembly.
- `html_export.py` — Project root. HTML report assembly.
- `narrative.py` — Project root. Shared narrative builder.
- `config.py` — Project root. All constants, `SCHEMA_REGISTRY`, and pure registry-contract helpers (no I/O or runtime state).
- `pyproject.toml` — Project root. Sets `requires-python = ">=3.11"`, `pytest` `pythonpath`, and `ruff` configuration.
- `context/` — Living `.md` reference documents. Never modified
  by the pipeline.
- `docs/archive/` — Historical build documents (unit specs,
  retired workflow rules, the original progress tracker).
- `data/` — Input CSVs only. Never written to.
- `output/` — Generated `.xlsx` / `.html` reports.
- `output/charts/` — Generated `.png` chart figures.
- `logs/` — `data_quality.log`. Append-only.
- `requirements.txt` / `requirements-ui.txt` / `requirements-dev.txt` / `ui/requirements.txt` — Pinned core runtime / optional Streamlit UI / dev / Cloud auto-discovered UI dependencies (kept in sync via `tests/test_config.py`).
- `.streamlit/config.toml` — Project root. Streamlit browser configuration (`gatherUsageStats = false`).
- `README.md` — Project root. Usage documentation.
- `LICENSE` — Project root. MIT.
