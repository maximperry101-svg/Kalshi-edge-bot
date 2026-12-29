"""Forward-only KXBTC15M opening study. No credentials or order-writing paths."""
import re
import sqlite3
import time
from datetime import datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime

import db_utils
import requests
import cooldown

SERIES = "KXBTC15M"
READ_API = "https://external-api-read.kalshi.com/trade-api/v2"
DOLLAR = 10_000  # Integers in $0.0001 units, including fees.
MIN_PRICE, MAX_PRICE = 5000, 5800
ENTRY_SECONDS, COOLDOWN = 120, 900
LOSS_LIMIT = 20 * DOLLAR
MAX_AGE = 4
quorum = None


def permitted(feed, ticker, now):
    snapshot = quorum
    return (getattr(feed,"require_quorum",False) is not True or
            bool(snapshot and snapshot[0]==ticker and now<=snapshot[1]))


SNAPSHOT = {"mode": "paper", "state": "starting", "page": "/opening"}


def fee(price):
    """One immediate fill, quadratic multiplier 1, direct-member precision."""
    divisor = 100 * DOLLAR
    return (7 * price * (DOLLAR - price) + divisor - 1) // divisor


def epoch(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("missing market timezone")
    return dt.timestamp()


def active_market(markets, now, series=SERIES):
    active = []
    for m in markets:
        if (m.get("status") != "active" or m.get("market_type") != "binary"
                or not re.fullmatch(re.escape(series)+r"-[A-Z0-9-]+", m.get("ticker", ""))
                or m.get("strike_type") != "greater_or_equal"
                or Decimal(m.get("notional_value_dollars", "0")) != 1):
            continue
        start, end = epoch(m["open_time"]), epoch(m["close_time"])
        if start <= now < end and 0 < end-start <= COOLDOWN:
            active.append((m["ticker"], start, end))
    return active[0] if len(active) == 1 else None


def top(book):
    """Return YES and NO asks, each paired with the opposite best bid's depth."""
    def ask(side):
        levels = book.get(side + "_dollars")
        if not levels:
            raise ValueError("empty book")
        bid, size = map(Decimal, levels[-1])
        if not bid.is_finite() or not size.is_finite() or not 0 < bid < 1 or size <= 0:
            raise ValueError("bad book")
        units = (1 - bid) * DOLLAR
        if units != int(units):
            raise ValueError("invalid price increment")
        return int(units), size
    yes, no = ask("no"), ask("yes")
    if yes[0] + no[0] <= DOLLAR:
        raise ValueError("crossed or locked book")
    return {"yes": yes, "no": no}


def choose(quotes):
    yes, no = quotes["yes"][0], quotes["no"][0]
    if yes == no:
        return None, "Tied prices"
    side = "yes" if yes > no else "no"
    price, depth = quotes[side]
    if not MIN_PRICE <= price <= MAX_PRICE:
        return None, "Leader outside 50–58¢"
    if depth < 1:
        return None, "Less than one contract available"
    return side, "Eligible"


class Quotes:
    series = SERIES
    """Only use public market data. Reject stale HTTP snapshots for executions."""
    def __init__(self, session):
        self.session = session
        self.checked_book = False

    def read(self, path, params=None, fresh=False):
        started = time.monotonic()
        r = cooldown.get(self.session, READ_API + path, params=params, timeout=(2, 3),
                             headers={"Cache-Control": "no-cache"}, allow_redirects=False)
        r.raise_for_status()
        if r.status_code != 200:
            raise ValueError("unexpected response")
        if fresh:
            stamp = parsedate_to_datetime(r.headers["Date"]).timestamp()
            if (not -2 <= time.time()-stamp <= MAX_AGE
                    or not 0 <= float(r.headers.get("Age", 0)) <= MAX_AGE
                    or time.monotonic()-started > MAX_AGE):
                raise ValueError("stale quote response")
        data = r.json()
        if fresh:
            self.book_time = min(stamp, time.time()-float(r.headers.get("Age",0)))
            # Some sources add an exchange timestamp. Never replace it with receipt time.
            for part in (data, data.get("orderbook_fp", {})):
                for field in ("ts", "timestamp", "ts_ms"):
                    if field in part:
                        value = part[field]
                        if isinstance(value, str) and "T" in value:
                            ts = epoch(value)
                        else:
                            ts = float(value)
                            if field == "ts_ms" or ts > 1e11:
                                ts /= 1000
                        if not -2 <= time.time()-ts <= MAX_AGE:
                            raise ValueError("old exchange snapshot")
                        self.book_time = min(self.book_time, ts)
            if time.time()-self.book_time > MAX_AGE:
                raise ValueError("old snapshot")
        return data

    def discover(self):
        data = self.read("/markets", {"series_ticker": self.series, "status": "open", "limit": 100})
        if data.get("cursor"):
            raise ValueError("ambiguous series listing")
        return data["markets"]

    def book(self, ticker):
        data = self.read("/markets/" + ticker + "/orderbook", {"depth": 1}, fresh=True)
        quotes = top(data["orderbook_fp"])
        if not self.checked_book:
            print("OPENING verified fresh two-sided order book", ticker, flush=True)
            self.checked_book = True
        return quotes

    def final(self, ticker):
        m = self.read("/markets/" + ticker)["market"]
        if (m.get("ticker") == ticker and m.get("status") == "finalized"
                and m.get("result") in ("yes", "no")):
            return m["result"]
        return None

    def check_connection(self, ticker):
        # A read-only check when deployed mid-window, never an entry signal.
        if not self.checked_book:
            try:
                self.book(ticker)
            except Exception as exc:
                print("OPENING book check", type(exc).__name__, str(exc)[:95], flush=True)


def initialize(db):
    db.row_factory = sqlite3.Row
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS opening (
            ticker TEXT PRIMARY KEY, opens REAL NOT NULL, closes REAL NOT NULL,
            checked REAL NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL,
            yes_ask INTEGER, no_ask INTEGER, side TEXT, signal INTEGER,
            filled REAL, price INTEGER, fee INTEGER, result TEXT, settled REAL,
            CHECK(side IN ('yes','no')), CHECK(result IN ('yes','no')),
            CHECK(price BETWEEN 5000 AND 5800),
            CHECK(filled IS NULL OR (price IS NOT NULL AND fee IS NOT NULL
                  AND side IS NOT NULL AND filled >= opens AND filled < opens+120 AND filled < closes))
        )""")


def totals(db):
    return db.execute("""SELECT COUNT(filled) AS trades, COUNT(result) AS settled,
        COALESCE(SUM(side=result),0) AS wins, MAX(filled) AS last_entry,
        COALESCE(SUM(CASE WHEN result IS NULL THEN price+fee END),0) AS risk,
        COALESCE(SUM(CASE WHEN result IS NOT NULL THEN price END),0) AS spent,
        COALESCE(SUM(CASE WHEN result IS NOT NULL THEN fee END),0) AS fees,
        COALESCE(SUM(CASE WHEN result IS NOT NULL
          THEN (side=result)*10000-price-fee END),0) AS pnl
        FROM opening""").fetchone()


def guard(stats, now):
    if stats["pnl"] - stats["risk"] - MAX_PRICE - fee(MAX_PRICE) < -LOSS_LIMIT:
        return "Loss limit"
    if stats["last_entry"] is not None and now - stats["last_entry"] < COOLDOWN:
        return "15-minute cooldown"
    return None


def resolve(db, feed, now):
    pending = db.execute("""SELECT ticker, side, price, fee FROM opening
        WHERE filled IS NOT NULL AND result IS NULL AND closes<=?""", (now,)).fetchall()
    for row in pending:
        ticker = row["ticker"]
        try:
            result = feed.final(ticker)
        except Exception as exc:
            print("OPENING settlement delayed", ticker, type(exc).__name__, flush=True)
            continue
        if result not in ("yes", "no"):
            continue
        with db:
            updated = db.execute("""UPDATE opening SET result=?, settled=?, state='settled',
                reason='Final Kalshi result' WHERE ticker=? AND result IS NULL""",
                (result, now, ticker))
        if updated.rowcount:
            pnl = int(row["side"] == result)*DOLLAR - row["price"] - row["fee"]
            print(f"OPENING settled {ticker} result={result} net={pnl/DOLLAR:+.4f}", flush=True)


def evaluate(db, feed, window, clock=time.time):
    ticker, start, end = window
    cutoff = min(end, start + ENTRY_SECONDS)
    now = clock()
    if not start <= now < end:
        return "Waiting for an active market"
    with db:
        db.execute("""INSERT OR IGNORE INTO opening(ticker,opens,closes,checked,state,reason)
                      VALUES(?,?,?,?,'watching','Waiting for quotes')""", (ticker,start,end,now))
    row = db.execute("SELECT * FROM opening WHERE ticker=?", (ticker,)).fetchone()
    if row["state"] != "watching":
        return row["reason"]
    if start != row["opens"] or end != row["closes"]:
        return "Market timing changed"

    def update(reason, state="watching", book=None):
        with db:
            db.execute("""UPDATE opening SET checked=?,state=?,reason=?,
               yes_ask=COALESCE(?,yes_ask), no_ask=COALESCE(?,no_ask)
               WHERE ticker=? AND state='watching'""",
               (clock(), state, reason, book and book["yes"][0], book and book["no"][0], ticker))
        return reason

    if now >= cutoff:
        reason = row["reason"] if row["checked"] < cutoff else "Joined after entry window"
        return update(reason, "skipped")
    blocked = guard(totals(db), now)
    if blocked:
        return update(blocked)
    if not permitted(feed,ticker,now):
        return update("Waiting for spot and book quorum")
    book = feed.book(ticker)
    side, reason = choose(book)
    now = clock()
    if not start <= now < cutoff:
        return update("Entry window closed", "skipped")
    if not side:
        return update(reason, book=book)

    # Claim the one IOC attempt before another network call. Never retry an
    # interrupted order after restart. No transaction spans a network request.
    with db:
        cur = db.execute("""UPDATE opening SET state='unfilled',reason='No verified fill',
            checked=?,side=?,signal=?,yes_ask=?,no_ask=? WHERE ticker=? AND state='watching'""",
            (now, side, book[side][0], book["yes"][0], book["no"][0], ticker))
    if not cur.rowcount:
        return "Already evaluated"
    match = feed.book(ticker)
    matched_side, _ = choose(match)
    price = match[side][0]
    cost = fee(price)
    with db:
        db.execute("BEGIN IMMEDIATE")
        filled = clock()
        blocked = guard(totals(db), filled)
        if not permitted(feed,ticker,filled) or not start <= filled < cutoff or not 0 <= filled-now <= MAX_AGE:
            blocked = "Signal expired"
        elif matched_side != side:
            blocked = "Price, lead or depth changed"
        if blocked:
            db.execute("UPDATE opening SET reason=? WHERE ticker=?", (blocked, ticker))
            return blocked
        db.execute("""UPDATE opening SET state='open', reason='Holding until settlement',
                   filled=?, price=?, fee=? WHERE ticker=? AND state='unfilled'""",
                   (filled, price, cost, ticker))
    print(f"OPENING paper {ticker} {side} 1 @ {price/DOLLAR:.4f} fee={cost/DOLLAR:.4f}", flush=True)
    return "Holding until settlement"


def report(db, ticker, now, message, healthy=True):
    s = totals(db)
    n = s["settled"]
    recent = []
    for row in db.execute("SELECT * FROM opening ORDER BY opens DESC LIMIT 24"):
        item = dict(row)
        item["net"] = None
        if row["result"]:
            item["net"] = (int(row["side"] == row["result"])*DOLLAR-row["price"]-row["fee"])/DOLLAR
        for key in ("yes_ask","no_ask","signal","price","fee"):
            if item[key] is not None:
                item[key] /= DOLLAR
        recent.append(item)
    return dict(mode="paper", page="/opening", series=SERIES, updated=now,
                market=ticker, state="running" if healthy else "waiting", message=message,
                loss_limit=LOSS_LIMIT/DOLLAR, guard=guard(s,now),
                trades=s["trades"], settled=n, wins=s["wins"], open_bets=s["trades"]-n,
                at_risk=s["risk"]/DOLLAR, pnl=s["pnl"]/DOLLAR, fees=s["fees"]/DOLLAR,
                win_rate=s["wins"]/n if n else None,
                mean_price=s["spent"]/DOLLAR/n if n else None,
                break_even=(s["spent"]+s["fees"])/DOLLAR/n if n else None,
                next_eligible=s["last_entry"]+COOLDOWN if s["last_entry"] else None,
                recent=recent)


def step(db, feed, clock=time.time):
    now = clock()
    with db:
        db.execute("""UPDATE opening SET state='skipped'
                      WHERE state='watching' AND (opens+120<=? OR closes<=?)""", (now,now))
    resolve(db, feed, now)
    markets = feed.discover()
    window = active_market(markets, clock())
    ticker = window[0] if window else None
    message = evaluate(db, feed, window, clock) if window else "Waiting for an active market"
    return report(db, ticker, clock(), message)


def run(path):
    """One writer on the primary. Publish whole snapshots for read-only clients."""
    global SNAPSHOT
    while True:
        try:
            with db_utils.get_db_connection(path) as db, requests.Session() as session:
                initialize(db)
                feed = Quotes(session)
                feed.require_quorum = True
                last_log, last_status = 0, None
                while True:
                    try:
                        snap = step(db, feed)
                    except (requests.RequestException, ValueError, TypeError, KeyError,
                            ArithmeticError, IndexError, AttributeError) as exc:
                        error = str(exc) if type(exc) is ValueError else type(exc).__name__
                        print("OPENING data unavailable", error[:90], flush=True)
                        snap = report(db, None, time.time(), "Waiting for verified data", False)
                    SNAPSHOT = snap
                    current = snap["recent"][0] if snap["recent"] else {}
                    if snap["market"] and current.get("state") == "skipped":
                        feed.check_connection(snap["market"])
                    status = (snap["market"], current.get("state"), snap["state"])
                    if status != last_status or time.monotonic()-last_log >= 60:
                        print(f"OPENING paper-only {status} {snap['message']} "
                              f"trades={snap['trades']} settled={snap['settled']} "
                              f"net={snap['pnl']:+.4f} risk={snap['at_risk']:.4f}", flush=True)
                        last_log, last_status = time.monotonic(), status
                    # Only the exchange's own open/close times authorize entry.
                    now = time.time()
                    remaining = current.get("closes", now)-now
                    delay = 3 if (not snap["market"] or current.get("state") == "watching") else 20
                    time.sleep(min(delay, max(1, remaining + 0.3)) if remaining>0 else delay)
        except Exception as exc:
            print("OPENING paused, retrying", type(exc).__name__, flush=True)
            SNAPSHOT = {"mode": "paper", "state": "waiting", "page": "/opening",
                        "updated": time.time(), "message": "Study unavailable. Retrying."}
            time.sleep(20)
