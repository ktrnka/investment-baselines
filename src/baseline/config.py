"""Typed, validated configuration (config/baseline.yaml).

Validation happens once at load, so a typo or out-of-range value fails with a message naming the YAML key
instead of a KeyError deep inside the computation. Unknown keys are rejected for the same reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")
SLEEVES = ("us_stock", "intl_stock", "us_bond", "intl_bond")
BAND_METHODS = ("peer_dispersion", "absolute")
LAST_QUARTER = "last_quarter"  # period spec: the latest complete calendar quarter
PUBLISHED_PERIODS = {"1y": 12, "3y": 36, "5y": 60, "10y": 120}


class ConfigError(ValueError):
    pass


# --- small validation helpers -------------------------------------------------------------------------------------


def _section(raw: object, where: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected a mapping, got {type(raw).__name__}")
    missing = required - raw.keys()
    unknown = raw.keys() - required - optional
    if missing:
        raise ConfigError(f"{where}: missing {sorted(missing)}")
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {sorted(unknown)} (typo?)")
    return raw


def _share(v: object, where: str) -> float:
    if not isinstance(v, (int, float)) or not 0 <= v <= 1:
        raise ConfigError(f"{where}: expected a number from 0 to 1, got {v!r}")
    return float(v)


def _positive(v: object, where: str) -> float:
    if not isinstance(v, (int, float)) or v <= 0:
        raise ConfigError(f"{where}: expected a positive number, got {v!r}")
    return float(v)


def _ticker(v: object, where: str) -> str:
    if not isinstance(v, str) or not TICKER_RE.match(v):
        raise ConfigError(f"{where}: {v!r} doesn't look like a ticker (uppercase letters/digits)")
    return v


# --- config sections ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DataConfig:
    cache_dir: str
    start_date: str
    max_cache_age_hours: float


@dataclass(frozen=True)
class BaselineConfig:
    components: dict[str, str]  # sleeve -> ticker
    us_share_of_stocks: float
    intl_share_of_bonds: float
    risk_min: int
    risk_max: int
    risk_step: int
    table_step: int

    @property
    def risks(self) -> list[int]:
        return list(range(self.risk_min, self.risk_max + 1, self.risk_step))

    def label(self) -> str:
        us, ib = self.us_share_of_stocks, self.intl_share_of_bonds
        return f"{us:.0%}/{1 - us:.0%} US/intl stocks, {1 - ib:.0%}/{ib:.0%} US/intl bonds"


@dataclass(frozen=True)
class RiskMappingConfig:
    type: str
    lo: float
    hi: float
    anchors: list[tuple[float, float]]
    placeholder_scores: bool


@dataclass(frozen=True)
class ReferenceFund:
    ticker: str
    name: str
    stock_share: float


@dataclass(frozen=True)
class BandsConfig:
    method: str
    compare_with: list[str]
    k: dict[str, float]
    peer_us_shares: list[float]
    peer_intl_bond_shares: list[float]

    @property
    def shown(self) -> list[str]:
        """Primary method first, then the comparison methods."""
        return [self.method] + [m for m in self.compare_with if m != self.method]


@dataclass(frozen=True)
class PublishedReturn:
    ticker: str
    as_of: str
    returns: dict[str, float]  # "1y"/"3y"/"5y"/"10y" -> percent


@dataclass(frozen=True)
class ValidationConfig:
    flag_gap_pp: dict[str, float]
    distribution_check_pp: float
    published_returns: list[PublishedReturn]


@dataclass(frozen=True)
class DistributionOverride:
    ticker: str
    date: str
    div_cash: float
    tiingo: float | None  # what Tiingo reported when the override was written; used to notice upstream fixes
    source: str


@dataclass(frozen=True)
class Config:
    data: DataConfig
    periods: dict[str, int | str]  # key -> months, or "last_quarter"
    annualize_over_1y: bool
    baseline: BaselineConfig
    risk_mapping: RiskMappingConfig
    reference_funds: list[ReferenceFund]
    bands: BandsConfig
    validation: ValidationConfig
    distribution_overrides: list[DistributionOverride] = field(default_factory=list)
    fund_names: dict[str, str] = field(default_factory=dict)  # ticker -> display name
    fund_links: dict[str, str] = field(default_factory=dict)  # label -> URL template with {ticker} / {ticker_lower}

    @property
    def tickers(self) -> list[str]:
        return list(self.baseline.components.values()) + [r.ticker for r in self.reference_funds]


# --- loading -----------------------------------------------------------------------------------------------------


def load_config(path: Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text())
    return parse_config(raw)


def parse_config(raw: dict) -> Config:
    top = _section(
        raw,
        "config",
        {"data", "returns", "baseline", "risk_mapping", "reference_funds", "bands", "validation"},
        {"distribution_overrides", "fund_names", "fund_links"},
    )

    d = _section(top["data"], "data", set(), {"source", "cache_dir", "start_date", "max_cache_age_hours"})
    if d.get("source", "tiingo") != "tiingo":
        raise ConfigError("data.source: only 'tiingo' is supported")
    data = DataConfig(
        cache_dir=str(d.get("cache_dir", "data/cache")),
        start_date=str(d.get("start_date", "1990-01-01")),
        max_cache_age_hours=float(d.get("max_cache_age_hours", 24)),
    )

    r = _section(top["returns"], "returns", {"periods"}, {"annualize_over_1y"})
    periods = r["periods"]
    if not isinstance(periods, dict) or not periods:
        raise ConfigError("returns.periods: expected a mapping like {12m: 12}")
    for key, months in periods.items():
        if months == LAST_QUARTER:
            continue
        if not isinstance(months, int) or months < 1:
            raise ConfigError(f"returns.periods.{key}: expected a whole number of months or '{LAST_QUARTER}', got {months!r}")

    b = _section(top["baseline"], "baseline", {"components"}, {"us_share_of_stocks", "intl_share_of_bonds", "risk_grid", "table_step"})
    comp = _section(b["components"], "baseline.components", set(SLEEVES))
    grid = _section(b.get("risk_grid", {}), "baseline.risk_grid", set(), {"min", "max", "step"})
    baseline = BaselineConfig(
        components={s: _ticker(comp[s], f"baseline.components.{s}") for s in SLEEVES},
        us_share_of_stocks=_share(b.get("us_share_of_stocks", 0.6), "baseline.us_share_of_stocks"),
        intl_share_of_bonds=_share(b.get("intl_share_of_bonds", 0.3), "baseline.intl_share_of_bonds"),
        risk_min=int(grid.get("min", 20)),
        risk_max=int(grid.get("max", 80)),
        risk_step=int(grid.get("step", 1)),
        table_step=int(b.get("table_step", 5)),
    )
    if not (1 <= baseline.risk_min < baseline.risk_max <= 99) or baseline.risk_step < 1:
        raise ConfigError("baseline.risk_grid: need 1 <= min < max <= 99 and step >= 1")
    if baseline.table_step % baseline.risk_step:
        raise ConfigError("baseline.table_step must be a multiple of risk_grid.step")

    m = _section(top["risk_mapping"], "risk_mapping", {"type"}, {"linear", "anchors", "placeholder_scores"})
    if m["type"] not in ("linear", "anchors"):
        raise ConfigError("risk_mapping.type: expected 'linear' or 'anchors'")
    lin = _section(m.get("linear", {}), "risk_mapping.linear", set(), {"lo", "hi"})
    anchors = []
    for i, pt in enumerate(m.get("anchors") or []):
        if not (isinstance(pt, (list, tuple)) and len(pt) == 2):
            raise ConfigError(f"risk_mapping.anchors[{i}]: expected [stock_share, risk]")
        anchors.append((_share(pt[0], f"risk_mapping.anchors[{i}] stock share"), float(pt[1])))
    mapping = RiskMappingConfig(
        type=m["type"],
        lo=float(lin.get("lo", 20)),
        hi=float(lin.get("hi", 80)),
        anchors=anchors,
        placeholder_scores=bool(m.get("placeholder_scores", m["type"] == "linear")),
    )

    refs = []
    for i, f in enumerate(top["reference_funds"] or []):
        f = _section(f, f"reference_funds[{i}]", {"ticker", "name", "stock_share"})
        refs.append(
            ReferenceFund(_ticker(f["ticker"], f"reference_funds[{i}].ticker"), str(f["name"]), _share(f["stock_share"], f"reference_funds[{i}]"))
        )

    bd = _section(top["bands"], "bands", {"method", "k", "peers"}, {"compare_with"})
    for name in [bd["method"], *(bd.get("compare_with") or [])]:
        if name not in BAND_METHODS:
            raise ConfigError(f"bands: unknown method {name!r}; choose from {list(BAND_METHODS)}")
    k = _section(bd["k"], "bands.k", set(periods))
    peers = _section(bd["peers"], "bands.peers", {"us_share_of_stocks", "intl_share_of_bonds"})
    bands = BandsConfig(
        method=bd["method"],
        compare_with=list(bd.get("compare_with") or []),
        k={p: _positive(v, f"bands.k.{p}") for p, v in k.items()},
        peer_us_shares=[_share(v, "bands.peers.us_share_of_stocks") for v in peers["us_share_of_stocks"]],
        peer_intl_bond_shares=[_share(v, "bands.peers.intl_share_of_bonds") for v in peers["intl_share_of_bonds"]],
    )

    v = _section(top["validation"], "validation", set(), {"flag_gap_pp", "distribution_check_pp", "published_returns"})
    flag = v.get("flag_gap_pp") or {}
    unknown_periods = set(flag) - set(periods)
    if unknown_periods:
        raise ConfigError(f"validation.flag_gap_pp: unknown period(s) {sorted(unknown_periods)}")
    published = []
    for i, p in enumerate(v.get("published_returns") or []):
        p = _section(p, f"validation.published_returns[{i}]", {"ticker", "as_of"}, set(PUBLISHED_PERIODS))
        published.append(PublishedReturn(p["ticker"], str(p["as_of"]), {lab: float(p[lab]) for lab in PUBLISHED_PERIODS if lab in p}))
    validation = ValidationConfig(
        flag_gap_pp={p: float(flag.get(p, 0.5)) for p in periods},
        distribution_check_pp=_positive(v.get("distribution_check_pp", 0.5), "validation.distribution_check_pp"),
        published_returns=published,
    )

    overrides = []
    for i, o in enumerate(top.get("distribution_overrides") or []):
        o = _section(o, f"distribution_overrides[{i}]", {"ticker", "date", "div_cash"}, {"tiingo", "source"})
        try:
            date.fromisoformat(str(o["date"]))
        except ValueError:
            raise ConfigError(f"distribution_overrides[{i}].date: expected YYYY-MM-DD, got {o['date']!r}") from None
        overrides.append(
            DistributionOverride(
                ticker=_ticker(o["ticker"], f"distribution_overrides[{i}].ticker"),
                date=str(o["date"]),
                div_cash=float(o["div_cash"]),
                tiingo=None if o.get("tiingo") is None else float(o["tiingo"]),
                source=str(o.get("source", "")),
            )
        )

    known = set(baseline.components.values()) | {f.ticker for f in refs}
    for o in overrides:
        if o.ticker not in known:
            raise ConfigError(f"distribution_overrides: {o.ticker} is not a component or reference fund")

    fund_names = {_ticker(t, "fund_names"): str(n) for t, n in (top.get("fund_names") or {}).items()}
    for ref in refs:
        fund_names.setdefault(ref.ticker, ref.name)
    fund_links = {}
    for label, tpl in (top.get("fund_links") or {}).items():
        if not str(tpl).startswith("https://"):
            raise ConfigError(f"fund_links.{label}: expected an https:// URL template")
        fund_links[str(label)] = str(tpl)

    return Config(
        data=data,
        periods=dict(periods),
        annualize_over_1y=bool(r.get("annualize_over_1y", False)),
        baseline=baseline,
        risk_mapping=mapping,
        reference_funds=refs,
        bands=bands,
        validation=validation,
        distribution_overrides=overrides,
        fund_names=fund_names,
        fund_links=fund_links,
    )
