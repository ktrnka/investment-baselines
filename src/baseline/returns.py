"""Total-return series, month-end selection, and period returns.

Total return is computed from close + divCash (distributions reinvested on the ex-date), which reproduces
Tiingo's adjClose exactly but lets us correct bad distribution records (see distribution_overrides).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def prices_frame(records: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(records)
    df["date"] = pd.to_datetime(df["date"].str[:10])
    df = df.set_index("date").sort_index()
    for col in ("close", "adjClose", "divCash", "splitFactor"):
        if col not in df:
            df[col] = 0.0 if col == "divCash" else 1.0
    return df[["close", "adjClose", "divCash", "splitFactor"]].astype(float)


def apply_overrides(df: pd.DataFrame, overrides: list[dict]) -> pd.DataFrame:
    """overrides: [{date: 'YYYY-MM-DD', div_cash: float}, ...] for this ticker."""
    df = df.copy()
    for o in overrides:
        d = pd.Timestamp(o["date"])
        if d not in df.index:
            raise ValueError(f"distribution override date {o['date']} not in price data")
        df.loc[d, "divCash"] = float(o["div_cash"])
    return df


def daily_returns(df: pd.DataFrame) -> pd.Series:
    """Daily total return: (close_t + div_t) * split_t / close_{t-1} - 1. First day is NaN."""
    prev = df["close"].shift(1)
    r = (df["close"] + df["divCash"]) * df["splitFactor"] / prev - 1
    return r.iloc[1:]


def total_return_index(df: pd.DataFrame) -> pd.Series:
    """Growth of $1 from the first close."""
    r = daily_returns(df)
    idx = (1 + r).cumprod()
    return pd.concat([pd.Series([1.0], index=df.index[:1]), idx])


def month_complete(dates: pd.DatetimeIndex, month: pd.Period) -> bool:
    """A month is complete if the data runs to (at least) its last business day, or past it."""
    last = dates.max()
    if last.to_period("M") > month:
        return True
    last_bday = month.to_timestamp(how="end").normalize()
    while last_bday.weekday() >= 5:
        last_bday -= pd.Timedelta(days=1)
    return last.to_period("M") == month and last >= last_bday


def month_end_values(index: pd.Series) -> pd.Series:
    """Value at the last trading day of each month, indexed by Period('M'). Drops a trailing incomplete month."""
    me = index.groupby(index.index.to_period("M")).last()
    if len(me) and not month_complete(index.index, me.index[-1]):
        me = me.iloc[:-1]
    return me


def month_end_dates(index: pd.Series) -> pd.Series:
    dates = pd.Series(index.index, index=index.index)
    return dates.groupby(index.index.to_period("M")).last()


def monthly_returns(index: pd.Series) -> pd.Series:
    """Month-end to month-end total returns. A fund's first (partial) month has no return."""
    me = month_end_values(index)
    return (me / me.shift(1) - 1).iloc[1:]


def period_return(monthly: pd.Series, as_of: pd.Period, months: int) -> float | None:
    """Cumulative return over the `months` months ending at as_of. None if any month is missing."""
    window = pd.period_range(end=as_of, periods=months, freq="M")
    vals = monthly.reindex(window)
    if vals.isna().any():
        return None
    return float(np.prod(1 + vals.to_numpy()) - 1)


def rolling_period_returns(monthly: pd.Series, months: int) -> pd.Series:
    """Cumulative return of every rolling `months`-month window, indexed by window end. Windows with gaps are dropped."""
    full = monthly.reindex(pd.period_range(monthly.index.min(), monthly.index.max(), freq="M"))
    out = np.exp(np.log1p(full).rolling(months, min_periods=months).sum()) - 1
    return out.dropna()


def to_display(cum: float | None, months: int, annualize_over_1y: bool) -> float | None:
    """Apply the cumulative-vs-annualized convention for display/comparison."""
    if cum is None or (isinstance(cum, float) and np.isnan(cum)):
        return None
    if annualize_over_1y and months > 12:
        return (1 + cum) ** (12 / months) - 1
    return cum


def annualize(cum: float, months: int) -> float:
    return (1 + cum) ** (12 / months) - 1
