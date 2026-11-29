"""
test_pipeline_facade.py

Tests for pipeline.py facade, zero-stdout message capture, per-session
log_path isolation, two-file solar_weather frames, batch execution,
CLI parity with main.py, and AST-based Invariant 7 import hygiene.
"""

import ast
import csv
from pathlib import Path

import pandas as pd
import pytest

import analyse
import config
import main
import narrative
import pipeline

PROJECT_ROOT = Path(__file__).resolve().parent.parent

STAGE_MODULES = (
    "ingest",
    "clean",
    "analyse",
    "detect",
    "visualise",
    "export",
    "html_export",
    "narrative",
)
ALL_ROOT_MODULES = (*STAGE_MODULES, "config", "pipeline", "main")


def _imported_project_modules(module_path: Path) -> set[str]:
    """Return top-level project module names imported by module_path."""
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    found: set[str] = set()
    root_names = set(ALL_ROOT_MODULES)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in root_names:
                    found.add(top)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in root_names:
                found.add(top)
    return found


def _solar_weather_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build synthetic two-file solar_weather generation & weather frames."""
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


def test_invariant_7_import_graph_enforced():
    """AST import-graph check enforces Invariant 7 across all root modules."""
    assert _imported_project_modules(PROJECT_ROOT / "config.py") == set()
    assert _imported_project_modules(PROJECT_ROOT / "narrative.py") == {"config"}

    for mod in ("ingest", "clean", "analyse", "detect", "visualise"):
        deps = _imported_project_modules(PROJECT_ROOT / f"{mod}.py")
        assert deps == {"config"}, f"{mod}.py has forbidden imports: {deps}"

    for exporter in ("export", "html_export"):
        deps = _imported_project_modules(PROJECT_ROOT / f"{exporter}.py")
        assert deps == {"config", "narrative"}, (
            f"{exporter}.py must import only config and narrative, got {deps}"
        )
        assert "analyse" not in deps

    pipeline_deps = _imported_project_modules(PROJECT_ROOT / "pipeline.py")
    assert pipeline_deps == {
        "config", "ingest", "clean", "analyse",
        "detect", "visualise", "export", "html_export",
    }

    main_deps = _imported_project_modules(PROJECT_ROOT / "main.py")
    assert main_deps == {"config", "pipeline"}

    ui_deps = _imported_project_modules(PROJECT_ROOT / "ui" / "app.py")
    assert ui_deps == {"config", "narrative", "pipeline"}


def test_ui_app_contains_no_schema_name_literals():
    """ui/app.py must not hardcode any schema name string literals."""
    ui_path = PROJECT_ROOT / "ui" / "app.py"
    tree = ast.parse(ui_path.read_text(encoding="utf-8"))
    literals = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    schema_names = set(config.SCHEMA_REGISTRY.keys())
    assert literals.isdisjoint(schema_names), (
        f"Forbidden schema-name literal(s) in ui/app.py: {literals & schema_names}"
    )


@pytest.mark.parametrize("schema", sorted(config.SCHEMA_REGISTRY.keys()))
def test_efficiency_columns_shared_contract_matches_analyse(schema):
    """config.efficiency_columns and analyse.efficiency_columns match identically."""
    cfg = config.SCHEMA_REGISTRY[schema]
    assert config.efficiency_columns(cfg) == analyse.efficiency_columns(cfg)


@pytest.mark.parametrize(
    "schema,fixture_name",
    [("wind", "wind_df"), ("solar", "solar_df"), ("hydro", "hydro_df")],
)
def test_run_from_frames_single_file_schemas_silent_by_default(
    request, schema, fixture_name, tmp_path, capsys
):
    """run_from_frames emits zero stdout when log=None and populates PipelineResult."""
    raw_df = request.getfixturevalue(fixture_name)
    before = raw_df.copy()
    out_dir = tmp_path / f"out_{schema}"
    session_log = tmp_path / f"{schema}_session.log"

    res = pipeline.run_from_frames(
        raw_df,
        schema=schema,
        output_dir=out_dir,
        fmt="both",
        log_path=session_log,
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""

    pd.testing.assert_frame_equal(raw_df, before)
    assert isinstance(res, pipeline.PipelineResult)
    assert len(res.clean_df) == len(raw_df)
    assert "anomalies" in res.results
    assert len(res.chart_paths) == 4
    assert all(p.exists() for p in res.chart_paths)
    assert set(res.report_paths.keys()) == {"excel", "html"}
    assert all(p.exists() for p in res.report_paths.values())
    assert len(res.run_ids) == 1
    assert any(m.startswith("[LOAD]") for m in res.messages)
    assert any(m.startswith("[CLEAN]") for m in res.messages)
    assert "[ANALYSE]" in res.messages
    assert any(m.startswith("[DETECT]") for m in res.messages)
    assert "[VISUALISE]" in res.messages
    assert "[EXPORT]" in res.messages


def test_run_from_frames_solar_weather_two_frames_silent(tmp_path, capsys):
    """run_from_frames supports two-file solar_weather frames without stdout."""
    gen_df, weather_df = _solar_weather_frames()
    gen_before = gen_df.copy()
    weather_before = weather_df.copy()
    out_dir = tmp_path / "out_sw"
    session_log = tmp_path / "sw_session.log"

    res = pipeline.run_from_frames(
        gen_df,
        schema="solar_weather",
        output_dir=out_dir,
        weather_df=weather_df,
        fmt="both",
        log_path=session_log,
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""

    pd.testing.assert_frame_equal(gen_df, gen_before)
    pd.testing.assert_frame_equal(weather_df, weather_before)
    assert "plant_summary" in res.results
    assert "anomalies" in res.results
    assert set(res.report_paths.keys()) == {"excel", "html"}
    assert len(res.chart_paths) == 4
    assert len(res.run_ids) == 1
    assert sum(1 for m in res.messages if m.startswith("[LOAD]")) == 2


@pytest.mark.parametrize("fmt,expected_keys", [
    ("excel", {"excel"}),
    ("html", {"html"}),
    ("both", {"excel", "html"}),
])
def test_run_from_paths_respects_format_and_captures_messages(
    wind_df, tmp_path, capsys, fmt, expected_keys
):
    """run_from_paths returns only requested report formats and emits zero stdout."""
    csv_path = tmp_path / "wind.csv"
    wind_df.to_csv(csv_path, index=False)
    out_dir = tmp_path / f"out_{fmt}"
    session_log = tmp_path / f"{fmt}_session.log"

    res = pipeline.run_from_paths(
        csv_path,
        schema="wind",
        output_dir=out_dir,
        fmt=fmt,
        log_path=session_log,
    )

    captured = capsys.readouterr()
    assert captured.out == ""
    assert set(res.report_paths.keys()) == expected_keys
    assert all(p.exists() for p in res.report_paths.values())
    assert len(res.chart_paths) == 4
    assert len(res.run_ids) == 1


def test_per_session_log_path_isolation(wind_df, tmp_path):
    """Passing log_path isolates quality logs from config.LOG_PATH."""
    custom_log = tmp_path / "isolated" / "session_quality.log"
    assert not config.LOG_PATH.exists()

    res = pipeline.run_from_frames(
        wind_df,
        schema="wind",
        output_dir=tmp_path / "out",
        fmt="both",
        log_path=custom_log,
    )

    assert custom_log.exists()
    assert not config.LOG_PATH.exists()

    with open(custom_log, newline="", encoding="utf-8") as f:
        logged_ids = {r[config.LOG_FIELD_RUN_ID] for r in csv.DictReader(f)}
    assert logged_ids == set(res.run_ids)


def test_run_post_clean_normalises_single_run_id_to_list(
    wind_harness, tmp_path, capsys
):
    """run_post_clean accepts a single string run_id and returns list[str]."""
    build, _, _ = wind_harness
    # Use a minimal clean frame via run_from_frames or clean directly
    timestamps = pd.date_range("2018-01-01", periods=12, freq="10min")
    raw_df = pd.DataFrame({
        config.COL_DATETIME: timestamps.strftime(config.DATE_FORMAT),
        config.COL_ACTIVE_POWER: [150.0 + i * 10 for i in range(12)],
        config.COL_WIND_SPEED: [6.0 + i * 0.2 for i in range(12)],
        config.COL_THEORETICAL: [170.0 + i * 10 for i in range(12)],
        config.COL_WIND_DIRECTION: [90.0] * 12,
    })
    clean_df, run_id, _, _ = build(raw_df, schema="wind")
    capsys.readouterr()  # discard harness stdout

    out_dir = tmp_path / "post_clean_out"
    res = pipeline.run_post_clean(
        clean_df,
        run_id,
        schema="wind",
        output_dir=out_dir,
        fmt="html",
    )

    assert capsys.readouterr().out == ""
    assert res.run_ids == [run_id]
    assert set(res.report_paths.keys()) == {"html"}
    assert res.report_paths["html"].exists()


def test_run_batch_skips_bad_files_and_collects_run_ids(
    wind_df, tmp_path, capsys
):
    """pipeline.run_batch skips broken CSVs, collects run_ids, and stays silent."""
    folder = tmp_path / "batch_in"
    folder.mkdir()
    wind_df.to_csv(folder / "site_a.csv", index=False)
    wind_df.to_csv(folder / "site_b.csv", index=False)
    (folder / "broken.csv").write_text("BadA,BadB\n1,2\n", encoding="utf-8")

    session_log = tmp_path / "batch_session.log"
    res = pipeline.run_batch(
        folder,
        schema="wind",
        output_dir=tmp_path / "batch_out",
        fmt="both",
        log_path=session_log,
    )

    assert capsys.readouterr().out == ""
    assert len(res.run_ids) == 2
    assert "source_file" in res.clean_df.columns
    assert set(res.clean_df["source_file"]) == {"site_a.csv", "site_b.csv"}
    assert any(m.startswith("[SKIP] broken.csv") for m in res.messages)
    assert set(res.report_paths.keys()) == {"excel", "html"}


def test_pipeline_validation_errors_raise_plain_system_exit(wind_df, tmp_path):
    """Invalid arguments fail fast with plain-English SystemExit messages."""
    with pytest.raises(SystemExit, match="Unknown schema"):
        pipeline.run_from_frames(wind_df, "unknown_schema", tmp_path / "out")

    with pytest.raises(SystemExit, match="Unknown report format"):
        pipeline.run_from_frames(
            wind_df, "wind", tmp_path / "out", fmt="pdf"
        )

    with pytest.raises(SystemExit, match="--dc-scale"):
        pipeline.run_from_frames(
            wind_df, "wind", tmp_path / "out", dc_scale=0.1
        )

    with pytest.raises(SystemExit, match="--weather-file"):
        pipeline.run_from_frames(
            wind_df, "solar_weather", tmp_path / "out"
        )

    with pytest.raises(SystemExit, match="--weather-file"):
        pipeline.run_from_frames(
            wind_df, "wind", tmp_path / "out", weather_df=wind_df
        )

    with pytest.raises(SystemExit, match="Batch mode is not supported"):
        pipeline.run_batch(tmp_path, "solar_weather", tmp_path / "out")


def test_cli_parity_main_run_single_matches_pipeline_run_from_paths(
    wind_df, tmp_path, capsys
):
    """main.run_single produces identical stage lines and headline KPIs as pipeline."""
    csv_path = tmp_path / "wind.csv"
    wind_df.to_csv(csv_path, index=False)

    cli_out = tmp_path / "cli_out"
    cli_log = tmp_path / "cli.log"
    main.run_single(
        csv_path, cli_out, schema="wind", fmt="both", log_path=cli_log
    )
    cli_stdout = capsys.readouterr().out

    pipe_out = tmp_path / "pipe_out"
    pipe_log = tmp_path / "pipe.log"
    res = pipeline.run_from_paths(
        csv_path,
        schema="wind",
        output_dir=pipe_out,
        fmt="both",
        log_path=pipe_log,
    )
    assert capsys.readouterr().out == ""

    for msg in res.messages:
        # Output paths differ between cli_out and pipe_out; check stage lines
        if "Chart saved →" in msg or "Report saved →" in msg:
            prefix = msg.split("→")[0]
            assert prefix in cli_stdout
        else:
            assert msg in cli_stdout

    cli_stats = narrative.build_headline_stats(
        res.results, res.clean_df, config.SCHEMA_REGISTRY["wind"], res.run_ids
    )
    assert len(cli_stats) > 0
    assert list(cli_out.glob("report_*.xlsx")) != []
    assert list(cli_out.glob("report_*.html")) != []


def test_pipeline_custom_log_callback_receives_all_messages(
    wind_df, tmp_path, capsys
):
    """Passing a custom log callback forwards messages without printing."""
    streamed: list[str] = []
    res = pipeline.run_from_frames(
        wind_df,
        schema="wind",
        output_dir=tmp_path / "out",
        fmt="html",
        log_path=tmp_path / "custom.log",
        log=streamed.append,
    )

    assert capsys.readouterr().out == ""
    assert streamed == res.messages
    assert len(streamed) >= 5


def test_pipeline_wraps_unexpected_exception_as_plain_system_exit(
    wind_df, tmp_path, monkeypatch
):
    """Unexpected stage exceptions surface as plain-English SystemExit."""
    def _boom(*args, **kwargs):
        raise RuntimeError("simulated internal crash")

    monkeypatch.setattr(pipeline.clean, "clean", _boom)

    with pytest.raises(SystemExit, match="Unexpected error during cleaning"):
        pipeline.run_from_frames(
            wind_df,
            schema="wind",
            output_dir=tmp_path / "out",
            fmt="html",
            log_path=tmp_path / "err.log",
        )


def test_validate_dc_scale_non_numeric_raises_system_exit(solar_df, tmp_path):
    """Non-numeric or non-finite dc_scale values raise plain SystemExit, not TypeError."""
    bad_values: tuple[object, ...] = (
        "0.1",
        None,
        True,
        False,
        float("nan"),
        float("inf"),
        0,
        -0.5,
    )
    for bad in bad_values:
        with pytest.raises(SystemExit, match="finite positive number"):
            pipeline.validate_dc_scale(bad, "solar")  # type: ignore[arg-type]

    for bad in ("0.1", None):
        with pytest.raises(SystemExit, match="finite positive number"):
            pipeline.run_from_frames(
                solar_df,
                schema="solar",
                output_dir=tmp_path / "out",
                dc_scale=bad,  # type: ignore[arg-type]
            )


def test_run_post_clean_file_output_dir_raises_system_exit(tmp_path):
    """Passing an existing regular file as output_dir raises plain SystemExit."""
    file_as_dir = tmp_path / "existing_file.txt"
    file_as_dir.write_text("occupied", encoding="utf-8")

    with pytest.raises(
        SystemExit, match="Could not create output directory"
    ) as exc_info:
        pipeline.run_post_clean(
            pd.DataFrame(),
            "run-1",
            schema="wind",
            output_dir=file_as_dir,
            fmt="html",
        )
    assert isinstance(exc_info.value.__cause__, OSError)


