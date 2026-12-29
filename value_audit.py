"""E1: forward price-versus-probability paper audit, no orders or strategy control.

One predeclared 5-minute checkpoint per market, two executable-side quotes,
one contract per arm, all arms settle to the same official outcome.
Uses the existing forecast auditor's DB, queue and settlement requests.
"""
import math
import statistics
from execution_adapter import PaperExecutor

VERSION = "E1"
BUFFER = .04
MIN_FIT = 25
PRIOR = 25
FIT_LIMIT = 500
ARMS = ("favorite", "raw_always", "raw_edge", "calibrated_edge")
BANDS = ("under32", "32to64", "over64")
FILL = PaperExecutor()


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS value_audit_e1(
        market TEXT PRIMARY KEY REFERENCES forecast_observations(market),
        yes_ask INTEGER NOT NULL,no_ask INTEGER NOT NULL,
        yes_cost INTEGER NOT NULL,no_cost INTEGER NOT NULL,
        adjusted REAL,fit_count INTEGER NOT NULL,
        CHECK(yes_ask>0 AND no_ask>0 AND yes_ask+no_ask>10000),
        CHECK(yes_cost>=yes_ask AND no_cost>=no_ask),
        CHECK(adjusted IS NULL OR adjusted BETWEEN 0 AND 1))""")


def quotes(tick, book):
    """Both sides must support one contract; no synthetic fill from a midpoint."""
    try:
        y,n=book["yes"],book["no"]
        if any(type(q[0]) is not int or not 0<q[0]<9900 or
               not math.isfinite(float(q[1])) or q[1]<1 for q in (y,n)):
            return None
        if not 10000<y[0]+n[0]<=10200:
            return None
        if any(abs(tick[key]-q[0]/10000)>1e-8 for key,q in (("yes_ask",y),("no_ask",n))):
            return None
        return y[0],n[0]
    except (KeyError,TypeError,ValueError,ArithmeticError,IndexError):
        return None


def calibration(db, raw, mid, observed):
    """Fit earlier official results only, in the same probability bucket.

    Residual shrinkage and a fixed 50% market anchor reduce overconfidence.
    No threshold optimization, future outcomes or retroactive forecasts.
    """
    idx=min(4,int(raw*5))
    rows=db.execute("""SELECT main,outcome FROM forecast_observations
        WHERE outcome IS NOT NULL AND resolved<? AND closes<=?
        AND min(4,CAST(main*5 AS INTEGER))=?
        ORDER BY resolved DESC,market DESC LIMIT ?""",
        (observed,observed,idx,FIT_LIMIT)).fetchall()
    n=len(rows)
    if n<MIN_FIT:
        return None,n
    fitted=max(.01,min(.99,raw+sum(y-p for p,y in rows)/(n+PRIOR)))
    return .5*(fitted+mid),n


def record(db, item, pair):
    if pair is None:
        return False
    market,_,_,observed,raw,_,_,mid=item
    y,n=pair
    costs=[sum(FILL.fill(q)) for q in pair]
    adjusted,count=calibration(db,raw,mid,observed)
    return bool(db.execute("""INSERT OR IGNORE INTO value_audit_e1
        VALUES(?,?,?,?,?,?,?)""",(market,y,n,*costs,adjusted,count)).rowcount)


def candidate(p,yes_cost,no_cost):
    # Both directions are compared using their actual estimated all-in costs.
    # Stable tie rule; no selection based on the outcome.
    e_yes=p-yes_cost/10000
    e_no=1-p-no_cost/10000
    return (1,e_yes) if e_yes>=e_no else (0,e_no)


def report(db):
    rows=db.execute("""SELECT v.market,v.yes_ask,v.no_ask,v.yes_cost,v.no_cost,
        v.adjusted,v.fit_count,f.main,f.midpoint,f.outcome
        FROM value_audit_e1 v JOIN forecast_observations f USING(market)
        ORDER BY f.opened""").fetchall()
    settled=[r for r in rows if r[9] is not None]
    matched=[r for r in settled if r[5] is not None]
    def decisions(r):
        _,ya,na,yc,nc,adj,_,raw,mid,out=r
        side,edge=candidate(raw,yc,nc)
        adjusted,adjusted_edge=candidate(adj,yc,nc) if adj is not None else (None,None)
        return {"favorite":int(mid>=.5),"raw_always":side,
                "raw_edge":side if edge+1e-9>=BUFFER else None,
                "calibrated_edge":adjusted if adjusted_edge is not None and adjusted_edge+1e-9>=BUFFER else None}
    def result(r,side):
        return ((10000 if r[9]==side else 0)-(r[3] if side else r[4]))/10000
    def stats(g,arm):
        picks=[(r,decisions(r)[arm]) for r in g]
        chosen=[(r,s) for r,s in picks if s is not None]
        values=[result(r,s) for r,s in chosen]
        net=sum(values)
        all_values=[result(r,s) if s is not None else 0 for r,s in picks]
        # Descriptive uncertainty, not a promotion gate: markets can be serially correlated.
        low=(statistics.mean(all_values)-2*statistics.stdev(all_values)/math.sqrt(len(all_values))
             if len(all_values)>=2 else None)
        return dict(markets=len(g),trades=len(chosen),wins=sum(v>0 for v in values),net=net,
                    per_trade=net/len(chosen) if chosen else None,
                    per_market=net/len(g) if g else None,naive_lower=low)
    def bucket(ask):
        return "under32" if ask<3200 else "32to64" if ask<=6400 else "over64"
    bands={}
    for key in BANDS:
        g=[r for r in settled if bucket(r[1] if decisions(r)["raw_always"] else r[2])==key]
        bands[key]=stats(g,"raw_always")
    rejects=[r for r in settled if decisions(r)["raw_edge"] is None]
    misses=[result(r,decisions(r)["raw_always"]) for r in rejects]
    return dict(version=VERSION,captured=len(rows),settled=len(settled),validation=len(matched),
                fit_min=MIN_FIT,buffer=BUFFER,checkpoint=300,
                arms={k:stats(settled,k) for k in ARMS if k!="calibrated_edge"},
                matched={k:stats(matched,k) for k in ARMS},bands=bands,
                rejected=dict(count=len(rejects),missed_wins=sum(v>0 for v in misses),
                              avoided_losses=sum(v<0 for v in misses),net_if_taken=sum(misses)))
