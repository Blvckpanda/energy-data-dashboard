"""
narrative.py

Owns the shared summary content consumed by both exporters:
the narrative paragraph and the headline-statistics rows.
Produces plain-English output from real computed
analysis values, so the Excel and HTML reports can
never drift apart in what they claim.

Fully registry-driven: hours per row come from the schema's
interval_minutes, and the notable-pattern sentence dispatches on
the distribution kind — adding a schema requires no changes here.

No files are written. No side effects.
"""

from typing import Any

import pandas as pd

import config


def build_headline_stats(
    results: dict,
    clean_df: pd.DataFrame,
    cfg: dict,
    run_ids: list[str] | None = None,
) -> list[tuple[str, float | int]]:
    """
    Build the headline-statistics rows shared by both exporters.

    One definition of the report's headline table: labels are
    registry-driven plain English, values are raw numbers (the
    ratio row is already scaled to percent). Each renderer applies
    its own formatting; the row set and order are identical in
    both report formats. Batch runs append a Source Files Processed
    row equal to the number of run IDs.

    Parameters:
        results (dict): analysis results dict; needs 'stats' and
                        'efficiency'
        clean_df (pd.DataFrame): the clean DataFrame for this run
        cfg (dict): schema config from config.SCHEMA_REGISTRY
        run_ids (list[str] | None): normalised run IDs; more than
            one marks a batch run and adds the source-file count row

    Returns:
        list[tuple[str, float | int]]: (label, value) pairs in
            report order
    """
    stats = results["stats"]
    efficiency_df = results["efficiency"]
    primary = cfg["primary_power_col"]
    secondary = cfg["secondary_col"]

    # Plant-level metrics (when the schema produces them) are the
    # headline; the per-inverter table remains a separate report sheet.
    ratio_df = results.get("plant_summary", efficiency_df)
    ratio_values = ratio_df[cfg["ratio_name"]].dropna()
    ratio_mean = float(ratio_values.mean()) if len(ratio_values) else float("nan")
    if cfg.get("ratio_is_percent", True):
        ratio_mean = round(ratio_mean * 100, 2)
    else:
        ratio_mean = round(ratio_mean, 3)

    op_mean = (
        round(float(efficiency_df[primary].mean()), 2)
        if not efficiency_df.empty
        else float("nan")
    )

    anomalies_df = results.get("anomalies", pd.DataFrame())
    anomaly_count = int(len(anomalies_df))
    lost_kwh = _anomaly_lost_energy_kwh(anomalies_df)
    if lost_kwh >= config.ANOMALY_MWH_THRESHOLD_KWH:
        lost_row = ("Estimated Lost Energy (MWh)", round(lost_kwh / 1000.0, 2))
    else:
        lost_row = ("Estimated Lost Energy (kWh)", round(lost_kwh, 2))

    rows: list[tuple[str, float | int]] = [
        (f"Mean {cfg['primary_label']}", round(float(stats.loc["mean", primary]), 2)),
        (f"Operational Mean {cfg['primary_label']}", op_mean),
        (f"Max {cfg['primary_label']}", round(float(stats.loc["max", primary]), 2)),
        (f"Std Dev {cfg['primary_label']}", round(float(stats.loc["std", primary]), 2)),
        (f"Mean {cfg['secondary_label']}", round(float(stats.loc["mean", secondary]), 2)),
        (f"Max {cfg['secondary_label']}", round(float(stats.loc["max", secondary]), 2)),
        (f"Mean {cfg['ratio_label']}", ratio_mean),
        ("Total Rows Analysed", len(efficiency_df)),
        ("Rows Excluded from Analysis",
         len(clean_df) - len(efficiency_df)),
        ("Anomalies Flagged", anomaly_count),
        lost_row,
    ]
    # Defensive normalisation: a bare string is a single run's ID
    ids = [run_ids] if isinstance(run_ids, str) else list(run_ids or [])
    if len(ids) > 1:
        rows.append(("Source Files Processed", len(ids)))
    return rows


def _anomaly_lost_energy_kwh(anomalies_df: pd.DataFrame | None) -> float:
    """
    Sum non-negative estimated lost energy (kWh) from detected anomalies.

    Parameters:
        anomalies_df (pd.DataFrame | None): output of detect.detect()

    Returns:
        float: total estimated lost energy in kWh (0.0 when empty or absent)

    Assumptions:
        - lost_energy_kwh column holds non-negative numeric kWh values
    """
    if (
        anomalies_df is None
        or anomalies_df.empty
        or "lost_energy_kwh" not in anomalies_df.columns
    ):
        return 0.0
    return float(anomalies_df["lost_energy_kwh"].sum())


def plant_summary_headers(cfg: dict) -> dict:
    """
    Plain-English headers for the plant-interval summary.

    Shared by the Excel sheet and the HTML table so the two report
    formats cannot disagree on labels.

    Parameters:
        cfg (dict): schema config; must set plant_col and asset_id_col

    Returns:
        dict: mapping of plant_summary columns to display headers
    """
    headers = {
        cfg["plant_col"]:           cfg["display_names"].get(
            cfg["plant_col"], "Plant ID"
        ),
        cfg["datetime_col"]:        "Timestamp",
        cfg["primary_power_col"]:   cfg["primary_label"],
        cfg["secondary_col"]:       cfg["secondary_label"],
        cfg["reference_col"]:       cfg["display_names"].get(
            cfg["reference_col"], cfg["reference_col"]
        ),
    }
    for measure_col in cfg.get("weather_measure_columns", []):
        if measure_col not in headers:
            headers[measure_col] = cfg["display_names"].get(
                measure_col, measure_col
            )
    headers["inverter_count"] = "Inverters Reporting"
    headers[cfg["ratio_name"]] = cfg["ratio_label"]
    return headers


def power_curve_bin_header(cfg: dict) -> str:
    """
    Plain-English header for the measured power curve's bin column,
    derived from the registry's secondary label (e.g. wind speed
    "Wind Speed (m/s)" → "Wind Speed Bin (m/s)").

    Shared by both exporters so the Excel sheet and the HTML section
    cannot disagree on the label.

    Parameters:
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: header for the bin column
    """
    base = cfg["secondary_label"].split(" (")[0]
    unit = cfg["secondary_label"].rsplit("(", 1)[-1].rstrip(")")
    return f"{base} Bin ({unit})"


def power_curve_headers(cfg: dict) -> dict:
    """
    Plain-English headers for the measured power curve's data
    columns — one definition consumed by both exporters (the bin
    column header comes from power_curve_bin_header).

    Parameters:
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        dict: mapping of power-curve DataFrame columns to headers
    """
    reference_display = cfg["display_names"].get(
        cfg["reference_col"], cfg["reference_col"]
    )
    return {
        "mean_secondary": f"Mean {cfg['secondary_label']}",
        "mean_primary":   f"Mean {cfg['primary_label']}",
        "mean_reference": f"Mean {reference_display}",
        "count":          "Samples",
        "sufficient":     "Data Sufficient",
    }


def format_kpi_value(
    label: str,
    value: float | int,
    cfg: dict[str, Any],
) -> str:
    """
    Format a headline KPI value for HTML and UI display.

    Parameters:
        label (str): plain-English KPI label from build_headline_stats
        value (float | int): raw numeric statistic value
        cfg (dict[str, Any]): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: formatted KPI display string (percent/decimal ratio,
            thousands-separated integer/float, or em-dash for NaN)

    Assumptions:
        - cfg contains ratio_label and optional ratio_is_percent
    """
    ratio_label = f"Mean {cfg['ratio_label']}"
    if pd.isna(value):
        return "—"
    if label == ratio_label:
        if cfg.get("ratio_is_percent", True):
            return f"{value:.1f}%"
        return f"{value:,.3f}"
    if isinstance(value, int):
        return f"{value:,}"
    if abs(float(value)) >= 1000:
        return f"{value:,.2f}"
    return f"{value:g}"


def format_lost_energy(lost_kwh: float) -> str:
    """
    Format estimated lost energy in kWh or MWh depending on magnitude.

    Parameters:
        lost_kwh (float): total estimated lost energy in kWh

    Returns:
        str: formatted energy string scaled to MWh at or above
            config.ANOMALY_MWH_THRESHOLD_KWH, otherwise kWh

    Assumptions:
        - lost_kwh is a finite numeric value in kWh
    """
    if lost_kwh >= config.ANOMALY_MWH_THRESHOLD_KWH:
        return f"{lost_kwh / 1000.0:,.1f} MWh"
    return f"{lost_kwh:,.1f} kWh"


def quality_log_labels() -> tuple[dict[str, str], dict[str, str]]:
    """
    Return plain-English label maps for data-quality log entries.

    Returns:
        tuple[dict[str, str], dict[str, str]]: (issue_labels, action_labels)
            mapping raw CSV log codes to human-readable descriptions

    Assumptions:
        - Keys match the issue_type and action_taken values written by clean.py
    """
    issue_labels = {
        "duplicate": "duplicate rows",
        "null": "missing values",
        "type_coercion": "non-numeric entries",
        "date_parse_failure": "date parsing failures",
        "alternate_date_format": "alternate registered date format used",
        "scale_plausibility": "implausible AC/DC power ratio",
        "unit_scaling": "explicit DC power scaling applied",
    }
    action_labels = {
        "dropped": "rows dropped",
        "filled_median": "values filled with column median",
        "coerced": "values coerced",
        "flagged": "rows flagged for review",
        "scaled": "values explicitly scaled",
    }
    return issue_labels, action_labels


def summarize_quality_rows(
    quality_rows: list[dict[str, str]],
) -> list[tuple[str, str]]:
    """
    Aggregate filtered quality-log rows into plain-English summary pairs.

    Parameters:
        quality_rows (list[dict[str, str]]): log rows filtered to the
            active run IDs with positive row_count

    Returns:
        list[tuple[str, str]]: sorted (Cleaning Check, Rows Affected)
            display pairs shared by html_export.py and ui/app.py

    Assumptions:
        - Each row contains config.LOG_FIELD_ISSUE_TYPE,
          config.LOG_FIELD_ACTION_TAKEN, and config.LOG_FIELD_ROW_COUNT
    """
    counts: dict[tuple[str, str], int] = {}
    for row in quality_rows:
        key = (
            row[config.LOG_FIELD_ISSUE_TYPE],
            row[config.LOG_FIELD_ACTION_TAKEN],
        )
        counts[key] = counts.get(key, 0) + int(row[config.LOG_FIELD_ROW_COUNT])

    issue_labels, action_labels = quality_log_labels()
    return [
        (
            issue_labels.get(issue, issue),
            f"{count:,} {action_labels.get(action, action)}",
        )
        for (issue, action), count in sorted(counts.items())
    ]


def format_anomaly_types(
    series: pd.Series,
    *,
    na_value: str | None = "Unknown",
) -> pd.Series:
    """
    Map raw anomaly_type codes to plain-English fault category labels.

    Parameters:
        series (pd.Series): series of raw anomaly_type strings
        na_value (str | None): replacement value when an entry is NaN

    Returns:
        pd.Series: series of plain-English fault labels

    Assumptions:
        - series contains string anomaly codes or NaN
    """
    return series.map(
        lambda val: (
            config.ANOMALY_TYPE_LABELS.get(
                str(val), str(val).replace("_", " ").title()
            )
            if pd.notna(val)
            else na_value
        )
    )


def build_fault_breakdown(
    anomalies_df: pd.DataFrame | None,
) -> tuple[int, float, pd.DataFrame]:
    """
    Aggregate detected anomalies into fault-category summary statistics.

    Parameters:
        anomalies_df (pd.DataFrame | None): output of detect.detect()

    Returns:
        tuple[int, float, pd.DataFrame]: total flagged count, total
            estimated lost energy (kWh), and sorted fault-breakdown
            DataFrame shared by html_export.py and ui/app.py

    Assumptions:
        - Non-empty anomalies_df includes anomaly_type, deviation, and
          lost_energy_kwh columns
    """
    if anomalies_df is None or anomalies_df.empty:
        return 0, 0.0, pd.DataFrame()

    total = int(len(anomalies_df))
    total_lost_kwh = _anomaly_lost_energy_kwh(anomalies_df)

    groups: list[tuple[int, str, float, float, float]] = []
    for atype, group in anomalies_df.groupby("anomaly_type", dropna=False):
        key = "" if pd.isna(atype) else str(atype)
        label = config.ANOMALY_TYPE_LABELS.get(
            key, key.replace("_", " ").title() or "Unknown"
        )
        count = int(len(group))
        share_pct = round(count / total * 100.0, 1)
        mean_dev = (
            float(group["deviation"].mean())
            if "deviation" in group.columns and not group["deviation"].isna().all()
            else 0.0
        )
        lost_kwh = (
            float(group["lost_energy_kwh"].sum())
            if "lost_energy_kwh" in group.columns
            else 0.0
        )
        groups.append((count, label, share_pct, mean_dev, lost_kwh))
    groups.sort(key=lambda item: (-item[0], item[1]))

    breakdown_df = pd.DataFrame(
        [
            {
                "Fault Type": label,
                "Intervals Flagged": count,
                "Share (%)": share_pct,
                "Mean Deviation (kW)": round(mean_dev, 1),
                "Estimated Lost Energy (kWh)": round(lost_kwh, 1),
            }
            for count, label, share_pct, mean_dev, lost_kwh in groups
        ]
    )
    return total, total_lost_kwh, breakdown_df


def anomaly_table_headers(cfg: dict[str, Any]) -> dict[str, str]:
    """
    Build plain-English column headers for the Anomaly Report table.

    Shared by export.py and ui/app.py so Excel exports and UI previews
    never disagree on anomaly column names.

    Parameters:
        cfg (dict[str, Any]): schema config from config.SCHEMA_REGISTRY

    Returns:
        dict[str, str]: mapping of anomaly DataFrame columns to display
            headers

    Assumptions:
        - cfg contains datetime_col, primary_power_col, primary_label,
          and display_names
    """
    headers = {
        cfg["datetime_col"]: "Timestamp",
        "source_file": "Source File",
        cfg["primary_power_col"]: cfg["primary_label"],
        "expected_power": "Expected Power (kW)",
        "anomaly_type": "Fault Category",
        "deviation": "Power Deviation (kW)",
        "lost_energy_kwh": "Estimated Lost Energy (kWh)",
    }
    anomaly_cfg = cfg.get("anomaly", {})
    for opt_key in ("plant_col", "asset_id_col"):
        col_name = cfg.get(opt_key) or anomaly_cfg.get(opt_key)
        if col_name:
            headers[col_name] = cfg["display_names"].get(col_name, col_name)
    return headers


def rollup_plant_summary(
    plant_df: pd.DataFrame,
    cfg: dict[str, Any],
) -> pd.DataFrame:
    """
    Aggregate interval-level plant summary rows to a compact daily roll-up.

    Shared by html_export.py and ui/app.py when interval rows exceed
    config.HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS.

    Parameters:
        plant_df (pd.DataFrame): interval-level plant summary DataFrame
        cfg (dict[str, Any]): schema config from config.SCHEMA_REGISTRY

    Returns:
        pd.DataFrame: daily plant summary with plain-English column headers

    Assumptions:
        - cfg defines plant_col, datetime_col, primary_power_col,
          reference_col, ratio_name, interval_minutes, and display_names
        - plant_df[datetime_col] is datetime64
    """
    plant_col = cfg["plant_col"]
    datetime_col = cfg["datetime_col"]
    primary = cfg["primary_power_col"]
    reference = cfg["reference_col"]
    ratio = cfg["ratio_name"]
    hours_per_interval = cfg["interval_minutes"] / 60.0

    work = plant_df.copy()
    work["_date"] = work[datetime_col].dt.date
    daily = work.groupby([plant_col, "_date"], as_index=False).agg(
        daily_energy=(primary, lambda s: float(s.sum()) * hours_per_interval),
        mean_ref=(reference, "mean"),
        peak_inverters=("inverter_count", "max"),
        mean_ratio=(ratio, "mean"),
    )
    return daily.rename(
        columns={
            plant_col: cfg["display_names"].get(plant_col, "Plant ID"),
            "_date": "Date",
            "daily_energy": config.DAILY_ENERGY_LABEL,
            "mean_ref": f"Mean {cfg['display_names'].get(reference, reference)}",
            "peak_inverters": "Peak Inverters Reporting",
            "mean_ratio": f"Mean {cfg['ratio_label']}",
        }
    )


def build_narrative(results: dict, clean_df: pd.DataFrame, schema: str) -> str:
    """
    Build the 3-5 sentence narrative paragraph for the given schema.

    Sentences are assembled from registry-driven fragments: asset
    label, primary metric, ratio label, interval-based operational
    hours, and one notable pattern dispatched on the distribution
    kind. An anomaly sentence is appended when anomalies were
    flagged.

    Parameters:
        results (dict): analysis results from analyse.analyse(),
                        including 'anomalies' from detect.detect()
        clean_df (pd.DataFrame): the clean DataFrame for this run
        schema (str): active schema name in config.SCHEMA_REGISTRY

    Returns:
        str: narrative paragraph text
    """
    cfg = config.SCHEMA_REGISTRY[schema]

    efficiency_df = results["efficiency"]
    stats = results["stats"]
    primary = cfg["primary_power_col"]
    mean_power = float(stats.loc["mean", primary])
    op_mean_power = (
        float(efficiency_df[primary].mean())
        if not efficiency_df.empty
        else float("nan")
    )
    ratio_df = results.get("plant_summary", efficiency_df)
    mean_ratio = ratio_df[cfg["ratio_name"]].mean()
    if cfg.get("hours_from_plant_intervals"):
        # Count only active/usable plant intervals (excludes nighttime
        # and sub-threshold irradiance intervals from operational hours).
        op_count = int(results["plant_summary"][cfg["ratio_name"]].notna().sum())
    else:
        op_count = len(efficiency_df)
    op_hours = _operational_hours(op_count, cfg)

    if pd.isna(mean_ratio):
        ratio_sentence = (
            f"No interval met the reference threshold, so "
            f"{cfg['ratio_label']} is not reported."
        )
    elif cfg.get("ratio_is_percent", True):
        ratio_sentence = (
            f"Overall {cfg['ratio_label']} against the reference "
            f"averaged {mean_ratio * 100:.1f}%."
        )
    else:
        ratio_sentence = (
            f"Overall {cfg['ratio_label']} averaged {mean_ratio:,.3f}."
        )

    scope = ""
    if "plant_col" in cfg:
        plant_count = clean_df[cfg["plant_col"]].nunique()
        # SOURCE_KEY values can repeat across plants, so count the
        # distinct (plant, inverter) pairs rather than the raw IDs.
        inverter_count = len(
            clean_df[[cfg["plant_col"], cfg["asset_id_col"]]].drop_duplicates()
        )
        plant_word = "plant" if plant_count == 1 else "plants"
        inv_word = "inverter" if inverter_count == 1 else "inverters"
        scope = (
            f" across {plant_count} {plant_word} and "
            f"{inverter_count} {inv_word}"
        )

    if pd.isna(mean_power):
        power_sentence = (
            f"No valid {cfg['primary_label']} readings remained after cleaning."
        )
    elif pd.notna(op_mean_power):
        power_sentence = (
            f"Mean {cfg['primary_label']} was {mean_power:,.1f} across all "
            f"recorded intervals ({op_mean_power:,.1f} during operational "
            f"periods)."
        )
    else:
        power_sentence = (
            f"Mean {cfg['primary_label']} was {mean_power:,.1f} across all "
            f"recorded intervals."
        )

    hour_word = "hour" if op_hours == 1 else "hours"
    opening = (
        f"This report analyses {op_hours:,} {hour_word} of operational "
        f"{cfg['asset_label'].lower()} data{scope}. "
        f"{power_sentence} "
        f"{ratio_sentence}"
    )

    pattern = _notable_pattern(results, cfg)

    narrative = f"{opening} {pattern}"

    # Methodology sentence: registry-driven, present only for schemas
    # that declare one — anchors the analysis to a named industry
    # standard (e.g. IEC 61400-12-1, IEC 61724)
    methodology_note = cfg.get("methodology_note")
    if methodology_note:
        narrative += f" {methodology_note}"

    plausibility_note = _ac_dc_plausibility_note(clean_df, cfg)
    if plausibility_note:
        narrative += f" {plausibility_note}"

    anomalies_df = results.get("anomalies", pd.DataFrame())
    anomaly_count = len(anomalies_df)
    if anomaly_count > 0:
        lost_kwh = _anomaly_lost_energy_kwh(anomalies_df)
        lost_str = format_lost_energy(lost_kwh)
        counts = anomalies_df["anomaly_type"].value_counts()
        parts = [
            f"{int(cnt):,} "
            f"{config.ANOMALY_TYPE_LABELS.get(str(atype), str(atype).replace('_', ' ')).lower()}"
            for atype, cnt in counts.items()
        ]
        breakdown = ", ".join(parts)
        if anomaly_count == 1:
            narrative += (
                f" 1 anomalous reading was flagged ({breakdown}), with "
                f"{lost_str} of estimated lost energy, and is detailed in "
                "the Anomaly Report."
            )
        else:
            narrative += (
                f" {anomaly_count:,} anomalous readings were flagged "
                f"({breakdown}), representing {lost_str} of estimated lost "
                "energy, and are detailed in the Anomaly Report."
            )
    else:
        narrative += " No anomalous readings were flagged during this period."

    return narrative


def _ac_dc_plausibility_note(clean_df: pd.DataFrame, cfg: dict) -> str:
    """
    Return a plain-English warning when active AC/DC ratios are
    physically implausible, or an empty string otherwise.

    Parameters:
        clean_df (pd.DataFrame): cleaned SCADA DataFrame
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: warning sentence, or "" when plausible / not applicable
    """
    if "dc_power_col" not in cfg:
        return ""

    primary = cfg["primary_power_col"]
    dc_col = cfg["dc_power_col"]
    if dc_col not in clean_df.columns:
        return ""

    active = clean_df[
        (clean_df[primary] > cfg["min_primary"]) & (clean_df[dc_col] > 0)
    ]
    if active.empty:
        return ""

    median_ratio = float((active[primary] / active[dc_col]).median())
    if (
        config.AC_DC_RATIO_MIN_PLAUSIBLE
        <= median_ratio
        <= config.AC_DC_RATIO_MAX_PLAUSIBLE
    ):
        return ""

    return (
        f"Data-quality warning: median active AC/DC ratio is "
        f"{median_ratio:.3f}, outside the physically expected "
        f"{config.AC_DC_RATIO_MIN_PLAUSIBLE:.2f}–"
        f"{config.AC_DC_RATIO_MAX_PLAUSIBLE:.2f} range; verify DC power "
        f"units or rerun with --dc-scale (e.g. 0.1 for 10x-scaled exports)."
    )


def _operational_hours(row_count: int, cfg: dict) -> int:
    """
    Convert a row count into operational hours using the schema's
    interval length.

    Parameters:
        row_count (int): number of operational rows
        cfg (dict): schema config; interval_minutes gives the minutes
                    each row represents

    Returns:
        int: operational hours, rounded to the nearest hour
    """
    return round(row_count * cfg["interval_minutes"] / 60)


def _notable_pattern(results: dict, cfg: dict) -> str:
    """
    Build the notable-pattern sentence, dispatched on the registry's
    distribution kind — not the schema name.

    Kinds:
        "bins"       — peak period of the primary metric by calendar
                       month (e.g. wind's strongest wind-resource
                       month, hydro's wettest month)
        "group_mean" — best-performing unit by mean output
                       (e.g. solar's top inverter)

    Parameters:
        results (dict): analysis results dict
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: one plain-English sentence describing a real pattern
    """
    kind = cfg["distribution"]["kind"]
    if kind == "bins":
        return _peak_month_sentence(results, cfg)
    return _top_unit_sentence(results, cfg)


def _peak_month_sentence(results: dict, cfg: dict) -> str:
    """
    Sentence naming the calendar month with the highest mean output.

    Parameters:
        results (dict): analysis results dict; 'monthly' must exist
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: plain-English sentence from the computed monthly series
    """
    monthly = results["monthly"]
    primary = cfg["primary_power_col"]
    if monthly.empty or not monthly[primary].notna().any():
        return (
            "No monthly mean output data is available to identify a peak "
            "resource period."
        )
    peak_month = monthly[primary].idxmax()
    return (
        f"Peak mean output occurred in {peak_month.strftime('%B %Y')}, "
        f"suggesting the strongest resource period in this window."
    )


def _top_unit_sentence(results: dict, cfg: dict) -> str:
    """
    Sentence naming the best-performing unit from the grouped
    distribution (e.g. the inverter with the highest mean output).

    Parameters:
        results (dict): analysis results dict; 'distribution' with
                        columns ['mean', 'count'] must exist
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: plain-English sentence from the computed distribution
    """
    distribution = results["distribution"]
    unit_label = cfg["display_names"].get(
        cfg["distribution"]["group_col"], "unit"
    )
    if distribution.empty or not distribution["mean"].notna().any():
        return (
            f"No {unit_label} output data is available to identify a "
            "top-performing unit."
        )
    best_unit = distribution["mean"].idxmax()
    best_mean = distribution.loc[best_unit, "mean"]
    return (
        f"The best-performing {unit_label} was {best_unit}, "
        f"with a mean output of {best_mean:,.1f}."
    )
