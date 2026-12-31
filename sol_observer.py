"""SOL-only observational study and isolated virtual checkpoint experiment.
No account, real order, or alert interfaces.

Capture fixed minute checkpoints using the existing verified spot feed. The
research results are aggregate-only and embargoed until 24 hours after official
settlement. Minute observations aren't independent trades.
"""
import math
import statistics

import opening
import scalps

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
            db.execute("""CREATE TABLE IF NOT EXISTS sol_checkpoint_paper_v1(
                market TEXT NOT NULL, minute INTEGER NOT NULL CHECK(minute IN (5,10)),
                entered REAL NOT NULL, side TEXT NOT NULL CHECK(side IN ('UP','DOWN')),
                ask INTEGER NOT NULL, fill INTEGER NOT NULL, cost INTEGER NOT NULL,
                PRIMARY KEY(market,minute), CHECK(ask>0 AND fill>ask AND cost>=fill AND cost<10000))""")
            db.execute("""CREATE TABLE IF NOT EXISTS sol_scalp_v1(
                market TEXT NOT NULL, minute INTEGER NOT NULL CHECK(minute IN (5,10)),
                entered REAL NOT NULL, exited REAL, exit_fill INTEGER, exit_fee INTEGER, pnl INTEGER,
                PRIMARY KEY(market,minute),
                CHECK((exited IS NULL AND exit_fill IS NULL AND exit_fee IS NULL AND pnl IS NULL) OR
                      (exited>=entered+60 AND exited<=entered+75 AND exit_fill>0 AND exit_fee>=0 AND pnl IS NOT NULL)))""")
            db.execute("""CREATE TABLE IF NOT EXISTS sol_scalp_adaptive_v1(
                market TEXT NOT NULL, minute INTEGER NOT NULL, entered REAL NOT NULL,
                deadline REAL NOT NULL, peak INTEGER, last_at REAL,
                exited REAL, exit_fill INTEGER, exit_fee INTEGER, pnl INTEGER,
                PRIMARY KEY(market,minute),
                CHECK(deadline>=entered+60 AND deadline<=entered+300),
                CHECK((exited IS NULL AND exit_fill IS NULL AND exit_fee IS NULL AND pnl IS NULL) OR
                    (exited>=entered+60 AND exited<=deadline AND exit_fill>0 AND exit_fee>=0 AND pnl IS NOT NULL)))""")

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

    def paper_checkpoint(self, window, target, at, book, book_at, now):
        """Record a one-contract hypothetical fill at either pre-fixed checkpoint.
        Same immutable checkpoint observation; retry only contemporaneous valid quotes
        in its original ten-second window. No historical reconstruction.
        """
        market,opened,closes=window
        if (not isinstance(market,str) or not market.startswith("KXSOL15M-") or
            not all(finite(v) for v in (opened,closes,target,at,now)) or
            closes-opened!=900 or target<=0 or not opened<=at<closes or
            not 0<=now-at<=3):
            return False
        minute=int((at-opened)//60)
        if minute not in (5,10) or at-opened-minute*60>10:
            return False
        if self.db.execute("SELECT 1 FROM sol_checkpoint_paper_v1 WHERE market=? AND minute=?",(market,minute)).fetchone():
            return False
        def reject(reason):
            print("SOL paper checkpoint withheld:",reason,flush=True)
            return False
        if not finite(book_at) or not 0<=now-book_at<=4 or not scalps._valid(book):
            return reject("fresh two-sided quote unavailable")
        row=self.db.execute("""SELECT p.at,p.spot,r.opened,r.closes,r.target,r.outcome
            FROM sol_minute_v1 p JOIN sol_observed_round_v1 r ON r.market=p.market
            WHERE p.market=? AND p.minute=?""",(market,minute)).fetchone()
        if (not row or not opened+minute*60<=row[0]<=at or at-row[0]>10 or
            tuple(row[2:5])!=(opened,closes,target) or row[5] is not None):
            return reject("no verified checkpoint observation")
        if row[1]==target:
            return reject("equal to round line; no qualifying observation")
        if min(q[1] for q in book.values())<1 or sum(book[k][0] for k in ("yes","no"))-10000>200:
            return reject("quote spread or depth failed quality checks")
        side="UP" if row[1]>target else "DOWN"
        ask=book["yes" if side=="UP" else "no"][0]
        fill=ask+scalps.SLIP
        cost=fill+opening.fee(fill) if fill<10000 else 10000
        if cost>=10000:
            return reject("invalid modeled cost")
        with self.db:
            result=self.db.execute("INSERT OR IGNORE INTO sol_checkpoint_paper_v1 VALUES(?,?,?,?,?,?,?)",
                                   (market,minute,at,side,ask,fill,cost))
            if result.rowcount==1:
                self.db.execute("INSERT INTO sol_scalp_v1(market,minute,entered) VALUES(?,?,?)",(market,minute,at))
                self.db.execute("INSERT INTO sol_scalp_adaptive_v1(market,minute,entered,deadline) VALUES(?,?,?,?)",
                                (market,minute,at,min(at+300,closes-5)))
        return result.rowcount==1

    def scalp_step(self, window, target, at, book, book_at, now):
        """Fixed 60-second virtual hold; never reconstruct a missing exit quote."""
        market,opened,closes=window
        if (not isinstance(market,str) or not market.startswith("KXSOL15M-") or
            not all(finite(v) for v in (opened,closes,target,at,book_at,now)) or
            closes-opened!=900 or target<=0 or not opened<=at<closes or
            not 0<=now-at<=3 or not 0<=now-book_at<=4 or not scalps._valid(book)):
            return 0
        if min(q[1] for q in book.values())<1 or sum(book[k][0] for k in ("yes","no"))-10000>200:
            return 0
        rows=self.db.execute("""SELECT s.minute,p.side,p.fill,p.cost FROM sol_scalp_v1 s
            JOIN sol_checkpoint_paper_v1 p ON p.market=s.market AND p.minute=s.minute
            JOIN sol_observed_round_v1 r ON r.market=s.market
            WHERE s.market=? AND r.opened=? AND r.closes=? AND r.target=? AND r.outcome IS NULL
              AND s.exited IS NULL AND ? BETWEEN s.entered+60 AND s.entered+75""",
            (market,opened,closes,target,at)).fetchall()
        exited=0
        for minute,side,fill,cost in rows:
            sale=scalps._sale(dict(side=side,price=fill,entry_fee=cost-fill),book)
            if sale is None:
                continue
            _,exit_fill,exit_fee,pnl=sale
            with self.db:
                changed=self.db.execute("""UPDATE sol_scalp_v1 SET exited=?,exit_fill=?,exit_fee=?,pnl=?
                    WHERE market=? AND minute=? AND exited IS NULL""",(at,exit_fill,exit_fee,pnl,market,minute))
            exited+=changed.rowcount
        return exited

    def adaptive_step(self, window, target, at, book, book_at, now):
        """Research-only variable exit arm with a frozen drawdown rule.
        Observe net resale using only available quotes; no hindsight or missing fills.
        """
        market,opened,closes=window
        if (not isinstance(market,str) or not market.startswith("KXSOL15M-") or
            not all(finite(v) for v in (opened,closes,target,at,book_at,now)) or
            closes-opened!=900 or target<=0 or not opened<=at<closes or
            not 0<=now-at<=3 or not 0<=now-book_at<=4 or not scalps._valid(book)):
            return 0
        if min(q[1] for q in book.values())<1 or sum(book[k][0] for k in ("yes","no"))-10000>200:
            return 0
        rows=self.db.execute("""SELECT s.minute,p.side,p.fill,p.cost,s.entered,s.deadline,s.peak,s.last_at
            FROM sol_scalp_adaptive_v1 s JOIN sol_checkpoint_paper_v1 p ON p.market=s.market AND p.minute=s.minute
            JOIN sol_observed_round_v1 r ON r.market=s.market
            WHERE s.market=? AND r.opened=? AND r.closes=? AND r.target=? AND r.outcome IS NULL
              AND s.exited IS NULL AND ?>s.entered AND ?<=s.deadline""",
            (market,opened,closes,target,at,at)).fetchall()
        exits=0
        for minute,side,fill,cost,entered,deadline,old_peak,last in rows:
            if last is not None and at<=last:
                continue
            sale=scalps._sale(dict(side=side,price=fill,entry_fee=cost-fill),book)
            if sale is None:
                continue
            _,exit_fill,exit_fee,pnl=sale
            peak=max(old_peak,pnl) if old_peak is not None else pnl
            # Wait at least a minute. Trail a positive observed peak with a
            # fixed 2-cent retreat, or exit in the final 10s of the hold.
            finish=at>=entered+60 and ((peak>0 and peak-pnl>=200) or at>=deadline-10)
            with self.db:
                if finish:
                    changed=self.db.execute("""UPDATE sol_scalp_adaptive_v1 SET peak=?,last_at=?,exited=?,exit_fill=?,exit_fee=?,pnl=?
                        WHERE market=? AND minute=? AND exited IS NULL""",(peak,at,at,exit_fill,exit_fee,pnl,market,minute))
                    exits+=changed.rowcount
                else:
                    self.db.execute("UPDATE sol_scalp_adaptive_v1 SET peak=?,last_at=? WHERE market=? AND minute=? AND exited IS NULL",(peak,at,market,minute))
        return exits

    def progress(self, window, target, at, now):
        """Current-round collection status and recorded virtual fills, no forecast."""
        market, opened, closes=window
        if (not isinstance(market,str) or not market.startswith("KXSOL15M-") or
            not all(finite(x) for x in (opened,closes,target,at,now)) or
            closes-opened!=900 or target<=0 or not opened<=at<closes or not 0<=now-at<=3):
            return None
        row=self.db.execute("SELECT opened,closes,target,outcome FROM sol_observed_round_v1 WHERE market=?",(market,)).fetchone()
        if row is not None and (tuple(row[:3])!=(opened,closes,target) or row[3] is not None):
            return None
        points=self.db.execute("""SELECT minute,at FROM sol_minute_v1
            WHERE market=? AND at<=? ORDER BY minute""",(market,at)).fetchall()
        slots=[p[0] for p in points]
        entries=self.db.execute("SELECT minute,entered FROM sol_checkpoint_paper_v1 WHERE market=? AND entered<=? ORDER BY minute",(market,at)).fetchall()
        scalp=self.db.execute("""SELECT s.minute,s.entered,s.exited,p.side,p.fill,p.cost,s.exit_fill
            FROM sol_scalp_v1 s JOIN sol_checkpoint_paper_v1 p ON p.market=s.market AND p.minute=s.minute
            WHERE s.market=? AND s.entered<=? ORDER BY s.minute""",(market,at)).fetchall()
        adaptive=self.db.execute("""SELECT s.minute,s.entered,s.exited,s.deadline,p.side,p.fill,p.cost,s.exit_fill
            FROM sol_scalp_adaptive_v1 s JOIN sol_checkpoint_paper_v1 p ON p.market=s.market AND p.minute=s.minute
            WHERE s.market=? AND s.entered<=? ORDER BY s.minute""",(market,at)).fetchall()
        def record(m,t,x,side,fill,cost,exit_fill,deadline):
            row=dict(minute=m,entered=t,exited=x)
            if x is not None and x<=at and exit_fill is not None:
                row["receipt"]=dict(side=side,fill=fill/10000,cost=cost/10000,exit_fill=exit_fill/10000)
            elif x is None and at<=deadline:
                row["receipt"]=dict(side=side,fill=fill/10000,cost=cost/10000)
            return row
        return dict(market=market,closes=closes,at=at,slots=slots,last_at=points[-1][1] if points else None,
                    virtual_entries=[dict(minute=m,entered=t) for m,t in entries],
                    scalp_entries=[record(m,t,x,side,fill,cost,exit_fill,t+75) for m,t,x,side,fill,cost,exit_fill in scalp],
                    adaptive_entries=[dict(record(m,t,x,side,fill,cost,exit_fill,d),deadline=d) for m,t,x,d,side,fill,cost,exit_fill in adaptive])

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
        # Compare checkpoints on the same markets, not on different missing-data subsets.
        # Each row is an officially resolved round at least one day old.
        paired=self.db.execute("""SELECT p.spot,q.spot,r.target,r.outcome,r.opened,o.spot
            FROM sol_observed_round_v1 r
            JOIN sol_minute_v1 p ON p.market=r.market AND p.minute=5
            JOIN sol_minute_v1 q ON q.market=r.market AND q.minute=10
            LEFT JOIN sol_minute_v1 o ON o.market=r.market AND o.minute=0
            WHERE r.outcome IN ('UP','DOWN') AND r.resolved<=? AND r.closes<=?
                AND p.spot!=r.target AND q.spot!=r.target""",(cutoff,cutoff))
        n=five=ten=both=five_only=ten_only=neither=up=0
        movement_n=movement_five=movement_ten=0
        daily={}
        for p,q,target,outcome,opened,opening_spot in paired:
            n+=1
            is_up=outcome=="UP"
            up+=int(is_up)
            p_hit=(p>target)==is_up
            q_hit=(q>target)==is_up
            five+=int(p_hit)
            ten+=int(q_hit)
            both+=int(p_hit and q_hit)
            five_only+=int(p_hit and not q_hit)
            ten_only+=int(not p_hit and q_hit)
            neither+=int(not p_hit and not q_hit)
            if opening_spot is not None and p!=opening_spot and q!=opening_spot:
                movement_n+=1
                movement_five+=int((p>opening_spot)==is_up)
                movement_ten+=int((q>opening_spot)==is_up)
            # Group by UTC day of the market opening. Publish only sufficiently
            # populated daily aggregates and never an individual record.
            day=int(opened//86400)
            d=daily.setdefault(day,dict(rounds=0,five_matches=0,ten_matches=0))
            d["rounds"]+=1
            d["five_matches"]+=int(p_hit)
            d["ten_matches"]+=int(q_hit)
        days=[dict(day=k,**v) for k,v in sorted(daily.items(),reverse=True) if v["rounds"]>=10][:7]
        validation=dict(both=both,five_only=five_only,ten_only=ten_only,neither=neither,
                        majority=max(up,n-up),movement_rounds=movement_n,
                        movement_five=movement_five,movement_ten=movement_ten,days=days)
        return dict(version=VERSION,settled_rounds=rounds[0],latest_settlement=rounds[1],
                    minutes=minutes,paired=dict(rounds=n,five_matches=five,ten_matches=ten),
                    validation=validation, paper=self.paper_report(cutoff), scalp=self.scalp_report(cutoff),
                    scalp_history=self.scalp_history(now), adaptive=self.adaptive_report(cutoff),
                    adaptive_history=self.scalp_history(now,adaptive=True))

    def paper_report(self, cutoff):
        """Aggregate-only results from the independent ledger, after delay."""
        stats={str(k):dict(closed=0,wins=0,net=0) for k in (5,10)}
        rows=self.db.execute("""SELECT p.minute,COUNT(*),SUM(p.side=r.outcome),
            SUM((p.side=r.outcome)*10000-p.cost)
            FROM sol_checkpoint_paper_v1 p JOIN sol_observed_round_v1 r ON r.market=p.market
            WHERE r.outcome IN ('UP','DOWN') AND r.resolved<=? AND r.closes<=?
            GROUP BY p.minute""",(cutoff,cutoff))
        for minute,n,w,net in rows:
            stats[str(minute)]=dict(closed=n,wins=w,net=net/10000)
        return stats

    def scalp_report(self, cutoff):
        """Only completed historical aggregates; missing exits are not zero P&L."""
        out=dict(eligible=0,closed=0,wins=0,losses=0,flat=0,missing=0,net=0)
        row=self.db.execute("""SELECT COUNT(*),COUNT(s.exited),
            COALESCE(SUM(s.pnl>0),0),COALESCE(SUM(s.pnl<0),0),
            COALESCE(SUM(s.pnl=0),0),COALESCE(SUM(s.pnl),0)
            FROM sol_scalp_v1 s JOIN sol_observed_round_v1 r ON r.market=s.market
            WHERE r.outcome IN ('UP','DOWN') AND r.resolved<=? AND r.closes<=?""",(cutoff,cutoff)).fetchone()
        out.update(zip(("eligible","closed","wins","losses","flat","net"),row))
        out["missing"]=out["eligible"]-out["closed"]
        out["net"]/=10000
        return out

    def adaptive_report(self, cutoff):
        row=self.db.execute("""SELECT COUNT(*),COUNT(s.exited),COALESCE(SUM(s.pnl>0),0),
            COALESCE(SUM(s.pnl),0) FROM sol_scalp_adaptive_v1 s JOIN sol_observed_round_v1 r ON r.market=s.market
            WHERE r.outcome IN ('UP','DOWN') AND r.resolved<=? AND r.closes<=?""",(cutoff,cutoff)).fetchone()
        paired=self.db.execute("""SELECT COUNT(*),COALESCE(SUM(s.pnl),0),COALESCE(SUM(f.pnl),0)
            FROM sol_scalp_adaptive_v1 s JOIN sol_scalp_v1 f ON f.market=s.market AND f.minute=s.minute
            JOIN sol_observed_round_v1 r ON r.market=s.market
            WHERE s.exited IS NOT NULL AND f.exited IS NOT NULL AND r.outcome IN ('UP','DOWN')
              AND r.resolved<=? AND r.closes<=?""",(cutoff,cutoff)).fetchone()
        return dict(eligible=row[0],closed=row[1],wins=row[2],net=row[3]/10000,
                    paired=paired[0],adaptive_net=paired[1]/10000,fixed_net=paired[2]/10000)

    def scalp_history(self, now, adaptive=False):
        """Recorded virtual fills immediately; evaluated outcome only after official finalization."""
        result=[]
        table="sol_scalp_adaptive_v1" if adaptive else "sol_scalp_v1"
        rows=self.db.execute(f"""SELECT s.minute,s.entered,s.exited,s.exit_fill,s.pnl,p.side,p.fill,p.cost,
            r.closes,r.resolved,r.outcome FROM {table} s
            JOIN sol_checkpoint_paper_v1 p ON p.market=s.market AND p.minute=s.minute
            JOIN sol_observed_round_v1 r ON r.market=s.market
            WHERE s.exited IS NOT NULL AND s.exited<=?
            ORDER BY s.exited DESC LIMIT 10""",(now,))
        for minute,entered,exited,exit_fill,pnl,side,fill,cost,closes,resolved,outcome in rows:
            receipt=dict(minute=minute,entered=entered,exited=exited,
                         receipt=dict(side=side,fill=fill/10000,exit_fill=exit_fill/10000,cost=cost/10000))
            if outcome in ("UP","DOWN") and resolved is not None and exited<=closes<=resolved<=now:
                receipt["evaluated"]=dict(side=side,fill=fill/10000,exit_fill=exit_fill/10000,net=pnl/10000,
                                             cost=cost/10000,resolved=resolved,closes=closes)
            result.append(receipt)
        return result
