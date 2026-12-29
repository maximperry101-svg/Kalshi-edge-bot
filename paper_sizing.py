"""Forward-only, matched, paper-dollar sizing experiment. No execution.
Amounts use integer ten-thousandths of USD, with modeled per-contract costs.
"""
import entry_learning

VERSION = "S1"
CAP = 5

def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS paper_sizing_v1(
        lane TEXT NOT NULL, market TEXT NOT NULL, kind TEXT NOT NULL,
        budget INTEGER NOT NULL CHECK(budget IN (0,1,2,5)),
        fixed_qty INTEGER NOT NULL, variable_qty INTEGER NOT NULL,
        cost INTEGER NOT NULL, samples INTEGER NOT NULL, reason TEXT NOT NULL,
        PRIMARY KEY(lane,market))""")

def choose(stats, cost, kind, probability):
    n=stats["markets"]
    parts=(stats["train"],stats["check"])
    if n < entry_learning.MIN_MARKETS:
        return 1,"Insufficient history · paper control"
    if all(p["mean"] < 0 for p in parts):
        return 0,"Both historical partitions lost"
    if probability is None or not 0<=probability<=1:
        return 0,"No usable forecast"
    edge=probability*10000-cost
    if edge < 400 or not entry_learning.approve(stats,cost):
        return 0,"No validated net edge"
    if kind != "setup":
        return 1,"Exploration capped"
    if n>=90 and edge>=800 and all(p["mean"]>=800 and p["win_lower"]*10000-cost>=400 for p in parts):
        return 5,"Stronger historical screen"
    return 2,"Historical screen passed"

def capture(db,tick,lane,kind,side,price,fee):
    market=tick["market"]
    if db.execute("SELECT 1 FROM paper_sizing_v1 WHERE lane=? AND market=?",(lane,market)).fetchone():
        return
    cost=price+fee
    if not 0<cost<=10000:
        return
    # No legacy data without a recorded settlement publication time.
    rows=db.execute("""SELECT price,entry_fee,pnl FROM active_v21_observations
        WHERE lane=? AND kind=? AND side=? AND closes<? AND resolved<=? AND pnl IS NOT NULL
        AND CASE WHEN price<3300 THEN 0 WHEN price<6700 THEN 1 ELSE 2 END=?
        ORDER BY closes DESC,market DESC LIMIT 120""",
        (lane,kind,side,tick["opened"],tick["at"],entry_learning.band(price))).fetchall()
    values=[(p+f,n) for p,f,n in reversed(rows) if p+f>0 and n in (-(p+f),10000-p-f)]
    stats=entry_learning.evidence(values)
    raw=tick.get("fair_up")
    prob=(raw if side=="UP" else 1-raw) if isinstance(raw,(int,float)) and 0<=raw<=1 else None
    budget,reason=choose(stats,cost,kind,prob)
    used=db.execute("SELECT coalesce(sum(budget),0) FROM paper_sizing_v1 WHERE market=?",(market,)).fetchone()[0]
    if budget>CAP-used:
        budget=max(x for x in (0,1,2,5) if x<=budget and x<=CAP-used)
        reason+=" · shared round cap"
    db.execute("INSERT INTO paper_sizing_v1 VALUES(?,?,?,?,?,?,?,?,?)",
               (lane,market,kind,budget,10000//cost,budget*10000//cost,cost,stats["markets"],reason))

def receipt(db,lane,market,kind):
    r=db.execute("""SELECT s.budget,s.fixed_qty,s.variable_qty,s.cost,s.samples,s.reason,o.pnl
        FROM paper_sizing_v1 s JOIN active_v21_observations o USING(lane,market,kind)
        WHERE s.lane=? AND s.market=? AND s.kind=?""",(lane,market,kind)).fetchone()
    if not r:
        return None
    budget,fixed,variable,cost,samples,reason,pnl=r
    def amounts(qty):
        return dict(quantity=qty,paid=qty*cost/10000,
                    payout=qty*(cost+pnl)/10000 if pnl is not None else None,
                    net=qty*pnl/10000 if pnl is not None else None)
    return dict(budget=budget,samples=samples,reason=reason,fixed=amounts(fixed),variable=amounts(variable))

def report(db):
    def totals(lane=None):
        r=db.execute("""SELECT count(*),count(o.pnl),
            coalesce(sum(s.budget=0),0),coalesce(sum(s.budget=1),0),
            coalesce(sum(s.budget=2),0),coalesce(sum(s.budget=5),0),
            coalesce(sum(s.fixed_qty*o.pnl),0),coalesce(sum(s.variable_qty*o.pnl),0),
            coalesce(sum(CASE WHEN o.pnl IS NOT NULL THEN s.fixed_qty*s.cost END),0),
            coalesce(sum(CASE WHEN o.pnl IS NOT NULL THEN s.variable_qty*s.cost END),0)
            FROM paper_sizing_v1 s JOIN active_v21_observations o USING(lane,market,kind)
            WHERE ? IS NULL OR s.lane=?""",(lane,lane)).fetchone()
        return dict(opportunities=r[0],settled=r[1],pending=r[0]-r[1],sizes=dict(zip(("0","1","2","5"),r[2:6])),
                    fixed=dict(net=r[6]/10000,paid=r[8]/10000),
                    variable=dict(net=r[7]/10000,paid=r[9]/10000))
    return dict(version=VERSION,mode="paper",round_cap=CAP,overall=totals(),
                lanes={lane:totals(lane) for lane in ("trend","reversal","consensus")})
