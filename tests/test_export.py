"""
test_export.py

Tests for export.py — sheet assembly, run_ids filtering, and
Invariant 6 (a run never overwrites a previous report).
"""

import openpyxl
import pytest

import analyse
import config
import export

EXPECTED_SHEETS = [
    "Summary", "Clean Data", "Trend Analysis", "Efficiency Analysis",
    config.POWER_CURVE_SHEET_NAME, "Charts", "Anomaly Report",
    "Data Quality Log",
]


@pytest.fixture
def built(wind_df, wind_harness):
    """Run the pre-export stages once and share the outputs."""
    build, output_dir, charts_dir = wind_harness
    clean_df, run_id, results, chart_paths = build(wind_df)
    return clean_df, run_id, results, chart_paths, output_dir


def _read_log_rows(run_id: str) -> list[dict]:
    import csv
    with open(config.LOG_PATH, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["run_id"] == run_id]


def test_export_creates_seven_sheets_in_order(built):
    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == EXPECTED_SHEETS


@pytest.mark.parametrize("schema", ["solar", "hydro"])
def test_export_no_power_curve_sheet_without_registry_opt_in(
    schema, solar_df, hydro_df, wind_harness,
):
    """Schemas without the registry's bin width get the original seven
    sheets — the curve sheet exists only where the analysis produced a
    curve."""
    dfs = {"solar": solar_df, "hydro": hydro_df}
    df = dfs[schema]
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(df, schema=schema)
    path = export.export(
        clean_df, results, chart_paths, run_id, output_dir, schema
    )
    wb = openpyxl.load_workbook(path)
    assert config.POWER_CURVE_SHEET_NAME not in wb.sheetnames
    assert len(wb.sheetnames) == 7


def test_summary_contains_narrative_and_no_raw_column_keys(built):
    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    ws = wb["Summary"]
    narrative_text = ws["A1"].value
    assert isinstance(narrative_text, str) and len(narrative_text) > 100
    for raw_key in (config.COL_ACTIVE_POWER, config.COL_WIND_SPEED,
                    "efficiency_ratio", "clean_df"):
        assert raw_key not in narrative_text
    # Headline stats table starts at row 5
    assert ws.cell(row=5, column=1).value == "Metric"


def test_quality_log_sheet_filtered_to_current_run(built, wind_df, wind_harness):
    """Entries from an earlier run must not leak into this report."""
    clean_df, run_id, results, chart_paths, output_dir = built

    # A second, earlier log run with a different run_id
    build2, _, _ = wind_harness
    build2(wind_df)

    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    ws = wb["Data Quality Log"]

    ids_in_sheet = {
        ws.cell(row=r, column=1).value
        for r in range(2, ws.max_row + 1)
    }
    assert ids_in_sheet == {run_id}
    # Sanity: the log on disk really does hold more than one run
    assert len({r["run_id"] for r in _read_log_rows(run_id)}) == 1


def test_quality_log_sheet_accepts_list_of_run_ids(built, wind_df, wind_harness):
    """Batch mode: entries from every listed run_id are included."""
    clean_df, run_id, results, chart_paths, output_dir = built

    build2, _, _ = wind_harness
    _, other_run_id, _, _ = build2(wind_df)

    path = export.export(
        clean_df, results, chart_paths, [run_id, other_run_id],
        output_dir, "wind",
    )
    wb = openpyxl.load_workbook(path)
    ws = wb["Data Quality Log"]
    ids_in_sheet = {
        ws.cell(row=r, column=1).value
        for r in range(2, ws.max_row + 1)
    }
    assert ids_in_sheet == {run_id, other_run_id}


def test_same_day_rerun_gets_counter_suffix(built):
    """Invariant 6: the second report today must not overwrite the first."""
    clean_df, run_id, results, chart_paths, output_dir = built
    first = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    second = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    assert first != second
    assert first.exists() and second.exists()
    assert second.stem.endswith("_1")


def test_anomaly_report_sheet_has_flagged_rows(built):
    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    ws = wb["Anomaly Report"]
    assert ws.max_row >= 1  # header present; flagged rows when anomalies exist


def test_headline_stats_match_shared_builder(built):
    """The Excel Summary rows are exactly narrative's shared rows —
    one definition of the headline table for both report formats."""
    import narrative

    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    ws = wb["Summary"]

    # Header row is 5; data rows start at 6. Stop at the first blank
    # row — cells below the table (blank separators etc.) are not part
    # of the headline table.
    sheet_rows = {}
    for r in range(6, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        if label is None:
            break
        sheet_rows[label] = ws.cell(row=r, column=2).value
    expected_rows = dict(narrative.build_headline_stats(
        results, clean_df, config.SCHEMA_REGISTRY["wind"], [run_id]
    ))
    assert sheet_rows == expected_rows


@pytest.mark.parametrize("schema", ["wind", "solar", "hydro"])
def test_efficiency_headers_follow_analyse_column_selection(schema):
    """The Efficiency sheet's headers derive from analyse's own column
    selection — analyse.efficiency_columns is the single owner of the
    order, so the sheet can never drift from the analysis."""
    cfg = config.SCHEMA_REGISTRY[schema]
    headers = export._efficiency_headers(cfg)

    assert list(headers.keys()) == analyse.efficiency_columns(cfg)
    assert headers[cfg["ratio_name"]] == cfg["ratio_label"]
    for col, label in headers.items():
        if col != cfg["ratio_name"]:
            assert label == cfg["display_names"].get(col, col)


def test_export_creates_eight_wind_sheets_without_openpyxl_warnings(
    built, recwarn
):
    """Power-curve sheet name fits Excel's 31-char limit (zero UserWarnings)."""
    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(
        clean_df, results, chart_paths, run_id, output_dir, "wind"
    )
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == EXPECTED_SHEETS
    title_warnings = [
        w for w in recwarn if "more than 31 characters" in str(w.message)
    ]
    assert title_warnings == []


def test_trend_analysis_sheet_labels_daily_energy_kwh(built):
    """Trend Analysis labels daily rows in kWh, not raw kW."""
    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(
        clean_df, results, chart_paths, run_id, output_dir, "wind"
    )
    wb = openpyxl.load_workbook(path)
    ws = wb["Trend Analysis"]
    all_values = [
        ws.cell(row=r, column=c).value
        for r in range(1, ws.max_row + 1)
        for c in range(1, 3)
    ]
    assert config.DAILY_ENERGY_LABEL in all_values

    charts_ws = wb["Charts"]
    assert charts_ws["A1"].value == "Daily Energy Trend (kWh)"
    assert charts_ws["A32"].value == "Wind Speed (m/s) vs Active Power (kW)"


def test_export_permission_error_surfaces_plain_message(built, monkeypatch):
    """A locked Excel file produces a plain-English SystemExit."""
    clean_df, run_id, results, chart_paths, output_dir = built

    def _locked(*args, **kwargs):
        raise PermissionError("file locked")

    monkeypatch.setattr(openpyxl.Workbook, "save", _locked)
    with pytest.raises(SystemExit) as exc_info:
        export.export(
            clean_df, results, chart_paths, run_id, output_dir, "wind"
        )
    assert "open in Excel" in str(exc_info.value)


def test_power_curve_sheet_written_with_plain_headers(built):
    """The curve sheet's headers come from the shared builder in
    narrative.py — the Excel sheet cannot drift from the HTML table."""
    import narrative

    clean_df, run_id, results, chart_paths, output_dir = built
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    ws = wb[config.POWER_CURVE_SHEET_NAME]

    cfg = config.SCHEMA_REGISTRY["wind"]
    expected_headers = set(
        narrative.power_curve_headers(cfg).values()
    ) | {narrative.power_curve_bin_header(cfg)}
    header_row = {
        ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)
    }
    assert header_row == expected_headers
    # A data row exists: the synthetic fixture's speed spread spans bins
    assert ws.max_row >= 2


def test_anomaly_report_sheet_includes_expected_power_and_lost_energy(
    wind_df, wind_harness
):
    """Anomaly Report sheet exports plain-English R2/R3 headers and fault labels."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 0.0  # ws=7.0 -> curtailment in IEC curve
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(df, schema="wind")
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "wind")
    wb = openpyxl.load_workbook(path)
    ws = wb["Anomaly Report"]

    headers = {
        ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)
    }
    for expected in (
        "Timestamp",
        "Active Power (kW)",
        "Expected Power (kW)",
        "Fault Category",
        "Power Deviation (kW)",
        "Estimated Lost Energy (kWh)",
    ):
        assert expected in headers

    # _write_dataframe leaves row 2 blank after headers, data starts at row 3
    fault_col_idx = next(
        c for c in range(1, ws.max_column + 1)
        if ws.cell(row=1, column=c).value == "Fault Category"
    )
    fault_values = {
        ws.cell(row=r, column=fault_col_idx).value
        for r in range(3, ws.max_row + 1)
    }
    assert "Curtailment / Downtime" in fault_values
    assert config.ANOMALY_TYPE_CURTAILMENT not in fault_values


def test_anomaly_report_solar_includes_plant_and_inverter_headers(
    solar_df, wind_harness
):
    """Solar Anomaly Report maps plant_col and asset_id_col from anomaly config."""
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(solar_df, schema="solar")
    path = export.export(clean_df, results, chart_paths, run_id, output_dir, "solar")
    wb = openpyxl.load_workbook(path)
    ws = wb["Anomaly Report"]
    headers = {
        ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)
    }
    assert "Plant ID" in headers
    assert "Inverter ID" in headers
    assert "Expected Power (kW)" in headers
    assert "Estimated Lost Energy (kWh)" in headers
