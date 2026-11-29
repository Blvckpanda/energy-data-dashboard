"""
main.py

Thin CLI entry point for the Energy Operations Data Dashboard.
Parses command-line arguments and delegates all execution to the shared
orchestration facade in pipeline.py, streaming stage notices and DataFrame
head previews to stdout while catching unexpected errors cleanly.

Fully registry-driven: the --schema choices, and every downstream
schema behaviour, come from config.SCHEMA_REGISTRY. The solar_weather
schema is the one two-file input: --weather-file supplies its
plant-level sensor CSV and is rejected for every single-file schema.
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

import config
import pipeline

# Re-exported from pipeline.py so tests (such as conftest.wind_harness)
# continue to exercise the single canonical post-clean stage tuple.
POST_CLEAN_STAGES = pipeline.POST_CLEAN_STAGES


def _configure_stdio() -> None:
    """
    Ensure stdout and stderr handle UTF-8 cleanly on all platforms.

    Windows terminals and redirected pipes often default to cp1252,
    which raises UnicodeEncodeError on stage arrows ('→') and units
    ('×', '°', '²'). Reconfiguring to UTF-8 with 'replace' fallback
    prevents console crashes without altering output content.

    Returns:
        None
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _print_analyse_previews(results: dict[str, pd.DataFrame]) -> None:
    """
    Print DataFrame head previews for each analysis table to stdout.

    Parameters:
        results (dict[str, pd.DataFrame]): analysis results dictionary
            returned by analyse.analyse()

    Returns:
        None
    """
    for key, result_df in results.items():
        print(f"\n--- {key} ({len(result_df)} rows) ---")
        print(result_df.head())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """
    Parse and return command-line arguments.

    Parameters:
        argv (list[str] | None): argument list to parse. None uses
            sys.argv (the normal CLI path); tests pass explicit lists.

    Returns:
        argparse.Namespace with attributes:
            file         (Path | None): path to a single CSV file
            folder       (Path | None): path to a folder of CSV files
            output       (Path):        path to the output directory
            schema       (str):         a schema name from
                                        config.SCHEMA_REGISTRY
            format       (str):         "excel", "html", or "both"
            weather_file (Path | None): plant-level weather sensor CSV,
                                        required only for solar_weather
            dc_scale     (float):       explicit multiplier for DC power
                                        (default 1.0)
            log_path     (Path | None): optional override for the
                                        append-only quality log path
    """
    parser = argparse.ArgumentParser(
        prog="main.py",
        description=(
            "Energy Operations Data Dashboard — "
            "ingest SCADA CSV data, clean it, analyse it, "
            "and export Excel and/or HTML reports."
        ),
    )
    parser.add_argument(
        "--file",
        type=Path,
        metavar="FILE",
        help="Path to a single SCADA CSV file to process.",
    )
    parser.add_argument(
        "--folder",
        type=Path,
        metavar="FOLDER",
        help="Path to a folder of SCADA CSV files (batch mode).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        metavar="OUTPUT",
        default=config.OUTPUT_DIR,
        help="Directory to write the report to. Defaults to the "
             "project's output/ directory (config.OUTPUT_DIR).",
    )
    parser.add_argument(
        "--schema",
        choices=sorted(config.SCHEMA_REGISTRY.keys()),
        default="wind",
        help="SCADA schema to use (choices from config.SCHEMA_REGISTRY; "
             "default: wind).",
    )
    parser.add_argument(
        "--weather-file",
        type=Path,
        metavar="WEATHER",
        help="Path to the plant-level weather sensor CSV. Required for "
             "--schema solar_weather; not valid for any other schema.",
    )
    parser.add_argument(
        "--dc-scale",
        type=float,
        default=1.0,
        metavar="FACTOR",
        help="Explicit multiplier for DC power before analysis (default: 1.0). "
             "Valid only for schemas with a DC power column (e.g. 0.1 for "
             "Kaggle Solar Plant 1 where DC_POWER is exported at ~10x AC "
             "scale).",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=None,
        metavar="LOG",
        help="Optional path to the append-only data quality log "
             "(defaults to logs/data_quality.log).",
    )
    parser.add_argument(
        "--format",
        choices=["excel", "html", "both"],
        default="excel",
        help="Report format: excel (default), html, or both.",
    )
    return parser.parse_args(argv)


def run_single(
    file_path: Path,
    output_dir: Path,
    schema: str,
    fmt: str,
    weather_file: Path | None = None,
    dc_scale: float = 1.0,
    log_path: Path | None = None,
) -> None:
    """
    Run the full pipeline on a single CSV file via pipeline.run_from_paths().

    Parameters:
        file_path (Path): path to the SCADA CSV file to process
        output_dir (Path): directory to write the report and charts to
        schema (str): a schema name from config.SCHEMA_REGISTRY
        fmt (str): report format — "excel", "html", or "both"
        weather_file (Path | None): plant-level weather sensor CSV,
            required only when the schema declares a weather contract
        dc_scale (float): explicit multiplier for DC power (default 1.0)
        log_path (Path | None): optional quality-log path override

    Returns:
        None

    Side effects:
        - Prints stage summaries and previews to stdout
        - Appends entries to the quality log (config.LOG_PATH by default)
        - Writes .png files to output_dir/charts/
        - Writes one or more report files to output_dir
    """
    pipeline.run_from_paths(
        file_path=file_path,
        schema=schema,
        output_dir=output_dir,
        weather_file=weather_file,
        fmt=fmt,
        dc_scale=dc_scale,
        log_path=log_path,
        log=print,
        on_analyse=_print_analyse_previews,
    )


def run_batch(
    folder_path: Path,
    output_dir: Path,
    schema: str,
    fmt: str,
    dc_scale: float = 1.0,
    log_path: Path | None = None,
) -> None:
    """
    Run the pipeline on all .csv files in a folder via pipeline.run_batch().

    Parameters:
        folder_path (Path): directory containing SCADA CSV files
        output_dir (Path): directory to write the consolidated report
                           and charts to
        schema (str): a schema name from config.SCHEMA_REGISTRY
        fmt (str): report format — "excel", "html", or "both"
        dc_scale (float): explicit multiplier for DC power (default 1.0)
        log_path (Path | None): optional quality-log path override

    Returns:
        None

    Side effects:
        - Prints stage summaries and previews to stdout
        - Appends entries to the quality log (one set per file)
        - Writes .png files to output_dir/charts/
        - Writes one or more consolidated report files to output_dir
    """
    pipeline.run_batch(
        folder_path=folder_path,
        schema=schema,
        output_dir=output_dir,
        fmt=fmt,
        dc_scale=dc_scale,
        log_path=log_path,
        log=print,
        on_analyse=_print_analyse_previews,
    )


def _run_pipeline(
    df: pd.DataFrame,
    run_id: str | list[str],
    output_dir: Path,
    schema: str,
    fmt: str,
    log_path: Path | None = None,
) -> None:
    """
    Run the shared post-clean stages via pipeline.run_post_clean().

    Parameters:
        df (pd.DataFrame): clean DataFrame (single file or batch-
                           concatenated with a source_file column)
        run_id (str | list[str]): this run's UUID, or the list of
                                  per-file UUIDs in batch mode
        output_dir (Path): directory to write the report and charts to
        schema (str): a schema name from config.SCHEMA_REGISTRY
        fmt (str): "excel", "html", or "both"
        log_path (Path | None): optional quality-log path override

    Returns:
        None
    """
    pipeline.run_post_clean(
        clean_df=df,
        run_ids=run_id,
        schema=schema,
        output_dir=output_dir,
        fmt=fmt,
        log_path=log_path,
        log=print,
        on_analyse=_print_analyse_previews,
    )


def main() -> None:
    """
    Orchestrate the CLI. Dispatches to run_single() or run_batch() based
    on which flag was provided, wrapping any unexpected errors cleanly.

    Returns:
        None
    """
    _configure_stdio()
    try:
        args = parse_args()

        if args.file and args.folder:
            sys.exit("Error: Provide either --file or --folder, not both.")

        if not args.file and not args.folder:
            sys.exit("Error: You must provide either --file or --folder.")

        if args.weather_file and args.folder:
            sys.exit(
                "Error: --weather-file is only valid with --file; batch "
                "mode cannot pair one weather file with many generation files."
            )

        if args.file:
            run_single(
                args.file, args.output, args.schema, args.format,
                weather_file=args.weather_file,
                dc_scale=args.dc_scale,
                log_path=args.log_path,
            )
        else:
            run_batch(
                args.folder, args.output, args.schema, args.format,
                dc_scale=args.dc_scale,
                log_path=args.log_path,
            )
    except SystemExit:
        raise
    except Exception as e:
        sys.exit(f"Unexpected error: {e}")


if __name__ == "__main__":
    main()
