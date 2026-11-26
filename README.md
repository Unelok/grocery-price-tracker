# 🛒 Grocery Price Tracker

Parse **E.Leclerc Drive** receipt PDFs and track grocery prices over time with an interactive Streamlit dashboard.

## Features

- **PDF Parser** — extracts line-items (name, unit price, quantity, category) from E.Leclerc Drive order confirmations.
- **Data Pipeline** — incrementally imports PDFs in `factures/` into a consolidated CSV, with per-file failure reporting.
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

# 1. Import receipts → data/items.csv (subsequent runs reuse unchanged PDFs)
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
│   ├── pipeline.py      # Incremental imports, receipt cache, and CSV output
│   └── analytics.py     # Vectorized calendar aggregations
├── app.py               # Streamlit dashboard
├── tests/               # Synthetic-data regression and dashboard tests
├── scripts/benchmark.py # Isolated performance measurements
├── pyproject.toml       # Project metadata & dependencies
└── uv.lock              # Reproducible lock file
```

## Adding and refreshing receipts

Run commands from the project root. Drop new PDF files into `factures/<store>/` and click **Refresh receipts** in the dashboard sidebar, or re-run:

```bash
uv run python -m src.pipeline
```

Each refresh hashes the current PDFs and reuses unchanged records from `data/items.csv.cache.json`. New or modified PDFs are parsed; removed PDFs are omitted from the next successful import. Separate files are not deduplicated by order number. The CSV's columns and sorting remain unchanged.

To ignore cached records, click **Re-parse all PDFs** or run:

```bash
uv run python -m src.pipeline --force
```

The CLI also accepts `--root` and `--output` paths. The cache is stored beside the chosen output CSV and includes the source root, content fingerprints, and parser compatibility information. Corrupt or incompatible caches are reported and rebuilt. The CSV is replaced atomically; a cache-write failure is reported separately and does not invalidate a successfully saved CSV.

The cache contains receipt data just like the CSV. Keep real PDFs and derived data private; the default `factures/` and `data/` directories are excluded from Git.

### Failed receipts

- Valid receipts are imported even if other files fail. The sidebar and CLI show parsed, reused, and failed counts, plus the failed filenames and reasons.
- A changed receipt that fails parsing does not contribute its old cached rows to a partial import. Failed files are retried on the next refresh.
- If no usable receipts remain, the last successful CSV is not overwritten. The dashboard labels the failed refresh and displays the saved snapshot, or an actionable error if none exists.
- CLI exit status is **1 for partial or wholly failed imports**, even when a partial import saved valid rows; a fully successful import returns 0.

## Dashboard performance

Calendar aggregations use vectorized operations without copying the entire item table. Changing the item selector reruns only the price-tracker section; category, date, and search filters still update the whole dashboard.

CSV reads use a bounded cache keyed by file revision. A CLI-produced CSV update is picked up on the next full dashboard rerun, not an item-only interaction. All charts, styled detail tables, and the raw table remain available in their existing layout. Detailed tables are still generated eagerly, even inside collapsed expanders, so large datasets can still produce large table payloads.

## Tests and benchmarks

After `uv sync`, run:

```bash
uv run --no-sync python -B -m unittest discover -s tests -p "test_*.py"
uv run --no-sync python -B -m scripts.benchmark
```

The benchmark runs 1,536-row and 100,000-row synthetic datasets in separate processes, verifies the loaded row counts and weekly results, and reports repeated-run medians as JSON. It uses temporary CSVs and does not overwrite your saved data. `--rows` selects one size and `--repeats` controls the sample count.

To also compare forced parsing with unchanged incremental imports of your own PDFs:

```bash
uv run --no-sync python -B -m scripts.benchmark --receipts factures
```

Receipt benchmark outputs are temporary. Dashboard timings measure server-side AppTest execution, not browser/network latency; the `item_selection_full_script_seconds` field is a full-script measurement, not a fragment-only benchmark.

Tests use synthetic records rather than real receipts. When changing parser behavior or the cached-record format, bump `CACHE_VERSION` in [src/pipeline.py](src/pipeline.py) so previous results are rebuilt.
