"""Monthly-rebalanced blends of the component funds."""

from __future__ import annotations

import pandas as pd


def sleeve_weights(s: float, us_share_of_stocks: float, intl_share_of_bonds: float) -> dict[str, float]:
    """Weights by sleeve for stock share s."""
    return {
        "us_stock": us_share_of_stocks * s,
        "intl_stock": (1 - us_share_of_stocks) * s,
        "us_bond": (1 - intl_share_of_bonds) * (1 - s),
        "intl_bond": intl_share_of_bonds * (1 - s),
    }


def blend_monthly(monthly: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Monthly-rebalanced blend: r_m = Σ w_i r_i,m. NaN where any fund with nonzero weight is missing.

    `monthly` has one column per sleeve name (us_stock, ...)."""
    used = {k: w for k, w in weights.items() if abs(w) > 1e-12}
    cols = monthly[list(used)]
    out = sum(cols[k] * w for k, w in used.items())
    return out[cols.notna().all(axis=1)]


def peer_weight_sets(s: float, us_shares: list[float], intl_bond_shares: list[float], baseline_us: float, baseline_intl_bond: float) -> list[dict]:
    """Peer portfolios at stock share s: every configured combination except the baseline's own.

    The set is the same at every s (even where some peers coincide with the baseline, e.g. bond-only variations
    at 100% stocks), so σ changes smoothly along the risk axis."""
    out = []
    for us in us_shares:
        for ib in intl_bond_shares:
            if abs(us - baseline_us) < 1e-9 and abs(ib - baseline_intl_bond) < 1e-9:
                continue
            out.append({"label": f"{us:.0%} US stocks / {ib:.0%} intl bonds", "weights": sleeve_weights(s, us, ib)})
    return out
