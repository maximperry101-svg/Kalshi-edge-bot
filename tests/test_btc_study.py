import sqlite3
import unittest
from unittest.mock import Mock
from btc_study import Study
import scalps

T = 1800000000
BOOK = {"yes": (5300, 3), "no": (4800, 2)}


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE scalps(id INTEGER PRIMARY KEY,market,lane,entered,side,price,entry_fee);
            CREATE TABLE late_breakout_l1(market PRIMARY KEY,observed,side,cost,outcome);
        """)
        self.study = Study(self.db)
        self.history = [(T+i,50000) for i in range(0,300,3)]
        self.observe(3,False)

    def observe(self, sec, ready=True, book=BOOK):
        self.study.observe(dict(market='BTC',opened=T,closes=T+900,at=T+sec,target=50000,btc=50010),
                           self.history,book,dict(cutoff=T,h1=dict(open=50000,close=50000)),ready)

    def finish(self):
        feed = Mock()
        feed.final.return_value = 'yes'
        self.study.settle(feed,T+901)
        return self.study.report(T+902)

    def test_earlier_loss_stays_even_after_restart(self):
        self.db.execute("INSERT INTO scalps VALUES(1,'BTC','consensus',?, 'DOWN',6000,100)",(T+303,))
        self.observe(303)
        self.study = Study(self.db)
        self.db.execute("INSERT INTO late_breakout_l1 VALUES('BTC',?,'UP',7000,'UP')",(T+604,))
        self.observe(605)
        self.observe(789)
        self.observe(792)
        f = self.finish()
        self.assertEqual(f['early'],f['hybrid'])
        self.assertEqual(f['hybrid']['pnl'],-.61)
        self.assertEqual(f['late']['pnl'],.30)
        self.assertEqual(f['extension']['closed'],0)

    def test_late_fallback(self):
        self.db.execute("INSERT INTO late_breakout_l1 VALUES('BTC',?,'UP',7000,'UP')",(T+604,))
        self.observe(605)
        f = self.finish()
        self.assertEqual(f['hybrid'],f['late'])
        self.assertEqual(f['hybrid']['closed'],1)

    def test_extension_in_last_minute_and_pass(self):
        self.db.execute("INSERT INTO late_breakout_l1 VALUES('BTC',?,NULL,NULL,NULL)",(T+604,))
        self.observe(889)
        self.observe(892)
        self.assertEqual(self.study.report(T+895)['hybrid']['closed'],0)
        self.assertEqual(self.study.report(T+900)['pending'],1)
        f = self.finish()
        self.assertEqual(f['hybrid'],f['extension'])
        self.assertEqual(f['passes'],1)
        self.assertEqual(f['hybrid']['pnl'],(10000-5400-scalps.fee(5400))/10000)
        self.assertEqual(self.finish(),f)

    def test_bad_data_and_expiration(self):
        self.observe(700)
        self.observe(703,False)
        self.observe(706)
        self.observe(709,book={'yes':(9000,1),'no':(1100,1)})
        self.observe(899)
        self.observe(900)
        f = self.finish()
        self.assertEqual(f['hybrid']['closed'],0)
        self.assertEqual(f['missing'],1)

    def test_no_midround_enrollment(self):
        self.db.execute('DELETE FROM btc_session_v1')
        self.study = Study(self.db)
        self.observe(700)
        self.observe(703)
        self.assertEqual(self.finish()['rounds'],0)
