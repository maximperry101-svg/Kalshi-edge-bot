"""V21 entry evidence and separate settlement-only paper observations.

All monetary numbers are integers in 1/10000 USD. A market is one sample.
No actual orders. Historical evidence is a screen, not proof of profitability.
"""
import statistics
import math

MIN_MARKETS = 45
MIN_EDGE = 400


def band(price):
    return 0 if price < 3300 else 1 if price < 6700 else 2


def evidence(samples):
    """Pairs of (all-in cost, settlement net), chronological and market-distinct."""
    n = len(samples)
    cut = n * 2 // 3

    def summarize(rows):
        if not rows:
            return dict(n=0, mean=None, lower=None, win_rate=None, win_lower=None)
        net = [p for _, p in rows]
        avg = statistics.mean(net)
        wins = sum(c + p == 10000 for c, p in rows)
        p = wins / len(rows)
        z = 1.96
        n = len(rows)
        wilson = (p+z*z/(2*n)-z*math.sqrt(p*(1-p)/n+z*z/(4*n*n)))/(1+z*z/n)
        return dict(n=len(rows), mean=avg,
                    lower=avg - 2 * statistics.stdev(net) / math.sqrt(len(net)) if len(net)>1 else None,
                    win_rate=p, win_lower=wilson)

    train, check = summarize(samples[:cut]), summarize(samples[cut:])
    robust = n >= MIN_MARKETS and all(
        s["mean"] >= MIN_EDGE and s["lower"] is not None and s["lower"] > 0
        for s in (train, check))
    return dict(markets=n, train=train, check=check, robust=robust)


def approve(stats, cost):
    """Require both temporal partitions to beat the current modeled entry cost."""
    return stats["robust"] and all(
        s["win_rate"] * 10000 - cost >= MIN_EDGE - 1e-8 and s["win_lower"] * 10000 > cost
        for s in (stats["train"], stats["check"]))


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS active_v21_observations(
        lane TEXT NOT NULL, market TEXT NOT NULL, kind TEXT NOT NULL,
        closes REAL NOT NULL, entered REAL NOT NULL, side TEXT NOT NULL,
        price INTEGER NOT NULL, entry_fee INTEGER NOT NULL,
        decision TEXT NOT NULL, evidence_markets INTEGER NOT NULL,
        resolved REAL, pnl INTEGER, PRIMARY KEY(lane,market,kind))""")
    db.execute("""CREATE INDEX IF NOT EXISTS active_v21_pending
        ON active_v21_observations(closes) WHERE resolved IS NULL""")


def historical(db, lane, opened):
    """Only first observed entry of each kind per market, never pool lanes.
    Legacy managed and held trades share the same official hold counterfactual.
    V21 observations supersede V21 scored entries so nothing is double counted.
    """
    rows = db.execute("""WITH candidates AS (
        SELECT market,kind,closes,entered,price,entry_fee,hold AS net,0 AS priority
        FROM active_v19 WHERE lane=? AND closes<? AND hold IS NOT NULL
        AND policy_version!='V21'
        UNION ALL
        SELECT market,kind,closes,entered,price,entry_fee,pnl,1
        FROM active_v21_observations WHERE lane=? AND resolved<=? AND closes<?
        AND pnl IS NOT NULL),
      ranked AS (SELECT *,row_number() OVER
        (PARTITION BY market,kind ORDER BY priority DESC,entered,price) AS rank FROM candidates)
      SELECT kind,price,entry_fee,net FROM ranked WHERE rank=1
      ORDER BY closes,market""",(lane,opened,lane,opened,opened)).fetchall()
    buckets = {}
    for kind,price,fee,net in rows:
        cost=price+fee
        if 0 < cost and net in (-cost,10000-cost):
            buckets.setdefault((kind,band(price)),[]).append((cost,net))
    return {key:evidence(values[-120:]) for key,values in buckets.items()}


def stats(db,lane):
    """All observations plus non-overlapping practice and qualified subsets."""
    def totals(condition=""):
        values=db.execute("""SELECT count(*),count(pnl),coalesce(sum(pnl),0),
            coalesce(sum(pnl>0),0),coalesce(sum(pnl<0),0),coalesce(sum(pnl=0),0),
            coalesce(sum(decision='qualified'),0)
            FROM active_v21_observations WHERE lane=? """+condition,(lane,)).fetchone()
        row=dict(zip(("observed","settled","net","wins","losses","flat","qualified"),values))
        row["net"]/=10000
        row["pending"]=row["observed"]-row["settled"]
        return row
    result=totals()
    result["practice"]=totals("AND decision!='qualified'")
    result["strict"]=totals("AND kind='setup'")
    result["exploration"]=totals("AND kind='exploration'")
    return result


def curve(db,lane,closed):
    """Net settlement curve of nonqualified observations, never double counts scored entries."""
    stride=max(1,math.ceil(closed/160))
    points=[[0,0.0]]
    if closed:
        points.extend([n,pnl/10000] for n,pnl in db.execute("""WITH ledger AS (
            SELECT row_number() OVER (ORDER BY resolved,entered,rowid) n,
              sum(pnl) OVER (ORDER BY resolved,entered,rowid ROWS UNBOUNDED PRECEDING) total
            FROM active_v21_observations WHERE lane=? AND decision!='qualified' AND pnl IS NOT NULL)
            SELECT n,total FROM ledger WHERE n%?=0 OR n=? ORDER BY n""",(lane,stride,closed)))
    return points


def receipts(db,market):
    """Bounded observation receipts; qualified positions are already in the trade ledger.
    Always include every current-round practice record and a recent historical tail.
    """
    rows=db.execute("""SELECT * FROM active_v21_observations
        WHERE decision!='qualified' AND (market=? OR rowid IN (
          SELECT rowid FROM active_v21_observations WHERE decision!='qualified'
          ORDER BY entered DESC,rowid DESC LIMIT 90))
        ORDER BY entered DESC,rowid DESC""",(market,)).fetchall()
    result=[]
    for r in rows:
        closed=r["resolved"] is not None and r["pnl"] is not None
        payout=(r["price"]+r["entry_fee"]+r["pnl"]) if closed else None
        result.append(dict(id="research:"+r["lane"]+":"+r["market"]+":"+r["kind"],
            lane=r["lane"],market=r["market"],kind=r["kind"],closes=r["closes"],
            entered=r["entered"],side=r["side"],price=r["price"]/10000,
            entry_fee=r["entry_fee"]/10000,quantity=1,research=True,
            decision=r["decision"],evidence_markets=r["evidence_markets"],
            exited=r["resolved"] if closed else None,
            exit_price=payout/10000 if closed else None,exit_fee=0 if closed else None,
            pnl=r["pnl"]/10000 if closed else None,reason="Official settlement" if closed else None))
    return result


def replay(db,lane,opened):
    """Retrospective walk-forward screen of recorded legacy strict entries.
    Does not simulate missing signals or claim historical settlement publication times.
    Skip the immediately preceding round as a conservative timing buffer.
    """
    rows=db.execute("""WITH ranked AS (
        SELECT market,closes,price,entry_fee,hold,
        row_number() OVER(PARTITION BY market ORDER BY entered,id) AS rank
        FROM active_v19 WHERE lane=? AND kind='setup' AND hold IS NOT NULL
        AND closes<? AND policy_version!='V21')
        SELECT closes,price,entry_fee,hold FROM ranked WHERE rank=1 ORDER BY closes,market""",
        (lane,opened)).fetchall()
    prior=[]
    baseline=qualified=net=count=0
    for closes,price,fee,hold in rows:
        cost=price+fee
        if cost<=0 or hold not in (-cost,10000-cost):
            continue
        baseline+=hold
        count+=1
        samples=[(c,p) for t,b,c,p in prior if t<closes-900 and b==band(price)][-120:]
        if approve(evidence(samples),cost):
            qualified+=1
            net+=hold
        prior.append((closes,band(price),cost,hold))
    return dict(markets=count,baseline_net=baseline/10000,qualified=qualified,qualified_net=net/10000)
