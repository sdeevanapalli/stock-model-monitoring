# Pipeline Walkthrough

This document explains every component of the Stock Model Monitoring pipeline in depth — what it does, why it's designed that way, and how to customise it.

---

## Table of Contents

1. [Overview](#overview)
2. [ingest.py — Data Ingestion](#ingestpy)
3. [anomaly.py — Anomaly Detection](#anomalypy)
4. [export.py — Dashboard Export](#exportpy)
5. [Interpreting the Output CSVs](#interpreting-the-output-csvs)
6. [Customising Thresholds and Tickers](#customising-thresholds-and-tickers)
7. [Tableau Step-by-Step](#tableau-step-by-step)

---

## Overview

The pipeline follows a classic ETL (Extract → Transform → Load) pattern:

```
Yahoo Finance API
      │
      ▼
  ingest.py        ← Extract: download OHLCV for 60 symbols
      │
  data/*.csv       ← one file per ticker
      │
      ▼
 anomaly.py        ← Transform: flag statistical outliers
      │
 data/anomalies.csv
      │
      ▼
  export.py        ← Load: consolidate into Tableau-ready flat file
      │
 data/monitoring_dashboard.csv
      │
      ▼
   Tableau         ← Visualise
```

Each stage is deliberately a separate Python script so that:
- You can re-run just the anomaly step without re-fetching data (slow network call)
- Failures in one stage don't corrupt outputs from earlier stages
- Each file is independently testable

---

## ingest.py

### What it does

Calls `yfinance.download()` for each ticker symbol in `config.yaml`, validates the response, and writes one CSV per ticker to `data/`.

### Key design decisions

**Why yfinance?**
yfinance wraps the Yahoo Finance API with zero authentication required, making it ideal for portfolio and research projects. It returns adjusted OHLCV data and handles splits/dividends automatically when `auto_adjust=True`.

**Why one CSV per ticker?**
Columnar, per-symbol files allow:
- Incremental updates (only re-fetch stale tickers)
- Easy inspection ("let me look at just TSLA")
- Downstream stages to stream files rather than loading everything into memory at once

**Error handling**
If a ticker is delisted, mis-typed, or temporarily unavailable, `fetch_ticker()` catches the exception, logs a warning, and returns `None`. The calling loop skips it and continues — so a single bad symbol never aborts the entire run.

**Index tickers (^GSPC, ^NDX)**
yfinance handles `^` prefixes natively. The safe filename conversion strips `^` so the file is named `GSPC.csv`, not `^GSPC.csv`.

---

## anomaly.py

### What it does

Reads each per-ticker CSV and applies two independent statistical tests:

1. **Price anomaly** — based on daily log-returns
2. **Volume anomaly** — based on raw daily volume

Any day that fails a test is written as a row in `data/anomalies.csv`.

### The z-score method explained

A **z-score** measures how many standard deviations an observation sits from the mean of a reference distribution:

```
z = (x - μ) / σ
```

In a normal distribution:
- ~68% of values fall within z = ±1
- ~95% of values fall within z = ±2
- ~99.7% of values fall within z = ±3

Setting a threshold of **z = 2.5** means we flag roughly the top/bottom 1.2% of observations — the tail events that are most likely to signal real market stress rather than random noise.

### Rolling z-score (why rolling?)

A fixed-population z-score computed over the full history would flag early observations that were outliers relative to the *current* market regime, even if they were completely normal at the time. A **rolling window** (default: 30 trading days) anchors the reference distribution to recent behaviour, making the detector regime-aware.

The implementation uses `shift(1)` before computing the rolling statistics — this ensures the current day's return is never used to compute the mean/std it's being tested against (no look-ahead bias).

### Price anomaly logic

```python
log_return = log(Close_t / Close_{t-1})
rolling_mean = log_return.shift(1).rolling(30).mean()
rolling_std  = log_return.shift(1).rolling(30).std()
z_score = (log_return - rolling_mean) / rolling_std
flag if |z_score| > price_zscore_threshold
```

**Why log-return instead of percentage return?**
Log-returns are time-additive and approximately normally distributed, making them the correct input for a z-score test. Percentage returns have a bounded downside (-100%) and unbounded upside, which skews the distribution.

### Volume anomaly logic

```python
rolling_mean = Volume.shift(1).rolling(30).mean()
rolling_std  = Volume.shift(1).rolling(30).std()
z_score = (Volume - rolling_mean) / rolling_std
flag if |z_score| > volume_zscore_threshold
```

Volume spikes often precede or accompany significant price moves. Flagging them independently allows analysts to catch pre-move accumulation/distribution that the price test might miss.

### Severity classification

The severity label maps the *excess ratio* (how far beyond the threshold the z-score is) to a qualitative level:

| Excess ratio `|z| / threshold` | Severity |
|---|---|
| < 1.5× | low |
| 1.5× – 2.0× | medium |
| ≥ 2.0× | high |

For a threshold of 2.5:
- low: |z| ∈ (2.5, 3.75)
- medium: |z| ∈ (3.75, 5.0)
- high: |z| > 5.0

---

## export.py

### What it does

Reads all ticker CSVs and `anomalies.csv`, computes a fixed set of summary metrics for each ticker, and writes a single flat `monitoring_dashboard.csv`.

### Metrics computed

| Metric | Formula |
|---|---|
| `return_1d` | log(Close[-1] / Close[-2]) |
| `return_5d` | log(Close[-1] / Close[-6]) |
| `return_30d` | log(Close[-1] / Close[-31]) |
| `avg_volume_30d` | mean(Volume[-30:]) |
| `total_anomalies` | count of rows in anomalies.csv for this ticker |
| `high_severity` | count where severity == 'high' |
| `last_anomaly_date` | max(date) in anomalies.csv for this ticker |

### Why log-returns in the dashboard?

Log-returns are unit-consistent across stocks at different price levels. A $5 stock moving $0.50 and a $500 stock moving $50 both have a ~10% return — log-returns reflect this correctly, making cross-ticker comparison meaningful.

---

## Interpreting the Output CSVs

### data/anomalies.csv

Each row is one flagged event. Key columns:

- **type**: `price` or `volume`
- **value**: the raw measurement (log-return for price, raw volume for volume)
- **z_score**: how many standard deviations from the rolling mean
- **severity**: `low` / `medium` / `high`

Look for clusters of anomalies on the same date across many tickers — these often correspond to macro events (Fed announcements, earnings seasons, geopolitical shocks).

### data/monitoring_dashboard.csv

Each row is a ticker's current snapshot. Red flags:
- `high_severity > 0` — recent extreme events
- `return_30d < -0.10` — down >10% over the past month
- `total_anomalies / trading_days > 0.05` — more than 5% of days are anomalous (structurally volatile)

---

## Customising Thresholds and Tickers

### Add or remove tickers

Edit the `tickers` list in `config.yaml`. Any valid Yahoo Finance symbol works — equities, ETFs, indices (`^`), FX pairs, crypto (`BTC-USD`).

```yaml
tickers:
  - AAPL
  - BTC-USD      # Add crypto
  - EURUSD=X     # Add FX
```

Re-run `python pipeline/ingest.py` to fetch new symbols.

### Loosen anomaly detection (fewer flags)

Increase the thresholds:

```yaml
anomaly_detection:
  price_zscore_threshold: 3.0   # was 2.5
  volume_zscore_threshold: 2.5  # was 2.0
```

### Tighten anomaly detection (more flags)

Decrease the thresholds:

```yaml
anomaly_detection:
  price_zscore_threshold: 2.0
  volume_zscore_threshold: 1.5
```

### Change the rolling window

A shorter window (e.g., 10) makes the detector more reactive to recent volatility regime changes. A longer window (e.g., 60) produces a more stable baseline.

```yaml
anomaly_detection:
  rolling_window: 10   # More sensitive to recent regime changes
```

---

## Tableau Step-by-Step

See [`tableau/instructions.md`](tableau/instructions.md) for the complete guide. Here is a summary:

### 1. Connect

- Open Tableau → **Connect** → **Text file** → select `data/monitoring_dashboard.csv`
- Verify column types (dates as Date, returns as Number)

### 2. Build KPI table

- `Ticker` → Rows
- `Latest Price`, `Return 1d`, `Return 5d`, `Return 30d`, `Total Anomalies` → Columns
- Add diverging color on return columns (red/green centered at 0)

### 3. Build return bar chart

- `Ticker` → Columns, `Return 30d` → Rows
- Sort descending; add reference line at 0
- Color by `Return 30d` with diverging palette

### 4. Build anomaly scatter plot

- `Total Anomalies` → Columns, `Return 30d` → Rows
- `Ticker` → Label, `High Severity` → Size
- This surfaces the high-anomaly, low-return quadrant — tickers most in need of review

### 5. Build anomaly heat map (second data source: anomalies.csv)

- Connect `data/anomalies.csv` as a second source
- `Date (Month)` → Columns, `Type` → Rows, `Count(Ticker)` → Color
- `Severity` → Color with red/orange/yellow palette

### 6. Assemble dashboard

- New Dashboard → drag all four sheets into a 2×2 layout
- Add **Filter Action**: click ticker in KPI table → filter all other sheets
- Add title: "Stock Model Monitoring Dashboard"

### Recommended view for a portfolio presentation

Filter to just 10–15 representative tickers covering different sectors, sort the bar chart by 30d return, and screenshot the scatter plot to highlight any ticker sitting in the bottom-right quadrant (many anomalies, poor returns) as a discussion point.
