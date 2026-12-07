"""Band methods: how wide is the "normal range" around the baseline?

Band = baseline ± k_T · σ_T(s). Each method answers a different question about σ; add a new one by implementing
BandMethod and registering it in make_methods (and config.BAND_METHODS).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Protocol

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from .config import SLEEVES, BandsConfig, BaselineConfig
from .portfolios import peer_weight_sets, sleeve_weights


@dataclass
class Sigma:
    sigma: float | None
    n_windows: int
    n_peers: int
    first_window_start: str | None
    last_window_end: str | None

    def to_dict(self):
        return asdict(self)


class BandMethod(Protocol):
    name: str
    label: str
    description: str

    def sigma(self, s: float, months: int) -> Sigma: ...


def _window_bounds(idx: pd.PeriodIndex, months: int) -> tuple[str | None, str | None]:
    if len(idx) == 0:
        return None, None
    return str(idx.min() - (months - 1)), str(idx.max())


class _RollingBase:
    """Shared setup: the monthly history σ is estimated from, and rolling-window returns on it."""

    def __init__(self, monthly: pd.DataFrame, baseline: BaselineConfig, as_of: pd.Period, annualize_over_1y: bool):
        # Only windows that end on or before the as-of month, and only months where every component fund has data,
        # so every risk level uses the same windows (otherwise 0% or 100% stocks would reach further back).
        hist = monthly[monthly.index <= as_of].dropna()
        # Keep calendar gaps as NaN rows so a window spanning a gap is dropped rather than silently shortened.
        if len(hist):
            hist = hist.reindex(pd.period_range(hist.index.min(), hist.index.max(), freq="M"))
        self.index = hist.index
        self.returns = hist[list(SLEEVES)].to_numpy()
        self.us = baseline.us_share_of_stocks
        self.ib = baseline.intl_share_of_bonds
        self.annualize = annualize_over_1y

    def _rolling_array(self, weights: dict, months: int) -> np.ndarray:
        """Return of every rolling window (cumulative, or annualized per config), aligned to self.index[months-1:].

        NaN where the window spans a gap. Vectorized because it runs ~2,500 times per build."""
        if len(self.index) < months:
            return np.empty(0)
        w = np.array([weights[s] for s in SLEEVES])
        out = np.expm1(sliding_window_view(np.log1p(self.returns @ w), months).sum(axis=1))
        if self.annualize and months > 12:
            out = (1 + out) ** (12 / months) - 1
        return out

    def _rolling(self, weights: dict, months: int) -> pd.Series:
        """Same as _rolling_array, as a Series indexed by window end, gaps dropped
        (equivalent to rolling_period_returns(blend_monthly(...)))."""
        out = self._rolling_array(weights, months)
        return pd.Series(out, index=self.index[months - 1 :][: len(out)]).dropna()


class PeerDispersion(_RollingBase):
    name = "peer_dispersion"
    label = "Normal range"
    description = (
        "Where the model might reasonably have landed given the market over this same period. Other common index mixes at the "
        "same stock/bond split (different US/international stock splits, with or without international bonds) are compared with "
        "the model over every past period of the same length; the standard deviation of those gaps sets the width."
    )

    def __init__(self, monthly, baseline: BaselineConfig, as_of, annualize_over_1y, bands: BandsConfig):
        super().__init__(monthly, baseline, as_of, annualize_over_1y)
        self.peer_us = bands.peer_us_shares
        self.peer_ib = bands.peer_intl_bond_shares

    def sigma(self, s: float, months: int) -> Sigma:
        base = self._rolling_array(sleeve_weights(s, self.us, self.ib), months)
        ok = ~np.isnan(base)
        windows = self.index[months - 1 :][: len(base)][ok]
        first, last = _window_bounds(windows, months)
        peers = peer_weight_sets(s, self.peer_us, self.peer_ib, self.us, self.ib)
        if not peers or len(windows) == 0:
            return Sigma(None, len(windows), len(peers), first, last)
        # Same components and windows for every peer, so the differences line up element for element.
        diffs = np.concatenate([(self._rolling_array(p["weights"], months) - base)[ok] for p in peers])
        return Sigma(float(np.sqrt(np.mean(diffs**2))), len(windows), len(peers), first, last)


class AbsoluteSwing(_RollingBase):
    name = "absolute"
    label = "Historical range"
    description = (
        "How much the model's returns at this stock/bond mix have varied from one period to the next (good markets and bad), "
        "centered on this period's model return. Much wider than the normal range because it ignores what the market did this period."
    )

    def sigma(self, s: float, months: int) -> Sigma:
        r = self._rolling(sleeve_weights(s, self.us, self.ib), months)
        first, last = _window_bounds(r.index, months)
        sig = float(r.std(ddof=1)) if len(r) > 1 else None
        return Sigma(sig, len(r), 0, first, last)


def make_methods(monthly, baseline: BaselineConfig, bands: BandsConfig, as_of, annualize_over_1y) -> dict[str, BandMethod]:
    """The methods to compute, primary first."""
    available = {
        "peer_dispersion": lambda: PeerDispersion(monthly, baseline, as_of, annualize_over_1y, bands),
        "absolute": lambda: AbsoluteSwing(monthly, baseline, as_of, annualize_over_1y),
    }
    return {name: available[name]() for name in bands.shown}
