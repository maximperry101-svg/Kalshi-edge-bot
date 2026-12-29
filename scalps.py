"""Isolated, one-contract paper scalps. All accounting uses $0.0001 units.

Only the primary writer calls step(), once per fresh HTTP-checked book. The
three strategies are parallel experiments; never add their returns together.
"""
import math
import re
import sqlite3
import traders

from opening import DOLLAR, fee

LANES = ("trend", "reversal", "consensus")
CENT = DOLLAR // 100
SLIP = CENT
LIMIT = 20 * DOLLAR
MAX_ENTRIES = 3
COOLDOWN = 20
MIN_AGE, LAST_ENTRY, EXIT_BEFORE_CLOSE = 20, 90, 65
TAKE, STOP, MAX_HOLD = 4 * CENT, -12 * CENT, 75
# A pending entry is deliberately lost on restart or interrupted data.
_pending = {}
_states = {}
_window = None
_last_at = None
_equity_cache = {}


def clear():
    """Discard entry checks on bad data. Never cancel durable exit requests."""
    global _window
    _window = None
    _pending.clear()
    _states.clear()


def setup(db):
    global _last_at
    clear()
    _last_at = None
    _equity_cache.clear()
    db.row_factory = sqlite3.Row
    traders.setup(db)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS scalps (
            id INTEGER PRIMARY KEY,
            lane TEXT NOT NULL CHECK(lane IN ('trend','reversal','consensus')),
            market TEXT NOT NULL, opened REAL NOT NULL, closes REAL NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('UP','DOWN')),
            signal REAL NOT NULL, signal_ask INTEGER NOT NULL,
            entered REAL NOT NULL, ask INTEGER NOT NULL, price INTEGER NOT NULL,
            entry_fee INTEGER NOT NULL, exit_requested REAL, trigger_reason TEXT,
            exited REAL, bid INTEGER, exit_price INTEGER, exit_fee INTEGER,
            pnl INTEGER, reason TEXT,
            CHECK(entered >= opened+20 AND entered < closes-90),
            CHECK(entered-signal BETWEEN 1 AND 7),
            CHECK(ask BETWEEN 1500 AND 8500 AND price=ask+100 AND entry_fee>0),
            CHECK((exited IS NULL AND pnl IS NULL AND exit_price IS NULL)
                OR (exited IS NOT NULL AND exited>entered AND exit_price IS NOT NULL
                    AND exit_fee IS NOT NULL AND pnl IS NOT NULL
                    AND pnl=exit_price-price-entry_fee-exit_fee))
        )""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS scalp_one_open
                      ON scalps(lane) WHERE exited IS NULL""")
        db.execute("CREATE INDEX IF NOT EXISTS scalp_market ON scalps(market,lane)")


def _valid(quotes):
    try:
        for key in ("yes", "no"):
            price, size = quotes[key]
            if (type(price) is not int or not 0 < price < DOLLAR
                    or not math.isfinite(size) or size <= 0):
                return False
        return quotes["yes"][0] + quotes["no"][0] > DOLLAR
    except (ArithmeticError, IndexError, KeyError, TypeError, ValueError):
        return False


def _sale(row, quotes):
    # The UP bid is 1 minus the DOWN ask, with that opposite quote's size.
    opposite, size = quotes["no" if row["side"] == "UP" else "yes"]
    bid = DOLLAR - opposite
    price = bid - SLIP
    if size < 1 or price <= 0:
        return None
    cost = fee(price)
    return bid, price, cost, price - cost - row["price"] - row["entry_fee"]


def _manage(db, row, window, at, quotes, vote):
    if (row["market"], row["opened"], row["closes"]) != window:
        return "Awaiting final result"
    if at <= row["entered"]:
        return "Waiting for next quote"
    sale = _sale(row, quotes)
    if row["exit_requested"] is not None:
        # Never sell against the same snapshot that triggered the exit.
        if not sale or at - row["exit_requested"] < 1:
            return "Exit pending"
        db.execute("""UPDATE scalps SET exited=?,bid=?,exit_price=?,exit_fee=?,
                   pnl=?,reason=trigger_reason WHERE id=? AND exited IS NULL""",
                   (at, *sale, row["id"]))
        return "Cooldown"
    style = db.execute("SELECT 1 FROM styles_v1 WHERE trade=?", (row["id"],)).fetchone()
    duration,take,stop = traders.RULES[row["lane"]][:3] if style else (MAX_HOLD,TAKE,STOP)
    if duration is None:
        return "Holding to settlement"
    if at >= row["closes"] - EXIT_BEFORE_CLOSE:
        reason = "Closing window"
    elif at - row["entered"] >= duration:
        reason = "Time limit"
    elif sale and sale[3] <= stop:
        reason = "Stop"
    elif sale and sale[3] >= take:
        reason = "Profit target"
    elif vote in ("UP", "DOWN") and vote != row["side"]:
        reason = "Signal reversed"
    else:
        return "Holding" if sale else "Thin exit book"
    db.execute("""UPDATE scalps SET exit_requested=?,trigger_reason=?
                  WHERE id=? AND exited IS NULL""", (at, reason, row["id"]))
    return "Exit pending"


def _lane(db, lane, window, at, quotes, vote, tick=None):
    ticker, opened, closes = window
    check = _pending.pop(lane, None)
    row = db.execute("SELECT * FROM scalps WHERE lane=? AND exited IS NULL", (lane,)).fetchone()
    limit,spread = traders.RULES[lane][3:] if tick else (MAX_ENTRIES,300)
    if row:
        if tick and lane=="consensus" and row["market"]==ticker:
            traders.dip_check(db,row,at,quotes,tick,_pending)
        return _manage(db, row, window, at, quotes, vote)
    if at < opened + MIN_AGE or at >= closes - LAST_ENTRY:
        return "Entry window closed"
    n, last, start, end = db.execute("""SELECT COUNT(*),MAX(exited),MIN(opened),MAX(closes)
        FROM scalps WHERE market=? AND lane=?""", (ticker, lane)).fetchone()
    if n and (opened != start or closes != end):
        return "Market timing changed"
    if n >= limit:
        return "Window limit"
    if last is not None and at - last < COOLDOWN:
        return "Cooldown"
    if tick and lane=="consensus" and not 300<=at-opened<600:
        return "Building 5m range" if at-opened<300 else "Window passed"
    if vote not in ("UP", "DOWN"):
        return "Watching"
    if quotes["yes"][0] + quotes["no"][0] - DOLLAR > spread:
        return f"Spread above {spread//CENT}¢"
    if min(quotes["yes"][1], quotes["no"][1]) < 1:
        return "Thin book"
    ask = quotes["yes" if vote == "UP" else "no"][0]
    if not 15 * CENT <= ask <= 85 * CENT:
        return "Outside 15–85¢"
    if not (check and check[0] == vote and 1 <= at - check[1] <= 7
            and ask <= check[2] + CENT):
        _pending[lane] = (vote, at, ask)
        return "Checking " + vote
    price = ask + SLIP
    cost = fee(price)
    net = db.execute("SELECT COALESCE(SUM(pnl),0) FROM scalps WHERE lane=?", (lane,)).fetchone()[0]
    if net - price - cost < -LIMIT:
        return "Loss limit"
    ticket = db.execute("""INSERT INTO scalps(lane,market,opened,closes,side,signal,signal_ask,
                  entered,ask,price,entry_fee) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
               (lane, *window, vote, check[1], check[2], at, ask, price, cost))
    if tick:
        db.execute("INSERT INTO styles_v1(trade,target) VALUES(?,?)",(ticket.lastrowid,tick["target"]))
        if lane=="consensus":
            return "Holding to settlement"
    return "Holding"


def step(db, ticker, opened, closes, at, quotes, votes, tick=None):
    """One distinct observation, timestamped on receipt, never a backfilled candle."""
    global _window, _last_at
    if (not isinstance(ticker, str) or not re.fullmatch(r"KXBTC15M-[A-Z0-9-]+", ticker)
            or not all(isinstance(t, (int, float)) and math.isfinite(t)
                       for t in (opened, closes, at))
            or not opened <= at < closes or closes - opened > 900
            or (_last_at is not None and at <= _last_at) or not _valid(quotes)):
        clear()
        return
    window = (ticker, opened, closes)
    if window != _window or _last_at is None or at - _last_at > 7:
        clear()
    _window, _last_at = window, at
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            for lane in LANES:
                _states[lane] = _lane(db, lane, window, at, quotes, votes.get(lane), tick)
    except Exception:
        clear()
        raise


def resolve(db, feed, now):
    """A missed exit stays exposed until the exchange publishes its final result."""
    due = db.execute("""SELECT DISTINCT market FROM scalps
                        WHERE exited IS NULL AND closes<=?""", (now,)).fetchall()
    for (market,) in due:
        try:
            result = feed.final(market)
        except Exception as exc:
            print("Scalp final delayed", market, type(exc).__name__, flush=True)
            continue
        if result not in ("yes", "no"):
            continue
        side = "UP" if result == "yes" else "DOWN"
        with db:
            db.execute("""UPDATE scalps SET exited=?,exit_fee=0,exit_price=(side=?)*10000,
                       pnl=(side=?)*10000-price-entry_fee,reason=?
                       WHERE market=? AND exited IS NULL AND closes<=?""",
                       (now, side, side, "Final " + side, market, now))


def score_start(db, now):
    """Freeze the first deployment boundary, including already-open tickets."""
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS score_periods(
            name TEXT PRIMARY KEY, started REAL NOT NULL, after_id INTEGER NOT NULL)""")
        db.execute("""INSERT OR IGNORE INTO score_periods
            SELECT 'dec26',?,COALESCE(MAX(id),0) FROM scalps""",(now,))
    return tuple(db.execute("SELECT started,after_id FROM score_periods WHERE name='dec26'").fetchone())


def equity_curve(db, lane, closed, pnl, after_id=0):
    """Read-only cumulative realized P&L, sampled across all closed trades.

    The last point always equals the full ledger total. Intermediate samples
    are actual ledger values, not reconstructed from the recent tape. Open
    positions and other lanes are excluded. Cache until immutable totals change.
    """
    key = (id(db), lane, closed, pnl, after_id)
    cached = _equity_cache.get((lane, after_id))
    if cached and cached[0] == key:
        return cached[1]
    stride = max(1, math.ceil(closed / 160))
    points = [[0, 0.0]]
    if closed:
        for n, total in db.execute("""WITH ledger AS (
            SELECT ROW_NUMBER() OVER (ORDER BY exited,id) AS n,
                   SUM(pnl) OVER (ORDER BY exited,id ROWS UNBOUNDED PRECEDING) AS total
            FROM scalps WHERE lane=? AND id>? AND exited IS NOT NULL)
            SELECT n,total FROM ledger WHERE n % ?=0 OR n=? ORDER BY n""", (lane, after_id, stride, closed)):
            points.append([n, total / DOLLAR])
    _equity_cache[lane, after_id] = (key, points)
    return points


def report(db, ticker, quotes=None, after_id=0):
    """Public USD amounts. Closed totals exclude all open costs and marks."""
    live = bool(_window and _window[0] == ticker and _valid(quotes))

    def trade(row):
        d = dict(row)
        for key in ("price", "signal_ask", "ask", "bid", "entry_fee", "exit_price", "exit_fee", "pnl"):
            if d[key] is not None:
                d[key] /= DOLLAR
        d["mark"] = None
        if row["exited"] is None:
            d["reason"] = "Exit pending" if row["exit_requested"] is not None else "Open"
            if live and (row["market"], row["opened"], row["closes"]) == _window:
                sale = _sale(row, quotes)
                if sale:
                    d["mark"] = sale[3] / DOLLAR
        return d

    lanes = {k: dict(closed=0, wins=0, losses=0, flat=0, pnl=0., fees=0., open=None, entries=0,
                     state=_states.get(k, "Waiting") if live else "Waiting") for k in LANES}
    for lane, n, wins, losses, flat, pnl, fees in db.execute("""SELECT lane,COUNT(*),SUM(pnl>0),SUM(pnl<0),SUM(pnl=0),
            SUM(pnl),SUM(entry_fee+exit_fee) FROM scalps WHERE id>? AND exited IS NOT NULL GROUP BY lane""",(after_id,)):
        lanes[lane].update(closed=n, wins=wins, losses=losses, flat=flat, pnl=pnl / DOLLAR, fees=fees / DOLLAR)
    for lane, gross, won, lost, markets in db.execute("""
        SELECT lane,SUM(COALESCE(bid,exit_price)-ask),SUM(MAX(pnl,0)),SUM(MIN(pnl,0)),
               COUNT(DISTINCT market) FROM scalps WHERE id>? AND exited IS NOT NULL GROUP BY lane""",(after_id,)):
        a = lanes[lane]
        a.update(gross=gross/DOLLAR, markets=markets,
                 avg_win=won/DOLLAR/a["wins"] if a["wins"] else None,
                 avg_loss=lost/DOLLAR/a["losses"] if a["losses"] else None)
    curves = {k:equity_curve(db,k,v["closed"],v["pnl"],after_id) for k,v in lanes.items()}
    if after_id:
        # Never duplicate marks or live state in a second feed.
        return dict(lanes=lanes, equity=curves)
    for lane, n in db.execute("SELECT lane,COUNT(*) FROM scalps WHERE market=? GROUP BY lane", (ticker,)):
        lanes[lane]["entries"] = n
    for row in db.execute("SELECT * FROM scalps WHERE exited IS NULL"):
        lanes[row["lane"]]["open"] = trade(row)
    recent = [trade(r) for r in db.execute("SELECT * FROM scalps ORDER BY id DESC LIMIT 18")]
    # Strict Breakout has its own tape: other lanes cannot crowd its activity out.
    featured = [trade(r) for r in db.execute("""SELECT s.* FROM scalps s
        JOIN styles_v1 v ON v.trade=s.id WHERE s.lane='consensus'
        ORDER BY s.id DESC LIMIT 24""")]
    return dict(lanes=lanes, recent=recent, featured=featured, equity=curves)
