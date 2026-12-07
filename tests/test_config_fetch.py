"""Config validation, and the Tiingo client's caching / politeness behavior (network is mocked)."""

from __future__ import annotations

import json
import os
import time

import pytest
import requests
from conftest import ROOT

from baseline import fetch
from baseline.config import ConfigError, load_config, parse_config
from baseline.fetch import FetchError, TiingoCache

# --- config ---


def test_repo_config_loads():
    cfg = load_config(ROOT / "config" / "baseline.yaml")
    assert cfg.bands.shown == ["peer_dispersion", "absolute"]
    assert len(cfg.tickers) == 8


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda c: c["baseline"].update(us_share_of_stock=0.6), "unknown key"),  # typo
        (lambda c: c["bands"]["k"].pop("3y"), "missing"),
        (lambda c: c["baseline"].update(us_share_of_stocks=1.5), "0 to 1"),
        (lambda c: c["baseline"]["components"].update(us_stock="vtsax; rm"), "ticker"),
        (lambda c: c["bands"].update(method="vibes"), "unknown method"),
        (lambda c: c.update(distribution_overrides=[{"ticker": "SPY", "date": "2020-01-02", "div_cash": 1}]), "not a component"),
        (lambda c: c["validation"]["flag_gap_pp"].update({"7y": 1}), "unknown period"),
    ],
)
def test_config_errors_name_the_problem(raw_config, mutate, message):
    mutate(raw_config)
    with pytest.raises(ConfigError, match=message):
        parse_config(raw_config)


# --- fetch ---

RECORDS = [{"date": "2024-01-02T00:00:00.000Z", "close": 10.0, "adjClose": 10.0, "divCash": 0.0, "splitFactor": 1.0}]


class FakeResponse:
    def __init__(self, status=200, payload=RECORDS):
        self.status_code, self._payload = status, payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class CallLog(list):
    pass


def _stale(path):
    old = time.time() - 48 * 3600
    os.utime(path, (old, old))


def test_downloads_once_then_uses_cache(tmp_path, monkeypatch):
    log = CallLog()
    monkeypatch.setattr(fetch.requests, "get", lambda url, **kw: log.append((url, kw)) or FakeResponse())
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")
    cache = TiingoCache(tmp_path)
    assert cache.get("VTSAX") == RECORDS
    assert cache.get("VTSAX") == RECORDS
    assert len(log) == 1
    url, kw = log[0]
    assert "test-key" not in url and "test-key" not in json.dumps(kw["params"])  # key only in the header
    assert kw["headers"]["Authorization"] == "Token test-key"


def test_offline_never_calls_network(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: pytest.fail("network call while offline"))
    (tmp_path / "VTSAX.json").write_text(json.dumps(RECORDS))
    _stale(tmp_path / "VTSAX.json")
    assert TiingoCache(tmp_path, offline=True).get("VTSAX") == RECORDS
    with pytest.raises(FetchError, match="--offline"):
        TiingoCache(tmp_path, offline=True).get("VTIAX")


def test_rate_limit_stops_further_requests_and_falls_back_to_stale_cache(tmp_path, monkeypatch):
    log = CallLog()
    monkeypatch.setattr(fetch.requests, "get", lambda url, **kw: log.append(url) or FakeResponse(429, {"detail": "slow down"}))
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")
    for t in ("VTSAX", "VTIAX"):
        (tmp_path / f"{t}.json").write_text(json.dumps(RECORDS))
        _stale(tmp_path / f"{t}.json")
    cache = TiingoCache(tmp_path)
    assert cache.get("VTSAX") == RECORDS
    assert cache.get("VTIAX") == RECORDS
    assert len(log) == 1  # no second request after the 429
    assert len(cache.notes) == 2
    with pytest.raises(FetchError, match="rate limit"):
        cache.get("VBTLX")  # nothing cached to fall back on


def test_network_error_without_cache_is_a_clear_error(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("no route to host")

    monkeypatch.setattr(fetch.requests, "get", boom)
    monkeypatch.setenv("TIINGO_API_KEY", "test-key")
    with pytest.raises(FetchError, match="no route"):
        TiingoCache(tmp_path).get("VTSAX")


def test_missing_key_and_bad_ticker(tmp_path, monkeypatch):
    monkeypatch.delenv("TIINGO_API_KEY", raising=False)
    with pytest.raises(FetchError, match="TIINGO_API_KEY"):
        TiingoCache(tmp_path).get("VTSAX")
    with pytest.raises(FetchError, match="not a valid ticker"):
        TiingoCache(tmp_path).get("../../etc/passwd")
