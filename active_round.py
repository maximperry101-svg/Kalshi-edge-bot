"""Independent active paper rounds. V17 and V18 remain unchanged."""
import math
import hashlib
import statistics

import traders
import entry_learning
import paper_sizing
import position_lab
import research_team
from execution_adapter import EXECUTOR
from scalps import LANES, _valid, _sale

MAX = {"trend":3, "reversal":3, "consensus":2}
# Exploratory first entries remain a separate research sample.
FALLBACK = {"trend":180, "reversal":240, "consensus":330}
VERSION = "V21"
# Use chronological, distinct market groups rather than treating multiple correlated
# tickets in the same 15-minute window as independent observations.
MIN_MARKETS = 45
MARGIN = 200  # two cents, in 1/10000 dollar units


def comparison(rows):
    """Per-market averages of paired net results (only official settlements).
    The latest third is a temporal check, not a guarantee of future performance.
    """
    rows = list(rows)
    n = len(rows)
    split = n*2//3
    def means(group):
        return [round(statistics.mean(r[i] for r in group)/10000, 5) for i in (0,1)] if group else [None,None]
    train,check=means(rows[:split]),means(rows[split:])
    enough=n>=MIN_MARKETS and split>=30 and n-split>=15
    prefer_hold=enough and all(h>0 and h-m>=MARGIN/10000 for m,h in (train,check))
    negative=enough and all(m<=-MARGIN/10000 and h<=-MARGIN/10000 for m,h in (train,check))
    return dict(markets=n,train_markets=split,check_markets=n-split,
                train_managed=train[0],train_hold=train[1],
                check_managed=check[0],check_hold=check[1],
                prefer_hold=prefer_hold,suppress_exploration=negative)


def price_band(price):
    return 0 if price<3300 else 1 if price<6700 else 2


def stake_evidence(returns):
    """Paper position-size tiers, estimated on market-grouped historical returns.
    Reject unsupported uplift, do not chase losses or use a raw signal probability.
    """
    n=len(returns)
    cut=n*2//3
    train,check=returns[:cut],returns[cut:]
    def summary(values):
        if len(values)<2:
            return None,None
        avg=statistics.mean(values)
        # A conservative heuristic, not a formal independent-sample confidence interval.
        lower=avg-2*statistics.stdev(values)/math.sqrt(len(values))
        return avg,lower
    a,al=summary(train)
    b,bl=summary(check)
    size=1
    if n>=45 and a>=.05 and b>=.05 and al>0 and bl>0:
        size=2
        if n>=90 and a>=.10 and b>=.10 and al>=.02 and bl>=.02:
            size=5
    return dict(stake=size,markets=n,train_return=a,check_return=b)

def audit_market(market,lane,purpose):
    # Stable across restarts, independent between the entry and exit experiments.
    return int.from_bytes(hashlib.sha256(f"{market}|{lane}|{purpose}".encode()).digest()[:4],"big")%5==0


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
    def __init__(self,db,version=VERSION):
        self.db=db
        self.version=version
        self.entry_evidence={}
        self.replay={}
        self.pending={}
        self.states={}
        self.equity_cache={}
        self.learning={}
        self.sizing={}
        self.learning_market=None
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
            columns={r[1] for r in db.execute("PRAGMA table_info(active_v19)")}
            for name,default in (("policy_version","V19"),("exit_policy","managed"),("entry_policy","legacy")):
                if name not in columns:
                    db.execute(f"ALTER TABLE active_v19 ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'")
            if "paper_stake" not in columns:
                db.execute("ALTER TABLE active_v19 ADD COLUMN paper_stake INTEGER")
            if "size_reason" not in columns:
                db.execute("ALTER TABLE active_v19 ADD COLUMN size_reason TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS active_v19_policy ON active_v19(lane,exit_policy,closes)")
            entry_learning.setup(db)
            paper_sizing.setup(db)
        self.brain=research_team.ResearchTeam(db)
        self.position_lab=position_lab.PositionLab(db)
        print(self.version+" adaptive paper rounds initialized",flush=True)

    def reset(self):
        self.position_lab.reset()
        self.pending.clear()
        self.states.clear()
        self.key=None
        self.last=None

    def learn(self,market,opened):
        if self.learning_market==market:
            return
        if self.version=="V21":
            self.entry_evidence={lane:entry_learning.historical(self.db,lane,opened) for lane in LANES}
            self.replay={lane:entry_learning.replay(self.db,lane,opened) for lane in LANES}
            self.learning_market=market
            return
        # Only paired, historically managed entries may train the exit comparison.
        # Hold-only trades have no observed managed counterfactual, so exclude them.
        for lane in LANES:
            groups={}
            for label,condition in (("exit",""),("exploration"," AND kind='exploration'")):
                rows=self.db.execute("""SELECT avg(pnl),avg(hold) FROM active_v19
                    WHERE lane=? AND closes<=? AND hold IS NOT NULL AND pnl IS NOT NULL
                    AND exit_policy='managed' """+condition+"""
                    GROUP BY market ORDER BY max(closes) DESC,market DESC LIMIT 120""",(lane,opened)).fetchall()
                groups[label]=comparison(reversed(rows))
            groups["exit_policy"]="hold" if groups["exit"]["prefer_hold"] and not audit_market(market,lane,"exit") else "managed"
            groups["exploration_allowed"]=not groups["exploration"]["suppress_exploration"] or audit_market(market,lane,"entry")
            self.learning[lane]=groups
            # Match lane, signal type, price band and intended exit policy.
            # Existing proportional net returns let us compare equal cash at risk.
            buckets={}
            rows=self.db.execute("""SELECT kind, CASE WHEN price<3300 THEN 0
                WHEN price<6700 THEN 1 ELSE 2 END band,
                avg(pnl*1.0/(price+entry_fee)),avg(hold*1.0/(price+entry_fee))
                FROM active_v19 WHERE lane=? AND closes<=? AND hold IS NOT NULL
                AND pnl IS NOT NULL AND exit_policy='managed' AND price+entry_fee>0
                GROUP BY kind,band,market ORDER BY max(closes),market""",(lane,opened))
            for kind,band,managed,hold in rows:
                for policy,value in (("managed",managed),("hold",hold)):
                    if value is not None:
                        buckets.setdefault((kind,band,policy),[]).append(value)
            self.sizing[lane]={k:stake_evidence(v[-120:]) for k,v in buckets.items()}
        self.learning_market=market
        print("V20 learning",market,{k:(v["exit_policy"],v["exploration_allowed"],v["exit"]["markets"]) for k,v in self.learning.items()},flush=True)

    def manage(self,row,tick,book,f,vote):
        db=self.db
        at=tick["at"]
        if at<=row["entered"]:
            return "Holding"
        if row["exit_policy"]=="hold":
            return "Holding to official settlement · learned paper comparison"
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
        self.learn(market,tick["opened"])
        f=features(history,tick,bars)
        votes,_=traders.decide(history,tick,read,bars,independent=True)
        db=self.db
        with db:
            live_context=None
            if self.version=="V21":
                try:
                    live_context=position_lab.context(tick,history,book)
                    self.position_call(self.position_lab.step,tick,history,book,f,votes,live_context)
                except Exception as exc:
                    self.position_lab.reset()
                    print("Position research paused",type(exc).__name__,flush=True)
            if self.version=="V21" and f and read.get("ready") and tick["opened"]+300<=at<tick["opened"]+312:
                self.research_capture(tick,history,"forecast")
            for lane in LANES:
                row=db.execute("SELECT * FROM active_v19 WHERE lane=? AND market=? AND exited IS NULL",
                               (lane,market)).fetchone()
                if row:
                    self.states[lane]=self.manage(row,tick,book,f,votes[lane])
                    continue
                prior=self.pending.pop(lane,None)
                n,last=db.execute("SELECT count(*),max(exited) FROM active_v19 WHERE lane=? AND market=?",
                                  (lane,market)).fetchone()
                if n>=(1 if self.version=="V21" else MAX[lane]) or tick["closes"]-at<=90:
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
                if self.version!="V21" and kind=="exploration" and not self.learning[lane]["exploration_allowed"]:
                    self.states[lane]="Exploration skipped · historically negative net results"
                    continue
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
                if self.version=="V21":
                    # Observations are separate from the scored paper trade ledger.
                    # One candidate per lane/market/kind; no repeated attempts to shop for a passing signal.
                    observed=db.execute("SELECT decision FROM active_v21_observations WHERE lane=? AND market=? AND kind=?",(lane,market,kind)).fetchone()
                    if observed:
                        self.states[lane]="Research only · "+observed[0]
                        continue
                    if self.brain and kind=="setup":
                        self.research_capture(tick,history,lane,side,price+fee)
                    stats=self.entry_evidence[lane].get((kind,entry_learning.band(price)),entry_learning.evidence([]))
                    decision=("research only" if kind!="setup" else
                              "qualified" if entry_learning.approve(stats,price+fee) else
                              "insufficient evidence" if stats["markets"]<entry_learning.MIN_MARKETS else "no validated edge")
                    cur=db.execute("""INSERT OR IGNORE INTO active_v21_observations
                        (lane,market,kind,closes,entered,side,price,entry_fee,decision,evidence_markets)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (lane,market,kind,tick["closes"],at,side,price,fee,decision,stats["markets"]))
                    if cur.rowcount:
                        db.execute("SAVEPOINT sizing_capture")
                        try:
                            paper_sizing.capture(db,tick,lane,kind,side,price,fee)
                        except Exception as exc:
                            db.execute("ROLLBACK TO sizing_capture")
                            print("Sizing study capture paused",type(exc).__name__,flush=True)
                        finally:
                            db.execute("RELEASE sizing_capture")
                    if cur.rowcount and live_context is not None:
                        self.position_call(self.position_lab.capture,tick,history,book,f,lane,kind,side,price+fee,live_context)
                    if not cur.rowcount or decision!="qualified":
                        self.states[lane]="Research only · "+decision if decision!="research only" else "Research only · exploratory signal"
                        continue
                    anchor=f["mid"] if lane=="consensus" else tick["btc"]
                    db.execute("""INSERT INTO active_v19(lane,market,closes,side,entered,ask,price,
                        entry_fee,kind,entry_reason,anchor,peak,policy_version,exit_policy,entry_policy,paper_stake,size_reason)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (lane,market,tick["closes"],side,at,ask,price,fee,kind,reason,anchor,0,
                         self.version,"hold","validated",1,"Baseline paper stake · no scaling during validation"))
                    print("V21 qualified paper entry",lane,market,side,price/10000,stats["markets"],flush=True)
                    self.states[lane]="Holding to official settlement · validated historical screen"
                    continue
                exit_policy=self.learning[lane]["exit_policy"]
                entry_policy=("audit" if kind=="exploration" and self.learning[lane]["exploration"]["suppress_exploration"] else "standard")
                # Assign a fixed dollar budget at entry. The actual existing
                # one-contract fill/settlement and training ledger stay unchanged.
                evidence=self.sizing[lane].get((kind,price_band(price),exit_policy),{})
                stake=evidence.get("stake",1) if kind=="setup" else 1
                n=evidence.get("markets",0)
                size_reason=(f"{n} matching settled markets; validated net returns support larger paper stake"
                             if stake>1 else f"{n} matching settled markets; baseline paper stake")
                if kind=="exploration":
                    size_reason="Exploratory signal; baseline paper stake"
                anchor=f["mid"] if lane=="consensus" else tick["btc"]
                db.execute("""INSERT INTO active_v19(lane,market,closes,side,entered,ask,price,
                    entry_fee,kind,entry_reason,anchor,peak,policy_version,exit_policy,entry_policy,paper_stake,size_reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (lane,market,tick["closes"],side,at,ask,price,fee,kind,reason,anchor,0,self.version,exit_policy,entry_policy,stake,size_reason))
                print("V20 paper entry",lane,market,side,kind,price/10000,exit_policy,entry_policy,"stake",stake,flush=True)
                self.states[lane]="Holding to official settlement · "+reason if exit_policy=="hold" else "Holding · "+reason

    def position_call(self,fn,*args):
        self.db.execute("SAVEPOINT position_research")
        try:
            fn(*args)
        except Exception as exc:
            self.db.execute("ROLLBACK TO position_research")
            self.position_lab.reset()
            print("Position research paused",type(exc).__name__,flush=True)
        finally:
            self.db.execute("RELEASE position_research")

    def research_capture(self,*args):
        self.db.execute("SAVEPOINT v22_capture")
        try:
            self.brain.capture(*args)
        except Exception as exc:
            self.db.execute("ROLLBACK TO v22_capture")
            print("V22 research capture paused",type(exc).__name__,flush=True)
        finally:
            self.db.execute("RELEASE v22_capture")

    def settle(self,feed,now):
        db=self.db
        for (market,) in db.execute("""SELECT market FROM (
                         SELECT market,closes FROM active_v19 WHERE hold IS NULL AND closes<=?
                         UNION ALL SELECT market,closes FROM active_v21_observations
                         WHERE resolved IS NULL AND closes<=?
                         UNION ALL SELECT market,closes FROM research_v22
                         WHERE outcome IS NULL AND closes<=?)
                         GROUP BY market ORDER BY min(closes) LIMIT 8""",(now,now,now)).fetchall():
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
                db.execute("""UPDATE active_v21_observations SET resolved=?,pnl=(side=?)*10000-price-entry_fee
                    WHERE market=? AND closes<=? AND resolved IS NULL""",(now,side,market,now))
                self.brain.resolve(market,side,now)
                print("V19/V21 round finalized",market,result,flush=True)

    def equity_curve(self,lane,closed,total,version=None):
        """Historical realized results, independent of open paper positions."""
        key=(closed,total)
        cache_key=(lane,version)
        cached=self.equity_cache.get(cache_key)
        if cached and cached[0]==key:
            return cached[1]
        stride=max(1,math.ceil(closed/160))
        points=[[0,0.0]]
        if closed:
            for n,pnl in self.db.execute("""WITH ledger AS (
                SELECT row_number() OVER (ORDER BY exited,id) n,
                       sum(pnl) OVER (ORDER BY exited,id ROWS UNBOUNDED PRECEDING) total
                FROM active_v19 WHERE lane=? AND pnl IS NOT NULL AND (? IS NULL OR policy_version=?))
                SELECT n,total FROM ledger WHERE n%?=0 OR n=? ORDER BY n""",(lane,version,version,stride,closed)):
                points.append([n,pnl/10000])
        self.equity_cache[cache_key]=(key,points)
        return points

    def report(self,market,book):
        db=self.db
        lanes={}
        equity={}
        version_equity={}
        research_equity={}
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
                           quantity=1,entry_fee=row["entry_fee"]/10000,paper_stake=row["paper_stake"],size_reason=row["size_reason"],
                           exit_price=row["exit_price"]/10000 if row["exit_price"] is not None else None,
                           exit_fee=row["exit_fee"]/10000 if row["exit_fee"] is not None else None,
                           entered=row["entered"],exited=row["exited"],
                           mark=sale[3]/10000 if sale else None,
                           pnl=row["pnl"]/10000 if row["pnl"] is not None else None,
                           reason=row["exit_reason"] or row["entry_reason"],exit_policy=row["exit_policy"],policy_version=row["policy_version"])
            count,closed,wins,losses,flat,net_now,open_now=db.execute("""SELECT count(*),count(pnl),
                coalesce(sum(pnl>0),0),coalesce(sum(pnl<0),0),coalesce(sum(pnl=0),0),
                coalesce(sum(pnl),0),coalesce(sum(exited IS NULL),0)
                FROM active_v19 WHERE lane=? AND market=?""",(lane,market)).fetchone()
            new_closed,new_wins,new_net,new_hold,new_managed,new_losses,new_flat=db.execute("""SELECT count(pnl),
                coalesce(sum(pnl>0),0),coalesce(sum(pnl),0),coalesce(sum(exit_policy='hold'),0),
                coalesce(sum(exit_policy='managed'),0),coalesce(sum(pnl<0),0),coalesce(sum(pnl=0),0) FROM active_v19 WHERE lane=? AND policy_version=?""",
                (lane,self.version)).fetchone()
            sized_closed,sized_net,sized_spent,sized_one,sized_two,sized_five=db.execute("""SELECT
                count(pnl),coalesce(sum(CASE WHEN pnl IS NOT NULL THEN paper_stake*1.0*pnl/(price+entry_fee) END),0),
                coalesce(sum(CASE WHEN pnl IS NOT NULL THEN paper_stake END),0),
                coalesce(sum(paper_stake=1),0),coalesce(sum(paper_stake=2),0),coalesce(sum(paper_stake=5),0)
                FROM active_v19 WHERE lane=? AND paper_stake IS NOT NULL AND price+entry_fee>0""",(lane,)).fetchone()
            research=entry_learning.stats(db,lane)
            research_equity[lane]=entry_learning.curve(db,lane,research["practice"]["settled"])
            observation=db.execute("""SELECT decision,side,kind,evidence_markets FROM active_v21_observations
                WHERE lane=? AND market=? ORDER BY entered DESC LIMIT 1""",(lane,market)).fetchone()
            research["current"]=dict(observation) if observation else None
            equity[lane]=self.equity_curve(lane,n,net)
            version_equity[lane]=self.equity_curve(lane,new_closed,new_net,self.version)
            lanes[lane]=dict(closed=n,wins=w,losses=losses_all,flat=flat_all,total=total,open=total-n,net=net/10000,avg_seconds=avg,markets=m,paired=paired,
                             hold=hold/10000,managed=managed/10000,exploration=exploration,
                             state=self.states.get(lane,"Checking fresh prices"),trade=trade,round_entries=count,
                             learning=self.learning.get(lane),
                             sized=dict(closed=sized_closed,net=sized_net,spent=sized_spent,
                                        one=sized_one,two=sized_two,five=sized_five),
                             research=research,replay=self.replay.get(lane),
                             adaptive=dict(version=self.version,closed=new_closed,wins=new_wins,losses=new_losses,flat=new_flat,net=new_net/10000,hold=new_hold,managed=new_managed),
                             window=dict(entries=count,closed=closed,wins=wins,losses=losses,
                                         flat=flat,net=net_now/10000,open=open_now))
        # Bounded view of the recorded ledger. No model votes or recommendations.
        recent=[]
        for r in db.execute("""SELECT id,lane,market,closes,entered,price,entry_fee,kind,exited,exit_price,exit_fee,pnl,side,exit_reason,entry_reason,policy_version,exit_policy,entry_policy,paper_stake,size_reason
                FROM active_v19 ORDER BY id DESC LIMIT 90"""):
            closed=r["pnl"] is not None and r["exited"] is not None
            recent.append(dict(id=r["id"],lane=r["lane"],market=r["market"],closes=r["closes"],entered=r["entered"],
                               price=r["price"]/10000,kind=r["kind"],exited=r["exited"],
                               quantity=1,entry_fee=r["entry_fee"]/10000,paper_stake=r["paper_stake"],size_reason=r["size_reason"],
                               exit_fee=r["exit_fee"]/10000 if closed and r["exit_fee"] is not None else None,
                               exit_price=r["exit_price"]/10000 if closed else None,
                               pnl=r["pnl"]/10000 if closed else None,
                               side=r["side"],reason=r["exit_reason"] if closed else None,entry_reason=r["entry_reason"],
                               policy_version=r["policy_version"],exit_policy=r["exit_policy"],entry_policy=r["entry_policy"]))
        research_recent=entry_learning.receipts(db,market)
        for record in research_recent+[r for r in recent if r["policy_version"]=="V21"]:
            trial=paper_sizing.receipt(db,record["lane"],record["market"],record["kind"])
            if trial is not None:
                record["sizing_trial"]=trial
            position=self.position_lab.receipt(record["lane"],record["market"],record["kind"])
            if position is not None:
                record["position_trial"]=position
        return dict(lanes=lanes,market=market,recent=recent,research_recent=research_recent,paper_sizing=paper_sizing.report(db),position_lab=self.position_lab.report(market),research_equity=research_equity,equity=equity,version_equity=version_equity,brain=self.brain.report())
