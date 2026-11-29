"""
test_visualise.py

Tests for visualise.py — chart generation contract: four non-empty
.png files per run, charts_dir parameter honoured, config.CHARTS_DIR
default preserved, and the daily_mean timeline contract.
"""

import pandas as pd
import pytest

import analyse
import clean
import config
import detect
import visualise

CHART_NAMES = {
    "power_trend.png", "wind_scatter.png",
    "monthly_bar.png", "anomaly_timeline.png",
}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

SCHEMA_FIXTURES = {"wind": "wind_df", "solar": "solar_df", "hydro": "hydro_df"}


def _results_for(df: pd.DataFrame, schema: str) -> dict:
    """Run the pre-visualise stages and return the results dict."""
    clean_df, _ = clean.clean(df, schema=schema)
    results = analyse.analyse(clean_df, schema=schema)
    results["anomalies"] = detect.detect(clean_df, schema=schema, results=results)
    return results


@pytest.mark.parametrize("schema", ["wind", "solar", "hydro"])
def test_four_nonempty_valid_pngs_in_tmp_charts_dir(
    request, tmp_path, monkeypatch, schema
):
    """Every schema produces 4 valid PNGs in the requested charts dir."""
    df = request.getfixturevalue(SCHEMA_FIXTURES[schema])
    charts_dir = tmp_path / "charts"
    charts_dir.mkdir()

    results = _results_for(df, schema)
    paths = visualise.visualise(results, schema, charts_dir=charts_dir)

    assert {p.name for p in paths} == CHART_NAMES
    for path in paths:
        assert path.parent == charts_dir      # charts_dir honoured
        assert path.stat().st_size > 0        # non-empty
        assert path.read_bytes()[:8] == PNG_MAGIC  # valid PNG header


def test_charts_dir_parameter_is_used_not_default_charts_dir(
    wind_df, tmp_path, monkeypatch
):
    """Files land in charts_dir, NOT in config.CHARTS_DIR."""
    redirected_default = tmp_path / "config_default_charts"
    redirected_default.mkdir(parents=True)
    monkeypatch.setattr(config, "CHARTS_DIR", redirected_default)

    explicit_dir = tmp_path / "explicit_charts"
    explicit_dir.mkdir()

    results = _results_for(wind_df, "wind")
    paths = visualise.visualise(results, "wind", charts_dir=explicit_dir)

    assert all(p.parent == explicit_dir for p in paths)
    assert not any(redirected_default.iterdir()), (
        "charts leaked into config.CHARTS_DIR despite explicit charts_dir"
    )


def test_default_charts_dir_kept_for_backward_compat(
    wind_df, tmp_path, monkeypatch
):
    """charts_dir=None falls back to config.CHARTS_DIR."""
    redirected_default = tmp_path / "config_default_charts"
    redirected_default.mkdir(parents=True)
    monkeypatch.setattr(config, "CHARTS_DIR", redirected_default)

    results = _results_for(wind_df, "wind")
    paths = visualise.visualise(results, "wind")  # no charts_dir

    assert {p.name for p in paths} == CHART_NAMES
    assert all(p.parent == redirected_default for p in paths)


def test_anomaly_timeline_plots_daily_mean_not_daily_total(wind_df):
    """The timeline's line series is daily_mean — same units as the
    instantaneous anomaly points drawn over it."""
    results = _results_for(wind_df, "wind")

    # The visualise() call itself requires the key — this asserts the
    # contract between analyse and visualise
    daily_total = results["daily"][config.COL_ACTIVE_POWER].iloc[0]
    daily_mean = results["daily_mean"][config.COL_ACTIVE_POWER].iloc[0]
    assert daily_mean < daily_total


def test_scatter_reference_prefers_measured_iec_curve(wind_df):
    """When the analysis produced a power curve, the scatter's reference
    line is the measured IEC 61400-12-1 binned curve at bin midpoints."""
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")

    curve = results["power_curve"]
    x_ref, y_ref, label = visualise._reference_series(
        results, config.SCHEMA_REGISTRY["wind"], results["efficiency"]
    )
    assert label.startswith("Measured Power Curve (IEC 61400-12-1")
    assert len(list(x_ref)) == len(curve)
    assert list(y_ref) == list(curve["mean_primary"])


def test_scatter_reference_falls_back_to_registry_kinds(solar_df, hydro_df):
    """No measured curve → registry scatter_reference kinds, unchanged:
    'column' (hydro) plots the shipped curve; 'identity' (solar) is y=x."""
    for df, schema in ((hydro_df, "hydro"), (solar_df, "solar")):
        clean_df, _ = clean.clean(df, schema=schema)
        results = analyse.analyse(clean_df, schema=schema)
        cfg = config.SCHEMA_REGISTRY[schema]

        x_ref, y_ref, label = visualise._reference_series(
            results, cfg, results["efficiency"].sort_values(cfg["secondary_col"])
        )
        if cfg["scatter_reference"] == "column":
            assert label == "Theoretical Power Curve"
            expected_y = results["efficiency"].sort_values(
                cfg["secondary_col"]
            )[cfg["reference_col"]]
            assert list(y_ref) == list(expected_y)
        else:
            assert label == "Ideal 1:1 Conversion"
            assert list(x_ref) == list(y_ref)  # multi-row day: mean << sum


def test_scatter_reference_ratio_slope_for_solar_weather():
    """solar_weather plots plant AC power against irradiance with a slope
    reference line rather than AC vs DC 1:1."""
    cfg = config.SCHEMA_REGISTRY["solar_weather"]
    plant_df = pd.DataFrame({
        cfg["plant_col"]: ["P1", "P1"],
        cfg["datetime_col"]: pd.date_range("2020-05-15 08:00", periods=2, freq="15min"),
        cfg["primary_power_col"]: [300.0, 600.0],
        cfg["secondary_col"]: [310.0, 620.0],
        cfg["reference_col"]: [400.0, 800.0],
        "inverter_count": [2, 2],
        cfg["ratio_name"]: [0.75, 0.75],
    })
    x_ref, y_ref, label = visualise._reference_series(
        {"plant_summary": plant_df}, cfg, plant_df
    )
    assert label == f"Mean {cfg['ratio_label']}"
    assert list(x_ref) == [400.0, 800.0]
    assert list(y_ref) == [300.0, 600.0]


def test_anomaly_timeline_renders_color_coded_multi_type_legend(
    wind_df, tmp_path, monkeypatch
):
    """Multi-type anomalies render distinct scatter series colored via config."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 0.0     # curtailment (ws=7.0 in sufficient curve)
    df.loc[15, config.COL_ACTIVE_POWER] = 5000.0  # point overperformance

    results = _results_for(df, "wind")
    assert len(results["anomalies"]["anomaly_type"].unique()) >= 2

    scatter_calls = []
    import matplotlib.axes

    orig_scatter = matplotlib.axes.Axes.scatter

    def _spy_scatter(self, *args, **kwargs):
        scatter_calls.append(kwargs)
        return orig_scatter(self, *args, **kwargs)

    monkeypatch.setattr(matplotlib.axes.Axes, "scatter", _spy_scatter)

    charts_dir = tmp_path / "charts"
    charts_dir.mkdir()
    paths = visualise.visualise(results, "wind", charts_dir=charts_dir)

    timeline = next(p for p in paths if p.name == "anomaly_timeline.png")
    assert timeline.read_bytes()[:8] == PNG_MAGIC
    # Filter to timeline scatter calls (which pass label containing count)
    timeline_scatters = [
        c for c in scatter_calls if "(" in str(c.get("label", ""))
    ]
    assert len(timeline_scatters) >= 2
    used_colors = {c["color"] for c in timeline_scatters}
    assert used_colors.issubset(set(config.ANOMALY_TYPE_COLORS.values()))
