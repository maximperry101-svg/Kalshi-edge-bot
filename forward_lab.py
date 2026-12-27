"""Forward-only paper comparisons. One paired observation per lane and market."""
from collections import Counter
import math
import statistics

import scalps
from opening import DOLLAR, fee

MIN_HISTORY = 20
HISTORY = 60


def choose(rows):
    """Pre-entry policy. Penalize noisy averages, abstain on weak evidence."""
    if len(rows) < MIN_HISTORY:
        return "observe"
    def score(values):
        return statistics.mean(values) - 1.64 * statistics.stdev(values) / math.sqrt(len(values))
    quick, hold = map(score, zip(*rows))
    if max(quick, hold) <= 0:
        return "skip"
    return "quick" if quick >= hold else "hold"


def signals(recent, read, book):
    """Use the same spot history, quotes and correlated forecasts as the guide."""
    votes = dict.fromkeys(scalps.LANES)
    if not read["ready"] or not scalps._valid(book):
        return votes, read["reason"]
    spread = book["yes"][0] + book["no"][0] - DOLLAR
    if spread > 200 or min(q[1] for q in book.values()) < 1:
        return votes, "Need ≤2¢ spread and depth"
    flow = read["flow"]
    side = "UP" if flow >= .01 else "DOWN" if flow <= -.01 else None
    if not side:
        return votes, "Waiting for book movement"
    at, spot, _ = recent[-1]
    trend = read["votes"]["trend"] == side
    turn = read["votes"]["reversal"] == side
    # Exclude the bounce itself from the level and require a distinct retest.
    sign = 1 if side == "UP" else -1
    older = [sign*p for t,p,_ in recent if 24 <= at-t <= 120]
    latest = [sign*p for t,p,_ in recent if 3 <= at-t <= 18]
    if older and latest and at-recent[0][0] >= 60:
        if trend and sign*spot > max(older):
            votes["trend"] = side
        if turn and abs(min(latest)-min(older)) <= 4 and sign*spot-min(latest) >= 4:
            votes["reversal"] = side
    if not (trend or turn):
        return votes, "Waiting for spot and book agreement"
    ask = book["yes" if side == "UP" else "no"][0]
    if not 1500 <= ask <= 8500:
        return votes, "Outside price range"
    blend = statistics.median([read[k] for k in ("prior","practice","reference")])
    fair = blend if side == "UP" else 1-blend
    if abs(fair - (ask-spread/2)/DOLLAR) > .12:
        return votes, "Forecast too far from book"
    paid = ask + scalps.SLIP
    # A settlement hypothesis incurs no resale fee. Keep a 2-cent buffer.
    if fair*DOLLAR < paid + fee(paid) + 200:
        return votes, "Below settlement cost buffer"
    votes["consensus"] = side
    return votes, "Team trial qualified"


class Lab:
    def __init__(self, db):
        self.db = db
        self.pending = {}
        self.last = None
        self.counts = Counter()
        self.original = Counter()
        self.state = {}
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS forward_v1(
                lane TEXT, market TEXT, closes REAL, entered REAL, side TEXT,
                price INTEGER, entry_fee INTEGER, policy TEXT, trained INTEGER,
                requested REAL, quick INTEGER, hold INTEGER, resolved REAL,
                PRIMARY KEY(lane,market),
                CHECK(policy IN ('observe','skip','quick','hold')))""")
            db.execute("CREATE INDEX IF NOT EXISTS forward_due ON forward_v1(hold,closes)")
        self.refresh()

    def refresh(self):
        self.totals = {}
        for lane in scalps.LANES:
            r = self.db.execute("""WITH records AS (
                SELECT *,CASE policy WHEN 'quick' THEN quick WHEN 'hold' THEN hold END AS picked
                FROM forward_v1 WHERE lane=? AND hold IS NOT NULL)
                SELECT COUNT(*),SUM(quick),SUM(hold),SUM(quick>0),SUM(hold>0),
                COUNT(picked),SUM(picked),SUM(picked>0),SUM(policy='skip'),
                SUM(CASE WHEN policy!='observe' THEN quick ELSE 0 END),
                SUM(CASE WHEN policy!='observe' THEN hold ELSE 0 END)
                FROM records""", (lane,)).fetchone()
            n,q,h,qw,hw,p,pnl,w,s,bq,bh = [v or 0 for v in r]
            last = self.db.execute("""SELECT policy,trained FROM forward_v1
                WHERE lane=? AND hold IS NOT NULL ORDER BY closes DESC LIMIT 1""",(lane,)).fetchone()
            self.totals[lane] = dict(last=last[0] if last else None,
                trained=last[1] if last else 0, n=n, quick=q/DOLLAR, hold=h/DOLLAR,
                quick_wins=qw, hold_wins=hw, selected=p, net=pnl/DOLLAR, wins=w,
                skipped=s, benchmark_quick=bq/DOLLAR, benchmark_hold=bh/DOLLAR)

    def settle(self, now):
        # Reuse the official result cache. A missed exit remains at risk.
        with self.db:
            changed = self.db.execute("""UPDATE forward_v1 AS f SET
                hold=(f.side=o.side)*10000-f.price-f.entry_fee,
                quick=COALESCE(quick,(f.side=o.side)*10000-f.price-f.entry_fee),
                resolved=? FROM scalp_outcomes AS o
                WHERE f.market=o.market AND hold IS NULL AND closes<=?""",(now,now)).rowcount
        if changed:
            self.refresh()

    def tick(self, window, target, recent, read, book):
        ticker, start, end = window
        at = recent[-1][0]
        if not (start <= at < end and end-start == 900 and scalps._valid(book)):
            self.pending.clear()
            self.state.clear()
            return
        key = (*window,target)
        if self.last and self.last[0] == key and at <= self.last[1]:
            self.pending.clear()
            return
        if not self.last or self.last[0] != key or at-self.last[1] > 7:
            self.pending.clear()
        self.last = key, at
        votes, reason = signals(recent,read,book)
        self.counts[reason] += 1
        self.original[read["reason"]] += 1
        with self.db:
            for lane, vote in votes.items():
                self.state[lane] = self.process(lane,window,at,book,vote)

    def process(self, lane, window, at, book, vote):
        ticker,start,end = window
        old = self.pending.pop(lane,None)
        row = self.db.execute("SELECT * FROM forward_v1 WHERE lane=? AND market=?",
                              (lane,ticker)).fetchone()
        if row:
            if row["quick"] is not None:
                return "Exit recorded · awaiting result"
            sale = scalps._sale(row,book)
            if row["requested"] is not None:
                if sale and at-row["requested"] >= 1:
                    self.db.execute("UPDATE forward_v1 SET quick=? WHERE lane=? AND market=?",
                                    (sale[3],lane,ticker))
                    return "Exit recorded · awaiting result"
                return "Exit pending"
            if (end-at <= scalps.EXIT_BEFORE_CLOSE or at-row["entered"] >= scalps.MAX_HOLD
                    or (sale and (sale[3] <= scalps.STOP or sale[3] >= scalps.TAKE))
                    or (vote and vote != row["side"])):
                self.db.execute("UPDATE forward_v1 SET requested=? WHERE lane=? AND market=?",
                                (at,lane,ticker))
                return "Exit pending"
            return "Tracking both exits"
        if not vote or not start+20 <= at < end-90:
            return "Watching"
        ask = book["yes" if vote == "UP" else "no"][0]
        if not 1500 <= ask <= 8500:
            return "Outside price range"
        if not (old and old[0]==vote and 1 <= at-old[1] <= 7 and ask <= old[2]+100):
            self.pending[lane] = (vote,at,ask)
            return "Checking second quote"
        price = ask + scalps.SLIP
        cost = fee(price)
        # Reserve each side of the comparison and the selected policy independently.
        a = self.totals[lane]
        if self.db.execute("SELECT 1 FROM forward_v1 WHERE lane=? AND hold IS NULL",(lane,)).fetchone():
            return "Prior result pending"
        if round(min(a["quick"],a["hold"],a["net"])*DOLLAR)-price-cost < -scalps.LIMIT:
            return "Trial loss limit"
        rows = self.db.execute("""SELECT quick,hold FROM forward_v1 WHERE lane=?
            AND closes<=? AND resolved<? ORDER BY closes DESC LIMIT ?""",
            (lane,start,at,HISTORY)).fetchall()
        self.db.execute("""INSERT INTO forward_v1
            (lane,market,closes,entered,side,price,entry_fee,policy,trained)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (lane,ticker,end,at,vote,price,cost,choose(rows),len(rows)))
        return "Tracking both exits"

    def report(self):
        return dict(minimum=MIN_HISTORY, lanes=self.totals, state=dict(self.state),
                    original=dict(self.original), trial=dict(self.counts))
