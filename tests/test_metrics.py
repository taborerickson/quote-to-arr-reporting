"""Tests for the calculations and wording in app/metrics.py."""

import metrics


def test_format_usd_negative_and_missing():
    assert metrics.format_usd(6620400) == "$6,620,400"
    assert metrics.format_usd(-60000) == "-$60,000"
    assert metrics.format_usd(None) == "N/A"
    assert metrics.format_usd(float("nan")) == "N/A"


def test_format_percent_missing_shows_na():
    assert metrics.format_percent(0.896364) == "89.64%"
    assert metrics.format_percent(None) == "N/A"
    assert metrics.format_percent(float("nan")) == "N/A"


def test_correct_bridge_balances():
    # November 2026, company level.
    assert metrics.bridge_balances(
        opening=6346200, new=203400, expansion=108000,
        contraction=13200, churn=24000, closing=6620400)


def test_incorrect_bridge_is_caught():
    # Same month, but churn was left out of the closing amount.
    assert not metrics.bridge_balances(
        opening=6346200, new=203400, expansion=108000,
        contraction=13200, churn=24000, closing=6644400)


def test_usage_status_boundaries():
    assert metrics.usage_status(0) == "Stale"
    assert metrics.usage_status(1) == "Low"
    assert metrics.usage_status(9) == "Low"
    assert metrics.usage_status(10) == "Active"


def test_variance_tolerance_boundary():
    assert metrics.variance_status(1.00) == "Pass"
    assert metrics.variance_status(-1.00) == "Pass"
    assert metrics.variance_status(1.01) == "Fail"
    assert metrics.variance_status(-1.01) == "Fail"


def test_win_rate_normal_and_no_closed_deals():
    assert metrics.win_rate(won=3, lost=1) == 0.75
    assert metrics.win_rate(won=0, lost=0) is None
    assert metrics.format_percent(metrics.win_rate(won=0, lost=0)) == "N/A"


def test_known_answer_closing_and_net_new():
    movements = {"new": 15, "expansion": 10, "contraction": 5, "churn": 8}
    assert metrics.closing_arr(opening=100, **movements) == 112
    assert metrics.net_new_arr(**movements) == 12