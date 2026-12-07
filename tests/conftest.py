"""Shared fixtures: the real config, and synthetic Tiingo-shaped price records (no network, no Tiingo data)."""

from __future__ import annotations

import copy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

# Rough daily return mean/vol per sleeve, so the synthetic market looks vaguely like the real one.
SLEEVE_PARAMS = {"us_stock": (0.0004, 0.010), "intl_stock": (0.0002, 0.011), "us_bond": (0.0001, 0.003), "intl_bond": (0.0001, 0.0025)}


@pytest.fixture
def raw_config() -> dict:
    """The repo's config as a dict, minus the real-data overrides (which reference real Tiingo dates)."""
    raw = yaml.safe_load((ROOT / "config" / "baseline.yaml").read_text())
    raw["distribution_overrides"] = []
    return copy.deepcopy(raw)


def _records(dates: pd.DatetimeIndex, daily: np.ndarray, div_days: dict | None = None) -> list[dict]:
    """Tiingo-shaped records from daily total returns. Distributions drop the close by the amount paid."""
    div_days = div_days or {}
    out, close, adj = [], 10.0, 10.0
    for i, d in enumerate(dates):
        div = 0.0
        if i:
            adj *= 1 + daily[i]
            new_total = close * (1 + daily[i])
            div = round(new_total * div_days.get(d.date().isoformat(), 0.0), 6)
            close = new_total - div
        out.append({"date": d.strftime("%Y-%m-%dT00:00:00.000Z"), "close": close, "adjClose": adj, "divCash": div, "splitFactor": 1.0})
    return out


def make_records(raw_config: dict, seed: int = 1, end: str = "2019-12-31") -> dict[str, list[dict]]:
    """Synthetic history for every configured ticker: components are random walks (intl bond starts mid-2013, like
    VTABX); reference funds are daily-rebalanced blends of the components, with one December distribution a year."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2012-01-02", end)
    comp = raw_config["baseline"]["components"]
    daily = {s: rng.normal(mu, sd, len(dates)) for s, (mu, sd) in SLEEVE_PARAMS.items()}
    records = {}
    for sleeve, ticker in comp.items():
        start = dates.searchsorted(pd.Timestamp("2013-06-03")) if sleeve == "intl_bond" else 0
        records[ticker] = _records(dates[start:], daily[sleeve][start:])
    us, ib = raw_config["baseline"]["us_share_of_stocks"], raw_config["baseline"]["intl_share_of_bonds"]
    start = dates.searchsorted(pd.Timestamp("2013-06-03"))
    for ref in raw_config["reference_funds"]:
        s = ref["stock_share"]
        w = {"us_stock": us * s, "intl_stock": (1 - us) * s, "us_bond": (1 - ib) * (1 - s), "intl_bond": ib * (1 - s)}
        blend = sum(daily[k] * v for k, v in w.items())
        divs = {f"{y}-12-20": 0.02 for y in range(2013, 2020)}
        divs = {
            pd.Timestamp(d).date().isoformat() if pd.Timestamp(d).weekday() < 5 else (pd.Timestamp(d) - pd.offsets.BDay(1)).date().isoformat(): v
            for d, v in divs.items()
        }
        records[ref["ticker"]] = _records(dates[start:], blend[start:], divs)
    return records


@pytest.fixture
def records(raw_config) -> dict[str, list[dict]]:
    return make_records(raw_config)
