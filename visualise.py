"""
visualise.py

Owns chart generation and .png export to the charts directory.
Accepts result DataFrames from analyse.py and saves one .png
per chart. Returns a list of saved file paths for use by export.py.

Fully registry-driven: axis labels, chart titles, and scatter
reference behaviour come from config.SCHEMA_REGISTRY — adding a
schema requires no changes here.

Side effect: writes .png files to the charts directory
(config.CHARTS_DIR by default, or the charts_dir parameter).
"""

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # Non-interactive backend — no display window needed
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

import config

sns.set_theme(style="whitegrid", palette="muted", font_scale=1.1)


def visualise(
    results: dict[str, pd.DataFrame],
    schema: str,
    charts_dir: Path | None = None,
) -> list[Path]:
    """
    Generate all four charts and save them to the charts directory.

    Parameters:
        results (dict[str, pd.DataFrame]): the full results dict
            from analyse.analyse(). Must contain keys:
            'daily', 'daily_mean', 'efficiency', 'monthly', 'anomalies'.
            May contain 'power_curve' (switches the scatter's
            reference line to the measured binned curve).
        schema (str): active schema name — selects labels and scatter
                      reference behaviour from config.SCHEMA_REGISTRY
        charts_dir (Path | None): directory to write .png files to.
            Defaults to config.CHARTS_DIR when None.

    Returns:
        list[Path]: list of four Path objects pointing to the
                    saved .png files, in this order:
                    [power_trend.png, wind_scatter.png, monthly_bar.png,
                     anomaly_timeline.png]
    """
    cfg = config.SCHEMA_REGISTRY[schema]
    labels = {"primary": cfg["primary_label"], "secondary": cfg["secondary_label"]}
    out_dir = config.CHARTS_DIR if charts_dir is None else Path(charts_dir)

    # Ensure the charts directory exists (critical when running under
    # Docker with host volume mounts that overwrite build-time dirs)
    os.makedirs(out_dir, exist_ok=True)

    paths = [
        _plot_power_trend(results["daily"], config.DAILY_ENERGY_LABEL, out_dir),
        _plot_scatter(results["efficiency"], results, cfg, labels, out_dir),
        _plot_monthly_bar(results["monthly"], labels["primary"], out_dir),
        _plot_anomaly_timeline(
            results["daily_mean"], results["anomalies"], cfg,
            labels["primary"], out_dir,
        ),
    ]
    return paths


def _plot_power_trend(
    daily_df: pd.DataFrame, axis_label: str, out_dir: Path
) -> Path:
    """
    Generate a line chart of daily total energy (kWh) over time.

    Parameters:
        daily_df (pd.DataFrame): daily resampled energy DataFrame (kWh)
        axis_label (str): plain-English y-axis label
        out_dir (Path): directory to save the .png file to

    Returns:
        Path: path to the saved power_trend.png file
    """
    fig, ax = plt.subplots(figsize=(12, 5))

    ax.plot(
        daily_df.index,
        daily_df.iloc[:, 0],  # single-column DataFrame
        linewidth=0.8,
        color=sns.color_palette("muted")[0],
    )

    ax.set_title("Daily Energy Output Over Time", fontsize=14, pad=12)
    ax.set_xlabel("Date", fontsize=11)
    ax.set_ylabel(axis_label, fontsize=11)
    ax.tick_params(axis="x", rotation=30)

    fig.tight_layout()

    out_path = out_dir / "power_trend.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    return out_path


def _plot_scatter(
    efficiency_df: pd.DataFrame, results: dict, cfg: dict,
    labels: dict, out_dir: Path,
) -> Path:
    """
    Generate a scatter plot of the schema's driver metric vs primary output.

    Source frame and x-axis come from the registry (defaults to
    efficiency_df and secondary_col; solar_weather plots plant-level AC
    power against sensor irradiance). The reference line is chosen by
    registry-driven availability:
        power_curve   — plot the measured binned power curve at IEC bin
                        centres
        "column"      — plot the dataset's shipped theoretical curve
        "ratio_slope" — plot y = mean_ratio * x across operational points
        "identity"    — plot the ideal 1:1 y=x line

    Parameters:
        efficiency_df (pd.DataFrame): efficiency/conversion result
        results (dict): full analysis results; may carry 'power_curve'
                        or 'plant_summary'
        cfg (dict): schema config from SCHEMA_REGISTRY
        labels (dict): plain-English axis labels
        out_dir (Path): directory to save the .png file to

    Returns:
        Path: path to the saved scatter .png file
    """
    source_key = cfg.get("scatter_source", "efficiency")
    plot_df = results.get(source_key, efficiency_df)
    if source_key != "efficiency" and cfg["ratio_name"] in plot_df.columns:
        plot_df = plot_df[plot_df[cfg["ratio_name"]].notna()]

    x_col = cfg.get("scatter_x_col", cfg["secondary_col"])
    x_label = cfg.get("scatter_x_label", labels["secondary"])
    y_label = (
        f"Plant {labels['primary']}"
        if source_key == "plant_summary"
        else labels["primary"]
    )
    sorted_df = plot_df.sort_values(x_col)

    fig, ax = plt.subplots(figsize=(10, 6))

    # Actual values — scatter
    ax.scatter(
        plot_df[x_col],
        plot_df[cfg["primary_power_col"]],
        alpha=0.15 if len(plot_df) > 5000 else 0.45,
        s=3 if len(plot_df) > 5000 else 14,
        color=sns.color_palette("muted")[0],
        label="Actual Output",
    )

    # Reference line — resolved registry-driven
    x_ref, y_ref, ref_label = _reference_series(results, cfg, sorted_df)
    if len(x_ref) > 0:
        ax.plot(
            x_ref, y_ref,
            linewidth=1.5,
            color=sns.color_palette("muted")[2],
            label=ref_label,
        )

    ax.set_title(
        f"{x_label} vs {y_label} (with Reference Line)",
        fontsize=13, pad=12,
    )
    ax.set_xlabel(x_label, fontsize=11)
    ax.set_ylabel(y_label, fontsize=11)
    ax.legend(fontsize=10)

    fig.tight_layout()

    out_path = out_dir / "wind_scatter.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    return out_path


def _reference_series(
    results: dict, cfg: dict, sorted_df: pd.DataFrame,
) -> tuple[pd.Series, pd.Series, str]:
    """
    Resolve the scatter's reference line, registry-driven.

    Priority: the measured binned power curve when the schema's
    analysis produced one (plotted at IEC bin centres); otherwise the
    registry's scatter_reference kind:
        "column"      — the dataset's shipped theoretical curve
        "ratio_slope" — linear baseline y = mean_ratio * x
        "identity"    — the ideal 1:1 y=x line

    Parameters:
        results (dict): full analysis results; may carry 'power_curve'
        cfg (dict): schema config from SCHEMA_REGISTRY
        sorted_df (pd.DataFrame): scatter frame sorted by x column

    Returns:
        tuple: (x series, y series, legend label)
    """
    power_curve = results.get("power_curve")
    if power_curve is not None and not power_curve.empty:
        x = power_curve.index.map(
            lambda interval: interval.left + (interval.right - interval.left) / 2
        )
        return x, power_curve["mean_primary"], (
            "Measured Power Curve (IEC 61400-12-1-style bins)"
        )
    x_col = cfg.get("scatter_x_col", cfg["secondary_col"])
    if cfg["scatter_reference"] == "column":
        return (
            sorted_df[x_col],
            sorted_df[cfg["reference_col"]],
            "Theoretical Power Curve",
        )
    if cfg["scatter_reference"] == "ratio_slope":
        x_vals = sorted_df[x_col]
        ratio_vals = sorted_df[cfg["ratio_name"]].dropna()
        slope = float(ratio_vals.mean()) if len(ratio_vals) else 0.0
        return x_vals, x_vals * slope, f"Mean {cfg['ratio_label']}"
    x_vals = sorted_df[x_col]
    return x_vals, x_vals, "Ideal 1:1 Conversion"


def _plot_monthly_bar(
    monthly_df: pd.DataFrame, axis_label: str, out_dir: Path
) -> Path:
    """
    Generate a bar chart of monthly mean primary power output.

    Parameters:
        monthly_df (pd.DataFrame): monthly resampled DataFrame
        axis_label (str): plain-English y-axis label
        out_dir (Path): directory to save the .png file to

    Returns:
        Path: path to the saved monthly_bar.png file
    """
    labels = monthly_df.index.strftime("%b %Y")

    fig, ax = plt.subplots(figsize=(12, 5))

    ax.bar(
        range(len(monthly_df)),
        monthly_df.iloc[:, 0],
        color=sns.color_palette("muted")[1],
        edgecolor="white",
        linewidth=0.5,
    )

    ax.set_xticks(range(len(monthly_df)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=9)
    ax.set_title("Monthly Mean Power Output", fontsize=14, pad=12)
    ax.set_xlabel("Month", fontsize=11)
    ax.set_ylabel(axis_label, fontsize=11)

    fig.tight_layout()

    out_path = out_dir / "monthly_bar.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    return out_path


def _plot_anomaly_timeline(
    daily_mean_df: pd.DataFrame,
    anomalies_df: pd.DataFrame,
    cfg: dict,
    axis_label: str,
    out_dir: Path,
) -> Path:
    """
    Generate a daily-mean trend line with color-coded anomaly markers.

    The line is the daily mean (not daily total) so anomaly points —
    instantaneous readings in primary-power units — share the same
    magnitude as the curve they overlay. Anomalies are grouped and
    colored by fault type using config.ANOMALY_TYPE_COLORS and
    config.ANOMALY_TYPE_LABELS.

    Parameters:
        daily_mean_df (pd.DataFrame): daily-mean resampled DataFrame
        anomalies_df (pd.DataFrame): output of detect.detect()
        cfg (dict): schema config from SCHEMA_REGISTRY
        axis_label (str): plain-English y-axis label
        out_dir (Path): directory to save the .png file to

    Returns:
        Path: path to the saved anomaly_timeline.png file

    Assumptions:
        - daily_mean_df has a DatetimeIndex and cfg["primary_power_col"]
        - anomalies_df contains datetime_col, primary_power_col, and
          anomaly_type when non-empty
    """
    fig, ax = plt.subplots(figsize=(12, 5))

    ax.plot(
        daily_mean_df.index,
        daily_mean_df[cfg["primary_power_col"]],
        linewidth=0.9,
        color=sns.color_palette("muted")[0],
        zorder=1,
        label=f"Daily Mean {axis_label}",
    )

    if not anomalies_df.empty:
        present_types = list(anomalies_df["anomaly_type"].dropna().unique())
        ordered_types = [
            t for t in config.ANOMALY_TYPE_LABELS if t in present_types
        ] + sorted(
            t for t in present_types if t not in config.ANOMALY_TYPE_LABELS
        )

        for atype in ordered_types:
            subset = anomalies_df[anomalies_df["anomaly_type"] == atype]
            count = len(subset)
            color = config.ANOMALY_TYPE_COLORS.get(atype, "#7F7F7F")
            nice_label = config.ANOMALY_TYPE_LABELS.get(
                atype, str(atype).replace("_", " ").title()
            )
            ax.scatter(
                subset[cfg["datetime_col"]],
                subset[cfg["primary_power_col"]],
                color=color,
                s=14 if count < 1000 else 10,
                alpha=0.75 if count < 1000 else 0.55,
                zorder=2,
                label=f"{nice_label} ({count:,})",
            )
        ax.legend(fontsize=9, frameon=True, markerscale=1.3)
    else:
        ax.legend(fontsize=9, frameon=True)

    ax.set_title("Power Output with Anomalies Highlighted", fontsize=14, pad=12)
    ax.set_xlabel("Date", fontsize=11)
    ax.set_ylabel(axis_label, fontsize=11)
    ax.tick_params(axis="x", rotation=30)
    fig.tight_layout()

    out_path = out_dir / "anomaly_timeline.png"
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out_path
