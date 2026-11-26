from contextlib import chdir
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
from pypdf.errors import PdfReadError
from streamlit.testing.v1 import AppTest

from src.parser import Item, Receipt

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


class DashboardTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix="grocery-app-test-"))
        self.enterContext(chdir(directory))
        self.output = Path(directory) / "data" / "items.csv"
        self.output.parent.mkdir()
        self.items = pd.DataFrame(
            {
                "date": pd.to_datetime([
                    "2025-12-29", "2025-12-29", "2026-01-05",
                    "2026-01-05", "2026-01-12", "2026-01-12",
                ]),
                "order_number": ["001", "001", "002", "002", "003", "003"],
                "store": ["store"] * 6,
                "category": ["DAIRY", "PANTRY"] * 3,
                "description": ["Milk", "Bread"] * 3,
                "unit_price": [2.0, 4.0, 3.0, 4.0, 4.0, 5.0],
                "quantity": [1] * 6,
                "total_price": [2.0, 4.0, 3.0, 4.0, 4.0, 5.0],
                "order_total": [6.0, 6.0, 7.0, 7.0, 9.0, 9.0],
            }
        )
        self.items.to_csv(self.output, index=False)
        self.app = AppTest.from_file(str(APP_PATH), default_timeout=30)

    def run_app(self):
        self.app.run()
        self.assertFalse(self.app.exception, [error.message for error in self.app.exception])
        return self.app

    def metric(self, label):
        return next(metric for metric in self.app.metric if metric.label == label)

    def receipt_files(self, *names):
        store = Path("factures") / "store"
        store.mkdir(parents=True, exist_ok=True)
        for name in names:
            (store / name).write_bytes(b"synthetic PDF")

    def test_external_csv_updates_are_visible_on_the_next_full_rerun(self):
        self.run_app()
        self.assertTrue(self.metric("Total spent").value.startswith("22.00"))
        self.items.loc[0, "total_price"] = 10.0
        self.items.to_csv(self.output, index=False)
        self.run_app()
        self.assertTrue(self.metric("Total spent").value.startswith("30.00"))
        self.assertEqual(self.app.dataframe[-1].value.iloc[0]["total_price"], 10.0)

    def test_partial_refresh_reports_failures_across_reruns(self):
        self.receipt_files("a.pdf", "b.pdf")
        good = Receipt(
            "004", date(2026, 1, 12), "Store",
            [Item("Milk", 2.0, 1, 2.0, "DAIRY")], 2.0,
        )
        self.run_app()
        with patch("src.pipeline.parse_receipt", side_effect=[good, PdfReadError("broken PDF")]) as parse:
            self.app.sidebar.button(key="refresh_receipts").click()
            self.run_app()
            self.run_app()
        self.assertEqual(parse.call_count, 2)
        self.assertEqual(len(self.app.dataframe[-1].value), 1)
        self.assertTrue(any("1 failed" in warning.value for warning in self.app.sidebar.warning))
        self.assertTrue(any("b.pdf" in text.value for text in self.app.sidebar.text))

    def test_failed_refresh_keeps_the_saved_snapshot_and_shows_an_error(self):
        self.receipt_files("broken.pdf")
        previous = self.output.read_bytes()
        self.run_app()
        with patch("src.pipeline.parse_receipt", side_effect=PdfReadError("broken PDF")) as parse:
            self.app.sidebar.button(key="refresh_receipts").click()
            self.run_app()
            self.run_app()
        self.assertEqual(parse.call_count, 1)
        self.assertEqual(self.output.read_bytes(), previous)
        self.assertTrue(self.metric("Total spent").value.startswith("22.00"))
        self.assertTrue(self.app.sidebar.error)
        self.assertFalse(self.app.sidebar.success)
        self.assertTrue(any("saved snapshot" in warning.value for warning in self.app.sidebar.warning))

    def test_startup_without_usable_data_shows_an_actionable_error(self):
        self.output.unlink()
        self.receipt_files("broken.pdf")
        with patch("src.pipeline.parse_receipt", side_effect=PdfReadError("broken PDF")):
            self.run_app()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.app.dataframe)
        self.assertTrue(any("Add PDFs" in error.value for error in self.app.error))

    def test_startup_and_unchanged_refresh_do_not_parse_twice_but_rebuild_does(self):
        self.output.unlink()
        self.receipt_files("a.pdf")
        good = Receipt(
            "004", date(2026, 1, 12), "Store",
            [Item("Milk", 2.0, 1, 2.0, "DAIRY")], 2.0,
        )
        with patch("src.pipeline.parse_receipt", return_value=good) as parse:
            self.run_app()
            self.run_app()
            self.assertEqual(parse.call_count, 1)
            self.app.sidebar.button(key="refresh_receipts").click()
            self.run_app()
            self.assertEqual(parse.call_count, 1)
            self.app.sidebar.button(key="rebuild_receipts").click()
            self.run_app()
            self.assertEqual(parse.call_count, 2)

    def test_item_selection_and_global_filters_preserve_the_views(self):
        self.run_app()
        self.assertEqual(len(self.app.get("plotly_chart")), 7)
        self.assertEqual(len(self.app.dataframe), 6)
        self.app.selectbox[0].select("Milk")
        self.run_app()
        self.assertTrue(self.metric("Price change (first \u2192 last)").value.startswith("4.00"))
        self.assertTrue(self.metric("Total spent").value.startswith("22.00"))
        pd.testing.assert_frame_equal(
            self.app.dataframe[-1].value,
            pd.read_csv(self.output, parse_dates=["date"]),
            check_index_type=True,
        )

        self.app.sidebar.multiselect[0].set_value(["PANTRY"])
        self.run_app()
        self.assertEqual(self.app.selectbox[0].value, "Bread")
        self.assertTrue(self.metric("Total spent").value.startswith("13.00"))
        self.assertEqual(len(self.app.dataframe[-1].value), 3)

        self.app.sidebar.multiselect[0].set_value([])
        self.run_app()
        self.assertIsNone(self.app.selectbox[0].value)
        self.assertTrue(self.app.dataframe[-1].value.empty)


if __name__ == "__main__":
    unittest.main()
