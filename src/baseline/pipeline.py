"""The computation: raw price records + config → the report dict the site renders.

No file or network access here, so the whole pipeline can be tested with synthetic prices.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise

import numpy as np
import pandas as pd

from . import risk
from .bands import BandMethod, make_methods
from .config import LAST_QUARTER, PUBLISHED_PERIODS, SLEEVES, Config
from .portfolios import blend_monthly, sleeve_weights
from .returns import (
    annualize,
    apply_overrides,
    daily_returns,
    month_end_dates,
    month_end_values,
    monthly_returns,
    period_return,
    prices_frame,
    to_display,
    total_return_index,
)

PERIOD_LABELS = {
    1: "Last month",
    3: "Last 3 months",
    6: "Last 6 months",
    12: "Last 12 months",
    36: "Last 3 years",
    60: "Last 5 years",
    120: "Last 10 years",
}
MIN_WINDOWS_FOR_SIGMA = 30


def pct(x: float | None, nd: int = 3) -> float | None:
    """Fraction → percent for output; None/NaN → None."""
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(x * 100, nd)


@dataclass
class PriceData:
    raw: dict[str, pd.DataFrame]  # as Tiingo reported it
    prices: dict[str, pd.DataFrame]  # with distribution overrides applied
    monthly_by_ticker: dict[str, pd.Series]  # month-end to month-end total returns
    monthly: pd.DataFrame  # component funds' monthly returns, one column per sleeve
    month_end_dates: pd.Series  # last trading day of each month (from the US stock fund)


def load_price_data(cfg: Config, records: dict[str, list[dict]]) -> PriceData:
    raw = {t: prices_frame(records[t]) for t in cfg.tickers}
    prices = {}
    for t, df in raw.items():
        mine = [{"date": o.date, "div_cash": o.div_cash} for o in cfg.distribution_overrides if o.ticker == t]
        prices[t] = apply_overrides(df, mine) if mine else df
    indices = {t: total_return_index(df) for t, df in prices.items()}
    monthly_by_ticker = {t: monthly_returns(idx) for t, idx in indices.items()}
    comp = cfg.baseline.components
    monthly = pd.DataFrame({sleeve: monthly_by_ticker[comp[sleeve]] for sleeve in SLEEVES})
    latest = min(month_end_values(indices[t]).index.max() for t in comp.values())
    monthly = monthly[monthly.index <= latest]  # only months every component has completed
    return PriceData(raw, prices, monthly_by_ticker, monthly, month_end_dates(indices[comp["us_stock"]]))


# --- data-quality checks ------------------------------------------------------------------------------------------


def check_adj_close(data: PriceData) -> list[str]:
    """Our close+divCash total return should reproduce Tiingo's adjClose (before our overrides)."""
    warnings = []
    for t, df in data.raw.items():
        gap = float((total_return_index(df) / (df["adjClose"] / df["adjClose"].iloc[0]) - 1).abs().max())
        if gap > 1e-4:
            warnings.append(f"{t}: close+divCash total return differs from Tiingo adjClose by up to {gap:.4%}")
    return warnings


def check_overrides(cfg: Config, data: PriceData) -> list[str]:
    """Notice when Tiingo's value no longer matches what the override was written against (maybe fixed upstream)."""
    warnings = []
    for o in cfg.distribution_overrides:
        if o.tiingo is None:
            continue
        current = float(data.raw[o.ticker].loc[pd.Timestamp(o.date), "divCash"])
        if abs(current - o.tiingo) > 1e-6:
            warnings.append(
                f"{o.ticker} {o.date}: Tiingo now reports divCash {current:g}, not {o.tiingo:g} as when the override was written. "
                "It may have been fixed upstream; review distribution_overrides."
            )
    return warnings


def check_distributions(cfg: Config, data: PriceData) -> list[dict]:
    """On each reference fund's distribution days, compare its return with the same-day component blend.

    A big gap means the recorded distribution doesn't match the NAV drop (bad divCash)."""
    comp = cfg.baseline.components
    daily_comp = pd.DataFrame({sleeve: daily_returns(data.prices[comp[sleeve]]) for sleeve in SLEEVES}).dropna()
    thresh = cfg.validation.distribution_check_pp / 100
    flags = []
    for ref in cfg.reference_funds:
        df = data.prices[ref.ticker]
        fund = daily_returns(df)
        w = sleeve_weights(ref.stock_share, cfg.baseline.us_share_of_stocks, cfg.baseline.intl_share_of_bonds)
        expected = sum(daily_comp[k] * v for k, v in w.items())
        for d in df.index[df["divCash"] > 0].intersection(expected.index):
            if abs(fund.loc[d] - expected.loc[d]) > thresh:
                flags.append({"ticker": ref.ticker, "date": d.date().isoformat(), "fund_pct": pct(fund.loc[d]), "blend_pct": pct(expected.loc[d])})
    return flags


def resolve_as_of(data: PriceData, as_of_arg: str | None) -> pd.Period:
    """Requested month, or the most recent month every component fund has completed."""
    latest = data.monthly.index.max()
    if not as_of_arg:
        return latest
    try:
        as_of = pd.Period(as_of_arg, freq="M")
    except ValueError:
        raise ValueError(f"--as-of {as_of_arg!r}: expected YYYY-MM") from None
    if as_of > latest:
        raise ValueError(f"--as-of {as_of} is not a complete month in the data (latest complete: {latest})")
    if as_of < data.monthly.index.min():
        raise ValueError(f"--as-of {as_of} is before the component funds' common history starts ({data.monthly.index.min()})")
    return as_of


# --- the report ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PeriodSpec:
    key: str
    months: int
    end: pd.Period  # last month of the period
    label: str


def resolve_period(key: str, spec: int | str, as_of: pd.Period) -> PeriodSpec:
    """A configured period → concrete months and end month. Trailing periods end at the as-of month;
    'last_quarter' is the latest complete calendar quarter (Q3 2026 when as of Nov 2026)."""
    if spec == LAST_QUARTER:
        end = as_of - (as_of.month % 3)
        return PeriodSpec(key, 3, end, f"Last quarter (Q{(end.month - 1) // 3 + 1} {end.year})")
    return PeriodSpec(key, int(spec), as_of, PERIOD_LABELS.get(int(spec), f"Last {spec} months"))


class _Calc:
    """Per-build context shared by the period computations."""

    def __init__(self, cfg: Config, data: PriceData, as_of: pd.Period):
        self.cfg, self.data, self.as_of = cfg, data, as_of
        self.mapping = risk.from_config(cfg.risk_mapping)
        self._blend_cache: dict[float, pd.Series] = {}
        self.methods: dict[str, BandMethod] = make_methods(data.monthly, cfg.baseline, cfg.bands, as_of, cfg.annualize_over_1y)

    # --- returns: `cum` is total return for the period; `show` applies the annualize setting --------------------

    def show(self, cum: float | None, months: int) -> float | None:
        """Every displayed return passes through here (the place to add e.g. an advisor fee later)."""
        return to_display(cum, months, self.cfg.annualize_over_1y)

    def blend_cum(self, s: float, p: PeriodSpec) -> float | None:
        key = round(s, 10)
        if key not in self._blend_cache:  # the same stock shares recur in every period
            b = self.cfg.baseline
            self._blend_cache[key] = blend_monthly(self.data.monthly, sleeve_weights(s, b.us_share_of_stocks, b.intl_share_of_bonds))
        return period_return(self._blend_cache[key], p.end, p.months)

    def fund_cum(self, ticker: str, p: PeriodSpec) -> float | None:
        return period_return(self.data.monthly_by_ticker[ticker], p.end, p.months)

    def annualized(self, p: PeriodSpec) -> bool:
        return self.cfg.annualize_over_1y and p.months > 12

    def total_if_annualized(self, cum: float | None, p: PeriodSpec) -> float | None:
        """The secondary 'total for the period' figure, shown only when the main figure is annualized."""
        return pct(cum) if self.annualized(p) else None

    # --- verification details -----------------------------------------------------------------------------------

    def close_date(self, month: pd.Period) -> str | None:
        """Last trading day of a month (the close a period starts or ends at)."""
        d = self.data.month_end_dates.get(month)
        return None if d is None else d.date().isoformat()

    def fund_detail(self, ticker: str, p: PeriodSpec) -> dict:
        """What someone needs to check a fund's period return by hand: start/end price and distributions paid."""
        df = self.data.prices[ticker]
        me = month_end_dates(df["close"])
        start_m = p.end - p.months
        out = {"ticker": ticker, "name": self.cfg.fund_names.get(ticker, ticker), "links": self.links(ticker)}
        if start_m not in me.index or p.end not in me.index:
            return out | {"total_return": None}
        start, end = me.loc[start_m], me.loc[p.end]
        window = df.loc[(df.index > start) & (df.index <= end)]
        cum = self.fund_cum(ticker, p)
        return out | {
            "start_date": start.date().isoformat(),
            "end_date": end.date().isoformat(),
            "start_price": round(float(df.loc[start, "close"]), 4),
            "end_price": round(float(df.loc[end, "close"]), 4),
            "distributions": round(float(window["divCash"].sum()), 4),
            "n_distributions": int((window["divCash"] > 0).sum()),
            "total_return": pct(cum, 2),
            "annualized": pct(annualize(cum, p.months), 2) if (cum is not None and p.months > 12) else None,
        }

    def links(self, ticker: str) -> dict[str, str]:
        return {label: tpl.format(ticker=ticker, ticker_lower=ticker.lower()) for label, tpl in self.cfg.fund_links.items()}

    def worked_example(self, p: PeriodSpec, stock_share: float) -> dict | None:
        """The model portfolio at one stock share, rebuilt from the component funds' own total returns.

        For one month the weighted sum is exact. Over longer periods monthly rebalancing makes the model differ from
        the weighted sum of the funds' period returns; we show that difference rather than hide it."""
        b = self.cfg.baseline
        weights = sleeve_weights(stock_share, b.us_share_of_stocks, b.intl_share_of_bonds)
        rows, weighted = [], 0.0
        for sleeve, w in weights.items():
            ticker = b.components[sleeve]
            cum = self.fund_cum(ticker, p)
            if cum is None:
                return None
            weighted += w * cum
            rows.append(
                {
                    "ticker": ticker,
                    "name": self.cfg.fund_names.get(ticker, ticker),
                    "weight": round(w * 100, 1),
                    "total_return": pct(cum, 2),
                    "contribution": pct(w * cum, 2),
                }
            )
        model = self.blend_cum(stock_share, p)
        return {
            "stock_pct": round(stock_share * 100),
            "risk": round(self.mapping.risk(stock_share)),
            "rows": rows,
            "weighted_sum": pct(weighted, 2),
            "model_total": pct(model, 2),
            "rebalancing_effect": pct(model - weighted, 2),
            "model_annualized": pct(annualize(model, p.months), 2) if p.months > 12 else None,
        }

    # --- one period ------------------------------------------------------------------------------------------------

    def period(self, p: PeriodSpec, warnings: list[str]) -> dict:
        cfg, k = self.cfg, self.cfg.bands.k[p.key]
        sigma_cache: dict[tuple[str, float], object] = {}

        def sigma(name: str, s: float):
            ck = (name, round(s, 10))
            if ck not in sigma_cache:
                sigma_cache[ck] = self.methods[name].sigma(s, p.months)
            return sigma_cache[ck]

        grid = []
        for rsk in cfg.baseline.risks:
            s = self.mapping.stock_share(rsk)
            cum = self.blend_cum(s, p)
            base = self.show(cum, p.months)
            bands = {}
            for name in self.methods:
                sg = sigma(name, s).sigma
                ok = base is not None and sg is not None
                bands[name] = {"sigma": pct(sg), "lo": pct(base - k * sg) if ok else None, "hi": pct(base + k * sg) if ok else None}
            grid.append({"risk": rsk, "s": round(s, 4), "baseline": pct(base), "baseline_total": self.total_if_annualized(cum, p), "bands": bands})

        if all(row["baseline"] is None for row in grid):
            warnings.append(f"{p.key}: not enough history for a {p.months}-month period ending {p.end}")
        # Window counts don't depend on s; report the basis at the middle of the grid.
        mid_s = self.mapping.stock_share((cfg.baseline.risk_min + cfg.baseline.risk_max) / 2)
        basis = {name: sigma(name, mid_s).to_dict() for name in self.methods}
        for name, b in basis.items():
            if b["sigma"] is None and b["n_windows"]:
                warnings.append(f"{p.key}: {name} has no σ (e.g. every peer is identical to the baseline); its band is omitted")
        n = basis[cfg.bands.method]["n_windows"]
        if 0 < n < MIN_WINDOWS_FOR_SIGMA:
            warnings.append(f"{p.key}: σ is based on only {n} overlapping rolling windows; treat the band as rough")

        table = [
            {
                "risk": row["risk"],
                "stock_pct": round(row["s"] * 100),
                "baseline": row["baseline"],
                "baseline_total": row["baseline_total"],
                "bands": {name: {"lo": b["lo"], "hi": b["hi"]} for name, b in row["bands"].items()},
            }
            for row in grid
            if (row["risk"] - cfg.baseline.risk_min) % cfg.baseline.table_step == 0
        ]

        references, validation = [], []
        for ref in cfg.reference_funds:
            a_cum, b_cum = self.fund_cum(ref.ticker, p), self.blend_cum(ref.stock_share, p)
            actual, blend = self.show(a_cum, p.months), self.show(b_cum, p.months)
            references.append(
                {
                    "kind": "fund",
                    "ticker": ref.ticker,
                    "name": ref.name,
                    "s": ref.stock_share,
                    "risk": round(self.mapping.risk(ref.stock_share), 1),
                    "value": pct(actual),
                    "value_total": self.total_if_annualized(a_cum, p),
                    "blend": pct(blend),
                }
            )
            if actual is not None and blend is not None:
                gap_pp = (blend - actual) * 100
                flag = abs(gap_pp) > cfg.validation.flag_gap_pp[p.key]
                validation.append({"ticker": ref.ticker, "blend": pct(blend), "actual": pct(actual), "gap_pp": round(gap_pp, 3), "flag": flag})
                if flag:
                    warnings.append(f"{ref.ticker} {p.key}: model differs from the actual fund by {gap_pp:+.2f}pp; worth a human look")
        b, comp = cfg.baseline, cfg.baseline.components
        endpoints = (
            (0.0, "100% bonds", f"{1 - b.intl_share_of_bonds:.0%} {comp['us_bond']} + {b.intl_share_of_bonds:.0%} {comp['intl_bond']}"),
            (1.0, "100% stocks", f"{b.us_share_of_stocks:.0%} {comp['us_stock']} + {1 - b.us_share_of_stocks:.0%} {comp['intl_stock']}"),
        )
        for s, short, recipe in endpoints:
            cum = self.blend_cum(s, p)
            v = self.show(cum, p.months)
            references.append(
                {
                    "kind": "endpoint",
                    "ticker": recipe,
                    "short": short,
                    "name": f"{short} = {recipe}",
                    "s": s,
                    "risk": round(self.mapping.risk(s), 1),
                    "value": pct(v),
                    "value_total": self.total_if_annualized(cum, p),
                    "blend": pct(v),
                }
            )

        example_share = cfg.reference_funds[len(cfg.reference_funds) // 2].stock_share if cfg.reference_funds else 0.5
        return {
            "key": p.key,
            "months": p.months,
            "label": p.label,
            "annualized": self.annualized(p),
            "basis": "per year (annualized)" if self.annualized(p) else "total for the period",
            "end_month": str(p.end),
            # The period runs from the close on start_date to the close on end_date.
            "start_date": self.close_date(p.end - p.months),
            "end_date": self.close_date(p.end),
            "k": k,
            "k_label": f"{k:g}",
            "k_coverage": round(math.erf(k / math.sqrt(2)) * 100),  # share of a bell curve within ±k std. dev.
            "sigma_basis": basis,
            "grid": grid,
            "table": table,
            "references": references,
            "validation": validation,
            "max_fund_gap_pp": round(max((abs(v["gap_pp"]) for v in validation), default=0), 2) if validation else None,
            "funds": [self.fund_detail(t, p) for t in cfg.tickers],
            "example": self.worked_example(p, example_share),
        }

    def published_check(self) -> list[dict]:
        """Reference-fund returns in Vanguard's published format (3y+ annualized), with gaps if configured."""
        published = {(x.ticker, x.as_of): x.returns for x in self.cfg.validation.published_returns}
        rows = []
        for ref in self.cfg.reference_funds:
            row = {"ticker": ref.ticker, "name": ref.name, "links": self.links(ref.ticker)}
            for lab, m in PUBLISHED_PERIODS.items():
                c = period_return(self.data.monthly_by_ticker[ref.ticker], self.as_of, m)
                row[lab] = pct(annualize(c, m) if (c is not None and m > 12) else c, 2)
            pub = published.get((ref.ticker, str(self.as_of)))
            if pub:
                row["published"] = pub
                row["gap_pp"] = {lab: round(row[lab] - v, 2) for lab, v in pub.items() if row[lab] is not None}
            rows.append(row)
        return rows


def sigma_monotonic_warnings(periods: list[dict], methods: list[str]) -> list[str]:
    """Bands should get wider for longer periods of total return; say where they don't (annualized periods excluded)."""
    warnings = []
    periods = [p for p in periods if not p["annualized"]]
    if not periods:
        return warnings
    for name in methods:
        for i, row in enumerate(periods[0]["grid"]):
            sig = [x for x in (p["grid"][i]["bands"][name]["sigma"] for p in periods) if x is not None]
            if any(b < a for a, b in pairwise(sig)):
                warnings.append(f"{name}: σ does not increase with period length at risk {row['risk']}: {sig}")
                break
    return warnings


def build_report(cfg: Config, records: dict[str, list[dict]], as_of_arg: str | None = None) -> dict:
    """Everything the site needs, as one JSON-serializable dict. Raises ValueError for a bad as-of."""
    data = load_price_data(cfg, records)
    as_of = resolve_as_of(data, as_of_arg)
    warnings = check_adj_close(data) + check_overrides(cfg, data)
    dist_flags = check_distributions(cfg, data)
    warnings += [
        f"{f['ticker']} {f['date']}: distribution-day return {f['fund_pct']:+.2f}% vs component blend {f['blend_pct']:+.2f}% (check divCash)"
        for f in dist_flags
    ]

    calc = _Calc(cfg, data, as_of)
    periods = [calc.period(resolve_period(key, spec, as_of), warnings) for key, spec in cfg.periods.items()]
    warnings += sigma_monotonic_warnings(periods, list(calc.methods))

    b, comp = cfg.baseline, cfg.baseline.components
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "as_of": str(as_of),
        "as_of_date": data.month_end_dates.loc[as_of].date().isoformat(),
        "units": "percent",
        "data_source": "Tiingo end-of-day prices (total return: distributions reinvested; net of fund expense ratios; no advisor fee)",
        "returns_basis": (
            "total return; periods longer than a year are shown per year (annualized), with the total for the period alongside"
            if cfg.annualize_over_1y
            else "total return for each period (not annualized)"
        ),
        "mapping": {"type": calc.mapping.kind, "description": calc.mapping.describe(), "placeholder": calc.mapping.placeholder},
        "baseline_label": f"Model portfolio ({b.label()})",
        "baseline_description": (
            f"Monthly-rebalanced blend: stocks {b.us_share_of_stocks:.0%} {comp['us_stock']} / {1 - b.us_share_of_stocks:.0%} {comp['intl_stock']}, "
            f"bonds {1 - b.intl_share_of_bonds:.0%} {comp['us_bond']} / {b.intl_share_of_bonds:.0%} {comp['intl_bond']}"
        ),
        "bands": {
            "method": cfg.bands.method,
            "shown": [{"name": m.name, "label": m.label, "description": m.description} for m in calc.methods.values()],
            "k": cfg.bands.k,
            "peers": {"us_share_of_stocks": cfg.bands.peer_us_shares, "intl_share_of_bonds": cfg.bands.peer_intl_bond_shares},
        },
        "periods": periods,
        "data_ranges": [
            {"ticker": t, "first": df.index.min().date().isoformat(), "last": df.index.max().date().isoformat()} for t, df in data.raw.items()
        ],
        "data_quality": {
            "distribution_overrides": [o.__dict__ for o in cfg.distribution_overrides],
            "distribution_flags": dist_flags,
        },
        "published_check": calc.published_check(),
        "warnings": warnings,
    }
