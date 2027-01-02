"""L1: separate, forward-only late checkpoint; original strict trades untouched."""
import scalps
import traders

class LateBreakout:
    def __init__(self, db, cutoff):
        self.db, self.cutoff = db, cutoff
        self.reset()
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS late_breakout_l1(
                market TEXT PRIMARY KEY, opened REAL NOT NULL, closes REAL NOT NULL,
                observed REAL NOT NULL, side TEXT, ask INTEGER, cost INTEGER,
                reason TEXT NOT NULL, outcome TEXT, resolved REAL,
                CHECK(side IS NULL OR side IN ('UP','DOWN')),
                CHECK((side IS NULL AND ask IS NULL AND cost IS NULL) OR
                    (side IS NOT NULL AND ask BETWEEN 1500 AND 8500 AND cost>ask)),
                CHECK(observed>=closes-300 AND observed<closes-270))""")

    def reset(self):
        self.pending = None
        self.state = "Waiting for fresh data"

    def step(self, tick, history, book, bars, ready):
        at, market, opened, closes = (tick[k] for k in ("at","market","opened","closes"))
        if not ready or not scalps._valid(book):
            self.reset()
            return
        if self.db.execute("SELECT 1 FROM late_breakout_l1 WHERE market=?", (market,)).fetchone():
            self.pending = None
            self.state = "Checkpoint recorded"
            return
        if at < closes-300:
            self.reset()
            self.state = "Waiting for five minutes left"
            return
        if at >= closes-270:
            self.reset()
            self.state = "Checkpoint missed or no confirmed quote"
            return
        if not bars or bars["cutoff"]!=opened or closes-opened!=900:
            self.reset()
            self.state = "Missing completed candles"
            return
        hour = bars["h1"]["close"]-bars["h1"]["open"]
        side, reason = traders.breakout(history, opened, at, tick["target"], tick["btc"], hour, late=True)
        if reason == "Incomplete opening range":
            self.reset()
            self.state = reason
            return
        # Fixed 30-second observation window. Pass on no valid setup; no forced direction.
        ask = book["yes" if side=="UP" else "no"][0] if side else None
        if side and (min(q[1] for q in book.values())<1 or
                     sum(q[0] for q in book.values())-10000>200 or
                     not 1500<=ask<=8500):
            reason, side, ask = "Quote outside strict fill rules", None, None
        key = (market, opened, closes, tick["target"], side, reason)
        prev = self.pending
        self.pending = (key, at, ask)
        if not prev or prev[0]!=key or not 1<=at-prev[1]<=7 or (side and ask>prev[2]+100):
            self.state = "Confirming "+(side or "pass")
            return
        cost = ask+scalps.SLIP+scalps.fee(ask+scalps.SLIP) if side else None
        with self.db:
            self.db.execute("""INSERT OR IGNORE INTO late_breakout_l1
                (market,opened,closes,observed,side,ask,cost,reason) VALUES(?,?,?,?,?,?,?,?)""",
                (market,opened,closes,at,side,ask,cost,reason))
        self.pending = None
        self.state = "Checkpoint recorded"

    def settle(self, feed, now):
        due = self.db.execute("""SELECT market FROM late_breakout_l1
            WHERE outcome IS NULL AND closes<=? ORDER BY closes LIMIT 5""",(now,)).fetchall()
        for (market,) in due:
            # Reuse the official result already recorded by any strict trade.
            old=self.db.execute("""SELECT reason FROM scalps WHERE market=? AND
                bid IS NULL AND exit_price IN (0,10000) AND reason IN ('Final UP','Final DOWN') LIMIT 1""",(market,)).fetchone()
            try:
                result = ("yes" if old[0]=="Final UP" else "no") if old else feed.final(market)
            except Exception:
                continue
            if result not in ("yes","no"):
                continue
            with self.db:
                self.db.execute("""UPDATE late_breakout_l1 SET outcome=?,resolved=?
                    WHERE market=? AND outcome IS NULL""",("UP" if result=="yes" else "DOWN",now,market))

    def report(self, market, book=None):
        rows = self.db.execute("""SELECT l.*,s.side AS early_side,s.pnl AS early_net
            FROM late_breakout_l1 l LEFT JOIN scalps s ON s.id=(
                SELECT s2.id FROM scalps s2 JOIN styles_v1 v ON v.trade=s2.id
                WHERE s2.market=l.market AND s2.lane='consensus' AND s2.id>?
                ORDER BY s2.id LIMIT 1)
            ORDER BY l.opened DESC""",(self.cutoff,)).fetchall()
        def record(r):
            d=dict(r)
            d["net"]=net(r)/10000 if r["outcome"] is not None and r["side"] else None
            d["fill"]=r["ask"]+scalps.SLIP if r["side"] else None
            d["entry_fee"]=r["cost"]-d["fill"] if r["side"] else None
            d["mark"]=None
            if r["side"] and r["outcome"] is None and r["market"]==market and scalps._valid(book):
                sale=scalps._sale(dict(side=r["side"],price=d["fill"],entry_fee=d["entry_fee"]),book)
                if sale is not None:
                    d["mark"]=sale[3]/10000
            return d
        def net(r):
            return (10000*int(r["side"]==r["outcome"])-r["cost"]) if r["side"] else 0
        settled=[r for r in rows if r["outcome"] is not None]
        trades=[r for r in settled if r["side"]]
        paired=[r for r in settled if r["early_net"] is not None]
        return dict(version="L1",state=self.state,market=market,
                    current=next((record(r) for r in rows if r["market"]==market),None),
                    latest=record(rows[0]) if rows else None,
                    latest_trade=next((record(r) for r in rows if r["side"]),None),settled=len(settled),
                    trades=len(trades),wins=sum(net(r)>0 for r in trades),
                    net=sum(map(net,trades))/10000,paired=len(paired),
                    early_net=sum(r["early_net"] for r in paired)/10000,
                    late_net=sum(map(net,paired))/10000,
                    paired_trades=sum(r["side"] is not None for r in paired))


def compare_history(db, cutoff, now):
    """Matched checkpoint rounds only. Never place orders or write a third ledger."""
    rows = db.execute("""
        SELECT l.side, l.outcome, l.cost, s.id, s.pnl
        FROM late_breakout_l1 l LEFT JOIN scalps s ON s.id=(
            SELECT e.id FROM scalps e JOIN styles_v1 v ON v.trade=e.id
            WHERE e.market=l.market AND e.lane='consensus' AND e.id>?
            ORDER BY e.id LIMIT 1)
        WHERE l.outcome IS NOT NULL AND l.closes<=?
    """, (cutoff, now-86400))
    groups = dict(early=[], late=[], hybrid=[])
    rounds = 0
    for side, outcome, cost, entry, pnl in rows:
        if entry is not None and pnl is None:
            continue
        rounds += 1
        late = 10000 * int(side == outcome) - cost if side else None
        if entry is not None:
            groups["early"].append(pnl)
        if side:
            groups["late"].append(late)
        # Choose by entry presence alone. Never replace a loss or flat result.
        if entry is not None or side:
            groups["hybrid"].append(pnl if entry is not None else late)
    return dict(rounds=rounds, **{
        key: dict(closed=len(values), wins=sum(v > 0 for v in values), pnl=sum(values)/10000)
        for key, values in groups.items()
    })
