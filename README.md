# Stock Model Monitoring

A production-grade Python data pipeline that ingests real-time and historical stock data, detects statistical anomalies, and exports a Tableau-ready dashboard CSV — built as a portfolio project demonstrating end-to-end quantitative data engineering.

---

## Tech Stack

| Layer | Technology |
|---|---|
| Data ingestion | [yfinance](https://github.com/ranaroussi/yfinance) |
| Data processing | pandas, NumPy |
| Anomaly detection | Rolling z-score (scipy-compatible) |
| Config management | PyYAML |
| Visualisation | Tableau Desktop / Tableau Public |
| Language | Python 3.11+ |

---

## Project Structure

```
stock-model-monitoring/
├── pipeline/
│   ├── ingest.py       # Fetch OHLCV data from Yahoo Finance
│   ├── anomaly.py      # Flag price and volume anomalies via z-score
│   └── export.py       # Consolidate metrics into Tableau-ready CSV
├── data/
│   ├── AAPL.csv        # One file per ticker (auto-generated)
│   ├── ...
│   ├── anomalies.csv   # All flagged anomaly rows
│   └── monitoring_dashboard.csv  # One row per ticker for Tableau
├── tableau/
│   └── instructions.md # Step-by-step Tableau setup guide
├── config.yaml         # All parameters: tickers, dates, thresholds
├── requirements.txt
├── README.md
└── WALKTHROUGH.md      # Deep-dive explanation of every component
```

---

## Setup

### 1. Install dependencies

```bash
cd stock-model-monitoring
pip install -r requirements.txt
```

### 2. (Optional) Edit config.yaml

Adjust `tickers`, `date_range`, and `anomaly_detection` thresholds as needed.

### 3. Run the pipeline

Each stage can be run individually or sequentially:

```bash
# Stage 1 — fetch data (saves one CSV per ticker to data/)
python pipeline/ingest.py

# Stage 2 — detect anomalies (saves data/anomalies.csv)
python pipeline/anomaly.py

# Stage 3 — export dashboard (saves data/monitoring_dashboard.csv)
python pipeline/export.py
```

Or run all three in sequence:

```bash
python pipeline/ingest.py && python pipeline/anomaly.py && python pipeline/export.py
```

---

## Output Files

| File | Description |
|---|---|
| `data/<TICKER>.csv` | Raw OHLCV history for each ticker |
| `data/anomalies.csv` | Every flagged anomaly row with severity rating |
| `data/monitoring_dashboard.csv` | Consolidated metrics — one row per ticker |

### monitoring_dashboard.csv columns

| Column | Description |
|---|---|
| `ticker` | Symbol |
| `latest_date` | Most recent trading date in the data |
| `latest_price` | Closing price on latest_date |
| `return_1d` / `return_5d` / `return_30d` | Log-returns over respective windows |
| `avg_volume_30d` | 30-day average daily volume |
| `total_anomalies` | Total anomaly count for the full period |
| `price_anomalies` | Count of price-type anomalies |
| `volume_anomalies` | Count of volume-type anomalies |
| `high_severity` | Count of high-severity anomalies |
| `last_anomaly_date` | Date of most recent anomaly |
| `data_start` / `data_end` | Date range coverage |
| `trading_days` | Number of rows of data |

---

## Loading into Tableau

See [`tableau/instructions.md`](tableau/instructions.md) for a full walkthrough including:
- Connecting Tableau to the CSV data source
- Recommended chart types (KPI cards, bar chart, anomaly scatter, heat map)
- Building an interactive dashboard with cross-filter actions
- Scheduling automated refreshes

---

## Customisation

- **Add tickers**: Edit the `tickers` list in `config.yaml`.
- **Change date range**: Edit `date_range.start_date` and `end_date`.
- **Tighten/loosen anomaly sensitivity**: Adjust `anomaly_detection.price_zscore_threshold` and `volume_zscore_threshold`.
- **Change the rolling window**: Edit `anomaly_detection.rolling_window` (default 30 days).
