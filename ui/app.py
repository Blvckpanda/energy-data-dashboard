"""
ui/app.py

Presentation-only Streamlit web interface for the Energy Operations Data
Dashboard. Contains zero analysis logic and zero schema-name branches:
all schema labels, controls, thresholds, and optional report sections are
derived dynamically from config.SCHEMA_REGISTRY, narrative.py, and
pipeline.py.

Every run executes inside an isolated tempfile.TemporaryDirectory so
neither output/ nor logs/data_quality.log in the repository is ever
mutated.
"""

import csv
import hashlib
import inspect
import io
import sys
import tempfile
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
import narrative
import pipeline

_CACHE_DATA_KWARGS: dict[str, Any] = {
    "max_entries": 4,
    "ttl": 3600,
    "show_spinner": False,
}
if "max_size" in inspect.signature(st.cache_data).parameters:
    _CACHE_DATA_KWARGS["max_size"] = "256MB"

_ANOMALY_PREVIEW_LIMIT = 200


@st.cache_data(**_CACHE_DATA_KWARGS)
def load_uploaded_csv(file_bytes: bytes, sha256_hex: str) -> pd.DataFrame:
    """
    Parse uploaded CSV bytes into a DataFrame cached by SHA-256 content hash.

    Parameters:
        file_bytes (bytes): raw uploaded file content
        sha256_hex (str): SHA-256 hex digest used as the cache key

    Returns:
        pd.DataFrame: parsed raw SCADA or weather DataFrame

    Assumptions:
        - file_bytes contains UTF-8/standard CSV text readable by pandas
    """
    del sha256_hex
    return pd.read_csv(io.BytesIO(file_bytes))


def _format_kpi_value(
    label: str,
    value: float | int,
    cfg: dict[str, Any],
) -> str:
    """
    Format a headline KPI metric with html_export parity.

    Parameters:
        label (str): plain-English KPI label from narrative.build_headline_stats
        value (float | int): raw numeric statistic value
        cfg (dict[str, Any]): active schema configuration dictionary

    Returns:
        str: formatted KPI display string
    """
    ratio_label = f"Mean {cfg['ratio_label']}"
    if pd.isna(value):
        return "—"
    if label == ratio_label:
        if cfg.get("ratio_is_percent", True):
            return f"{value:.1f}%"
        return f"{value:,.3f}"
    if isinstance(value, int):
        return f"{value:,}"
    if abs(float(value)) >= 1000:
        return f"{value:,.2f}"
    return f"{value:g}"


def _read_quality_rows(
    log_path: Path,
    run_ids: list[str],
) -> list[dict[str, str]]:
    """
    Read and filter quality-log rows for the active run IDs before cleanup.

    Parameters:
        log_path (Path): temporary session quality-log CSV path
        run_ids (list[str]): active pipeline run UUIDs

    Returns:
        list[dict[str, str]]: matching log rows with positive row_count
    """
    if not run_ids or not log_path.exists():
        return []
    with open(log_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return [
            row
            for row in reader
            if row.get(config.LOG_FIELD_RUN_ID) in run_ids
            and int(row.get(config.LOG_FIELD_ROW_COUNT, 0) or 0) > 0
        ]


def _aggregate_quality_table(
    quality_rows: list[dict[str, str]],
) -> pd.DataFrame:
    """
    Aggregate filtered quality-log rows by issue type and action taken.

    Parameters:
        quality_rows (list[dict[str, str]]): filtered session log entries

    Returns:
        pd.DataFrame: plain-English summary with Cleaning Check and
            Rows Affected columns
    """
    counts: dict[tuple[str, str], int] = {}
    for row in quality_rows:
        key = (
            row[config.LOG_FIELD_ISSUE_TYPE],
            row[config.LOG_FIELD_ACTION_TAKEN],
        )
        counts[key] = counts.get(key, 0) + int(row[config.LOG_FIELD_ROW_COUNT])

    action_labels = {
        "dropped": "rows dropped",
        "filled_median": "values filled with column median",
        "coerced": "values coerced",
        "flagged": "rows flagged for review",
        "scaled": "values explicitly scaled",
    }
    issue_labels = {
        "duplicate": "duplicate rows",
        "null": "missing values",
        "type_coercion": "non-numeric entries",
        "date_parse_failure": "date parsing failures",
        "alternate_date_format": "alternate registered date format used",
        "scale_plausibility": "implausible AC/DC power ratio",
        "unit_scaling": "explicit DC power scaling applied",
    }
    records = [
        {
            "Cleaning Check": issue_labels.get(issue, issue),
            "Rows Affected": f"{count:,} {action_labels.get(action, action)}",
        }
        for (issue, action), count in sorted(counts.items())
    ]
    return pd.DataFrame(records)


def _build_fault_breakdown(
    anomalies_df: pd.DataFrame,
) -> tuple[int, float, pd.DataFrame]:
    """
    Build fault-category summary statistics matching html_export.

    Parameters:
        anomalies_df (pd.DataFrame): anomalies result DataFrame

    Returns:
        tuple[int, float, pd.DataFrame]: total flagged count, total estimated
            lost energy (kWh), and sorted fault-breakdown summary DataFrame
    """
    if anomalies_df.empty:
        return 0, 0.0, pd.DataFrame()

    total = int(len(anomalies_df))
    total_lost_kwh = (
        float(anomalies_df["lost_energy_kwh"].sum())
        if "lost_energy_kwh" in anomalies_df.columns
        else 0.0
    )

    groups: list[tuple[int, str, float, float, float]] = []
    for atype, group in anomalies_df.groupby("anomaly_type", dropna=False):
        key = "" if pd.isna(atype) else str(atype)
        label = config.ANOMALY_TYPE_LABELS.get(
            key, key.replace("_", " ").title() or "Unknown"
        )
        count = int(len(group))
        share_pct = round(count / total * 100.0, 1)
        mean_dev = (
            float(group["deviation"].mean())
            if "deviation" in group.columns and not group["deviation"].isna().all()
            else 0.0
        )
        lost_kwh = (
            float(group["lost_energy_kwh"].sum())
            if "lost_energy_kwh" in group.columns
            else 0.0
        )
        groups.append((count, label, share_pct, mean_dev, lost_kwh))
    groups.sort(key=lambda item: (-item[0], item[1]))

    breakdown_df = pd.DataFrame(
        [
            {
                "Fault Type": label,
                "Intervals Flagged": count,
                "Share (%)": share_pct,
                "Mean Deviation (kW)": round(mean_dev, 1),
                "Estimated Lost Energy (kWh)": round(lost_kwh, 1),
            }
            for count, label, share_pct, mean_dev, lost_kwh in groups
        ]
    )
    return total, total_lost_kwh, breakdown_df


def _format_anomaly_preview(
    anomalies_df: pd.DataFrame,
    cfg: dict[str, Any],
    limit: int = _ANOMALY_PREVIEW_LIMIT,
) -> pd.DataFrame:
    """
    Prepare a bounded plain-English preview of flagged anomaly rows.

    Parameters:
        anomalies_df (pd.DataFrame): anomalies result DataFrame
        cfg (dict[str, Any]): active schema configuration dictionary
        limit (int): maximum number of rows to display

    Returns:
        pd.DataFrame: renamed preview DataFrame with readable fault labels
    """
    preview = anomalies_df.head(limit).copy()
    if "anomaly_type" in preview.columns and not preview.empty:
        preview["anomaly_type"] = preview["anomaly_type"].map(
            lambda val: (
                config.ANOMALY_TYPE_LABELS.get(
                    str(val), str(val).replace("_", " ").title()
                )
                if pd.notna(val)
                else "Unknown"
            )
        )

    headers = {
        cfg["datetime_col"]: "Timestamp",
        "source_file": "Source File",
        cfg["primary_power_col"]: cfg["primary_label"],
        "expected_power": "Expected Power (kW)",
        "anomaly_type": "Fault Category",
        "deviation": "Power Deviation (kW)",
        "lost_energy_kwh": "Estimated Lost Energy (kWh)",
    }
    anomaly_cfg = cfg.get("anomaly", {})
    for opt_key in ("plant_col", "asset_id_col"):
        col_name = cfg.get(opt_key) or anomaly_cfg.get(opt_key)
        if col_name:
            headers[col_name] = cfg["display_names"].get(col_name, col_name)

    return preview.rename(columns=headers)


def _format_overview_frames(
    results: dict[str, pd.DataFrame],
    cfg: dict[str, Any],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Format monthly, daily, and distribution result tables with plain-English
    headers and Arrow-safe index types.

    Parameters:
        results (dict[str, pd.DataFrame]): pipeline analysis results
        cfg (dict[str, Any]): active schema configuration dictionary

    Returns:
        tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]: formatted monthly,
            daily, and distribution DataFrames
    """
    primary = cfg["primary_power_col"]

    monthly = results["monthly"].copy()
    monthly_display = monthly.rename(
        columns={primary: f"Mean {cfg['primary_label']}"}
    )
    if isinstance(monthly_display.index, pd.DatetimeIndex):
        monthly_display.index = monthly_display.index.strftime("%Y-%m")
    monthly_display = monthly_display.reset_index()
    monthly_display = monthly_display.rename(
        columns={monthly_display.columns[0]: "Month"}
    )

    daily = results["daily"].copy()
    daily_display = daily.rename(columns={primary: config.DAILY_ENERGY_LABEL})
    if isinstance(daily_display.index, pd.DatetimeIndex):
        daily_display.index = daily_display.index.strftime("%Y-%m-%d")
    daily_display = daily_display.reset_index()
    daily_display = daily_display.rename(
        columns={daily_display.columns[0]: "Date"}
    )

    dist_raw = results["distribution"].copy()
    spec = cfg["distribution"]
    if spec["kind"] == "bins":
        col_label = cfg["display_names"].get(spec["col"], spec["col"])
        dist_display = pd.DataFrame(
            {
                f"{col_label} Bin": dist_raw.index.astype(str),
                "Row Count": dist_raw["count"].to_numpy(),
            }
        )
    else:
        group_label = cfg["display_names"].get(
            spec["group_col"], spec["group_col"]
        )
        value_label = cfg["display_names"].get(
            spec["value_col"], spec["value_col"]
        )
        dist_display = dist_raw.reset_index().rename(
            columns={
                spec["group_col"]: group_label,
                "mean": f"Mean {value_label}",
                "count": "Row Count",
            }
        )

    return monthly_display, daily_display, dist_display


def _format_power_curve_table(
    power_curve_df: pd.DataFrame,
    cfg: dict[str, Any],
) -> pd.DataFrame:
    """
    Format the measured power curve with shared narrative headers and Yes/No
    data sufficiency flags.

    Parameters:
        power_curve_df (pd.DataFrame): measured binned power curve DataFrame
        cfg (dict[str, Any]): active schema configuration dictionary

    Returns:
        pd.DataFrame: display-ready power curve DataFrame
    """
    bin_header = narrative.power_curve_bin_header(cfg)
    col_headers = narrative.power_curve_headers(cfg)

    formatted = power_curve_df.copy()
    formatted.insert(0, bin_header, formatted.index.astype(str))
    formatted["sufficient"] = formatted["sufficient"].map(
        lambda flag: "Yes" if bool(flag) else "No"
    )
    formatted = formatted.reset_index(drop=True)
    return formatted.rename(columns=col_headers)


def _format_plant_summary_table(
    plant_df: pd.DataFrame,
    cfg: dict[str, Any],
) -> tuple[pd.DataFrame, bool]:
    """
    Format the plant summary for display, applying html_export's daily roll-up
    when interval rows exceed config.HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS.

    Parameters:
        plant_df (pd.DataFrame): interval-level plant summary DataFrame
        cfg (dict[str, Any]): active schema configuration dictionary

    Returns:
        tuple[pd.DataFrame, bool]: formatted display DataFrame and a flag
            indicating whether daily aggregation was applied
    """
    if len(plant_df) <= config.HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS:
        headers = narrative.plant_summary_headers(cfg)
        cols = [col for col in headers if col in plant_df.columns]
        return plant_df[cols].rename(columns=headers), False

    plant_col = cfg["plant_col"]
    datetime_col = cfg["datetime_col"]
    primary = cfg["primary_power_col"]
    reference = cfg["reference_col"]
    ratio = cfg["ratio_name"]
    hours_per_interval = cfg["interval_minutes"] / 60.0

    work = plant_df.copy()
    work["_date"] = work[datetime_col].dt.date
    daily = work.groupby([plant_col, "_date"], as_index=False).agg(
        daily_energy=(primary, lambda s: float(s.sum()) * hours_per_interval),
        mean_ref=(reference, "mean"),
        peak_inverters=("inverter_count", "max"),
        mean_ratio=(ratio, "mean"),
    )
    renamed = daily.rename(
        columns={
            plant_col: cfg["display_names"].get(plant_col, "Plant ID"),
            "_date": "Date",
            "daily_energy": config.DAILY_ENERGY_LABEL,
            "mean_ref": f"Mean {cfg['display_names'].get(reference, reference)}",
            "peak_inverters": "Peak Inverters Reporting",
            "mean_ratio": f"Mean {cfg['ratio_label']}",
        }
    )
    return renamed, True


def _materialize_run_payload(
    res: pipeline.PipelineResult,
    schema: str,
    cfg: dict[str, Any],
    session_log: Path,
    source_label: str,
) -> dict[str, Any]:
    """
    Read all ephemeral temp-dir artefacts into memory before directory cleanup.

    Parameters:
        res (pipeline.PipelineResult): pipeline execution result
        schema (str): active schema key from config.SCHEMA_REGISTRY
        cfg (dict[str, Any]): active schema configuration dictionary
        session_log (Path): temporary session quality-log file path
        source_label (str): human-readable input description

    Returns:
        dict[str, Any]: in-memory session-state payload safe across reruns
    """
    scatter_x_label = cfg.get("scatter_x_label", cfg["secondary_label"])
    chart_titles = [
        "Daily Energy Trend (kWh)",
        f"{scatter_x_label} vs {cfg['primary_label']}",
        "Monthly Mean Power",
        "Power Output with Anomalies Highlighted",
    ]
    chart_images = [
        (title, path.read_bytes())
        for title, path in zip(chart_titles, res.chart_paths)
        if path.exists()
    ]
    report_files = {
        fmt_key: (path.name, path.read_bytes())
        for fmt_key, path in res.report_paths.items()
        if path.exists()
    }
    quality_rows = _read_quality_rows(session_log, res.run_ids)

    return {
        "schema": schema,
        "clean_df": res.clean_df,
        "results": res.results,
        "run_ids": res.run_ids,
        "messages": res.messages,
        "chart_images": chart_images,
        "report_files": report_files,
        "quality_rows": quality_rows,
        "source_label": source_label,
    }


def _execute_pipeline_run(
    schema: str,
    use_demo: bool,
    demo_path: Path,
    primary_upload: Any,
    weather_upload: Any,
    dc_scale: float,
    fmt: str,
) -> dict[str, Any]:
    """
    Run the pipeline inside an isolated TemporaryDirectory and materialize outputs.

    Parameters:
        schema (str): selected schema key in config.SCHEMA_REGISTRY
        use_demo (bool): whether to read the local demo CSV path
        demo_path (Path): path to the local demo CSV file
        primary_upload (Any): primary Streamlit UploadedFile or None
        weather_upload (Any): optional weather Streamlit UploadedFile or None
        dc_scale (float): explicit DC power multiplier
        fmt (str): output report format ('both', 'excel', or 'html')

    Returns:
        dict[str, Any]: materialized payload ready for session_state storage

    Raises:
        SystemExit: if inputs are missing or any pipeline stage fails
    """
    cfg = config.SCHEMA_REGISTRY[schema]

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        out_dir = tmp / "output"
        session_log = tmp / "data_quality.log"

        if use_demo:
            res = pipeline.run_from_paths(
                demo_path,
                schema=schema,
                output_dir=out_dir,
                fmt=fmt,
                dc_scale=dc_scale,
                log_path=session_log,
            )
            source_label = f"Local demo dataset ({demo_path.name})"
        else:
            if primary_upload is None:
                raise SystemExit(
                    "Please upload a primary SCADA CSV file or select local "
                    "demo data before running the analysis."
                )

            primary_bytes = primary_upload.getvalue()
            primary_sha = hashlib.sha256(primary_bytes).hexdigest()
            raw_df = load_uploaded_csv(primary_bytes, primary_sha)

            weather_df: pd.DataFrame | None = None
            if "weather_required_columns" in cfg:
                if weather_upload is None:
                    raise SystemExit(
                        "This schema requires a plant weather sensor CSV. "
                        "Please upload the second CSV file in the sidebar."
                    )
                weather_bytes = weather_upload.getvalue()
                weather_sha = hashlib.sha256(weather_bytes).hexdigest()
                weather_df = load_uploaded_csv(weather_bytes, weather_sha)

            res = pipeline.run_from_frames(
                raw_df,
                schema=schema,
                output_dir=out_dir,
                weather_df=weather_df,
                fmt=fmt,
                dc_scale=dc_scale,
                log_path=session_log,
            )
            source_label = primary_upload.name

        return _materialize_run_payload(
            res, schema, cfg, session_log, source_label
        )


def _render_sidebar() -> dict[str, Any]:
    """
    Render registry-driven sidebar controls and return current selections.

    Returns:
        dict[str, Any]: user selections for schema, inputs, scaling, format,
            and whether the primary Run button was clicked
    """
    st.sidebar.header("Configuration")

    schema_keys = list(config.SCHEMA_REGISTRY.keys())
    schema = st.sidebar.selectbox(
        "Asset Schema",
        options=schema_keys,
        format_func=lambda s: f"{config.SCHEMA_REGISTRY[s]['asset_label']} ({s})",
    )
    cfg = config.SCHEMA_REGISTRY[schema]

    demo_path = config.DATA_DIR / "turbine.csv"
    demo_available = demo_path.is_file()
    use_demo = st.sidebar.checkbox(
        "Use local demo data",
        value=False,
        disabled=not demo_available,
        help=(
            f"Run on {demo_path.name} from the local data/ directory."
            if demo_available
            else "Unavailable: place turbine.csv inside data/ to enable."
        ),
    )

    primary_upload = st.sidebar.file_uploader(
        "Primary SCADA CSV",
        type=["csv"],
        disabled=use_demo,
        key="primary_csv_uploader",
    )

    weather_upload = None
    if "weather_required_columns" in cfg:
        weather_upload = st.sidebar.file_uploader(
            "Plant Weather Sensor CSV",
            type=["csv"],
            disabled=use_demo,
            key="weather_csv_uploader",
        )

    dc_scale = 1.0
    if "dc_power_col" in cfg:
        dc_scale = float(
            st.sidebar.number_input(
                "DC Power Scale Factor",
                min_value=0.0001,
                value=1.0,
                step=0.1,
                format="%.4g",
                help=(
                    "Optional multiplier applied to DC power during cleaning. "
                    "Use 0.1 for Kaggle Solar Plant 1's ~10x DC export."
                ),
            )
        )

    fmt = st.sidebar.radio(
        "Output Format",
        options=["both", "excel", "html"],
        horizontal=True,
    )

    run_clicked = st.sidebar.button(
        "Run Analysis",
        type="primary",
        width="stretch",
    )

    return {
        "schema": schema,
        "demo_path": demo_path,
        "use_demo": bool(demo_available and use_demo),
        "primary_upload": primary_upload,
        "weather_upload": weather_upload,
        "dc_scale": dc_scale,
        "fmt": fmt,
        "run_clicked": run_clicked,
    }


def _render_kpi_grid(
    results: dict[str, pd.DataFrame],
    clean_df: pd.DataFrame,
    cfg: dict[str, Any],
    run_ids: list[str],
) -> None:
    """
    Render the responsive KPI card grid using narrative.build_headline_stats.

    Parameters:
        results (dict[str, pd.DataFrame]): pipeline analysis results
        clean_df (pd.DataFrame): cleaned SCADA DataFrame
        cfg (dict[str, Any]): active schema configuration dictionary
        run_ids (list[str]): active run UUIDs
    """
    st.subheader("Headline Statistics")
    headline_rows = narrative.build_headline_stats(
        results, clean_df, cfg, run_ids
    )
    cols_per_row = 4
    for start in range(0, len(headline_rows), cols_per_row):
        row_items = headline_rows[start : start + cols_per_row]
        columns = st.columns(len(row_items))
        for col, (label, value) in zip(columns, row_items):
            col.metric(label=label, value=_format_kpi_value(label, value, cfg))


def _render_downloads(report_files: dict[str, tuple[str, bytes]]) -> None:
    """
    Render download buttons for generated Excel and/or HTML reports.

    Parameters:
        report_files (dict[str, tuple[str, bytes]]): map of format key to
            (filename, raw_bytes)
    """
    if not report_files:
        return

    st.subheader("Download Reports")
    cols = st.columns(len(report_files))
    button_specs = {
        "excel": (
            "Download Excel Report (.xlsx)",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        "html": ("Download HTML Report (.html)", "text/html"),
    }
    for col, (fmt_key, (filename, data_bytes)) in zip(
        cols, report_files.items()
    ):
        label, mime_type = button_specs.get(
            fmt_key, (f"Download {filename}", "application/octet-stream")
        )
        col.download_button(
            label=label,
            data=data_bytes,
            file_name=filename,
            mime=mime_type,
            width="stretch",
        )


def _render_results(payload: dict[str, Any]) -> None:
    """
    Render KPI cards, narrative, report downloads, and dynamic detail tabs.

    Parameters:
        payload (dict[str, Any]): materialized session-state run payload
    """
    schema: str = payload["schema"]
    cfg = config.SCHEMA_REGISTRY[schema]
    clean_df: pd.DataFrame = payload["clean_df"]
    results: dict[str, pd.DataFrame] = payload["results"]
    run_ids: list[str] = payload["run_ids"]
    messages: list[str] = payload["messages"]
    chart_images: list[tuple[str, bytes]] = payload["chart_images"]
    report_files: dict[str, tuple[str, bytes]] = payload["report_files"]
    quality_rows: list[dict[str, str]] = payload["quality_rows"]

    st.caption(
        f"Active schema: {cfg['asset_label']} ({schema}) · "
        f"Source: {payload['source_label']} · "
        f"{cfg['interval_minutes']}-minute SCADA interval"
    )

    _render_kpi_grid(results, clean_df, cfg, run_ids)

    st.subheader("Executive Summary")
    st.info(narrative.build_narrative(results, clean_df, schema))

    _render_downloads(report_files)

    has_power_curve = (
        "power_curve" in results and not results["power_curve"].empty
    )
    has_plant_summary = (
        "plant_summary" in results and not results["plant_summary"].empty
    )

    tab_labels = ["Overview", "Anomalies", "Data Quality"]
    if has_power_curve:
        tab_labels.append(config.POWER_CURVE_SHEET_NAME)
    if has_plant_summary:
        tab_labels.append(config.PLANT_SUMMARY_SHEET_NAME)
    tab_labels.append("Charts")

    tabs = st.tabs(tab_labels)
    tab_idx = 0

    with tabs[tab_idx]:
        dt_col = cfg["datetime_col"]
        start_ts = clean_df[dt_col].min()
        end_ts = clean_df[dt_col].max()
        c1, c2, c3 = st.columns(3)
        c1.metric("Date Range Start", start_ts.strftime("%Y-%m-%d %H:%M"))
        c2.metric("Date Range End", end_ts.strftime("%Y-%m-%d %H:%M"))
        c3.metric("Clean Rows", f"{len(clean_df):,}")

        monthly_df, daily_df, dist_df = _format_overview_frames(results, cfg)
        st.markdown("**Monthly Mean Power**")
        st.dataframe(monthly_df, width="stretch", hide_index=True)
        st.markdown("**Daily Energy Summary**")
        st.dataframe(daily_df, width="stretch", hide_index=True)
        st.markdown("**Distribution Analysis**")
        st.dataframe(dist_df, width="stretch", hide_index=True)
    tab_idx += 1

    with tabs[tab_idx]:
        anomalies_df = results.get("anomalies", pd.DataFrame())
        total_anomalies, total_lost_kwh, breakdown_df = _build_fault_breakdown(
            anomalies_df
        )
        if total_anomalies == 0:
            st.info("No anomalies were flagged during this period.")
        else:
            if total_lost_kwh >= config.ANOMALY_MWH_THRESHOLD_KWH:
                lost_label = f"{total_lost_kwh / 1000.0:,.1f} MWh"
            else:
                lost_label = f"{total_lost_kwh:,.1f} kWh"
            st.write(
                f"**{total_anomalies:,}** anomalies flagged across the "
                f"reporting period (**{lost_label}** estimated lost energy)."
            )
            st.markdown("**Fault Breakdown**")
            st.dataframe(breakdown_df, width="stretch", hide_index=True)
            st.markdown(
                f"**Flagged Intervals Preview** "
                f"(showing up to {min(total_anomalies, _ANOMALY_PREVIEW_LIMIT):,} "
                f"of {total_anomalies:,} rows)"
            )
            st.dataframe(
                _format_anomaly_preview(anomalies_df, cfg),
                width="stretch",
                hide_index=True,
            )
    tab_idx += 1

    with tabs[tab_idx]:
        if quality_rows:
            st.dataframe(
                _aggregate_quality_table(quality_rows),
                width="stretch",
                hide_index=True,
            )
        else:
            st.info(
                "Data quality checks ran for this report; no cleaning actions "
                "were required — all rows passed validation."
            )
        with st.expander("Pipeline Stage Log", expanded=False):
            st.code("\n".join(messages), language=None)
    tab_idx += 1

    if has_power_curve:
        with tabs[tab_idx]:
            st.dataframe(
                _format_power_curve_table(results["power_curve"], cfg),
                width="stretch",
                hide_index=True,
            )
        tab_idx += 1

    if has_plant_summary:
        with tabs[tab_idx]:
            plant_table, is_rollup = _format_plant_summary_table(
                results["plant_summary"], cfg
            )
            if is_rollup:
                st.caption(
                    f"Showing daily roll-up ({len(plant_table):,} plant-day "
                    f"rows from {len(results['plant_summary']):,} "
                    f"{cfg['interval_minutes']}-minute intervals). Full "
                    "interval rows are available in the Excel download."
                )
            st.dataframe(plant_table, width="stretch", hide_index=True)
        tab_idx += 1

    with tabs[tab_idx]:
        if not chart_images:
            st.info("No charts were generated for this run.")
        else:
            for idx in range(0, len(chart_images), 2):
                pair = chart_images[idx : idx + 2]
                cols = st.columns(len(pair))
                for col, (title, img_bytes) in zip(cols, pair):
                    col.subheader(title)
                    col.image(img_bytes, caption=title, width="stretch")


def main() -> None:
    """
    Configure the Streamlit page, render sidebar controls, execute pipeline runs
    in isolated temporary directories, and display outputs.

    Returns:
        None
    """
    st.set_page_config(
        page_title="Energy Operations Data Dashboard",
        layout="wide",
    )
    st.title("Energy Operations Data Dashboard")
    st.caption(
        "Registry-driven SCADA cleaning, performance analysis, anomaly "
        "detection, and Excel/HTML reporting."
    )

    controls = _render_sidebar()

    if controls["run_clicked"]:
        st.session_state.pop("last_error", None)
        try:
            with st.spinner("Running SCADA pipeline..."):
                payload = _execute_pipeline_run(
                    schema=controls["schema"],
                    use_demo=controls["use_demo"],
                    demo_path=controls["demo_path"],
                    primary_upload=controls["primary_upload"],
                    weather_upload=controls["weather_upload"],
                    dc_scale=controls["dc_scale"],
                    fmt=controls["fmt"],
                )
            st.session_state["last_run"] = payload
        except (SystemExit, Exception) as exc:
            st.session_state.pop("last_run", None)
            st.session_state["last_error"] = str(exc)

    if "last_error" in st.session_state:
        st.error(st.session_state["last_error"])
    elif "last_run" in st.session_state:
        _render_results(st.session_state["last_run"])
    else:
        st.info(
            "Select an asset schema in the sidebar, upload your SCADA CSV "
            "(or enable local demo data when available), and click Run Analysis."
        )


main()
