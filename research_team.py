"""V22 research team: fixed, paper-only experiments, no order or policy control.

Market-level observations, frozen time-block calibration, official settlements.
Money in 1/10000 USD. A block is 96 consecutive scheduled 15-minute windows.
"""
import math
import statistics

LANES = ("trend", "reversal", "consensus")
BLOCK = 96 * 900
EDGE = .04
MIN_FIT = 12
ARMS = ("baseline", "forecast", "calibrated", "regime")


def regime(history, at):
    """Use only contiguous, already observed spot samples; no future candles."""
    points = [(t, p) for t, p, y, n in history
              if at-120 <= t <= at and y is not None and n is not None]
    if (len(points)<20 or at-points[-1][0]>7 or at-points[0][0]<100
            or any(not 0<b[0]-a[0]<=7 for a,b in zip(points,points[1:]))):
        return "unknown", None
    changes = [b[1]-a[1] for a,b in zip(points,points[1:])]
    path = sum(map(abs, changes))
    displacement = points[-1][1]-points[0][1]
    efficiency = abs(displacement)/path if path else 0
    label = ("rising" if displacement>0 else "falling") if efficiency>=.35 else "range"
    variance = sum(x*x for x in changes)/(points[-1][0]-points[0][0])
    return label, math.sqrt(variance)


def average_forecast(tick, volatility):
    """Simple zero-drift proxy; final 60s averaging reduces Brownian variance.
    This is NOT the licensed settlement index or a calibrated live prediction.
    """
    if volatility is None or tick["closes"]-tick["at"]<60:
        return None
    sd=max(1.0,volatility)*math.sqrt(tick["closes"]-tick["at"]-40)
    return .5*(1+math.erf((tick["btc"]-tick["target"])/sd/math.sqrt(2)))


def probability(x):
    return type(x) in (int,float) and math.isfinite(x) and 0<=x<=1


def compatible(lane, side, context):
    if lane=="reversal":
        return context=="range"
    return context==("rising" if side=="UP" else "falling")


def lower(values):
    if len(values)<2:
        return None
    return statistics.mean(values)-2*statistics.stdev(values)/math.sqrt(len(values))


class ResearchTeam:
    def __init__(self, db):
        self.db=db
        self.cache=None
        self.review_key=None
        self.last_context=None
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS research_v22_origin (
                id INTEGER PRIMARY KEY CHECK(id=1), opened REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS research_v22 (
                market TEXT NOT NULL, lane TEXT NOT NULL, opened REAL NOT NULL,
                closes REAL NOT NULL, observed REAL NOT NULL, block INTEGER NOT NULL,
                regime TEXT NOT NULL, side TEXT NOT NULL, raw REAL NOT NULL,
                calibrated REAL NOT NULL, fit_count INTEGER NOT NULL,
                midpoint REAL, average REAL, cost INTEGER,
                forecast INTEGER NOT NULL, adjusted INTEGER NOT NULL, context INTEGER NOT NULL,
                outcome INTEGER, resolved REAL, PRIMARY KEY(market,lane))""")
            db.execute("""CREATE INDEX IF NOT EXISTS research_v22_fit
                ON research_v22(lane,regime,block,resolved)""")
            db.execute("""CREATE INDEX IF NOT EXISTS research_v22_due
                ON research_v22(closes) WHERE outcome IS NULL""")

    def epoch(self, opened):
        self.db.execute("INSERT OR IGNORE INTO research_v22_origin VALUES(1,?)",(opened,))
        origin=self.db.execute("SELECT opened FROM research_v22_origin WHERE id=1").fetchone()[0]
        block=int((opened-origin)//BLOCK)
        return block,origin+block*BLOCK

    def calibrate(self,lane,context,raw,start):
        """Shrink empirical reliability residuals within a fixed price bucket.
        The fit may only see results published before the current block opened.
        """
        bucket=min(4,int(raw*5))
        n,residual=self.db.execute("""SELECT count(*),coalesce(sum(outcome-raw),0)
            FROM research_v22 WHERE lane=? AND regime=? AND
            min(4,CAST(raw*5 AS INTEGER))=? AND resolved<? AND closes<=?""",
            (lane,context,bucket,start,start)).fetchone()
        adjusted=raw+residual/(n+20) if n>=MIN_FIT else raw
        return min(.99,max(.01,adjusted)),n

    def capture(self,tick,history,lane,side=None,cost=None):
        raw=tick.get("fair_up")
        if not probability(raw) or not tick["opened"]<=tick["at"]<tick["closes"]-90:
            return False
        if lane=="forecast":
            if not tick["opened"]+300<=tick["at"]<tick["opened"]+312:
                return False
            y,n=tick.get("yes_ask"),tick.get("no_ask")
            if not (probability(y) and probability(n) and 1<y+n<=1.02000001):
                return False
            side="UP"
            midpoint=(1+y-n)/2
        elif lane in LANES and side in ("UP","DOWN") and type(cost) is int and 0<cost<10000:
            midpoint=None
            raw=raw if side=="UP" else 1-raw
        else:
            return False
        if self.db.execute("SELECT 1 FROM research_v22 WHERE market=? AND lane=?",(tick["market"],lane)).fetchone():
            return False
        context,vol=regime(history,tick["at"])
        if context=="unknown":
            return False
        block,start=self.epoch(tick["opened"])
        if block<0:
            return False
        calibrated,nfit=self.calibrate(lane,context,raw,start)
        forecast=int(cost is not None and raw-cost/10000>=EDGE)
        adjusted=int(cost is not None and calibrated-cost/10000>=EDGE)
        aligned=int(adjusted and compatible(lane,side,context))
        result=self.db.execute("""INSERT OR IGNORE INTO research_v22 VALUES
            (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL)""",
            (tick["market"],lane,tick["opened"],tick["closes"],tick["at"],block,
            context,side,raw,calibrated,nfit,midpoint,average_forecast(tick,vol) if lane=="forecast" else None,
            cost,forecast,adjusted,aligned))
        if result.rowcount:self.cache=None
        return bool(result.rowcount)

    def resolve(self,market,side,now):
        r=self.db.execute("""UPDATE research_v22 SET outcome=(side=?),resolved=?
            WHERE market=? AND closes<=? AND outcome IS NULL""",(side,now,market,now))
        if r.rowcount:self.cache=None

    def summary(self):
        # Cache settled aggregates between changes. Nothing in this report can place trades.
        rows=self.db.execute("SELECT * FROM research_v22 ORDER BY opened,lane").fetchall()
        blocks=[r["block"] for r in rows]
        newest=max(blocks,default=0)
        settled=[r for r in rows if r["outcome"] is not None]
        forecasts=[r for r in settled if r["lane"]=="forecast"]
        def brier(group,key):
            valid=[r for r in group if r[key] is not None]
            return statistics.mean((r[key]-r["outcome"])**2 for r in valid) if valid else None
        latest=newest-1 if newest else None
        # A completed time block is only reviewed once every captured outcome is known.
        ready=latest is not None and not any(r["block"]==latest and r["outcome"] is None for r in rows)
        result=dict(version="V22",mode="paper research",block=newest+1,block_rounds=96,
                    captured_markets=len({r["market"] for r in rows}),
                    settled_markets=len({r["market"] for r in settled}),
                    pending_markets=len({r["market"] for r in rows if r["outcome"] is None}),
                    forecasts=len(forecasts),forecast_scores={k:brier(forecasts,k) for k in ("raw","calibrated","midpoint","average")},
                    validation_forecasts=0,validation_scores={},lanes={},review="Collecting first fixed block")
        validation=[r for r in forecasts if r["block"]>=1]
        result["validation_forecasts"]=len(validation)
        result["validation_scores"]={k:brier(validation,k) for k in ("raw","calibrated","midpoint","average")}
        result["regimes"]={k:len({r["market"] for r in forecasts if r["regime"]==k}) for k in ("rising","falling","range")}
        result["review"]="Forward validation running" if newest else result["review"]
        for lane in LANES:
            group=[r for r in settled if r["lane"]==lane]
            # Reporting on all samples is descriptive; only block >=1 is out-of-time.
            def score(g,arm):
                selected=[r for r in g if arm=="baseline" or r[{"forecast":"forecast","calibrated":"adjusted","regime":"context"}[arm]]]
                net=sum(r["outcome"]*10000-r["cost"] for r in selected)/10000
                return dict(opportunities=len(g),accepted=len(selected),wins=sum(r["outcome"] for r in selected),net=net,
                            per_market=net/len(g) if g else None)
            valid=[r for r in group if r["block"]>=1]
            check=[r for r in group if ready and latest>=1 and r["block"]==latest]
            review={}
            for arm in ARMS[1:]:
                field={"forecast":"forecast","calibrated":"adjusted","regime":"context"}[arm]
                base=[(r["outcome"]*10000-r["cost"])/10000 for r in check]
                paired=[p*r[field] for p,r in zip(base,check)]
                gain=[p-b for p,b in zip(paired,base)]
                review[arm]="Further review" if (len(check)>=30 and sum(r[field] for r in check)>=15
                    and lower(paired)>0 and lower(gain)>0) else "Not validated"
            result["lanes"][lane]=dict(setups=len(group),arms={a:score(group,a) for a in ARMS},
                        validation={a:score(valid,a) for a in ARMS},review=review)
        result["reviewed_block"] = latest+1 if ready and latest>=1 else None
        return result

    def report(self):
        if self.cache is None:self.cache=self.summary()
        return self.cache
