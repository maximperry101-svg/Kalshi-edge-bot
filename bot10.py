import os, time, math, sqlite3, statistics, json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timezone
import db_utils
import requests
import opening
from contextlib import closing
from pathlib import Path
from paper_lab import (BASE_CAL, BASE_WEIGHTS, MIN_SETTLED, Confirmation, candidate,
                       comparison, fit, record, settle_market, start_comparison, training_rows)

MODE=os.getenv("MODE","paper"); BANKROLL=float(os.getenv("BANKROLL","200"))
MIN_EDGE=float(os.getenv("MIN_EDGE","0.03")); DB=db_utils.database()
CAL=BASE_CAL; VOL_MULT=0.81
W=dict(BASE_WEIGHTS)
TRAINED_N=None
FIRST=None
MODEL_LOCK=threading.Lock()


def init():
    global FIRST, TRAINED_N
    c = db_utils.connect(DB)
    try:
        return initialize(c)
    except BaseException:
        c.close()
        raise


def initialize(c):
    global FIRST, TRAINED_N
    # Make a single consistent local rollback copy before the additive migration.
    if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") and c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper'").fetchone():
        backup = Path(DB + ".before-confirmation.sqlite3")
        if not backup.exists():
            temp = backup.with_suffix(".tmp")
            with closing(sqlite3.connect(temp)) as target:
                c.backup(target)
                if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Backup validation failed")
            temp.replace(backup)
            print("ROLLBACK COPY verified before paper comparison", flush=True)
    c.execute("CREATE TABLE IF NOT EXISTS paper(id INTEGER PRIMARY KEY,ts TEXT,market TEXT,side TEXT,price REAL,fair REAL,edge REAL,stake REAL,q REAL,mom REAL,mr REAL,settled INTEGER DEFAULT 0,won INTEGER,pnl REAL)")
    FIRST = start_comparison(c, time.time())
    LAST.clear()
    TRAINED_N = None
    overseer(c)
    return c


def cdf(x): return .5*(1+math.erf(x/math.sqrt(2)))
def fnum(v):
    try:
        value = float(v)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError): return None

def exchange_prices():
    out={}
    try: out["coinbase"]=float(requests.get("https://api.coinbase.com/v2/prices/BTC-USD/spot",timeout=5).json()["data"]["amount"])
    except Exception: pass
    try: out["kraken"]=float(requests.get("https://api.kraken.com/0/public/Ticker",params={"pair":"XBTUSD"},timeout=5).json()["result"]["XXBTZUSD"]["c"][0])
    except Exception: pass
    try: out["bitstamp"]=float(requests.get("https://www.bitstamp.net/api/v2/ticker/btcusd/",timeout=5).json()["last"])
    except Exception: pass
    try: out["gemini"]=float(requests.get("https://api.gemini.com/v1/pubticker/btcusd",timeout=5).json()["last"])
    except Exception: pass
    return {k:v for k,v in out.items() if math.isfinite(v) and v > 0}

def settle(c):
    pending = c.execute("""SELECT market FROM paper WHERE settled=0
                           UNION SELECT market FROM paper_confirm WHERE settled=0""").fetchall()
    for (ticker,) in pending:
        try:
            m = requests.get(f"https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}",
                             timeout=10).json().get("market", {})
            for table,side,price,won,pnl in settle_market(c,ticker,m.get("result")):
                print(f"SETTLED {ticker} {side} @ {price:.2f} result={m['result']} "
                      f"{'WON' if won else 'LOST'} pnl ${pnl:+.2f} ledger={table}", flush=True)
        except Exception as e:
            print("settle error:",e,flush=True)


def overseer(c):
    global CAL, W, TRAINED_N
    rows = training_rows(c)
    if TRAINED_N == len(rows):
        return False
    weights, calibration = fit(rows)
    with MODEL_LOCK:
        W, CAL, TRAINED_N = weights, calibration, len(rows)
    if TRAINED_N < MIN_SETTLED:
        print(f"OVERSEER learning: {TRAINED_N}/{MIN_SETTLED} settled bets before first reweight",flush=True)
    else:
        print(f"OVERSEER fitted {TRAINED_N} settled main trades, weights={W} calibration={CAL:.6f}",flush=True)
    return True


LAST={}


def status():
    with db_utils.get_db_connection(DB) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        r=c.execute("SELECT COUNT(*),COALESCE(SUM(won),0),COALESCE(ROUND(SUM(pnl),2),0) FROM paper WHERE settled=1").fetchone()
        o=c.execute("SELECT COUNT(*),COALESCE(ROUND(SUM(stake),2),0) FROM paper WHERE settled=0").fetchone()
        cur=c.execute("SELECT ts,market,side,price,fair,edge,stake,settled,won,pnl FROM paper ORDER BY id DESC LIMIT 20")
        keys=[d[0] for d in cur.description]
        bets=[dict(zip(keys,b)) for b in cur]
        trial=comparison(c,FIRST)
    with MODEL_LOCK:
        return {"bot":"Kalshi Edge Bot V10","mode":MODE,"bankroll":BANKROLL,
                "capital":round(BANKROLL+r[2],2),"pnl":r[2],"record":f"{r[1]}/{r[0]}",
                "settled":r[0],"wins":r[1],"open_bets":o[0],"at_risk":o[1],
                "weights":W.copy(),"calibration":CAL,"last_tick":LAST.copy(),"recent_bets":bets,
                "learning":{"settled":TRAINED_N,"minimum":MIN_SETTLED,"method":"fixed_prior"},
                "comparison":trial, "opening":opening.SNAPSHOT}


class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        content_type = "application/json"
        try:
            path = self.path.partition("?")[0].rstrip("/")
            if not WATCH_URL and path == "/opening":
                body = Path(__file__).with_name("opening.html").read_bytes()
                content_type = "text/html; charset=utf-8"
            else:
                reader = getattr(self.server,"read_status",status)
                payload = dict(REPORT) if WATCH_URL else reader()
                body = json.dumps(payload, indent=2, allow_nan=False).encode()
            code = 200
        except Exception as exc:
            print("Status error:", type(exc).__name__, flush=True)
            body = b'{"error":"Status unavailable"}'
            code = 503
        self.send_response(code)
        self.send_header("Content-Type",content_type)
        self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(read_status=None):
    port=int(os.getenv("PORT","8080"))
    if MODE == "paper" and not WATCH_URL:
        threading.Thread(target=opening.run, args=(DB+".opening.sqlite3",),
                         name="opening-study",daemon=True).start()
        print("OPENING independent paper study at /opening", flush=True)
    print(f"STATUS LINK listening on port {port} path /status",flush=True)
    server = HTTPServer(("0.0.0.0",port),H)
    if read_status:
        server.read_status = read_status
    server.serve_forever()


# The former duplicate service only reads the primary service's public paper status.
WATCH_URL = os.getenv("PAPER_REVIEW_SOURCE", "").strip()
REPORT = {"role":"observer","mode":"paper","state":"starting"}


def observe_once():
    global REPORT
    try:
        token=os.getenv("ADMIN_TOKEN")
        headers={"Authorization":"Bearer "+token} if token else {}
        r=requests.get(WATCH_URL,timeout=8,allow_redirects=False,headers=headers)
        r.raise_for_status()
        d=r.json()
        if d.get("mode")!="paper" or not d.get("comparison"):
            raise ValueError("Missing paper comparison")
        tick=d.get("last_tick") or {}
        if not tick and d.get("round")==2:
            state="waiting" if -3<=time.time()-d["updated"]<=20 else "stale"
        else:
            age=time.time()-datetime.fromisoformat(tick["time"].replace("Z","+00:00")).timestamp()
            state="current" if -3<=age<=15 else "waiting" if tick.get("secs_left",0)<=age else "stale"
        REPORT={"role":"observer","mode":"paper","state":state,"tick":tick.get("time"),
                "settled":d["settled"],"comparison":d["comparison"]}
        if d.get("opening"):
            summary = {key:d["opening"].get(key) for key in
                       ("state","market","updated","trades","settled","pnl","at_risk")}
            REPORT["opening"] = summary
            print(f"REVIEW only | opening={summary}",flush=True)
        print(f"REVIEW only | feed={state} settled={d['settled']} trial={d['comparison']}",flush=True)
    except Exception as exc:
        REPORT={"role":"observer","mode":"paper","state":"unavailable"}
        print("REVIEW only | unavailable",type(exc).__name__, flush=True)


def main():
    if MODE != "paper":
        raise RuntimeError("Only paper mode is supported")
    if WATCH_URL:
        threading.Thread(target=serve,daemon=True).start()
        while True:
            observe_once()
            time.sleep(60)
    with closing(init()) as db:
        run_paper(db)


def run_paper(c):
    prices = []
    tick = 0
    first_epoch = datetime.fromisoformat(FIRST).timestamp()
    confirm=Confirmation()
    entered={row[0] for row in c.execute("SELECT market FROM paper")}
    confirmed={row[0] for row in c.execute("SELECT market FROM paper_confirm")}
    threading.Thread(target=serve,daemon=True).start()
    print(f"V10 paper main + separate confirmation trial from {FIRST} weights={W} calibration={CAL:.6f}",flush=True)
    while True:
        tick+=1
        try:
            if tick%12==0:
                settle(c); overseer(c)
                r=c.execute("SELECT COUNT(*),COALESCE(SUM(won),0),COALESCE(ROUND(SUM(pnl),2),0) FROM paper WHERE settled=1").fetchone()
                o=c.execute("SELECT COUNT(*),COALESCE(ROUND(SUM(stake),2),0) FROM paper WHERE settled=0").fetchone()
                print(f"OWNER capital ${BANKROLL+r[2]:.2f} pnl ${r[2]:+.2f} record {r[1]}/{r[0]} open {o[0]} bets ${o[1]} at risk mode={MODE}",flush=True)
            ex=exchange_prices()
            if not ex: raise RuntimeError("no exchange prices")
            p=statistics.median(ex.values())
            prices.append(p); prices=prices[-600:]
            rets=[math.log(prices[i]/prices[i-1]) for i in range(1,len(prices))]
            vol=((sum(r*r for r in rets)/len(rets))**.5)/math.sqrt(5) if len(rets)>10 else 0.00009
            vol=max(vol,0.00002)
            ms=requests.get("https://api.elections.kalshi.com/trade-api/v2/markets",params={"series_ticker":"KXBTC15M","status":"open","limit":5},timeout=10).json().get("markets",[])
            ms=[m for m in ms if m.get("close_time")]
            ms.sort(key=lambda m:m["close_time"])
            if ms:
                m=ms[0]; target=fnum(m.get("floor_strike"))
                yes=fnum(m.get("yes_ask_dollars")); no=fnum(m.get("no_ask_dollars"))
                ybid=fnum(m.get("yes_bid_dollars")); last=fnum(m.get("last_price_dollars"))
                close=datetime.fromisoformat(m["close_time"].replace("Z","+00:00"))
                secs=(close-datetime.now(timezone.utc)).total_seconds()
                if target and target > 0 and math.isfinite(target) and 0<secs<=900 and m.get("ticker"):
                    lock=(secs/60) if secs<60 else 1
                    sd=p*vol*VOL_MULT*math.sqrt(secs)*lock
                    quant=.5+(cdf((p-target)/max(sd,1e-9))-.5)*CAL
                    drift=(prices[-1]-prices[-12])/prices[-12] if len(prices)>=12 else 0
                    mom=quant if secs<120 else max(.01,min(.99,quant+drift*8))
                    mr=quant if secs<120 else max(.01,min(.99,.5+(quant-.5)*0.65))
                    fair=W["quant"]*quant+W["momentum"]*mom+W["meanrev"]*mr
                    exs=" ".join(f"{k[:4]}${v:,.0f}" for k,v in ex.items())
                    gap=(fair-yes) if yes else 0
                    with MODEL_LOCK:
                        LAST.update({"time":datetime.now(timezone.utc).isoformat(),"btc":round(p,2),"target":target,"diff":round(p-target,2),"secs_left":round(secs),"fair_up":round(fair,4),"yes_ask":yes,"no_ask":no,"gap":round(gap,4),"market":m.get("ticker")})
                    print(f"BTCmed ${p:,.2f} [{exs}] target ${target:,.2f} diff ${p-target:+,.0f} {secs:.0f}s | fair UP {fair:.1%} (Q{quant:.0%} M{mom:.0%} MR{mr:.0%}) | YES ask {yes} bid {ybid} last {last} NO ask {no} gap {gap:+.1%} | {m.get('ticker')}",flush=True)
                    stamp=LAST["time"]
                    ticker=m["ticker"]
                    entry=candidate(fair,yes,no,secs,BANKROLL,MIN_EDGE)
                    if yes and abs(gap)>.12:
                        print("!! DATA MISMATCH guard: fair vs Kalshi gap >12pts, NO BET until feeds agree", flush=True)
                    if entry and ticker not in entered:
                        if record(c,"paper",stamp,ticker,entry,(quant,mom,mr)):
                            entered.add(ticker)
                            print(f"*** PAPER BET {entry.side} @ {entry.price:.2f} fair {entry.fair:.1%} edge {entry.edge:.1%} stake ${entry.stake} (one per board)",flush=True)
                        else:
                            print("WATCHDOG main entry blocked by loss limit or existing position",flush=True)
                    # Start at a full new board. The same entry signal is evaluated independently of A's fills.
                    if stamp>=FIRST and close.timestamp()-900>=first_epoch and ticker not in confirmed:
                        alt=confirm.observe(ticker,time.monotonic(),secs,entry)
                        if alt and record(c,"paper_confirm",stamp,ticker,alt):
                            confirmed.add(ticker)
                            print(f"TRIAL confirmed {ticker} {alt.side} @ {alt.price:.3f} stake ${alt.stake}",flush=True)
                else:
                    confirm.last=None
            else:
                confirm.last=None
                print(f"BTCmed ${p:,.2f} no open KXBTC15M market found",flush=True)
        except Exception as e:
            confirm.last=None
            print("loop error:",e,flush=True)
        time.sleep(5)

if __name__=="__main__":
    raise SystemExit("Use python -u guide.py")
