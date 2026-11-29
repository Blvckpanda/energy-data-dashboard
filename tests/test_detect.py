"""
test_detect.py

Tests for detect.py — operations-grade anomaly detection strategies
(power_curve_residual and inverter_peer), non-negative lost energy,
batch source_file isolation, and non-mutation guarantees.
"""

import pandas as pd
import pytest

import analyse
import clean
import config
import detect


def test_point_overperformance_flags_outlier_with_zero_lost_energy(wind_df):
    """Extreme positive spike flags point_overperformance and lost_energy_kwh == 0."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 10_000.0
    clean_df, _ = clean.clean(df, schema="wind")
    anomalies = detect.detect(clean_df, schema="wind")
    assert config.ANOMALY_TYPE_POINT_OVER in anomalies["anomaly_type"].values
    row = anomalies[
        anomalies["anomaly_type"] == config.ANOMALY_TYPE_POINT_OVER
    ].iloc[0]
    assert row["deviation"] > 0
    assert row["lost_energy_kwh"] == 0.0


def test_point_underperformance_flags_drop_and_positive_lost_energy(wind_df):
    """Operational drop well below expected power flags point_underperformance."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 50.0  # expected theoretical is 220.0
    clean_df, _ = clean.clean(df, schema="wind")
    anomalies = detect.detect(clean_df, schema="wind")
    under = anomalies[
        anomalies["anomaly_type"] == config.ANOMALY_TYPE_POINT_UNDER
    ]
    assert len(under) == 1
    assert under.iloc[0]["deviation"] == pytest.approx(-170.0)
    assert under.iloc[0]["lost_energy_kwh"] == pytest.approx(
        170.0 * (10.0 / 60.0)
    )


def test_curtailment_respects_wind_cut_in_hysteresis(wind_df):
    """Zero output at 3.5 m/s (cut-in hysteresis) is skipped; >= 4.0 m/s is flagged."""
    df = wind_df.copy()
    df.loc[0, config.COL_WIND_SPEED] = 3.5
    df.loc[0, config.COL_ACTIVE_POWER] = 0.0
    df.loc[1, config.COL_WIND_SPEED] = 5.0
    df.loc[1, config.COL_ACTIVE_POWER] = 0.0

    clean_df, _ = clean.clean(df, schema="wind")
    anomalies = detect.detect(clean_df, schema="wind")

    curt = anomalies[
        anomalies["anomaly_type"] == config.ANOMALY_TYPE_CURTAILMENT
    ]
    assert len(curt) == 1
    assert curt.iloc[0][config.COL_DATETIME] == clean_df.loc[1, config.COL_DATETIME]
    assert curt.iloc[0]["lost_energy_kwh"] > 0.0


def test_hydro_curtailment_uses_min_reference(hydro_df):
    """Hydro flags curtailment_or_downtime when Generated_Power <= 0 and theoretical > 0."""
    df = hydro_df.copy()
    df.loc[3, config.COL_HYDRO_GENERATED_POWER] = 0.0
    clean_df, _ = clean.clean(df, schema="hydro")
    anomalies = detect.detect(clean_df, schema="hydro")
    curt = anomalies[
        anomalies["anomaly_type"] == config.ANOMALY_TYPE_CURTAILMENT
    ]
    assert len(curt) == 1
    assert curt.iloc[0]["lost_energy_kwh"] > 0.0


def test_lost_energy_is_non_negative_and_overperformance_never_subtracts(wind_df):
    """Overperformance rows contribute 0.0 kWh and never offset underperformance MWh."""
    df = wind_df.copy()
    df.loc[8, config.COL_ACTIVE_POWER] = 50.0     # expected 200 -> 150 kW short
    df.loc[12, config.COL_ACTIVE_POWER] = 5000.0  # expected 240 -> overperformance
    clean_df, _ = clean.clean(df, schema="wind")
    anomalies = detect.detect(clean_df, schema="wind")

    assert (anomalies["lost_energy_kwh"] >= 0.0).all()
    assert config.ANOMALY_TYPE_POINT_OVER in anomalies["anomaly_type"].values
    assert config.ANOMALY_TYPE_POINT_UNDER in anomalies["anomaly_type"].values
    expected_lost_kwh = (200.0 - 50.0) * (10.0 / 60.0)
    assert anomalies["lost_energy_kwh"].sum() == pytest.approx(expected_lost_kwh)


def test_sustained_underperformance_and_batch_source_file_isolation():
    """6h rolling shortfall flags sustained drops without bridging files or gaps."""
    # Baseline rows alternate +-30 kW around 500 kW (MAD=30 -> thresh=155.7 kW),
    # while dropped rows sit at 375 kW (-125 kW, 25% shortfall > 20% rolling drop,
    # within +-155.7 kW so they isolate sustained_underperformance).
    # File A ends with 12 dropped rows and File B starts with 12 dropped rows:
    # each side alone reaches at most 12*0.25/18 = 16.7% (< 20%), whereas
    # wrongly bridging across source_file would reach 25% (> 20%).
    base_36 = [530.0 if i % 2 == 0 else 470.0 for i in range(36)]
    powers_a = base_36 + [375.0] * 36 + base_36 + [375.0] * 12
    t_a = pd.date_range("2018-03-01 00:00", periods=len(powers_a), freq="10min")
    powers_b = [375.0] * 12 + base_36
    t_b = pd.date_range(
        t_a[-1] + pd.Timedelta(minutes=10), periods=len(powers_b), freq="10min"
    )

    def _make_wind_frame(times, powers, source_name):
        return pd.DataFrame({
            "source_file": [source_name] * len(times),
            config.COL_DATETIME: times,
            config.COL_ACTIVE_POWER: powers,
            config.COL_WIND_SPEED: [8.0] * len(times),
            config.COL_THEORETICAL: [500.0] * len(times),
            config.COL_WIND_DIRECTION: [180.0] * len(times),
        })

    df_a = _make_wind_frame(t_a, powers_a, "site_a.csv")
    df_b = _make_wind_frame(t_b, powers_b, "site_b.csv")
    combined = pd.concat([df_a, df_b], ignore_index=True)

    anomalies = detect.detect(combined, schema="wind")
    sustained = anomalies[
        anomalies["anomaly_type"] == config.ANOMALY_TYPE_SUSTAINED_UNDER
    ]
    assert not sustained.empty
    assert "source_file" in sustained.columns
    assert set(sustained["source_file"]) == {"site_a.csv"}
    # Trailing 12 dropped rows in site_a (starting at index 108) must not be flagged
    assert (sustained[config.COL_DATETIME] < t_a[108]).all()
    assert "site_b.csv" not in sustained["source_file"].values


def test_sustained_underperformance_does_not_bridge_timestamp_gap():
    """A 12h timestamp gap resets the 6h rolling window so short drops stay unflagged."""
    base_20 = [530.0 if i % 2 == 0 else 470.0 for i in range(20)]
    t1 = pd.date_range("2018-04-01 00:00", periods=32, freq="10min")
    t2 = pd.date_range("2018-04-01 18:00", periods=32, freq="10min")
    times = t1.append(t2)
    powers = base_20 + [375.0] * 12 + [375.0] * 12 + base_20
    df = pd.DataFrame({
        config.COL_DATETIME: times,
        config.COL_ACTIVE_POWER: powers,
        config.COL_WIND_SPEED: [8.0] * len(times),
        config.COL_THEORETICAL: [500.0] * len(times),
        config.COL_WIND_DIRECTION: [180.0] * len(times),
    })
    anomalies = detect.detect(df, schema="wind")
    sustained = anomalies[
        anomalies["anomaly_type"] == config.ANOMALY_TYPE_SUSTAINED_UNDER
    ]
    assert sustained.empty


def test_detect_uses_measured_power_curve_when_results_provided():
    """Passing analyse results uses measured IEC power_curve instead of reference_col."""
    rows = []
    times = pd.date_range("2018-05-01 00:00", periods=20, freq="10min")
    for idx, ts in enumerate(times):
        # 19 rows at ~600 kW around 8.0 m/s (even though theoretical says 1000 kW),
        # plus 1 anomalous row at 100 kW.
        rows.append({
            config.COL_DATETIME: ts,
            config.COL_ACTIVE_POWER: 100.0 if idx == 15 else 600.0,
            config.COL_WIND_SPEED: 8.0 if idx < 10 else 8.5,
            config.COL_THEORETICAL: 1000.0,
            config.COL_WIND_DIRECTION: 90.0,
        })
    clean_df = pd.DataFrame(rows)
    results = analyse.analyse(clean_df, schema="wind")
    anomalies = detect.detect(clean_df, schema="wind", results=results)

    assert len(anomalies) == 1
    assert anomalies.iloc[0]["anomaly_type"] == config.ANOMALY_TYPE_POINT_UNDER
    # Expected power comes from measured bin (~600 kW), not theoretical (1000 kW)
    assert anomalies.iloc[0]["expected_power"] < 700.0


def test_solar_fewer_than_three_inverters_returns_zero_peer_flags():
    """Solar frames with < 3 inverters reporting per interval return 0 peer flags."""
    times = pd.date_range("2020-05-15 10:00", periods=5, freq="15min")
    rows = []
    for ts in times:
        for inv, ac in (("INV001", 0.0), ("INV002", 250.0)):
            rows.append({
                config.COL_SOLAR_DATETIME: ts.strftime(config.SOLAR_DATE_FORMAT),
                config.COL_PLANT_ID: "4136001",
                config.COL_SOURCE_KEY: inv,
                config.COL_DC_POWER: ac * 1.05,
                config.COL_AC_POWER: ac,
                config.COL_DAILY_YIELD: 100.0,
                config.COL_TOTAL_YIELD: 1000.0,
            })
    clean_df, _ = clean.clean(pd.DataFrame(rows), schema="solar")
    anomalies = detect.detect(clean_df, schema="solar")
    assert anomalies.empty


def test_solar_peer_flags_offline_and_underperformance():
    """With >= 3 inverters and peer median >= 50 kW, offline and >25% drops are flagged."""
    ts = pd.Timestamp("2020-05-15 12:00").strftime(config.SOLAR_DATE_FORMAT)
    inv_ac = [
        ("INV1", 0.0),    # offline -> inverter_offline
        ("INV2", 120.0),  # 40% below median 200 -> peer_underperformance
        ("INV3", 200.0),
        ("INV4", 200.0),
        ("INV5", 205.0),
    ]
    rows = [
        {
            config.COL_SOLAR_DATETIME: ts,
            config.COL_PLANT_ID: "4135001",
            config.COL_SOURCE_KEY: inv,
            config.COL_DC_POWER: ac * 1.05,
            config.COL_AC_POWER: ac,
            config.COL_DAILY_YIELD: 500.0,
            config.COL_TOTAL_YIELD: 5000.0,
        }
        for inv, ac in inv_ac
    ]
    clean_df, _ = clean.clean(pd.DataFrame(rows), schema="solar")
    anomalies = detect.detect(clean_df, schema="solar")

    assert len(anomalies) == 2
    by_inv = anomalies.set_index(config.COL_SOURCE_KEY)
    assert by_inv.loc["INV1", "anomaly_type"] == config.ANOMALY_TYPE_INVERTER_OFFLINE
    assert by_inv.loc["INV1", "expected_power"] == pytest.approx(200.0)
    assert by_inv.loc["INV1", "lost_energy_kwh"] == pytest.approx(50.0)
    assert by_inv.loc["INV2", "anomaly_type"] == config.ANOMALY_TYPE_PEER_UNDER
    assert by_inv.loc["INV2", "lost_energy_kwh"] == pytest.approx(20.0)


def test_detect_does_not_mutate_input(wind_df):
    """detect() must not leave helper columns in the caller's DataFrame."""
    df = wind_df.copy()
    df.loc[10, config.COL_ACTIVE_POWER] = 10_000.0
    clean_df, _ = clean.clean(df, schema="wind")
    before = clean_df.copy()
    detect.detect(clean_df, schema="wind")
    pd.testing.assert_frame_equal(clean_df, before)


def test_detect_empty_result_does_not_crash(wind_df):
    """A clean nominal dataset returns an empty DataFrame with exact contract columns."""
    clean_df, _ = clean.clean(wind_df, schema="wind")
    anomalies = detect.detect(clean_df, schema="wind")
    assert anomalies.empty
    assert list(anomalies.columns) == [
        config.COL_DATETIME,
        config.COL_ACTIVE_POWER,
        "expected_power",
        "anomaly_type",
        "deviation",
        "lost_energy_kwh",
    ]


def test_duplicate_caller_index_does_not_leak_flags():
    """Concatenated frames with duplicate index labels never leak flags to healthy rows."""
    n = 24
    times_a = pd.date_range("2024-01-01 00:00", periods=n, freq="10min")
    times_b = pd.date_range("2024-01-02 00:00", periods=n, freq="10min")
    healthy = pd.DataFrame({
        "source_file": ["healthy.csv"] * n,
        config.COL_DATETIME: times_a,
        config.COL_ACTIVE_POWER: [1060.0 if i % 2 == 0 else 940.0 for i in range(n)],
        config.COL_WIND_SPEED: [10.0] * n,
        config.COL_THEORETICAL: [1000.0] * n,
        config.COL_WIND_DIRECTION: [180.0] * n,
    })
    faulty_powers = [750.0] * 20 + [1000.0, 200.0, 1800.0, 1000.0]
    faulty = pd.DataFrame({
        "source_file": ["faulty.csv"] * n,
        config.COL_DATETIME: times_b,
        config.COL_ACTIVE_POWER: faulty_powers,
        config.COL_WIND_SPEED: [10.0] * n,
        config.COL_THEORETICAL: [1000.0] * n,
        config.COL_WIND_DIRECTION: [180.0] * n,
    })
    # Deliberately omit ignore_index=True so both frames share index labels 0..n-1
    combined = pd.concat([healthy, faulty])
    assert not combined.index.is_unique

    anomalies = detect.detect(combined, schema="wind")
    assert not anomalies.empty
    assert set(anomalies["source_file"]) == {"faulty.csv"}
    assert "healthy.csv" not in anomalies["source_file"].values
    types = set(anomalies["anomaly_type"])
    assert config.ANOMALY_TYPE_SUSTAINED_UNDER in types
    assert config.ANOMALY_TYPE_POINT_UNDER in types
    assert config.ANOMALY_TYPE_POINT_OVER in types


def test_duplicate_timestamps_do_not_trigger_sustained_underperformance():
    """Repeated single-instant rows skip sustained flags; unsorted drops still flag."""
    n = 20
    single_ts_df = pd.DataFrame({
        config.COL_DATETIME: [pd.Timestamp("2024-01-01 00:00:00")] * n,
        config.COL_ACTIVE_POWER: [750.0] * n,
        config.COL_WIND_SPEED: [10.0] * n,
        config.COL_THEORETICAL: [1000.0] * n,
        config.COL_WIND_DIRECTION: [float(i * 10) for i in range(n)],
    })
    single_anomalies = detect.detect(single_ts_df, schema="wind")
    sustained_single = single_anomalies[
        single_anomalies["anomaly_type"] == config.ANOMALY_TYPE_SUSTAINED_UNDER
    ]
    assert sustained_single.empty

    multi_times = pd.date_range("2024-01-01 00:00", periods=n, freq="10min")
    unsorted_df = pd.DataFrame({
        config.COL_DATETIME: multi_times,
        config.COL_ACTIVE_POWER: [750.0] * n,
        config.COL_WIND_SPEED: [10.0] * n,
        config.COL_THEORETICAL: [1000.0] * n,
        config.COL_WIND_DIRECTION: [180.0] * n,
    }).iloc[::-1].reset_index(drop=True)
    multi_anomalies = detect.detect(unsorted_df, schema="wind")
    sustained_multi = multi_anomalies[
        multi_anomalies["anomaly_type"] == config.ANOMALY_TYPE_SUSTAINED_UNDER
    ]
    assert len(sustained_multi) == 3


def test_duplicate_inverter_rows_do_not_spoof_min_peers():
    """Duplicate rows for <3 distinct inverters never satisfy min_peers=3 or skew median."""
    ts = pd.Timestamp("2024-01-01 12:00:00")
    two_inv_dup = pd.DataFrame({
        config.COL_SOLAR_DATETIME: [ts, ts, ts],
        config.COL_PLANT_ID: ["4135001", "4135001", "4135001"],
        config.COL_SOURCE_KEY: ["INV1", "INV1", "INV2"],
        config.COL_DC_POWER: [105.0, 105.0, 0.0],
        config.COL_AC_POWER: [100.0, 100.0, 0.0],
        config.COL_DAILY_YIELD: [500.0, 500.0, 100.0],
        config.COL_TOTAL_YIELD: [5000.0, 5000.0, 1000.0],
    })
    assert detect.detect(two_inv_dup, schema="solar").empty

    # 3 distinct inverters where INV1 is duplicated (100 kW x2) and INV2/INV3 are 40 kW:
    # per-inverter median is 40 kW (< 50 kW min_peer_median_kw) -> 0 flags.
    three_inv_dup = pd.DataFrame({
        config.COL_SOLAR_DATETIME: [ts, ts, ts, ts],
        config.COL_PLANT_ID: ["4135001", "4135001", "4135001", "4135001"],
        config.COL_SOURCE_KEY: ["INV1", "INV1", "INV2", "INV3"],
        config.COL_DC_POWER: [105.0, 105.0, 42.0, 42.0],
        config.COL_AC_POWER: [100.0, 100.0, 40.0, 40.0],
        config.COL_DAILY_YIELD: [500.0, 500.0, 200.0, 200.0],
        config.COL_TOTAL_YIELD: [5000.0, 5000.0, 2000.0, 2000.0],
    })
    assert detect.detect(three_inv_dup, schema="solar").empty
