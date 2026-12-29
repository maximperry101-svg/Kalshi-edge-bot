"""Read-only polling of the active Kalshi contract and an independent spot proxy."""
import math
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from email.utils import parsedate_to_datetime

import requests
import cooldown
import opening

# A receipt timestamp is not proof of matching-engine freshness. Never pass this
# estimate off as the licensed CF Benchmarks index or use it for settlement.
SPOT = {
    "Coinbase": ("https://api.coinbase.com/v2/prices/BTC-USD/spot", lambda d: d["data"]["amount"]),
    "Kraken": ("https://api.kraken.com/0/public/Ticker?pair=XBTUSD", lambda d: d["result"]["XXBTZUSD"]["c"][0]),
    "Bitstamp": ("https://www.bitstamp.net/api/v2/ticker/btcusd/", lambda d: d["last"]),
    "Gemini": ("https://api.gemini.com/v1/pubticker/btcusd", lambda d: d["last"]),
}
local = threading.local()


class Waiting(ValueError):
    pass


def check_age(headers, now):
    stamp = parsedate_to_datetime(headers["Date"]).timestamp()
    if not -2 <= now-stamp <= 4 or not 0 <= float(headers.get("Age", 0)) <= 4:
        raise Waiting("Old spot quote")


def spot(name, deadline, sources=SPOT):
    if not hasattr(local, "session"):
        local.session = requests.Session()
    url, extract = sources[name]
    r = cooldown.get(local.session, url, timeout=(1.4, 1.7), allow_redirects=False,
                          headers={"Cache-Control": "no-cache", "Accept": "application/json"})
    now = time.time()
    if r.status_code != 200 or time.monotonic() > deadline:
        raise Waiting("Slow spot feed")
    check_age(r.headers, now)
    data = r.json()
    if name == "Bitstamp" and "timestamp" in data and not -3 <= now-float(data["timestamp"]) <= 4:
        raise Waiting("Old spot timestamp")
    p = float(extract(data))
    if not math.isfinite(p) or not 0 < p < 1.e9:
        raise Waiting("Invalid spot price")
    return p


def cluster(prices):
    """Keep a coherent majority. Two venues cannot outvote two others."""
    if len(prices) < 3:
        raise Waiting("Need three fresh BTC feeds")
    mid = statistics.median(prices.values())
    valid = {k: v for k, v in prices.items() if abs(v-mid) <= mid*.0007}
    if len(valid) < 3 or max(valid.values())-min(valid.values()) > mid*.001:
        raise Waiting("BTC feeds disagree")
    return valid


class LiveFeed(opening.Quotes):
    def __init__(self, session, pool, series=opening.SERIES, sources=SPOT):
        super().__init__(session)
        self.pool = pool
        self.series, self.sources = series, sources
        self.contract = None
        self.refresh = 0

    def active(self):
        now = time.time()
        if self.contract and now < self.refresh and self.contract[1] <= now < self.contract[2]:
            return self.contract
        markets = self.discover()
        now = time.time()
        window = opening.active_market(markets, now, self.series)
        if not window or window[2]-window[1] != 900:
            raise Waiting("Waiting for the next 15m contract")
        row = next(m for m in markets if m["ticker"] == window[0])
        target = float(row.get("floor_strike") or 0)
        if not 0 < target < 1.e9:
            raise Waiting("Waiting for Kalshi’s target")
        self.contract = (*window, target)
        self.refresh = now+15
        return self.contract

    def sample(self):
        ticker, start, end, target = self.active()
        before = time.time()
        deadline = time.monotonic()+2.5
        tasks = {self.pool.submit(spot, name, deadline, self.sources): name for name in self.sources}
        try:
            quotes = self.book(ticker)
            book_time = self.book_time
        except (requests.RequestException, ValueError, ArithmeticError, KeyError, TypeError, IndexError):
            quotes, book_time = None, None
        done, pending = wait(tasks, timeout=max(0, deadline-time.monotonic()))
        for t in pending:
            t.cancel()
        prices = {tasks[f]: f.result() for f in done if not f.cancelled() and f.exception() is None}
        at = time.time()
        if not start <= at < end or not 0 <= at-before <= 3:
            raise Waiting("Waiting for a fresh snapshot")
        feeds = cluster(prices)
        return (ticker, start, end), target, at, feeds, quotes, book_time
