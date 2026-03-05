"""Process all receipt PDFs into a consolidated pandas DataFrame / CSV."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.parser import parse_receipt

FACTURES_DIR = Path("factures")
DATA_DIR = Path("data")
CSV_PATH = DATA_DIR / "items.csv"


def process_all(
    root: Path = FACTURES_DIR,
    output: Path = CSV_PATH,
) -> pd.DataFrame:
    """Walk *root* for PDFs, parse each one, and return a unified DataFrame.

    The DataFrame is also written to *output* as CSV for caching.
    """
    records: list[dict] = []

    pdf_files = sorted(root.rglob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found under {root}")

    for pdf in pdf_files:
        receipt = parse_receipt(pdf)
        store_name = pdf.parent.name  # e.g. "leclerc"
        for item in receipt.items:
            records.append(
                {
                    "date": receipt.order_date,
                    "order_number": receipt.order_number,
                    "store": store_name,
                    "category": item.category,
                    "description": item.description,
                    "unit_price": item.unit_price,
                    "quantity": item.quantity,
                    "total_price": item.total_price,
                    "order_total": receipt.total,
                }
            )

    df = pd.DataFrame(records)
    df["date"] = pd.to_datetime(df["date"])
    df.sort_values(["date", "category", "description"], inplace=True)
    df.reset_index(drop=True, inplace=True)

    output.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(output, index=False)
    print(f"✔ Wrote {len(df)} line-items from {len(pdf_files)} receipts → {output}")
    return df


if __name__ == "__main__":
    process_all()
