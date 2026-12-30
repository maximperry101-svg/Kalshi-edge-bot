import sqlite3
import unittest
from unittest.mock import Mock, patch

import crypto_breakout as c
import opening

BOOK={"yes":(5500,5),"no":(4600,5)}
T=1800000000
MARKET="KXETH15M-TEST"
WINDOW=(MARKET,T,T+900)
BARS={"cutoff":T,"h1":{"open":1500,"close":1501}}
FEEDS={"a":1501,"b":1501,"c":1501}

class CryptoBreakoutTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.p=c.Pair(self.db,"ETH")
    def tearDown(self):
        self.db.close()
    def tick(self,offset,feeds=FEEDS,book=BOOK):
        t=T+offset
        self.p.step(WINDOW,1500,t,feeds,book,t,BARS,t)
    def opening(self):
        for offset in range(0,300,3):
            self.tick(offset,{"a":1500,"b":1500,"c":1500})
    def test_scaled_rule_and_both_independent_entries(self):
        self.opening()
        self.tick(300);self.tick(303)
        self.tick(600);self.tick(603);self.tick(606)
        rows=self.db.execute("SELECT lane,side,ask,cost FROM crypto_breakout_v1 ORDER BY lane").fetchall()
        self.assertEqual([(r[0],r[1]) for r in rows],[("early","UP"),("late","UP")])
        self.assertEqual(rows[0][3],5600+opening.fee(5600))
        self.assertEqual(rows[0][3],rows[1][3])
        mock=Mock();mock.final.return_value="yes"
        self.p.settle(mock,T+901)
        report=self.p.report()
        self.assertEqual(report["lanes"]["early"]["wins"],1)
        self.assertEqual(report["lanes"]["late"]["wins"],1)
        self.assertAlmostEqual(report["lanes"]["late"]["pnl"],1-rows[0][3]/10000)
        self.assertEqual(mock.final.call_count,1)
    def test_stale_quote_breaks_confirmation_and_incomplete_range_never_fills(self):
        self.opening();self.tick(300)
        self.tick(303,book=None)
        self.tick(306);self.tick(309)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM crypto_breakout_v1").fetchone()[0],0)
        self.tick(312)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM crypto_breakout_v1").fetchone()[0],1)
        other=c.Pair(sqlite3.connect(":memory:"),"ETH")
        other.step(WINDOW,1500,T+303,FEEDS,BOOK,T+303,BARS,T+303)
        other.step(WINDOW,1500,T+306,FEEDS,BOOK,T+306,BARS,T+306)
        self.assertEqual(other.state["early"],"Incomplete opening range")
        other.db.close()
    def test_asset_isolation_and_normalized_threshold(self):
        history=[(T+i,60) for i in range(0,300,3)]
        self.assertEqual(c.signal(history,T,T+303,60,60.003,1,False)[0],"UP")
        self.assertIsNone(c.signal(history,T,T+303,60,60.001,1,False)[0])
        other=c.Pair(self.db,"SOL")
        other.step(WINDOW,1500,T+303,FEEDS,BOOK,T+303,BARS,T+303)
        self.assertIsNone(other.key)
        self.assertEqual(set(c.spot_sources("SOL")),{"Coinbase","Kraken","Bitstamp","Gemini"})
    def test_scaled_preview_matches_real_paper_condition_and_expires(self):
        self.opening();self.tick(300)
        r=self.p.report(MARKET,BOOK,T+300,1501,1500,T+900,3,BARS)
        p=r['breakout_preview']
        self.assertAlmostEqual(p['up'],1500.06)
        self.assertAlmostEqual(p['down'],1499.85)
        self.assertTrue(p['up_met'])
        with patch.dict(c.SNAPSHOTS,{"ETH":r},clear=True):
            self.assertIsNone(c.snapshots(T+309)['ETH']['breakout_preview'])
        self.assertNotIn('up',self.p.report(MARKET,BOOK,T+300,1501,1500,T+900,3)['breakout_preview'])

    def test_stale_public_snapshot_clears_active_status(self):
        self.opening();self.tick(300);self.tick(303)
        r=self.p.report(MARKET,BOOK,T+303,1501,1500,T+900,3)
        self.assertIsNotNone(r["lanes"]["early"]["current"]["mark"])
        with patch.dict(c.SNAPSHOTS,{"ETH":r},clear=True):
            public=c.snapshots(T+313)["ETH"]
        self.assertIsNone(public["market"])
        self.assertIsNone(public["lanes"]["early"]["current"])
        self.assertIsNone(public["lanes"]["early"]["latest"]["mark"])
        self.assertIsNotNone(r["lanes"]["early"]["current"]["mark"])
