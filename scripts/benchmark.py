"""Repeatable dashboard and receipt-import benchmarks with isolated output."""

from __future__ import annotations

import argparse
from contextlib import chdir
import json
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import pandas as pd
from streamlit.testing.v1 import AppTest

from src.analytics import weekly_category_spend
from src.pipeline import refresh_receipts

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


def synthetic_items(rows: int) -> pd.DataFrame:
    index = pd.RangeIndex(rows)
    return pd.DataFrame(
        {
            "date": pd.Timestamp("2020-01-01")
            + pd.to_timedelta(index // 40, unit="D"),
            "order_number": (index // 40).map(lambda n: f"order-{n:06d}"),
            "store": "synthetic-store",
            "category": (index % 12).map(lambda n: f"category-{n:02d}"),
            "description": (index % 500).map(lambda n: f"item-{n:04d}"),
            "unit_price": 1.0 + (index % 20) / 10,
            "quantity": 1,
            "total_price": 1.0 + (index % 20) / 10,
            "order_total": 80.0,
        }
    ).sort_values(["date", "category", "description"], ignore_index=True)


def benchmark_dashboard(rows: int, repeats: int) -> dict:
    frame = synthetic_items(rows)
    reference_times, vectorized_times, aggregation_times = [], [], []
    for _ in range(repeats):
        started = perf_counter()
        reference = frame["date"].dt.to_period("W").apply(lambda p: p.start_time)
        reference_times.append(perf_counter() - started)
        started = perf_counter()
        vectorized = frame["date"].dt.to_period("W").dt.start_time
        vectorized_times.append(perf_counter() - started)
        started = perf_counter()
        weekly_spend = weekly_category_spend(frame)
        aggregation_times.append(perf_counter() - started)
    pd.testing.assert_series_equal(reference, vectorized)
    expected_spend = (
        frame.assign(week=reference)
        .groupby(["week", "category"])["total_price"]
        .sum()
        .reset_index()
        .rename(columns={"total_price": "weekly_spend"})
    )
    pd.testing.assert_frame_equal(weekly_spend, expected_spend)

    with TemporaryDirectory(prefix="grocery-benchmark-") as directory, chdir(directory):
        Path("data").mkdir()
        frame.to_csv(Path("data") / "items.csv", index=False)
        app = AppTest.from_file(str(APP_PATH), default_timeout=60)
        started = perf_counter()
        app.run()
        first_render = perf_counter() - started
        _check_dashboard(app, rows)

        warm_times = []
        for _ in range(repeats):
            started = perf_counter()
            app.run()
            warm_times.append(perf_counter() - started)
            _check_dashboard(app, rows)

        started = perf_counter()
        app.selectbox[0].select_index(1).run()
        item_selection = perf_counter() - started
        _check_dashboard(app, rows)
        return {
            "rows": rows,
            "first_render_seconds": first_render,
            "warm_median_seconds": statistics.median(warm_times),
            "warm_seconds": warm_times,
            "item_selection_full_script_seconds": item_selection,
            "weekly_reference_median_seconds": statistics.median(reference_times),
            "weekly_vectorized_median_seconds": statistics.median(vectorized_times),
            "weekly_aggregation_median_seconds": statistics.median(aggregation_times),
            "chart_count": len(app.get("plotly_chart")),
            "table_count": len(app.dataframe),
            "table_proto_bytes": sum(table.proto.ByteSize() for table in app.dataframe),
        }


def _check_dashboard(app: AppTest, rows: int) -> None:
    if app.exception:
        raise RuntimeError("; ".join(str(error.message) for error in app.exception))
    if len(app.dataframe[-1].value) != rows:
        raise AssertionError(f"Dashboard did not load the expected {rows} rows")


def benchmark_imports(root: Path, repeats: int) -> dict:
    forced_times, incremental_times = [], []
    with TemporaryDirectory(prefix="grocery-import-benchmark-") as directory:
        output = Path(directory) / "items.csv"
        for _ in range(repeats):
            started = perf_counter()
            forced = refresh_receipts(root, output, force=True)
            forced_times.append(perf_counter() - started)
            if forced.failures:
                raise RuntimeError(f"Cannot benchmark a clean import: {forced.failures}")
        for _ in range(repeats):
            started = perf_counter()
            incremental = refresh_receipts(root, output)
            incremental_times.append(perf_counter() - started)
            if incremental.parsed or incremental.failures:
                raise AssertionError("Unchanged import parsed or skipped receipts")
            pd.testing.assert_frame_equal(incremental.data, forced.data)
    return {
        "operation": "receipt_import",
        "receipts": forced.parsed,
        "rows": len(forced.data),
        "forced_median_seconds": statistics.median(forced_times),
        "incremental_median_seconds": statistics.median(incremental_times),
        "incremental_parsed": incremental.parsed,
        "incremental_reused": incremental.reused,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, help="Run one dataset in this process.")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--receipts", type=Path, help="Also benchmark PDFs into temporary output.")
    args = parser.parse_args()
    if args.repeats < 1 or (args.rows is not None and args.rows < 2):
        parser.error("--repeats must be positive and --rows must be at least 2")
    if args.receipts is not None:
        print(json.dumps(benchmark_imports(args.receipts, args.repeats)), flush=True)
    if args.rows is not None:
        print(json.dumps(benchmark_dashboard(args.rows, args.repeats)))
        return
    for rows in (1536, 100_000):
        subprocess.run(
            [
                sys.executable, "-B", "-m", "scripts.benchmark",
                "--rows", str(rows), "--repeats", str(args.repeats),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
