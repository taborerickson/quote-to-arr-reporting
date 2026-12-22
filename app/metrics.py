"""Calculations and wording used by the app. No Databricks or Streamlit code."""

import math

NOT_AVAILABLE = "N/A"
VARIANCE_TOLERANCE = 1.00

# Bookings and win rate come from a SQL view, so their definitions are kept here.
# The definitions of the ARR metrics come from the metric view.
BOOKINGS_DEFINITION = (
    "Contracted ARR of won New Business and Expansion deals, by close month. "
    "Renewals are excluded. Uses the account's region when the deal closed."
)
WIN_RATE_DEFINITION = (
    "Won deals / (won + lost deals), New Business only, by close month. "
    "Uses the account's region when the deal closed."
)

def is_missing(value) -> bool:
    """Return True for None and NaN."""
    return value is None or math.isnan(value) 

def format_usd(value) -> str:
    """Format a dollar amount with no decimals. A missing value shows N/A."""
    if is_missing(value):
        return NOT_AVAILABLE
    sign = "-" if round(value) < 0 else ""
    return f"{sign}${abs(round(value)):,}"

def format_percent(value) -> str:
    """Format a ratio as a percentage. A missing value shows N/A."""
    if is_missing(value):
        return NOT_AVAILABLE
    return f"{value * 100:.2f}%"

def net_new_arr(new, expansion, contraction, churn):
    """Net new ARR. Every movement is a positive amount."""
    return new + expansion - contraction - churn

def closing_arr(opening, new, expansion, contraction, churn):
    """The closing ARR that the bridge should reach."""
    return opening + net_new_arr(new, expansion, contraction, churn)

def variance_status(variance) -> str:
    """Pass when the variance is 1.00 USD or less in either direction."""
    if is_missing(variance):
        return "Fail"
    return "Pass" if round(abs(variance), 2) <= VARIANCE_TOLERANCE else "Fail"

def usage_status(views) -> str:
    """Report status from views in the last 90 days: 0 Stale, 1 to 9 Low, 10 or more Active."""
    if views == 0:
        return "Stale"
    return "Low" if views < 10 else "Active"

def bridge_balances(opening, new, expansion, contraction, churn, closing) -> bool:
    """Check that opening ARR plus the movements equals closing ARR."""
    expected = closing_arr(opening, new, expansion, contraction, churn)
    return variance_status(closing - expected) == "Pass"

def win_rate(won, lost):
    """Won / (won + lost). None when no deals were closed."""
    closed = won + lost 
    return won / closed if closed else None

def main_driver(net_new, new, expansion, contraction, churn) -> tuple:
    """Return the largest movement in the direction that ARR moved."""
    if net_new > 0:
        options = [("new ARR", new), ("expansion", expansion)]
    else:
        options = [("churn", churn), ("contraction", contraction)]
    return max(options, key=lambda option: option[1])

def main_contributor(net_new, contributions: dict) -> tuple:
    """Return the name and net new ARR that moved most in the same direction as the total."""
    pic = max if net_new > 0 else min
    name = pic(contributions, key=contributions.get)
    return name, contributions[name]

def headline(month_label, movement: dict, contributions: dict, is_first_month=False) -> str:
    """Describe what changed, the main cause, and who contributed most."""
    arr = format_usd(movement["arr"])
    if is_first_month:
        return (f"ARR was {arr} in {month_label}. This is the opening balance, "
                "so there is no movement.")
    
    net_new = movement["net_new_arr"]
    if net_new == 0:
        return f"ARR did not change in {month_label} and remains at {arr}."
    
    driver, driver_amount = main_driver(
        net_new, movement["new_arr"], movement["expansion_arr"],
        movement["contraction_arr"], movement["churn_arr"]
    )
    name, amount = main_contributor(net_new, contributions)
    if net_new > 0:
        direction, ending = "rose", f"{name} contributed the most, at {format_usd(amount)}."
    else:
        direction, ending = "fell", f"{name} had the largest decrease, at {format_usd(abs(amount))}."
    return (f"ARR {direction} by {format_usd(abs(net_new))} to {arr} in {month_label}. "
            f"The largest driver was {driver} at {format_usd(driver_amount)}. {ending}")
    
def published_message(month_label, variance, check_status) -> str:
    """Describe the published ARR check for one month."""
    if is_missing(variance):
        return f"{check_status}: calculated or published ARR is missing for {month_label}."
    if check_status == "Pass":
        return f"Pass: calculated ARR agrees with published ARR for {month_label}."
    direction = "higher" if variance > 0 else "lower"
    return (f"{check_status}: published ARR is {format_usd(abs(variance))} {direction} "
            f"than calculated ARR for {month_label}.")
