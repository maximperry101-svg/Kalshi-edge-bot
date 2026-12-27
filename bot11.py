"""Second paper round. Original SQLite ledgers stay intact. No order submission."""
from contextlib import closing
from datetime import datetime, timezone
import math
from pathlib import Path
import sqlite3
import statistics
import threading
import time

import db_utils
import requests

import bot10 as legacy
from opening import DOLLAR, Quotes, active_market, fee
import opening
from paper_lab import fit, BASE_CAL, BASE_WEIGHTS, MIN_SETTLED

ROUND_DB = legacy.DB + ".round2.sqlite3"
LIMIT = 20 * DOLLAR
LOW, HIGH = 4500, 7000
MIN_PROB = .56
FLOOR = max(.03, legacy.MIN_EDGE)
LANES = ("main", "confirmation")
WAIT = 10
MAX_WAIT = 120
TARGET = .51
SNAPSHOT = {}


def iso(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat()


def previous(path):
    """Do not modify or reclassify any previous trade."""
    if not Path(path).is_file():
        return {k: dict(settled=0, wins=0, pnl=0, open_bets=0) for k in LANES}
    uri = Path(path).absolute().as_uri() + "?mode=ro"
    out = {}
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for lane, table in zip(LANES, ("paper","paper_confirm")):
            n,w,p,o = db.execute(f"""SELECT COUNT(CASE WHEN settled=1 THEN 1 END),
               COALESCE(SUM(CASE WHEN settled=1 THEN won END),0),
               COALESCE(ROUND(SUM(CASE WHEN settled=1 THEN pnl END),2),0),
               COUNT(CASE WHEN settled=0 THEN 1 END) FROM {table}""").fetchone()
            out[lane] = dict(settled=n,wins=w,pnl=p,open_bets=o)
    return out


def setup(db, now):
    db.row_factory = sqlite3.Row
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS round_info(
            id INTEGER PRIMARY KEY CHECK (id=1), started REAL NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO round_info VALUES(1,?)",(now,))
        db.execute("""CREATE TABLE IF NOT EXISTS fills(
            lane TEXT NOT NULL CHECK(lane IN ('main','confirmation')),
            market TEXT NOT NULL, entered REAL NOT NULL, closes REAL NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('UP','DOWN')),
            price INTEGER NOT NULL CHECK(price BETWEEN 4500 AND 7000),
            fee INTEGER NOT NULL CHECK(fee>0), fair REAL NOT NULL, edge REAL NOT NULL,
            q REAL NOT NULL, mom REAL NOT NULL, mr REAL NOT NULL,
            won INTEGER CHECK(won IN(0,1)), pnl INTEGER, resolved REAL,
            PRIMARY KEY(lane,market), CHECK(entered<closes-75),
            CHECK((won IS NULL AND pnl IS NULL) OR
                  (won IS NOT NULL AND pnl IS NOT NULL AND pnl=won*10000-price-fee)))""")
        db.execute("CREATE INDEX IF NOT EXISTS by_time ON fills(lane,entered)")
    return db.execute("SELECT started FROM round_info").fetchone()[0]


def totals(db,lane):
    return db.execute("""SELECT COUNT(won) settled, COALESCE(SUM(won),0) wins,
        COALESCE(SUM(pnl),0) pnl, COUNT(*)-COUNT(won) pending,
        COALESCE(SUM(CASE WHEN won IS NULL THEN price+fee END),0) risk,
        COALESCE(SUM(CASE WHEN won IS NOT NULL THEN price+fee END),0) cost,
        COALESCE(SUM(CASE WHEN won IS NOT NULL THEN fee END),0) fees
        FROM fills WHERE lane=?""",(lane,)).fetchone()


def position(db,lane,market):
    return db.execute("SELECT * FROM fills WHERE lane=? AND market=?", (lane,market)).fetchone()


def blocked(s):
    if s["pnl"]-s["risk"]-LOW-fee(LOW)<-LIMIT:
        return "Loss stop"
    if s["pending"]:
        return "Awaiting settlement"


def scorecard(db,lane,reason):
    s=totals(db,lane)
    n=s["settled"]
    return dict(settled=n,wins=s["wins"],open_bets=s["pending"],at_risk=s["risk"]/DOLLAR,
                pnl=s["pnl"]/DOLLAR,fees=s["fees"]/DOLLAR,
                break_even=s["cost"]/DOLLAR/n if n else None,
                win_rate=s["wins"]/n if n else None,loss_limit=LIMIT/DOLLAR,
                reason=blocked(s) or reason)


def training(db):
    """One outcome per main market. Shrink early fits toward the original prior."""
    rows=db.execute("""SELECT side,won,q,mom,mr,fair FROM fills WHERE lane='main'
                       AND won IS NOT NULL ORDER BY entered""").fetchall()
    weights,cal=fit(rows)
    n=len(rows)
    influence=n/(n+100)
    w={k:(1-influence)*v+influence*weights[k] for k,v in BASE_WEIGHTS.items()}
    return w,(1-influence)*BASE_CAL+influence*cal,n


def resolve(db,feed,now):
    due=db.execute("""SELECT DISTINCT market FROM fills
                      WHERE won IS NULL AND closes<=?""",(now,)).fetchall()
    for (market,) in due:
        try:
            outcome=feed.final(market)
        except Exception as exc:
            print("ROUND 2 delayed settlement",market,type(exc).__name__,flush=True)
            continue
        if outcome not in ("yes","no"):
            continue
        side="UP" if outcome=="yes" else "DOWN"
        with db:
            db.execute("""UPDATE fills SET won=(side=?),pnl=(side=?)*10000-price-fee,
                       resolved=? WHERE market=? AND won IS NULL""",(side,side,now,market))
        print("ROUND 2 settled",market,outcome,flush=True)


def estimate(samples,target,seconds,model):
    """V10 blend with realized volatility scaled by actual elapsed time."""
    weights,cal,_=model
    p=samples[-1][1]
    elapsed=samples[-1][0]-samples[0][0]
    sq=sum(math.log(b[1]/a[1])**2 for a,b in zip(samples,samples[1:]))
    vol=max(.00002,math.sqrt(sq/elapsed)) if elapsed>0 and len(samples)>=12 else .00009
    sigma=p*vol*legacy.VOL_MULT*math.sqrt(max(1,seconds))
    quant=.5+(legacy.cdf((p-target)/sigma)-.5)*cal
    drift=p/samples[-12][1]-1 if len(samples)>=12 else 0
    mom=quant if seconds<120 else max(.01,min(.99,quant+drift*8))
    mr=quant if seconds<120 else .5+(quant-.5)*.65
    fair=weights["quant"]*quant+weights["momentum"]*mom+weights["meanrev"]*mr
    return fair,(quant,mom,mr)


def select(fair,quotes):
    """Price the chosen side only, with an executable spread and one whole contract."""
    y,n=quotes["yes"][0],quotes["no"][0]
    if not 0 < y+n-DOLLAR <= 200:
        return None,"Spread above 2¢ or invalid"
    side,prob,key=("UP",fair,"yes") if fair>=.5 else ("DOWN",1-fair,"no")
    price,size=quotes[key]
    if not MIN_PROB<=prob<=1:
        return None,"Model below 56%"
    if not LOW<=price<=HIGH:
        return None,"Price outside 45–70¢"
    if size<1:
        return None,"Thin order book"
    gap=prob-price/DOLLAR
    edge=gap-fee(price)/DOLLAR
    if gap>.12+1e-10:
        return None,"Price disagreement above 12¢"
    if edge+1e-10<FLOOR:
        return None,"Estimated advantage too small"
    return (side,price,prob,edge),"Eligible"


def enter(db,lane,window,now,pick,components):
    """Final atomic guard against duplicate entries, reversals and stop overshoot."""
    ticker,start,end=window
    side,price,prob,edge=pick
    if not start+60<=now<end-75:
        return "Entry window closed"
    cost=price+fee(price)
    with db:
        db.execute("BEGIN IMMEDIATE")
        s=totals(db,lane)
        if blocked(s):
            return blocked(s)
        if position(db,lane,ticker):
            return "Already traded"
        if s["pnl"]-s["risk"]-cost < -LIMIT:
            return "Insufficient loss allowance"
        if lane=="confirmation":
            a=position(db,"main",ticker)
            if (not a or a["won"] is not None or a["side"]!=side
                    or not WAIT<=now-a["entered"]<=MAX_WAIT):
                return "No matching main entry"
        db.execute("""INSERT INTO fills
          (lane,market,entered,closes,side,price,fee,fair,edge,q,mom,mr)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
          (lane,ticker,now,end,side,price,fee(price),prob,edge,*components))
    print(f"ROUND 2 paper {lane} {ticker} {side} 1 @ {price/DOLLAR:.4f}"
          f" fee={fee(price)/DOLLAR:.4f} model={prob:.3f} edge={edge:.3f}",flush=True)
    return "Awaiting settlement"


class Signals:
    """The second ledger may confirm the first. It cannot bet against it."""
    def __init__(self):
        self.clear()

    def clear(self):
        self.last=None

    def check(self,db,window,at,fair,book,components,recheck,clock=time.time):
        ticker,start,end=window
        pending=self.last
        self.clear()
        if at<start+60 or at>=end-75:
            state="First minute" if at<start+60 else "Entry window closed"
            return state,state
        main=position(db,"main",ticker)
        lane="confirmation" if main else "main"
        reason=blocked(totals(db,lane))
        if reason:
            return (reason,"Waiting for main") if not main else ("Main recorded",reason)
        if main and (main["won"] is not None or at-main["entered"]>MAX_WAIT):
            return "Main recorded","Confirmation window closed"
        pick,reason=select(fair,book)
        if not pick:
            return ("Main recorded",reason) if main else (reason,"Waiting for main")
        if main:
            if main["side"]!=pick[0]:
                return "Main recorded","Direction changed"
            self.last=(ticker,pick[0],at)
            if (at-main["entered"]<WAIT or not pending or pending[:2]!=self.last[:2]
                    or not 3<=at-pending[2]<=12):
                return "Main recorded","Checking same side again"
        fresh,why=select(fair,recheck(ticker))
        now=clock()
        if not fresh or fresh[0]!=pick[0] or fresh[1]>pick[1] or not 0<=now-at<=4:
            self.clear()
            reason=why if not fresh else "Quote moved or expired"
        else:
            reason=enter(db,lane,window,now,fresh,components)
        if main:
            return "Main recorded",reason
        return reason,"Waiting for same-side confirmation" if reason=="Awaiting settlement" else "Waiting for main"


def snapshot(db,started,archive,model,tick,reasons,now):
    a,b=[scorecard(db,k,r) for k,r in zip(LANES,reasons)]
    # Carry the old paper cash forward. Reset only the new experiment's scoring.
    for card,key in zip((a,b),LANES):
        card["bankroll"]=round(legacy.BANKROLL+archive[key]["pnl"],4)
        card["capital"]=round(card["bankroll"]+card["pnl"],4)
    recent=[]
    for row in db.execute("SELECT * FROM fills WHERE lane='main' ORDER BY entered DESC LIMIT 20"):
        recent.append(dict(ts=iso(row["entered"]),market=row["market"],side=row["side"],
                           price=row["price"]/DOLLAR,stake=row["price"]/DOLLAR,
                           fair=row["fair"],edge=row["edge"],fee=row["fee"]/DOLLAR,
                           settled=int(row["won"] is not None),won=row["won"],
                           pnl=row["pnl"]/DOLLAR if row["pnl"] is not None else None))
    for key,card in zip(LANES,(a,b)):
        last=db.execute("SELECT * FROM fills WHERE lane=? ORDER BY entered DESC LIMIT 1",(key,)).fetchone()
        card["last"]=None if not last else dict(market=last["market"],ts=last["entered"],
             side=last["side"],price=last["price"]/DOLLAR,won=last["won"])
    w,cal,n=model
    return dict(bot="Kalshi Edge Bot V11",mode="paper",round=2,updated=now,
                bankroll=a["bankroll"],capital=a["capital"],pnl=a["pnl"],record=f"{a['wins']}/{a['settled']}",
                settled=a["settled"],wins=a["wins"],open_bets=a["open_bets"],at_risk=a["at_risk"],
                last_tick=tick,weights=w,calibration=cal,recent_bets=recent,goal=TARGET,
                learning=dict(settled=n,minimum=MIN_SETTLED,method="weighted_prior"),
                comparison=dict(started_at=iso(started),baseline=a,confirmed=b),archive=archive)


def status():
    return dict(SNAPSHOT, opening=opening.SNAPSHOT)


def observe(db,feed,model,samples,signals,clock=time.time):
    start=clock()
    exchanges=legacy.exchange_prices()
    markets=feed.discover()
    now=clock()
    if len(exchanges)<3 or not 0<=now-start<=8:
        signals.clear()
        return {},("Waiting for three timely spot feeds",)*2
    p=statistics.median(exchanges.values())
    if samples and not 0<now-samples[-1][0]<=15:
        samples.clear()
        signals.clear()
    samples.append((now,p))
    del samples[:-600]
    window=active_market(markets,now)
    if not window:
        signals.clear()
        return {},("Waiting for an active market",)*2
    ticker,opened,end=window
    m=next(m for m in markets if m["ticker"]==ticker)
    target=legacy.fnum(m.get("floor_strike"))
    if not target or target<=0:
        signals.clear()
        return {},("Waiting for official target",)*2
    book=feed.book(ticker)
    at=clock()
    if not 0<=at-start<=8 or at>=end:
        signals.clear()
        return {},("Waiting for fresh prices",)*2
    seconds=end-at
    fair,components=estimate(samples,target,seconds,model)
    yes,no=(book[k][0]/DOLLAR for k in ("yes","no"))
    tick=dict(time=iso(at),btc=round(p,2),target=target,diff=round(p-target,2),
              secs_left=round(seconds),fair_up=round(fair,4),yes_ask=yes,no_ask=no,
              gap=round(fair-yes,4),market=ticker)
    print(f"V11 quote {ticker} at={tick['time']} BTC={p:.2f} target={target:.2f} "
          f"seconds={seconds:.1f} fair={fair:.6f} yes={yes:.4f} qty={book['yes'][1]} "
          f"no={no:.4f} qty={book['no'][1]} feeds={len(exchanges)}",flush=True)
    if len(samples)<12:
        signals.clear()
        return tick,("Warming up spot data",)*2
    reasons=signals.check(db,window,at,fair,book,components,feed.book,clock)
    return tick,reasons


def run(db,feed,archive):
    global SNAPSHOT
    started=setup(db,time.time())
    signals=Signals()
    samples=[]
    last_log=0
    last_state=None
    next_settle=0
    model=training(db)
    SNAPSHOT=snapshot(db,started,archive,model,{},("Starting",)*2,time.time())
    threading.Thread(target=legacy.serve,args=(status,),daemon=True).start()
    print("ROUND 2 paper active",iso(started),"prior results",archive,flush=True)
    while True:
        try:
            if time.monotonic()>=next_settle:
                before=db.total_changes
                resolve(db,feed,time.time())
                if before!=db.total_changes:
                    model=training(db)
                next_settle=time.monotonic()+12
            tick,reasons=observe(db,feed,model,samples,signals)
        except Exception as exc:
            signals.clear()
            tick,reasons={},("Waiting for verified market data",)*2
            print("ROUND 2 no entry",type(exc).__name__,str(exc)[:100],flush=True)
        SNAPSHOT=snapshot(db,started,archive,model,tick,reasons,time.time())
        a,b=(SNAPSHOT["comparison"][key] for key in ("baseline","confirmed"))
        state=(tick.get("market"),a["open_bets"],b["open_bets"],a["settled"],b["settled"])
        if state!=last_state or time.monotonic()-last_log>=45:
            print(f"ROUND 2 paper {state[0]} main {a['wins']}/{a['settled']} {a['pnl']:+.4f} {a['reason']}"
                  f" | confirmation {b['wins']}/{b['settled']} {b['pnl']:+.4f} {b['reason']}",flush=True)
            last_log,last_state=time.monotonic(),state
        time.sleep(5)


def main():
    if legacy.MODE!="paper":
        raise RuntimeError("Only paper mode is supported")
    if legacy.WATCH_URL:
        return legacy.main()
    archive=previous(legacy.DB)
    if any(card["open_bets"] for card in archive.values()):
        raise RuntimeError("Previous paper results are not final")
    with db_utils.get_db_connection(ROUND_DB) as db, requests.Session() as session:
        run(db,Quotes(session),archive)


if __name__=="__main__":
    raise SystemExit("Use python -u guide.py")
