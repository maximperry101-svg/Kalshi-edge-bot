import os
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from email.utils import formatdate
import requests

import cooldown
import db_utils
import ev_shadow as ev
import execution_adapter as execution
import guide
import opening
import replay_ev
from live_feed import Waiting


def event(at=30,ask=4000,prob=.60,side="UP",lane="trend",spot=100,depth=3):
    start=int(at//900)*900
    return dict(at=at,market='KXBTC15M-'+str(start),opened=start,closes=start+900,
                btc=spot,target=100,fair_up=prob,votes={lane:side},
                book={'yes':(ask,3),'no':(10100-ask,depth)})


class EV(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.sim=ev.Shadow(self.db)

    def enter(self,**kwargs):
        for t in (30,33):
            self.sim.tick(event(t,**kwargs))

    def test_exact_threshold_and_band(self):
        for ask in (3200,6400):
            p=(sum(execution.EXECUTOR.fill(ask))+400)/10000
            self.assertEqual(ev.gate(ask,p),"accepted")
            self.assertEqual(ev.gate(ask,p-.00001),"edge")
        for ask in (3199,6401):
            self.assertEqual(ev.gate(ask,.99),"band")

    def test_down_and_official_only(self):
        self.enter(ask=5100,prob=.2,side='DOWN')
        self.sim.settle('KXBTC15M-0','no',899)
        self.sim.settle('KXBTC15M-0',None,920)
        self.assertEqual(self.sim.report()['lanes']['trend']['open'],1)
        self.sim.settle('KXBTC15M-0','no',921)
        self.sim.settle('KXBTC15M-0','yes',922)
        self.assertEqual(self.sim.report()['lanes']['trend']['net'],(10000-sum(execution.EXECUTOR.fill(5000)))/10000)

    def test_rejections_and_one_market_weight(self):
        self.enter(ask=6900)
        for at in (36,39):
            self.sim.tick(event(at,ask=6000))
        self.sim.settle('KXBTC15M-0','no',930)
        self.assertEqual([r[0] for r in self.db.execute("SELECT reason FROM rejected_signals ORDER BY at")],['band','edge'])
        self.assertEqual(self.sim.report()['lanes']['trend']['avoided'],2)
        for lane,at in [('trend',930),('reversal',931)]:
            self.assertEqual(ev.calibrated(self.db,lane,.6,at)[2],0)
        self.assertEqual(ev.calibrated(self.db,"trend",.6,931),(6,12/21,1))

    def test_pending_invalidated_by_gap(self):
        for t in (30,39):
            self.sim.tick(event(t))
        self.sim.tick(dict(event(42),reset=True))
        self.assertFalse(self.db.execute("SELECT 1 FROM trades").fetchone())

    def test_stop_and_restart_next_bid(self):
        self.enter()
        self.sim.tick(event(36,3400))
        self.assertIsNone(self.db.execute("SELECT requested FROM trades").fetchone()[0])
        self.sim.tick(event(39,3400,depth=1))
        self.assertEqual(self.db.execute("SELECT requested FROM trades").fetchone()[0],39)
        ev.Shadow(self.db).tick(event(42,3200))
        row=self.db.execute("SELECT * FROM trades").fetchone()
        self.assertEqual(row['exit_price'],3000)
        self.assertEqual(row['pnl'],3000-opening.fee(3000)-4100-opening.fee(4100))

    def test_smart_hold_and_pin_exit(self):
        for at in range(0,1680,3):
            self.sim.tick(event(at,spot=100+at%9,side=None))
        self.assertIsNotNone(ev.atr(self.sim.points))
        for at in (1680,1683):
            self.sim.tick(event(at))
        self.sim.tick(event(1686,8000,spot=130))
        self.sim.tick(event(1689,3000,depth=1))
        self.assertEqual(self.db.execute("SELECT held FROM trades").fetchone()[0],1)
        self.sim.settle('KXBTC15M-900','yes',1801)
        self.assertEqual(self.db.execute("SELECT exit_fee FROM trades").fetchone()[0],0)
        for t in range(1692,1840,3):
            self.sim.tick(event(t,spot=100+t%9,side=None))
        for at in (1842,1845):
            self.sim.tick(event(at))
        self.sim.tick(event(1848,6100,spot=101))
        self.assertEqual(self.db.execute("SELECT reason FROM trades ORDER BY id DESC").fetchone()[0],'near strike')

    def test_rolling_guard(self):
        for i in range(30):
            self.db.execute("""INSERT INTO trades(lane,market,entered,exited,price,entry_fee,exit_price,exit_fee,pnl)
                VALUES('trend',?,?,?,3000,0,0,0,-3000)""",(str(i),i,i+1))
        self.enter()
        self.assertEqual(self.sim.report()['lanes']['trend']['mode'],'OBSERVE_ONLY')
        self.assertEqual(self.db.execute("SELECT reason FROM rejected_signals").fetchone()[0],"observe")

    def test_tape_replay(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"tape.db"
            with db_utils.get_db_connection(p) as db:
                sim=ev.Shadow(db)
                for t in (30,33):
                    sim.tick(event(t))
                sim.settle('KXBTC15M-0','yes',901)
                replay=replay_ev.tape(p)
                self.assertEqual(replay['shadow'],sim.report())
                self.assertEqual(replay['lanes']['trend']['before']['closed'],1)

    def test_reference_replay_read_only(self):
        guide.baseline.setup(self.db,0)
        self.db.execute("INSERT INTO fills VALUES('main','m',100,900,'UP',5000,175,.6,.08,.5,.5,.5,1,4825,901)")
        changes=self.db.total_changes
        result=replay_ev.round2(self.db)
        self.assertEqual(result['after']['closed'],1)
        self.assertEqual(self.db.total_changes,changes)


class Hardening(unittest.TestCase):
    def test_wal_read_during_write_and_rollback(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,DB_DIR=root):
            path=db_utils.database()
            self.assertEqual(path,str(Path(root)/'bot.db'))
            with self.assertRaises(ValueError),db_utils.get_db_connection(path) as a:
                a.execute("CREATE TABLE data(n)")
                a.execute("INSERT INTO data VALUES(2)")
                with db_utils.get_db_connection(path) as b:
                    for k,v in [('journal_mode','wal'),('synchronous',1),('busy_timeout',5000)]:
                        self.assertEqual(b.execute('PRAGMA '+k).fetchone()[0],v)
                    self.assertEqual(b.execute("SELECT count(*) FROM data").fetchone()[0],0)
                raise ValueError()
            with self.assertRaises(sqlite3.ProgrammingError):
                a.execute("SELECT 1")
            with db_utils.get_db_connection(path) as c:
                self.assertEqual(c.execute("SELECT count(*) FROM data").fetchone()[0],0)

    def test_backoff(self):
        client=Mock()
        client.get.side_effect=[Mock(status_code=n,headers={}) for n in (429,503,200)]
        with patch.object(cooldown,'_hosts',{}), patch('random.uniform',return_value=0),patch('time.monotonic') as clock:
            for t in (10,11,12,15):
                clock.return_value=t
                with self.assertRaises(requests.RequestException):
                    cooldown.get(client,'https://test.local/quotes')
            clock.return_value=16
            self.assertEqual(cooldown.get(client,'https://test.local/quotes').status_code,200)
            self.assertEqual(client.get.call_count,3)

    def test_stale_exchange_date_overrides_http(self):
        client=Mock()
        r=client.get.return_value
        r.status_code=200
        r.headers={'Date':formatdate(1800000000,usegmt=True)}
        r.json.return_value={'ts_ms':1799999995000}
        with patch('time.time',return_value=1800000000),self.assertRaises(ValueError):
            opening.Quotes(client).read('x',fresh=True)

    def test_two_fresh_ticks(self):
        with db_utils.get_db_connection(':memory:') as db,db_utils.get_db_connection(':memory:') as old:
            feed=Mock()
            engine=guide.Engine(db,old,feed,1)
            for at,n,ready in [(30,3,False),(33,3,True),(36,2,False),(39,3,False),(42,3,True)]:
                feed.sample.return_value=(('KXBTC15M-0',0,900),100,at,dict.fromkeys(range(n),100),event()['book'],at)
                if n<3:
                    with self.assertRaises(Waiting):
                        engine.step(lambda:at)
                else:
                    engine.step(lambda:at)
                self.assertEqual(engine.entry_ready,ready)

    def test_live_stub(self):
        self.assertIsInstance(execution.EXECUTOR,execution.PaperExecutor)
        with patch.dict(os.environ,LIVE_TRADING_ENABLED='true'),self.assertRaises(PermissionError):
            execution.KalshiLiveExecutor().fill(5000)
        with patch.dict(os.environ,LIVE_TRADING_ENABLED='false'),self.assertRaises(PermissionError):
            execution.KalshiLiveExecutor().sign(None,0,'GET','/')

    def test_bearer(self):
        with patch.dict(os.environ,ADMIN_TOKEN='test'),guide.ThreadingHTTPServer(('127.0.0.1',0),guide.H) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            root='http://127.0.0.1:'+str(server.server_port)
            try:
                for path in ('/status','/status.json'):
                    self.assertEqual(requests.get(root+path,timeout=2).status_code,401)
                    self.assertEqual(requests.get(root+path,headers={'Authorization':'Bearer test'},timeout=2).status_code,200)
                self.assertEqual(requests.get(root+'/guide.json',timeout=2).status_code,200)
            finally:
                server.shutdown()
