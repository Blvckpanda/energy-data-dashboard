"""
html_export.py

Owns self-contained HTML report generation.
Produces a single .html file with all chart images embedded as
base64 data URIs — no external CSS, JS, or image file dependencies.
The file opens correctly offline and is safe to share as a single
attachment or deploy to GitHub Pages.

Fully registry-driven: statistics labels and the report title come
from config.SCHEMA_REGISTRY — adding a schema requires no changes
here.

Side effect: writes one .html file to the output directory.
"""

import base64
import csv
import html as html_lib
from datetime import date
from pathlib import Path

import pandas as pd

import config
import narrative


def _esc(value: object) -> str:
    """Escape a value for safe insertion into HTML text or attributes."""
    return html_lib.escape(str(value), quote=True)


def export_html(
    clean_df: pd.DataFrame,
    results: dict[str, pd.DataFrame],
    chart_paths: list[Path],
    schema: str,
    output_dir: Path,
    run_ids: list[str] | None = None,
    log_path: Path | None = None,
) -> Path:
    """
    Generate and save the self-contained HTML report.

    Parameters:
        clean_df (pd.DataFrame): clean DataFrame for this run
        results (dict): analysis results, including 'anomalies'
        chart_paths (list[Path]): four chart .png paths from visualise()
        schema (str): a schema name from config.SCHEMA_REGISTRY
        output_dir (Path): directory to write the report to
        run_ids (list[str] | None): run UUIDs, normalised to a list at
            the pipeline boundary (main._run_pipeline) — one for
            single-file runs, one per file for batch runs. Used to
            include this run's quality-log entries as the report's
            Data Quality note. None omits the section.
        log_path (Path | None): optional quality-log CSV path override;
            defaults to config.LOG_PATH when None.

    Returns:
        Path: path to the saved .html file

    Assumptions:
        - All paths in chart_paths exist on disk
    """
    cfg = config.SCHEMA_REGISTRY[schema]
    narrative_text = narrative.build_narrative(results, clean_df, schema)
    stats_html = _render_stats_cards(results, clean_df, cfg, run_ids)
    anomaly_html = _render_anomaly_summary(results)
    quality_html = _render_quality_note(run_ids, log_path=log_path)
    has_power_curve = "power_curve" in results
    has_plant_summary = "plant_summary" in results
    power_curve_html = (
        _render_power_curve_table(results["power_curve"], cfg)
        if has_power_curve else ""
    )
    plant_summary_html = (
        _render_plant_summary(results["plant_summary"], cfg)
        if has_plant_summary else ""
    )
    images_b64 = [_encode_image(p) for p in chart_paths]

    scatter_x_label = cfg.get("scatter_x_label", cfg["secondary_label"])
    chart_titles = [
        "Daily Energy Trend (kWh)",
        f"{scatter_x_label} vs {cfg['primary_label']}",
        "Monthly Mean Power",
        "Power Output with Anomalies Highlighted",
    ]

    html = _build_html(
        _render_hero(cfg), _render_nav(has_power_curve, has_plant_summary),
        narrative_text, stats_html, plant_summary_html, anomaly_html,
        quality_html, power_curve_html, images_b64, chart_titles, schema,
    )

    base_filename = f"report_{date.today().isoformat()}.html"
    out_path = output_dir / base_filename

    # Unique-per-day filenames — Invariant 6: never overwrite a
    # previous report (same counter pattern as export.py)
    counter = 1
    while out_path.exists():
        filename = f"report_{date.today().isoformat()}_{counter}.html"
        out_path = output_dir / filename
        counter += 1

    out_path.write_text(html, encoding="utf-8")

    return out_path


def _render_quality_note(
    run_ids: list[str] | None,
    log_path: Path | None = None,
) -> str:
    """
    Build the Data Quality note: cleaning decisions logged for the
    given run IDs, grouped by issue type and action taken.

    Parameters:
        run_ids (list[str] | None): current run UUIDs. None or empty
            yields a note saying no log data is attached.
        log_path (Path | None): optional quality-log CSV path override;
            defaults to config.LOG_PATH when None.

    Returns:
        str: HTML block, either a summary table or a plain paragraph
    """
    target_log = config.LOG_PATH if log_path is None else Path(log_path)
    normalized_ids = (
        [run_ids] if isinstance(run_ids, str) else list(run_ids or [])
    )
    if not normalized_ids or not target_log.exists():
        return "<p>No data quality log entries are attached to this report.</p>"

    with open(target_log, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = [
            r for r in reader
            if r.get(config.LOG_FIELD_RUN_ID) in normalized_ids
            and int(r.get(config.LOG_FIELD_ROW_COUNT, 0) or 0) > 0
        ]

    if not rows:
        return (
            "<p>Data quality checks ran for this report; no cleaning "
            "actions were required — all rows passed validation.</p>"
        )

    counts: dict[tuple[str, str], int] = {}
    for r in rows:
        key = (r[config.LOG_FIELD_ISSUE_TYPE], r[config.LOG_FIELD_ACTION_TAKEN])
        counts[key] = counts.get(key, 0) + int(r[config.LOG_FIELD_ROW_COUNT])

    action_labels = {
        "dropped": "rows dropped",
        "filled_median": "values filled with column median",
        "coerced": "values coerced",
        "flagged": "rows flagged for review",
        "scaled": "values explicitly scaled",
    }
    issue_labels = {
        "duplicate": "duplicate rows",
        "null": "missing values",
        "type_coercion": "non-numeric entries",
        "date_parse_failure": "date parsing failures",
        "alternate_date_format": "alternate registered date format used",
        "scale_plausibility": "implausible AC/DC power ratio",
        "unit_scaling": "explicit DC power scaling applied",
    }
    rows_html = "".join(
        f"<tr><td>{_esc(issue_labels.get(issue, issue))}</td>"
        f"<td>{count:,} {_esc(action_labels.get(action, action))}</td></tr>"
        for (issue, action), count in sorted(counts.items())
    )
    return (
        '<div class="table-wrap">'
        "<table><thead><tr><th>Cleaning Check</th>"
        f"<th>Rows Affected</th></tr></thead><tbody>{rows_html}</tbody></table>"
        "</div>"
    )


# ── Internal helpers ──────────────────────────────────────────────


def _encode_image(path: Path) -> str:
    """
    Read a .png file and return a base64 data URI string.

    Parameters:
        path (Path): path to the .png file

    Returns:
        str: complete data URI, e.g. "data:image/png;base64,iVBOR..."

    Assumptions:
        - path exists and is a valid PNG file
    """
    encoded = base64.b64encode(path.read_bytes()).decode("utf-8")
    return f"data:image/png;base64,{encoded}"


def _render_stats_cards(
    results: dict,
    clean_df: pd.DataFrame,
    cfg: dict,
    run_ids: list[str] | None,
) -> str:
    """
    Build the headline statistics as a responsive KPI card band.

    Cards come from the shared builder in narrative.py — identical
    row set and order as the Excel Summary sheet; only the value
    formatting differs (percent-suffixed ratio, thousands-comma
    counts).

    Parameters:
        results (dict): analysis results dict
        clean_df (pd.DataFrame): the clean DataFrame for this run
        cfg (dict): schema config from SCHEMA_REGISTRY
        run_ids (list[str] | None): normalised run IDs; more than
            one adds the Source Files Processed card

    Returns:
        str: HTML <div class="kpi-band"> block of cards
    """
    ratio_rows = {
        label: value
        for label, value in narrative.build_headline_stats(
            results, clean_df, cfg, run_ids
        )
    }
    ratio_label = f"Mean {cfg['ratio_label']}"

    def _fmt(label: str, value: float | int) -> str:
        """Format a headline KPI value for HTML display."""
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

    cards = "".join(
        f'<div class="kpi"><div class="kpi-label">{_esc(label)}</div>'
        f'<div class="kpi-value">{_esc(_fmt(label, value))}</div></div>'
        for label, value in ratio_rows.items()
    )
    return f'<div class="kpi-band">{cards}</div>'


def _render_hero(cfg: dict) -> str:
    """
    Build the hero header: gradient title band with a SCADA meta line.

    Parameters:
        cfg (dict): schema config from SCHEMA_REGISTRY, supplying the
            asset label and the analysis interval

    Returns:
        str: hero <header> block
    """
    return (
        "<header class=\"hero\">"
        f"<h1>{_esc(cfg['asset_label'])} Operations Report</h1>"
        "<p class=\"hero-meta\">"
        f"Generated {date.today().isoformat()} "
        f"&middot; {cfg['interval_minutes']}-minute SCADA interval"
        "</p>"
        "</header>"
    )


def _render_nav(has_power_curve: bool, has_plant_summary: bool = False) -> str:
    """
    Build the sticky section navigation.

    Pure anchor links: no JavaScript keeps the report self-contained
    and safe to open offline. Optional links appear only when the
    run's schema produces those sections.

    Parameters:
        has_power_curve (bool): whether the power-curve section exists
        has_plant_summary (bool): whether the plant summary exists

    Returns:
        str: sticky <nav> block
    """
    links = [
        ("Headline Statistics", "headline-statistics"),
        ("Anomaly Summary", "anomaly-summary"),
        ("Data Quality", "data-quality"),
        ("Charts", "charts"),
    ]
    if has_plant_summary:
        links.insert(1, (config.PLANT_SUMMARY_SHEET_NAME, "plant-summary"))
    if has_power_curve:
        links.insert(-1, ("Power Curve", "power-curve"))
    items = "".join(
        f'<a href="#{slug}">{_esc(label)}</a>' for label, slug in links
    )
    return f'<nav class="section-nav">{items}</nav>'


def _render_anomaly_summary(results: dict) -> str:
    """
    Build a structured HTML fault-breakdown table and summary for
    detected anomalies.

    Parameters:
        results (dict): must contain 'anomalies' key from detect.detect()

    Returns:
        str: HTML snippet with summary paragraph and fault-breakdown
            table, or a plain paragraph when no anomalies exist

    Assumptions:
        - anomalies DataFrame contains 'anomaly_type', 'deviation', and
          'lost_energy_kwh' when non-empty
    """
    anomalies = results.get("anomalies")
    if anomalies is None or anomalies.empty:
        return "<p>No anomalies were flagged during this period.</p>"

    total = int(len(anomalies))
    total_lost_kwh = (
        float(anomalies["lost_energy_kwh"].sum())
        if "lost_energy_kwh" in anomalies.columns
        else 0.0
    )
    if total_lost_kwh >= config.ANOMALY_MWH_THRESHOLD_KWH:
        lost_str = f"{total_lost_kwh / 1000.0:,.1f} MWh"
    else:
        lost_str = f"{total_lost_kwh:,.1f} kWh"

    noun = "anomaly" if total == 1 else "anomalies"
    summary_p = (
        f"<p>{total:,} {noun} flagged across the reporting period "
        f"({_esc(lost_str)} estimated lost energy).</p>"
    )

    groups: list[tuple[int, str, float, float, float]] = []
    for atype, group in anomalies.groupby("anomaly_type", dropna=False):
        key = "" if pd.isna(atype) else str(atype)
        label = config.ANOMALY_TYPE_LABELS.get(
            key, key.replace("_", " ").title() or "Unknown"
        )
        count = int(len(group))
        share_pct = count / total * 100.0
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

    rows_html = "".join(
        f"<tr><td>{_esc(label)}</td>"
        f"<td>{count:,}</td>"
        f"<td>{share_pct:.1f}%</td>"
        f"<td>{mean_dev:+,.1f}</td>"
        f"<td>{lost_kwh:,.1f}</td></tr>"
        for count, label, share_pct, mean_dev, lost_kwh in groups
    )
    return (
        f"{summary_p}"
        '<div class="table-wrap">'
        "<table>"
        "<thead><tr>"
        "<th>Fault Type</th>"
        "<th>Intervals Flagged</th>"
        "<th>Share (%)</th>"
        "<th>Mean Deviation (kW)</th>"
        "<th>Estimated Lost Energy (kWh)</th>"
        "</tr></thead>"
        f"<tbody>{rows_html}</tbody>"
        "<tfoot><tr>"
        "<th>Total</th>"
        f"<th>{total:,}</th>"
        "<th>100.0%</th>"
        "<th>—</th>"
        f"<th>{total_lost_kwh:,.1f}</th>"
        "</tr></tfoot>"
        "</table>"
        "</div>"
    )


def _render_plant_summary(plant_df: pd.DataFrame, cfg: dict) -> str:
    """
    Build the plant summary HTML section.

    Small runs (<= HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS) show every plant
    interval directly. Larger multi-day runs aggregate to one row per
    (plant, day) so the HTML report remains scannable, while full
    interval-level detail stays in the Excel Plant Summary sheet.

    Parameters:
        plant_df (pd.DataFrame): analyse's plant-level result
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: complete HTML section, or "" when no rows exist
    """
    if plant_df.empty:
        return ""

    if len(plant_df) > config.HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS:
        return _render_daily_plant_summary(plant_df, cfg)

    headers = narrative.plant_summary_headers(cfg)
    columns = [col for col in headers if col in plant_df.columns]
    header_cells = "".join(
        f"<th>{_esc(headers[col])}</th>" for col in columns
    )

    rows_html = ""
    for _, row in plant_df.iterrows():
        cells = []
        for col in columns:
            value = row[col]
            if pd.isna(value):
                text = ""
            elif isinstance(value, pd.Timestamp):
                text = value.strftime("%Y-%m-%d %H:%M")
            elif col == cfg["ratio_name"]:
                text = f"{float(value):,.3f}"
            elif isinstance(value, float):
                text = f"{value:,.2f}"
            else:
                text = str(value)
            cells.append(f"<td>{_esc(text)}</td>")
        rows_html += "<tr>" + "".join(cells) + "</tr>"

    return (
        f'<h2 id="plant-summary">{_esc(config.PLANT_SUMMARY_SHEET_NAME)}</h2>'
        '<div class="table-wrap">'
        f"<table><thead><tr>{header_cells}</tr></thead>"
        f"<tbody>{rows_html}</tbody></table>"
        "</div>"
    )


def _render_daily_plant_summary(plant_df: pd.DataFrame, cfg: dict) -> str:
    """
    Render a compact daily roll-up of plant_df for large HTML reports.

    Parameters:
        plant_df (pd.DataFrame): interval-level plant summary
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: complete HTML section with a daily summary table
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

    col_headers = [
        cfg["display_names"].get(plant_col, "Plant ID"),
        "Date",
        config.DAILY_ENERGY_LABEL,
        f"Mean {cfg['display_names'].get(reference, reference)}",
        "Peak Inverters Reporting",
        f"Mean {cfg['ratio_label']}",
    ]
    header_cells = "".join(f"<th>{_esc(h)}</th>" for h in col_headers)

    rows_html = ""
    for _, row in daily.iterrows():
        ratio_txt = (
            "" if pd.isna(row["mean_ratio"]) else f"{float(row['mean_ratio']):,.3f}"
        )
        ref_txt = (
            "" if pd.isna(row["mean_ref"]) else f"{float(row['mean_ref']):,.1f}"
        )
        rows_html += (
            "<tr>"
            f"<td>{_esc(row[plant_col])}</td>"
            f"<td>{_esc(row['_date'])}</td>"
            f"<td>{float(row['daily_energy']):,.1f}</td>"
            f"<td>{ref_txt}</td>"
            f"<td>{int(row['peak_inverters'])}</td>"
            f"<td>{ratio_txt}</td>"
            "</tr>"
        )

    note = (
        f"<p>Showing daily roll-up ({len(daily):,} plant-day rows from "
        f"{len(plant_df):,} {cfg['interval_minutes']}-minute intervals). "
        "Full interval rows are exported in the Excel workbook's "
        f"{_esc(config.PLANT_SUMMARY_SHEET_NAME)} sheet.</p>"
    )
    return (
        f'<h2 id="plant-summary">{_esc(config.PLANT_SUMMARY_SHEET_NAME)}</h2>'
        f"{note}"
        '<div class="table-wrap">'
        f"<table><thead><tr>{header_cells}</tr></thead>"
        f"<tbody>{rows_html}</tbody></table>"
        "</div>"
    )


def _render_power_curve_table(power_curve_df: pd.DataFrame, cfg: dict) -> str:
    """
    Build the measured power curve table (IEC 61400-12-1 bins), with
    the data-sufficiency flag rendered as Yes/No. Headers come from
    narrative.power_curve_headers — one definition shared with the
    Excel sheet.

    Parameters:
        power_curve_df (pd.DataFrame): analyse's power-curve result
        cfg (dict): schema config from config.SCHEMA_REGISTRY

    Returns:
        str: complete HTML section, or "" for an empty curve
    """
    if power_curve_df.empty:
        return ""

    headers = narrative.power_curve_headers(cfg)
    bin_header = narrative.power_curve_bin_header(cfg)

    header_cells = f"<th>{_esc(bin_header)}</th>" + "".join(
        f"<th>{_esc(label)}</th>" for label in headers.values()
    )
    rows_html = "".join(
        f"<tr><td>{_esc(interval)}</td>"
        + f"<td>{row['mean_secondary']:.2f}</td>"
        + f"<td>{row['mean_primary']:,.1f}</td>"
        + f"<td>{row['mean_reference']:,.1f}</td>"
        + f"<td>{int(row['count']):,}</td>"
        + f"<td>{'Yes' if row['sufficient'] else 'No'}</td></tr>"
        for interval, row in power_curve_df.iterrows()
    )
    section = config.POWER_CURVE_SHEET_NAME
    return (
        f'<h2 id="power-curve">{_esc(section)}</h2>'
        '<div class="table-wrap">'
        f"<table><thead><tr>{header_cells}</tr></thead>"
        f"<tbody>{rows_html}</tbody></table>"
        "</div>"
    )


def _build_html(
    hero_html: str,
    nav_html: str,
    narrative_text: str,
    stats_cards_html: str,
    plant_summary_html: str,
    anomaly_html: str,
    quality_html: str,
    power_curve_html: str,
    images_b64: list[str],
    chart_titles: list[str],
    schema: str,
) -> str:
    """
    Assemble the full HTML document as a single string.

    Parameters:
        hero_html (str): gradient hero header block
        nav_html (str): sticky section navigation block
        narrative_text (str): narrative paragraph
        stats_cards_html (str): KPI card band from _render_stats_cards
        plant_summary_html (str): plant-interval table, or "" when the
            schema produces no plant summary
        anomaly_html (str): anomaly summary HTML block
        quality_html (str): data quality note HTML block
        power_curve_html (str): measured power curve section, or ""
            when the schema has no power-curve analysis
        images_b64 (list[str]): base64 data URIs, one per chart
        chart_titles (list[str]): plain-English titles, same order
        schema (str): active schema name — used via the registry's
                      asset_label in the page title

    Returns:
        str: complete, valid, self-contained HTML document
    """
    schema_label = _esc(config.SCHEMA_REGISTRY[schema]["asset_label"])
    charts_html = "".join(
        f'<div class="chart"><h3>{_esc(title)}</h3>'
        f'<img src="{img}" alt="{_esc(title)}"></div>'
        for title, img in zip(chart_titles, images_b64)
    )
    safe_narrative = _esc(narrative_text)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{schema_label} Operations Report</title>
<style>
  :root {{ --bg: #F4F7FA; --card: #FFFFFF; --ink: #17233B;
          --muted: #5B6B85; --navy: #14263F; --deep: #1B3A5C;
          --teal: #2A7F8F; --line: #E3EAF2; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: system-ui, -apple-system, "Segoe UI", Roboto,
         Arial, sans-serif; max-width: 960px; margin: 40px auto;
         padding: 0 20px; color: var(--ink);
         background: var(--bg); line-height: 1.55; }}
  header.hero {{ background: linear-gradient(135deg, var(--navy) 0%,
                var(--deep) 55%, var(--teal) 100%); color: #FFFFFF;
                border-radius: 14px; padding: 34px 36px;
                margin-bottom: 24px; }}
  header.hero h1 {{ color: #FFFFFF; border: none; padding: 0; margin: 0 0 8px;
                   font-size: 1.9em; letter-spacing: -0.01em; }}
  .hero-meta {{ margin: 0; color: #BFD9E2; font-size: 0.9em;
              text-transform: uppercase; letter-spacing: 0.08em; }}
  nav.section-nav {{ position: sticky; top: 0; z-index: 10; display: flex;
                   flex-wrap: wrap; gap: 10px 22px;
                   background: rgba(255, 255, 255, 0.95);
                   border: 1px solid var(--line); border-radius: 12px;
                   padding: 12px 18px; margin-bottom: 8px; }}
  nav.section-nav a {{ color: var(--muted); text-decoration: none;
                     font-weight: 600; font-size: 0.92em;
                     white-space: nowrap; }}
  nav.section-nav a:hover {{ color: var(--teal); }}
  p.narrative {{ font-size: 1.05em; line-height: 1.65;
                background: var(--card); padding: 20px 22px;
                border-radius: 12px; border: 1px solid var(--line); }}
  .kpi-band {{ display: grid; gap: 14px;
             grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
             margin: 18px 0; }}
  .kpi {{ background: var(--card); border: 1px solid var(--line);
        border-radius: 12px; padding: 14px 16px; }}
  .kpi-label {{ font-size: 0.76em; font-weight: 700;
              text-transform: uppercase; letter-spacing: 0.07em;
              color: var(--muted); margin-bottom: 6px; }}
  .kpi-value {{ font-size: 1.4em; font-weight: 700;
              letter-spacing: -0.01em; }}
  h2 {{ color: var(--deep); margin-top: 40px; }}
  h3 {{ color: var(--deep); }}
  .table-wrap {{ overflow-x: auto; margin: 20px 0;
                border-radius: 10px; }}
  table {{ border-collapse: collapse; width: 100%; margin: 0;
          background: var(--card); border-radius: 10px; }}
  th, td {{ border: 1px solid var(--line); padding: 9px 12px;
          text-align: left; }}
  th {{ background: var(--deep); color: white; }}
  tr:nth-child(even) td {{ background: #FAFCFE; }}
  .chart {{ margin: 30px 0; background: var(--card);
          border: 1px solid var(--line); border-radius: 12px;
          padding: 16px; }}
  .chart img {{ max-width: 100%; border-radius: 8px; display: block; }}
  footer {{ margin-top: 50px; font-size: 0.85em; color: var(--muted);
          text-align: center; }}
  @media print {{
    nav.section-nav {{ display: none; }}
    body {{ background: #FFFFFF; margin: 0; }}
    .chart, .kpi {{ page-break-inside: avoid; }}
  }}
  @media (max-width: 640px) {{
    header.hero {{ padding: 24px; }}
    header.hero h1 {{ font-size: 1.4em; }}
  }}
</style>
</head>
<body>
  {hero_html}
  {nav_html}
  <p id="summary" class="narrative">{safe_narrative}</p>

  <h2 id="headline-statistics">Headline Statistics</h2>
  {stats_cards_html}

  {plant_summary_html}

  <h2 id="anomaly-summary">Anomaly Summary</h2>
  {anomaly_html}

  <h2 id="data-quality">Data Quality</h2>
  {quality_html}

  {power_curve_html}

  <h2 id="charts">Charts</h2>
  {charts_html}

  <footer>Generated by Energy Operations Data Dashboard</footer>
</body>
</html>"""
