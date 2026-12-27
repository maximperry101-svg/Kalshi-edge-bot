import sqlite3
import unittest
from unittest.mock import Mock,patch
from active_round import ActiveRound, features

def book(ask=5100):
    return {"yes":(ask,2),"no":(10100-ask,2)}

class ActiveTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE scalp_outcomes (market TEXT PRIMARY KEY,side TEXT,resolved REAL)")
        self.a=ActiveRound(self.db)
        self.history=[]

    def tick(self,at,spot=100,ask=5100,ready=True):
        self.history.append((at,spot,ask/10000,(10100-ask)/10000))
        tick=dict(at=at,opened=0,closes=900,market="KXBTC15M-A",btc=spot,target=100)
        with patch("traders.decide",return_value=(dict.fromkeys(("trend","reversal","consensus")),None)):
            self.a.step(tick,self.history,{"ready":True},None,book(ask),ready)
        return self.a.report(tick["market"],book(ask))

    def test_all_enter_without_strict_setup_hold_and_settle(self):
        for i in range(0,361,3):
            result=self.tick(i,100+i*.03)
        self.assertEqual([v["round_entries"] for v in result["lanes"].values()],[1,1,1])
        for v in result["lanes"].values():
            self.assertEqual(v["window"],dict(entries=1,closed=0,wins=0,losses=0,flat=0,net=0,open=1))
        self.assertEqual([v["trade"]["kind"] for v in result["lanes"].values()],["exploration"]*3)
        self.assertNotEqual(result["lanes"]["trend"]["trade"]["side"],result["lanes"]["reversal"]["trade"]["side"])
        self.assertTrue(all(v["trade"]["exited"] is None for v in result["lanes"].values()))
        feed=Mock();feed.final.return_value="yes"
        self.a.settle(feed,901)
        self.a.settle(feed,902)
        for a in self.a.report(None,None)["lanes"].values():
            self.assertEqual(a["closed"],1)
            self.assertEqual(a["paired"],1)
            self.assertEqual(a["managed"],a["hold"])
            self.assertEqual(a["window"]["entries"],0)
        for v in self.a.report("KXBTC15M-A",None)["lanes"].values():
            self.assertEqual(v["window"]["entries"],1)
            self.assertEqual(v["window"]["closed"],1)
            self.assertEqual(v["window"]["open"],0)
            self.assertEqual(v["window"]["wins"]+v["window"]["losses"]+v["window"]["flat"],1)
            self.assertEqual(v["window"]["net"],v["net"])

    def test_no_entry_on_bad_feed_or_one_quote(self):
        for i in range(0,330,3):
            self.tick(i,100+i*.03,ready=False)
        a=self.tick(330,110)
        self.assertFalse(any(v["round_entries"] for v in a["lanes"].values()))
        a=self.tick(333,110,ready=False)
        self.assertFalse(any(v["round_entries"] for v in a["lanes"].values()))

    def test_exit_confirmed_then_later_bid_and_hold_comparison(self):
        for i in range(0,202,3):
            self.tick(i,100+i*.03)
        row=self.db.execute("SELECT * FROM active_v19 WHERE lane='trend'").fetchone()
        self.assertIsNotNone(row)
        for i in (204,207,210):
            self.tick(i,80,1100)
        row=self.db.execute("SELECT * FROM active_v19 WHERE lane='trend'").fetchone()
        self.assertIsNotNone(row["exited"])
        self.assertLess(row["pnl"],0)
        feed=Mock();feed.final.return_value="yes";self.a.settle(feed,901)
        row=self.db.execute("SELECT * FROM active_v19 WHERE lane='trend'").fetchone()
        self.assertGreater(row["hold"],0)


    def test_recent_record_lifecycle_and_independent_progress(self):
        for i in range(0,361,3):
            result=self.tick(i,100+i*.03)
        self.assertEqual(len(result["recent"]),3)
        self.assertTrue(all(r["exited"] is None and r["pnl"] is None and r["side"] in ("UP","DOWN") for r in result["recent"]))
        self.assertTrue(all(r["side"]==result["lanes"][r["lane"]]["trade"]["side"] for r in result["recent"]))
        self.assertEqual([result["lanes"][k]["open"] for k in result["lanes"]],[1,1,1])
        self.assertTrue(all(v==[[0,0.0]] for v in result["equity"].values()))
        feed=Mock();feed.final.return_value="yes"
        self.a.settle(feed,901)
        r=self.a.report(None,None)
        self.assertEqual(len(r["recent"]),3)
        self.assertTrue(all(q["exited"] is not None and q["pnl"] is not None for q in r["recent"]))
        for k,v in r["lanes"].items():
            self.assertEqual(v["total"],1)
            self.assertEqual(v["open"],0)
            self.assertEqual(v["wins"]+v["losses"]+v["flat"],v["closed"])
            self.assertEqual(r["equity"][k][-1],[v["closed"],v["net"]])

    def test_history_is_bounded_but_progress_includes_all_closed_entries(self):
        self.db.executemany("""INSERT INTO active_v19(lane,market,closes,side,entered,price,entry_fee,kind,
            exited,exit_price,exit_fee,pnl) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            [("trend",f"KXBTC15M-{i}",i*900+900,"UP",i*900+30,5000,0,"setup",i*900+40,5100,0,100) for i in range(201)])
        r=self.a.report(None,None)
        self.assertEqual(len(r["recent"]),90)
        self.assertEqual(r["lanes"]["trend"]["closed"],201)
        self.assertLessEqual(len(r["equity"]["trend"]),162)
        self.assertEqual(r["equity"]["trend"][-1],[201,2.01])
        self.assertEqual(r["equity"]["reversal"],[[0,0.0]])
