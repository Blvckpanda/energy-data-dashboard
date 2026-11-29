"""
analyse.py

Owns all analytical computations for the pipeline.
Accepts a clean DataFrame from clean.py and returns a named dict
of result DataFrames covering summary statistics, power curve
efficiency, time-series aggregations, and distribution analysis.
Schemas whose registry entry sets power_curve_bin_width additionally
get a measured power curve on IEC 61400-12-1-style fixed-width bins.

Schema-aware: column names, ratios, and the distribution analysis
come from config.SCHEMA_REGISTRY. Dispatch keys off registry values
(never schema names), so a new schema needs only a registry entry.

No files are written by this module. No output is produced.
All results are returned in memory for use by visualise.py
and export.py.
"""

import math
from collections.abc import Callable

import pandas as pd

import config


def analyse(
    df: pd.DataFrame,
    schema: str,
    log: Callable[[str], None] | None = None,
) -> dict[str, pd.DataFrame]:
    """
    Run all analytical computations on a clean SCADA DataFrame.

    Parameters:
        df (pd.DataFrame): clean DataFrame from clean.clean().
                           Must have datetime64 dtype on the datetime
                           column and float64 on all numeric columns.
        schema (str): a schema name from config.SCHEMA_REGISTRY —
                      selects column config from
                      config.SCHEMA_REGISTRY
        log (Callable[[str], None] | None): optional message sink for
            stage notices. Defaults to print when None.

    Returns:
        dict[str, pd.DataFrame]: named results with keys:
            'stats'        — summary statistics
            'efficiency'   — per-row efficiency/conversion ratio
            'monthly'      — monthly mean primary power
            'daily'        — daily total primary power
            'daily_mean'   — daily mean primary power (anomaly
                             timeline baseline, same units as the
                             raw rows plotted over it)
            'distribution' — schema-specific distribution analysis
            'power_curve'  — measured power curve on IEC 61400-12-1-
                             style bins (only when the schema's
                             registry entry sets power_curve_bin_width)
            'plant_summary' — plant-interval aggregation with summed
                             power, mean irradiance and inverter count
                             (only when the registry sets plant_col)
            'performance_ratio' — capacity-normalized ratio (only when
                             the registry sets a documented
                             nameplate_kw; otherwise absent)

    Assumptions:
        - datetime column is dtype datetime64 (required for resampling)
        - All numeric columns are dtype float64
        - Input DataFrame is not modified in place
    """
    cfg = config.SCHEMA_REGISTRY[schema]
    results = {
        "stats":        _compute_stats(df, cfg),
        "efficiency":   _compute_efficiency(df, cfg, log=log),
        "monthly":      _compute_monthly(df, cfg),
        "daily":        _compute_daily(df, cfg),
        "daily_mean":   _compute_daily_mean(df, cfg),
        "distribution": _compute_distribution(df, cfg),
    }
    # Registry-driven: a schema opts into the measured power curve by
    # declaring a bin width — no schema-name branch here.
    if "power_curve_bin_width" in cfg:
        results["power_curve"] = _compute_power_curve(df, cfg, log=log)
    # Plant-level aggregation is opt-in for multi-asset schemas. The
    # capacity-normalized ratio is computed only when a documented
    # nameplate is present; otherwise no standard-based claim exists.
    if "plant_col" in cfg:
        results["plant_summary"] = _compute_plant_summary(df, cfg, log=log)
        performance_ratio = _compute_performance_ratio(
            results["plant_summary"], cfg, log=log
        )
        if performance_ratio is not None:
            results["performance_ratio"] = performance_ratio
    return results


def _compute_stats(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """
    Compute descriptive statistics for primary and secondary columns.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        pd.DataFrame: describe() output for the primary and secondary
                      columns. Index is statistic name.
    """
    return df[[cfg["primary_power_col"], cfg["secondary_col"]]].describe()


def efficiency_columns(cfg: dict) -> list[str]:
    """
    Return the efficiency DataFrame's column order for a schema.

    Delegates to config.efficiency_columns(cfg), the canonical shared
    registry-contract helper used by both analyse.py and export.py
    without lateral imports. Kept here to preserve the existing
    public contract for direct callers and tests.

    Parameters:
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        list[str]: unique column names in report order

    Assumptions:
        - cfg contains the required keys defined by config.efficiency_columns
    """
    return config.efficiency_columns(cfg)


def _compute_efficiency(
    df: pd.DataFrame,
    cfg: dict,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """
    Compute per-row efficiency or conversion ratio.

    The ratio is primary_power_col / reference_col, with the column
    choice and exclusion thresholds coming from the schema registry.

    Non-operational rows (reference <= min_reference or
    primary <= min_primary) are excluded before calculation.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        pd.DataFrame: operational rows only, with an additional
                      ratio column named per cfg['ratio_name'].
    """
    emit = print if log is None else log
    total_rows = len(df)

    operational = df[
        (df[cfg["reference_col"]] > cfg["min_reference"]) &
        (df[cfg["primary_power_col"]] > cfg["min_primary"])
    ].copy()

    excluded = total_rows - len(operational)
    emit(
        f"[ANALYSE] {excluded:,} rows excluded from {cfg['ratio_name']} "
        f"(zero reference or non-positive output)"
    )

    operational[cfg["ratio_name"]] = (
        operational[cfg["primary_power_col"]] /
        operational[cfg["reference_col"]]
    )

    return operational[config.efficiency_columns(cfg)]


def _compute_power_curve(
    df: pd.DataFrame,
    cfg: dict,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """
    Build the measured power curve on IEC 61400-12-1-style bins.

    Operational readings (the same exclusion rule _compute_efficiency
    applies) are grouped into fixed-width bins of the secondary column
    — the wind speed, binned at 0.5 m/s per the standard's convention
    — and each bin's mean output forms the measured curve.

    Deviations from a full IEC 61400-12-1 measurement campaign are
    disclosed rather than hidden: the source is pre-aggregated SCADA
    data (10-minute rows), not raw sampled signals; the operational
    filter replaces the standard's full data-validation criteria; and
    no per-bin uncertainty quantification is attempted. The
    'sufficient' column flags bins with at least
    power_curve_min_samples samples — three 10-minute rows approximate
    the 30 minutes of data the standard expects per bin.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame
        cfg (dict): schema config; needs power_curve_bin_width and
                    power_curve_min_samples
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        pd.DataFrame: one row per non-empty bin, indexed by the
                      bin interval ({secondary_col}_bin), with columns
                      mean_secondary, mean_primary, mean_reference,
                      count (int64), sufficient (bool)
    """
    emit = print if log is None else log
    bin_width = cfg["power_curve_bin_width"]
    min_samples = cfg["power_curve_min_samples"]
    secondary = cfg["secondary_col"]

    # Same operational-row exclusion _compute_efficiency applies, so
    # every analysis surface describes the same rows
    operational = df[
        (df[cfg["reference_col"]] > cfg["min_reference"]) &
        (df[cfg["primary_power_col"]] > cfg["min_primary"])
    ]

    if operational.empty:
        emit("[ANALYSE] Measured power curve: no operational rows to bin")
        return pd.DataFrame(
            columns=["mean_secondary", "mean_primary",
                     "mean_reference", "count", "sufficient"],
        )

    # IEC 61400-12-1:2022 centred bins [v - width/2, v + width/2) centred
    # on integer multiples of bin_width (0.0, 0.5, 1.0, ..., top_centre)
    half = bin_width / 2.0
    max_ws = float(operational[secondary].max())
    top_idx = math.ceil((max_ws + half) / bin_width)
    edges = [round(i * bin_width - half, 10) for i in range(top_idx + 2)]

    binned = pd.cut(operational[secondary], bins=edges, right=False)
    curve = operational.groupby(binned, observed=False).agg(
        mean_secondary=(secondary, "mean"),
        mean_primary=(cfg["primary_power_col"], "mean"),
        mean_reference=(cfg["reference_col"], "mean"),
        count=(secondary, "size"),
    )
    curve = curve[curve["count"] > 0]
    curve.index.name = f"{secondary}_bin"
    curve["sufficient"] = curve["count"] >= min_samples

    sufficient = int(curve["sufficient"].sum())
    emit(
        f"[ANALYSE] Measured power curve: {len(curve)} bins of "
        f"{bin_width:g} {cfg['secondary_label'].split()[-1]}; "
        f"{sufficient} meet the data-sufficiency minimum "
        f"({min_samples}+ samples)"
    )
    return curve


def _compute_plant_summary(
    df: pd.DataFrame,
    cfg: dict,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame:
    """
    Aggregate inverter rows to one row per plant interval.

    Power columns are summed across inverters, irradiance is averaged
    across sensor rows (analyse receives one already), and the number
    of reporting inverters is counted so under-populated intervals are
    visible. The normalized output is computed from summed plant power
    over mean plant irradiance, not as an average of per-inverter
    ratios, so a plant with more inverters cannot be down-weighted.

    Parameters:
        df (pd.DataFrame): clean, joined DataFrame
        cfg (dict): schema config; needs plant_col, asset_id_col,
                    primary_power_col, secondary_col, reference_col
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        pd.DataFrame: plant, timestamp, summed power columns, mean
                      reference, inverter_count, and the ratio column
                      (NaN where the threshold excludes the interval)
    """
    emit = print if log is None else log
    plant_col = cfg["plant_col"]
    datetime_col = cfg["datetime_col"]
    primary = cfg["primary_power_col"]
    secondary = cfg["secondary_col"]
    reference = cfg["reference_col"]
    asset_id = cfg["asset_id_col"]

    agg_spec: dict[str, str] = {
        primary: "sum",
        secondary: "sum",
        reference: "mean",
        asset_id: "nunique",
    }
    for measure_col in cfg.get("weather_measure_columns", []):
        if measure_col not in agg_spec and measure_col in df.columns:
            agg_spec[measure_col] = "mean"

    plant = df.groupby([plant_col, datetime_col], as_index=False).agg(agg_spec)
    plant = plant.rename(columns={asset_id: "inverter_count"})

    usable = (
        (plant[reference] > cfg["min_reference"]) &
        (plant[primary] > cfg["min_primary"])
    )
    plant[cfg["ratio_name"]] = (
        plant[primary] / plant[reference]
    ).where(usable)

    modal_inverters = (
        int(plant["inverter_count"].mode().iloc[0]) if len(plant) else 0
    )
    below_modal = int((plant["inverter_count"] < modal_inverters).sum())
    emit(
        f"[ANALYSE] Plant summary: {len(plant):,} plant intervals across "
        f"{plant[plant_col].nunique():,} plant(s); {below_modal:,} with "
        f"fewer than the modal {modal_inverters} inverters"
    )
    emit(
        f"[ANALYSE] {int((~usable).sum()):,} plant intervals excluded "
        f"from {cfg['ratio_name']} (irradiance threshold or "
        "non-positive output)"
    )

    return plant.sort_values([plant_col, datetime_col]).reset_index(drop=True)


def _compute_performance_ratio(
    plant_summary: pd.DataFrame,
    cfg: dict,
    log: Callable[[str], None] | None = None,
) -> pd.DataFrame | None:
    """
    Compute the capacity-normalized performance ratio when a nameplate
    is documented.

    The result is deliberately gated: without a positive nameplate_kw
    in the registry this returns None and the analysis produces no
    capacity-normalized metric. The formula is AC power divided by
    (nameplate x irradiance / 1000), matching the plant interval
    definition. It is not reported for solar_weather today because the
    source dataset documents no nameplate capacity.

    Parameters:
        plant_summary (pd.DataFrame): result of _compute_plant_summary
        cfg (dict): schema config; nameplate_kw may be None
        log (Callable[[str], None] | None): optional message sink;
            defaults to print when None

    Returns:
        pd.DataFrame | None: plant, timestamp, nameplate_kw and
            performance_ratio, or None when no documented nameplate
            is configured
    """
    emit = print if log is None else log
    nameplate = cfg.get("nameplate_kw")
    if (
        isinstance(nameplate, bool) or
        not isinstance(nameplate, (int, float)) or
        nameplate <= 0
    ):
        return None

    plant_col = cfg["plant_col"]
    datetime_col = cfg["datetime_col"]
    primary = cfg["primary_power_col"]
    reference = cfg["reference_col"]

    usable = (
        (plant_summary[reference] > cfg["min_reference"]) &
        (plant_summary[primary] > cfg["min_primary"])
    )
    result = plant_summary[[plant_col, datetime_col]].copy()
    result["nameplate_kw"] = float(nameplate)
    result["performance_ratio"] = (
        plant_summary[primary] /
        (float(nameplate) * plant_summary[reference] / 1000.0)
    ).where(usable)

    emit(
        f"[ANALYSE] Performance ratio enabled with documented nameplate "
        f"{float(nameplate):,.1f} kW"
    )
    return result


def _compute_monthly(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """
    Resample primary power to monthly mean.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame with datetime64
                           datetime column
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        pd.DataFrame: monthly mean primary power.
                      DatetimeIndex at month-start frequency ('MS').
    """
    return (
        df.set_index(cfg["datetime_col"])[cfg["primary_power_col"]]
        .resample("MS")
        .mean()
        .to_frame()
    )


def _compute_daily(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """
    Resample primary power to daily total energy in kWh.

    Converts interval power readings (kW) to interval energy (kWh) using
    the schema's interval_minutes / 60 before summing per calendar day.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame with datetime64
                           datetime column
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        pd.DataFrame: daily total energy (kWh).
                      DatetimeIndex at day frequency ('D').
    """
    hours_per_interval = cfg["interval_minutes"] / 60.0
    return (
        (
            df.set_index(cfg["datetime_col"])[cfg["primary_power_col"]]
            .resample("D")
            .sum()
            * hours_per_interval
        )
        .to_frame()
    )


def _compute_daily_mean(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """
    Resample primary power to daily mean.

    Mirrors _compute_monthly at day frequency. The anomaly timeline
    chart plots this series instead of daily totals so instantaneous
    anomaly points share the same units and magnitude as the line
    they are drawn over.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame with datetime64
                           datetime column
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        pd.DataFrame: daily mean primary power.
                      DatetimeIndex at day frequency ('D').
    """
    return (
        df.set_index(cfg["datetime_col"])[cfg["primary_power_col"]]
        .resample("D")
        .mean()
        .to_frame()
    )


def _compute_distribution(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """
    Compute the schema's distribution analysis, dispatched on the
    registry's distribution kind — not on the schema name.

    Kinds:
        "bins"       — frequency count of a numeric column across
                       fixed bin edges (e.g. wind-direction compass
                       segments, hydro flow-rate bands)
        "group_mean" — mean and count of one value column grouped by
                       another (e.g. AC power per inverter)

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        pd.DataFrame: distribution results
    """
    spec = cfg["distribution"]
    if spec["kind"] == "bins":
        return _compute_binned_distribution(df, spec)
    return _compute_group_mean_distribution(df, spec)


def _compute_binned_distribution(
    df: pd.DataFrame, spec: dict
) -> pd.DataFrame:
    """
    Frequency count of a numeric column across fixed bins.

    Uses explicit bin edges when declared in spec['edges'] (for example
    0-360° compass sectors) so bins never drift to observed min/max;
    otherwise cuts into spec['bins'] equal-width intervals.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame
        spec (dict): distribution spec with 'col', 'bins', and optional
                     'edges' keys

    Returns:
        pd.DataFrame: frequency count per bin.
                      Index: bin interval labels.
                      Column: 'count' (int64).
                      One row per bin.
    """
    bin_spec = spec.get("edges", spec["bins"])
    bins = pd.cut(
        df[spec["col"]],
        bins=bin_spec,
        right=True,
        include_lowest=True,
    )
    result = bins.value_counts(sort=False).to_frame(name="count")
    result.index.name = f"{spec['col']}_bin"
    return result


def _compute_group_mean_distribution(
    df: pd.DataFrame, spec: dict
) -> pd.DataFrame:
    """
    Mean and count of a value column per group of a grouping column.

    Parameters:
        df (pd.DataFrame): clean SCADA DataFrame
        spec (dict): distribution spec with 'group_col' and
                     'value_col' keys

    Returns:
        pd.DataFrame: index=group values, columns=['mean', 'count']
    """
    return (
        df.groupby(spec["group_col"])[spec["value_col"]]
        .agg(["mean", "count"])
    )
