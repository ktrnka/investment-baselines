import math

import pandas as pd
import pytest

from baseline.returns import (
    annualize,
    apply_overrides,
    month_end_values,
    monthly_returns,
    period_return,
    prices_frame,
    rolling_period_returns,
    to_display,
    total_return_index,
)


def frame(rows):
    """rows: (date, close, divCash[, splitFactor])"""
    recs = []
    for r in rows:
        recs.append({"date": r[0] + "T00:00:00.000Z", "close": r[1], "adjClose": r[1], "divCash": r[2], "splitFactor": r[3] if len(r) > 3 else 1.0})
    return prices_frame(recs)


def monthly(values: dict) -> pd.Series:
    return pd.Series(list(values.values()), index=pd.PeriodIndex(list(values), freq="M"), dtype=float)


def test_compounding():
    m = monthly({"2024-01": 0.10, "2024-02": -0.10})
    assert period_return(m, pd.Period("2024-02", "M"), 2) == pytest.approx(1.1 * 0.9 - 1)
    assert period_return(m, pd.Period("2024-02", "M"), 1) == pytest.approx(-0.10)


def test_missing_history_returns_none():
    # Fund didn't exist for the whole window.
    m = monthly({"2024-02": 0.01, "2024-03": 0.02})
    assert period_return(m, pd.Period("2024-03", "M"), 3) is None
    # A gap inside the window also returns None.
    m = monthly({"2024-01": 0.01, "2024-03": 0.02})
    assert period_return(m, pd.Period("2024-03", "M"), 3) is None


def test_dividend_reinvested():
    df = frame([("2024-01-02", 10.0, 0.0), ("2024-01-03", 10.0, 1.0)])
    idx = total_return_index(df)
    assert idx.iloc[-1] == pytest.approx(1.10)


def test_split_factor():
    # 2-for-1 split: price halves, no change in value.
    df = frame([("2024-01-02", 10.0, 0.0), ("2024-01-03", 5.0, 0.0, 2.0)])
    assert total_return_index(df).iloc[-1] == pytest.approx(1.0)


def test_overrides_replace_divcash():
    df = frame([("2024-01-02", 10.0, 0.0), ("2024-01-03", 10.0, 3.0)])
    fixed = apply_overrides(df, [{"date": "2024-01-03", "div_cash": 0.5}])
    assert total_return_index(fixed).iloc[-1] == pytest.approx(1.05)
    with pytest.raises(ValueError):
        apply_overrides(df, [{"date": "2024-01-04", "div_cash": 0.5}])


def test_month_end_selection_uses_last_trading_day():
    df = frame(
        [
            ("2024-01-15", 10.0, 0.0),
            ("2024-01-30", 11.0, 0.0),  # not the last trading day
            ("2024-01-31", 12.0, 0.0),  # last trading day of Jan
            ("2024-02-29", 13.0, 0.0),  # last trading day of Feb (leap day, Thursday)
            ("2024-03-05", 14.0, 0.0),  # March is incomplete
        ]
    )
    me = month_end_values(total_return_index(df))
    assert list(me.index.astype(str)) == ["2024-01", "2024-02"]
    assert me.loc[pd.Period("2024-01", "M")] == pytest.approx(1.2)


def test_month_complete_on_last_business_day():
    # 2024-11-30 is a Saturday, so Friday 11-29 completes the month.
    df = frame([("2024-10-31", 10.0, 0.0), ("2024-11-29", 11.0, 0.0)])
    me = month_end_values(total_return_index(df))
    assert str(me.index[-1]) == "2024-11"


def test_partial_first_month_has_no_return():
    # Fund launched mid-January: first return is February (Jan 31 -> Feb 29).
    df = frame([("2024-01-17", 10.0, 0.0), ("2024-01-31", 10.5, 0.0), ("2024-02-29", 11.55, 0.0), ("2024-03-01", 11.55, 0.0)])
    m = monthly_returns(total_return_index(df))
    assert list(m.index.astype(str)) == ["2024-02"]
    assert m.iloc[0] == pytest.approx(0.10)


def test_rolling_matches_point_period_return():
    m = monthly({"2024-01": 0.01, "2024-02": 0.02, "2024-03": -0.03, "2024-04": 0.04})
    r = rolling_period_returns(m, 3)
    assert list(r.index.astype(str)) == ["2024-03", "2024-04"]
    assert r.iloc[-1] == pytest.approx(period_return(m, pd.Period("2024-04", "M"), 3))


def test_annualize_flag():
    cum = 0.331  # ~10%/yr over 3 years
    assert to_display(cum, 36, annualize_over_1y=False) == cum
    assert to_display(cum, 36, annualize_over_1y=True) == pytest.approx(annualize(cum, 36))
    assert to_display(0.05, 12, annualize_over_1y=True) == 0.05
    assert to_display(None, 36, True) is None
    assert annualize(0.21, 24) == pytest.approx(math.sqrt(1.21) - 1)
