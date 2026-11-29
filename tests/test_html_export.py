"""
test_html_export.py

Tests for html_export.py — self-containment, run_ids quality note,
and Invariant 6 (same-day files never overwrite each other).
"""

import pytest

import config
import html_export


@pytest.fixture
def built(wind_df, wind_harness):
    """Run the pre-export stages once and share the outputs."""
    build, output_dir, charts_dir = wind_harness
    clean_df, run_id, results, chart_paths = build(wind_df)
    return clean_df, run_id, results, chart_paths, output_dir


def test_html_is_self_contained(built):
    """All images base64-embedded, no external sources, valid document."""
    clean_df, run_id, results, chart_paths, output_dir = built
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")

    assert html.lstrip().startswith("<!DOCTYPE html>")
    assert html.count('src="data:image/png;base64,') == 4
    assert 'src="http' not in html
    assert 'src="/' not in html
    assert '<h2 id="data-quality">Data Quality</h2>' in html


def test_hero_nav_and_kpi_cards(built):
    """Front-end: gradient hero, sticky pure-CSS nav, and one KPI card
    per headline statistic (same shared builder as the Excel Summary)."""
    import re

    import narrative

    clean_df, run_id, results, chart_paths, output_dir = built
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")

    cfg = config.SCHEMA_REGISTRY["wind"]
    assert '<header class="hero">' in html
    assert f"<h1>{cfg['asset_label']} Operations Report</h1>" in html
    assert '<nav class="section-nav">' in html
    assert "position: sticky" in html
    assert 'href="#charts"' in html
    assert "page-break-inside: avoid" in html

    expected = narrative.build_headline_stats(
        results, clean_df, cfg, [run_id]
    )
    assert html.count('<div class="kpi">') == len(expected)
    kpi_values = re.findall(r'<div class="kpi-value">([^<]+)</div>', html)
    assert len(kpi_values) == len(expected)


def test_quality_note_reflects_this_runs_cleaning(
    wind_df_with_issues, wind_harness,
):
    """Rows-affected counts come from the current run's log entries."""
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(wind_df_with_issues)
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")

    # This run's cleaning log: 1 duplicate dropped, 1 value median-filled.
    # Non-critical nulls were filled (not dropped) in this run, so
    # 'dropped' can only refer to the duplicate row.
    assert "duplicate rows" in html
    assert "1 rows dropped" in html
    assert "values filled with column median" in html


def test_quality_note_without_run_id_is_graceful(built):
    """No run_id → report still builds with a graceful note."""
    clean_df, _, results, chart_paths, output_dir = built
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir,
    )
    html = path.read_text(encoding="utf-8")
    assert "No data quality log entries are attached" in html


def test_quality_note_accepts_list_of_run_ids(
    wind_df_with_issues, wind_harness
):
    """Batch mode: entries from every listed run_id are summed in the note."""
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(wind_df_with_issues)
    _, other_run_id, _, _ = build(wind_df_with_issues)

    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir,
        [run_id, other_run_id],
    )
    html = path.read_text(encoding="utf-8")
    assert '<h2 id="data-quality">Data Quality</h2>' in html
    # Each run drops 1 duplicate row → combined batch note reports 2 rows
    assert "2 rows dropped" in html


def test_html_escapes_untrusted_csv_strings(solar_df, wind_harness):
    """Data-derived strings like inverter IDs are HTML-escaped, never raw."""
    df = solar_df.copy()
    df[config.COL_SOURCE_KEY] = "<script>alert(1)</script>"
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(df, schema="solar")
    path = html_export.export_html(
        clean_df, results, chart_paths, "solar", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_html_plant_summary_rolls_up_daily_when_large(
    solar_df, wind_harness, monkeypatch
):
    """Multi-day solar_weather reports show a daily roll-up instead of
    thousands of raw 15-minute table rows."""
    import pandas as pd

    cfg = config.SCHEMA_REGISTRY["solar_weather"]
    times = pd.date_range("2020-05-15 06:00", periods=12, freq="15min")
    plant_df = pd.DataFrame({
        cfg["plant_col"]: ["4135001"] * len(times),
        cfg["datetime_col"]: times,
        cfg["primary_power_col"]: [500.0] * len(times),
        cfg["secondary_col"]: [520.0] * len(times),
        cfg["reference_col"]: [600.0] * len(times),
        "inverter_count": [22] * len(times),
        cfg["ratio_name"]: [500.0 / 600.0] * len(times),
    })
    monkeypatch.setattr(config, "HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS", 5)

    snippet = html_export._render_plant_summary(plant_df, cfg)
    assert "Showing daily roll-up" in snippet
    assert snippet.count("<tr>") == 2  # 1 header row + 1 plant-day row


def test_html_stats_match_excel_stats(built):
    """The HTML table carries the same labels as the Excel Summary's
    shared builder — the two report formats cannot drift apart."""
    import re

    import narrative

    clean_df, run_id, results, chart_paths, output_dir = built
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")

    # Scope to the Headline Statistics KPI band: later sections (the
    # power-curve table, when present) also contain cell markup
    stats_section = html.split(
        '<h2 id="headline-statistics">Headline Statistics</h2>', 1
    )[1]
    stats_section = stats_section.split("<h2", 1)[0]
    html_labels = set(
        re.findall(r'<div class="kpi-label">([^<]+)</div>', stats_section)
    )
    expected_labels = {
        label for label, _ in narrative.build_headline_stats(
            results, clean_df, config.SCHEMA_REGISTRY["wind"], [run_id]
        )
    }
    assert html_labels == expected_labels


def test_same_day_rerun_gets_counter_suffix(built):
    """Invariant 6: the second report today must not overwrite the first."""
    clean_df, run_id, results, chart_paths, output_dir = built
    first = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    second = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    assert first != second
    assert first.exists() and second.exists()
    assert second.stem.endswith("_1")


def test_charts_dir_parameter_writes_isolated_charts(solar_df, wind_harness):
    """visualise() honours charts_dir and writes all four PNGs there."""
    build, output_dir, charts_dir = wind_harness
    _, _, results, chart_paths = build(solar_df, schema="solar")
    expected = {"power_trend.png", "wind_scatter.png",
                "monthly_bar.png", "anomaly_timeline.png"}
    assert {p.name for p in chart_paths} == expected
    assert all(p.parent == charts_dir for p in chart_paths)
    assert all(p.stat().st_size > 0 for p in chart_paths)


def test_html_contains_power_curve_section(built):
    """Wind: the IEC 61400-12-1 table is present with the shared
    headers and the measured bins; sufficiency renders as Yes/No."""
    import narrative

    clean_df, run_id, results, chart_paths, output_dir = built
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")

    cfg = config.SCHEMA_REGISTRY["wind"]
    assert (
        f'<h2 id="power-curve">{config.POWER_CURVE_SHEET_NAME}</h2>'
        in html
    )
    assert narrative.power_curve_bin_header(cfg) in html
    assert "Data Sufficient" in html
    assert "<td>Yes</td>" in html or "<td>No</td>" in html


def test_html_no_power_curve_section_for_solar(solar_df, wind_harness):
    """Solar has no registry opt-in → no curve section between Data
    Quality and Charts."""
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(solar_df, schema="solar")
    path = html_export.export_html(
        clean_df, results, chart_paths, "solar", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")
    assert config.POWER_CURVE_SHEET_NAME not in html
    assert 'href="#power-curve"' not in html
    assert '<h2 id="data-quality">Data Quality</h2>' in html


def test_html_anomaly_summary_renders_fault_table_and_escapes(
    wind_df, wind_harness
):
    """Anomaly Summary renders a structured fault-breakdown table and escapes values."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 0.0     # curtailment at ws=7.0
    df.loc[15, config.COL_ACTIVE_POWER] = 5000.0  # point overperformance
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(df, schema="wind")
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")

    anomaly_section = html.split('<h2 id="anomaly-summary">Anomaly Summary</h2>', 1)[1]
    anomaly_section = anomaly_section.split("<h2", 1)[0]
    assert "<table>" in anomaly_section
    for col in (
        "Fault Type",
        "Intervals Flagged",
        "Share (%)",
        "Mean Deviation (kW)",
        "Estimated Lost Energy (kWh)",
    ):
        assert f"<th>{col}</th>" in anomaly_section
    assert "<th>Total</th>" in anomaly_section
    assert "Curtailment / Downtime" in anomaly_section
    assert "Point Overperformance" in anomaly_section

    # Escaping check for untrusted anomaly_type values
    bad_anomalies = results["anomalies"].copy()
    bad_anomalies.loc[bad_anomalies.index[0], "anomaly_type"] = "<img src=x onerror=alert(1)>"
    escaped_html = html_export._render_anomaly_summary({"anomalies": bad_anomalies})
    assert "<img" not in escaped_html.lower()
    assert "&lt;Img" in escaped_html


def test_html_kpi_cards_format_large_floats_without_scientific_notation(
    wind_df, wind_harness
):
    """Large float KPI values render with thousands commas, never 1.2e+06."""
    build, output_dir, _ = wind_harness
    clean_df, run_id, results, chart_paths = build(wind_df, schema="wind")
    results["stats"].loc["max", config.COL_ACTIVE_POWER] = 1_234_567.89
    path = html_export.export_html(
        clean_df, results, chart_paths, "wind", output_dir, run_id,
    )
    html = path.read_text(encoding="utf-8")
    assert "1,234,567.89" in html
    assert "e+06" not in html
