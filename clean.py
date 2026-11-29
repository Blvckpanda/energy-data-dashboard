"""
clean.py

Owns data cleaning and quality logging.
Accepts a raw DataFrame from ingest.py, applies cleaning steps
in a defined sequence, and returns a clean DataFrame.

Schema-aware: reads critical_columns, median_fill_columns,
datetime_col, and date_format from config.SCHEMA_REGISTRY.

Side effect: appends structured CSV rows to logs/data_quality.log
after every run. This file is append-only and never truncated.
"""

import csv
import math
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import config


def clean(
    df: pd.DataFrame,
    schema: str,
    dc_scale: float = 1.0,
    log_path: Path | None = None,
    log: Callable[[str], None] | None = None,
) -> tuple[pd.DataFrame, str]:
    """
    Run the full cleaning pipeline on a raw SCADA DataFrame.

    Steps executed in order:
      1. Remove duplicate rows
      2. Coerce numeric columns
      3. Apply explicit DC power scale (when dc_scale != 1.0)
      4. Handle nulls (drop critical, median-fill scalar non-critical,
         flag and keep NaN for circular/cumulative numeric columns)
      5. Parse the datetime column strictly against registered formats
      6. Check AC/DC conversion plausibility (schemas with dc_power_col)

    Parameters:
        df (pd.DataFrame): raw DataFrame from ingest.load_csv(),
                           schema already validated by ingest.validate_schema()
        schema (str): a schema name from config.SCHEMA_REGISTRY —
                      selects column config from
                      config.SCHEMA_REGISTRY
        dc_scale (float): explicit multiplier applied to dc_power_col
            before analysis (default 1.0 — no rescaling). Must be > 0;
            rejected for schemas that declare no dc_power_col.
        log_path (Path | None): quality-log CSV path to append to.
            Defaults to config.LOG_PATH when None.
        log (Callable[[str], None] | None): optional message sink for
            stage notices and warnings. Defaults to print when None.

    Returns:
        tuple[pd.DataFrame, str]:
            - clean DataFrame with correct dtypes, no duplicates, no nulls
              in critical columns
            - run_id (str): UUID4 string identifying this run, used by
              pipeline.py / main.py to filter the quality log for the current run

    Assumptions:
        - All required columns for the schema are present (validated upstream)
        - Input DataFrame is not modified in place — a copy is made
    """
    cfg = config.SCHEMA_REGISTRY[schema]
    target_log = config.LOG_PATH if log_path is None else Path(log_path)

    if (
        isinstance(dc_scale, bool)
        or not math.isfinite(dc_scale)
        or dc_scale <= 0
    ):
        raise SystemExit(
            f"Error: --dc-scale must be a finite positive number "
            f"(got {dc_scale})."
        )
    if dc_scale != 1.0 and "dc_power_col" not in cfg:
        raise SystemExit(
            f"Error: --dc-scale is only valid for schemas with a DC power "
            f"column; '{schema}' does not declare one."
        )

    run_id = str(uuid.uuid4())
    run_timestamp = datetime.now(timezone.utc).isoformat()

    df = df.copy()
    df = _remove_duplicates(df, run_id, run_timestamp, target_log)
    df = _coerce_numeric(df, cfg, run_id, run_timestamp, target_log)
    df = _apply_dc_scale(
        df, cfg, dc_scale, run_id, run_timestamp, target_log, log=log
    )
    df = _handle_nulls(df, cfg, run_id, run_timestamp, target_log)
    df = _parse_datetime(df, cfg, run_id, run_timestamp, target_log, log=log)
    _check_ac_dc_plausibility(
        df, cfg, run_id, run_timestamp, target_log, log=log
    )

    return df, run_id


def _remove_duplicates(
    df: pd.DataFrame,
    run_id: str,
    run_timestamp: str,
    log_path: Path,
) -> pd.DataFrame:
    """
    Remove fully duplicate rows from the DataFrame.

    A duplicate is defined as a row where ALL column values
    are identical to another row.

    Parameters:
        df (pd.DataFrame): DataFrame to deduplicate
        run_id (str): UUID for this run, written to the log
        run_timestamp (str): ISO 8601 run start time, written to the log
        log_path (Path): append-only quality log path

    Returns:
        pd.DataFrame: deduplicated DataFrame

    Assumptions:
        - A duplicate is defined as a row where ALL column values
          are identical to another row
    """
    before = len(df)
    df = df.drop_duplicates()
    dropped = before - len(df)

    _append_log(
        [
            {
                config.LOG_FIELD_RUN_ID:       run_id,
                config.LOG_FIELD_TIMESTAMP:    run_timestamp,
                config.LOG_FIELD_COLUMN:       "row",
                config.LOG_FIELD_ISSUE_TYPE:   "duplicate",
                config.LOG_FIELD_ROW_COUNT:    dropped,
                config.LOG_FIELD_ACTION_TAKEN: "dropped",
            }
        ],
        log_path,
    )

    return df


def _coerce_numeric(
    df: pd.DataFrame,
    cfg: dict,
    run_id: str,
    run_timestamp: str,
    log_path: Path,
) -> pd.DataFrame:
    """
    Coerce numeric columns to float64.

    Iterates all columns in critical_columns + median_fill_columns +
    no_fill_numeric_columns minus the datetime column. Non-numeric
    values become NaN via pd.to_numeric(errors='coerce'). NaN values
    are addressed in the subsequent _handle_nulls step.

    Parameters:
        df (pd.DataFrame): DataFrame with raw column types
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        run_id (str): UUID for this run
        run_timestamp (str): ISO 8601 run start time
        log_path (Path): append-only quality log path

    Returns:
        pd.DataFrame: DataFrame with numeric columns cast to float64

    Assumptions:
        - datetime_col is not touched by this function
        - Columns are already present (validated by ingest)
    """
    datetime_col = cfg["datetime_col"]
    candidates = (
        list(cfg["critical_columns"])
        + list(cfg["median_fill_columns"])
        + list(cfg.get("no_fill_numeric_columns", []))
    )
    numeric_cols: list[str] = []
    for col in candidates:
        if col != datetime_col and col not in numeric_cols:
            numeric_cols.append(col)

    log_entries = []

    for col in numeric_cols:
        before_nulls = df[col].isna().sum()
        df[col] = pd.to_numeric(df[col], errors="coerce")
        after_nulls = df[col].isna().sum()
        newly_coerced = int(after_nulls - before_nulls)

        log_entries.append({
            config.LOG_FIELD_RUN_ID:       run_id,
            config.LOG_FIELD_TIMESTAMP:    run_timestamp,
            config.LOG_FIELD_COLUMN:       col,
            config.LOG_FIELD_ISSUE_TYPE:   "type_coercion",
            config.LOG_FIELD_ROW_COUNT:    newly_coerced,
            config.LOG_FIELD_ACTION_TAKEN: "coerced",
        })

    _append_log(log_entries, log_path)
    return df


def _apply_dc_scale(
    df: pd.DataFrame,
    cfg: dict,
    dc_scale: float,
    run_id: str,
    run_timestamp: str,
    log_path: Path,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """
    Apply an explicit user-supplied scale factor to dc_power_col.

    No-op when dc_scale == 1.0 or when the schema has no dc_power_col.
    Every scaling application is emitted and logged for auditability.

    Parameters:
        df (pd.DataFrame): DataFrame after numeric coercion
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        dc_scale (float): positive multiplier to apply
        run_id (str): UUID for this run
        run_timestamp (str): ISO 8601 run start time
        log_path (Path): append-only quality log path
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        pd.DataFrame: DataFrame with dc_power_col scaled when requested
    """
    if dc_scale == 1.0 or "dc_power_col" not in cfg:
        return df

    emit = print if log is None else log
    dc_col = cfg["dc_power_col"]
    affected = int(df[dc_col].notna().sum())
    df[dc_col] = df[dc_col] * dc_scale
    emit(
        f"[CLEAN] Applied explicit DC power scale x{dc_scale:g} "
        f"to {dc_col} ({affected:,} rows)"
    )
    _append_log(
        [
            {
                config.LOG_FIELD_RUN_ID:       run_id,
                config.LOG_FIELD_TIMESTAMP:    run_timestamp,
                config.LOG_FIELD_COLUMN:       dc_col,
                config.LOG_FIELD_ISSUE_TYPE:   "unit_scaling",
                config.LOG_FIELD_ROW_COUNT:    affected,
                config.LOG_FIELD_ACTION_TAKEN: "scaled",
            }
        ],
        log_path,
    )
    return df


def _handle_nulls(
    df: pd.DataFrame,
    cfg: dict,
    run_id: str,
    run_timestamp: str,
    log_path: Path,
) -> pd.DataFrame:
    """
    Handle null values using column-specific strategies.

    Critical columns: rows with nulls are dropped entirely.
    Non-critical scalar columns: nulls are filled with the column median.
    No-fill numeric columns (circular angles, cumulative counters): nulls
    are counted, flagged in the log, and preserved as NaN.

    Parameters:
        df (pd.DataFrame): DataFrame after numeric coercion
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        run_id (str): UUID for this run
        run_timestamp (str): ISO 8601 run start time
        log_path (Path): append-only quality log path

    Returns:
        pd.DataFrame: DataFrame with no nulls in critical columns
                      and medians substituted in scalar non-critical columns

    Assumptions:
        - Numeric coercion has already run — non-critical columns
          are float64 so median() is meaningful
    """
    log_entries = []

    # Critical columns — drop rows with nulls
    for col in cfg["critical_columns"]:
        null_count = int(df[col].isna().sum())
        if null_count > 0:
            # .copy() — dropna returns a view-backed slice; assigning
            # into it afterwards triggers pandas SettingWithCopyWarning
            df = df.dropna(subset=[col]).copy()
        log_entries.append({
            config.LOG_FIELD_RUN_ID:       run_id,
            config.LOG_FIELD_TIMESTAMP:    run_timestamp,
            config.LOG_FIELD_COLUMN:       col,
            config.LOG_FIELD_ISSUE_TYPE:   "null",
            config.LOG_FIELD_ROW_COUNT:    null_count,
            config.LOG_FIELD_ACTION_TAKEN: "dropped",
        })

    # Non-critical scalar columns — fill nulls with column median
    for col in cfg["median_fill_columns"]:
        null_count = int(df[col].isna().sum())
        if null_count > 0:
            median_val = df[col].median()
            df[col] = df[col].fillna(median_val)
        log_entries.append({
            config.LOG_FIELD_RUN_ID:       run_id,
            config.LOG_FIELD_TIMESTAMP:    run_timestamp,
            config.LOG_FIELD_COLUMN:       col,
            config.LOG_FIELD_ISSUE_TYPE:   "null",
            config.LOG_FIELD_ROW_COUNT:    null_count,
            config.LOG_FIELD_ACTION_TAKEN: "filled_median",
        })

    # Circular / cumulative numeric columns — flag nulls, never median-fill
    for col in cfg.get("no_fill_numeric_columns", []):
        null_count = int(df[col].isna().sum())
        log_entries.append({
            config.LOG_FIELD_RUN_ID:       run_id,
            config.LOG_FIELD_TIMESTAMP:    run_timestamp,
            config.LOG_FIELD_COLUMN:       col,
            config.LOG_FIELD_ISSUE_TYPE:   "null",
            config.LOG_FIELD_ROW_COUNT:    null_count,
            config.LOG_FIELD_ACTION_TAKEN: "flagged",
        })

    _append_log(log_entries, log_path)
    return df


def _parse_datetime(
    df: pd.DataFrame,
    cfg: dict,
    run_id: str,
    run_timestamp: str,
    log_path: Path,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """
    Parse the datetime column strictly against registered formats.

    Strategy:
      0. If already datetime64 (the solar_weather merge parses both
         files strictly before cleaning), keep it and log zero changes.
      1. Try cfg['date_format'], then each layout in
         cfg.get('alternate_date_formats', []). The entire column must
         parse cleanly under one registered format — never fall back to
         format='mixed', which silently swaps day and month on day-first
         dates (days 1..12).
      2. If no registered format matches the full column, raise
         SystemExit listing the attempted formats and sample values.

    Parameters:
        df (pd.DataFrame): DataFrame with datetime column as a string column
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        run_id (str): UUID for this run
        run_timestamp (str): ISO 8601 run start time
        log_path (Path): append-only quality log path
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        pd.DataFrame: DataFrame with datetime column as datetime64

    Assumptions:
        - Null rows in the datetime column have already been dropped
    """
    emit = print if log is None else log
    datetime_col = cfg["datetime_col"]
    primary_format = cfg["date_format"]

    if pd.api.types.is_datetime64_any_dtype(df[datetime_col]):
        _append_log(
            [
                {
                    config.LOG_FIELD_RUN_ID:       run_id,
                    config.LOG_FIELD_TIMESTAMP:    run_timestamp,
                    config.LOG_FIELD_COLUMN:       datetime_col,
                    config.LOG_FIELD_ISSUE_TYPE:   "type_coercion",
                    config.LOG_FIELD_ROW_COUNT:    0,
                    config.LOG_FIELD_ACTION_TAKEN: "coerced",
                }
            ],
            log_path,
        )
        return df

    formats = [primary_format] + [
        fmt for fmt in cfg.get("alternate_date_formats", [])
        if fmt != primary_format
    ]

    parsed = None
    used_format = None
    for candidate_format in formats:
        candidate = pd.to_datetime(
            df[datetime_col], format=candidate_format, errors="coerce"
        )
        if candidate.notna().all():
            parsed = candidate
            used_format = candidate_format
            break

    if parsed is None:
        examples = df[datetime_col].astype(str).head(3).tolist()
        raise SystemExit(
            f"Error: Could not parse date column '{datetime_col}' under "
            f"any registered format {formats}.\n"
            f"Sample values: {examples}\n"
            "Fix the timestamps or add the format to config.SCHEMA_REGISTRY "
            "(silent mixed-format guessing is disabled to prevent "
            "day/month swaps)."
        )

    df[datetime_col] = parsed

    if used_format != primary_format:
        emit(
            f"[CLEAN] Date column '{datetime_col}' parsed with registered "
            f"alternate format '{used_format}'"
        )
        issue_type = "alternate_date_format"
        affected_rows = len(df)
    else:
        issue_type = "type_coercion"
        affected_rows = 0

    _append_log(
        [
            {
                config.LOG_FIELD_RUN_ID:       run_id,
                config.LOG_FIELD_TIMESTAMP:    run_timestamp,
                config.LOG_FIELD_COLUMN:       datetime_col,
                config.LOG_FIELD_ISSUE_TYPE:   issue_type,
                config.LOG_FIELD_ROW_COUNT:    affected_rows,
                config.LOG_FIELD_ACTION_TAKEN: "coerced",
            }
        ],
        log_path,
    )

    return df


def _check_ac_dc_plausibility(
    df: pd.DataFrame,
    cfg: dict,
    run_id: str,
    run_timestamp: str,
    log_path: Path,
    log: Callable[[str], None] | None = None,
) -> None:
    """
    Flag physically implausible AC/DC ratios on schemas with DC power.

    A healthy PV inverter converts DC to AC near 90-99%. When the median
    daylight AC/DC ratio falls outside [AC_DC_RATIO_MIN_PLAUSIBLE,
    AC_DC_RATIO_MAX_PLAUSIBLE] (for example Kaggle Solar Plant 1 where
    DC_POWER is exported ~10x higher than AC_POWER), emit a clear
    warning and record a flagged entry in the quality log rather than
    silently rescaling telemetry.

    Parameters:
        df (pd.DataFrame): cleaned DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        run_id (str): UUID for this run
        run_timestamp (str): ISO 8601 run start time
        log_path (Path): append-only quality log path
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        None
    """
    if "dc_power_col" not in cfg:
        return

    emit = print if log is None else log
    primary_col = cfg["primary_power_col"]
    dc_col = cfg["dc_power_col"]
    active = df[(df[primary_col] > cfg["min_primary"]) & (df[dc_col] > 0)]
    if active.empty:
        return

    median_ratio = float((active[primary_col] / active[dc_col]).median())
    if (
        config.AC_DC_RATIO_MIN_PLAUSIBLE
        <= median_ratio
        <= config.AC_DC_RATIO_MAX_PLAUSIBLE
    ):
        return

    emit(
        f"[WARN] Implausible median AC/DC ratio ({median_ratio:.3f}) "
        f"across {len(active):,} active rows — verify {dc_col} scaling "
        "(Kaggle Solar Plant 1 records DC_POWER at ~10x AC scale; "
        "pass --dc-scale 0.1 if confirmed)"
    )
    _append_log(
        [
            {
                config.LOG_FIELD_RUN_ID:       run_id,
                config.LOG_FIELD_TIMESTAMP:    run_timestamp,
                config.LOG_FIELD_COLUMN:       dc_col,
                config.LOG_FIELD_ISSUE_TYPE:   "scale_plausibility",
                config.LOG_FIELD_ROW_COUNT:    len(active),
                config.LOG_FIELD_ACTION_TAKEN: "flagged",
            }
        ],
        log_path,
    )


def _append_log(entries: list[dict], log_path: Path | None = None) -> None:
    """
    Append one or more quality log entries to the quality log CSV.

    Creates the file with a header row on first write.
    Appends on all subsequent writes — never truncates.

    Parameters:
        entries (list[dict]): list of dicts, each containing all
                              six fields defined in config.LOG_FIELDS
        log_path (Path | None): destination log file; defaults to
                                config.LOG_PATH when None

    Returns:
        None

    Assumptions:
        - Each dict in entries contains exactly the keys in
          config.LOG_FIELDS in any order
    """
    target_path: Path = config.LOG_PATH if log_path is None else Path(log_path)
    file_exists = target_path.exists()

    # Fresh clones have no logs/ directory (gitignored) — create it
    # rather than crash on the first write
    target_path.parent.mkdir(parents=True, exist_ok=True)

    with open(target_path, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=config.LOG_FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerows(entries)
