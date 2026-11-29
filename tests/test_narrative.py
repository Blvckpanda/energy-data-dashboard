"""
test_narrative.py

Tests for narrative.py — registry-driven paragraph construction:
interval-based operational hours, plain-English labels, and the
notable-pattern sentence dispatched on distribution kind.
"""

import pandas as pd
import pytest

import clean
import config
import narrative


def _results_for(df: pd.DataFrame, schema: str) -> dict:
    import analyse
    import detect
    clean_df, _ = clean.clean(df, schema=schema)
    results = analyse.analyse(clean_df, schema=schema)
    results["anomalies"] = detect.detect(clean_df, schema=schema, results=results)
    return results


def test_narrative_mentions_computed_hours_and_labels(wind_df):
    """Hours derive from interval_minutes; labels are plain English."""
    results = _results_for(wind_df, "wind")
    clean_df, _ = clean.clean(wind_df, schema="wind")

    text = narrative.build_narrative(results, clean_df, "wind")

    # 20 operational rows × 10 min = 200 minutes → rounds to 3 hours
    assert "3 hours" in text
    assert "wind turbine" in text
    assert "active power (kw)" in text.lower()
    assert config.COL_ACTIVE_POWER not in text          # no raw column key
    assert "efficiency_ratio" not in text               # no raw ratio key
    assert "across all recorded intervals" in text
    assert "during operational periods" in text


def test_narrative_flags_implausible_solar_ac_dc_ratio(
    solar_df, tmp_path, monkeypatch
):
    """A 10x DC scaling mismatch surfaces a plain-English warning."""
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    df = solar_df.copy()
    df[config.COL_DC_POWER] = df[config.COL_DC_POWER] * 10.0
    results = _results_for(df, "solar")
    clean_df, _ = clean.clean(df, schema="solar")
    text = narrative.build_narrative(results, clean_df, "solar")
    assert "Data-quality warning" in text
    assert "--dc-scale" in text


def test_narrative_solar_weather_singular_plant_and_daylight_hours(
    tmp_path, monkeypatch
):
    """Single-plant solar_weather uses singular '1 plant' and excludes
    nighttime NaN intervals from operational hours."""
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    import analyse
    import detect
    import ingest

    times = pd.date_range("2020-05-15 00:00", periods=8, freq="15min")
    # 4 night intervals (irradiance 0) + 4 daylight intervals (0.6 kW/m2)
    gen_rows = []
    wx_rows = []
    for idx, ts in enumerate(times):
        daylight = idx >= 4
        wx_rows.append({
            config.COL_SOLAR_DATETIME: ts.strftime(config.SOLAR_DATE_FORMAT),
            config.COL_PLANT_ID: "4135001",
            config.COL_SOURCE_KEY: "S1",
            config.COL_IRRADIATION: 0.6 if daylight else 0.0,
            config.COL_AMBIENT_TEMPERATURE: 25.0,
            config.COL_MODULE_TEMPERATURE: 35.0,
        })
        gen_rows.append({
            config.COL_SOLAR_DATETIME: ts.strftime(config.SOLAR_DATE_FORMAT),
            config.COL_PLANT_ID: "4135001",
            config.COL_SOURCE_KEY: "INV1",
            config.COL_DC_POWER: 110.0 if daylight else 0.0,
            config.COL_AC_POWER: 100.0 if daylight else 0.0,
            config.COL_DAILY_YIELD: 100.0,
            config.COL_TOTAL_YIELD: 1000.0,
        })

    merged = ingest.merge_solar_weather(
        pd.DataFrame(gen_rows), pd.DataFrame(wx_rows)
    )
    clean_df, _ = clean.clean(merged, schema="solar_weather")
    results = analyse.analyse(clean_df, schema="solar_weather")
    results["anomalies"] = detect.detect(
        clean_df, schema="solar_weather", results=results
    )
    text = narrative.build_narrative(results, clean_df, "solar_weather")

    # 4 active 15-minute intervals = 1 hour (not 2 hours with nighttime!)
    assert "1 hour of operational solar plant data across 1 plant and 1 inverter." in text


def test_narrative_solar_hours_use_15min_interval(solar_df):
    """The deferred Phase 1 fix: solar hours at 15 min, not 10."""
    results = _results_for(solar_df, "solar")
    clean_df, _ = clean.clean(solar_df, schema="solar")

    text = narrative.build_narrative(results, clean_df, "solar")

    # 20 rows × 15 min = 300 minutes → exactly 5 hours (10-min math
    # would claim 3 hours — a 1.5× overstatement per hour)
    assert "5 hours" in text
    assert "3 hours" not in text
    assert "inverter" in text.lower()  # top-unit pattern from group_mean kind


def test_narrative_wind_pattern_is_seasonal_peak(wind_df):
    results = _results_for(wind_df, "wind")
    clean_df, _ = clean.clean(wind_df, schema="wind")
    text = narrative.build_narrative(results, clean_df, "wind")
    assert "Peak mean output occurred in" in text


def test_narrative_hydro_full_paragraph(hydro_df):
    """The hydro schema produces a complete paragraph with no code changes."""
    results = _results_for(hydro_df, "hydro")
    clean_df, _ = clean.clean(hydro_df, schema="hydro")

    text = narrative.build_narrative(results, clean_df, "hydro")

    assert "hydro turbine data" in text
    assert "3 hours" in text                     # 20 × 10 min
    assert "Peak mean output occurred in" in text  # bins-kind pattern
    for raw_key in (config.COL_HYDRO_FLOW, config.COL_HYDRO_GENERATED_POWER,
                    "conversion_ratio"):
        assert raw_key not in text


def test_narrative_anomaly_sentence(wind_df):
    results = _results_for(wind_df, "wind")
    clean_df, _ = clean.clean(wind_df, schema="wind")
    count = len(results["anomalies"])

    text = narrative.build_narrative(results, clean_df, "wind")

    if count == 1:
        assert "1 anomalous reading was flagged" in text
        assert "estimated lost energy" in text
    elif count > 1:
        assert f"{count:,} anomalous readings were flagged" in text
        assert "estimated lost energy" in text
    else:
        assert "No anomalous readings were flagged" in text


def test_headline_stats_and_narrative_include_lost_energy_units(wind_df):
    """Headline stats surface Anomalies Flagged and switch kWh -> MWh at 1,000 kWh."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 0.0  # ws=7.0 -> ~33 kWh lost
    clean_df, _ = clean.clean(df, schema="wind")
    results = _results_for(df, "wind")

    stats = dict(narrative.build_headline_stats(
        results, clean_df, config.SCHEMA_REGISTRY["wind"]
    ))
    assert stats["Anomalies Flagged"] == len(results["anomalies"])
    assert "Estimated Lost Energy (kWh)" in stats
    assert stats["Estimated Lost Energy (kWh)"] > 0

    text = narrative.build_narrative(results, clean_df, "wind")
    assert "curtailment / downtime" in text
    assert "kWh of estimated lost energy" in text
    for raw_key in config.ANOMALY_TYPE_LABELS:
        assert raw_key not in text

    # Scale lost energy above 1,000 kWh -> switches to MWh
    big_anomalies = results["anomalies"].copy()
    big_anomalies["lost_energy_kwh"] = 0.0
    big_anomalies.loc[big_anomalies.index[0], "lost_energy_kwh"] = 2500.0
    results_mwh = {**results, "anomalies": big_anomalies}
    stats_mwh = dict(narrative.build_headline_stats(
        results_mwh, clean_df, config.SCHEMA_REGISTRY["wind"]
    ))
    assert stats_mwh["Estimated Lost Energy (MWh)"] == 2.5
    text_mwh = narrative.build_narrative(results_mwh, clean_df, "wind")
    assert "2.5 MWh of estimated lost energy" in text_mwh


def test_narrative_wind_names_iec_61400_12_1(wind_df):
    """The registry's methodology_note anchors wind to the binned
    power-curve standard."""
    results = _results_for(wind_df, "wind")
    clean_df, _ = clean.clean(wind_df, schema="wind")
    text = narrative.build_narrative(results, clean_df, "wind")
    assert "IEC 61400-12-1" in text


def test_narrative_solar_labels_ratio_honestly(solar_df):
    """Solar's headline row follows the registry label (AC/DC
    conversion ratio) and the narrative claims no IEC standard on this
    dataset: 61724 needs plane-of-array irradiance, which solar SCADA
    does not provide."""
    results = _results_for(solar_df, "solar")
    clean_df, _ = clean.clean(solar_df, schema="solar")

    text = narrative.build_narrative(results, clean_df, "solar")
    assert "conversion efficiency" in text

    labels = [
        label for label, _ in narrative.build_headline_stats(
            results, clean_df, config.SCHEMA_REGISTRY["solar"], None
        )
    ]
    assert "Mean AC/DC Conversion Ratio" in labels
    assert "Mean Performance Ratio" not in labels
    assert "Mean Conversion Ratio" not in labels


def test_narrative_hydro_claims_no_iec_methodology(hydro_df):
    """No methodology_note in the registry → no standard is named."""
    results = _results_for(hydro_df, "hydro")
    clean_df, _ = clean.clean(hydro_df, schema="hydro")
    text = narrative.build_narrative(results, clean_df, "hydro")
    assert "IEC" not in text


@pytest.mark.parametrize("schema,fixture_name", [("wind", "wind_df"), ("solar", "solar_df")])
def test_narrative_handles_empty_post_clean_dataframe_gracefully(
    request, schema, fixture_name, tmp_path, monkeypatch
):
    """Empty post-clean frames never crash idxmax() and return readable prose."""
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    import analyse
    import detect

    raw_df = request.getfixturevalue(fixture_name)
    clean_df, _ = clean.clean(raw_df, schema=schema)
    empty_clean = clean_df.iloc[0:0].copy()

    results = analyse.analyse(empty_clean, schema=schema)
    results["anomalies"] = detect.detect(empty_clean, schema=schema, results=results)

    text = narrative.build_narrative(results, empty_clean, schema)
    assert "0 hours" in text
    assert "No valid" in text
    assert "nan" not in text.lower()
    assert "No anomalous readings were flagged" in text
    if config.SCHEMA_REGISTRY[schema]["distribution"]["kind"] == "bins":
        assert "No monthly mean output data is available" in text
    else:
        assert "output data is available to identify a top-performing unit" in text


def test_shared_presentation_helpers_behavior():
    """Shared presentation helpers format KPIs, quality rows, and fault breakdowns."""
    wind_cfg = config.SCHEMA_REGISTRY["wind"]
    assert narrative.format_kpi_value("Mean Efficiency", 87.6, wind_cfg) == "87.6%"
    assert narrative.format_kpi_value("Total Rows Analysed", 1234, wind_cfg) == "1,234"
    assert (
        narrative.format_kpi_value(
            "Operational Mean Active Power (kW)", float("nan"), wind_cfg
        )
        == "—"
    )
    assert narrative.format_lost_energy(500.0) == "500.0 kWh"
    assert narrative.format_lost_energy(1500.0) == "1.5 MWh"

    summary = narrative.summarize_quality_rows([
        {
            config.LOG_FIELD_ISSUE_TYPE: "duplicate",
            config.LOG_FIELD_ACTION_TAKEN: "dropped",
            config.LOG_FIELD_ROW_COUNT: "3",
        }
    ])
    assert summary == [("duplicate rows", "3 rows dropped")]

    empty_total, empty_kwh, empty_df = narrative.build_fault_breakdown(pd.DataFrame())
    assert (empty_total, empty_kwh) == (0, 0.0)
    assert empty_df.empty

    anomalies = pd.DataFrame({
        "anomaly_type": [config.ANOMALY_TYPE_CURTAILMENT, config.ANOMALY_TYPE_CURTAILMENT],
        "deviation": [-500.0, -700.0],
        "lost_energy_kwh": [100.0, 200.0],
    })
    total, total_kwh, breakdown = narrative.build_fault_breakdown(anomalies)
    assert total == 2
    assert total_kwh == 300.0
    assert breakdown.iloc[0]["Fault Type"] == "Curtailment / Downtime"
    assert breakdown.iloc[0]["Share (%)"] == 100.0
