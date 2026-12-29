import sqlite3
import unittest
from unittest.mock import Mock
import late_breakout, scalps, traders

class LateTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scalps.setup(self.db)
        self.lab=late_breakout.LateBreakout(self.db,0)
        self.history=[(t,100,.5,.51) for t in range(0,300,3)]
        self.bars={"cutoff":0,"h1":{"open":100,"close":100}}
        self.book={"yes":(4100,2),"no":(6000,2)}

    def step(self,t,spot=105,ready=True,book=None):
        self.lab.step(dict(market="KXBTC15M-A",opened=0,closes=900,at=t,btc=spot,target=100),
                      self.history,book or self.book,self.bars,ready)
        return self.lab.report("KXBTC15M-A")

    def test_late_recheck_opposes_original_and_does_not_modify_it(self):
        self.db.execute("""INSERT INTO scalps(lane,market,opened,closes,side,signal,signal_ask,
          entered,ask,price,entry_fee) VALUES('consensus','KXBTC15M-A',0,900,'UP',300,4100,303,4100,4200,?)""",(scalps.fee(4200),))
        self.db.execute("INSERT INTO styles_v1(trade,target) VALUES(1,100)")
        self.db.commit()
        self.assertIsNone(self.step(599,95)["current"])
        self.assertIsNone(self.step(600,95)["current"])
        r=self.step(603,95)["current"]
        self.assertEqual((r["side"],r["early_side"],r["ask"]),("DOWN","UP",6000))
        self.step(606,105)
        self.assertEqual(self.db.execute("SELECT count(*) FROM late_breakout_l1").fetchone()[0],1)
        self.assertIsNone(self.db.execute("SELECT pnl FROM scalps").fetchone()[0])
        feed=Mock();feed.final.return_value="no"
        scalps.resolve(self.db,feed,901)
        self.lab.settle(feed,901)
        r=self.lab.report("KXBTC15M-A")
        self.assertEqual((r["wins"],r["paired"],r["paired_trades"]),(1,1,1))
        self.assertGreater(r["late_net"],0)
        self.assertLess(r["early_net"],0)
        self.assertEqual(feed.final.call_count,1)
        self.assertEqual(traders.breakout(self.history,0,603,100,95)[0],None)

    def test_pass_and_official_settlement(self):
        self.step(600,100)
        r=self.step(603,100)["current"]
        self.assertIsNone(r["side"])
        feed=Mock();feed.final.return_value=None
        self.lab.settle(feed,901)
        self.assertEqual(self.lab.report(None)["settled"],0)
        feed.final.return_value="yes"
        self.lab.settle(feed,915)
        r=self.lab.report(None)
        self.assertEqual((r["settled"],r["trades"],r["net"]),(1,0,0))

    def test_reject_stale_and_late_and_incomplete(self):
        self.step(600)
        self.step(603,ready=False)
        self.assertIsNone(self.step(606)["current"])
        self.assertIsNone(self.step(630)["current"])
        self.history=[]
        self.assertIsNone(self.step(600)["current"])
        self.assertIsNone(self.step(603)["current"])

    def test_expensive_quote_pass(self):
        book={"yes":(9000,2),"no":(1100,2)}
        self.step(600,book=book)
        r=self.step(603,book=book)["current"]
        self.assertIsNone(r["side"])
        self.assertEqual(r["reason"],"Quote outside strict fill rules")

    def test_receipt_uses_modeled_fill_fee_and_current_mark_only(self):
        self.step(600)
        self.step(603)
        r=self.lab.report("KXBTC15M-A",self.book)["current"]
        self.assertEqual(r["fill"],r["ask"]+scalps.SLIP)
        self.assertEqual(r["entry_fee"],scalps.fee(r["fill"]))
        self.assertEqual(r["cost"],r["fill"]+r["entry_fee"])
        self.assertAlmostEqual(r["mark"],scalps._sale(dict(side=r["side"],price=r["fill"],entry_fee=r["entry_fee"]),self.book)[3]/10000)
        self.assertIsNone(self.lab.report("next",self.book)["latest_trade"]["mark"])
        self.assertIsNone(self.lab.report("KXBTC15M-A")["current"]["mark"])
        feed=Mock();feed.final.return_value="yes"
        self.lab.settle(feed,901)
        r=self.lab.report("KXBTC15M-A",self.book)["current"]
        self.assertIsNone(r["mark"])
        self.assertAlmostEqual(r["net"],1-r["cost"]/10000)
