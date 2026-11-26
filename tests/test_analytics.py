import unittest

import pandas as pd

from src import analytics


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.items = pd.DataFrame(
            {
                "date": pd.to_datetime([
                    "2025-12-28", "2025-12-29", "2026-01-04", "2026-01-05", "2026-01-04",
                ]),
                "category": ["DAIRY", "DAIRY", "DAIRY", "DAIRY", "PANTRY"],
                "total_price": [2.0, 3.0, 5.0, 7.0, 11.0],
                "unit_price": [2.0, 3.0, 5.0, 7.0, 11.0],
            },
            index=[2, 4, 8, 9, 20],
        )

    def test_weekly_spend_preserves_monday_boundaries_and_category_gaps(self):
        original = self.items.copy(deep=True)
        expected = pd.DataFrame(
            {
                "week": pd.to_datetime(["2025-12-22", "2025-12-29", "2025-12-29", "2026-01-05"]),
                "category": ["DAIRY", "DAIRY", "PANTRY", "DAIRY"],
                "weekly_spend": [2.0, 8.0, 11.0, 7.0],
            }
        )
        pd.testing.assert_frame_equal(analytics.weekly_category_spend(self.items), expected)
        pd.testing.assert_frame_equal(self.items, original)

    def test_yearly_prices_keep_missing_category_years(self):
        original = self.items.copy(deep=True)
        expected = pd.DataFrame(
            [[2.5, 6.0], [float("nan"), 11.0]],
            index=pd.Index(["DAIRY", "PANTRY"], name="category"),
            columns=pd.Index([2025, 2026], dtype="int32", name="year"),
        )
        pd.testing.assert_frame_equal(analytics.yearly_category_prices(self.items), expected)
        pd.testing.assert_frame_equal(self.items, original)

    def test_empty_filters_return_empty_calendar_views(self):
        empty = self.items.iloc[:0]
        weekly = analytics.weekly_category_spend(empty)
        self.assertTrue(weekly.empty)
        self.assertEqual(list(weekly.columns), ["week", "category", "weekly_spend"])
        self.assertTrue(analytics.yearly_category_prices(empty).empty)


if __name__ == "__main__":
    unittest.main()
