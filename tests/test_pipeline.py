from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
from pypdf.errors import PdfReadError

from src import pipeline
from src.parser import Item, Receipt
from src.pipeline import process_all


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory(prefix="grocery-test-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / "receipts"
        self.store = self.root / "store"
        self.store.mkdir(parents=True)
        self.output = Path(self.directory.name) / "data" / "items.csv"

    def pdf(self, name, content=b"synthetic PDF"):
        path = self.store / name
        path.write_bytes(content)
        return path

    def receipt(self, order="001", day=1, price=2.0):
        return Receipt(
            order, date(2026, 1, day), "Store from header",
            [Item("Milk", price, 2, price * 2, "DAIRY")], price * 2,
        )

    def test_import_preserves_csv_contract_and_duplicate_receipts(self):
        self.pdf("a.pdf")
        self.pdf("b.pdf")
        receipts = [self.receipt(day=8), self.receipt(day=1)]
        with patch("src.pipeline.parse_receipt", side_effect=receipts), redirect_stdout(io.StringIO()):
            actual = process_all(self.root, self.output)

        expected = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-01-01", "2026-01-08"]),
                "order_number": ["001", "001"],
                "store": ["store", "store"],
                "category": ["DAIRY", "DAIRY"],
                "description": ["Milk", "Milk"],
                "unit_price": [2.0, 2.0],
                "quantity": [2, 2],
                "total_price": [4.0, 4.0],
                "order_total": [4.0, 4.0],
            }
        )
        pd.testing.assert_frame_equal(actual, expected)
        pd.testing.assert_frame_equal(
            pd.read_csv(self.output, parse_dates=["date"], dtype={"order_number": str}),
            expected,
        )

    def test_refresh_reuses_unchanged_pdfs_and_reparses_changed_content(self):
        pdf = self.pdf("a.pdf", b"first version")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()) as parse:
            initial = pipeline.refresh_receipts(self.root, self.output)
            cached = pipeline.refresh_receipts(self.root, self.output)
            parse.assert_called_once_with(pdf)
        pd.testing.assert_frame_equal(cached.data, initial.data)
        self.assertEqual((cached.parsed, cached.reused), (0, 1))

        previous_stat = pdf.stat()
        pdf.write_bytes(b"other version")
        os.utime(pdf, ns=(previous_stat.st_atime_ns, previous_stat.st_mtime_ns))
        with patch("src.pipeline.parse_receipt", return_value=self.receipt(price=3.0)) as parse:
            changed = pipeline.refresh_receipts(self.root, self.output)
            parse.assert_called_once_with(pdf)
        self.assertEqual(changed.data["unit_price"].tolist(), [3.0])
        self.assertEqual((changed.parsed, changed.reused), (1, 0))

    def test_failed_changed_receipt_is_excluded_and_retried(self):
        broken = self.pdf("a.pdf")
        self.pdf("b.pdf")
        with patch(
            "src.pipeline.parse_receipt",
            side_effect=[self.receipt("001"), self.receipt("002")],
        ):
            pipeline.refresh_receipts(self.root, self.output)

        broken.write_bytes(b"changed, unreadable PDF")
        with patch("src.pipeline.parse_receipt", side_effect=PdfReadError("broken PDF")):
            partial = pipeline.refresh_receipts(self.root, self.output)
        self.assertEqual(partial.data["order_number"].tolist(), ["002"])
        self.assertEqual((partial.parsed, partial.reused), (0, 1))
        self.assertEqual(len(partial.failures), 1)
        self.assertEqual(partial.failures[0].path, Path("store") / "a.pdf")
        self.assertIn("broken PDF", partial.failures[0].message)

        with patch("src.pipeline.parse_receipt", return_value=self.receipt("001")) as parse:
            recovered = pipeline.refresh_receipts(self.root, self.output)
            parse.assert_called_once_with(broken)
        self.assertEqual((recovered.parsed, recovered.reused), (1, 1))
        self.assertEqual(recovered.failures, ())
        self.assertCountEqual(recovered.data["order_number"], ["001", "002"])

    def test_added_deleted_and_forced_receipts_follow_the_current_file_set(self):
        removed = self.pdf("a.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()):
            pipeline.refresh_receipts(self.root, self.output)
        removed.unlink()
        added = self.pdf("b.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt("002")) as parse:
            updated = pipeline.refresh_receipts(self.root, self.output)
            parse.assert_called_once_with(added)
        self.assertEqual(updated.data["order_number"].tolist(), ["002"])
        with patch("src.pipeline.parse_receipt", return_value=self.receipt("002")) as parse:
            forced = pipeline.refresh_receipts(self.root, self.output, force=True)
            parse.assert_called_once_with(added)
        self.assertEqual((forced.parsed, forced.reused), (1, 0))
        pd.testing.assert_frame_equal(forced.data, updated.data)

    def test_cache_is_not_reused_for_another_source_root(self):
        self.pdf("a.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()):
            pipeline.refresh_receipts(self.root, self.output)
        other_root = Path(self.directory.name) / "other"
        other_store = other_root / "store"
        other_store.mkdir(parents=True)
        other_pdf = other_store / "a.pdf"
        other_pdf.write_bytes(b"synthetic PDF")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt("002")) as parse:
            result = pipeline.refresh_receipts(other_root, self.output)
            parse.assert_called_once_with(other_pdf)
        self.assertEqual(result.data["order_number"].tolist(), ["002"])
        self.assertTrue(result.warnings)

    def test_invalid_cache_is_reported_and_rebuilt(self):
        pdf = self.pdf("a.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()):
            original = pipeline.refresh_receipts(self.root, self.output)
        cache = self.output.with_name(self.output.name + ".cache.json")
        valid = json.loads(cache.read_text(encoding="utf-8"))
        incompatible = dict(valid, version=-1)
        malformed = json.loads(json.dumps(valid))
        malformed["receipts"]["store/a.pdf"]["records"][0]["unit_price"] = "invalid"
        bad_date = json.loads(json.dumps(valid))
        bad_date["receipts"]["store/a.pdf"]["records"][0]["date"] = "3000-01-01"
        oversized_price = json.loads(json.dumps(valid))
        oversized_price["receipts"]["store/a.pdf"]["records"][0]["unit_price"] = 10 ** 400
        for content in (
            "not JSON", "[]", json.dumps(incompatible), json.dumps(malformed),
            json.dumps(bad_date), json.dumps(oversized_price),
        ):
            with self.subTest(content=content[:40]):
                cache.write_text(content, encoding="utf-8")
                with patch("src.pipeline.parse_receipt", return_value=self.receipt()) as parse:
                    rebuilt = pipeline.refresh_receipts(self.root, self.output)
                    parse.assert_called_once_with(pdf)
                self.assertTrue(rebuilt.warnings)
                pd.testing.assert_frame_equal(rebuilt.data, original.data)

    def test_no_usable_receipts_preserves_the_last_snapshot(self):
        pdf = self.pdf("a.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()):
            pipeline.refresh_receipts(self.root, self.output)
        previous = self.output.read_bytes()
        empty = Receipt("001", date(2026, 1, 1), "Store")
        for outcome in (PdfReadError("broken PDF"), empty):
            with self.subTest(outcome=type(outcome).__name__):
                options = {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}
                with patch("src.pipeline.parse_receipt", **options):
                    with self.assertRaises(pipeline.ImportFailedError) as raised:
                        pipeline.refresh_receipts(self.root, self.output, force=True)
                self.assertEqual(len(raised.exception.failures), 1)
                self.assertEqual(self.output.read_bytes(), previous)
        pdf.unlink()
        with self.assertRaises(FileNotFoundError):
            pipeline.refresh_receipts(self.root, self.output)
        self.assertEqual(self.output.read_bytes(), previous)

    def test_csv_replace_failure_keeps_the_snapshot_and_cleans_temporary_files(self):
        self.pdf("a.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()):
            pipeline.refresh_receipts(self.root, self.output)
        previous = self.output.read_bytes()
        with patch("src.pipeline.parse_receipt", return_value=self.receipt(price=9.0)):
            with patch.object(Path, "replace", side_effect=PermissionError("CSV is locked")):
                with self.assertRaisesRegex(PermissionError, "CSV is locked"):
                    pipeline.refresh_receipts(self.root, self.output, force=True)
        self.assertEqual(self.output.read_bytes(), previous)
        self.assertEqual(list(self.output.parent.glob("*.tmp")), [])

    def test_unexpected_parser_errors_are_not_reported_as_bad_receipts(self):
        self.pdf("a.pdf")
        with patch("src.pipeline.parse_receipt", side_effect=RuntimeError("programming error")):
            with self.assertRaisesRegex(RuntimeError, "programming error"):
                pipeline.refresh_receipts(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_receipt_dates_outside_dataframe_range_are_reported_per_file(self):
        self.pdf("a.pdf")
        self.pdf("b.pdf")
        invalid = self.receipt("002")
        invalid.order_date = date(3000, 1, 1)
        with patch("src.pipeline.parse_receipt", side_effect=[self.receipt(), invalid]):
            result = pipeline.refresh_receipts(self.root, self.output)
        self.assertEqual(result.data["order_number"].tolist(), ["001"])
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.failures[0].path.name, "b.pdf")

    def test_cache_write_failure_is_visible_without_losing_valid_csv_data(self):
        self.pdf("a.pdf")
        replace = Path.replace

        def fail_cache_replace(source, target):
            if target.name.endswith(".cache.json"):
                raise PermissionError("cache is locked")
            return replace(source, target)

        with (
            patch("src.pipeline.parse_receipt", return_value=self.receipt()),
            patch.object(Path, "replace", fail_cache_replace),
        ):
            result = pipeline.refresh_receipts(self.root, self.output)
        self.assertTrue(any("cache is locked" in warning for warning in result.warnings))
        self.assertEqual(len(pd.read_csv(self.output)), 1)
        self.assertEqual(list(self.output.parent.glob("*.tmp")), [])
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()) as parse:
            pipeline.refresh_receipts(self.root, self.output)
            self.assertEqual(parse.call_count, 1)

    def test_cli_force_reports_partial_import_and_returns_failure_status(self):
        self.pdf("a.pdf")
        self.pdf("b.pdf")
        with patch("src.pipeline.parse_receipt", return_value=self.receipt()):
            pipeline.refresh_receipts(self.root, self.output)
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("src.pipeline.parse_receipt", side_effect=[self.receipt(), PdfReadError("broken PDF")]),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            status = pipeline.main([
                "--root", str(self.root), "--output", str(self.output), "--force",
            ])
        self.assertEqual(status, 1)
        self.assertIn("Partial import", stdout.getvalue())
        self.assertIn("1 parsed, 0 reused, 1 failed", stdout.getvalue())
        self.assertIn("b.pdf", stderr.getvalue())
        self.assertIn("broken PDF", stderr.getvalue())
        self.assertEqual(len(pd.read_csv(self.output)), 1)


if __name__ == "__main__":
    unittest.main()
