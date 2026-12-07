"""Risk score <-> stock share mappings.

Risk score is Nitrogen's Risk Number (1-99). Stock share s is 0 (all bonds) to 1 (all stocks).
"""

from __future__ import annotations

from itertools import pairwise
from typing import Protocol

import numpy as np

from .config import RiskMappingConfig


class RiskMapping(Protocol):
    kind: str
    placeholder: bool

    def stock_share(self, risk: float) -> float: ...

    def risk(self, stock_share: float) -> float: ...

    def describe(self) -> str: ...


class LinearRiskMapping:
    kind = "linear"

    def __init__(self, lo: float = 20, hi: float = 80, placeholder: bool = True):
        if hi <= lo:
            raise ValueError("linear mapping needs hi > lo")
        self.lo, self.hi, self.placeholder = lo, hi, placeholder

    def stock_share(self, risk: float) -> float:
        return float(np.clip((risk - self.lo) / (self.hi - self.lo), 0.0, 1.0))

    def risk(self, stock_share: float) -> float:
        return self.lo + stock_share * (self.hi - self.lo)

    def describe(self) -> str:
        return f"Linear: risk {self.lo:g} = all bonds, risk {self.hi:g} = all stocks"


class AnchorRiskMapping:
    """Piecewise-linear through (stock_share, risk) anchors, e.g. Nitrogen scores of reference portfolios."""

    kind = "anchors"

    def __init__(self, points: list[tuple[float, float]], placeholder: bool = False):
        pts = sorted((float(s), float(r)) for s, r in points)
        if len(pts) < 2:
            raise ValueError("anchor mapping needs at least two points")
        ss, rs = zip(*pts)
        if any(b <= a for a, b in pairwise(ss)) or any(b <= a for a, b in pairwise(rs)):
            raise ValueError(f"anchor mapping must be strictly increasing in both stock share and risk: {pts}")
        if ss[0] < 0 or ss[-1] > 1:
            raise ValueError("anchor stock shares must be within [0, 1]")
        self.points = pts
        self._s = np.array(ss)
        self._r = np.array(rs)
        self.placeholder = placeholder

    def stock_share(self, risk: float) -> float:
        return float(np.interp(risk, self._r, self._s))

    def risk(self, stock_share: float) -> float:
        return float(np.interp(stock_share, self._s, self._r))

    def describe(self) -> str:
        pts = ", ".join(f"{s:.0%} stocks → {r:g}" for s, r in self.points)
        return f"Anchors (piecewise-linear): {pts}"


def from_config(cfg: RiskMappingConfig) -> RiskMapping:
    if cfg.type == "linear":
        return LinearRiskMapping(cfg.lo, cfg.hi, placeholder=cfg.placeholder_scores)
    return AnchorRiskMapping(cfg.anchors, placeholder=cfg.placeholder_scores)
