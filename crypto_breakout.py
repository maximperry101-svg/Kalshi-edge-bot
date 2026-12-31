"""Independent ETH/SOL clones of strict early and late breakout. Paper only."""
import math
import statistics
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
import candle_context
import db_utils
import live_feed
import opening
import scalps
import traders
import sol_observer

ASSETS = ("ETH", "SOL")
LANES = ("early", "late")
REFERENCE = 50000.0  # frozen BTC reference; $2/$5 -> 0.4/1 basis points
SNAPSHOTS = {}
LOCK = threading.Lock()
SOL_RESEARCH = None


def sol_research_snapshot(now):
    with LOCK:
        r = SOL_RESEARCH
    if r and (r["latest_settlement"] is None or r["latest_settlement"] <= now-sol_observer.DELAY):
        return r
    return None


def spot_sources(asset):
    if asset not in ASSETS:
        raise ValueError("Unsupported asset")
    return {
        "Coinbase": (f"https://api.coinbase.com/v2/prices/{asset}-USD/spot", lambda d: d["data"]["amount"]),
        "Kraken": (f"https://api.kraken.com/0/public/Ticker?pair={asset}USD",
                   lambda d: next(iter(d["result"].values()))["c"][0]),
        "Bitstamp": (f"https://www.bitstamp.net/api/v2/ticker/{asset.lower()}usd/", lambda d: d["last"]),
        "Gemini": (f"https://api.gemini.com/v1/pubticker/{asset.lower()}usd", lambda d: d["last"]),
    }


def signal(history, opened, at, target, spot, hour_move, late):
    # Reuse the original strict rule in equivalent BTC-reference price units.
    scale = REFERENCE / target
    return traders.breakout([(t, p*scale) for t,p in history], opened, at,
                           REFERENCE, spot*scale, hour_move*scale, late=late)


class Pair:
    def __init__(self, db, asset):
        if asset not in ASSETS:
            raise ValueError("Unsupported asset")
        self.db, self.asset = db, asset
        self.history, self.key, self.previous = [], None, None
        self.pending = {}
        self.state = dict.fromkeys(LANES, "Waiting for fresh data")
        self.db.row_factory = sqlite3.Row
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS crypto_breakout_v1(
                asset TEXT NOT NULL, lane TEXT NOT NULL CHECK(lane IN ('early','late')),
                market TEXT NOT NULL, opened REAL NOT NULL, closes REAL NOT NULL,
                observed REAL NOT NULL, side TEXT CHECK(side IN ('UP','DOWN')),
                ask INTEGER, cost INTEGER, reason TEXT NOT NULL,
                outcome TEXT CHECK(outcome IN ('UP','DOWN')), resolved REAL,
                PRIMARY KEY(asset,lane,market),
                CHECK((side IS NULL AND ask IS NULL AND cost IS NULL) OR
                    (side IS NOT NULL AND ask BETWEEN 1500 AND 8500 AND cost>ask)))""")
            db.execute("""CREATE INDEX IF NOT EXISTS crypto_due ON crypto_breakout_v1(asset,outcome,closes)""")

    def interrupt(self, reason):
        self.previous = None
        self.pending.clear()
        self.state = dict.fromkeys(LANES, reason)

    def step(self, window, target, at, feeds, book, book_at, bars, now):
        market, opened, closes = window
        if (not market.startswith(f"KX{self.asset}15M-") or closes-opened!=900 or
                not opened<=at<closes or not 0<=now-at<=3 or
                not math.isfinite(target) or target<=0 or len(feeds)<3):
            self.interrupt("Waiting for fresh data")
            return
        key = (*window,target)
        if key!=self.key:
            self.key, self.history = key, []
            self.interrupt("New round")
        if self.history and at<=self.history[-1][0]:
            self.interrupt("Non-monotonic data")
            return
        spot = statistics.median(feeds.values())
        self.history.append((at,spot))
        if not scalps._valid(book) or book_at is None or not 0<=now-book_at<=4:
            self.interrupt("Waiting for fresh order book")
            return
        ready = self.previous is not None and 0<at-self.previous<=7
        self.previous = at
        if not ready:
            self.pending.clear()
            self.state = dict.fromkeys(LANES,"Confirming fresh quotes")
            return
        for lane in LANES:
            self.evaluate(lane,market,opened,closes,at,target,spot,book,bars)

    def evaluate(self,lane,market,opened,closes,at,target,spot,book,bars):
        check = self.pending.pop(lane,None)
        saved=self.db.execute("SELECT side,outcome FROM crypto_breakout_v1 WHERE asset=? AND lane=? AND market=?",
                              (self.asset,lane,market)).fetchone()
        if saved:
            self.state[lane] = "Trade complete" if saved["outcome"] and saved["side"] else "Holding to settlement" if saved["side"] else "Passed this round"
            return
        late=lane=="late"
        start,end=(600,630) if late else (300,600)
        if at<opened+start:
            self.state[lane]="Waiting for five minutes left" if late else "Building the first 5m range"
            return
        if at>=opened+end:
            self.state[lane]="Entry window ended"
            return
        if not bars or bars["cutoff"]!=opened:
            self.state[lane]="Waiting for completed candles"
            return
        if not late and self.db.execute("""SELECT 1 FROM crypto_breakout_v1 WHERE asset=? AND lane=?
                AND side IS NOT NULL AND outcome IS NULL LIMIT 1""",(self.asset,lane)).fetchone():
            self.state[lane]="Waiting for previous result"
            return
        hour=bars["h1"]["close"]-bars["h1"]["open"]
        side,why=signal(self.history,opened,at,target,spot,hour,late)
        if why=="Incomplete opening range":
            self.state[lane]=why
            return
        ask=book["yes" if side=="UP" else "no"][0] if side else None
        if side and (min(q[1] for q in book.values())<1 or sum(q[0] for q in book.values())-10000>200 or not 1500<=ask<=8500):
            side,ask,why=None,None,"Quote outside strict fill rules"
        if not side and not late:
            self.state[lane]=why
            return
        key=(market,side,why if late else None)
        if not (check and check[0]==key and 1<=at-check[1]<=7 and (not side or ask<=check[2]+100)):
            self.pending[lane]=(key,at,ask)
            self.state[lane]="Confirming "+(side or "pass")
            return
        cost=ask+scalps.SLIP+opening.fee(ask+scalps.SLIP) if side else None
        if not late:
            net=self.db.execute("""SELECT COALESCE(SUM((side=outcome)*10000-cost),0)
                FROM crypto_breakout_v1 WHERE asset=? AND lane=? AND side IS NOT NULL AND outcome IS NOT NULL""",
                (self.asset,lane)).fetchone()[0]
            if net-cost < -scalps.LIMIT:
                self.state[lane]="Loss limit"
                return
        with self.db:
            self.db.execute("""INSERT OR IGNORE INTO crypto_breakout_v1
                (asset,lane,market,opened,closes,observed,side,ask,cost,reason)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (self.asset,lane,market,opened,closes,at,side,ask,cost,why))
        self.state[lane]="Holding to settlement" if side else "Passed this round"

    def settle(self, feed, now):
        due=self.db.execute("""SELECT DISTINCT market FROM crypto_breakout_v1
            WHERE asset=? AND outcome IS NULL AND closes<=? ORDER BY closes LIMIT 5""",(self.asset,now)).fetchall()
        for (market,) in due:
            try:
                result=feed.final(market)
            except Exception:
                continue
            if result not in ("yes","no"):
                continue
            with self.db:
                self.db.execute("""UPDATE crypto_breakout_v1 SET outcome=?,resolved=?
                    WHERE asset=? AND market=? AND outcome IS NULL AND closes<=?""",
                    ("UP" if result=="yes" else "DOWN",now,self.asset,market,now))

    def report(self, market=None, book=None, at=None, spot=None, target=None, end=None, feeds=0, bars=None):
        lanes={}
        for lane in LANES:
            args=(self.asset,lane)
            n,w,p=self.db.execute("""SELECT COUNT(*),COALESCE(SUM(side=outcome),0),
                COALESCE(SUM((side=outcome)*10000-cost),0) FROM crypto_breakout_v1
                WHERE asset=? AND lane=? AND side IS NOT NULL AND outcome IS NOT NULL""",args).fetchone()
            def record(r):
                if r is None or not r["side"]:
                    return None
                d=dict(r)
                d["fill"]=d["ask"]+scalps.SLIP
                d["entry_fee"]=d["cost"]-d["fill"]
                d["net"]=(10000*(d["side"]==d["outcome"])-d["cost"])/10000 if d["outcome"] else None
                d["mark"]=None
                if d["market"]==market and d["outcome"] is None and scalps._valid(book):
                    sale=scalps._sale(dict(side=d["side"],price=d["fill"],entry_fee=d["entry_fee"]),book)
                    d["mark"]=sale[3]/10000 if sale else None
                return d
            current=self.db.execute("SELECT * FROM crypto_breakout_v1 WHERE asset=? AND lane=? AND market=?",(*args,market)).fetchone()
            latest=self.db.execute("""SELECT * FROM crypto_breakout_v1 WHERE asset=? AND lane=? AND side IS NOT NULL
                ORDER BY opened DESC LIMIT 1""",args).fetchone()
            pending=self.db.execute("""SELECT * FROM crypto_breakout_v1 WHERE asset=? AND lane=? AND side IS NOT NULL
                AND outcome IS NULL AND market IS NOT ? ORDER BY opened DESC""",(*args,market)).fetchall()
            recent=self.db.execute("""SELECT * FROM crypto_breakout_v1 WHERE asset=? AND lane=? AND side IS NOT NULL
                AND outcome IS NOT NULL ORDER BY resolved DESC LIMIT 5""",args).fetchall()
            lanes[lane]=dict(recent=[record(x) for x in recent],state=self.state[lane],closed=n,wins=w,losses=n-w,flat=0,pnl=p/10000,
                current=record(current),latest=record(latest),pending=[record(x) for x in pending],
                reason=current["reason"] if current else self.state[lane])
        preview=None
        if (market and at is not None and self.key and self.key[0]==market and
                self.key[2]==end and self.key[3]==target and self.history and self.history[-1][0]==at
                and target is not None and target>0 and spot is not None):
            try:
                preview=traders.breakout_preview(self.history,self.key[1],at,target,spot,bars,REFERENCE/target,REFERENCE)
            except (KeyError,TypeError,ValueError,ArithmeticError):
                pass
        return dict(asset=self.asset,market=market,at=at,end=end,spot=spot,target=target,feeds=feeds,lanes=lanes,
                    breakout_preview=preview,
                    yes_bid=(10000-book["no"][0])/10000 if scalps._valid(book) else None,
                    no_bid=(10000-book["yes"][0])/10000 if scalps._valid(book) else None)


def snapshots(now):
    with LOCK:
        data=dict(SNAPSHOTS)
    for asset,s in data.items():
        if s.get("at") is None or not 0<=now-s["at"]<=8 or now>=s["end"]:
            def stale(row):
                return dict(row,mark=None) if row else None
            data[asset]=dict(s,market=None,at=None,spot=None,target=None,yes_bid=None,no_bid=None,breakout_preview=None,research_coverage=None,
                lanes={k:dict(v,state="Waiting for fresh data",current=None,
                  latest=stale(v["latest"]),pending=[stale(r) for r in v["pending"]]) for k,v in s["lanes"].items()})
    return data


def run(asset,path):
    # Separate threads, HTTP sessions and persistent ledgers; never call scalps.step or mutate BTC state.
    with db_utils.get_db_connection(path) as db, requests.Session() as session, ThreadPoolExecutor(max_workers=5) as pool:
        pair=Pair(db,asset)
        observer=None
        if asset=="SOL":
            try:
                observer=sol_observer.Observer(db)
            except Exception as exc:
                print("SOL observer unavailable",type(exc).__name__,flush=True)
        feed=live_feed.LiveFeed(session,pool,f"KX{asset}15M",spot_sources(asset))
        bars=None
        future=None
        next_candle=next_final=next_log=0
        while True:
            start=time.monotonic()
            now=time.time()
            try:
                if now>=next_final:
                    pair.settle(feed,now)
                    next_final=now+30
                if future and future.done():
                    bars=future.result()
                    future=None
                boundary=int(now//900)*900
                if not future and now-boundary>=3 and now>=next_candle and (not bars or bars["cutoff"]!=boundary):
                    future=pool.submit(candle_context.fetch,boundary,asset)
                    next_candle=now+15
                window,target,at,feeds,book,bt=feed.sample()
                pair.step(window,target,at,feeds,book,bt,bars,time.time())
                coverage=None
                if observer is not None:
                    try:
                        observer.observe(window,target,at,feeds,time.time())
                        if observer.paper_checkpoint(window,target,at,book,bt,time.time()):
                            print("SOL virtual checkpoint recorded",flush=True)
                        if observer.scalp_step(window,target,at,book,bt,time.time()):
                            print("SOL virtual scalp exit recorded",flush=True)
                        if observer.adaptive_step(window,target,at,book,bt,time.time()):
                            print("SOL adaptive virtual exit recorded",flush=True)
                        coverage=observer.progress(window,target,at,time.time())
                    except Exception as exc:
                        if now>=next_log: print("SOL observer",type(exc).__name__,flush=True)
                report=pair.report(window[0],book if bt is not None and 0<=time.time()-bt<=4 else None,
                                   at,statistics.median(feeds.values()),target,window[2],len(feeds),bars)
                if asset=="SOL": report["research_coverage"]=coverage
            except Exception as exc:
                pair.interrupt("Checking market data")
                report=pair.report()
                if now>=next_log:
                    print("CRYPTO",asset,"waiting",type(exc).__name__,flush=True)
            with LOCK:
                SNAPSHOTS[asset]=report
            if now>=next_log:
                print("CRYPTO",asset,report["market"],"feeds",report["feeds"],
                      [(k,v["state"],v["closed"]) for k,v in report["lanes"].items()],flush=True)
                if asset=="SOL" and report.get("research_coverage") is not None:
                    print("SOL live coverage samples",len(report["research_coverage"]["slots"]),flush=True)
                next_log=now+30
            # Offset workers and retain existing rate-limit backoff shared across all feeds.
            time.sleep(max(.4,3.4-(time.monotonic()-start)))


def research_worker(path):
    global SOL_RESEARCH
    while True:
        try:
            with db_utils.get_db_connection(path) as db, requests.Session() as session:
                observer=sol_observer.Observer(db)
                feed=opening.Quotes(session)
                while True:
                    now=time.time()
                    observer.settle(feed,now)
                    aggregate=observer.report(now)
                    count=db.execute("SELECT COUNT(*) FROM sol_minute_v1").fetchone()[0]
                    aggregate.update(samples_recorded=count, checked_at=now,
                                     virtual_entries_recorded=db.execute("SELECT COUNT(*) FROM sol_checkpoint_paper_v1").fetchone()[0],
                                     scalp_entries_recorded=db.execute("SELECT COUNT(*) FROM sol_scalp_v1").fetchone()[0],
                                     scalp_exits_recorded=db.execute("SELECT COUNT(exited) FROM sol_scalp_v1").fetchone()[0],
                                     adaptive_entries_recorded=db.execute("SELECT COUNT(*) FROM sol_scalp_adaptive_v1").fetchone()[0],
                                     adaptive_exits_recorded=db.execute("SELECT COUNT(exited) FROM sol_scalp_adaptive_v1").fetchone()[0])
                    with LOCK:
                        SOL_RESEARCH=aggregate
                    print("SOL observer samples",count,"delayed settled rounds",aggregate["settled_rounds"],
                          "virtual entries",aggregate["virtual_entries_recorded"],"scalp entries",aggregate["scalp_entries_recorded"],
                          "scalp exits",aggregate["scalp_exits_recorded"],
                          "finalized scalp history",sum("evaluated" in r for r in aggregate["scalp_history"]),
                          "adaptive entries",aggregate["adaptive_entries_recorded"],"adaptive exits",aggregate["adaptive_exits_recorded"],flush=True)
                    p=aggregate["paired"]
                    if p["rounds"]>=10:
                        print("SOL observer delayed aggregate paired",p["rounds"],
                              "minute5_matches",p["five_matches"],"minute10_matches",p["ten_matches"],
                              "changed_sides",aggregate["validation"]["five_only"]+aggregate["validation"]["ten_only"],
                              "daily_groups",len(aggregate["validation"]["days"]),flush=True)
                    time.sleep(60)
        except Exception as exc:
            print("SOL observer retry",type(exc).__name__,flush=True)
            time.sleep(60)


def start(prefix):
    threading.Thread(target=research_worker,args=(prefix+".sol.breakout.sqlite3",),
                     daemon=True,name="SOL-minute-observer").start()
    for i,asset in enumerate(ASSETS):
        def worker(asset=asset,delay=i):
            time.sleep(delay)
            while True:
                try:
                    run(asset,prefix+"."+asset.lower()+".breakout.sqlite3")
                except Exception as exc:
                    print("CRYPTO",asset,"worker retry",type(exc).__name__,flush=True)
                    time.sleep(15)
        threading.Thread(target=worker,daemon=True,name=asset+"-breakout").start()
