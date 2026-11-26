"""Calendar aggregations for category spend and unit prices."""

import pandas as pd


def weekly_category_spend(items: pd.DataFrame) -> pd.DataFrame:
    weeks = items["date"].dt.to_period("W").dt.start_time.rename("week")
    return (
        items.groupby([weeks, "category"])["total_price"]
        .sum()
        .rename("weekly_spend")
        .reset_index()
    )


def yearly_category_prices(items: pd.DataFrame) -> pd.DataFrame:
    years = items["date"].dt.year.rename("year")
    return items.groupby([years, "category"])["unit_price"].mean().unstack("year")
