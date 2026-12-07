"""Tiingo end-of-day price client with an on-disk cache.

Raw responses are cached as data/cache/<TICKER>.json (one full-history request per ticker, at most once per
max_age_hours). Tiingo data is licensed for personal/internal use: the cache stays out of git.

Politeness: requests are sequential, there are no automatic retries, a 429 stops the run, and if a download fails
but an older cached copy exists, that copy is used (with a note) instead of retrying.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import requests

from .config import TICKER_RE

API_URL = "https://api.tiingo.com/tiingo/daily/{ticker}/prices"


class FetchError(RuntimeError):
    pass


class TiingoCache:
    def __init__(self, cache_dir: Path, start_date: str = "1990-01-01", max_age_hours: float = 24, offline: bool = False):
        self.cache_dir = Path(cache_dir)
        self.start_date = start_date
        self.max_age_hours = max_age_hours
        self.offline = offline
        self.downloaded: list[str] = []
        self.notes: list[str] = []  # non-fatal problems, e.g. fell back to a stale cache
        self.rate_limited = False  # after a 429, don't send more requests this run

    def path(self, ticker: str) -> Path:
        # Tickers become file names and URL path segments: allow only ticker characters.
        if not TICKER_RE.match(ticker):
            raise FetchError(f"{ticker!r} is not a valid ticker")
        return self.cache_dir / f"{ticker}.json"

    def is_fresh(self, ticker: str) -> bool:
        p = self.path(ticker)
        return p.exists() and (time.time() - p.stat().st_mtime) < self.max_age_hours * 3600

    def get(self, ticker: str) -> list[dict]:
        p = self.path(ticker)
        if self.offline:
            if not p.exists():
                raise FetchError(f"{ticker}: not in cache ({p}) and --offline was given")
            return json.loads(p.read_text())
        if not self.is_fresh(ticker):
            try:
                if self.rate_limited:
                    raise FetchError(f"{ticker}: skipped download (Tiingo rate limit hit earlier in this run)")
                self._download(ticker)
            except (FetchError, requests.RequestException) as e:
                if not p.exists():
                    raise FetchError(str(e)) from e
                age_h = (time.time() - p.stat().st_mtime) / 3600
                self.notes.append(f"{ticker}: download failed ({e}); using cached copy from {age_h:.0f}h ago")
        return json.loads(p.read_text())

    def _download(self, ticker: str) -> None:
        key = os.environ.get("TIINGO_API_KEY")
        if not key:
            raise FetchError("TIINGO_API_KEY is not set (put it in .env)")
        resp = requests.get(
            API_URL.format(ticker=ticker),
            params={"startDate": self.start_date, "format": "json"},
            # Key in a header, not the query string, so it doesn't end up in URLs/logs.
            headers={"Authorization": f"Token {key}", "Content-Type": "application/json"},
            timeout=60,
        )
        if resp.status_code == 429:
            self.rate_limited = True
            raise FetchError(f"{ticker}: Tiingo rate limit hit (free tier: 50 requests/hour). Retry later or use --offline.")
        if resp.status_code != 200:
            raise FetchError(f"{ticker}: Tiingo returned HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        if not isinstance(data, list) or not data:
            raise FetchError(f"{ticker}: unexpected Tiingo response: {str(data)[:200]}")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path(ticker).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(self.path(ticker))
        self.downloaded.append(ticker)
