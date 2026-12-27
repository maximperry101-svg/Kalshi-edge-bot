"""Read-only background context. Neither service supplies live execution quotes."""

import json
import math
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests
import cooldown


HOURLY = "https://crypto-paper-trader-production-6328acff.up.railway.app/api/status"
LAB = "https://kalshi-paper-lab-staging-production.up.railway.app"
MAX_BYTES = 1024 * 1024


def _read(url):
    """Read bounded public JSON only. Never forward responses or errors to the UI."""
    start = time.monotonic()
    with cooldown.get(requests, url, timeout=(1.5, 2), stream=True, allow_redirects=False,
                      headers={"Accept": "application/json", "Cache-Control": "no-cache"}) as r:
        if r.status_code != 200:
            raise ValueError("unavailable")
        buf = bytearray()
        for chunk in r.iter_content(16_384):
            if len(buf) + len(chunk) > MAX_BYTES or time.monotonic() - start > 4:
                raise ValueError("response limit")
            buf.extend(chunk)
    data = json.loads(buf)
    if not isinstance(data, dict):
        raise ValueError("unexpected response")
    return data


def _epoch(value):
    if not isinstance(value, str) or len(value) > 40:
        return -1
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.timestamp() if stamp.tzinfo is not None else -1
    except (ValueError, OverflowError, OSError):
        return -1


def _hourly(now):
    data = _read(HOURLY)
    monitor = data["monitor"]
    checked = _epoch(monitor.get("checked_at"))
    if monitor.get("state") != "online" or not 0 <= now - checked <= 1200:
        return {"state": "waiting"}
    # Coinbase timestamps are candle STARTS. Require the last completed UTC hour.
    start = int(now // 3600 - 1) * 3600
    for row in data["recent_signals"]:
        if not isinstance(row, dict) or row.get("symbol") != "BTC-USD":
            continue
        if row.get("candle_time") != start or not start + 3600 <= _epoch(row.get("ts")) <= checked:
            continue
        price, signal = row.get("price"), row.get("signal")
        if type(price) in (int, float) and 0 < price < 1e9 and signal in ("BUY", "SELL", "HOLD"):
            return {"state": "fresh", "candle_time": start, "signal": signal, "price": price}
    return {"state": "waiting"}


def _active(status, now):
    return (status.get("state") in ("idle", "working")
            and not status.get("last_error")
            and 0 <= now - _epoch(status.get("last_cycle")) <= 2100)


def _lab(now):
    # A 200 and ok=true can still mean the scanner stalled. Avoid the larger
    # response altogether when the worker isn't completing cycles.
    health = _read(LAB + "/health")
    if health.get("ok") is not True or not _active(health["agent"], now):
        return {"state": "waiting"}
    data = _read(LAB + "/api/status")
    if not _active(data["status"], now) or data["config"].get("paper_only") is not True:
        return {"state": "waiting"}
    trades = data["paper"]["trades"]
    if not isinstance(trades, list):
        return {"state": "waiting"}
    opened = int(now // 900) * 900
    close = datetime.fromtimestamp(opened + 900, ZoneInfo("America/New_York"))
    ticker = close.strftime("KXBTC15M-%y%b%d%H%M-%M").upper()
    matches = []
    for t in trades[:200]:
        if not isinstance(t, dict) or t.get("ticker") != ticker or t.get("status") != "open":
            continue
        at = _epoch(t.get("created_at"))
        if opened <= at <= now and t.get("side") in ("yes", "no"):
            matches.append((at, "UP" if t["side"] == "yes" else "DOWN"))
    latest = [{"ticker": ticker, "created_at": datetime.fromtimestamp(at, timezone.utc).isoformat(),
               "side": side} for at, side in sorted(matches, reverse=True)[:4]]
    return {"state": "online", "latest": latest}


def fetch(now):
    """Fetch independent context for a Unix timestamp in seconds, off the quote loop."""
    out = {"hourly": {"state": "waiting"}, "lab": {"state": "waiting"}}
    if type(now) not in (int, float) or not 0 < now < 1e11 or not math.isfinite(now):
        return out
    for source, read in (("hourly", _hourly), ("lab", _lab)):
        try:
            out[source] = read(now)
        except (requests.RequestException, ValueError, KeyError, TypeError,
                AttributeError, OverflowError, OSError, RecursionError):
            # Keep the other source available and discard all stale fields.
            pass
    return out
