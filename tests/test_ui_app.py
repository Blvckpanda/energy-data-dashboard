"""
test_ui_app.py

End-to-end Streamlit AppTest suite for ui/app.py. Covers registry-driven
sidebar controls, local demo availability/execution, plain-English error
handling, KPI/narrative/tab/chart/download parity across every registered
schema, repository isolation, and AST architecture invariants.
"""

import ast
from pathlib import Path

import pandas as pd
import pytest

import config
import narrative
import pipeline

pytest.importorskip("streamlit")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_PATH = PROJECT_ROOT / "ui" / "app.py"


def _new_app(timeout: float = 30.0):
    """Instantiate an AppTest runner for ui/app.py."""
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(str(APP_PATH), default_timeout=timeout)


def _solar_weather_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build synthetic two-file solar_weather generation and weather DataFrames."""
    times = pd.date_range("2020-05-15 06:00", periods=6, freq="15min")
    gen_rows: list[dict] = []
    weather_rows: list[dict] = []
    for idx, ts in enumerate(times):
        ts_str = ts.strftime(config.SOLAR_DATE_FORMAT)
        weather_rows.append({
            config.COL_SOLAR_DATETIME: ts_str,
            config.COL_PLANT_ID: "4136001",
            config.COL_SOURCE_KEY: "SENSOR1",
            config.COL_IRRADIATION: 0.6 + idx * 0.05,
            config.COL_AMBIENT_TEMPERATURE: 25.0 + idx,
            config.COL_MODULE_TEMPERATURE: 35.0 + idx,
        })
        for inv, base in (("INV001", 100.0), ("INV002", 110.0)):
            ac = base + idx * 5.0
            gen_rows.append({
                config.COL_SOLAR_DATETIME: ts_str,
                config.COL_PLANT_ID: "4136001",
                config.COL_SOURCE_KEY: inv,
                config.COL_DC_POWER: ac * 1.1,
                config.COL_AC_POWER: ac,
                config.COL_DAILY_YIELD: ac * 10.0,
                config.COL_TOTAL_YIELD: ac * 100.0,
            })
    return pd.DataFrame(gen_rows), pd.DataFrame(weather_rows)


def test_ui_initial_render_and_registry_schema_list():
    """Initial UI render populates schema options from config.SCHEMA_REGISTRY."""
    at = _new_app().run()
    assert not at.exception
    assert not at.error
    expected_options = [
        f"{cfg['asset_label']} ({key})"
        for key, cfg in config.SCHEMA_REGISTRY.items()
    ]
    assert at.sidebar.selectbox[0].options == expected_options
    assert at.sidebar.radio[0].options == ["both", "excel", "html"]


def test_ui_conditional_sidebar_controls_from_registry():
    """Sidebar weather uploader and DC scale derive strictly from registry keys."""
    at = _new_app().run()

    for schema, cfg in config.SCHEMA_REGISTRY.items():
        at.sidebar.selectbox[0].select(schema).run()
        assert not at.exception
        assert at.sidebar.selectbox[0].value == schema

        expected_uploaders = 2 if "weather_required_columns" in cfg else 1
        assert len(at.sidebar.file_uploader) == expected_uploaders

        expected_number_inputs = 1 if "dc_power_col" in cfg else 0
        assert len(at.sidebar.number_input) == expected_number_inputs


def test_ui_local_demo_disabled_when_missing_and_runs_when_present(
    wind_df, tmp_path, monkeypatch
):
    """Local demo checkbox disables cleanly when absent and runs when present."""
    empty_data = tmp_path / "empty_data"
    empty_data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", empty_data)

    at_missing = _new_app().run()
    assert not at_missing.exception
    assert at_missing.sidebar.checkbox[0].disabled is True

    demo_dir = tmp_path / "demo_data"
    demo_dir.mkdir()
    wind_df.to_csv(demo_dir / "turbine.csv", index=False)
    monkeypatch.setattr(config, "DATA_DIR", demo_dir)

    at = _new_app().run()
    assert at.sidebar.checkbox[0].disabled is False
    at.sidebar.checkbox[0].check().run()
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert not at.error
    assert len(at.metric) >= 10
    assert not config.LOG_PATH.exists()


def test_ui_invalid_csv_shows_plain_error_without_traceback():
    """Invalid CSV upload surfaces a plain-English st.error and zero exceptions."""
    at = _new_app().run()
    at.sidebar.file_uploader[0].set_value(
        ("invalid.csv", b"BadA,BadB\n1,2\n", "text/csv")
    )
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert len(at.error) == 1
    assert "Schema validation failed" in at.error[0].value
    assert "Missing columns" in at.error[0].value
    assert "Traceback" not in at.error[0].value


def test_ui_missing_upload_shows_plain_error():
    """Clicking Run with no file and demo unchecked shows a plain st.error."""
    at = _new_app().run()
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert len(at.error) == 1
    assert "Please upload a primary SCADA CSV" in at.error[0].value


@pytest.mark.parametrize("schema", list(config.SCHEMA_REGISTRY.keys()))
def test_ui_end_to_end_synthetic_parity_all_schemas(
    request, tmp_path, monkeypatch, schema
):
    """Synthetic runs across all schemas match pipeline/narrative and isolate logs."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "no_demo")
    cfg = config.SCHEMA_REGISTRY[schema]

    if "weather_required_columns" in cfg:
        raw_df, weather_df = _solar_weather_frames()
    elif schema == "wind":
        raw_df = request.getfixturevalue("wind_df")
        weather_df = None
    elif schema == "solar":
        raw_df = request.getfixturevalue("solar_df")
        weather_df = None
    else:
        raw_df = request.getfixturevalue("hydro_df")
        weather_df = None

    expected_res = pipeline.run_from_frames(
        raw_df,
        schema=schema,
        output_dir=tmp_path / f"ref_{schema}",
        weather_df=weather_df,
        fmt="both",
        log_path=tmp_path / f"ref_{schema}.log",
    )
    expected_stats = narrative.build_headline_stats(
        expected_res.results, expected_res.clean_df, cfg, expected_res.run_ids
    )
    expected_narrative = narrative.build_narrative(
        expected_res.results, expected_res.clean_df, schema
    )

    at = _new_app().run()
    at.sidebar.selectbox[0].select(schema).run()

    primary_bytes = raw_df.to_csv(index=False).encode("utf-8")
    at.sidebar.file_uploader[0].set_value(
        (f"{schema}.csv", primary_bytes, "text/csv")
    )
    if weather_df is not None:
        weather_bytes = weather_df.to_csv(index=False).encode("utf-8")
        at.sidebar.file_uploader[1].set_value(
            (f"{schema}_weather.csv", weather_bytes, "text/csv")
        )

    at.sidebar.button[0].click().run()

    assert not at.exception
    assert not at.error

    metric_map = {m.label: m.value for m in at.metric}
    for label, value in expected_stats:
        assert label in metric_map
        assert metric_map[label] == narrative.format_kpi_value(label, value, cfg)

    assert any(expected_narrative in box.value for box in at.info)
    assert len(at.download_button) == 2

    tab_labels = [t.label for t in at.tabs]
    assert "Overview" in tab_labels
    assert "Anomalies" in tab_labels
    assert "Data Quality" in tab_labels
    assert "Charts" in tab_labels

    has_pc = "power_curve" in expected_res.results
    has_ps = "plant_summary" in expected_res.results
    assert (config.POWER_CURVE_SHEET_NAME in tab_labels) is has_pc
    assert (config.PLANT_SUMMARY_SHEET_NAME in tab_labels) is has_ps

    charts_tab = at.tabs[-1]
    assert len(charts_tab.image) == 4
    assert not config.LOG_PATH.exists()


def test_ui_anomalies_and_quality_tabs_render_with_issues(
    wind_df_with_issues, tmp_path, monkeypatch
):
    """Anomalies fault breakdown and isolated data quality checks render cleanly."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "no_demo")
    df = wind_df_with_issues.copy()
    # Inject a high-wind zero-power curtailment interval so anomalies trigger
    df.loc[len(df) - 1, config.COL_WIND_SPEED] = 9.0
    df.loc[len(df) - 1, config.COL_ACTIVE_POWER] = 0.0
    df.loc[len(df) - 1, config.COL_THEORETICAL] = 2000.0

    at = _new_app().run()
    at.sidebar.file_uploader[0].set_value(
        ("issues.csv", df.to_csv(index=False).encode("utf-8"), "text/csv")
    )
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert not at.error

    anomalies_tab = next(t for t in at.tabs if t.label == "Anomalies")
    assert len(anomalies_tab.dataframe) == 2
    assert "Fault Type" in anomalies_tab.dataframe[0].value.columns

    dq_tab = next(t for t in at.tabs if t.label == "Data Quality")
    assert len(dq_tab.dataframe) == 1
    assert "Cleaning Check" in dq_tab.dataframe[0].value.columns
    assert not config.LOG_PATH.exists()


def test_ui_app_no_schema_literals_and_no_stage_imports():
    """ui/app.py has zero schema-name string literals and zero stage imports."""
    tree = ast.parse(APP_PATH.read_text(encoding="utf-8"))

    string_literals = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    schema_names = set(config.SCHEMA_REGISTRY.keys())
    assert string_literals.isdisjoint(schema_names)

    forbidden_modules = {
        "ingest",
        "clean",
        "analyse",
        "detect",
        "visualise",
        "export",
        "html_export",
        "main",
    }
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    assert imported.isdisjoint(forbidden_modules)


def test_ui_dc_scale_and_single_html_format(solar_df, tmp_path, monkeypatch):
    """DC scale input and html-only output format flow cleanly through the UI."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "no_demo")
    scaled_df = solar_df.copy()
    scaled_df[config.COL_DC_POWER] = scaled_df[config.COL_DC_POWER] * 10.0

    at = _new_app().run()
    at.sidebar.selectbox[0].select("solar").run()
    at.sidebar.number_input[0].set_value(0.1).run()
    at.sidebar.radio[0].set_value("html").run()
    at.sidebar.file_uploader[0].set_value(
        ("solar_scaled.csv", scaled_df.to_csv(index=False).encode("utf-8"), "text/csv")
    )
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert not at.error
    assert len(at.download_button) == 1
    assert "HTML" in at.download_button[0].label
    assert not config.LOG_PATH.exists()


def test_ui_plant_summary_daily_rollup_above_threshold(tmp_path, monkeypatch):
    """Plant Summary switches to daily roll-up above HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "no_demo")
    periods = config.HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS + 5
    times = pd.date_range("2020-05-15 06:00", periods=periods, freq="15min")
    gen_rows: list[dict] = []
    weather_rows: list[dict] = []
    for ts in times:
        ts_str = ts.strftime(config.SOLAR_DATE_FORMAT)
        weather_rows.append({
            config.COL_SOLAR_DATETIME: ts_str,
            config.COL_PLANT_ID: "4136001",
            config.COL_SOURCE_KEY: "SENSOR1",
            config.COL_IRRADIATION: 0.7,
            config.COL_AMBIENT_TEMPERATURE: 25.0,
            config.COL_MODULE_TEMPERATURE: 35.0,
        })
        for inv in ("INV001", "INV002"):
            gen_rows.append({
                config.COL_SOLAR_DATETIME: ts_str,
                config.COL_PLANT_ID: "4136001",
                config.COL_SOURCE_KEY: inv,
                config.COL_DC_POWER: 120.0,
                config.COL_AC_POWER: 110.0,
                config.COL_DAILY_YIELD: 1000.0,
                config.COL_TOTAL_YIELD: 50000.0,
            })

    gen_df = pd.DataFrame(gen_rows)
    weather_df = pd.DataFrame(weather_rows)

    at = _new_app().run()
    at.sidebar.selectbox[0].select("solar_weather").run()
    at.sidebar.file_uploader[0].set_value(
        ("gen.csv", gen_df.to_csv(index=False).encode("utf-8"), "text/csv")
    )
    at.sidebar.file_uploader[1].set_value(
        ("weather.csv", weather_df.to_csv(index=False).encode("utf-8"), "text/csv")
    )
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert not at.error
    ps_tab = next(
        t for t in at.tabs if t.label == config.PLANT_SUMMARY_SHEET_NAME
    )
    assert len(ps_tab.dataframe) == 1
    assert config.DAILY_ENERGY_LABEL in ps_tab.dataframe[0].value.columns
    assert not config.LOG_PATH.exists()


def test_ui_local_demo_disabled_for_non_demo_schema_even_when_file_exists(
    wind_df, tmp_path, monkeypatch
):
    """Use local demo data stays disabled when solar is selected even if turbine.csv exists."""
    demo_dir = tmp_path / "demo_data"
    demo_dir.mkdir()
    wind_df.to_csv(demo_dir / config.DEMO_DATA_FILENAME, index=False)
    monkeypatch.setattr(config, "DATA_DIR", demo_dir)

    at = _new_app().run()
    assert at.sidebar.checkbox[0].disabled is False

    at.sidebar.selectbox[0].select("solar").run()
    assert not at.exception
    assert at.sidebar.checkbox[0].disabled is True


@pytest.mark.parametrize(
    "filename,payload",
    [
        ("empty.csv", b""),
        ("bad_utf8.csv", b"\xff\xfe\x00\x80"),
    ],
)
def test_ui_malformed_csv_upload_shows_plain_error_without_traceback(
    tmp_path, monkeypatch, filename, payload
):
    """Empty or undecodable CSV bytes surface a plain-English st.error."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "no_demo")
    at = _new_app().run()
    at.sidebar.file_uploader[0].set_value((filename, payload, "text/csv"))
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert len(at.error) == 1
    assert "Could not read uploaded CSV file" in at.error[0].value
    assert "Traceback" not in at.error[0].value


def test_ui_app_is_importable_without_executing_main(monkeypatch):
    """Importing ui.app must not invoke main() at module level (Invariant 3)."""
    import importlib
    import sys

    called = False

    def _fake_set_page_config(*args, **kwargs):
        nonlocal called
        called = True

    import streamlit as st

    monkeypatch.setattr(st, "set_page_config", _fake_set_page_config)
    sys.modules.pop("ui.app", None)
    import ui.app  # noqa: F401

    importlib.reload(ui.app)
    assert called is False
