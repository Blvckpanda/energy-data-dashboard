"""
test_pipeline_e2e.py

End-to-end smoke tests. Run the real pipeline functions from main.py
against synthetic CSVs, using pytest's tmp_path for full filesystem
isolation — closest thing to a real user run, for both single-file
and batch modes.
"""

import openpyxl
import pytest

import config
import main


def _isolate(tmp_path, monkeypatch):
    """Redirect all output paths into the isolated tmp_path."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "output")
    monkeypatch.setattr(config, "CHARTS_DIR", tmp_path / "output" / "charts")
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "logs" / "data_quality.log")
    (tmp_path / "logs").mkdir(parents=True)


def test_run_single_produces_report(wind_df, tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)

    csv_path = tmp_path / "synthetic_wind.csv"
    wind_df.to_csv(csv_path, index=False)

    main.run_single(csv_path, tmp_path / "output", schema="wind", fmt="excel")

    reports = list((tmp_path / "output").glob("report_*.xlsx"))
    charts = list((tmp_path / "output" / "charts").glob("*.png"))

    assert len(reports) == 1
    assert len(charts) == 4
    assert (tmp_path / "logs" / "data_quality.log").exists()


def test_run_single_creates_missing_output_dir(wind_df, tmp_path, monkeypatch):
    """--output directory is created when it does not exist yet."""
    _isolate(tmp_path, monkeypatch)

    csv_path = tmp_path / "synthetic_wind.csv"
    wind_df.to_csv(csv_path, index=False)

    fresh_output = tmp_path / "deeply" / "nested" / "out"
    main.run_single(csv_path, fresh_output, schema="wind", fmt="excel")

    assert list(fresh_output.glob("report_*.xlsx")) != []


def test_run_single_html_report_is_self_contained(wind_df, tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)

    csv_path = tmp_path / "synthetic_wind.csv"
    wind_df.to_csv(csv_path, index=False)

    main.run_single(csv_path, tmp_path / "output", schema="wind", fmt="html")

    reports = list((tmp_path / "output").glob("report_*.html"))
    assert len(reports) == 1
    html = reports[0].read_text(encoding="utf-8")
    assert 'src="data:image/png;base64,' in html
    assert '<h2 id="data-quality">Data Quality</h2>' in html


# ── Batch mode (Unit 7 done-when checklist) ──────────────────────────


@pytest.fixture
def batch_folder(wind_df, tmp_path):
    """Folder with two valid wind CSVs and one malformed CSV."""
    folder = tmp_path / "batch_in"
    folder.mkdir()
    wind_df.to_csv(folder / "site_a.csv", index=False)
    wind_df.to_csv(folder / "site_b.csv", index=False)
    (folder / "broken.csv").write_text("ColX,ColY\n1,2\n3,4\n")
    return folder


def test_run_batch_processes_all_valid_files(
    batch_folder, tmp_path, monkeypatch
):
    """Unit 7: every .csv processed; malformed one skipped with warning."""
    _isolate(tmp_path, monkeypatch)
    output_dir = tmp_path / "output"

    main.run_batch(batch_folder, output_dir, schema="wind", fmt="excel")

    report_path = next(output_dir.glob("report_*.xlsx"))
    wb = openpyxl.load_workbook(report_path)

    # Summary states how many source files were processed
    summary = wb["Summary"]
    summary_rows = {
        summary.cell(row=r, column=1).value: summary.cell(row=r, column=2).value
        for r in range(1, summary.max_row + 1)
    }
    assert summary_rows["Source Files Processed"] == 2

    # Consolidated Clean Data holds both sites' rows. _write_dataframe
    # emits the unnamed index as column 1 plus a blank row after the
    # header, so data starts at row 3 with source_file in column 2.
    ws = wb["Clean Data"]
    site_values = {
        ws.cell(row=r, column=2).value for r in range(3, ws.max_row + 1)
    }
    assert site_values == {"site_a.csv", "site_b.csv"}


def test_run_batch_report_contains_all_run_ids(
    batch_folder, tmp_path, monkeypatch
):
    """Unit 7 fix: every file's run_id appears in the Data Quality Log."""
    _isolate(tmp_path, monkeypatch)
    output_dir = tmp_path / "output"

    main.run_batch(batch_folder, output_dir, schema="wind", fmt="excel")

    # Two successful files → exactly two run_ids logged
    import csv
    with open(config.LOG_PATH, newline="", encoding="utf-8") as f:
        logged_ids = {r["run_id"] for r in csv.DictReader(f)}
    assert len(logged_ids) == 2

    report_path = next(output_dir.glob("report_*.xlsx"))
    wb = openpyxl.load_workbook(report_path)
    ws = wb["Data Quality Log"]
    ids_in_sheet = {
        ws.cell(row=r, column=1).value for r in range(2, ws.max_row + 1)
    }
    assert ids_in_sheet == logged_ids


# ── Registry-driven schemas ──────────────────────────────────────


@pytest.mark.parametrize("schema", ["wind", "solar", "hydro"])
def test_run_single_works_for_every_registry_schema(
    wind_df, solar_df, hydro_df, schema, tmp_path, monkeypatch
):
    """Each registry schema runs end-to-end with zero code changes."""
    _isolate(tmp_path, monkeypatch)

    dfs = {"wind": wind_df, "solar": solar_df, "hydro": hydro_df}
    csv_path = tmp_path / f"synthetic_{schema}.csv"
    dfs[schema].to_csv(csv_path, index=False)

    output_dir = tmp_path / "output"
    main.run_single(csv_path, output_dir, schema=schema, fmt="both")

    xlsx_reports = list(output_dir.glob("report_*.xlsx"))
    html_reports = list(output_dir.glob("report_*.html"))
    charts = list((output_dir / "charts").glob("*.png"))

    assert len(xlsx_reports) == 1
    assert len(html_reports) == 1
    assert len(charts) == 4

    # Narrative reflects the schema's own asset label
    wb = openpyxl.load_workbook(xlsx_reports[0])
    narrative_text = wb["Summary"]["A1"].value
    asset_label = config.SCHEMA_REGISTRY[schema]["asset_label"].lower()
    assert asset_label in narrative_text.lower()


def test_schema_choices_come_from_registry(capsys):
    """--schema help lists every registry key — proof of no hardcoded
    choices. A new registry entry would appear here automatically."""
    with pytest.raises(SystemExit):
        main.parse_args(["--file", "x.csv", "--help"])
    out = capsys.readouterr().out
    for schema_name in config.SCHEMA_REGISTRY:
        assert schema_name in out


def test_run_batch_fails_fast_on_invalid_dc_scale(batch_folder, tmp_path):
    """Invalid --dc-scale for wind fails before iterating batch CSVs."""
    with pytest.raises(SystemExit) as exc_info:
        main.run_batch(
            batch_folder, tmp_path / "output",
            schema="wind", fmt="excel", dc_scale=0.1,
        )
    assert "--dc-scale" in str(exc_info.value)


def test_load_print_shared_between_single_and_batch(
    wind_df, batch_folder, tmp_path, monkeypatch, capsys
):
    """One [LOAD] line definition serves both run modes."""
    _isolate(tmp_path, monkeypatch)

    csv_path = tmp_path / "synthetic_wind.csv"
    wind_df.to_csv(csv_path, index=False)

    main.run_single(csv_path, tmp_path / "out_single", schema="wind", fmt="excel")
    single_out = capsys.readouterr().out
    assert "[LOAD] 20 rows × 5 columns" in single_out

    main.run_batch(batch_folder, tmp_path / "out_batch", schema="wind", fmt="excel")
    batch_out = capsys.readouterr().out
    # Two valid files print [LOAD]; broken.csv fails validation before it
    assert batch_out.count("[LOAD]") == 2
    assert "[LOAD] 20 rows × 5 columns" in batch_out


def test_run_batch_anomaly_report_includes_source_file_and_lost_energy(
    wind_df, tmp_path, monkeypatch
):
    """Batch Anomaly Report includes Source File, Expected Power, and Lost Energy."""
    _isolate(tmp_path, monkeypatch)
    folder = tmp_path / "batch_anom"
    folder.mkdir()

    df_a = wind_df.copy()
    df_a.loc[10, config.COL_ACTIVE_POWER] = 0.0  # ws=7.0 curtailment on site_a
    df_a.to_csv(folder / "site_a.csv", index=False)
    wind_df.to_csv(folder / "site_b.csv", index=False)

    output_dir = tmp_path / "output"
    main.run_batch(folder, output_dir, schema="wind", fmt="both")

    wb = openpyxl.load_workbook(next(output_dir.glob("report_*.xlsx")))
    ws = wb["Anomaly Report"]
    headers = {
        ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)
    }
    assert "Source File" in headers
    assert "Expected Power (kW)" in headers
    assert "Estimated Lost Energy (kWh)" in headers

    html = next(output_dir.glob("report_*.html")).read_text(encoding="utf-8")
    assert "Anomalies Flagged" in html
    assert "Estimated Lost Energy" in html
    assert "Curtailment / Downtime" in html
