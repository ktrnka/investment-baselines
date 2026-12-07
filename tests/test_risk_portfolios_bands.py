import numpy as np
import pandas as pd
import pytest

from baseline.bands import AbsoluteSwing, PeerDispersion
from baseline.config import BandsConfig, BaselineConfig, RiskMappingConfig
from baseline.portfolios import blend_monthly, peer_weight_sets, sleeve_weights
from baseline.returns import rolling_period_returns
from baseline.risk import AnchorRiskMapping, LinearRiskMapping, from_config

BASE = BaselineConfig(
    components={"us_stock": "A", "intl_stock": "B", "us_bond": "C", "intl_bond": "D"},
    us_share_of_stocks=0.6,
    intl_share_of_bonds=0.3,
    risk_min=20,
    risk_max=80,
    risk_step=1,
    table_step=5,
)
PEERS = BandsConfig(
    method="peer_dispersion",
    compare_with=["absolute"],
    k={"12m": 2.0},
    peer_us_shares=[1.0, 0.8, 0.6, 0.5],
    peer_intl_bond_shares=[0.0, 0.3],
)


def test_linear_mapping():
    m = LinearRiskMapping(20, 80)
    assert m.stock_share(20) == 0 and m.stock_share(80) == 1 and m.stock_share(50) == 0.5
    assert m.stock_share(5) == 0 and m.stock_share(95) == 1  # clamped
    assert [m.risk(s) for s in (0.2, 0.4, 0.6, 0.8)] == pytest.approx([32, 44, 56, 68])


def test_anchor_mapping_interpolates_and_inverts():
    m = AnchorRiskMapping([(0.0, 25), (0.6, 55), (1.0, 85)])
    assert m.risk(0.3) == pytest.approx(40)
    assert m.stock_share(40) == pytest.approx(0.3)
    assert m.stock_share(70) == pytest.approx(0.8)


def test_anchor_mapping_rejects_non_monotonic():
    with pytest.raises(ValueError):
        AnchorRiskMapping([(0.0, 30), (0.5, 25), (1.0, 80)])
    with pytest.raises(ValueError):
        from_config(RiskMappingConfig("anchors", 20, 80, [(0.2, 30), (0.2, 40)], False))


def test_lifestrategy_weights():
    w = sleeve_weights(0.6, 0.6, 0.3)
    assert w == pytest.approx({"us_stock": 0.36, "intl_stock": 0.24, "us_bond": 0.28, "intl_bond": 0.12})
    assert sum(sleeve_weights(0.37, 0.6, 0.3).values()) == pytest.approx(1)


def test_blend_is_monthly_rebalanced_and_needs_all_funds():
    idx = pd.PeriodIndex(["2024-01", "2024-02"], freq="M")
    m = pd.DataFrame({"us_stock": [0.10, 0.0], "intl_stock": [0.0, 0.0], "us_bond": [0.0, np.nan], "intl_bond": [0.0, 0.0]}, index=idx)
    b = blend_monthly(m, sleeve_weights(0.5, 1.0, 0.0))
    assert b.loc[pd.Period("2024-01", "M")] == pytest.approx(0.05)
    assert pd.Period("2024-02", "M") not in b.index  # US bond missing that month
    # All stocks: bond gap doesn't matter.
    assert len(blend_monthly(m, sleeve_weights(1.0, 1.0, 0.0))) == 2


def test_peer_set_is_constant_and_excludes_baseline():
    for s in (0.0, 0.5, 1.0):
        peers = peer_weight_sets(s, PEERS.peer_us_shares, PEERS.peer_intl_bond_shares, 0.6, 0.3)
        assert len(peers) == 7
        assert all(sum(p["weights"].values()) == pytest.approx(1) for p in peers)


def _fake_monthly(n=60, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.period_range("2015-01", periods=n, freq="M")
    return pd.DataFrame(
        {
            "us_stock": rng.normal(0.008, 0.04, n),
            "intl_stock": rng.normal(0.005, 0.045, n),
            "us_bond": rng.normal(0.003, 0.01, n),
            "intl_bond": rng.normal(0.003, 0.008, n),
        },
        index=idx,
    )


def test_peer_sigma_zero_when_funds_identical():
    m = _fake_monthly()
    m["intl_stock"] = m["us_stock"]
    m["intl_bond"] = m["us_bond"]
    pd_ = PeerDispersion(m, BASE, m.index[-1], False, PEERS)
    assert pd_.sigma(0.5, 12).sigma == pytest.approx(0, abs=1e-12)


def test_absolute_sigma_is_std_of_rolling_baseline():
    m = _fake_monthly()
    ab = AbsoluteSwing(m, BASE, m.index[-1], False)
    sg = ab.sigma(0.5, 12)
    expected = rolling_period_returns(blend_monthly(m, sleeve_weights(0.5, 0.6, 0.3)), 12).std(ddof=1)
    assert sg.sigma == pytest.approx(expected)
    assert sg.n_windows == 60 - 11


def test_sigma_ignores_months_after_as_of():
    m = _fake_monthly()
    early = AbsoluteSwing(m, BASE, m.index[35], False).sigma(0.5, 12)
    assert early.n_windows == 36 - 11
    assert early.last_window_end == str(m.index[35])


def test_peer_sigma_nonnegative_and_grows_with_period():
    m = _fake_monthly(n=120)
    pd_ = PeerDispersion(m, BASE, m.index[-1], False, PEERS)
    sig = [pd_.sigma(0.6, T).sigma for T in (1, 12, 36)]
    assert all(x >= 0 for x in sig)
    assert sig == sorted(sig)


def test_vectorized_rolling_matches_reference_implementation():
    m = _fake_monthly(n=48)
    m.iloc[20, 1] = np.nan  # a gap: windows spanning it must be dropped
    ab = AbsoluteSwing(m.drop(m.index[20]), BASE, m.index[-1], False)
    w = sleeve_weights(0.6, 0.6, 0.3)
    expected = rolling_period_returns(blend_monthly(m.drop(m.index[20]), w), 12)
    got = ab._rolling(w, 12)
    pd.testing.assert_series_equal(got, expected, check_names=False)
