"""
config.py

Single source of truth for all constants and schema contracts. Lives at
the project root. Contains column names, file paths, date formats,
numeric thresholds, log field names, SCHEMA_REGISTRY, and pure
registry-contract helpers (no I/O or runtime state). Imported by all
other modules.
"""

from pathlib import Path

# ── Wind Turbine SCADA Column Names ───────────────────────────────
COL_DATETIME       = "Date/Time"
COL_ACTIVE_POWER   = "LV ActivePower (kW)"
COL_WIND_SPEED     = "Wind Speed (m/s)"
COL_THEORETICAL    = "Theoretical_Power_Curve (KWh)"
COL_WIND_DIRECTION = "Wind Direction (°)"

# Columns where null rows are DROPPED (critical)
CRITICAL_COLUMNS = [COL_DATETIME, COL_ACTIVE_POWER]

# Columns where nulls are FILLED with column median (non-critical, scalar)
MEDIAN_FILL_COLUMNS = [COL_WIND_SPEED, COL_THEORETICAL]

# Numeric columns coerced to float64 whose nulls are flagged and kept as NaN
# rather than median-filled (wind direction is circular: scalar median can
# point in the opposite direction).
WIND_NO_FILL_NUMERIC_COLUMNS = [COL_WIND_DIRECTION]

# ── Date Parsing ──────────────────────────────────────────────────
# Real Kaggle wind SCADA CSV uses day-first space-separated timestamps
# (e.g. "01 01 2018 00:00", 10-minute intervals). ISO format is listed
# as a registered alternate so ISO-formatted wind exports also parse
# cleanly without silent day/month swapping.
DATE_FORMAT     = "%d %m %Y %H:%M"
ISO_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# ── File Paths ────────────────────────────────────────────────────
PROJECT_ROOT       = Path(__file__).parent
DATA_DIR           = PROJECT_ROOT / "data"
OUTPUT_DIR         = PROJECT_ROOT / "output"
CHARTS_DIR         = OUTPUT_DIR / "charts"
LOGS_DIR           = PROJECT_ROOT / "logs"
LOG_PATH           = LOGS_DIR / "data_quality.log"
DEMO_DATA_FILENAME = "turbine.csv"
DEMO_SCHEMA        = "wind"

# ── Quality Log Fields ────────────────────────────────────────────
LOG_FIELD_RUN_ID        = "run_id"
LOG_FIELD_TIMESTAMP     = "run_timestamp"
LOG_FIELD_COLUMN        = "column"
LOG_FIELD_ISSUE_TYPE    = "issue_type"
LOG_FIELD_ROW_COUNT     = "row_count"
LOG_FIELD_ACTION_TAKEN  = "action_taken"

LOG_FIELDS = [
    LOG_FIELD_RUN_ID,
    LOG_FIELD_TIMESTAMP,
    LOG_FIELD_COLUMN,
    LOG_FIELD_ISSUE_TYPE,
    LOG_FIELD_ROW_COUNT,
    LOG_FIELD_ACTION_TAKEN,
]

# ── Analysis Thresholds ───────────────────────────────────────────
# Number of compass bins and fixed 0-360 deg edges for wind direction
# distribution (consumed via SCHEMA_REGISTRY['wind']['distribution'])
WIND_DIRECTION_BINS  = 16
WIND_DIRECTION_EDGES = [i * 22.5 for i in range(WIND_DIRECTION_BINS + 1)]

# Daily resampled energy output axis / section label (kW * interval_hours)
DAILY_ENERGY_LABEL = "Daily Energy (kWh)"

# Max interval rows rendered directly in HTML Plant Summary before
# switching to a compact daily roll-up (full rows remain in Excel)
HTML_PLANT_SUMMARY_MAX_INTERVAL_ROWS = 100

# Physical plausibility bounds for solar inverter AC/DC conversion ratio
# on active daylight rows. Outside this band clean.py warns and logs a
# scale_plausibility flag (e.g. Kaggle Solar Plant 1 exports DC_POWER at
# ~10x AC scale, yielding an unphysical ~0.098 ratio unless scaled).
AC_DC_RATIO_MIN_PLAUSIBLE = 0.50
AC_DC_RATIO_MAX_PLAUSIBLE = 1.05

# Rows excluded from efficiency if either condition is true:
# COL_THEORETICAL == 0  →  non-operational period
# COL_ACTIVE_POWER <= 0  →  turbine not producing
EFFICIENCY_MIN_THEORETICAL = 0   # exclusive (> 0 required)
EFFICIENCY_MIN_ACTIVE_POWER = 0  # exclusive (> 0 required)

# ── Solar SCADA Column Names ───────────────────────────────────────
COL_SOLAR_DATETIME = "DATE_TIME"
COL_PLANT_ID       = "PLANT_ID"
COL_SOURCE_KEY     = "SOURCE_KEY"
COL_DC_POWER       = "DC_POWER"
COL_AC_POWER       = "AC_POWER"
COL_DAILY_YIELD    = "DAILY_YIELD"
COL_TOTAL_YIELD    = "TOTAL_YIELD"

SOLAR_DATE_FORMAT = "%d-%m-%Y %H:%M"

SOLAR_CRITICAL_COLUMNS        = [COL_SOLAR_DATETIME, COL_AC_POWER]
SOLAR_MEDIAN_FILL_COLUMNS     = [COL_DC_POWER]
# Cumulative yield counters are coerced to numeric but never median-filled:
# substituting a global median makes monotonic counters jump backwards.
SOLAR_NO_FILL_NUMERIC_COLUMNS = [COL_DAILY_YIELD, COL_TOTAL_YIELD]

CONVERSION_MIN_DC = 0   # exclusive — DC_POWER > 0 required (daylight)
CONVERSION_MIN_AC = 0   # exclusive — AC_POWER > 0 required

# ── Solar Weather Column Names ──────────────────────────────────────
COL_IRRADIATION         = "IRRADIATION"
COL_AMBIENT_TEMPERATURE = "AMBIENT_TEMPERATURE"
COL_MODULE_TEMPERATURE  = "MODULE_TEMPERATURE"

# The weather file is joined to generation on plant and timestamp only:
# generation SOURCE_KEY values are inverter IDs, weather SOURCE_KEY
# values are sensor IDs, so joining on SOURCE_KEY would match nothing.
SOLAR_WEATHER_CRITICAL_COLUMNS        = [COL_SOLAR_DATETIME, COL_AC_POWER]
SOLAR_WEATHER_MEDIAN_FILL_COLUMNS     = [COL_DC_POWER]
SOLAR_WEATHER_NO_FILL_NUMERIC_COLUMNS = [COL_DAILY_YIELD, COL_TOTAL_YIELD]
SOLAR_WEATHER_MEASURE_COLUMNS = [
    COL_IRRADIATION, COL_AMBIENT_TEMPERATURE, COL_MODULE_TEMPERATURE,
]

# Night, dawn and dusk rows are excluded from the normalized output so
# a near-zero denominator cannot dominate the mean. Named here rather
# than buried in analyse.py.
IRRADIANCE_MIN_FOR_RATIO = 50.0  # W/m2, exclusive

# The Kaggle sensor files record IRRADIATION on a 0 to about 1.22
# scale, which is kW/m2 (a clear-sky reading near 1 kW/m2). Convert to
# W/m2 so the threshold above and the report's unit label describe
# the data truthfully. A source already in W/m2 sets this to 1.0.
SOLAR_WEATHER_IRRADIANCE_SCALE_TO_WM2 = 1000.0

# ── Hydro SCADA Column Names ────────────────────────────────────────
COL_HYDRO_DATETIME          = "Timestamp"
COL_HYDRO_FLOW              = "Water_Flow_Rate (m3/s)"
COL_HYDRO_GENERATED_POWER   = "Generated_Power (kW)"
COL_HYDRO_THEORETICAL_POWER = "Theoretical_Potential (kW)"

HYDRO_DATE_FORMAT = ISO_DATE_FORMAT

HYDRO_CRITICAL_COLUMNS   = [COL_HYDRO_DATETIME, COL_HYDRO_GENERATED_POWER]
HYDRO_MEDIAN_FILL_COLUMNS = [
    COL_HYDRO_FLOW, COL_HYDRO_THEORETICAL_POWER,
]

HYDRO_MIN_GENERATED  = 0  # exclusive — Generated_Power > 0 required
HYDRO_MIN_THEORETICAL = 0  # exclusive — Theoretical_Potential > 0 required

# ── Anomaly Detection ─────────────────────────────────────────────
ANOMALY_WIND_CURTAILMENT_MIN_WS  = 4.0     # m/s: skip 3.0-3.9 cut-in hysteresis
ANOMALY_MAD_K                    = 3.5     # MAD multiplier for residual outliers
ANOMALY_MAD_SCALE                = 1.4826  # normal-distribution MAD scale factor
ANOMALY_MIN_REL_DEVIATION        = 0.15    # >=15% relative deviation from expected
ANOMALY_MIN_EXPECTED_KW          = 100.0   # min expected kW for residual/rolling checks
ANOMALY_ROLLING_WINDOW_DURATION  = "6h"    # time-indexed rolling window duration
ANOMALY_ROLLING_DROP_PCT         = 0.20    # >20% rolling mean shortfall to flag
ANOMALY_SOLAR_MIN_PEERS          = 3       # min reporting inverters for peer checks
ANOMALY_SOLAR_MIN_PEER_MEDIAN_KW = 50.0    # min peer median AC power (kW)
ANOMALY_SOLAR_PEER_UNDERPERF_PCT = 0.25    # >25% below peer median to flag
ANOMALY_IRRADIANCE_BIN_WIDTH     = 50.0    # W/m2 bin width for plant irradiance curve
ANOMALY_IRRADIANCE_MIN_SAMPLES   = 3       # min samples per irradiance bin
ANOMALY_PLANT_ASSET_LABEL        = "Plant-wide"
ANOMALY_MWH_THRESHOLD_KWH        = 1000.0  # switch kWh -> MWh display at >=1,000 kWh

ANOMALY_TYPE_CURTAILMENT       = "curtailment_or_downtime"
ANOMALY_TYPE_SUSTAINED_UNDER   = "sustained_underperformance"
ANOMALY_TYPE_POINT_UNDER       = "point_underperformance"
ANOMALY_TYPE_POINT_OVER        = "point_overperformance"
ANOMALY_TYPE_INVERTER_OFFLINE  = "inverter_offline"
ANOMALY_TYPE_PEER_UNDER        = "peer_underperformance"

ANOMALY_TYPE_LABELS = {
    ANOMALY_TYPE_CURTAILMENT:      "Curtailment / Downtime",
    ANOMALY_TYPE_SUSTAINED_UNDER:  "Sustained Underperformance",
    ANOMALY_TYPE_POINT_UNDER:      "Point Underperformance",
    ANOMALY_TYPE_POINT_OVER:       "Point Overperformance",
    ANOMALY_TYPE_INVERTER_OFFLINE: "Inverter Offline",
    ANOMALY_TYPE_PEER_UNDER:       "Peer Underperformance",
}

ANOMALY_TYPE_COLORS = {
    ANOMALY_TYPE_CURTAILMENT:      "#D62728",
    ANOMALY_TYPE_SUSTAINED_UNDER:  "#E6550D",
    ANOMALY_TYPE_POINT_UNDER:      "#F39C12",
    ANOMALY_TYPE_POINT_OVER:       "#8E44AD",
    ANOMALY_TYPE_INVERTER_OFFLINE: "#C0392B",
    ANOMALY_TYPE_PEER_UNDER:       "#D35400",
}

# ── Schema Registry ────────────────────────────────────────────────
# Adding a new schema requires ONLY a column-constant block above and
# one registry entry here. Pipeline modules derive everything else —
# CLI choices, labels, headers, scatter references, narrative
# sentences, and analysis intervals — from this dict.
#
# Registry keys:
#   required_columns         columns the CSV must contain
#   datetime_col             parsed to datetime64 during cleaning
#   date_format              primary strict parse format
#   alternate_date_formats   optional list of alternate strict formats
#                            tried per file when date_format does not fit
#   critical_columns         rows with nulls here are dropped
#   median_fill_columns      nulls here are filled with the column median
#   no_fill_numeric_columns  optional numeric columns coerced to float64
#                            whose nulls are flagged and kept as NaN
#   dc_power_col             optional DC power column enabling AC/DC
#                            plausibility checks and explicit --dc-scale
#   primary_power_col        output metric (efficiency numerator)
#   secondary_col            default scatter x-axis metric
#   reference_col            efficiency denominator
#   ratio_name               results-dict key for the per-row ratio
#   min_primary              primary must be > this to be operational
#   min_reference            reference must be > this to be operational
#   primary_label / secondary_label   plain-English chart labels
#   ratio_label              plain-English label for the mean ratio
#   asset_label              report title fragment, e.g. "Wind Turbine"
#   display_names            raw column -> plain-English sheet header
#   interval_minutes         minutes per SCADA row (hours & kWh math)
#   scatter_source           optional — results key for scatter data
#                            (default: "efficiency"; e.g. "plant_summary")
#   scatter_x_col            optional — x-axis column override for scatter
#   scatter_x_label          optional — x-axis label override for scatter
#   scatter_reference        "column"      — plot reference_col as curve
#                            "identity"    — plot an ideal 1:1 y=x line
#                            "ratio_slope" — plot y = mean_ratio * x
#   distribution             how the distribution analysis works:
#                            {"kind": "bins", "col", "bins", ["edges"]}
#                            or {"kind": "group_mean", "group_col",
#                             "value_col"}
#   power_curve_bin_width    optional — width of IEC 61400-12-1-style
#                            wind-speed bins centred on multiples of width
#   power_curve_min_samples  optional — samples per bin treated as data-
#                            sufficient (IEC expects >=30 minutes of data)
#   methodology_note         optional — plain-English methodology and
#                            deviation disclosure
#   anomaly                  anomaly-detection config dict:
#                            strategy ("power_curve_residual" or
#                            "inverter_peer") and strategy thresholds
SCHEMA_REGISTRY = {
    "wind": {
        "required_columns": [
            COL_DATETIME, COL_ACTIVE_POWER, COL_WIND_SPEED,
            COL_THEORETICAL, COL_WIND_DIRECTION,
        ],
        "datetime_col":             COL_DATETIME,
        "date_format":              DATE_FORMAT,
        "alternate_date_formats":   [ISO_DATE_FORMAT],
        "critical_columns":         CRITICAL_COLUMNS,
        "median_fill_columns":      MEDIAN_FILL_COLUMNS,
        "no_fill_numeric_columns":  WIND_NO_FILL_NUMERIC_COLUMNS,
        "primary_power_col":        COL_ACTIVE_POWER,
        "secondary_col":            COL_WIND_SPEED,
        "reference_col":            COL_THEORETICAL,
        "ratio_name":               "efficiency_ratio",
        "min_primary":              EFFICIENCY_MIN_ACTIVE_POWER,
        "min_reference":            EFFICIENCY_MIN_THEORETICAL,
        "primary_label":            "Active Power (kW)",
        "secondary_label":          "Wind Speed (m/s)",
        "ratio_label":              "Efficiency",
        "asset_label":              "Wind Turbine",
        "display_names": {
            COL_DATETIME:       "Timestamp",
            COL_ACTIVE_POWER:   "Active Power (kW)",
            COL_WIND_SPEED:     "Wind Speed (m/s)",
            # The raw Kaggle header says "(KWh)" erroneously; the
            # reference curve values are instantaneous power in kW.
            COL_THEORETICAL:    "Theoretical Power (kW)",
            COL_WIND_DIRECTION: "Wind Direction (°)",
        },
        "interval_minutes":         10,
        "power_curve_bin_width":    0.5,  # IEC 61400-12-1: 0.5 m/s bins
        "power_curve_min_samples":  3,    # 3 × 10-min rows ≈ 30 min
        "methodology_note": (
            "The measured power curve uses IEC 61400-12-1-style 0.5 m/s "
            "bins centred on multiples of 0.5 m/s ([v - 0.25, v + 0.25)). "
            "SCADA deviations from a full IEC campaign apply: nacelle "
            "anemometer wind speeds, no air-density normalisation, "
            "10-minute pre-aggregated rows, and operational filtering "
            "excludes zero-output periods (which can include curtailment "
            "or downtime)."
        ),
        "scatter_reference":        "column",
        "distribution": {
            "kind":  "bins",
            "col":   COL_WIND_DIRECTION,
            "bins":  WIND_DIRECTION_BINS,
            "edges": WIND_DIRECTION_EDGES,
        },
        "anomaly": {
            "strategy":                  "power_curve_residual",
            "curtailment_min_secondary": ANOMALY_WIND_CURTAILMENT_MIN_WS,
            "mad_k":                     ANOMALY_MAD_K,
            "mad_scale":                 ANOMALY_MAD_SCALE,
            "min_rel_deviation":         ANOMALY_MIN_REL_DEVIATION,
            "min_expected_kw":           ANOMALY_MIN_EXPECTED_KW,
            "rolling_window":            ANOMALY_ROLLING_WINDOW_DURATION,
            "rolling_drop_pct":          ANOMALY_ROLLING_DROP_PCT,
        },
    },
    "solar": {
        "required_columns": [
            COL_SOLAR_DATETIME, COL_PLANT_ID, COL_SOURCE_KEY,
            COL_DC_POWER, COL_AC_POWER, COL_DAILY_YIELD, COL_TOTAL_YIELD,
        ],
        "datetime_col":             COL_SOLAR_DATETIME,
        "date_format":              SOLAR_DATE_FORMAT,
        "alternate_date_formats":   [ISO_DATE_FORMAT],
        "critical_columns":         SOLAR_CRITICAL_COLUMNS,
        "median_fill_columns":      SOLAR_MEDIAN_FILL_COLUMNS,
        "no_fill_numeric_columns":  SOLAR_NO_FILL_NUMERIC_COLUMNS,
        "dc_power_col":             COL_DC_POWER,
        "primary_power_col":        COL_AC_POWER,
        "secondary_col":            COL_DC_POWER,
        "reference_col":            COL_DC_POWER,
        "ratio_name":               "conversion_ratio",
        "min_primary":              CONVERSION_MIN_AC,
        "min_reference":            CONVERSION_MIN_DC,
        "primary_label":            "AC Power (kW)",
        "secondary_label":          "DC Power (kW)",
        "ratio_label":              "AC/DC Conversion Ratio",
        "asset_label":              "Solar Power",
        "display_names": {
            COL_SOLAR_DATETIME: "Timestamp",
            COL_PLANT_ID:       "Plant ID",
            COL_SOURCE_KEY:     "Inverter ID",
            COL_DC_POWER:       "DC Power (kW)",
            COL_AC_POWER:       "AC Power (kW)",
            COL_DAILY_YIELD:    "Daily Yield (kWh)",
            COL_TOTAL_YIELD:    "Total Yield (kWh)",
        },
        "interval_minutes":         15,
        "methodology_note": (
            "This ratio is inverter AC-DC conversion efficiency, not "
            "the IEC 61724 performance ratio, which requires irradiance "
            "and documented nameplate capacity."
        ),
        "scatter_reference":        "identity",
        "distribution": {
            "kind":      "group_mean",
            "group_col": COL_SOURCE_KEY,
            "value_col": COL_AC_POWER,
        },
        "anomaly": {
            "strategy":            "inverter_peer",
            "plant_col":           COL_PLANT_ID,
            "asset_id_col":        COL_SOURCE_KEY,
            "min_peers":           ANOMALY_SOLAR_MIN_PEERS,
            "min_peer_median_kw":  ANOMALY_SOLAR_MIN_PEER_MEDIAN_KW,
            "peer_underperf_pct":  ANOMALY_SOLAR_PEER_UNDERPERF_PCT,
            "irradiance_residual": False,
        },
    },
    "solar_weather": {
        "required_columns": [
            COL_SOLAR_DATETIME, COL_PLANT_ID, COL_SOURCE_KEY,
            COL_DC_POWER, COL_AC_POWER, COL_DAILY_YIELD, COL_TOTAL_YIELD,
        ],
        "weather_required_columns": [
            COL_SOLAR_DATETIME, COL_PLANT_ID, COL_SOURCE_KEY,
            COL_AMBIENT_TEMPERATURE, COL_MODULE_TEMPERATURE,
            COL_IRRADIATION,
        ],
        "weather_measure_columns":  SOLAR_WEATHER_MEASURE_COLUMNS,
        "datetime_col":             COL_SOLAR_DATETIME,
        "date_format":              SOLAR_DATE_FORMAT,
        # The real files are mixed: Plant 1 generation is day-first,
        # while Plant 2 generation and both weather files are ISO.
        "alternate_date_formats":   [ISO_DATE_FORMAT],
        "irradiance_scale_to_wm2":  SOLAR_WEATHER_IRRADIANCE_SCALE_TO_WM2,
        "critical_columns":         SOLAR_WEATHER_CRITICAL_COLUMNS,
        "median_fill_columns":      SOLAR_WEATHER_MEDIAN_FILL_COLUMNS,
        "no_fill_numeric_columns":  SOLAR_WEATHER_NO_FILL_NUMERIC_COLUMNS,
        "dc_power_col":             COL_DC_POWER,
        "plant_col":                COL_PLANT_ID,
        "asset_id_col":             COL_SOURCE_KEY,
        "primary_power_col":        COL_AC_POWER,
        "secondary_col":            COL_DC_POWER,
        "reference_col":            COL_IRRADIATION,
        "ratio_name":               "irradiance_normalized_output",
        "ratio_is_percent":         False,
        "min_primary":              CONVERSION_MIN_AC,
        "min_reference":            IRRADIANCE_MIN_FOR_RATIO,
        "primary_label":            "AC Power (kW)",
        "secondary_label":          "DC Power (kW)",
        "ratio_label":              "Irradiance-Normalized Output (kW per W/m²)",
        "asset_label":              "Solar Plant",
        "display_names": {
            COL_SOLAR_DATETIME:      "Timestamp",
            COL_PLANT_ID:            "Plant ID",
            COL_SOURCE_KEY:          "Inverter ID",
            COL_DC_POWER:            "DC Power (kW)",
            COL_AC_POWER:            "AC Power (kW)",
            COL_DAILY_YIELD:         "Daily Yield (kWh)",
            COL_TOTAL_YIELD:         "Total Yield (kWh)",
            COL_IRRADIATION:         "Irradiance (W/m²)",
            COL_AMBIENT_TEMPERATURE: "Ambient Temperature (°C)",
            COL_MODULE_TEMPERATURE:  "Module Temperature (°C)",
        },
        "interval_minutes":         15,
        "hours_from_plant_intervals": True,
        # Absent or None means no capacity-normalized metric is produced
        # and no standard-based efficiency claim is made. Set a
        # documented value in kW to enable the gated performance ratio.
        "nameplate_kw":             None,
        "methodology_note": (
            "The irradiance-normalized output divides plant AC power "
            "by concurrent sensor irradiance, in kW per W/m2. Sensor "
            "tilt, orientation, and plant nameplate capacity are "
            "undocumented in the source dataset, so this report draws "
            "no standard-based performance-ratio conclusion."
        ),
        "scatter_source":           "plant_summary",
        "scatter_x_col":            COL_IRRADIATION,
        "scatter_x_label":          "Irradiance (W/m²)",
        "scatter_reference":        "ratio_slope",
        "distribution": {
            "kind":      "group_mean",
            "group_col": COL_SOURCE_KEY,
            "value_col": COL_AC_POWER,
        },
        "anomaly": {
            "strategy":               "inverter_peer",
            "plant_col":              COL_PLANT_ID,
            "asset_id_col":           COL_SOURCE_KEY,
            "min_peers":              ANOMALY_SOLAR_MIN_PEERS,
            "min_peer_median_kw":     ANOMALY_SOLAR_MIN_PEER_MEDIAN_KW,
            "peer_underperf_pct":     ANOMALY_SOLAR_PEER_UNDERPERF_PCT,
            "irradiance_residual":    True,
            "min_irradiance":         IRRADIANCE_MIN_FOR_RATIO,
            "irradiance_bin_width":   ANOMALY_IRRADIANCE_BIN_WIDTH,
            "irradiance_min_samples": ANOMALY_IRRADIANCE_MIN_SAMPLES,
            "mad_k":                  ANOMALY_MAD_K,
            "mad_scale":              ANOMALY_MAD_SCALE,
            "min_rel_deviation":      ANOMALY_MIN_REL_DEVIATION,
            "min_expected_kw":        ANOMALY_MIN_EXPECTED_KW,
        },
    },
    "hydro": {
        "required_columns": [
            COL_HYDRO_DATETIME, COL_HYDRO_FLOW,
            COL_HYDRO_GENERATED_POWER, COL_HYDRO_THEORETICAL_POWER,
        ],
        "datetime_col":             COL_HYDRO_DATETIME,
        "date_format":              HYDRO_DATE_FORMAT,
        "alternate_date_formats":   [DATE_FORMAT],
        "critical_columns":         HYDRO_CRITICAL_COLUMNS,
        "median_fill_columns":      HYDRO_MEDIAN_FILL_COLUMNS,
        "no_fill_numeric_columns":  [],
        "primary_power_col":        COL_HYDRO_GENERATED_POWER,
        "secondary_col":            COL_HYDRO_FLOW,
        "reference_col":            COL_HYDRO_THEORETICAL_POWER,
        "ratio_name":               "conversion_ratio",
        "min_primary":              HYDRO_MIN_GENERATED,
        "min_reference":            HYDRO_MIN_THEORETICAL,
        "primary_label":            "Generated Power (kW)",
        "secondary_label":          "Water Flow Rate (m³/s)",
        "ratio_label":              "Conversion Ratio",
        "asset_label":              "Hydro Turbine",
        "display_names": {
            COL_HYDRO_DATETIME:          "Timestamp",
            COL_HYDRO_FLOW:              "Water Flow Rate (m³/s)",
            COL_HYDRO_GENERATED_POWER:   "Generated Power (kW)",
            COL_HYDRO_THEORETICAL_POWER: "Theoretical Potential (kW)",
        },
        "interval_minutes":         10,
        "scatter_reference":        "column",
        "distribution": {
            "kind": "bins",
            "col":  COL_HYDRO_FLOW,
            "bins": 12,
        },
        "anomaly": {
            "strategy":                  "power_curve_residual",
            "curtailment_min_secondary": None,
            "mad_k":                     ANOMALY_MAD_K,
            "mad_scale":                 ANOMALY_MAD_SCALE,
            "min_rel_deviation":         ANOMALY_MIN_REL_DEVIATION,
            "min_expected_kw":           ANOMALY_MIN_EXPECTED_KW,
            "rolling_window":            ANOMALY_ROLLING_WINDOW_DURATION,
            "rolling_drop_pct":          ANOMALY_ROLLING_DROP_PCT,
        },
    },
}

# ── Power Curve Report Surface ────────────────────────────────
# Shared name for the Excel sheet and HTML section presenting the
# measured power curve (<= 31 chars to comply with Excel's sheet
# title limit and avoid openpyxl truncation/repair warnings).
POWER_CURVE_SHEET_NAME = "Power Curve (IEC 61400-12-1)"

# Sheet and HTML section presenting plant-interval aggregation for
# schemas whose registry entry sets plant_col (solar_weather)
PLANT_SUMMARY_SHEET_NAME = "Plant Summary"


def efficiency_columns(cfg: dict) -> list[str]:
    """
    Return the efficiency DataFrame's column order for a schema.

    Pure registry-contract helper shared by analyse.py (which selects
    these columns) and export.py (which builds the Efficiency Analysis
    sheet headers from the same list), eliminating any lateral import
    between the two modules. The registry key order is the contract:
    datetime, optional plant and asset identifiers, primary output,
    secondary metric, reference, then the ratio.

    Identifiers are included only for schemas that declare plant_col
    and asset_id_col (solar_weather), so its per-inverter metrics stay
    attributable. Deduplication preserves order (handles solar, where
    secondary_col == reference_col: five selections collapse to four
    columns).

    Parameters:
        cfg (dict): schema config from SCHEMA_REGISTRY

    Returns:
        list[str]: unique column names in report order

    Assumptions:
        - cfg contains datetime_col, primary_power_col, secondary_col,
          reference_col, and ratio_name
    """
    select_cols = [cfg["datetime_col"]]
    for optional_col in ("plant_col", "asset_id_col"):
        if optional_col in cfg:
            select_cols.append(cfg[optional_col])
    select_cols += [
        cfg["primary_power_col"], cfg["secondary_col"],
        cfg["reference_col"], cfg["ratio_name"],
    ]
    seen: set[str] = set()
    unique_cols: list[str] = []
    for col in select_cols:
        if col not in seen:
            seen.add(col)
            unique_cols.append(col)
    return unique_cols
