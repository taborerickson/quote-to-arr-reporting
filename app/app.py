"""Quote to ARR: what changed, why, and whether the numbers can be trusted."""

import hashlib
import os
import uuid
from decimal import Decimal

import altair as alt
import pandas as pd
import streamlit as st
from databricks import sql
from databricks.sdk.core import Config

import metrics

ALL = "All"
REGIONS = [ALL, "Central", "East", "West"]
SEGMENTS = [ALL, "Enterprise", "Mid-Market", "SMB"]
REGION_BASES = {"At the time": "region_at_time", "Current": "region_current"}
MOVEMENTS = {
    "New": "new_arr",
    "Expansion": "expansion_arr",
    "Contraction": "contraction_arr",
    "Churn": "churn_arr",
}
ROLL_UP_LEVELS = {
    "VP": ["vp_name"],
    "Manager": ["vp_name", "manager_name"],
    "Rep": ["vp_name", "manager_name", "rep_name"],
}
COLORS = {"Balance": "#6b7280", "Increase": "#2a78d6", "Decrease": "#e34948"}

# ---------------------------------------------------------------------------
# Queries. Filter values are always sent as parameters, never added to the text.
# ---------------------------------------------------------------------------

DEFINITIONS_SQL = "DESCRIBE TABLE quote_to_arr.gold.mv_arr_metrics"

# One row per month up to the selected month. The last row feeds the KPIs and the bridge.
MONTHLY_SQL = """
SELECT
    month,
    MEASURE(total_arr)             AS arr,
    MEASURE(total_opening_arr)     AS opening_arr,
    MEASURE(total_new_arr)         AS new_arr,
    MEASURE(total_expansion_arr)   AS expansion_arr,
    MEASURE(total_contraction_arr) AS contraction_arr,
    MEASURE(total_churn_arr)       AS churn_arr,
    MEASURE(net_new_arr)           AS net_new_arr,
    MEASURE(grr)                   AS grr,
    MEASURE(nrr)                   AS nrr
FROM quote_to_arr.gold.mv_arr_metrics
WHERE month <= :month
  AND (:region = 'All'
       OR (:region_basis = 'At the time' AND region_at_time = :region)
       OR (:region_basis = 'Current'     AND region_current = :region))
  AND (:segment = 'All' OR segment = :segment)
GROUP BY month
ORDER BY month
"""

# One month only, so ARR and net new ARR can be added across the rows.
OWNERSHIP_SQL = """
SELECT
    region_at_time,
    region_current,
    vp_name,
    manager_name,
    rep_name,
    MEASURE(total_arr)   AS arr,
    MEASURE(net_new_arr) AS net_new_arr
FROM quote_to_arr.gold.mv_arr_metrics
WHERE month = :month
  AND (:region = 'All'
       OR (:region_basis = 'At the time' AND region_at_time = :region)
       OR (:region_basis = 'Current'     AND region_current = :region))
  AND (:segment = 'All' OR segment = :segment)
GROUP BY region_at_time, region_current, vp_name, manager_name, rep_name
"""

# Region and segment are the account's values when the deal closed.
BOOKINGS_SQL = """
SELECT
    COALESCE(SUM(bookings_arr), 0) AS bookings_arr,
    COALESCE(SUM(won_count), 0)    AS won_count,
    COALESCE(SUM(lost_count), 0)   AS lost_count
FROM quote_to_arr.gold.vw_bookings_monthly
WHERE close_month = :month
  AND (:region = 'All' OR region = :region)
  AND (:segment = 'All' OR segment = :segment)
"""

# The accounts behind one movement. Each row has one movement type, so only one amount is not zero.
DRILL_DOWN_SQL = """
SELECT
    f.account_id,
    v.account_name,
    CASE WHEN :region_basis = 'Current' THEN c.region ELSE v.region END AS region,
    v.segment,
    r.rep_name,
    f.opening_arr,
    f.closing_arr,
    f.new_arr + f.expansion_arr + f.contraction_arr + f.churn_arr AS movement_arr
FROM quote_to_arr.gold.fact_arr_monthly AS f
JOIN quote_to_arr.gold.dim_account AS v
  ON v.account_key = f.account_key
JOIN quote_to_arr.gold.vw_account_current AS c
  ON c.account_id = f.account_id
LEFT JOIN quote_to_arr.gold.dim_sales_rep AS r
  ON r.rep_id = f.rep_id
WHERE f.month = :month
  AND f.movement_type = :movement_type
  AND (:region = 'All'
       OR CASE WHEN :region_basis = 'Current' THEN c.region ELSE v.region END = :region)
  AND (:segment = 'All' OR v.segment = :segment)
ORDER BY movement_arr DESC, f.account_id
"""

PUBLISHED_SQL = """
SELECT month, calculated_arr, published_arr, variance, check_status
FROM quote_to_arr.gold.vw_published_reconciliation
ORDER BY month DESC
"""

LOG_VIEW_SQL = """
INSERT INTO quote_to_arr.ops.app_usage_events
    (event_at, session_id, user_hash, app_view, action)
VALUES
    (current_timestamp(), :session_id, :user_hash, :app_view, 'open')
"""

DEALS_SQL = """
SELECT opportunity_id, account_id, opportunity_type, close_date,
       contracted_arr, billed_arr, variance, match_status
FROM quote_to_arr.gold.vw_crm_billing_reconciliation
ORDER BY ABS(variance) DESC, close_date DESC, opportunity_id
"""

# Stale reports first, then the least-viewed within each status.
REPORT_USAGE_SQL = """
SELECT report_id, report_name, last_viewed_at, views_90d, viewers_90d, usage_status
FROM quote_to_arr.gold.vw_report_usage
ORDER BY CASE usage_status WHEN 'Stale' THEN 0 WHEN 'Low' THEN 1 ELSE 2 END,
         views_90d, report_name
"""

# The view returns only the regions assigned to whoever runs the query.
MY_REGION_SQL = """
SELECT month, region, arr
FROM quote_to_arr.gold.vw_my_region_arr
ORDER BY month DESC, region
"""

MY_REGION_COUNT_SQL = """
SELECT COUNT(*) AS visible_rows
FROM quote_to_arr.gold.vw_my_region_arr
"""

APP_USAGE_SQL = """
SELECT
    app_view,
    COUNT(*)                 AS times_opened,
    COUNT(DISTINCT user_hash) AS distinct_users,
    MAX(event_at)            AS last_opened_at
FROM quote_to_arr.ops.app_usage_events
GROUP BY app_view
ORDER BY times_opened DESC, app_view
"""

# ---------------------------------------------------------------------------
# Data access
# ---------------------------------------------------------------------------

def get_http_path() -> str:
    """Build the SQL warehouse path from the ID supplied by app.yaml."""
    warehouse_id = os.getenv("DATABRICKS_WAREHOUSE_ID")
    if not warehouse_id:
        raise RuntimeError(
            "DATABRICKS_WAREHOUSE_ID is not set. Check the SQL warehouse "
            "resource and app.yaml.")
    return f"/sql/1.0/warehouses/{warehouse_id}"

def fetch(query: str, parameters: dict | None = None, **auth) -> pd.DataFrame:
    """Run one query and return the rows, with decimals converted to numbers."""
    with sql.connect(
        server_hostname=Config().host.removeprefix("https://"),
        http_path=get_http_path(),
        **auth,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute(query, parameters)
            columns = [column[0] for column in cursor.description]
            rows = [
                [float(value) if isinstance(value, Decimal) else value for value in row]
                for row in cursor.fetchall()
            ]
    return pd.DataFrame(rows, columns=columns)

@st.cache_data(ttl=300, show_spinner="Loading data...")
def query_as_app(query: str, parameters: dict | None = None) -> pd.DataFrame:
    """Run a query as the app. Results are shared by all users for five minutes."""
    config = Config()
    return fetch(query, parameters, credentials_provider=lambda: config.authenticate)

def query_as_user(query: str) -> pd.DataFrame | None:
    """Run a query as the signed-in user. Never cached, because a cache is shared by all users."""
    token = st.context.headers.get("x-forwarded-access-token")
    if not token:
        return None
    return fetch(query, access_token=token)

def log_view(app_view: str) -> None:
    """Record that a view was opened: one row each time the selected view changes."""
    if st.session_state.get("logged_view") == app_view:
        return
    # Set before writing, so that a failed write is not repeated on every rerun.
    st.session_state["logged_view"] = app_view
    email = st.context.headers.get("x-forwarded-email")
    if not email:
        print("Usage event not written: the signed-in user is not available.")
        return
    parameters = {
        "session_id": st.session_state.setdefault("session_id", str(uuid.uuid4())),
        "user_hash": hashlib.sha256(email.strip().lower().encode()).hexdigest(),
        "app_view": app_view,
    }
    config = Config()
    try:
        with sql.connect(
            server_hostname=config.host.removeprefix("https://"),
            http_path=get_http_path(),
            credentials_provider=lambda: config.authenticate,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute(LOG_VIEW_SQL, parameters)
        # Remove the cached result, so that the Usage view shows the new event.
        query_as_app.clear(APP_USAGE_SQL)
    except sql.Error as error:
        # A logging problem must not stop the user from seeing the view.
        print(f"Usage event not written: {type(error).__name__}: {error}")

def get_definitions() -> dict:
    """Read each metric's definition from the metric view."""
    columns = query_as_app(DEFINITIONS_SQL)
    return dict(zip(columns["col_name"], columns["comment"]))

# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------


def safe_text(text: str) -> str:
    """Escape dollar signs, which Streamlit would otherwise read as math."""
    return text.replace("$", "\\$")

def month_label(month) -> str:
    return pd.Timestamp(month).strftime("%B %Y")

def money_column(label: str):
    return st.column_config.NumberColumn(label, format="dollar")

def show_total_check(label: str, total: float, expected: float) -> None:
    """Show whether the rows of a table add up to the figure above it."""
    text = f"{label}: {metrics.format_usd(total)}"
    if metrics.variance_status(total - expected) == "Pass":
        st.caption(safe_text(f"{text}. This equals the figure above."))
    else:
        st.error(safe_text(f"{text}. The figure above is {metrics.format_usd(expected)}."))

def bridge_chart(row: pd.Series) -> alt.LayerChart:
    """Draw opening ARR, the four movements and closing ARR as floating bars."""
    steps = [
        ("Opening", 0, row["opening_arr"], "Balance"),
        ("New", row["opening_arr"], row["new_arr"], "Increase"),
    ]
    level = row["opening_arr"] + row["new_arr"]
    steps.append(("Expansion", level, row["expansion_arr"], "Increase"))
    level += row["expansion_arr"]
    steps.append(("Contraction", level, -row["contraction_arr"], "Decrease"))
    level -= row["contraction_arr"]
    steps.append(("Churn", level, -row["churn_arr"], "Decrease"))
    steps.append(("Closing", 0, row["arr"], "Balance"))

    data = pd.DataFrame(steps, columns=["step", "start", "amount", "kind"])
    data["end"] = data["start"] + data["amount"]
    data["top"] = data[["start", "end"]].max(axis=1)
    data["label"] = data["amount"].map(metrics.format_usd)

    # The axis starts just below the lowest movement, so that small movements are visible.
    levels = [row["opening_arr"], row["arr"], *data.loc[1:4, "start"], *data.loc[1:4, "end"]]
    low, high = min(levels), max(levels)
    margin = (high - low) * 0.4 or high * 0.05 or 1
    floor = max(low - margin, 0)
    data["start"] = data["start"].clip(lower=floor)

    base = alt.Chart(data).encode(
        x=alt.X("step:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)))
    bars = base.mark_bar(size=36).encode(
        y=alt.Y("start:Q", title="ARR (USD)", axis=alt.Axis(format="~s"),
                scale=alt.Scale(domain=[floor, high + margin], zero=False, nice=False)),
        y2="end:Q",
        color=alt.Color(
            "kind:N", title=None, legend=alt.Legend(orient="bottom"),
            scale=alt.Scale(domain=list(COLORS), range=list(COLORS.values()))),
        tooltip=[alt.Tooltip("step:N", title="Step"), alt.Tooltip("label:N", title="Amount")])
    labels = base.mark_text(dy=-8, color="#6b7280").encode(y="top:Q", text="label:N")
    return (bars + labels).properties(height=320)

def trend_chart(monthly: pd.DataFrame) -> alt.Chart:
    """Draw month-end ARR up to the selected month."""
    data = monthly.assign(
        month=pd.to_datetime(monthly["month"]),
        label=monthly["arr"].map(metrics.format_usd))
    return alt.Chart(data).mark_line(
        color=COLORS["Increase"], strokeWidth=2, point=alt.OverlayMarkDef(size=50)
    ).encode(
        x=alt.X("month:T", title=None, axis=alt.Axis(format="%b %Y", labelAngle=0)),
        y=alt.Y("arr:Q", title="ARR (USD)", axis=alt.Axis(format="~s"),
                scale=alt.Scale(zero=True)),
        tooltip=[alt.Tooltip("month:T", title="Month", format="%B %Y"),
                 alt.Tooltip("label:N", title="ARR")],
    ).properties(height=320)

# ---------------------------------------------------------------------------
# ARR Overview
# ---------------------------------------------------------------------------

def show_filters(months: list) -> dict:
    """Show the filters in one row and return their values as query parameters."""
    month_box, region_box, basis_box, segment_box = st.columns(4)
    return {
        "month": month_box.selectbox("Month", months, format_func=month_label),
        "region": region_box.selectbox("Region", REGIONS),
        "region_basis": basis_box.selectbox(
            "Region basis", list(REGION_BASES),
            help="At the time: the account's region at the end of each month. "
                 "Current: today's region, applied to every month. "
                 "Bookings and win rate always use the region when the deal closed."),
        "segment": segment_box.selectbox("Segment", SEGMENTS),
    }

def show_headline(row, ownership, filters, published, is_first_month) -> None:
    """Show the headline, then the published ARR check for the month."""
    # The company view names a region. A single region names a sales manager.
    if filters["region"] == ALL:
        group = REGION_BASES[filters["region_basis"]]
    else:
        group = "manager_name"
    contributions = ownership.groupby(group)["net_new_arr"].sum().to_dict()
    label = month_label(filters["month"])
    st.subheader(safe_text(metrics.headline(label, row, contributions, is_first_month)))

    check = published.loc[published["month"] == filters["month"]].iloc[0]
    message = safe_text(
        metrics.published_message(label, check["variance"], check["check_status"])
        + " Company level, not affected by the filters.")
    if check["check_status"] == "Pass":
        st.success(message, icon=":material/check_circle:")
    else:
        st.error(message, icon=":material/error:")

def show_kpis(row, bookings) -> None:
    """Show the six KPIs. The help text of each one is its definition."""
    definitions = get_definitions()
    rate = metrics.win_rate(bookings["won_count"], bookings["lost_count"])
    kpis = [
        ("ARR", metrics.format_usd(row["arr"]), definitions.get("total_arr")),
        ("Net new ARR", metrics.format_usd(row["net_new_arr"]), definitions.get("net_new_arr")),
        ("GRR", metrics.format_percent(row["grr"]), definitions.get("grr")),
        ("NRR", metrics.format_percent(row["nrr"]), definitions.get("nrr")),
        ("Bookings (region at close)", metrics.format_usd(bookings["bookings_arr"]),
         metrics.BOOKINGS_DEFINITION),
        ("Win rate (region at close)", metrics.format_percent(rate),
         metrics.WIN_RATE_DEFINITION),
    ]
    for start in (0, 3):
        for column, (label, value, definition) in zip(st.columns(3), kpis[start:start + 3]):
            column.metric(label, value, help=definition, border=True)

def show_charts(row, monthly, is_first_month) -> None:
    """Show the bridge and the trend side by side."""
    left, right = st.columns(2)
    with left:
        st.markdown("#### ARR bridge")
        if is_first_month:
            st.info("The bridge starts in the second month of data.")
        else:
            st.altair_chart(bridge_chart(row))
            st.caption("The axis does not start at zero, so that the movements are visible.")
            if not metrics.bridge_balances(
                    row["opening_arr"], row["new_arr"], row["expansion_arr"],
                    row["contraction_arr"], row["churn_arr"], row["arr"]):
                st.error("The bridge does not balance: opening ARR plus the movements "
                         "does not equal closing ARR.")
    with right:
        st.markdown("#### ARR trend")
        st.altair_chart(trend_chart(monthly))

def show_drill_down(row, filters) -> None:
    """List the accounts behind one movement and check that they add up to it."""
    st.markdown("#### Accounts behind a movement")
    movement_type = st.segmented_control(
        "Movement", list(MOVEMENTS), default="New", required=True, key="movement")
    accounts = query_as_app(DRILL_DOWN_SQL, {**filters, "movement_type": movement_type})
    expected = row[MOVEMENTS[movement_type]]
    st.markdown(safe_text(f"**{movement_type}: {metrics.format_usd(expected)}**"))
    if accounts.empty and expected == 0:
        st.info("No accounts have this movement for the selected month and filters.")
        return
    st.dataframe(accounts, hide_index=True, column_config={
        "account_id": "Account ID",
        "account_name": "Account",
        "region": "Region",
        "segment": "Segment",
        "rep_name": "Sales rep",
        "opening_arr": money_column("Opening ARR"),
        "closing_arr": money_column("Closing ARR"),
        "movement_arr": money_column(movement_type),
    })
    show_total_check(
        f"Total (accounts: {len(accounts)})", accounts["movement_arr"].sum(), expected)

def show_roll_up(row, ownership) -> None:
    """Roll ARR up by VP, manager and rep, and check that it adds up to total ARR."""
    st.markdown("#### ARR by sales team")
    level = st.segmented_control(
        "Level", list(ROLL_UP_LEVELS), default="VP", required=True, key="roll_up_level")
    st.markdown(safe_text(f"**ARR: {metrics.format_usd(row['arr'])}**"))
    names = ROLL_UP_LEVELS[level]
    table = (
        ownership.fillna({"vp_name": "Unassigned", "manager_name": "Unassigned"})
        .groupby(names, as_index=False)[["arr", "net_new_arr"]].sum()
        .sort_values("arr", ascending=False))
    st.dataframe(table, hide_index=True, column_config={
        "vp_name": "VP",
        "manager_name": "Manager",
        "rep_name": "Sales rep",
        "arr": money_column("ARR"),
        "net_new_arr": money_column("Net new ARR"),
    })
    show_total_check("Total ARR", table["arr"].sum(), row["arr"])

def show_overview() -> None:
    published = query_as_app(PUBLISHED_SQL)
    months = published["month"].tolist()
    filters = show_filters(months)
    is_first_month = filters["month"] == min(months)

    monthly = query_as_app(MONTHLY_SQL, filters)
    if monthly.empty or monthly["month"].iloc[-1] != filters["month"]:
        st.info("No accounts match these filters.")
        return
    row = monthly.iloc[-1]
    ownership = query_as_app(OWNERSHIP_SQL, filters)
    bookings = query_as_app(
        BOOKINGS_SQL, {name: filters[name] for name in ("month", "region", "segment")}).iloc[0]

    show_headline(row, ownership, filters, published, is_first_month)
    show_kpis(row, bookings)
    show_charts(row, monthly, is_first_month)
    show_drill_down(row, filters)
    show_roll_up(row, ownership)

# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------

def show_reconciliation() -> None:
    published = query_as_app(PUBLISHED_SQL)
    deals = query_as_app(DEALS_SQL)
    passed = (published["check_status"] == "Pass").sum()
    matched = (deals["match_status"] == "Match").sum()

    left, right = st.columns(2)
    left.metric("Months that agree with published ARR", f"{passed} of {len(published)}", border=True)
    right.metric("Won deals that match billing", f"{matched} of {len(deals)}", border=True)

    st.markdown("#### Calculated and published ARR")
    st.caption("Variance is published minus calculated. "
               "A month passes when the variance is 1.00 USD or less in either direction.")
    st.dataframe(published, hide_index=True, column_config={
        "month": st.column_config.DateColumn("Month", format="MMM YYYY"),
        "calculated_arr": money_column("Calculated ARR"),
        "published_arr": money_column("Published ARR"),
        "variance": money_column("Variance"),
        "check_status": "Status",
    })

    st.markdown("#### CRM and billing by won deal")
    st.caption("Variance is contracted minus billed. "
               "A positive value means that less was billed than was sold.")
    show_all = st.toggle("Show all won deals")
    shown = deals if show_all else deals[deals["match_status"] != "Match"]
    st.dataframe(shown, hide_index=True, column_config={
        "opportunity_id": "Opportunity",
        "account_id": "Account ID",
        "opportunity_type": "Type",
        "close_date": st.column_config.DateColumn("Close date", format="YYYY-MM-DD"),
        "contracted_arr": money_column("Contracted ARR"),
        "billed_arr": money_column("Billed ARR"),
        "variance": money_column("Variance"),
        "match_status": "Status",
    })

# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------

def show_usage() -> None:
    reports = query_as_app(REPORT_USAGE_SQL)
    active = (reports["usage_status"] == "Active").sum()
    low = (reports["usage_status"] == "Low").sum()
    stale = (reports["usage_status"] == "Stale").sum()

    left, middle, right = st.columns(3)
    left.metric("Active reports", f"{active} of {len(reports)}", border=True)
    middle.metric("Low-use reports", f"{low} of {len(reports)}", border=True)
    right.metric("Stale reports", f"{stale} of {len(reports)}", border=True)

    # The status is calculated in SQL. Compare it with the tested Python rule.
    expected_status = reports["views_90d"].map(metrics.usage_status)
    different = reports[reports["usage_status"] != expected_status]
    if not different.empty:
        st.error("The usage status does not match the expected rule for: "
                 + ", ".join(different["report_name"]))

    st.markdown("#### Report usage")
    st.caption("Status is measured on 2026-11-30 over the last 90 days. "
               "Reports that have never been opened do not appear.")
    st.dataframe(reports, hide_index=True, column_config={
        "report_id": "Report ID",
        "report_name": "Report",
        "last_viewed_at": st.column_config.DatetimeColumn(
            "Last viewed", format="YYYY-MM-DD HH:mm"),
        "views_90d": "Views (90 days)",
        "viewers_90d": "Viewers (90 days)",
        "usage_status": "Status",
    })

    st.markdown("#### App views")
    views = query_as_app(APP_USAGE_SQL)
    if views.empty:
        st.info("No app views have been recorded yet.")
        return
    st.dataframe(views, hide_index=True, column_config={
        "app_view": "App view",
        "times_opened": "Times opened",
        "distinct_users": "Distinct users",
        "last_opened_at": st.column_config.DatetimeColumn(
            "Last opened", format="YYYY-MM-DD HH:mm"),
    })

# ---------------------------------------------------------------------------
# My Region
# ---------------------------------------------------------------------------

def show_my_region() -> None:
    """Show ARR for the regions assigned to the signed-in user."""
    st.caption("This view runs as you and shows only your assigned region, "
               "using the account's region at the end of each month. "
               "The other views run as the app and show all regions.")
    rows = query_as_user(MY_REGION_SQL)
    if rows is None:
        st.warning("No user token was received. Check the app's user authorization scope.")
        return

    if rows.empty:
        st.info("No region is assigned to you.")
    else:
        monthly = rows.groupby("month", as_index=False)["arr"].sum()
        latest = monthly.iloc[-1]
        left, right = st.columns(2)
        left.metric("Assigned region", ", ".join(sorted(rows["region"].unique())), border=True)
        right.metric(f"ARR, {month_label(latest['month'])}",
                     metrics.format_usd(latest["arr"]), border=True)
        st.markdown("#### ARR by month")
        st.altair_chart(trend_chart(monthly))
        st.dataframe(rows, hide_index=True, column_config={
            "month": st.column_config.DateColumn("Month", format="MMM YYYY"),
            "region": "Region",
            "arr": money_column("ARR"),
        })

    # The same view, queried as the app. The app has no assigned region, so it should see nothing.
    app_rows = int(query_as_app(MY_REGION_COUNT_SQL)["visible_rows"].iloc[0])
    message = f"Rows visible to the app's own identity: {app_rows}"
    if app_rows == 0:
        st.caption(message)
    else:
        st.error(f"{message}. Expected 0.")

# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------

VIEWS = {
    "ARR Overview": show_overview,
    "Reconciliation": show_reconciliation,
    "Usage": show_usage,
    "My Region": show_my_region,
}
st.set_page_config(page_title="Quote to ARR", layout="wide")
st.title("Quote to ARR")
st.caption("All data is synthetic.")

# Only the selected view runs. Standard tabs would run every view on each load.
view = st.segmented_control(
    "View", list(VIEWS), default="ARR Overview", required=True,
    key="view", label_visibility="collapsed")

log_view(view)

try:
    VIEWS[view]()
except sql.Error as error:
    st.error("The data could not be loaded. Check the app's access to the warehouse "
             "and the gold schema, then see the app logs.")
    print(f"{view} failed: {type(error).__name__}: {error}")
