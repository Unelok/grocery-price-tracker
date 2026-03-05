# 🛒 Grocery Price Tracker

Parse **E.Leclerc Drive** receipt PDFs and track grocery prices over time with an interactive Streamlit dashboard.

## Features

- **PDF Parser** — extracts line-items (name, unit price, quantity, category) from E.Leclerc Drive order confirmations.
- **Data Pipeline** — processes all PDFs in `factures/` into a consolidated CSV.
- **Dashboard** — Streamlit app with:
  - Basket cost over time
  - Spend by category (stacked area)
  - Category breakdown (pie chart)
  - Top items by total spend
  - Individual item price history
  - Biggest price movers (increases & decreases)

## Quick start

```bash
# Install dependencies
uv sync

# 1. Parse all receipts → data/items.csv
uv run python -m src.pipeline

# 2. Launch the dashboard
uv run streamlit run app.py
```

## Project structure

```
├── factures/            # Receipt PDFs organised by store
│   └── leclerc/
├── src/
│   ├── parser.py        # PDF text extraction + regex parsing
│   └── pipeline.py      # Batch processing → CSV
├── app.py               # Streamlit dashboard
├── pyproject.toml       # Project metadata & dependencies
└── uv.lock              # Reproducible lock file
```

## Adding new receipts

Drop new PDF files into `factures/<store>/` and click **Re-parse all PDFs** in the dashboard sidebar (or re-run the pipeline).
