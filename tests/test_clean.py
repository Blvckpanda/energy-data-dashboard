"""Tests for clean.py — deduplication, coercion, nulls, dates, scaling."""

import csv

import pandas as pd
import pytest

import clean
import config


def test_clean_removes_duplicates(wind_df_with_issues, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    before = len(wind_df_with_issues)
    clean_df, _ = clean.clean(wind_df_with_issues, schema="wind")
    assert len(clean_df) < before


def test_clean_returns_correct_dtypes(wind_df, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    clean_df, _ = clean.clean(wind_df, schema="wind")
    assert clean_df[config.COL_DATETIME].dtype.kind == "M"  # datetime64
    assert clean_df[config.COL_ACTIVE_POWER].dtype.kind == "f"  # float


def test_clean_drops_null_critical_column(
    wind_df_with_issues, tmp_path, monkeypatch
):
    """Rows with nulls in critical columns are dropped, not filled."""
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    clean_df, _ = clean.clean(wind_df_with_issues, schema="wind")
    assert clean_df[config.COL_ACTIVE_POWER].isna().sum() == 0


def test_clean_returns_valid_run_id(wind_df, tmp_path, monkeypatch):
    import uuid
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "data_quality.log")
    _, run_id = clean.clean(wind_df, schema="wind")
    uuid.UUID(run_id)  # raises ValueError if not a valid UUID — test fails if so


def test_clean_appends_to_log(wind_df, tmp_path):
    """clean() appends entries to the quality log without truncating it."""
    log_path = tmp_path / "data_quality.log"

    clean.clean(wind_df, schema="wind", log_path=log_path)
    first_line_count = len(log_path.read_text().splitlines())

    clean.clean(wind_df, schema="wind", log_path=log_path)
    second_line_count = len(log_path.read_text().splitlines())

    assert second_line_count > first_line_count


def test_wind_day_first_timestamps_never_swap_day_and_month(wind_df, tmp_path):
    """Real Kaggle format '02 01 2018 00:00' must parse as Jan 2, not Feb 1."""
    df = wind_df.iloc[:3].copy()
    df[config.COL_DATETIME] = [
        "01 01 2018 00:00",
        "02 01 2018 00:00",
        "12 01 2018 00:00",
    ]
    clean_df, _ = clean.clean(
        df, schema="wind", log_path=tmp_path / "data_quality.log"
    )
    parsed = list(clean_df[config.COL_DATETIME])
    assert parsed == [
        pd.Timestamp("2018-01-01 00:00:00"),
        pd.Timestamp("2018-01-02 00:00:00"),
        pd.Timestamp("2018-01-12 00:00:00"),
    ]


def test_wind_accepts_registered_iso_alternate_and_logs_it(wind_df, tmp_path):
    """ISO wind exports parse under alternate_date_formats and log row count."""
    log_path = tmp_path / "data_quality.log"
    df = wind_df.copy()
    times = pd.date_range("2018-01-01", periods=len(df), freq="10min")
    df[config.COL_DATETIME] = times.strftime(config.ISO_DATE_FORMAT)

    clean_df, run_id = clean.clean(df, schema="wind", log_path=log_path)
    assert clean_df[config.COL_DATETIME].iloc[0] == pd.Timestamp("2018-01-01")

    with open(log_path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["run_id"] == run_id]
    alt_rows = [r for r in rows if r["issue_type"] == "alternate_date_format"]
    assert len(alt_rows) == 1
    assert int(alt_rows[0]["row_count"]) == len(df)


def test_unrecognized_or_mixed_dates_fail_loudly(wind_df, tmp_path):
    """Mixed or unknown date layouts raise instead of guessing day/month."""
    df = wind_df.iloc[:2].copy()
    df[config.COL_DATETIME] = ["01 01 2018 00:00", "2018/01/02 00:00"]

    with pytest.raises(SystemExit) as exc_info:
        clean.clean(df, schema="wind", log_path=tmp_path / "data_quality.log")

    assert "registered format" in str(exc_info.value)


def test_circular_and_cumulative_nulls_are_flagged_not_median_filled(
    wind_df, solar_df, tmp_path
):
    """Wind direction and solar yield nulls stay NaN and log as flagged."""
    log_path = tmp_path / "data_quality.log"

    w = wind_df.copy()
    w.loc[3, config.COL_WIND_DIRECTION] = None
    clean_w, run_w = clean.clean(w, schema="wind", log_path=log_path)
    assert pd.isna(clean_w.loc[3, config.COL_WIND_DIRECTION])

    s = solar_df.copy()
    s.loc[2, config.COL_TOTAL_YIELD] = None
    clean_s, run_s = clean.clean(s, schema="solar", log_path=log_path)
    assert pd.isna(clean_s.loc[2, config.COL_TOTAL_YIELD])

    with open(log_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    flagged = [
        r for r in rows
        if r["run_id"] in {run_w, run_s}
        and r["action_taken"] == "flagged"
        and int(r["row_count"]) == 1
    ]
    assert {r["column"] for r in flagged} == {
        config.COL_WIND_DIRECTION, config.COL_TOTAL_YIELD,
    }


def test_solar_implausible_ac_dc_ratio_flagged_and_cleared_by_dc_scale(
    solar_df, tmp_path, capsys
):
    """Plant-1-style 10x DC power triggers a warning; --dc-scale 0.1 fixes it."""
    log_path = tmp_path / "data_quality.log"
    scaled_up = solar_df.copy()
    scaled_up[config.COL_DC_POWER] = scaled_up[config.COL_DC_POWER] * 10.0

    _, run_bad = clean.clean(scaled_up, schema="solar", log_path=log_path)
    warn_out = capsys.readouterr().out
    assert "[WARN] Implausible median AC/DC ratio" in warn_out

    clean_fixed, run_good = clean.clean(
        scaled_up, schema="solar", dc_scale=0.1, log_path=log_path
    )
    fix_out = capsys.readouterr().out
    assert "Applied explicit DC power scale x0.1" in fix_out
    assert "[WARN] Implausible median AC/DC ratio" not in fix_out
    assert clean_fixed[config.COL_DC_POWER].iloc[0] == pytest.approx(
        solar_df[config.COL_DC_POWER].iloc[0]
    )

    with open(log_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    bad_flags = [
        r for r in rows
        if r["run_id"] == run_bad and r["issue_type"] == "scale_plausibility"
    ]
    good_flags = [
        r for r in rows
        if r["run_id"] == run_good and r["issue_type"] == "scale_plausibility"
    ]
    good_scaled = [
        r for r in rows
        if r["run_id"] == run_good and r["issue_type"] == "unit_scaling"
    ]
    assert len(bad_flags) == 1
    assert len(good_flags) == 0
    assert len(good_scaled) == 1


@pytest.mark.parametrize("bad_scale", [0.0, -0.5, float("nan"), float("inf")])
def test_dc_scale_rejects_non_positive_or_non_finite(solar_df, tmp_path, bad_scale):
    """Non-positive, NaN, and infinite --dc-scale values fail cleanly."""
    with pytest.raises(SystemExit) as exc_info:
        clean.clean(
            solar_df, schema="solar", dc_scale=bad_scale,
            log_path=tmp_path / "data_quality.log",
        )
    assert "--dc-scale" in str(exc_info.value)


def test_dc_scale_rejected_for_non_dc_schema(wind_df, tmp_path):
    """--dc-scale != 1.0 fails cleanly on schemas without dc_power_col."""
    with pytest.raises(SystemExit) as exc_info:
        clean.clean(
            wind_df, schema="wind", dc_scale=0.1,
            log_path=tmp_path / "data_quality.log",
        )
    assert "--dc-scale" in str(exc_info.value)
