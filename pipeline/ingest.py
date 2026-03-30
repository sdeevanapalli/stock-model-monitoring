"""
ingest.py — Data ingestion module for the Stock Model Monitoring pipeline.

Fetches historical OHLCV data for all configured tickers using yfinance,
validates and cleans each dataset, then persists one CSV per ticker to the
raw data directory defined in config.yaml.
"""

import logging
import os
import sys
from pathlib import Path
from typing import Optional

import pandas as pd
import yaml
import yfinance as yf


def setup_logging(level: str = "INFO", fmt: str = "%(asctime)s [%(levelname)s] %(name)s: %(message)s") -> None:
    """Configure root logger with the given level and format string.

    Args:
        level: Logging level string (e.g., 'INFO', 'DEBUG').
        fmt:   Log message format string.
    """
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=fmt)


def load_config(config_path: str = "config.yaml") -> dict:
    """Load and parse the YAML configuration file.

    Args:
        config_path: Path to the config.yaml file, relative to CWD or absolute.

    Returns:
        Parsed configuration as a nested dictionary.

    Raises:
        FileNotFoundError: If config_path does not exist.
        yaml.YAMLError: If the file cannot be parsed.
    """
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path.resolve()}")
    with open(path, "r") as fh:
        return yaml.safe_load(fh)


def fetch_ticker(
    ticker: str,
    start_date: str,
    end_date: str,
) -> Optional[pd.DataFrame]:
    """Download historical OHLCV data for a single ticker via yfinance.

    Downloads daily-frequency data for the given date range, drops rows where
    all price columns are NaN, and resets the index so 'Date' is a plain column.

    Args:
        ticker:     The ticker symbol (e.g., 'AAPL', '^GSPC').
        start_date: ISO-format start date string (inclusive), e.g. '2023-01-01'.
        end_date:   ISO-format end date string (inclusive), e.g. '2025-12-31'.

    Returns:
        A DataFrame with columns [Date, Open, High, Low, Close, Volume] and one
        row per trading day, or None if the download fails or returns no data.
    """
    log = logging.getLogger(__name__)
    try:
        df = yf.download(ticker, start=start_date, end=end_date, progress=False, auto_adjust=True)
        if df.empty:
            log.warning("No data returned for %s — skipping.", ticker)
            return None

        # Flatten MultiIndex columns that yfinance sometimes produces
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] for col in df.columns]

        df = df.dropna(subset=["Close"])
        df.index.name = "Date"
        df = df.reset_index()
        df["Ticker"] = ticker
        log.debug("Fetched %d rows for %s.", len(df), ticker)
        return df

    except Exception as exc:
        log.error("Failed to fetch %s: %s", ticker, exc)
        return None


def save_ticker_csv(df: pd.DataFrame, ticker: str, output_dir: str) -> Path:
    """Persist a ticker's DataFrame to a CSV file in the output directory.

    Sanitises the ticker symbol so characters like '^' and '-' don't break
    file-system paths (e.g., '^GSPC' → 'GSPC', 'BRK-B' → 'BRK_B').

    Args:
        df:         DataFrame returned by fetch_ticker().
        ticker:     Original ticker symbol string.
        output_dir: Directory path where the CSV will be written.

    Returns:
        Path object pointing to the written file.
    """
    log = logging.getLogger(__name__)
    safe_name = ticker.replace("^", "").replace("-", "_")
    out_path = Path(output_dir) / f"{safe_name}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_path, index=False)
    log.debug("Saved %s → %s", ticker, out_path)
    return out_path


def run_ingestion(config: dict) -> list[str]:
    """Execute the full ingestion pipeline for all configured tickers.

    Iterates through the tickers list in config, calls fetch_ticker() for each,
    skips failures gracefully, and saves successful results to CSV.

    Args:
        config: Parsed configuration dictionary (from load_config()).

    Returns:
        List of ticker symbols that were successfully fetched and saved.
    """
    log = logging.getLogger(__name__)
    tickers: list[str] = config["tickers"]
    start_date: str = config["date_range"]["start_date"]
    end_date: str = config["date_range"]["end_date"]
    output_dir: str = config["output_paths"]["raw_data_dir"]

    log.info("Starting ingestion: %d tickers, %s to %s.", len(tickers), start_date, end_date)

    successful: list[str] = []
    for ticker in tickers:
        log.info("Fetching %s …", ticker)
        df = fetch_ticker(ticker, start_date, end_date)
        if df is not None:
            save_ticker_csv(df, ticker, output_dir)
            successful.append(ticker)
        else:
            log.warning("Skipping %s (no data).", ticker)

    log.info("Ingestion complete: %d/%d tickers saved.", len(successful), len(tickers))
    return successful


def main() -> None:
    """Entry point: load config, configure logging, and run ingestion."""
    # Resolve config relative to the project root (one level up from pipeline/)
    script_dir = Path(__file__).parent
    config_path = script_dir.parent / "config.yaml"

    config = load_config(str(config_path))
    log_cfg = config.get("logging", {})
    setup_logging(level=log_cfg.get("level", "INFO"), fmt=log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

    log = logging.getLogger(__name__)

    # Make output path relative to project root
    project_root = script_dir.parent
    config["output_paths"]["raw_data_dir"] = str(project_root / config["output_paths"]["raw_data_dir"])

    successful = run_ingestion(config)
    log.info("Pipeline summary — tickers fetched: %d", len(successful))
    print(f"\n[ingest] Done. {len(successful)} tickers saved to {config['output_paths']['raw_data_dir']}")


if __name__ == "__main__":
    main()
