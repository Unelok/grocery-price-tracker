"""Process all receipt PDFs into a consolidated pandas DataFrame / CSV."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
import hashlib
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from typing import TextIO

import pandas as pd
import pypdf
from pypdf.errors import PyPdfError

from src.parser import Receipt, parse_receipt

FACTURES_DIR = Path("factures")
DATA_DIR = Path("data")
CSV_PATH = DATA_DIR / "items.csv"

# Bump when parsing or cached-record semantics change.
CACHE_VERSION = 1
COLUMNS = [
    "date", "order_number", "store", "category", "description",
    "unit_price", "quantity", "total_price", "order_total",
]
TEXT_COLUMNS = ("date", "order_number", "store", "category", "description")
PRICE_COLUMNS = ("unit_price", "total_price", "order_total")
type Record = dict[str, str | int | float]


@dataclass(frozen=True)
class ImportFailure:
    path: Path
    message: str


@dataclass
class ImportResult:
    data: pd.DataFrame
    parsed: int
    reused: int
    failures: tuple[ImportFailure, ...] = ()
    warnings: tuple[str, ...] = ()


class ImportFailedError(RuntimeError):
    def __init__(
        self,
        root: Path,
        failures: tuple[ImportFailure, ...],
        warnings: tuple[str, ...] = (),
    ) -> None:
        super().__init__(f"No usable receipts found under {root}; no data was written.")
        self.failures = failures
        self.warnings = warnings


@dataclass
class _CachedReceipt:
    sha256: str
    records: list[Record]


def _decode_entry(value: object) -> _CachedReceipt:
    if not isinstance(value, dict):
        raise ValueError("invalid receipt entry")
    digest, rows = value.get("sha256"), value.get("records")
    if (
        not isinstance(digest, str)
        or len(digest) != 64
        or any(char not in "0123456789abcdef" for char in digest)
        or not isinstance(rows, list)
        or not rows
    ):
        raise ValueError("invalid receipt fingerprint or records")
    records: list[Record] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(COLUMNS):
            raise ValueError("invalid receipt columns")
        record: Record = {}
        for column in TEXT_COLUMNS:
            text = row[column]
            if not isinstance(text, str):
                raise ValueError(f"invalid receipt {column}")
            if column == "date":
                pd.Timestamp(date.fromisoformat(text)).as_unit("ns")
            record[column] = text
        for column in PRICE_COLUMNS:
            price = row[column]
            if type(price) not in (int, float) or not abs(price) <= sys.float_info.max:
                raise ValueError(f"invalid receipt {column}")
            record[column] = float(price)
        quantity = row["quantity"]
        if type(quantity) is not int:
            raise ValueError("invalid receipt quantity")
        record["quantity"] = quantity
        records.append(record)
    return _CachedReceipt(digest, records)


def _read_cache(path: Path, root: Path) -> tuple[dict[str, _CachedReceipt], list[str]]:
    if not path.exists():
        return {}, []
    try:
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError("invalid cache document")
        if (
            payload.get("version") != CACHE_VERSION
            or payload.get("pdf_library") != pypdf.__version__
            or payload.get("root") != str(root.resolve())
        ):
            return {}, ["Receipt cache is incompatible with this import; rebuilding it."]
        entries = payload.get("receipts")
        if not isinstance(entries, dict):
            raise ValueError("invalid cached receipts")
        return {name: _decode_entry(entry) for name, entry in entries.items()}, []
    except (OSError, ValueError) as error:
        return {}, [f"Could not use receipt cache {path}: {error}. Rebuilding it."]


def _fingerprint(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _records(receipt: Receipt, pdf: Path) -> list[Record]:
    return [
        {
            "date": receipt.order_date.isoformat(),
            "order_number": receipt.order_number,
            "store": pdf.parent.name,
            "category": item.category,
            "description": item.description,
            "unit_price": item.unit_price,
            "quantity": item.quantity,
            "total_price": item.total_price,
            "order_total": receipt.total,
        }
        for item in receipt.items
    ]


def _atomic_write(path: Path, write: Callable[[TextIO], None]) -> None:
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            write(handle)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def refresh_receipts(
    root: Path = FACTURES_DIR,
    output: Path = CSV_PATH,
    *,
    force: bool = False,
) -> ImportResult:
    """Import current PDFs, reusing content-identical receipts unless forced."""
    pdf_files = sorted(root.rglob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF files found under {root}")

    cache_path = output.with_name(output.name + ".cache.json")
    cache, warnings = ({}, []) if force else _read_cache(cache_path, root)
    current: dict[str, _CachedReceipt] = {}
    records: list[Record] = []
    failures: list[ImportFailure] = []
    parsed = reused = 0
    for pdf in pdf_files:
        name = pdf.relative_to(root).as_posix()
        try:
            digest = _fingerprint(pdf)
            entry = cache.get(name)
            if entry is not None and entry.sha256 == digest:
                reused += 1
            else:
                receipt = parse_receipt(pdf)
                rows = _records(receipt, pdf)
                if not rows:
                    raise ValueError("No line-items extracted")
                if _fingerprint(pdf) != digest:
                    raise ValueError("PDF changed during parsing; retry the import")
                entry = _decode_entry({"sha256": digest, "records": rows})
                parsed += 1
        except (OSError, ValueError, PyPdfError) as error:
            failures.append(ImportFailure(pdf.relative_to(root), f"{type(error).__name__}: {error}"))
            continue
        current[name] = entry
        records.extend(entry.records)

    if not records:
        raise ImportFailedError(root, tuple(failures), tuple(warnings))

    df = pd.DataFrame(records, columns=COLUMNS)
    df["date"] = pd.to_datetime(df["date"])
    df.sort_values(["date", "category", "description"], inplace=True)
    df.reset_index(drop=True, inplace=True)

    output.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(output, lambda handle: df.to_csv(handle, index=False))
    payload = {
        "version": CACHE_VERSION,
        "pdf_library": pypdf.__version__,
        "root": str(root.resolve()),
        "receipts": {
            name: {"sha256": entry.sha256, "records": entry.records}
            for name, entry in current.items()
        },
    }
    try:
        _atomic_write(cache_path, lambda handle: json.dump(payload, handle, ensure_ascii=False))
    except OSError as error:
        warnings.append(f"CSV saved, but receipt cache could not be saved: {error}")
    return ImportResult(df, parsed, reused, tuple(failures), tuple(warnings))


def _print_diagnostics(
    failures: tuple[ImportFailure, ...], warnings: tuple[str, ...]
) -> None:
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)
    for failure in failures:
        print(f"Skipped {failure.path}: {failure.message}", file=sys.stderr)


def _print_result(result: ImportResult, output: Path) -> None:
    _print_diagnostics(result.failures, result.warnings)
    status = "Partial import" if result.failures else "Import complete"
    print(
        f"{status}: wrote {len(result.data)} line-items "
        f"({result.parsed} parsed, {result.reused} reused, "
        f"{len(result.failures)} failed) -> {output}"
    )


def process_all(
    root: Path = FACTURES_DIR,
    output: Path = CSV_PATH,
    *,
    force: bool = False,
) -> pd.DataFrame:
    """Return the imported DataFrame and print diagnostics for CLI-style callers."""
    result = refresh_receipts(root, output, force=force)
    _print_result(result, output)
    return result.data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=FACTURES_DIR)
    parser.add_argument("--output", type=Path, default=CSV_PATH)
    parser.add_argument("--force", action="store_true", help="Re-parse every PDF.")
    args = parser.parse_args(argv)
    try:
        result = refresh_receipts(args.root, args.output, force=args.force)
    except ImportFailedError as error:
        print(f"Import failed: {error}", file=sys.stderr)
        _print_diagnostics(error.failures, error.warnings)
        return 1
    except OSError as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1
    _print_result(result, args.output)
    return 1 if result.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
