"""
test_analyse.py

Tests for analyse.py — stats, efficiency, resampling, distribution,
and the daily_mean result used by the anomaly timeline chart.
"""

import pandas as pd
import pytest

import analyse
import clean
import config


def test_efficiency_excludes_zero_theoretical(wind_df):
    df = wind_df.copy()
    df.loc[0, config.COL_THEORETICAL] = 0
    clean_df, _ = clean.clean(df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")
    assert (results["efficiency"][config.COL_THEORETICAL] > 0).all()


def test_monthly_has_datetime_index(wind_df):
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")
    assert results["monthly"].index.dtype.kind == "M"


def test_daily_mean_has_datetime_index(wind_df):
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")
    assert results["daily_mean"].index.dtype.kind == "M"


def test_daily_mean_values_are_daily_means(wind_df):
    """daily_mean equals the mean of raw rows per day — not their sum."""
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")

    daily_mean = results["daily_mean"][config.COL_ACTIVE_POWER]
    expected = clean_df.set_index(config.COL_DATETIME)[
        config.COL_ACTIVE_POWER
    ].resample("D").mean()

    assert list(daily_mean.values) == list(expected.values)


def test_daily_mean_magnitude_matches_raw_rows(wind_df):
    """Anomaly points and the timeline line must share units: the daily
    mean must be far smaller than the daily total for a multi-row day."""
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")

    total = results["daily"][config.COL_ACTIVE_POWER].iloc[0]
    mean = results["daily_mean"][config.COL_ACTIVE_POWER].iloc[0]
    assert mean < total


def test_analyse_does_not_mutate_input(wind_df):
    clean_df, _ = clean.clean(wind_df, schema="wind")
    before = clean_df.copy()
    analyse.analyse(clean_df, schema="wind")
    pd.testing.assert_frame_equal(clean_df, before)


def test_wind_distribution_shape(wind_df):
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")
    assert len(results["distribution"]) <= config.WIND_DIRECTION_BINS


def test_solar_distribution_by_source_key(solar_df):
    clean_df, _ = clean.clean(solar_df, schema="solar")
    results = analyse.analyse(clean_df, schema="solar")
    assert "mean" in results["distribution"].columns
    assert "count" in results["distribution"].columns


def test_solar_efficiency_uses_conversion_ratio(solar_df):
    clean_df, _ = clean.clean(solar_df, schema="solar")
    results = analyse.analyse(clean_df, schema="solar")
    assert "conversion_ratio" in results["efficiency"].columns


def test_efficiency_columns_order_and_dedup(wind_df, solar_df):
    """analyse owns the efficiency column order. Order-preserving dedup:
    solar's secondary == reference collapses five selections to four.
    The produced efficiency frames follow the owned list exactly."""
    assert analyse.efficiency_columns(config.SCHEMA_REGISTRY["wind"]) == [
        config.COL_DATETIME, config.COL_ACTIVE_POWER, config.COL_WIND_SPEED,
        config.COL_THEORETICAL, "efficiency_ratio",
    ]
    assert analyse.efficiency_columns(config.SCHEMA_REGISTRY["solar"]) == [
        config.COL_SOLAR_DATETIME, config.COL_AC_POWER, config.COL_DC_POWER,
        "conversion_ratio",
    ]

    for df, schema in ((wind_df, "wind"), (solar_df, "solar")):
        clean_df, _ = clean.clean(df, schema=schema)
        results = analyse.analyse(clean_df, schema=schema)
        assert list(results["efficiency"].columns) == analyse.efficiency_columns(
            config.SCHEMA_REGISTRY[schema]
        )


def test_power_curve_bins_structure_and_sufficiency(wind_df):
    """IEC 61400-12-1-style bins: registry bin width, bin means, and a
    sufficiency flag against the registry's per-bin sample minimum.
    The curve covers exactly the rows the efficiency analysis covers."""
    clean_df, _ = clean.clean(wind_df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")
    curve = results["power_curve"]

    cfg = config.SCHEMA_REGISTRY["wind"]
    for interval in curve.index:
        assert (interval.right - interval.left) == cfg["power_curve_bin_width"]
    assert list(curve.columns) == [
        "mean_secondary", "mean_primary", "mean_reference",
        "count", "sufficient",
    ]
    assert (curve["sufficient"] == (
        curve["count"] >= cfg["power_curve_min_samples"]
    )).all()
    assert int(curve["count"].sum()) == len(results["efficiency"])


@pytest.mark.parametrize("schema,df_fixture", [
    ("solar", "solar_df"), ("hydro", "hydro_df"),
])
def test_power_curve_absent_without_registry_opt_in(request, schema, df_fixture):
    """No power_curve_bin_width in the registry → no power_curve key.
    Enablement is registry-driven, not a schema-name branch."""
    df = request.getfixturevalue(df_fixture)
    clean_df, _ = clean.clean(df, schema=schema)
    results = analyse.analyse(clean_df, schema=schema)
    assert "power_curve" not in results


def test_daily_converts_interval_power_to_kwh(wind_df, solar_df, tmp_path):
    """Daily total integrates kW over interval_minutes/60 to produce kWh."""
    log_path = tmp_path / "data_quality.log"
    clean_w, _ = clean.clean(wind_df, schema="wind", log_path=log_path)
    res_w = analyse.analyse(clean_w, schema="wind")
    expected_w = clean_w[config.COL_ACTIVE_POWER].sum() * (10.0 / 60.0)
    assert res_w["daily"][config.COL_ACTIVE_POWER].iloc[0] == pytest.approx(
        expected_w
    )

    clean_s, _ = clean.clean(solar_df, schema="solar", log_path=log_path)
    res_s = analyse.analyse(clean_s, schema="solar")
    expected_s = clean_s[config.COL_AC_POWER].sum() * (15.0 / 60.0)
    assert res_s["daily"][config.COL_AC_POWER].iloc[0] == pytest.approx(
        expected_s
    )


def test_wind_distribution_uses_fixed_compass_edges_including_zero(
    wind_df, tmp_path
):
    """Wind direction bins span fixed 0-360° edges and include both 0° and 360°."""
    df = wind_df.copy()
    df.loc[0, config.COL_WIND_DIRECTION] = 0.0
    df.loc[1, config.COL_WIND_DIRECTION] = 360.0
    clean_df, _ = clean.clean(
        df, schema="wind", log_path=tmp_path / "data_quality.log"
    )
    dist = analyse.analyse(clean_df, schema="wind")["distribution"]
    assert len(dist) == config.WIND_DIRECTION_BINS
    assert 0.0 in dist.index[0]
    assert dist.index[0].right == pytest.approx(22.5)
    assert dist.index[-1].right == pytest.approx(360.0)
    assert int(dist["count"].sum()) == len(clean_df)


def test_power_curve_bins_are_iec_centred(wind_df, tmp_path):
    """IEC 61400-12-1:2022 bins are centred on integer multiples of 0.5 m/s."""
    clean_df, _ = clean.clean(
        wind_df, schema="wind", log_path=tmp_path / "data_quality.log"
    )
    curve = analyse.analyse(clean_df, schema="wind")["power_curve"]
    for interval in curve.index:
        centre = (interval.left + interval.right) / 2.0
        assert round(centre * 2) == pytest.approx(centre * 2)


def test_power_curve_empty_when_no_operational_rows(wind_df):
    """Nothing operational → an empty curve frame, not a crash."""
    df = wind_df.copy()
    df[config.COL_THEORETICAL] = 0
    clean_df, _ = clean.clean(df, schema="wind")
    results = analyse.analyse(clean_df, schema="wind")
    assert results["power_curve"].empty
