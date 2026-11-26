"""Streamlit dashboard for grocery price tracking."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from src.analytics import weekly_category_spend, yearly_category_prices
from src.pipeline import CSV_PATH, ImportFailedError, ImportFailure, refresh_receipts

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Grocery Price Tracker",
    page_icon="🛒",
    layout="wide",
)

# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False, max_entries=2)
def load_data(path: str, revision: tuple[int, int, int]) -> pd.DataFrame:
    """Cache CSV reads by path, modification time, size, and file identity."""
    return pd.read_csv(Path(path), parse_dates=["date"])


def refresh_data(*, force: bool = False) -> None:
    """Import receipts and retain diagnostics, not a second copy of the data."""
    failures: tuple[ImportFailure, ...] = ()
    warnings: tuple[str, ...] = ()
    try:
        with st.spinner("Refreshing receipt PDFs …"):
            result = refresh_receipts(output=CSV_PATH, force=force)
    except ImportFailedError as error:
        level, message = "error", f"Last refresh failed: {error}"
        failures, warnings = error.failures, error.warnings
    except OSError as error:
        level, message = "error", f"Last refresh failed: {error}"
    else:
        failures, warnings = result.failures, result.warnings
        level = "warning" if failures else "success"
        message = (
            f"Last refresh: {result.parsed} parsed, {result.reused} reused, "
            f"{len(failures)} failed; {len(result.data)} line-items saved."
        )
    st.session_state["import_notice"] = (level, message, warnings, failures)


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

st.sidebar.title("🛒 Grocery Price Tracker")

refresh_clicked = st.sidebar.button("🔄 Refresh receipts", key="refresh_receipts")
rebuild_clicked = st.sidebar.button("🔄 Re-parse all PDFs", key="rebuild_receipts")
if refresh_clicked or rebuild_clicked or not CSV_PATH.exists():
    refresh_data(force=rebuild_clicked)

if notice := st.session_state.get("import_notice"):
    level, message, warnings, failures = notice
    if level == "error":
        st.sidebar.error(message)
        if CSV_PATH.exists():
            st.sidebar.warning("Showing the saved snapshot; the last dashboard refresh failed.")
    elif level == "warning":
        st.sidebar.warning(message)
    else:
        st.sidebar.success(message)
    for warning in warnings:
        st.sidebar.warning(warning)
    for failure in failures:
        st.sidebar.text(f"Skipped {failure.path}: {failure.message}")

if not CSV_PATH.exists():
    st.error("No receipt data is available. Add PDFs to factures/ and use Refresh receipts.")
    st.stop()

try:
    csv_path = CSV_PATH.resolve()
    csv_stat = csv_path.stat()
    df = load_data(
        str(csv_path), (csv_stat.st_mtime_ns, csv_stat.st_size, csv_stat.st_ino)
    )
except (OSError, ValueError) as error:
    st.error(f"Cannot read receipt data: {error}. Use Refresh receipts to rebuild the CSV.")
    st.stop()

if df.empty:
    st.error("The saved CSV has no line-items. Add PDFs and use Refresh receipts.")
    st.stop()

st.sidebar.markdown("---")
st.sidebar.metric("Receipts", df["order_number"].nunique())
st.sidebar.metric("Line-items", len(df))
st.sidebar.metric(
    "Date range",
    f"{df['date'].min().strftime('%b %Y')} → {df['date'].max().strftime('%b %Y')}",
)

# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

st.sidebar.markdown("## Filters")

all_categories = sorted(df["category"].unique())
selected_categories = st.sidebar.multiselect(
    "Categories", all_categories, default=all_categories
)

date_min = df["date"].min().to_pydatetime()
date_max = df["date"].max().to_pydatetime()
date_range = st.sidebar.date_input(
    "Date range",
    value=(date_min, date_max),
    min_value=date_min,
    max_value=date_max,
)

search = st.sidebar.text_input("Search item name")

# Apply filters
mask = df["category"].isin(selected_categories)
if isinstance(date_range, (list, tuple)) and len(date_range) == 2:
    mask &= (df["date"] >= pd.Timestamp(date_range[0])) & (
        df["date"] <= pd.Timestamp(date_range[1])
    )
if search:
    mask &= df["description"].str.contains(search, case=False, na=False)

# Keep RangeIndex for an all-true mask instead of serializing a full index column.
filtered = df[mask]

# ---------------------------------------------------------------------------
# KPIs
# ---------------------------------------------------------------------------

st.title("Grocery Price Dashboard")

col1, col2, col3, col4 = st.columns(4)
col1.metric("Total spent", f"{filtered['total_price'].sum():,.2f} €")
col2.metric("Avg basket", f"{filtered.groupby('order_number')['total_price'].sum().mean():,.2f} €")
col3.metric("Unique items", filtered["description"].nunique())
col4.metric("Orders", filtered["order_number"].nunique())

# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

st.markdown("---")

# 1. Basket total over time
st.subheader("🧾 Total basket cost over time")
basket = (
    filtered.groupby(["date", "order_number"])["total_price"]
    .sum()
    .reset_index()
    .rename(columns={"total_price": "basket_total"})
)
fig_basket = px.line(
    basket,
    x="date",
    y="basket_total",
    markers=True,
    labels={"date": "Date", "basket_total": "Basket total (€)"},
)
fig_basket.update_layout(hovermode="x unified")
st.plotly_chart(fig_basket, width="stretch")

# 2. Spend by category over time
st.subheader("📊 Spend by category over time")
cat_time = (
    filtered.groupby(["date", "category"])["total_price"]
    .sum()
    .reset_index()
)
fig_cat = px.area(
    cat_time,
    x="date",
    y="total_price",
    color="category",
    labels={"date": "Date", "total_price": "Spend (€)", "category": "Category"},
)
fig_cat.update_layout(hovermode="x unified")
st.plotly_chart(fig_cat, width="stretch")

# 2b. Week-over-week category price evolution
st.subheader("📅 Category spend — week over week")

cat_weekly = weekly_category_spend(filtered)

fig_weekly = px.line(
    cat_weekly,
    x="week",
    y="weekly_spend",
    color="category",
    markers=True,
    labels={"week": "Week starting", "weekly_spend": "Spend (€)", "category": "Category"},
)
fig_weekly.update_layout(hovermode="x unified")
st.plotly_chart(fig_weekly, width="stretch")

# Week-over-week change table (pivot: weeks as rows, categories as columns)
pivot = cat_weekly.pivot(index="week", columns="category", values="weekly_spend").sort_index()
pct_change = pivot.pct_change(fill_method=None) * 100  # % change vs previous week

with st.expander("📋 Week-over-week % change table"):
    st.caption("Percentage change in category spend compared to the previous order week. Empty cells mean the category was not purchased that week.")
    styled = pct_change.style.format("{:+.1f}%", na_rep="—").background_gradient(
        cmap="RdYlGn_r", vmin=-30, vmax=30, axis=None
    )
    st.dataframe(styled, width="stretch")

with st.expander("📋 Weekly spend table (€)"):
    styled_abs = pivot.style.format("€{:.2f}", na_rep="—")
    st.dataframe(styled_abs, width="stretch")

# 2c. Year-over-year category price evolution (2024 → 2026)
st.subheader("📆 Category price evolution — 2024 vs 2026")

avg_by_year = yearly_category_prices(filtered)

# Keep categories with data in at least 2 years
years_present = sorted(avg_by_year.columns)
if len(years_present) >= 2:
    first_year, last_year = years_present[0], years_present[-1]
    yoy_df = avg_by_year.dropna(subset=[first_year, last_year]).copy()
    yoy_df["change_€"] = yoy_df[last_year] - yoy_df[first_year]
    yoy_df["change_%"] = (yoy_df["change_€"] / yoy_df[first_year]) * 100
    yoy_df = yoy_df.sort_values("change_%", ascending=True).reset_index()

    fig_yoy = px.bar(
        yoy_df,
        x="change_%",
        y="category",
        orientation="h",
        color="change_%",
        color_continuous_scale="RdYlGn_r",
        labels={"change_%": "Change (%)", "category": "Category"},
        title=f"Avg unit price change: {first_year} → {last_year}",
    )
    fig_yoy.update_layout(yaxis=dict(autorange="reversed"), coloraxis_showscale=False)
    st.plotly_chart(fig_yoy, width="stretch")

    with st.expander("📋 Detailed year-over-year table"):
        detail = yoy_df.copy()
        detail.columns = ["Category"] + [f"Avg price {y}" for y in years_present] + ["Change €", "Change %"]
        st.dataframe(
            detail.style.format(
                {f"Avg price {y}": "€{:.2f}" for y in years_present}
                | {"Change €": "{:+.2f} €", "Change %": "{:+.1f}%"}
            ),
            width="stretch",
        )

# 3. Category breakdown (pie)
col_pie, col_bar = st.columns(2)

with col_pie:
    st.subheader("🥧 Category breakdown")
    cat_totals = (
        filtered.groupby("category")["total_price"].sum().reset_index()
    )
    fig_pie = px.pie(
        cat_totals, names="category", values="total_price", hole=0.35
    )
    st.plotly_chart(fig_pie, width="stretch")

with col_bar:
    st.subheader("🏷️ Top 15 items by total spend")
    top_items = (
        filtered.groupby("description")["total_price"]
        .sum()
        .nlargest(15)
        .reset_index()
    )
    fig_top = px.bar(
        top_items,
        x="total_price",
        y="description",
        orientation="h",
        labels={"total_price": "Total spend (€)", "description": "Item"},
    )
    fig_top.update_layout(yaxis=dict(autorange="reversed"))
    st.plotly_chart(fig_top, width="stretch")

# 4. Individual item price tracker
st.markdown("---")
st.subheader("🔍 Track a specific item's price")

@st.fragment
def render_item_tracker(items: pd.DataFrame) -> None:
    item_options = sorted(items["description"].unique())
    selected_item = st.selectbox("Choose an item", item_options, index=0)

    item_df = items[items["description"] == selected_item]
    if not item_df.empty:
        fig_item = px.line(
            item_df,
            x="date",
            y="unit_price",
            markers=True,
            labels={"date": "Date", "unit_price": "Unit price (€)"},
            title=f"Price history – {selected_item}",
        )
        fig_item.update_layout(hovermode="x unified")
        st.plotly_chart(fig_item, width="stretch")

        delta = item_df["unit_price"].iloc[-1] - item_df["unit_price"].iloc[0]
        pct = (delta / item_df["unit_price"].iloc[0]) * 100 if item_df["unit_price"].iloc[0] else 0
        st.metric(
            "Price change (first → last)",
            f"{item_df['unit_price'].iloc[-1]:.2f} €",
            f"{delta:+.2f} € ({pct:+.1f}%)",
        )


render_item_tracker(filtered)

# 5. Price movers — biggest increases / decreases
st.markdown("---")
st.subheader("📈📉 Biggest price movers")

# Items that appear at least twice
item_counts = filtered.groupby("description")["date"].nunique()
repeat_items = item_counts[item_counts >= 2].index

if len(repeat_items) > 0:
    first_last = (
        filtered[filtered["description"].isin(repeat_items)]
        .sort_values("date")
        .groupby("description")["unit_price"]
        .agg(["first", "last"])
    )
    first_last["change_pct"] = (
        (first_last["last"] - first_last["first"]) / first_last["first"] * 100
    )
    first_last["change_abs"] = first_last["last"] - first_last["first"]

    col_up, col_down = st.columns(2)
    with col_up:
        st.markdown("**🔴 Biggest increases**")
        top_up = first_last.nlargest(10, "change_pct").reset_index()
        top_up.columns = ["Item", "First price", "Last price", "Change %", "Change €"]
        st.dataframe(top_up.style.format({"First price": "€{:.2f}", "Last price": "€{:.2f}", "Change %": "{:+.1f}%", "Change €": "{:+.2f}€"}), width="stretch")

    with col_down:
        st.markdown("**🟢 Biggest decreases**")
        top_down = first_last.nsmallest(10, "change_pct").reset_index()
        top_down.columns = ["Item", "First price", "Last price", "Change %", "Change €"]
        st.dataframe(top_down.style.format({"First price": "€{:.2f}", "Last price": "€{:.2f}", "Change %": "{:+.1f}%", "Change €": "{:+.2f}€"}), width="stretch")

# ---------------------------------------------------------------------------
# Raw data table
# ---------------------------------------------------------------------------

st.markdown("---")
with st.expander("📋 Raw data"):
    st.dataframe(filtered, width="stretch")
