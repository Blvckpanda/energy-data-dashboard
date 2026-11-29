"""
export.py

Owns Excel workbook assembly and file export.
Receives the clean DataFrame, analysis results dict, chart image
paths, run_id(s), schema, and output directory. Assembles an .xlsx
workbook — seven base sheets, plus a plant-summary sheet and/or the
measured power-curve sheet when the schema's registry entry enables
them — and returns the output file path.

Fully registry-driven: sheet headers, narrative text, and statistics
labels come from config.SCHEMA_REGISTRY — adding a schema requires
no changes here.

Side effect: writes one .xlsx file to output/.
"""

import csv
from datetime import date
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.dataframe import dataframe_to_rows

import analyse
import config
import narrative


def _efficiency_headers(cfg: dict) -> dict:
    """
    Build the Efficiency Analysis sheet's plain-English headers from
    the registry: display names for the efficiency DataFrame's own
    columns plus the ratio column.

    The column order is not re-derived here — analyse.efficiency_columns
    owns it, so this header map can never drift from the DataFrame the
    analysis actually produces.

    Parameters:
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        dict: mapping of raw column names to display headers
    """
    return {
        col: (cfg["ratio_label"] if col == cfg["ratio_name"]
              else cfg["display_names"].get(col, col))
        for col in analyse.efficiency_columns(cfg)
    }


def export(
    clean_df: pd.DataFrame,
    results: dict[str, pd.DataFrame],
    chart_paths: list[Path],
    run_ids: list[str],
    output_dir: Path,
    schema: str,
    log_path: Path | None = None,
) -> Path:
    """
    Assemble and save the multi-sheet Excel report.

    Parameters:
        clean_df (pd.DataFrame): cleaned SCADA DataFrame from clean.clean()
        results (dict[str, pd.DataFrame]): analysis results from
            analyse.analyse(). Must contain keys: 'stats', 'efficiency',
            'monthly', 'daily', 'daily_mean', 'distribution', 'anomalies'.
        chart_paths (list[Path]): list of four .png paths from
            visualise.visualise(), in order:
            [power_trend.png, wind_scatter.png, monthly_bar.png,
             anomaly_timeline.png]
        run_ids (list[str]): run UUIDs from clean.clean(), normalised
            to a list at the pipeline boundary (main._run_pipeline) —
            one for single-file runs, one per file for batch runs. The
            quality log is filtered to entries matching any of them.
        output_dir (Path): directory to write the report to
        schema (str): a schema name from config.SCHEMA_REGISTRY
        log_path (Path | None): optional quality-log CSV path override;
            defaults to config.LOG_PATH when None.

    Returns:
        Path: full path of the written .xlsx file,
              e.g. output/report_2026-05-20.xlsx

    Assumptions:
        - output_dir exists
        - All four chart .png files in chart_paths exist on disk
        - Quality log exists and contains entries for run_ids
    """
    cfg = config.SCHEMA_REGISTRY[schema]
    wb = Workbook()
    wb.remove(wb.active)  # Remove the default empty sheet

    # Add sheets in required order
    _write_summary(
        wb.create_sheet("Summary"), results, clean_df, cfg, run_ids, schema
    )
    _write_dataframe(
        wb.create_sheet("Clean Data"),
        clean_df,
        plain_headers=cfg["display_names"],
    )
    _write_trend_analysis(wb.create_sheet("Trend Analysis"), results, cfg)
    _write_efficiency_analysis(
        wb.create_sheet("Efficiency Analysis"), results["efficiency"], cfg
    )
    # Plant-interval summary — only for schemas whose registry entry
    # sets plant_col (solar_weather)
    if "plant_summary" in results:
        _write_plant_summary(
            wb.create_sheet(config.PLANT_SUMMARY_SHEET_NAME),
            results["plant_summary"], cfg,
        )
    # Measured power curve sheet — only for schemas whose registry
    # entry enables it (wind); present between Efficiency and Charts
    if "power_curve" in results:
        _write_power_curve(
            wb.create_sheet(config.POWER_CURVE_SHEET_NAME),
            results["power_curve"], cfg,
        )
    _write_charts(wb.create_sheet("Charts"), chart_paths, cfg)
    _write_anomalies(wb.create_sheet("Anomaly Report"), results["anomalies"], cfg)
    _write_quality_log(
        wb.create_sheet("Data Quality Log"), run_ids, log_path=log_path
    )

    # Build timestamped filename — Invariant 6
    base_filename = f"report_{date.today().isoformat()}"
    filename = f"{base_filename}.xlsx"
    out_path = output_dir / filename

    counter = 1
    while out_path.exists():
        filename = f"{base_filename}_{counter}.xlsx"
        out_path = output_dir / filename
        counter += 1

    try:
        wb.save(out_path)
    except PermissionError:
        raise SystemExit(
            f"Error: Cannot write {out_path} — the file may be open in "
            "Excel or locked. Close it and retry."
        )

    return out_path


# ── Narrative helpers ─────────────────────────────────────────────



def _write_summary(
    ws, results: dict, clean_df: pd.DataFrame, cfg: dict,
    run_ids: list[str], schema: str,
) -> None:
    """
    Write the Summary sheet with narrative paragraph and statistics table.

    Component 1 (rows 1-3): Narrative paragraph merged across A1:F3.
    Component 2 (rows 5+): Headline statistics table with plain-English
    labels and styled header. Batch runs add a Source Files Processed
    row equal to the number of run IDs.

    Parameters:
        ws: openpyxl Worksheet
        results (dict): analysis results from analyse.analyse()
        clean_df (pd.DataFrame): cleaned SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        run_ids (list[str]): current run ID, or per-file run IDs in
                             batch mode
        schema (str): active schema name — build_narrative keys the
                      registry lookup by name
    """
    # ── Component 1: Narrative paragraph ────────────────────────────
    narrative_text = narrative.build_narrative(results, clean_df, schema)

    ws.merge_cells("A1:F3")
    cell = ws.cell(row=1, column=1, value=narrative_text)
    cell.alignment = Alignment(wrap_text=True, vertical="top")

    # ── Component 2: Headline statistics table (rows 5 onward) ──────
    # Rows come from the shared builder in narrative.py — identical
    # row set and order as the HTML report's table
    stats_table = narrative.build_headline_stats(
        results, clean_df, cfg, run_ids
    )

    ws.cell(row=5, column=1, value="Metric")
    ws.cell(row=5, column=2, value="Value")
    for offset, (label, value) in enumerate(stats_table, start=1):
        cell_value = None if pd.isna(value) else value
        ws.cell(row=5 + offset, column=1, value=label)
        ws.cell(row=5 + offset, column=2, value=cell_value)

    # Style the header row (row 5)
    _style_header_row(ws, row_num=5, col_count=2)


def _write_dataframe(
    ws,
    df: pd.DataFrame,
    plain_headers: dict,
    write_index: bool = True,
) -> None:
    """
    Write a DataFrame to a worksheet with plain-English headers.

    Parameters:
        ws: openpyxl Worksheet to write to
        df (pd.DataFrame): DataFrame to write
        plain_headers (dict): mapping of raw column names to
                              plain-English display labels
        write_index (bool): include the DataFrame's index as the
                            first column (default True, matching the
                            other sheets). False when the index has
                            already been reset into a real column.
    """
    display_df = df.rename(columns=plain_headers)

    for row_idx, row in enumerate(
        dataframe_to_rows(display_df, index=write_index, header=True), start=1
    ):
        ws.append(row)
        if row_idx == 1:
            _style_header_row(ws, row_num=1, col_count=len(row))


def _write_trend_analysis(ws, results: dict, cfg: dict) -> None:
    """
    Write the Trend Analysis sheet with monthly and daily sections.

    Parameters:
        ws: openpyxl Worksheet
        results (dict): analysis results from analyse.analyse()
        cfg (dict): schema config from SCHEMA_REGISTRY
    """
    monthly_df = results["monthly"]
    daily_df = results["daily"]

    # ── Monthly section ────────────────────────────────────────────
    ws.cell(row=1, column=1, value="Monthly Mean Power").font = Font(
        bold=True, size=11
    )

    header_row = 2
    monthly_headers = ["Date", cfg["primary_label"]]
    ws.append(monthly_headers)
    _style_header_row(ws, row_num=header_row, col_count=len(monthly_headers))

    for idx, (date_val, power) in enumerate(monthly_df.iterrows()):
        val = power.iloc[0]
        ws.append([
            str(date_val.date()),
            None if pd.isna(val) else round(float(val), 2),
        ])

    # ── Daily section ──────────────────────────────────────────────
    daily_start_row = len(monthly_df) + 3 + 1  # monthly rows + blank + header

    ws.cell(row=daily_start_row, column=1, value="Daily Energy Output").font = (
        Font(bold=True, size=11)
    )

    daily_header_row = daily_start_row + 1
    daily_headers = ["Date", config.DAILY_ENERGY_LABEL]
    for col_idx, header in enumerate(daily_headers, start=1):
        ws.cell(row=daily_header_row, column=col_idx, value=header)
    _style_header_row(ws, row_num=daily_header_row, col_count=len(daily_headers))

    for row_offset, (date_val, power) in enumerate(daily_df.iterrows(), start=1):
        row_num = daily_header_row + row_offset
        val = power.iloc[0]
        ws.cell(row=row_num, column=1, value=str(date_val.date()))
        ws.cell(
            row=row_num, column=2,
            value=None if pd.isna(val) else round(float(val), 2),
        )


def _write_efficiency_analysis(
    ws, efficiency_df: pd.DataFrame, cfg: dict
) -> None:
    """
    Write the efficiency/conversion DataFrame to the sheet.

    Parameters:
        ws: openpyxl Worksheet
        efficiency_df (pd.DataFrame): efficiency results
        cfg (dict): schema config from config.SCHEMA_REGISTRY
    """
    _write_dataframe(ws, efficiency_df, plain_headers=_efficiency_headers(cfg))


def _write_plant_summary(
    ws, plant_summary_df: pd.DataFrame, cfg: dict
) -> None:
    """
    Write the plant-interval summary with shared plain-English headers.

    Parameters:
        ws: openpyxl Worksheet
        plant_summary_df (pd.DataFrame): analyse's plant-level result
        cfg (dict): schema config from config.SCHEMA_REGISTRY
    """
    display_df = plant_summary_df.reset_index(drop=True)
    # openpyxl writes float NaN as a visible value; blank excluded
    # intervals rather than inventing a number for them.
    display_df = display_df.where(pd.notna(display_df), None)
    _write_dataframe(
        ws, display_df,
        plain_headers=narrative.plant_summary_headers(cfg),
        write_index=False,
    )


def _write_power_curve(
    ws, power_curve_df: pd.DataFrame, cfg: dict
) -> None:
    """
    Write the measured power curve to its sheet (IEC 61400-12-1
    bins). Column headers come from narrative.power_curve_headers —
    one definition shared with the HTML report.

    Parameters:
        ws: openpyxl Worksheet
        power_curve_df (pd.DataFrame): analyse's power-curve result
        cfg (dict): schema config from config.SCHEMA_REGISTRY
    """
    display_df = power_curve_df.copy()
    # openpyxl cannot serialise pandas Interval objects, and its
    # dataframe_to_rows emits a named index as an orphan row rather
    # than a header cell. Reset the bin index into a real column named
    # with the shared plain-English bin header and write without the
    # extra index column — the sheet's header row then matches the
    # HTML table's exactly. The analysis result keeps the real
    # intervals for the HTML renderer.
    bin_header = narrative.power_curve_bin_header(cfg)
    display_df = display_df.reset_index()
    first_col = display_df.columns[0]
    display_df[first_col] = display_df[first_col].astype(str)
    display_df = display_df.rename(columns={first_col: bin_header})
    _write_dataframe(
        ws, display_df,
        plain_headers=narrative.power_curve_headers(cfg),
        write_index=False,
    )


def _write_charts(ws, chart_paths: list[Path], cfg: dict) -> None:
    """
    Embed chart .png files as images into the Charts sheet.

    Parameters:
        ws: openpyxl Worksheet
        chart_paths (list[Path]): list of .png file paths
        cfg (dict): schema config from config.SCHEMA_REGISTRY
    """
    anchors = ["A1", "A32", "A62", "A92"]
    scatter_x_label = cfg.get("scatter_x_label", cfg["secondary_label"])
    titles = [
        "Daily Energy Trend (kWh)",
        f"{scatter_x_label} vs {cfg['primary_label']}",
        "Monthly Mean Power",
        "Anomaly Timeline",
    ]

    for path, anchor, title in zip(chart_paths, anchors, titles):
        row_num = int(anchor[1:]) if len(anchor) > 2 else int(anchor[1])
        ws.cell(row=row_num, column=1, value=title).font = Font(
            bold=True, size=11
        )

        img = XLImage(str(path))
        img.width = 700
        img.height = 300
        img_anchor = f"A{row_num + 2}"
        ws.add_image(img, img_anchor)


def _write_anomalies(ws, anomalies_df: pd.DataFrame, cfg: dict) -> None:
    """
    Write the anomaly report to the Anomaly Report sheet with
    plain-English headers and fault category labels.

    Parameters:
        ws: openpyxl Worksheet
        anomalies_df (pd.DataFrame): output of detect.detect()
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        None

    Assumptions:
        - anomalies_df follows detect.detect() output columns
    """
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

    display_df = anomalies_df.copy()
    if "anomaly_type" in display_df.columns and not display_df.empty:
        display_df["anomaly_type"] = display_df["anomaly_type"].map(
            lambda val: (
                config.ANOMALY_TYPE_LABELS.get(
                    str(val), str(val).replace("_", " ").title()
                )
                if pd.notna(val) else None
            )
        )
    display_df = display_df.where(pd.notna(display_df), None)
    _write_dataframe(ws, display_df, plain_headers=headers)


def _write_quality_log(
    ws, run_ids: list[str], log_path: Path | None = None
) -> None:
    """
    Write quality log entries for the current run to the sheet.

    Parameters:
        ws: openpyxl Worksheet
        run_ids (list[str]): run UUIDs, normalised to a list at the
            pipeline boundary — entries matching any listed ID are
            included
        log_path (Path | None): optional quality-log CSV path override;
            defaults to config.LOG_PATH when None
    """
    target_log: Path = config.LOG_PATH if log_path is None else Path(log_path)
    normalized_ids = [run_ids] if isinstance(run_ids, str) else list(run_ids)

    with open(target_log, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = [
            r for r in reader
            if r[config.LOG_FIELD_RUN_ID] in normalized_ids
        ]

    # Write header
    headers = config.LOG_FIELDS
    ws.append(headers)
    _style_header_row(ws, row_num=1, col_count=len(headers))

    # Write matching rows
    for row in rows:
        ws.append([row[field] for field in headers])


def _style_header_row(ws, row_num: int, col_count: int) -> None:
    """
    Apply header styling to a row in a worksheet.

    Style: dark navy background (#1B3A5C), white bold text,
    centre-aligned.

    Parameters:
        ws: openpyxl Worksheet
        row_num (int): 1-based row number to style
        col_count (int): number of columns to style (starting from col 1)
    """
    header_fill = PatternFill(
        start_color="1B3A5C", end_color="1B3A5C", fill_type="solid"
    )
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_alignment = Alignment(horizontal="center", vertical="center")

    for col in range(1, col_count + 1):
        cell = ws.cell(row=row_num, column=col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
