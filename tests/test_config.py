"""Sanity checks on the schema registry structure itself."""

import config

REQUIRED_KEYS = {
    "required_columns", "datetime_col", "date_format",
    "critical_columns", "median_fill_columns", "primary_power_col",
    "secondary_col", "reference_col", "ratio_name",
    "min_primary", "min_reference",
    "primary_label", "secondary_label", "ratio_label",
    "asset_label", "display_names", "interval_minutes",
    "scatter_reference", "distribution", "anomaly",
}


def test_all_schemas_present():
    assert set(config.SCHEMA_REGISTRY.keys()) == {
        "wind", "solar", "solar_weather", "hydro",
    }


def test_every_schema_has_all_required_keys():
    for name, cfg in config.SCHEMA_REGISTRY.items():
        missing = REQUIRED_KEYS - set(cfg.keys())
        assert not missing, f"{name} schema missing keys: {missing}"


def test_display_names_cover_all_required_columns():
    """Every required CSV column has a plain-English display name."""
    for name, cfg in config.SCHEMA_REGISTRY.items():
        required = list(cfg["required_columns"])
        required += list(cfg.get("weather_required_columns", []))
        for col in required:
            assert col in cfg["display_names"], (
                f"{name}: no display name for required column {col!r}"
            )


def test_scatter_reference_kind_is_valid():
    for name, cfg in config.SCHEMA_REGISTRY.items():
        assert cfg["scatter_reference"] in {
            "column", "identity", "ratio_slope",
        }, name


def test_excel_sheet_names_fit_within_31_char_limit():
    """Excel rejects or repairs sheet titles longer than 31 characters."""
    assert len(config.POWER_CURVE_SHEET_NAME) <= 31
    assert len(config.PLANT_SUMMARY_SHEET_NAME) <= 31


def test_distribution_spec_is_well_formed():
    for name, cfg in config.SCHEMA_REGISTRY.items():
        spec = cfg["distribution"]
        if spec["kind"] == "bins":
            assert spec["col"] in cfg["required_columns"], name
            assert int(spec["bins"]) > 0, name
        elif spec["kind"] == "group_mean":
            assert spec["group_col"] in cfg["required_columns"], name
            assert spec["value_col"] in cfg["required_columns"], name
        else:
            raise AssertionError(f"{name}: unknown distribution kind {spec['kind']!r}")


def test_interval_minutes_are_positive():
    for name, cfg in config.SCHEMA_REGISTRY.items():
        assert isinstance(cfg["interval_minutes"], int)
        assert cfg["interval_minutes"] > 0, name


def test_anomaly_constants_and_registry_exist():
    for name in (
        "ANOMALY_WIND_CURTAILMENT_MIN_WS",
        "ANOMALY_MAD_K",
        "ANOMALY_MAD_SCALE",
        "ANOMALY_MIN_REL_DEVIATION",
        "ANOMALY_MIN_EXPECTED_KW",
        "ANOMALY_ROLLING_WINDOW_DURATION",
        "ANOMALY_ROLLING_DROP_PCT",
        "ANOMALY_SOLAR_MIN_PEERS",
        "ANOMALY_SOLAR_MIN_PEER_MEDIAN_KW",
        "ANOMALY_SOLAR_PEER_UNDERPERF_PCT",
        "ANOMALY_IRRADIANCE_BIN_WIDTH",
        "ANOMALY_IRRADIANCE_MIN_SAMPLES",
        "ANOMALY_PLANT_ASSET_LABEL",
        "ANOMALY_MWH_THRESHOLD_KWH",
    ):
        assert hasattr(config, name), name
    assert 0 < config.ANOMALY_ROLLING_DROP_PCT < 1
    assert set(config.ANOMALY_TYPE_LABELS.keys()) == set(
        config.ANOMALY_TYPE_COLORS.keys()
    )
    for schema_name, cfg in config.SCHEMA_REGISTRY.items():
        assert cfg["anomaly"]["strategy"] in {
            "power_curve_residual",
            "inverter_peer",
        }, schema_name


def test_solar_plant_and_asset_keys_scoped_to_anomaly_only():
    """Keep plant_col/asset_id_col out of top-level solar config so
    analyse.py and narrative.py behaviour for solar stays unchanged."""
    solar_cfg = config.SCHEMA_REGISTRY["solar"]
    assert "plant_col" not in solar_cfg
    assert "asset_id_col" not in solar_cfg
    assert solar_cfg["anomaly"]["plant_col"] == config.COL_PLANT_ID
    assert solar_cfg["anomaly"]["asset_id_col"] == config.COL_SOURCE_KEY
