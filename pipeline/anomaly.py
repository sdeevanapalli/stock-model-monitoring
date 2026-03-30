"""
anomaly.py — Anomaly detection module for the Stock Model Monitoring pipeline.

Reads the per-ticker CSVs produced by ingest.py and applies two independent
z-score tests:

  1. **Price anomaly** — flags any trading day whose daily log-return deviates
     more than `price_zscore_threshold` standard deviations from the rolling
     mean of returns (computed over the previous `rolling_window` days).

  2. **Volume anomaly** — flags any day whose raw volume deviates more than
     `volume_zscore_threshold` standard deviations from the rolling mean of
     volume over the same window.

All flagged rows are combined into a single `anomalies.csv` with a severity
classification (low / medium / high) based on how far the observation sits
beyond the threshold.
"""

import logging
import os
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
    """
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path.resolve()}")
    with open(path) as fh:
        return yaml.safe_load(fh)


def setup_logging(level: str = "INFO", fmt: str = "%(asctime)s [%(levelname)s] %(name)s: %(message)s") -> None:
    """Configure root logger.

    Args:
        level: Logging level string (e.g., 'INFO', 'DEBUG').
        fmt:   Log message format string.
    """
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO), format=fmt)


def classify_severity(z_score: float, threshold: float) -> str:
    """Map how far a z-score exceeds the threshold to a severity label.

    The excess ratio is defined as ``abs(z_score) / threshold``:

    - excess < 1.5  → 'low'
    - 1.5 ≤ excess < 2.0 → 'medium'
    - excess ≥ 2.0 → 'high'

    Args:
        z_score:   The computed z-score for the observation.
        threshold: The configured threshold that was exceeded.

    Returns:
        One of 'low', 'medium', or 'high'.
    """
    excess = abs(z_score) / threshold
    if excess < 1.5:
        return "low"
    elif excess < 2.0:
        return "medium"
    return "high"


def detect_price_anomalies(
    df: pd.DataFrame,
    ticker: str,
    threshold: float,
    window: int,
) -> pd.DataFrame:
    """Detect trading days with abnormal daily log-returns.

    Computes the daily log-return series, then for each day calculates the
    z-score against the rolling mean and standard deviation of the *previous*
    `window` days (min_periods=5 to avoid false positives at the start of
    the series).  Days where |z-score| > threshold are flagged.

    Args:
        df:        DataFrame with at least 'Date' and 'Close' columns.
        ticker:    Ticker symbol string (used in output rows).
        threshold: Number of standard deviations that constitute an anomaly.
        window:    Rolling look-back window in trading days.

    Returns:
        DataFrame of anomalous rows with columns:
        [ticker, date, type, value, z_score, threshold, severity].
        Empty DataFrame if no anomalies are found.
    """
    log = logging.getLogger(__name__)
    if "Close" not in df.columns or len(df) < window + 5:
        log.warning("%s: insufficient data for price anomaly detection.", ticker)
        return pd.DataFrame()

    df = df.copy().sort_values("Date").reset_index(drop=True)
    df["log_return"] = np.log(df["Close"] / df["Close"].shift(1))

    rolling_mean = df["log_return"].shift(1).rolling(window=window, min_periods=5).mean()
    rolling_std = df["log_return"].shift(1).rolling(window=window, min_periods=5).std()

    # Avoid division by zero on constant-price stretches
    rolling_std = rolling_std.replace(0, np.nan)
    df["z_score"] = (df["log_return"] - rolling_mean) / rolling_std

    flagged = df[df["z_score"].abs() > threshold].dropna(subset=["z_score"])

    if flagged.empty:
        return pd.DataFrame()

    records = []
    for _, row in flagged.iterrows():
        records.append(
            {
                "ticker": ticker,
                "date": row["Date"],
                "type": "price",
                "value": round(float(row["log_return"]), 6),
                "z_score": round(float(row["z_score"]), 4),
                "threshold": threshold,
                "severity": classify_severity(float(row["z_score"]), threshold),
            }
        )

    log.debug("%s: %d price anomalies flagged.", ticker, len(records))
    return pd.DataFrame(records)


def detect_volume_anomalies(
    df: pd.DataFrame,
    ticker: str,
    threshold: float,
    window: int,
) -> pd.DataFrame:
    """Detect trading days with abnormally high or low trading volume.

    Computes a rolling mean and standard deviation of volume over the previous
    `window` days, then flags days where the z-score of raw volume exceeds
    the threshold.  Index tickers (e.g., ^GSPC) sometimes have zero volume and
    are skipped gracefully.

    Args:
        df:        DataFrame with at least 'Date' and 'Volume' columns.
        ticker:    Ticker symbol string (used in output rows).
        threshold: Number of standard deviations that constitute an anomaly.
        window:    Rolling look-back window in trading days.

    Returns:
        DataFrame of anomalous rows with columns:
        [ticker, date, type, value, z_score, threshold, severity].
        Empty DataFrame if no anomalies are found or volume data is missing.
    """
    log = logging.getLogger(__name__)
    if "Volume" not in df.columns or df["Volume"].sum() == 0:
        log.info("%s: no volume data — skipping volume anomaly detection.", ticker)
        return pd.DataFrame()

    if len(df) < window + 5:
        log.warning("%s: insufficient data for volume anomaly detection.", ticker)
        return pd.DataFrame()

    df = df.copy().sort_values("Date").reset_index(drop=True)
    df["Volume"] = pd.to_numeric(df["Volume"], errors="coerce")

    rolling_mean = df["Volume"].shift(1).rolling(window=window, min_periods=5).mean()
    rolling_std = df["Volume"].shift(1).rolling(window=window, min_periods=5).std()

    rolling_std = rolling_std.replace(0, np.nan)
    df["vol_z_score"] = (df["Volume"] - rolling_mean) / rolling_std

    flagged = df[df["vol_z_score"].abs() > threshold].dropna(subset=["vol_z_score"])

    if flagged.empty:
        return pd.DataFrame()

    records = []
    for _, row in flagged.iterrows():
        records.append(
            {
                "ticker": ticker,
                "date": row["Date"],
                "type": "volume",
                "value": round(float(row["Volume"]), 0),
                "z_score": round(float(row["vol_z_score"]), 4),
                "threshold": threshold,
                "severity": classify_severity(float(row["vol_z_score"]), threshold),
            }
        )

    log.debug("%s: %d volume anomalies flagged.", ticker, len(records))
    return pd.DataFrame(records)


def load_ticker_csv(csv_path: Path) -> Optional[pd.DataFrame]:
    """Read a single ticker CSV produced by ingest.py.

    Args:
        csv_path: Path to the CSV file.

    Returns:
        Parsed DataFrame with 'Date' as a datetime column, or None on error.
    """
    log = logging.getLogger(__name__)
    try:
        df = pd.read_csv(csv_path, parse_dates=["Date"])
        return df
    except Exception as exc:
        log.error("Could not read %s: %s", csv_path, exc)
        return None


def run_anomaly_detection(config: dict) -> pd.DataFrame:
    """Run price and volume anomaly detection across all ingested ticker files.

    Scans the raw data directory for CSV files, runs both detection functions
    on each, concatenates all flagged rows, and saves the result to the path
    specified by `config['output_paths']['anomalies_file']`.

    Args:
        config: Parsed configuration dictionary.

    Returns:
        Combined anomalies DataFrame (may be empty if nothing is flagged).
    """
    log = logging.getLogger(__name__)
    raw_dir = Path(config["output_paths"]["raw_data_dir"])
    anomalies_file = Path(config["output_paths"]["anomalies_file"])
    price_thresh: float = config["anomaly_detection"]["price_zscore_threshold"]
    vol_thresh: float = config["anomaly_detection"]["volume_zscore_threshold"]
    window: int = config["anomaly_detection"]["rolling_window"]

    csv_files = [
        f for f in raw_dir.glob("*.csv")
        if f.name not in ("anomalies.csv", "monitoring_dashboard.csv")
    ]
    log.info("Running anomaly detection on %d ticker files.", len(csv_files))

    all_anomalies: list[pd.DataFrame] = []

    for csv_path in sorted(csv_files):
        ticker = csv_path.stem.replace("_", "-")  # restore BRK_B → BRK-B style
        df = load_ticker_csv(csv_path)
        if df is None:
            continue

        # Prefer the Ticker column if present; fall back to filename stem
        if "Ticker" in df.columns and not df["Ticker"].empty:
            ticker = str(df["Ticker"].iloc[0])

        price_anom = detect_price_anomalies(df, ticker, price_thresh, window)
        vol_anom = detect_volume_anomalies(df, ticker, vol_thresh, window)

        if not price_anom.empty:
            all_anomalies.append(price_anom)
        if not vol_anom.empty:
            all_anomalies.append(vol_anom)

    if all_anomalies:
        combined = pd.concat(all_anomalies, ignore_index=True)
        combined = combined.sort_values(["ticker", "date"]).reset_index(drop=True)
    else:
        combined = pd.DataFrame(
            columns=["ticker", "date", "type", "value", "z_score", "threshold", "severity"]
        )

    anomalies_file.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(anomalies_file, index=False)
    log.info(
        "Anomaly detection complete: %d anomalies across %d tickers written to %s.",
        len(combined),
        combined["ticker"].nunique() if not combined.empty else 0,
        anomalies_file,
    )
    return combined


def main() -> None:
    """Entry point: load config, configure logging, and run anomaly detection."""
    script_dir = Path(__file__).parent
    config_path = script_dir.parent / "config.yaml"
    config = load_config(str(config_path))

    log_cfg = config.get("logging", {})
    setup_logging(level=log_cfg.get("level", "INFO"), fmt=log_cfg.get("format", "%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    log = logging.getLogger(__name__)

    # Resolve all paths relative to project root
    project_root = script_dir.parent
    config["output_paths"]["raw_data_dir"] = str(project_root / config["output_paths"]["raw_data_dir"])
    config["output_paths"]["anomalies_file"] = str(project_root / config["output_paths"]["anomalies_file"])

    anomalies = run_anomaly_detection(config)
    severity_counts = anomalies["severity"].value_counts().to_dict() if not anomalies.empty else {}
    print(
        f"\n[anomaly] Done. {len(anomalies)} anomalies flagged "
        f"({severity_counts.get('high', 0)} high, "
        f"{severity_counts.get('medium', 0)} medium, "
        f"{severity_counts.get('low', 0)} low)."
    )


if __name__ == "__main__":
    main()
