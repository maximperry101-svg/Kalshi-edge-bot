"""Edge V18. One paper writer, one independent read-only reviewer, zero orders."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import base64
import hashlib
import hmac
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

import db_utils
import account_read
import requests

import bot10 as legacy
import bot11 as baseline
import forward_lab
import active_round
import late_breakout
import btc_study
import btc_review
import crypto_breakout
import opening
import paper_lab
import scalps
import team
import traders
import candle_context
from live_feed import LiveFeed, Waiting

BUILD = "20.3"
HERE = Path(__file__).parent
PUBLIC = {"mode":"paper", "build":BUILD, "updated":0, "last_tick":{},
          "guide":{"reason":"Starting Edge"}, "history":[]}
FRESH = 8
INTERVAL = 3.1


def historical(db, feed):
    """Close pending old bets against official results. Never rewrite settled rows."""
    exists = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    counts = {}
    recent = {}
    finals = {}
    for table,key in [("paper","main"),("paper_confirm","confirmation"),("dip","dip")]:
        counts[key] = dict(settled=0,wins=0,pnl=0,open_bets=0)
        recent[key] = []
        if table not in exists:
            continue
        for row in db.execute(f"SELECT id,market,side,price,stake FROM {table} WHERE settled=0").fetchall():
            rid,ticker,side,price,stake = row
            if not re.fullmatch(r"KXBTC15M-[A-Z0-9-]+",ticker or "") or side not in ("UP","DOWN"):
                continue
            if ticker not in finals:
                try:
                    finals[ticker] = feed.final(ticker)
                except Exception:
                    finals[ticker] = None
            if finals[ticker] not in ("yes","no"):
                continue
            win = int((finals[ticker]=="yes") == (side=="UP"))
            pnl = paper_lab.profit(price,stake,win)
            with db:
                db.execute(f"UPDATE {table} SET settled=1,won=?,pnl=? WHERE id=? AND settled=0",
                           (win,pnl,rid))
        counts[key] = paper_lab.score(db.execute(
            f"SELECT settled,won,pnl FROM {table} ORDER BY id"))
        cursor = db.execute(f"""SELECT market,ts,side,price,fair,stake,settled,won,pnl
                               FROM {table} ORDER BY id DESC LIMIT 20""")
        columns = [c[0] for c in cursor.description]
        recent[key] = [dict(zip(columns,r)) for r in cursor]
    cols = {r[1] for r in db.execute("PRAGMA table_info(paper)")}
    rows = paper_lab.training_rows(db) if {"side","won","q","mom","mr","fair","settled"} <= cols else []
    return counts,recent,(*paper_lab.fit(rows),len(rows))


def drawdown(db, lane):
    peak = dip = run = 0
    for (pnl,) in db.execute("SELECT pnl FROM fills WHERE lane=? AND pnl IS NOT NULL ORDER BY entered",(lane,)):
        run += pnl
        peak = max(peak,run)
        dip = max(dip,peak-run)
    return dip/10000


def export(detail, now):
    """Never let a stalled loop extend a signal. Invalidate before serialization."""
    s = PUBLIC
    if legacy.WATCH_URL:
        return legacy.REPORT
    t = s.get("last_tick") or {}
    valid = bool(t and t["opened"] <= now < t["closes"] and -1 <= now-t["at"] <= FRESH)
    if detail:
        data = dict(s, opening=opening.SNAPSHOT)
    else:
        data = {k:s.get(k) for k in ("mode","build","updated","last_tick","history","guide",
                                      "scalps","comparison","archive","context","paired","prior_n","forecast_audit","forward","period","styles","dip_test","standings","shadow","entry_ready","active_round","breakout_lab","late_breakout","hybrid","session_study","breakout_preview")}
        data["opening"] = {k:opening.SNAPSHOT.get(k) for k in
            ("market","updated","trades","wins","settled","pnl","state","message","guard")}
    data.update(fresh=valid, server_time=now, btc_review=btc_review.SNAPSHOT, crypto_breakout=crypto_breakout.snapshots(now),
                historical_breakout=None, sol_research=None)
    if not valid:
        data["entry_ready"]=False
        data["breakout_preview"]=None
        if data.get("late_breakout"):
            late=data["late_breakout"]
            data["late_breakout"]=dict(late,state="Feed paused",market=None,current=None,
                **{k:dict(late[k],mark=None) if late.get(k) else None for k in ("latest","latest_trade")})
        if data.get("active_round"):
            data["active_round"]=dict(data["active_round"],market=None,lanes={k:dict(a,trade=None,state="Feed paused",round_entries=0) for k,a in data["active_round"]["lanes"].items()})
        if (data.get("active_round") or {}).get("position_lab"):
            data["active_round"]["position_lab"]=dict(data["active_round"]["position_lab"],live={})
        reason = "Waiting for a new contract" if t and now>=t["closes"] else (
            "Price feed delayed" if t else s["guide"]["reason"])
        data.update(last_tick={},history=[],guide={"reason":reason},context={})
        if data.get("forward"):
            data["forward"] = dict(data["forward"],state={})
        if data.get("scalps"):
            def unmark(r):
                return dict(r,mark=None) if r else None
            data["scalps"] = dict(data["scalps"],
                lanes={k:dict(v,state="Waiting",open=unmark(v["open"])) for k,v in data["scalps"]["lanes"].items()},
                recent=[unmark(r) for r in data["scalps"]["recent"]],
                featured=[unmark(r) for r in data["scalps"].get("featured",[])])
    return data


# Only static installation metadata is available before private dashboard sign-in.
APP_FILES = {"/edge.webmanifest": "application/manifest+json",
             "/edge-192.png": "image/png", "/edge-512.png": "image/png"}


def access_policy(path, authorization, *, dashboard_hash, admin_token, reviewer=False):
    """Return (allowed, challenge, private). The health probe has no trading data."""
    if path == "/healthz" or path in APP_FILES:
        return True, None, False
    if path == "/account-check" and (reviewer or not (dashboard_hash or admin_token)):
        return False, 'Basic realm="Edge private dashboard", charset="UTF-8"', True
    admin_route = path in ("/status", "/status.json", "/account-check") or (path == "/" and reviewer)
    scheme, _, value = authorization.partition(" ")
    basic_ok = False
    if dashboard_hash and scheme.lower() == "basic":
        try:
            raw = base64.b64decode(value, validate=True)
            basic_ok = hmac.compare_digest(hashlib.sha256(raw).hexdigest(), dashboard_hash)
        except (ValueError, UnicodeError):
            pass
    bearer_ok = bool(admin_token and admin_route and scheme.lower() == "bearer" and
                     hmac.compare_digest(value.encode(), admin_token.encode()))
    if dashboard_hash:
        return basic_ok or bearer_ok, 'Basic realm="Edge private dashboard", charset="UTF-8"', True
    if admin_token and admin_route:
        return bearer_ok, "Bearer", True
    return True, None, admin_route


class H(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        path = urlsplit(self.path).path.rstrip("/") or "/"
        status = 200
        content_type = "application/json"
        dashboard_hash = os.getenv("EDGE_ACCESS_HASH", "")
        private, challenge = bool(dashboard_hash), None
        try:
            allowed, challenge, private = access_policy(
                path, self.headers.get("Authorization", ""),
                dashboard_hash=dashboard_hash, admin_token=os.getenv("ADMIN_TOKEN", ""),
                reviewer=bool(legacy.WATCH_URL))
            if not allowed:
                status, body = 401, b'{"error":"Unauthorized"}'
            elif path in APP_FILES:
                content_type = APP_FILES[path]
                body = (HERE / path[1:]).read_bytes()
            elif path == "/account-check":
                body = json.dumps(account_read.status(), allow_nan=False).encode()
            elif path == "/opening.json":
                view = export(False,time.time()) if not legacy.WATCH_URL else {}
                summary = {k:view.get(k) for k in ("updated","last_tick","comparison","archive")}
                body = json.dumps(dict(summary,round=2 if summary["comparison"] else None,
                                       opening=opening.SNAPSHOT),allow_nan=False).encode()
            elif path in ("/", "/guide", "/opening") and not legacy.WATCH_URL:
                body = (HERE / ("opening.html" if path=="/opening" else "guide.html")).read_bytes()
                content_type="text/html; charset=utf-8"
            elif path in ("/guide.css","/guide.js","/paper-alerts-sw.js"):
                body = (HERE / path[1:]).read_bytes()
                content_type = "text/css" if path.endswith(".css") else "text/javascript"
                content_type += "; charset=utf-8"
            elif path in ("/status", "/status.json", "/guide.json", "/"):
                body = json.dumps(export(path!="/guide.json",time.time()),separators=(",",":"),
                                  allow_nan=False).encode()
            elif path == "/healthz":
                if dashboard_hash:
                    body = b'{"ok":true}'
                else:
                    d = export(False,time.time())
                    body = json.dumps(dict(mode="paper",build=BUILD,updated=d.get("updated"),
                                           fresh=d.get("fresh",False),role=d.get("role","primary"))).encode()
            else:
                status, body = 404,b'{"error":"Unknown path"}'
        except Exception as exc:
            status, body = 503,b'{"error":"Status temporarily unavailable"}'
            print("HTTP paused",type(exc).__name__,flush=True)
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        if status == 401:
            self.send_header("WWW-Authenticate",challenge)
        elif not private and not dashboard_hash:
            self.send_header("Access-Control-Allow-Origin","*")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Robots-Tag","noindex, nofollow")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionError,TimeoutError):
            pass


class Engine:
    def __init__(self, db, old, feed, now, audit=None, shadow=None, active=False):
        self.shadow = shadow
        self.focused = active
        self.previous_quote = None
        self.entry_ready = False
        self.db,self.old,self.feed = db,old,feed
        self.audit = audit
        self.candles = candle_context.Feed()
        self.start = baseline.setup(db, now)
        scalps.setup(db)
        self.style_since,self.style_cutoff = traders.start(db,now)
        self.since, self.cutoff = scalps.score_start(db,now)
        self.team = team.Team()
        self.lab = None
        try:
            self.lab = forward_lab.Lab(db)
        except Exception as exc:
            print("Trial unavailable", type(exc).__name__, flush=True)
        self.active_round = active_round.ActiveRound(db) if active else None
        self.late_breakout = late_breakout.LateBreakout(db,self.style_cutoff) if active else None
        self.study = None
        self.session_stats = None
        if active:
            try:
                self.study = btc_study.Study(db)
                print("BTC session study initialized · aggregate paper only", flush=True)
            except sqlite3.Error as exc:
                print("BTC study unavailable",type(exc).__name__,flush=True)
        self.next_final = 0
        self.archive,self.earlier,self.previous_model = historical(old,feed)
        self.model = baseline.training(db)
        self.paired = {}
        self.settle(now)

    def settle(self,now):
        if now < self.next_final:
            return
        if any(x["open_bets"] for x in self.archive.values()):
            self.archive,self.earlier,self.previous_model = historical(self.old,self.feed)
        baseline.resolve(self.db,self.feed,now)
        scalps.resolve(self.db,self.feed,now)
        team.score_holds(self.db,self.feed,now,trials=self.lab is not None)
        if self.lab:
            try:
                self.lab.settle(now)
            except Exception as exc:
                print("Trial settlement paused",type(exc).__name__,flush=True)
                self.lab = None
        if self.active_round:
            self.active_round.settle(self.feed,now)
        if self.late_breakout:
            try:self.late_breakout.settle(self.feed,now)
            except Exception as exc:print("Late Breakout settlement paused",type(exc).__name__,flush=True)
        if self.study:
            try:
                self.study.settle(self.feed,now)
                self.session_stats = self.study.report(now)
            except Exception as exc:
                print("BTC study settlement delayed",type(exc).__name__,flush=True)
        if self.late_breakout and now >= getattr(self, "next_review", 0):
            self.next_review = now + 900
            try:
                self.hybrid = late_breakout.compare_history(self.db, self.style_cutoff, now)
            except sqlite3.Error as exc:
                self.hybrid = None
                print("BTC comparison unavailable", type(exc).__name__, flush=True)
        self.paired = team.paired(self.db)
        self.style_pairs = team.paired(self.db,self.style_cutoff)
        self.current_pairs = team.paired(self.db,self.cutoff)
        self.model = baseline.training(self.db)
        self.next_final = now+15

    def report(self,tick,read,reasons,book,now):
        ticker = tick.get("market")
        data = baseline.snapshot(self.db,self.start,self.archive,self.model,tick,reasons,now)
        for key,lane in (("baseline","main"),("confirmed","confirmation")):
            data["comparison"][key]["max_drawdown"] = drawdown(self.db,lane)
        # Old results and their training set stay distinct from new entries.
        data.update(shadow=self.shadow.snapshot if self.shadow else None,entry_ready=self.entry_ready,
                    bot="Kalshi Edge Bot V20",build=BUILD,guide=read,earlier=self.earlier,
                    forward=self.lab.report() if self.lab else None,
                    prior_n=self.previous_model[2],paired=self.paired,
                    dip=dict(self.archive["dip"],bets=self.earlier["dip"]),
                    history=list(self.team.data) if ticker else [],
                    context={},scalps=scalps.report(self.db,ticker,book),
                    forecast_audit=self.audit.snapshot if self.audit is not None else None)
        for key,since,cutoff,pairs in (("period",self.since,self.cutoff,self.current_pairs),
                                       ("styles",self.style_since,self.style_cutoff,self.style_pairs)):
            current = scalps.report(self.db,ticker,after_id=cutoff) if cutoff else data["scalps"]
            data[key] = dict(started=since,after_id=cutoff,paired=pairs,
                equity=current["equity"],lanes={k:{field:value for field,value in a.items()
                    if field not in ("state","open","entries")} for k,a in current["lanes"].items()})
        data["active_round"] = self.active_round.report(ticker,book) if self.active_round else None
        data["breakout_lab"] = None
        data["session_study"] = (dict(self.session_stats, observed=self.study.last)
                                 if self.study and self.session_stats else None)
        data["hybrid"] = getattr(self, "hybrid", None)
        data["late_breakout"] = self.late_breakout.report(ticker,book) if self.late_breakout else None
        data["breakout_preview"] = None
        if ticker and tick.get("opened") is not None and tick.get("btc") is not None:
            # The diagnostic is generated from the same round, never a guessed price level.
            try:
                data["breakout_preview"] = traders.breakout_preview(self.team.data,tick["opened"],
                    tick["at"],tick["target"],tick["btc"],read.get("bars"))
            except (KeyError,TypeError,ValueError,ArithmeticError):
                pass
        data["dip_test"] = traders.dips(self.db)
        data["standings"] = traders.standings(self.db,now)
        return data

    def step(self, clock=time.time):
        self.settle(clock())
        try:
            window,target,at,feeds,book,bt = self.feed.sample()
        except Exception:
            self.interrupt()
            raise
        now = clock()
        if (len(feeds)<3 or not 0 <= now-at <= 3 or now>=window[2]
                or (book and (bt is None or not 0 <= now-bt <= 4))):
            self.interrupt()
            raise Waiting("Waiting for a fresh quote")
        if not book:
            self.interrupt()
        previous = self.previous_quote
        self.entry_ready = bool(book and previous and previous[0]==window and 0<at-previous[1]<=7)
        self.previous_quote = (window,at) if book else None
        opening.quorum = (window[0],min(bt,at)+4) if self.entry_ready else None
        tick,read,parts = self.team.update(window,target,at,feeds,book,self.model,self.previous_model)
        if self.audit is not None:
            # Nonblocking observation only. This result is never used by a signal.
            try:self.audit.offer(tick,read,book if self.entry_ready and bt is not None and 0<=clock()-bt<=4 else None)
            except Exception as exc:print("Forecast audit capture paused",type(exc).__name__,flush=True)
        reasons = (read["reason"],)*2
        if book:
            # Exits continue during the entry cutoff, even with no votes.
            bars = self.candles.snapshot
            if not bars or bars["cutoff"]!=window[1]:
                bars = None
            if self.entry_ready:
                votes,why = traders.decide(self.team.data,tick,read,bars)
            else:
                votes,why = dict.fromkeys(traders.RULES),"Waiting for a second fresh quote"
            # Allow only the original BTC breakout. Existing positions still settle.
            if self.focused:
                votes = {lane: side if lane == "consensus" else None for lane,side in votes.items()}
            scalps.step(self.db,*window,at,book,votes,tick)
            if self.late_breakout:
                try:self.late_breakout.step(tick,self.team.data,book,bars,self.entry_ready and clock()-bt<=4)
                except Exception as exc:
                    self.late_breakout.reset()
                    print("Late Breakout paused",type(exc).__name__,flush=True)
            if self.shadow:
                try:
                    self.shadow.offer(tick,book,votes,self.entry_ready,bt)
                except Exception as exc:
                    print("EV capture paused",type(exc).__name__,flush=True)
            read = dict(read,votes=votes,reason=why,bars=bars)
            reasons = (why,why)
            self.team.confirm.clear()
        if self.study:
            try:
                self.study.observe(tick,self.team.data,book,bars if book else None,
                                   bool(book and self.entry_ready and clock()-bt<=4 and clock()-at<=4))
            except Exception as exc:
                self.study.pending = None
                self.study.last = None
                print("BTC study observation skipped",type(exc).__name__,flush=True)
        return self.report(tick,read,reasons,book,clock())

    def interrupt(self):
        if self.study:
            self.study.pending = None
        self.previous_quote = None
        self.entry_ready = False
        if self.active_round:
            self.active_round.reset()
        if self.late_breakout:
            self.late_breakout.reset()
        opening.quorum = None
        if self.shadow:
            self.shadow.reset=True
        self.team.reset()
        if self.lab:
            self.lab.pending.clear()

    def waiting(self,msg):
        self.interrupt()
        if self.lab:
            self.lab.pending.clear()
            self.lab.state.clear()
        return self.report({}, {"reason":msg}, (msg,)*2, None, time.time())


def review():
    """The second installation checks the writer. It never runs a competing DB."""
    raw = urlsplit(legacy.WATCH_URL)
    if raw.scheme!="https" or not raw.hostname or not raw.hostname.endswith(".up.railway.app"):
        raise RuntimeError("Expected the primary Railway HTTPS status host")
    legacy.WATCH_URL = "https://" + raw.hostname + "/status"
    while True:
        legacy.observe_once()
        time.sleep(60)


def finish_archive(path, sol=False):
    """Drain already recorded contracts, then exit. Never discover or enter rounds."""
    if not Path(path).is_file():
        return
    try:
        with db_utils.get_db_connection(path) as db, requests.Session() as session:
            feed = opening.Quotes(session)
            if sol:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='sol_observed_round_v1'").fetchone():
                    return
                observer = crypto_breakout.sol_observer.Observer(db)
                pending = "SELECT 1 FROM sol_observed_round_v1 WHERE outcome IS NULL LIMIT 1"
            else:
                opening.initialize(db)
                pending = "SELECT 1 FROM opening WHERE filled IS NOT NULL AND result IS NULL LIMIT 1"
            while db.execute(pending).fetchone():
                if sol:
                    observer.settle(feed, time.time())
                else:
                    opening.resolve(db, feed, time.time())
                time.sleep(60)
    except Exception as exc:
        print("Archive settlement paused", type(exc).__name__, flush=True)


def main():
    global PUBLIC
    if legacy.MODE != "paper":
        raise RuntimeError("Only paper mode is supported")
    server = ThreadingHTTPServer(("0.0.0.0",int(os.getenv("PORT","8080"))),H)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    if legacy.WATCH_URL:
        print("EDGE reviewer · no local entries",flush=True)
        return review()
    print("EDGE",BUILD,"primary paper-only · /guide · /status",flush=True)
    crypto_breakout.start(legacy.DB)
    for suffix, sol in [(".opening.sqlite3", False), (".sol.breakout.sqlite3", True)]:
        threading.Thread(target=finish_archive, args=(legacy.DB+suffix,sol), daemon=True).start()
    with (db_utils.get_db_connection(baseline.ROUND_DB) as db,
          db_utils.get_db_connection(legacy.DB) as old,
          requests.Session() as session, ThreadPoolExecutor(max_workers=6) as pool):
        engine = Engine(db,old,LiveFeed(session,pool),time.time(),active=True)
        threading.Thread(target=btc_review.run,args=(baseline.ROUND_DB,legacy.DB+".v18.sqlite3"),
                         name="btc-review",daemon=True).start()
        threading.Thread(target=engine.candles.run,daemon=True).start()
        print("EDGE prior counts",[(k,v["settled"]) for k,v in engine.archive.items()],flush=True)
        previous = None
        last_log = 0
        while True:
            start = time.monotonic()
            try:
                d = engine.step()
            except Exception as exc:
                msg = str(exc) if isinstance(exc,Waiting) else "Checking the market feed"
                if time.monotonic()-last_log>20 or previous is None or previous[0]:
                    print("EDGE waiting",type(exc).__name__,msg,flush=True)
                try:
                    d = engine.waiting(msg)
                except sqlite3.Error as err:
                    print("Ledger temporarily unavailable",type(err).__name__,flush=True)
                    time.sleep(3)
                    continue
            PUBLIC = d
            tick = d["last_tick"]
            s = (tick.get("market"),bool(tick.get("yes_ask")),
                 *[(x["entries"],x["closed"]) for x in d["scalps"]["lanes"].values()])
            if s!=previous or time.monotonic()-last_log>=30:
                print("EDGE",BUILD,s,"n",len(d["history"]),"at",tick.get("time"),
                      "spot",tick.get("btc"),"feeds",len(tick.get("feeds",{})),
                      "asks",tick.get("yes_ask"),tick.get("no_ask"),d["guide"]["reason"],
                      "hourly",d["context"].get("hourly",{}).get("state"),flush=True)
                last_log,previous=time.monotonic(),s
            time.sleep(max(.3,INTERVAL-(time.monotonic()-start)))


if __name__=="__main__":
    main()
