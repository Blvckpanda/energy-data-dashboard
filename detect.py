"""
detect.py

Owns operational anomaly detection across registered SCADA schemas.
Accepts a clean DataFrame, schema name, and optional analysis results
dict, returning a DataFrame of flagged rows with expected power,
plain-key fault category, signed deviation, and non-negative lost
energy (kWh).

Two registry-dispatched strategies via SCHEMA_REGISTRY[schema]["anomaly"]:
  1. "power_curve_residual" (wind, hydro) — expected power from measured
     IEC power curve (or reference_col fallback); detects curtailment /
     downtime, centered-MAD point under/overperformance, and 6-hour
     time-indexed sustained underperformance isolated per source_file.
  2. "inverter_peer" (solar, solar_weather) — cross-inverter peer
     comparison per (plant, timestamp); optional plant-wide irradiance
     residual check deduplicated against peer-flagged intervals.

No lateral imports from sibling pipeline modules (Invariant 7).
No files are written. No side effects beyond the [DETECT] summary line.
"""

import math
from collections.abc import Callable

import numpy as np
import pandas as pd

import config


def detect(
    df: pd.DataFrame,
    schema: str,
    results: dict[str, pd.DataFrame] | None = None,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """
    Flag operational anomalies in the cleaned SCADA DataFrame.

    Dispatches on SCHEMA_REGISTRY[schema]["anomaly"]["strategy"] without
    mutating the caller's DataFrame.

    Parameters:
        df (pd.DataFrame): clean DataFrame (post clean.clean())
        schema (str): active schema name in config.SCHEMA_REGISTRY
        results (dict[str, pd.DataFrame] | None): optional dict from
            analyse.analyse(); used for 'power_curve' or 'plant_summary'
            when present
        log (Callable[[str], None] | None): optional message sink for
            the [DETECT] summary line. Defaults to print when None.

    Returns:
        pd.DataFrame: flagged anomalous rows with columns:
            [datetime_col, *optional_id_cols, primary_power_col,
             'expected_power', 'anomaly_type', 'deviation',
             'lost_energy_kwh']

    Assumptions:
        - df has passed clean.clean() with datetime_col as datetime64
          and numeric columns as float64
        - SCHEMA_REGISTRY[schema]["anomaly"] defines strategy settings
    """
    cfg = config.SCHEMA_REGISTRY[schema]
    anomaly_cfg = cfg["anomaly"]
    work = df.reset_index(drop=True).copy()
    out_cols = _output_columns(work, cfg, anomaly_cfg)

    if work.empty:
        empty = pd.DataFrame(columns=out_cols)
        _print_detect_summary(empty, log=log)
        return empty

    strategy = anomaly_cfg["strategy"]
    if strategy == "power_curve_residual":
        flagged = _detect_power_curve_residual(work, cfg, anomaly_cfg, results)
    elif strategy == "inverter_peer":
        flagged = _detect_inverter_peer(work, cfg, anomaly_cfg, results)
    else:
        raise ValueError(f"Unknown anomaly detection strategy: {strategy!r}")

    if flagged.empty:
        result = pd.DataFrame(columns=out_cols)
    else:
        result = flagged.sort_values(cfg["datetime_col"]).reset_index(drop=True)
        result = result[out_cols]

    _print_detect_summary(result, log=log)
    return result


def _output_columns(
    df: pd.DataFrame, cfg: dict, anomaly_cfg: dict
) -> list[str]:
    """
    Return the ordered anomaly DataFrame column names for the schema.

    Parameters:
        df (pd.DataFrame): working SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        anomaly_cfg (dict): anomaly config sub-dict from cfg

    Returns:
        list[str]: ordered column names

    Assumptions:
        - df contains datetime_col and primary_power_col
    """
    optional_candidates = (
        "source_file",
        cfg.get("plant_col") or anomaly_cfg.get("plant_col"),
        cfg.get("asset_id_col") or anomaly_cfg.get("asset_id_col"),
    )
    optional_cols: list[str] = []
    for col in optional_candidates:
        if col and col in df.columns and col not in optional_cols:
            optional_cols.append(col)

    return [
        cfg["datetime_col"],
        *optional_cols,
        cfg["primary_power_col"],
        "expected_power",
        "anomaly_type",
        "deviation",
        "lost_energy_kwh",
    ]


def _expected_from_curve_or_ref(
    work: pd.DataFrame,
    cfg: dict,
    results: dict[str, pd.DataFrame] | None,
) -> pd.Series:
    """
    Estimate expected primary power from the measured IEC power curve
    when sufficient bins exist, else fall back to reference_col.

    Parameters:
        work (pd.DataFrame): working SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        results (dict[str, pd.DataFrame] | None): optional analyse results

    Returns:
        pd.Series: expected power (kW), index-aligned with work

    Assumptions:
        - power_curve in results has IntervalIndex and columns
          ['mean_primary', 'sufficient'] when present
    """
    if results is not None and "power_curve" in results:
        pc = results["power_curve"]
        if pc is not None and not pc.empty and "sufficient" in pc.columns:
            sufficient = pc[pc["sufficient"]]
            if len(sufficient) >= 2:
                midpoints = np.array(
                    [(iv.left + iv.right) / 2.0 for iv in sufficient.index],
                    dtype=float,
                )
                powers = sufficient["mean_primary"].to_numpy(dtype=float)
                order = np.argsort(midpoints)
                sec_vals = work[cfg["secondary_col"]].to_numpy(dtype=float)
                expected = np.interp(
                    sec_vals, midpoints[order], powers[order], left=0.0
                )
                return pd.Series(expected, index=work.index, dtype=float)

    return work[cfg["reference_col"]].astype(float)


def _mad_residual_masks(
    actual: pd.Series,
    expected: pd.Series,
    op_mask: pd.Series,
    anomaly_cfg: dict,
) -> tuple[pd.Series, pd.Series]:
    """
    Identify point underperformance and overperformance via centered MAD
    on operational residuals.

    Parameters:
        actual (pd.Series): actual primary power values (kW)
        expected (pd.Series): expected power values (kW)
        op_mask (pd.Series): boolean mask of eligible operational rows
        anomaly_cfg (dict): anomaly config containing mad_k, mad_scale,
            and min_rel_deviation

    Returns:
        tuple[pd.Series, pd.Series]: (point_under_mask, point_over_mask)
            aligned with actual.index

    Assumptions:
        - actual, expected, and op_mask share the same index
    """
    point_under = pd.Series(False, index=actual.index, dtype=bool)
    point_over = pd.Series(False, index=actual.index, dtype=bool)
    if not op_mask.any():
        return point_under, point_over

    resid = actual[op_mask] - expected[op_mask]
    med = float(resid.median())
    mad = float((resid - med).abs().median())
    thresh = anomaly_cfg["mad_k"] * anomaly_cfg["mad_scale"] * mad
    rel_dev = resid.abs() / expected[op_mask]
    min_rel = anomaly_cfg["min_rel_deviation"]

    centered = resid - med
    under_idx = resid.index[
        (centered < -thresh) & (resid < 0) & (rel_dev >= min_rel)
    ]
    over_idx = resid.index[
        (centered > thresh) & (resid > 0) & (rel_dev >= min_rel)
    ]
    point_under.loc[under_idx] = True
    point_over.loc[over_idx] = True
    return point_under, point_over


def _sustained_underperformance_mask(
    work: pd.DataFrame,
    actual: pd.Series,
    expected: pd.Series,
    op_mask: pd.Series,
    cfg: dict,
    anomaly_cfg: dict,
) -> pd.Series:
    """
    Flag operational intervals where time-indexed rolling mean shortfall
    exceeds rolling_drop_pct, isolated by source_file/asset groups.

    Parameters:
        work (pd.DataFrame): working SCADA DataFrame
        actual (pd.Series): actual primary power values (kW)
        expected (pd.Series): expected power values (kW)
        op_mask (pd.Series): boolean mask of eligible operational rows
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        anomaly_cfg (dict): anomaly config containing rolling_window and
            rolling_drop_pct

    Returns:
        pd.Series: boolean mask index-aligned with work.index

    Assumptions:
        - datetime_col is dtype datetime64
        - interval_minutes > 0
    """
    sustained = pd.Series(False, index=work.index, dtype=bool)
    if not op_mask.any():
        return sustained

    datetime_col = cfg["datetime_col"]
    window_str = anomaly_cfg["rolling_window"]
    drop_pct = anomaly_cfg["rolling_drop_pct"]
    window_seconds = pd.Timedelta(window_str).total_seconds()
    interval_seconds = cfg["interval_minutes"] * 60
    min_periods = max(1, math.ceil((window_seconds / interval_seconds) / 2))

    group_cols = [
        c for c in (
            "source_file", cfg.get("plant_col"), cfg.get("asset_id_col")
        )
        if c and c in work.columns
    ]

    op_work = work.loc[op_mask].copy()
    op_work["_shortfall"] = (
        (expected.loc[op_mask] - actual.loc[op_mask]) / expected.loc[op_mask]
    )

    groups = (
        [(_, grp) for _, grp in op_work.groupby(group_cols, sort=False)]
        if group_cols else [(None, op_work)]
    )

    for _, grp in groups:
        ts_mean = grp.groupby(datetime_col, sort=True)["_shortfall"].mean()
        ts_index = pd.DatetimeIndex(ts_mean.index)
        ts_series = pd.Series(ts_mean.to_numpy(dtype=float), index=ts_index)
        roll_mean = ts_series.rolling(
            window_str, min_periods=min_periods
        ).mean()
        flagged_ts = ts_index[roll_mean.to_numpy() > drop_pct]
        if len(flagged_ts) > 0:
            flagged_mask = pd.DatetimeIndex(grp[datetime_col]).isin(flagged_ts)
            sustained.loc[grp.index[flagged_mask]] = True

    return sustained


def _detect_power_curve_residual(
    work: pd.DataFrame,
    cfg: dict,
    anomaly_cfg: dict,
    results: dict[str, pd.DataFrame] | None,
) -> pd.DataFrame:
    """
    Run power-curve residual anomaly detection for wind/hydro schemas.

    Parameters:
        work (pd.DataFrame): copied SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        anomaly_cfg (dict): anomaly config sub-dict
        results (dict[str, pd.DataFrame] | None): optional analyse results

    Returns:
        pd.DataFrame: flagged rows with anomaly metrics

    Assumptions:
        - work is non-empty and already cleaned
    """
    primary_col = cfg["primary_power_col"]
    actual = work[primary_col].astype(float)
    expected = _expected_from_curve_or_ref(work, cfg, results)
    min_primary = cfg["min_primary"]

    min_sec = anomaly_cfg.get("curtailment_min_secondary")
    if min_sec is not None:
        active_resource = work[cfg["secondary_col"]].astype(float) >= min_sec
    else:
        active_resource = (
            work[cfg["reference_col"]].astype(float) > cfg["min_reference"]
        )

    curtailment_mask = (
        (actual <= min_primary) & active_resource & (expected > min_primary)
    )
    op_mask = (
        (actual > min_primary) & (expected >= anomaly_cfg["min_expected_kw"])
    )

    point_under_mask, point_over_mask = _mad_residual_masks(
        actual, expected, op_mask, anomaly_cfg
    )
    sustained_mask = _sustained_underperformance_mask(
        work, actual, expected, op_mask, cfg, anomaly_cfg
    )

    any_flag = (
        curtailment_mask | point_under_mask | point_over_mask | sustained_mask
    )
    if not any_flag.any():
        return pd.DataFrame()

    labels = np.select(
        [
            curtailment_mask[any_flag],
            point_under_mask[any_flag],
            point_over_mask[any_flag],
            sustained_mask[any_flag],
        ],
        [
            config.ANOMALY_TYPE_CURTAILMENT,
            config.ANOMALY_TYPE_POINT_UNDER,
            config.ANOMALY_TYPE_POINT_OVER,
            config.ANOMALY_TYPE_SUSTAINED_UNDER,
        ],
        default="",
    )

    flagged = work.loc[any_flag].copy()
    exp_flagged = expected.loc[any_flag]
    act_flagged = actual.loc[any_flag]
    interval_hours = cfg["interval_minutes"] / 60.0

    flagged["expected_power"] = exp_flagged
    flagged["anomaly_type"] = labels
    flagged["deviation"] = act_flagged - exp_flagged
    flagged["lost_energy_kwh"] = (
        np.maximum(0.0, exp_flagged - act_flagged) * interval_hours
    )
    return flagged


def _detect_inverter_peer(
    work: pd.DataFrame,
    cfg: dict,
    anomaly_cfg: dict,
    results: dict[str, pd.DataFrame] | None,
) -> pd.DataFrame:
    """
    Run cross-inverter peer anomaly detection and optional plant-wide
    irradiance residual detection for solar schemas.

    Parameters:
        work (pd.DataFrame): copied SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        anomaly_cfg (dict): anomaly config sub-dict
        results (dict[str, pd.DataFrame] | None): optional analyse results

    Returns:
        pd.DataFrame: combined peer and plant-wide flagged rows

    Assumptions:
        - work contains plant_col and asset_id_col from anomaly_cfg
    """
    datetime_col = cfg["datetime_col"]
    primary_col = cfg["primary_power_col"]
    plant_col = anomaly_cfg["plant_col"]
    min_primary = cfg["min_primary"]
    interval_hours = cfg["interval_minutes"] / 60.0

    peer_group_cols = [
        c for c in ("source_file", plant_col, datetime_col) if c in work.columns
    ]
    asset_id_col = anomaly_cfg.get("asset_id_col")
    if asset_id_col and asset_id_col in work.columns:
        peer_count = work.groupby(peer_group_cols)[asset_id_col].transform(
            "nunique"
        )
        per_inv = (
            work.groupby([*peer_group_cols, asset_id_col], as_index=False)[
                primary_col
            ]
            .mean()
        )
        group_med = (
            per_inv.groupby(peer_group_cols)[primary_col]
            .median()
            .rename("_peer_median")
        )
        peer_median = (
            work[peer_group_cols]
            .merge(group_med, on=peer_group_cols, how="left")["_peer_median"]
        )
        peer_median.index = work.index
    else:
        grouped_primary = work.groupby(peer_group_cols)[primary_col]
        peer_count = grouped_primary.transform("count")
        peer_median = grouped_primary.transform("median")

    actual = work[primary_col].astype(float)
    eligible = (
        (peer_count >= anomaly_cfg["min_peers"])
        & (peer_median >= anomaly_cfg["min_peer_median_kw"])
    )
    offline_mask = eligible & (actual <= min_primary)
    peer_under_mask = (
        eligible
        & (actual > min_primary)
        & (actual < (1.0 - anomaly_cfg["peer_underperf_pct"]) * peer_median)
    )
    peer_any = offline_mask | peer_under_mask

    frames: list[pd.DataFrame] = []
    if peer_any.any():
        peer_flagged = work.loc[peer_any].copy()
        exp_peer = peer_median.loc[peer_any].astype(float)
        act_peer = actual.loc[peer_any]
        peer_flagged["expected_power"] = exp_peer
        peer_flagged["anomaly_type"] = np.where(
            offline_mask.loc[peer_any],
            config.ANOMALY_TYPE_INVERTER_OFFLINE,
            config.ANOMALY_TYPE_PEER_UNDER,
        )
        peer_flagged["deviation"] = act_peer - exp_peer
        peer_flagged["lost_energy_kwh"] = (
            np.maximum(0.0, exp_peer - act_peer) * interval_hours
        )
        frames.append(peer_flagged)

    if anomaly_cfg.get("irradiance_residual"):
        peer_keys = set(
            work.loc[peer_any, peer_group_cols].itertuples(index=False, name=None)
        )
        plant_flagged = _detect_plant_irradiance_residuals(
            work, cfg, anomaly_cfg, results, peer_keys, peer_group_cols
        )
        if not plant_flagged.empty:
            frames.append(plant_flagged)

    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _expected_plant_ac_from_irradiance(
    plant_group: pd.DataFrame,
    primary_col: str,
    reference_col: str,
    min_primary: float,
    bin_width: float,
    min_samples: int,
) -> pd.Series | None:
    """
    Estimate expected plant AC power from irradiance-binned operational
    plant AC power, falling back to median AC/irradiance slope when
    fewer than two sufficient irradiance bins exist.

    Parameters:
        plant_group (pd.DataFrame): daylight intervals for a single plant
        primary_col (str): primary AC power column name
        reference_col (str): irradiance column name
        min_primary (float): minimum operational AC threshold
        bin_width (float): irradiance bin width in W/m2
        min_samples (int): minimum operational samples per bin

    Returns:
        pd.Series | None: expected plant AC power aligned with
            plant_group.index, or None if no operational intervals exist

    Assumptions:
        - plant_group contains only daylight intervals above min_irradiance
    """
    op_mask = plant_group[primary_col] > min_primary
    op_rows = plant_group.loc[op_mask]
    if op_rows.empty:
        return None

    g_op = op_rows[reference_col].astype(float)
    ac_op = op_rows[primary_col].astype(float)
    bin_idx = np.floor(g_op / bin_width)
    binned = (
        pd.DataFrame({"bin_idx": bin_idx, "ac": ac_op})
        .groupby("bin_idx", as_index=True)
        .agg(mean_ac=("ac", "mean"), count=("ac", "count"))
    )
    sufficient = binned[binned["count"] >= min_samples]
    g_all = plant_group[reference_col].to_numpy(dtype=float)

    if len(sufficient) >= 2:
        midpoints = (sufficient.index.to_numpy(dtype=float) + 0.5) * bin_width
        powers = sufficient["mean_ac"].to_numpy(dtype=float)
        order = np.argsort(midpoints)
        expected = np.interp(g_all, midpoints[order], powers[order], left=0.0)
    else:
        ratio_med = float((ac_op / g_op).median())
        expected = g_all * ratio_med

    return pd.Series(expected, index=plant_group.index, dtype=float)


def _detect_plant_irradiance_residuals(
    work: pd.DataFrame,
    cfg: dict,
    anomaly_cfg: dict,
    results: dict[str, pd.DataFrame] | None,
    peer_keys: set[tuple],
    peer_group_cols: list[str],
) -> pd.DataFrame:
    """
    Detect plant-wide curtailment or irradiance-residual outliers for
    schemas enabling irradiance_residual, skipping peer-flagged intervals.

    Parameters:
        work (pd.DataFrame): copied SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        anomaly_cfg (dict): anomaly config sub-dict
        results (dict[str, pd.DataFrame] | None): optional analyse results
        peer_keys (set[tuple]): (source_file?, plant, timestamp) tuples
            already flagged by inverter_peer
        peer_group_cols (list[str]): grouping key columns matching peer_keys

    Returns:
        pd.DataFrame: flagged plant-wide rows with asset_id_col set to
            config.ANOMALY_PLANT_ASSET_LABEL

    Assumptions:
        - reference_col holds irradiance in W/m2
    """
    datetime_col = cfg["datetime_col"]
    primary_col = cfg["primary_power_col"]
    reference_col = cfg["reference_col"]
    plant_col = anomaly_cfg["plant_col"]
    asset_id_col = anomaly_cfg["asset_id_col"]
    min_primary = cfg["min_primary"]
    interval_hours = cfg["interval_minutes"] / 60.0

    use_cached_plant = (
        results is not None
        and "plant_summary" in results
        and results["plant_summary"] is not None
        and not results["plant_summary"].empty
        and "source_file" not in work.columns
    )
    if use_cached_plant:
        plant_df = results["plant_summary"].reset_index(drop=True).copy()
    else:
        plant_df = (
            work.groupby(peer_group_cols, as_index=False)
            .agg({primary_col: "sum", reference_col: "mean"})
        )

    daylight = plant_df[
        plant_df[reference_col].notna()
        & (plant_df[reference_col] > anomaly_cfg["min_irradiance"])
    ].copy()
    if daylight.empty:
        return pd.DataFrame()

    plant_split_cols = [
        c for c in ("source_file", plant_col) if c in daylight.columns
    ]
    flagged_parts: list[pd.DataFrame] = []

    for _, p_grp in daylight.groupby(plant_split_cols, sort=False):
        expected = _expected_plant_ac_from_irradiance(
            p_grp,
            primary_col=primary_col,
            reference_col=reference_col,
            min_primary=min_primary,
            bin_width=anomaly_cfg["irradiance_bin_width"],
            min_samples=anomaly_cfg["irradiance_min_samples"],
        )
        if expected is None:
            continue

        not_peer_flagged = pd.Series(
            [
                key not in peer_keys
                for key in p_grp[peer_group_cols].itertuples(
                    index=False, name=None
                )
            ],
            index=p_grp.index,
            dtype=bool,
        )
        actual = p_grp[primary_col].astype(float)
        curtailment_mask = (
            not_peer_flagged
            & (actual <= min_primary)
            & (expected > min_primary)
        )
        op_mask = (
            not_peer_flagged
            & (actual > min_primary)
            & (expected >= anomaly_cfg["min_expected_kw"])
        )
        point_under, point_over = _mad_residual_masks(
            actual, expected, op_mask, anomaly_cfg
        )
        any_flag = curtailment_mask | point_under | point_over
        if not any_flag.any():
            continue

        labels = np.select(
            [
                curtailment_mask[any_flag],
                point_under[any_flag],
                point_over[any_flag],
            ],
            [
                config.ANOMALY_TYPE_CURTAILMENT,
                config.ANOMALY_TYPE_POINT_UNDER,
                config.ANOMALY_TYPE_POINT_OVER,
            ],
            default="",
        )
        part = p_grp.loc[any_flag].copy()
        exp_f = expected.loc[any_flag]
        act_f = actual.loc[any_flag]

        part[asset_id_col] = config.ANOMALY_PLANT_ASSET_LABEL
        part["expected_power"] = exp_f
        part["anomaly_type"] = labels
        part["deviation"] = act_f - exp_f
        part["lost_energy_kwh"] = (
            np.maximum(0.0, exp_f - act_f) * interval_hours
        )
        keep_cols = [
            c for c in (
                datetime_col,
                "source_file",
                plant_col,
                asset_id_col,
                primary_col,
                "expected_power",
                "anomaly_type",
                "deviation",
                "lost_energy_kwh",
            )
            if c in part.columns
        ]
        flagged_parts.append(part[keep_cols])

    if not flagged_parts:
        return pd.DataFrame()
    return pd.concat(flagged_parts, ignore_index=True)


def _print_detect_summary(
    result: pd.DataFrame,
    log: Callable[[str], None] | None = None,
) -> None:
    """
    Emit a concise [DETECT] summary line with total flagged count,
    estimated lost energy, and breakdown by plain-English fault label.

    Parameters:
        result (pd.DataFrame): output DataFrame from detect()
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        None

    Assumptions:
        - result contains 'anomaly_type' and 'lost_energy_kwh' columns
    """
    emit = print if log is None else log
    if result.empty:
        emit("[DETECT] 0 anomalies flagged (0.0 kWh estimated lost energy)")
        return

    lost_kwh = float(result["lost_energy_kwh"].sum())
    if lost_kwh >= config.ANOMALY_MWH_THRESHOLD_KWH:
        lost_str = f"{lost_kwh / 1000.0:,.1f} MWh"
    else:
        lost_str = f"{lost_kwh:,.1f} kWh"

    counts = result["anomaly_type"].value_counts()
    ordered_keys = [
        k for k in config.ANOMALY_TYPE_LABELS if k in counts.index
    ] + sorted(k for k in counts.index if k not in config.ANOMALY_TYPE_LABELS)
    breakdown = ", ".join(
        f"{int(counts[k]):,} {config.ANOMALY_TYPE_LABELS.get(k, str(k))}"
        for k in ordered_keys
    )
    emit(
        f"[DETECT] {len(result):,} anomalies flagged "
        f"({lost_str} estimated lost energy: {breakdown})"
    )
