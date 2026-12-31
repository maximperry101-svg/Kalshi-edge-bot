"""SOL-only observational study. No order, sizing, trade, or alert interfaces.

Capture fixed minute checkpoints using the existing verified spot feed. The
research results are aggregate-only and embargoed until 24 hours after official
settlement. Minute observations aren't independent trades.
"""
import math
import statistics

DELAY = 86400
MINUTES = tuple(range(1, 15))
VERSION = "sol-minute-observer-v1"

def finite(v):
    return type(v) in (int, float) and math.isfinite(v)

class Observer:
    def __init__(self, db):
        self.db = db
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS sol_observed_round_v1(
                market TEXT PRIMARY KEY, opened REAL NOT NULL, closes REAL NOT NULL,
                target REAL NOT NULL, outcome TEXT, resolved REAL, checked REAL NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS sol_minute_v1(
                market TEXT NOT NULL, minute INTEGER NOT NULL CHECK(minute BETWEEN 0 AND 14),
                at REAL NOT NULL, spot REAL NOT NULL,
                PRIMARY KEY(market,minute))""")

    def observe(self, window, target, at, feeds, now):
        market, opened, closes = window
        if (not isinstance(market,str) or not market.startswith("KXSOL15M-") or
            not all(finite(x) for x in (opened,closes,target,at,now)) or target<=0 or
            closes-opened!=900 or not opened<=at<closes or not 0<=now-at<=3 or
            len(feeds)<3 or not all(finite(x) and x>0 for x in feeds.values())):
            return
        minute = int((at-opened)//60)
        if at-opened-minute*60>10:
            return
        spot=statistics.median(feeds.values())
        if max(feeds.values())-min(feeds.values())>spot*.001:
            return
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO sol_observed_round_v1(market,opened,closes,target) VALUES(?,?,?,?)",
                            (market,opened,closes,target))
            saved=self.db.execute("SELECT opened,closes,target,outcome FROM sol_observed_round_v1 WHERE market=?",(market,)).fetchone()
            if tuple(saved[:3])!=(opened,closes,target) or saved[3] is not None:
                return
            self.db.execute("INSERT OR IGNORE INTO sol_minute_v1 VALUES(?,?,?,?)",(market,minute,at,spot))

    def settle(self, feed, now):
        # One due lookup per cycle at most, with older delayed results rotated.
        due=self.db.execute("""SELECT market FROM sol_observed_round_v1
            WHERE outcome IS NULL AND closes<=? ORDER BY checked,closes LIMIT 1""",(now,)).fetchone()
        if not due:
            return
        with self.db:
            self.db.execute("UPDATE sol_observed_round_v1 SET checked=? WHERE market=?",(now,due[0]))
        try:
            result=feed.final(due[0])
        except Exception:
            return
        if result not in ("yes","no"):
            return
        with self.db:
            self.db.execute("""UPDATE sol_observed_round_v1 SET outcome=?,resolved=?
                WHERE market=? AND outcome IS NULL""",("UP" if result=="yes" else "DOWN",now,due[0]))

    def report(self, now):
        cutoff=now-DELAY
        rounds=self.db.execute("""SELECT COUNT(*), MAX(resolved) FROM sol_observed_round_v1
            WHERE outcome IN ('UP','DOWN') AND resolved<=? AND closes<=?""",(cutoff,cutoff)).fetchone()
        rows=self.db.execute("""SELECT p.minute,p.spot,r.target,r.outcome,o.spot
            FROM sol_minute_v1 p JOIN sol_observed_round_v1 r ON p.market=r.market
            LEFT JOIN sol_minute_v1 o ON o.market=p.market AND o.minute=0
            WHERE p.minute>0 AND r.outcome IN ('UP','DOWN') AND resolved<=? AND closes<=?""",(cutoff,cutoff))
        minutes={str(m):dict(observed=0, above=0, below=0, equal=0, line_matches=0,
                            moved=0, movement_matches=0, flat=0) for m in MINUTES}
        for minute,spot,target,outcome,opened_spot in rows:
            a=minutes[str(minute)]
            a["observed"]+=1
            relation="above" if spot>target else "below" if spot<target else "equal"
            a[relation]+=1
            a["line_matches"]+=int((relation=="above" and outcome=="UP") or (relation=="below" and outcome=="DOWN"))
            if opened_spot is not None:
                if spot==opened_spot:
                    a["flat"]+=1
                else:
                    a["moved"]+=1
                    a["movement_matches"]+=int((spot>opened_spot)==(outcome=="UP"))
        # Matched subset so five/ten-minute comparison isn't a sampling artifact.
        paired=self.db.execute("""SELECT p.spot,q.spot,r.target,r.outcome
            FROM sol_observed_round_v1 r
            JOIN sol_minute_v1 p ON p.market=r.market AND p.minute=5
            JOIN sol_minute_v1 q ON q.market=r.market AND q.minute=10
            WHERE r.outcome IN ('UP','DOWN') AND r.resolved<=? AND r.closes<=?
                AND p.spot!=r.target AND q.spot!=r.target""",(cutoff,cutoff))
        n=five=ten=0
        for p,q,target,outcome in paired:
            n+=1
            five+=int((p>target)==(outcome=="UP"))
            ten+=int((q>target)==(outcome=="UP"))
        return dict(version=VERSION,settled_rounds=rounds[0],latest_settlement=rounds[1],
                    minutes=minutes,paired=dict(rounds=n,five_matches=five,ten_matches=ten))
