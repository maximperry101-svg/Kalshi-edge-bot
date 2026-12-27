"""Independent active paper rounds. V17 and V18 remain unchanged."""
import math
import statistics

import traders
from execution_adapter import EXECUTOR
from scalps import LANES, _valid, _sale

MAX = {"trend":3, "reversal":3, "consensus":2}
# All three get an exploratory first entry when a verified setup is absent.
FALLBACK = {"trend":180, "reversal":240, "consensus":330}


def direction(value, threshold=.01):
    return "UP" if value>threshold else "DOWN" if value<-threshold else None


def features(history, tick, bars):
    at, start = tick["at"], tick["opened"]
    points=[]
    for t,p,y,n in reversed(history):
        if y is None or n is None or (points and points[-1][0]-t>7):
            break
        points.append((t,p,(1+y-n)/2))
    points.reverse()
    if len(points)<12 or at-points[0][0]<30:
        return None
    p=points[-1][1]
    def prices(seconds):
        return [x for t,x,_ in points if t>=at-seconds]
    last=prices(60)
    older=prices(120)
    short=prices(30)
    # A 30s candle body and 60s bias; use completed higher-timeframe bias when available.
    local=traders.ema(last,min(5,len(last)))-statistics.mean(older)
    higher=bars["ema20"]-bars["ema50"] if bars else 0
    trend=direction(local) or direction(higher) or direction(p-tick["target"])
    sweep=direction((min(older)+max(older))/2-p) or direction(short[-1]-short[0])
    first=[x for t,x,*_ in history if start<=t<start+300]
    mid=(min(first)+max(first))/2 if first else tick["target"]
    breakout=direction(p-mid) or direction(p-tick["target"])
    return dict(trend=trend,reversal=sweep,consensus=breakout,
                candle=short[-1]-short[0],momentum=last[-1]-last[0],
                flow=points[-1][2]-min(points,key=lambda v:abs(v[0]-at+12))[2],
                mid=mid,high=max(older),low=min(older),local=local)


class ActiveRound:
    def __init__(self,db):
        self.db=db
        self.pending={}
        self.states={}
        self.equity_cache={}
        self.key=None
        self.last=None
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS active_v19(
              id INTEGER PRIMARY KEY, lane TEXT, market TEXT, closes REAL, side TEXT,
              entered REAL, ask INTEGER, price INTEGER, entry_fee INTEGER, kind TEXT,
              entry_reason TEXT, anchor REAL, peak INTEGER,
              requested REAL, exit_reason TEXT, exited REAL, exit_price INTEGER,
              exit_fee INTEGER, pnl INTEGER, hold INTEGER,
              CHECK(pnl IS NULL OR pnl=exit_price-price-entry_fee-exit_fee))""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS active_v19_open
                ON active_v19(lane,market) WHERE exited IS NULL""")
            db.execute("CREATE INDEX IF NOT EXISTS active_v19_market ON active_v19(market,lane)")
            db.execute("CREATE INDEX IF NOT EXISTS active_v19_hold ON active_v19(hold,closes)")
        print("V19 active rounds initialized",flush=True)

    def reset(self):
        self.pending.clear()
        self.states.clear()
        self.key=None
        self.last=None

    def manage(self,row,tick,book,f,vote):
        db=self.db
        at=tick["at"]
        if at<=row["entered"]:
            return "Holding"
        sale=_sale(row,book)
        if not sale:
            return "Waiting for sell liquidity"
        _,price,fee,net=sale
        if row["requested"] is not None:
            if at-row["requested"]>=1:
                db.execute("""UPDATE active_v19 SET exited=?,exit_price=?,exit_fee=?,pnl=?
                              WHERE id=? AND exited IS NULL""",(at,price,fee,net,row["id"]))
                print("V19 paper exit",row["lane"],row["market"],row["exit_reason"],net/10000,flush=True)
                return "Exited · "+row["exit_reason"]
            return "Exit pending"
        peak=max(net,row["peak"])
        if peak!=row["peak"]:
            db.execute("UPDATE active_v19 SET peak=? WHERE id=?",(peak,row["id"]))
        if not f:
            self.pending.pop(row["lane"],None)
            return "Holding · rebuilding candle history"
        sign=1 if row["side"]=="UP" else -1
        lane=row["lane"]
        # No timed exit. A reversal must be confirmed by the book and price action.
        contrary=f["candle"]*sign<0 and f["flow"]*sign<0
        if lane=="trend":
            broken=contrary and f["local"]*sign<0
        elif lane=="reversal":
            broken=contrary and (tick["btc"]-row["anchor"])*sign<-2
        else:
            broken=contrary and (tick["btc"]-row["anchor"])*sign<0 and (tick["btc"]-tick["target"])*sign<0
        elapsed=at-row["entered"]
        reason=None
        if net<=-3000:
            reason="Large adverse price move"
        elif net<=-1200 and contrary:
            reason="Loss and opposing candle"
        elif elapsed>=30 and (broken or (vote and vote!=row["side"] and contrary)):
            reason="Setup invalidated"
        elif elapsed>=30 and peak>=1200 and peak-net>=600 and net>0 and contrary:
            reason="Profit fading with reversal"
        # Compare holding with early exits after official settlement.
        check=self.pending.pop(lane,None)
        if reason:
            if check and check[0]==reason and 1<=at-check[1]<=7:
                db.execute("UPDATE active_v19 SET requested=?,exit_reason=? WHERE id=?",
                           (at,reason,row["id"]))
                return "Exit pending · "+reason
            self.pending[lane]=(reason,at)
            return "Rechecking · "+reason
        return "Holding · candle/book "+("mixed" if contrary else "supporting or neutral")

    def step(self,tick,history,read,bars,book,ready):
        at=tick["at"]
        market=tick["market"]
        if not _valid(book) or not ready or not tick["opened"]<=at<tick["closes"]:
            self.reset()
            return
        if self.key!=market or self.last is None or not 0<at-self.last<=7:
            self.reset()
        self.key,self.last=market,at
        f=features(history,tick,bars)
        votes,_=traders.decide(history,tick,read,bars,independent=True)
        db=self.db
        with db:
            for lane in LANES:
                row=db.execute("SELECT * FROM active_v19 WHERE lane=? AND market=? AND exited IS NULL",
                               (lane,market)).fetchone()
                if row:
                    self.states[lane]=self.manage(row,tick,book,f,votes[lane])
                    continue
                prior=self.pending.pop(lane,None)
                n,last=db.execute("SELECT count(*),max(exited) FROM active_v19 WHERE lane=? AND market=?",
                                  (lane,market)).fetchone()
                if n>=MAX[lane] or tick["closes"]-at<=90:
                    self.states[lane]="Round complete" if n else "Entry window closed"
                    continue
                if last and at-last<20:
                    self.states[lane]="Reassessing after exit"
                    continue
                if not f or not 0<book["yes"][0]+book["no"][0]-10000<=200:
                    self.states[lane]="Waiting for fresh candles and tight spread"
                    continue
                side=votes[lane]
                kind="setup"
                reason={"trend":"Aligned trend pullback","reversal":"Confirmed sweep and reclaim",
                        "consensus":"Opening range breakout"}[lane]
                if not side and not n and at-tick["opened"]>=FALLBACK[lane]:
                    side=f[lane]
                    kind="exploration"
                    reason={"trend":"Local trend bias","reversal":"Recent range mean-reversion bias",
                            "consensus":"Opening range directional bias"}[lane]
                if not side:
                    self.states[lane]="Evaluating new setup" if n else "Watching for first setup"
                    continue
                ask,qty=book["yes" if side=="UP" else "no"]
                if qty<1 or not 0<ask<9900:
                    self.states[lane]="No usable paper fill"
                    continue
                if not (prior and prior[:2]==(side,kind) and 1<=at-prior[2]<=7):
                    self.pending[lane]=(side,kind,at)
                    self.states[lane]="Confirming "+kind
                    continue
                price,fee=EXECUTOR.fill(ask)
                anchor=f["mid"] if lane=="consensus" else tick["btc"]
                db.execute("""INSERT INTO active_v19(lane,market,closes,side,entered,ask,price,
                    entry_fee,kind,entry_reason,anchor,peak) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (lane,market,tick["closes"],side,at,ask,price,fee,kind,reason,anchor,0))
                print("V19 paper entry",lane,market,side,kind,price/10000,flush=True)
                self.states[lane]="Holding · "+reason

    def settle(self,feed,now):
        db=self.db
        for (market,) in db.execute("""SELECT DISTINCT market FROM active_v19
                         WHERE hold IS NULL AND closes<=? ORDER BY closes LIMIT 8""",(now,)).fetchall():
            cached=db.execute("SELECT side FROM scalp_outcomes WHERE market=?",(market,)).fetchone()
            try:
                result=("yes" if cached[0]=="UP" else "no") if cached else feed.final(market)
            except Exception:
                continue
            if result not in ("yes","no"):
                continue
            side="UP" if result=="yes" else "DOWN"
            with db:
                db.execute("""UPDATE active_v19 SET hold=(side=?)*10000-price-entry_fee,
                    exited=coalesce(exited,?),exit_price=coalesce(exit_price,(side=?)*10000),
                    exit_fee=coalesce(exit_fee,0),pnl=coalesce(pnl,(side=?)*10000-price-entry_fee),
                    exit_reason=CASE WHEN exited IS NULL THEN 'Official settlement' ELSE exit_reason END
                    WHERE market=? AND closes<=? AND hold IS NULL""",(side,now,side,side,market,now))
                print("V19 round finalized",market,result,flush=True)

    def equity_curve(self,lane,closed,total):
        """Historical realized results, independent of open paper positions."""
        key=(closed,total)
        cached=self.equity_cache.get(lane)
        if cached and cached[0]==key:
            return cached[1]
        stride=max(1,math.ceil(closed/160))
        points=[[0,0.0]]
        if closed:
            for n,pnl in self.db.execute("""WITH ledger AS (
                SELECT row_number() OVER (ORDER BY exited,id) n,
                       sum(pnl) OVER (ORDER BY exited,id ROWS UNBOUNDED PRECEDING) total
                FROM active_v19 WHERE lane=? AND pnl IS NOT NULL)
                SELECT n,total FROM ledger WHERE n%?=0 OR n=? ORDER BY n""",(lane,stride,closed)):
                points.append([n,pnl/10000])
        self.equity_cache[lane]=(key,points)
        return points

    def report(self,market,book):
        db=self.db
        lanes={}
        equity={}
        for lane in LANES:
            n,w,net,avg,m,paired,hold,managed,exploration,total,losses_all,flat_all=db.execute("""SELECT count(pnl),
                coalesce(sum(pnl>0),0),coalesce(sum(pnl),0),avg(min(exited,closes)-entered),count(DISTINCT market),
                count(hold),coalesce(sum(hold),0),coalesce(sum(CASE WHEN hold IS NOT NULL THEN pnl END),0),
                coalesce(sum(kind='exploration'),0),count(*),coalesce(sum(pnl<0),0),
                coalesce(sum(pnl=0),0) FROM active_v19 WHERE lane=?""",(lane,)).fetchone()
            row=db.execute("SELECT * FROM active_v19 WHERE lane=? AND market=? ORDER BY id DESC LIMIT 1",
                           (lane,market)).fetchone()
            trade=None
            if row:
                sale=_sale(row,book) if book and row["exited"] is None else None
                trade=dict(side=row["side"],kind=row["kind"],price=row["price"]/10000,
                           entered=row["entered"],exited=row["exited"],
                           mark=sale[3]/10000 if sale else None,
                           pnl=row["pnl"]/10000 if row["pnl"] is not None else None,
                           reason=row["exit_reason"] or row["entry_reason"])
            count,closed,wins,losses,flat,net_now,open_now=db.execute("""SELECT count(*),count(pnl),
                coalesce(sum(pnl>0),0),coalesce(sum(pnl<0),0),coalesce(sum(pnl=0),0),
                coalesce(sum(pnl),0),coalesce(sum(exited IS NULL),0)
                FROM active_v19 WHERE lane=? AND market=?""",(lane,market)).fetchone()
            equity[lane]=self.equity_curve(lane,n,net)
            lanes[lane]=dict(closed=n,wins=w,losses=losses_all,flat=flat_all,total=total,open=total-n,net=net/10000,avg_seconds=avg,markets=m,paired=paired,
                             hold=hold/10000,managed=managed/10000,exploration=exploration,
                             state=self.states.get(lane,"Checking fresh prices"),trade=trade,round_entries=count,
                             window=dict(entries=count,closed=closed,wins=wins,losses=losses,
                                         flat=flat,net=net_now/10000,open=open_now))
        # Bounded view of the recorded ledger. No model votes or recommendations.
        recent=[]
        for r in db.execute("""SELECT id,lane,market,entered,price,kind,exited,exit_price,pnl,side,exit_reason
                FROM active_v19 ORDER BY id DESC LIMIT 90"""):
            closed=r["pnl"] is not None and r["exited"] is not None
            recent.append(dict(id=r["id"],lane=r["lane"],market=r["market"],entered=r["entered"],
                               price=r["price"]/10000,kind=r["kind"],exited=r["exited"],
                               exit_price=r["exit_price"]/10000 if closed else None,
                               pnl=r["pnl"]/10000 if closed else None,
                               side=r["side"] if closed else None,reason=r["exit_reason"] if closed else None))
        return dict(lanes=lanes,market=market,recent=recent,equity=equity)
