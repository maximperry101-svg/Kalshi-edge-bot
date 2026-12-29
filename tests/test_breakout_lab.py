import sqlite3
import unittest
from unittest.mock import patch, Mock
import breakout_lab
import scalps

C=dict(regime="rising",raw=.85,proxy=.8,pressure=.3,vol=1)
BAD=dict(regime="falling",raw=.15,proxy=.2,pressure=-.5,vol=1)
F=dict(candle=-2,momentum=-4,flow=-.03,local=-1,low=90,high=110,mid=100)

class BreakoutTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scalps.setup(self.db)
        self.lab=breakout_lab.BreakoutLab(self.db,0)

    def insert(self,market="A",ask=5100,entered=330,side="UP"):
        price=ask+100;fee=scalps.fee(price)
        cur=self.db.execute("""INSERT INTO scalps(lane,market,opened,closes,side,signal,signal_ask,
            entered,ask,price,entry_fee) VALUES('consensus',?,0,900,?,?,?,?,?,?,?)""",
            (market,side,entered-3,ask,entered,ask,price,fee))
        self.db.execute("INSERT INTO styles_v1(trade,target) VALUES(?,100)",(cur.lastrowid,))
        return cur.lastrowid

    def tick(self,at=330,market="A"):
        return dict(at=at,market=market,opened=0,closes=900,btc=101,target=100,fair_up=.85)

    def test_capture_exact_entry_and_depth(self):
        self.insert()
        book={"yes":(5100,3),"no":(5000,4)}
        history=[(10,99,.5,.51),(299,100,.5,.51)]
        self.lab.capture(self.tick(333),history,book,C)
        self.assertEqual(self.lab.report()["captured"],0)
        self.lab.capture(self.tick(),history,book,C)
        self.lab.capture(self.tick(),history,book,C)
        self.assertEqual(self.lab.report()["captured"],1)
        self.assertEqual(tuple(self.db.execute("SELECT price_pass,forecast_pass,capacity,anchor FROM breakout_lab_v1").fetchone()),(1,1,3,100))
        feed=Mock();feed.final.return_value="yes";scalps.resolve(self.db,feed,901)
        r=self.lab.report()
        self.assertEqual(r["settled"],1)
        self.assertEqual(r["arms"]["strict"]["trades"],1)
        self.assertAlmostEqual(r["capacity"]["net"],3*r["arms"]["strict"]["net"])
        self.assertEqual(r["capacity"]["full_budget_depth"],0)
        self.assertEqual(r["historical"]["32to64"]["trades"],1)

    def test_paired_adaptive_exit_does_not_change_original(self):
        self.insert()
        book={"yes":(5100,8),"no":(5000,8)}
        self.lab.capture(self.tick(),[(299,102,.5,.51)],book,C)
        with patch("position_lab.context",return_value=BAD),patch("active_round.features",return_value=F):
            self.lab.step(self.tick(430),[],book,None,{},True)
            self.assertIsNone(self.db.execute("SELECT managed_net FROM breakout_lab_v1").fetchone()[0])
            self.lab.step(self.tick(433),[],book,None,{},True)
        self.assertIsNone(self.db.execute("SELECT pnl FROM scalps").fetchone()[0])
        feed=Mock();feed.final.return_value="no";scalps.resolve(self.db,feed,901)
        r=self.lab.report()
        self.assertGreater(r["arms"]["managed"]["net"],r["arms"]["strict"]["net"])
        self.assertEqual(r["early_exits"],1)

    def test_expensive_or_missing_forecast_kept_only_in_matching_control(self):
        self.insert(ask=7500)
        self.lab.capture(self.tick(),[(299,100,.5,.51)],{"yes":(7500,10),"no":(2600,10)},dict(C,proxy=None))
        feed=Mock();feed.final.return_value="yes";scalps.resolve(self.db,feed,901)
        r=self.lab.report()
        self.assertEqual(r["arms"]["strict"]["trades"],1)
        self.assertEqual(r["arms"]["combined"]["trades"],0)
        self.assertEqual(r["arms"]["forecast"]["trades"],0)
        self.assertEqual(r["historical"]["over64"]["wins"],1)
