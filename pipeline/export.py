"""
export.py — Dashboard export module for the Stock Model Monitoring pipeline.

Reads all per-ticker CSVs and the anomalies.csv produced by previous pipeline
stages, then computes a single consolidated `monitoring_dashboard.csv` with one
row per ticker.  This file is designed to be loaded directly into Tableau as a
flat data source for KPI cards, trend lines, and anomaly scatter plots.

Columns in the output:
    ticker          — Symbol string
    latest_date     — Most recent trading date in the data
    latest_price    — Closing price on latest_date
    return_1d       — 1-day log-return (latest vs. previous close)
    return_5d       — 5-trading-day log-return
    return_30d      — 30-trading-day log-return
    avg_volume_30d  — 30-day average volume
    total_anomalies — Total anomaly count across the full date range
    price_anomalies — Count of price-type anomalies
    volume_anomalies— Count of volume-type anomalies
    high_severity   — Count of 'high' severity anomalies
    last_anomaly_date — Date of the most recent anomaly (or blank)
    data_start      — Earliest date in the ticker's data
    data_end        — Latest date in the ticker's data
    trading_days    — Total number of rows in the ticker's CSV
"""

import logging
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yaml


def load_config(config_path: str = "config.yaml") -> dict:
    """Load and parse the YAML configuration file.

    Args:
        config_path: Absolute or CWD-relative path to config.yaml.

    Returns:
        Parsed configuration dictionary.

    Raises:
        FileNotFoundError: If config_path does not exist.
    """
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path.resolve()}")
    with open(path) as fh:
        return yaml.safe_load(fh)


def setup_logging(level: str = "INFO", fmt: str = "%(asctime)s [%(levelname)s] %(name)s: %(message)s") -> None:
    """Configure root logger.

    Args:
        level: Logging level string.
        fmt:   Log message format string.
    """
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=fmt)


def compute_log_return(series: pd.Series, periods: int) -> Optional[float]:
    """Compute the log-return over a given number of periods.

    Uses the last observation vs. the observation `periods` rows earlier.
    Returns None if the series is too short or contains NaN at either endpoint.

    Args:
        series:  Closing price series, ordered oldest → newest.
        periods: Number of trading days to look back.

    Returns:
        Log-return as a float, or None.
    """
    if len(series) <= periods:
        return None
    end_val = series.iloc[-1]
    start_val = series.iloc[-(periods + 1)]
    if pd.isna(end_val) or pd.isna(start_val) or start_val <= 0:
        return None
    return float(np.log(end_val / start_val))


def summarise_ticker(
    df: pd.DataFrame,
    ticker: str,
    anomaly_df: pd.DataFrame,
) -> dict:
    """Build a single-row summary dictionary for one ticker.

    Computes price returns, average volume, and merges in anomaly counts
    from the combined anomalies DataFrame.

    Args:
        df:         Per-ticker OHLCV DataFrame (Date sorted ascending).
        ticker:     Ticker symbol string.
        anomaly_df: Full anomalies DataFrame (all tickers).

    Returns:
        Dictionary suitable for a single row in the dashboard CSV.
    """
    df = df.sort_values("Date").reset_index(drop=True)
    close = df["Close"]

    latest_date = df["Date"].iloc[-1]
    latest_price = close.iloc[-1]

    ticker_anomalies = anomaly_df[anomaly_df["ticker"] == ticker] if not anomaly_df.empty else pd.DataFrame()

    last_anomaly_date = (
        str(ticker_anomalies["date"].max().date())
        if not ticker_anomalies.empty and pd.notna(ticker_anomalies["date"].max())
        else ""
    )

    avg_volume = float(df["Volume"].tail(30).mean()) if "Volume" in df.columns and df["Volume"].sum() > 0 else 0.0

    return {
        "ticker": ticker,
        "latest_date": str(latest_date.date()) if hasattr(latest_date, "date") else str(latest_date),
        "latest_price": round(float(latest_price), 4),
        "return_1d": round(compute_log_return(close, 1) or 0.0, 6),
        "return_5d": round(compute_log_return(close, 5) or 0.0, 6),
        "return_30d": round(compute_log_return(close, 30) or 0.0, 6),
        "avg_volume_30d": round(avg_volume, 0),
        "total_anomalies": len(ticker_anomalies),
        "price_anomalies": int((ticker_anomalies["type"] == "price").sum()) if not ticker_anomalies.empty else 0,
        "volume_anomalies": int((ticker_anomalies["type"] == "volume").sum()) if not ticker_anomalies.empty else 0,
        "high_severity": int((ticker_anomalies["severity"] == "high").sum()) if not ticker_anomalies.empty else 0,
        "last_anomaly_date": last_anomaly_date,
        "data_start": str(df["Date"].iloc[0].date()) if hasattr(df["Date"].iloc[0], "date") else str(df["Date"].iloc[0]),
        "data_end": str(df["Date"].iloc[-1].date()) if hasattr(df["Date"].iloc[-1], "date") else str(df["Date"].iloc[-1]),
        "trading_days": len(df),
    }


def load_anomalies(anomalies_path: Path) -> pd.DataFrame:
    """Load the anomalies CSV produced by anomaly.py.

    Args:
        anomalies_path: Path to anomalies.csv.

    Returns:
        DataFrame with parsed 'date' column, or an empty DataFrame if the file
        does not exist or cannot be read.
    """
    log = logging.getLogger(__name__)
    if not anomalies_path.exists():
        log.warning("anomalies.csv not found at %s — anomaly columns will be zero.", anomalies_path)
        return pd.DataFrame()
    try:
        return pd.read_csv(anomalies_path, parse_dates=["date"])
    except Exception as exc:
        log.error("Could not read anomalies file: %s", exc)
        return pd.DataFrame()


def run_export(config: dict) -> pd.DataFrame:
    """Build and save the monitoring dashboard CSV.

    Iterates over all per-ticker CSVs in the raw data directory, calls
    summarise_ticker() for each, and writes the consolidated output to the
    path defined in config.

    Args:
        config: Parsed configuration dictionary.

    Returns:
        The monitoring dashboard DataFrame.
    """
    log = logging.getLogger(__name__)
    raw_dir = Path(config["output_paths"]["raw_data_dir"])
    anomalies_file = Path(config["output_paths"]["anomalies_file"])
    dashboard_file = Path(config["output_paths"]["dashboard_file"])

    anomaly_df = load_anomalies(anomalies_file)

    csv_files = sorted(
        f for f in raw_dir.glob("*.csv")
        if f.name not in ("anomalies.csv", "monitoring_dashboard.csv")
    )
    log.info("Building dashboard from %d ticker files.", len(csv_files))

    rows: list[dict] = []
    for csv_path in csv_files:
        try:
            df = pd.read_csv(csv_path, parse_dates=["Date"])
            if df.empty or "Close" not in df.columns:
                log.warning("Skipping %s — empty or missing Close column.", csv_path.name)
                continue

            # Prefer Ticker column; fall back to filename
            ticker = str(df["Ticker"].iloc[0]) if "Ticker" in df.columns else csv_path.stem

            row = summarise_ticker(df, ticker, anomaly_df)
            rows.append(row)
            log.debug("Summarised %s.", ticker)

        except Exception as exc:
            log.error("Failed to process %s: %s", csv_path.name, exc)

    dashboard = pd.DataFrame(rows)
    if not dashboard.empty:
        dashboard = dashboard.sort_values("ticker").reset_index(drop=True)

    dashboard_file.parent.mkdir(parents=True, exist_ok=True)
    dashboard.to_csv(dashboard_file, index=False)
    log.info("Dashboard written to %s (%d rows).", dashboard_file, len(dashboard))
    return dashboard


def print_summary(dashboard: pd.DataFrame) -> None:
    """Print a human-readable pipeline summary to stdout.

    Args:
        dashboard: The monitoring dashboard DataFrame returned by run_export().
    """
    if dashboard.empty:
        print("\n[export] Dashboard is empty — check earlier pipeline stages.")
        return

    total_anomalies = int(dashboard["total_anomalies"].sum())
    high_sev = int(dashboard["high_severity"].sum())
    top_anomalous = dashboard.nlargest(5, "total_anomalies")[["ticker", "total_anomalies", "latest_price"]]

    print(f"\n[export] Dashboard Summary")
    print(f"  Tickers:         {len(dashboard)}")
    print(f"  Total anomalies: {total_anomalies} ({high_sev} high-severity)")
    print(f"\n  Top 5 most anomalous tickers:")
    for _, row in top_anomalous.iterrows():
        print(f"    {row['ticker']:<10} {int(row['total_anomalies'])} anomalies  latest=${row['latest_price']:.2f}")


def main() -> None:
    """Entry point: load config, configure logging, and run export."""
    script_dir = Path(__file__).parent
    config_path = script_dir.parent / "config.yaml"
    config = load_config(str(config_path))

    log_cfg = config.get("logging", {})
    setup_logging(level=log_cfg.get("level", "INFO"), fmt=log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

    project_root = script_dir.parent
    config["output_paths"]["raw_data_dir"] = str(project_root / config["output_paths"]["raw_data_dir"])
    config["output_paths"]["anomalies_file"] = str(project_root / config["output_paths"]["anomalies_file"])
    config["output_paths"]["dashboard_file"] = str(project_root / config["output_paths"]["dashboard_file"])

    dashboard = run_export(config)
    print_summary(dashboard)


if __name__ == "__main__":
    main()
