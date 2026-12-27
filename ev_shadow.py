"""V18_EV_Shadow. One independent paper ledger, no writes to competition DBs."""
import json
import sqlite3
import queue
import time
import requests
from db_utils import get_db_connection
from execution_adapter import EXECUTOR
from opening import Quotes, DOLLAR
from traders import RULES

NAME = "V18_EV_Shadow"


def gate(ask, probability):
    price, fee = EXECUTOR.fill(ask)
    if not 3200 <= ask <= 6400:
        return "band"
    if not 0 <= probability <= 1 or probability * DOLLAR + 1e-9 < price+fee+400:
        return "edge"
    return "accepted"


def calibrated(db, lane, raw, at):
    # Only the first confirmed prediction per trader/market trains a bucket.
    # A 20-observation prior shrinks sparse bins toward the raw forecast.
    bucket = min(9, int(raw * 10))
    n, wins = db.execute("""SELECT count(*),coalesce(sum(won),0) FROM reliability
        WHERE lane=? AND bucket=? AND resolved < ?""", (lane,bucket,at)).fetchone()
    return bucket, (wins+20*raw)/(n+20), n


def atr(points):
    """Mean true range of the latest three complete rolling 5-minute bars."""
    if not points:
        return None
    end = points[-1][0]
    samples = [(t,p) for t,p in points if end-910 <= t <= end]
    if any(not 0 < b[0]-a[0] <= 10 for a,b in zip(samples,samples[1:])):
        return None
    ranges = []
    for stop in (end-600,end-300,end):
        prev = [p for t,p in samples if stop-310 <= t <= stop-300]
        bar = [p for t,p in samples if stop-300 < t <= stop]
        if not prev or not bar:
            return None
        ranges.append(max(bar+[prev[-1]])-min(bar+[prev[-1]]))
    return sum(ranges)/3 or None


def setup(db):
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS reliability(
      lane TEXT,market TEXT,bucket INTEGER,raw REAL,side TEXT,closes REAL,
      won INTEGER,resolved REAL,PRIMARY KEY(lane,market));
    CREATE INDEX IF NOT EXISTS fit ON reliability(lane,bucket,resolved);
    CREATE TABLE IF NOT EXISTS rejected_signals(
      lane TEXT,market TEXT,at REAL,side TEXT,ask INTEGER,cost INTEGER,
      raw REAL,prob REAL,trained INTEGER,reason TEXT,pnl INTEGER,
      PRIMARY KEY(lane,market,at));
    CREATE TABLE IF NOT EXISTS trades(
      id INTEGER PRIMARY KEY,lane TEXT,market TEXT,side TEXT,entered REAL,
      ask INTEGER,price INTEGER,entry_fee INTEGER,raw REAL,prob REAL,trained INTEGER,
      held INTEGER DEFAULT 0,requested REAL,reason TEXT,exited REAL,
      exit_price INTEGER,exit_fee INTEGER,pnl INTEGER,
      CHECK(pnl IS NULL OR pnl=exit_price-exit_fee-price-entry_fee));
    CREATE UNIQUE INDEX IF NOT EXISTS active ON trades(lane) WHERE exited IS NULL;
    CREATE TABLE IF NOT EXISTS tape(at REAL PRIMARY KEY,event TEXT);
    CREATE TABLE IF NOT EXISTS markets(market TEXT PRIMARY KEY,closes REAL);
    CREATE TABLE IF NOT EXISTS finals(market TEXT PRIMARY KEY,side TEXT,resolved REAL);
    """)


class Shadow:
    def __init__(self, db):
        setup(db)
        self.db = db
        self.pending = {}
        self.last = None
        self.points = []
        self.last_trim = 0

    def risk(self, lane):
        n, net = self.db.execute("""SELECT count(*),sum(pnl) FROM
            (SELECT pnl FROM trades WHERE lane=? AND pnl IS NOT NULL
             ORDER BY exited DESC,id DESC LIMIT 30)""",(lane,)).fetchone()
        return n == 30 and net < -80000

    def manage(self, row, event, volatility):
        if row['market'] != event['market'] or row['held']:
            return
        sign = 1 if row['side']=='UP' else -1
        book, at = event['book'], event['at']
        opposite, depth = book['no' if sign==1 else 'yes']
        bid = DOLLAR-opposite
        if depth < 1 or bid <= 100:
            return
        price, fee = EXECUTOR.fill(bid,sell=True)
        net = price-fee-row['price']-row['entry_fee']
        if row['requested'] is not None:
            if at-row['requested'] >= 1:
                self.db.execute("""UPDATE trades SET exited=?,exit_price=?,exit_fee=?,pnl=?
                    WHERE id=?""",(at,price,fee,net,row['id']))
            return
        distance = sign*(event['btc']-event['target'])
        if (row['price']<=4500 and bid>=7800 and event['closes']-at<180
                and volatility and distance>=1.5*volatility):
            self.db.execute("UPDATE trades SET held=1,reason='smart hold' WHERE id=?",(row['id'],))
            return
        # YES bid depth is reported with the NO ask, and vice versa.
        adverse = depth < book['yes' if sign==1 else 'no'][1]
        if net <= -800 and adverse:
            reason = 'depth stop'
        elif volatility and abs(distance)<=.5*volatility and net>=1200:
            reason = 'near strike'
        else:
            return
        self.db.execute("UPDATE trades SET requested=?,reason=? WHERE id=?",(at,reason,row['id']))

    def consider(self, lane, e):
        at, market, book = e['at'],e['market'],e['book']
        side = e['votes'].get(lane)
        prior = self.pending.pop(lane,None)
        if (side not in ('UP','DOWN') or not e['opened']+20<=at<e['closes']-90
                or not 0 < book['yes'][0]+book['no'][0]-DOLLAR <= 200
                or min(book['yes'][1],book['no'][1]) < 1):
            return
        count, last = self.db.execute("""SELECT count(*),max(exited) FROM trades
            WHERE lane=? AND market=?""",(lane,market)).fetchone()
        if count>=RULES[lane][3] or (last and at-last<20):
            return
        ask = book['yes' if side=='UP' else 'no'][0]
        if not 0<ask<9900:
            return
        if not (prior and prior[0]==side and 1<=at-prior[1]<=7 and ask<=prior[2]+100):
            self.pending[lane] = (side,at,ask)
            return
        raw = e['fair_up'] if side=='UP' else 1-e['fair_up']
        if not 0<=raw<=1:
            return
        bucket,prob,n = calibrated(self.db,lane,raw,at)
        self.db.execute("""INSERT OR IGNORE INTO reliability VALUES(?,?,?,?,?,?,NULL,NULL)""",
                        (lane,market,bucket,raw,side,e['closes']))
        price,fee = EXECUTOR.fill(ask)
        reason = gate(ask,prob)
        total = self.db.execute("SELECT coalesce(sum(pnl),0) FROM trades WHERE lane=?",(lane,)).fetchone()[0]
        if self.risk(lane) or total-price-fee < -200000:
            if reason=='accepted':
                reason='observe'
        if reason != 'accepted':
            self.db.execute("""INSERT INTO rejected_signals VALUES(?,?,?,?,?,?,?,?,?,?,NULL)""",
                            (lane,market,at,side,ask,price+fee,raw,prob,n,reason))
        else:
            self.db.execute("""INSERT INTO trades(lane,market,side,entered,ask,price,entry_fee,raw,prob,trained)
                            VALUES(?,?,?,?,?,?,?,?,?,?)""",(lane,market,side,at,ask,price,fee,raw,prob,n))

    def tick(self,e,record=True):
        at = e['at']
        if not e['opened']<=at<e['closes'] or (self.last and at<=self.last['at']):
            return
        if not self.last or self.last['market']!=e['market'] or at-self.last['at']>7 or e.get('reset'):
            self.pending.clear()
        self.last=e
        self.points = [(t,p) for t,p in self.points if t>=at-910]+[(at,e['btc'])]
        volatility = atr(self.points)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO markets VALUES(?,?)",(e["market"],e["closes"]))
            if record:
                self.db.execute("INSERT INTO tape VALUES(?,?)",(at,json.dumps(e,allow_nan=False)))
                if at-self.last_trim>3600:
                    self.db.execute("DELETE FROM tape WHERE at<?",(at-14*86400,))
                    self.last_trim=at
            for lane in RULES:
                row=self.db.execute("SELECT * FROM trades WHERE lane=? AND exited IS NULL",(lane,)).fetchone()
                if row:
                    self.manage(row,e,volatility)
                elif e.get('ready',True):
                    self.consider(lane,e)

    def settle(self,market,result,now):
        if result not in ('yes','no'):
            return
        side='UP' if result=='yes' else 'DOWN'
        with self.db:
            if not self.db.execute("""SELECT 1 FROM markets LEFT JOIN finals USING(market) WHERE market=?
                    AND closes<=? AND resolved IS NULL""",(market,now)).fetchone():
                return
            self.db.execute("INSERT INTO finals VALUES(?,?,?)",(market,side,now))
            self.db.execute("UPDATE reliability SET won=(side=?),resolved=? WHERE market=?",(side,now,market))
            self.db.execute("""UPDATE rejected_signals SET pnl=(side=?)*10000-cost
                            WHERE market=? AND pnl IS NULL""",(side,market))
            self.db.execute("""UPDATE trades SET exited=?,exit_price=(side=?)*10000,exit_fee=0,
                pnl=(side=?)*10000-price-entry_fee,reason=CASE WHEN held THEN 'smart hold'
                ELSE 'settlement' END WHERE market=? AND exited IS NULL""",(now,side,side,market))

    def report(self):
        lanes={}
        for lane in RULES:
            count,net,opened=self.db.execute("""SELECT count(pnl),coalesce(sum(pnl),0),count(*)-count(pnl)
                FROM trades WHERE lane=?""",(lane,)).fetchone()
            n=self.db.execute("SELECT count(won) FROM reliability WHERE lane=?",(lane,)).fetchone()[0]
            skipped=self.db.execute("""SELECT count(*),count(pnl),coalesce(sum(pnl>0),0),coalesce(sum(pnl<0),0)
                FROM rejected_signals WHERE lane=? AND reason!='observe'""",(lane,)).fetchone()
            lanes[lane]=dict(closed=count,net=net/DOLLAR,open=opened,trained=n,
                expectancy=net/DOLLAR/count if count else None,
                mode='OBSERVE_ONLY' if self.risk(lane) else 'paper',
                rejected=skipped[0],scored=skipped[1],missed=skipped[2],avoided=skipped[3])
        return dict(name=NAME,lanes=lanes,at=self.last['at'] if self.last else None)


class Worker:
    def __init__(self):
        self.inbox=queue.Queue(8)
        self.snapshot=None
        self.reset=True

    def offer(self,tick,book,votes,ready,book_time):
        e={k:tick[k] for k in ('at','market','opened','closes','btc','target','fair_up')}
        e.update(book={k:(p,float(q)) for k,(p,q) in book.items()},votes=dict(votes),
                 ready=ready,reset=self.reset,book_time=book_time)
        try:
            self.inbox.put_nowait(e)
            self.reset=False
        except queue.Full:
            self.reset=True

    def run(self,path):
        while True:
            try:
                with get_db_connection(path) as db, requests.Session() as session:
                    sim=Shadow(db)
                    feed=Quotes(session)
                    due=0
                    while True:
                        try:
                            event=self.inbox.get(timeout=2)
                            if 0<=time.time()-min(event['at'],event['book_time'])<=4:
                                sim.tick(event)
                            else:
                                sim.pending.clear()
                                self.reset=True
                        except queue.Empty:
                            pass
                        now=time.time()
                        if now>=due:
                            due=now+30
                            markets=db.execute("""SELECT market FROM markets LEFT JOIN finals USING(market)
                                WHERE resolved IS NULL AND closes<=? ORDER BY closes DESC LIMIT 4""",(now,)).fetchall()
                            for (market,) in markets:
                                try:
                                    result=feed.final(market)
                                except (requests.RequestException,ValueError,KeyError,TypeError):
                                    continue
                                sim.settle(market,result,time.time())
                        previous = self.snapshot
                        self.snapshot=sim.report()
                        if not previous or previous["lanes"]!=self.snapshot["lanes"]:
                            print(NAME,"running",[(k,a["closed"],a["open"],a["rejected"],a["trained"])
                                  for k,a in self.snapshot["lanes"].items()],flush=True)
            except Exception as exc:
                self.snapshot=None
                print("EV shadow paused",type(exc).__name__,flush=True)
                time.sleep(5)
