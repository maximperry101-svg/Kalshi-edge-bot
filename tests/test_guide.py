"""Offline integration tests for the polling, simulation and presentation boundary."""
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
import json
import sqlite3
from unittest import TestCase
from unittest.mock import Mock, patch

import guide
import live_feed
import opening
import paper_lab
import team


T = 1798249500
A, B = "KXBTC15M-26DEC252100-00", "KXBTC15M-26DEC252115-15"
WINDOW = (A,T,T+900)
NEXT = (B,T+900,T+1800)


def book(ask=5100, spread=100, qty=2):
    return {"yes":(ask,qty), "no":(10000-ask+spread,qty)}


def market(window=WINDOW, target=49490):
    sym, start, end = window
    return dict(ticker=sym,open_time=guide.baseline.iso(start),close_time=guide.baseline.iso(end),
                status="active",market_type="binary",strike_type="greater_or_equal",
                notional_value_dollars="1.0000",floor_strike=target)


def reply(data, now, age=0):
    r = Mock(status_code=200,headers={"Date":formatdate(now,usegmt=True), "Age":str(age)})
    r.json.return_value = data
    return r


class GuideTests(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.old = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.addCleanup(self.old.close)
        self.feed = Mock(spec=live_feed.LiveFeed)
        self.feed.final.return_value = None
        self.engine = guide.Engine(self.db,self.old,self.feed,T)
        self.engine.candles.snapshot=dict(cutoff=T,ema20=49500,ema50=49400,
            m30=dict(high=49520,low=49490),h1=dict(open=49490,close=49500))

    def quote(self, sec, p=49500, q=None, window=WINDOW, age=0, book_age=0):
        at = T + sec
        self.feed.book.return_value = q
        self.feed.sample.return_value = (window,49490,at,dict(a=p-1,b=p,c=p+1),
                                         q,at-book_age if q else None)
        out = self.engine.step(lambda:at+age)
        json.dumps(out,allow_nan=False)
        return out

    def ramp(self, n):
        # Two gradual rises with separate, executable exit quotes in one window.
        for i in range(-40,0):
            self.quote(141+i*3,49486+i*.75,book(4100))
        for i in range(n):
            ask = 4150+50*i+(1500 if 12<=i<19 or i>=30 else 0)
            dip = 7 if i in (8,26) else 0
            out = self.quote(141+i*3,49486+i*.75-dip,book(ask))
        return out

    def test_independent_audit_receives_observations_without_controlling_trades(self):
        observer=Mock();observer.snapshot={"state":"collecting","captured":0,"settled":0}
        self.engine.audit=observer
        d=self.quote(35,49490,book())
        observer.offer.assert_called_once()
        self.assertIs(d["forecast_audit"],observer.snapshot)
        observer.offer.side_effect=RuntimeError("audit failure")
        d=self.quote(38,49491,book())
        self.assertIn("scalps",d)
        with patch.object(guide.legacy,"WATCH_URL",""),patch.object(guide,"PUBLIC",d):
            self.assertEqual(guide.export(False,T+38)["forecast_audit"],observer.snapshot)

    def test_breakout_preview_public_and_stale_guard(self):
        for i in range(100):
            self.quote(i*3,49500,book())
        d=self.quote(300,49501,book())
        p=d['breakout_preview']
        self.assertEqual((p['up'],p['down']),(49502,49490))
        self.assertFalse(p['up_met'])
        with patch.object(guide.legacy,'WATCH_URL',''),patch.object(guide,'PUBLIC',d):
            self.assertEqual(guide.export(False,T+300)['breakout_preview'],p)
            self.assertIsNone(guide.export(False,T+320)['breakout_preview'])

    def test_two_real_signals_and_paired_official_hold_comparison(self):
        data = self.ramp(33)
        lane = data["scalps"]["lanes"]["trend"]
        self.assertEqual((lane["entries"],lane["closed"]),(2,2))
        self.assertGreater(lane["fees"],0)
        self.assertGreater(lane["pnl"],0)
        self.assertEqual(data["paired"],{})
        self.engine.settle(T+899)
        self.feed.final.assert_not_called()
        self.engine.settle(T+915)  # result still delayed
        self.assertEqual(self.engine.paired,{})
        self.feed.final.return_value = "no"
        self.engine.settle(T+931)
        pair = self.engine.paired["trend"]
        self.assertEqual((pair["count"],pair["markets"]),(2,1))
        self.assertEqual(pair["scalp"],lane["pnl"])
        rows = [r for r in data["scalps"]["recent"] if r["lane"]=="trend"]
        self.assertAlmostEqual(pair["hold"],-sum(r["price"]+r["entry_fee"] for r in rows))
        self.feed.final.return_value = "yes"
        self.engine.settle(T+950)
        self.assertEqual(self.engine.paired["trend"],pair)

    def test_reversal_consensus_and_missed_exit(self):
        # A sweep only, followed by a distinct opening breakout.
        for i in range(101):
            p = 49500+(i%10)
            if i==96: p=49495
            if i in (97,98,99): p=49504
            if i==100: p=49515
            d=self.quote(3*i,p,book(5100 if i<97 else 5400))
            if i==98:
                self.assertEqual(d["guide"]["votes"]["reversal"],"UP")
                self.assertIsNone(d["guide"]["votes"]["consensus"])
                self.assertIsNone(d["guide"]["votes"]["trend"])
        d=self.quote(303,49515,book(5400))
        self.assertEqual(d["guide"]["votes"]["consensus"],"UP")
        for key in ("reversal","consensus"):
            self.assertEqual(d["scalps"]["lanes"][key]["open"]["side"],"UP")
        self.assertEqual(len(d["scalps"]["featured"]),1)
        at=d["last_tick"]["at"]
        with patch.object(guide.legacy,"WATCH_URL",""),patch.object(guide,"PUBLIC",d):
            stale=guide.export(False,at+guide.FRESH+1)
            self.assertIsNone(stale["scalps"]["featured"][0]["mark"])
            self.assertEqual(stale["scalps"]["featured"][0]["id"],d["scalps"]["featured"][0]["id"])
        d = self.quote(905,49450,book(),NEXT)
        self.assertFalse(d["paired"])
        self.assertIsNone(d["scalps"]["lanes"]["consensus"]["open"]["mark"])
        self.feed.final.return_value = "yes"
        d = self.quote(924,49450,book(),NEXT)
        for key in ("reversal","consensus"):
            pair = d["paired"][key]
            self.assertEqual((pair["count"],pair["markets"]),(1,1))
            self.assertEqual(pair["scalp"],pair["hold"])
            self.assertGreater(pair["scalp"],0)
            self.assertIsNone(d["scalps"]["lanes"][key]["open"])

    def test_missing_book_resets_confirmation_and_market_rollover_resets_chart(self):
        d = self.ramp(10)
        self.assertEqual(d["guide"]["votes"]["trend"],"UP")
        d = self.quote(171,49501)
        self.assertIsNone(d["last_tick"]["yes_ask"])
        self.assertFalse(d["guide"]["ready"])
        self.assertFalse(any(d["guide"]["votes"].values()))
        d = self.quote(174,49502,book())
        self.assertFalse(d["guide"]["ready"])
        self.assertFalse(d["scalps"]["recent"])
        d = self.quote(849,49520,book())
        self.assertFalse(any(d["guide"]["votes"].values()))
        d = self.quote(902,49510,book(),NEXT)
        self.assertEqual(d["last_tick"]["market"],B)
        self.assertEqual(len(d["history"]),1)
        self.assertFalse(d["guide"]["ready"])

    def test_rejected_quotes_do_not_reappear_on_chart(self):
        self.quote(25,49499,book())
        for sec,age,book_age in ((28,4,0),(35,0,5)):
            with self.assertRaises(live_feed.Waiting):
                self.quote(sec,49999,book(),age=age,book_age=book_age)
            d = self.engine.waiting("Stale")
            self.assertFalse(d["history"])
        d = self.quote(42,49500,book())
        self.assertNotIn(49999,[p[1] for p in d["history"]])

    def test_public_age_guard_expiry_and_no_stale_marks(self):
        d = self.ramp(12)
        at = d["last_tick"]["at"]
        with patch.object(guide.legacy,"WATCH_URL",""), patch.object(guide,"PUBLIC",d):
            for full in (False,True):
                self.assertTrue(guide.export(full,at+1)["fresh"])
                for now in (at-5,at+guide.FRESH+.1,T+900):
                    stale = guide.export(full,now)
                    self.assertFalse(stale["fresh"])
                    self.assertFalse(stale["last_tick"] or stale["history"] or stale["context"])
                    self.assertFalse(stale["guide"].get("votes"))
                    self.assertEqual(stale["scalps"]["equity"],d["scalps"]["equity"])
                    self.assertIsNone(stale["scalps"]["lanes"]["trend"]["open"]["mark"])
                    self.assertTrue(all(r["mark"] is None for r in stale["scalps"]["recent"]))
                self.assertIsNotNone(d["scalps"]["lanes"]["trend"]["open"]["mark"])
            guide.PUBLIC = self.quote(899,49490,book())
            self.assertTrue(guide.export(False,T+899)["fresh"])
            self.assertFalse(guide.export(False,T+900)["fresh"])

    def test_oldest_paper_schema_and_partial_archives_without_training_fields(self):
        # bot.py (before V10) did not have q/mom/mr, dip, or paper_confirm.
        self.old.execute("""CREATE TABLE paper(id INTEGER PRIMARY KEY,ts TEXT,market TEXT,
            side TEXT,price REAL,fair REAL,edge REAL,stake REAL,settled INTEGER DEFAULT 0,
            won INTEGER,pnl REAL)""")
        with self.old:
            self.old.execute("INSERT INTO paper VALUES(1,'t',?,'DOWN',.43,.56,.11,1,0,NULL,NULL)",(A,))
            self.old.execute("INSERT INTO paper VALUES(2,'u',?,'UP',.50,.56,.05,1,1,1,.80)",(B,))
        self.feed.final.return_value = "no"
        counts, recent, model = guide.historical(self.old,self.feed)
        self.assertEqual((counts["main"]["settled"],counts["main"]["wins"]),(2,2))
        self.assertEqual(counts["confirmation"]["settled"],0)
        self.assertEqual(counts["dip"]["settled"],0)
        self.assertEqual(model[2],0)
        self.assertEqual(recent["main"][0]["pnl"],.80)
        self.assertEqual(recent["main"][1]["pnl"],paper_lab.profit(.43,1,True))
        guide.historical(self.old,self.feed)
        self.feed.final.assert_called_once_with(A)

    def test_no_paper_writer_in_observer_and_reject_real_mode(self):
        with (patch.object(guide.legacy,"MODE","live"),patch.object(guide,"ThreadingHTTPServer") as srv):
            with self.assertRaises(RuntimeError):
                guide.main()
            srv.assert_not_called()
        with (patch.object(guide.legacy,"MODE","paper"),
              patch.object(guide.legacy,"WATCH_URL","https://paper.up.railway.app/status.json"),
              patch.object(guide,"ThreadingHTTPServer"),patch.object(guide.threading,"Thread"),
              patch.object(guide,"review") as review,patch.object(guide,"Engine") as writer):
            guide.main()
            review.assert_called_once()
            writer.assert_not_called()

    def test_exit_threshold_is_first_profitable_whole_cent_bid(self):
        for ask in (1500,3300,5050,8500,9850):
            def net(bid):
                buy, sell = ask+100, bid-100
                return sell-buy-opening.fee(buy)-opening.fee(sell)
            expected = next((b/10000 for b in range(200,10000,100) if net(b)>0),None)
            self.assertEqual(team.break_even(ask),expected)


class FeedTests(TestCase):
    def test_clock_skew_cache_age_and_divergent_spot_feeds(self):
        for age, skew in ((9,0),(0,-9),(0,3),(-1,0)):
            with self.assertRaises(live_feed.Waiting):
                live_feed.check_age(reply({},T+skew,age).headers,T)
        live_feed.check_age(reply({},T-1,1).headers,T)
        for prices in (dict(a=49000,b=49001),dict(a=49400,b=49401,c=49500,d=49501)):
            with self.assertRaises(live_feed.Waiting):
                live_feed.cluster(prices)
        good = dict(a=49400,b=49401,c=49402)
        self.assertEqual(live_feed.cluster(dict(good,d=51000)),good)

    def test_read_only_http_contract_cache_book_age_and_spot_quorum(self):
        now = T+30
        age = 0
        calls = []
        def fake_http(session, method, url, **kw):
            self.assertEqual(method.lower(),"get")
            self.assertFalse(kw["allow_redirects"])
            calls.append(url)
            if url.endswith("/markets"):
                return reply({"markets":[market(WINDOW if now<T+900 else NEXT)]},now)
            if url.endswith("/orderbook"):
                return reply({"orderbook_fp":{"yes_dollars":[["0.50","2"]],
                                              "no_dollars":[["0.49","1"]]}},now,age)
            name = next(k for k,(u,_) in live_feed.SPOT.items() if u==url)
            data = {"Coinbase":{"data":{"amount":"49491"}},
                    "Gemini":{"last":"49490"},
                    "Kraken":{"result":{"XXBTZUSD":{"c":["49489"]}}},
                    "Bitstamp":{"last":"49498","timestamp":now-22}}[name]
            return reply(data,now)

        with (patch("time.time",side_effect=lambda:now),
              patch("requests.Session.request",new=fake_http),
              live_feed.requests.Session() as session, ThreadPoolExecutor(max_workers=4) as pool):
            f = live_feed.LiveFeed(session,pool)
            win,target,at,feeds,q,qt = f.sample()
            self.assertEqual((win,target,at,qt),(WINDOW,49490,now,now))
            self.assertEqual(set(feeds),{"Coinbase","Kraken","Gemini"})
            self.assertEqual(q["yes"][0],5100)
            now, age = T+33, 5
            self.assertIsNone(f.sample()[4])
            self.assertEqual(len([u for u in calls if u.endswith("/markets")]),1)
            now, age = T+901, 0
            self.assertEqual(f.sample()[0],NEXT)
            self.assertTrue(any(B+"/orderbook" in url for url in calls))

    def test_no_target_or_ambiguous_window(self):
        f=live_feed.LiveFeed(Mock(),None)
        with patch("time.time",return_value=T+10):
            for data in ([],[market(),market()],[market(target=None)],[market((A,T,T+800))]):
                with patch.object(f,"discover",return_value=data), self.assertRaises(live_feed.Waiting):
                    f.active()


class PrivateDashboardTests(TestCase):
    def test_http_auth_boundary(self):
        import base64
        import hashlib
        import os
        import threading
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer
        basic = "Basic " + base64.b64encode(b"edge:test-password").decode()
        secret = hashlib.sha256(b"edge:test-password").hexdigest()
        token = "observer-test-token"
        server = ThreadingHTTPServer(("127.0.0.1", 0), guide.H)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def get(path, auth=None):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                conn.request("GET", path, headers={"Authorization": auth} if auth else {})
                r = conn.getresponse()
                return r.status, dict(r.getheaders()), r.read()
            finally:
                conn.close()
        with patch.dict(os.environ, {"EDGE_ACCESS_HASH": secret, "ADMIN_TOKEN": token}), patch.object(guide.legacy, "WATCH_URL", ""):
            for path in ("/", "/guide", "/guide/", "/guide.json?x=1", "/opening", "/opening.json", "/guide.js", "/guide.css", "/status", "/status.json", "/unknown"):
                status, headers, body = get(path)
                self.assertEqual(status, 401, path)
                self.assertTrue(headers["WWW-Authenticate"].startswith("Basic "))
                self.assertNotIn("Access-Control-Allow-Origin", headers)
                self.assertEqual(json.loads(body), {"error":"Unauthorized"})
            self.assertEqual(get("/healthz")[2], b'{"ok":true}')
            for path in ("/guide", "/guide.js", "/guide.css", "/guide.json", "/opening.json", "/status"):
                self.assertEqual(get(path, basic)[0], 200, path)
                self.assertNotIn("Access-Control-Allow-Origin", get(path, basic)[1])
            self.assertEqual(get("/status", "Bearer " + token)[0], 200)
            self.assertEqual(get("/guide.json", "Bearer " + token)[0], 401)
            self.assertEqual(get("/guide", "Basic bad!")[0], 401)
            self.assertEqual(get("/guide", basic + "bad")[0], 401)
        with patch.dict(os.environ, {"EDGE_ACCESS_HASH":"", "ADMIN_TOKEN":token}):
            self.assertEqual(get("/guide")[0], 200)
            self.assertEqual(get("/status")[0], 401)
            self.assertEqual(get("/status", "Bearer " + token)[0], 200)
