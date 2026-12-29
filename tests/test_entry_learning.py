import sqlite3
import unittest
from unittest.mock import Mock, patch

from active_round import ActiveRound
from entry_learning import evidence, approve, historical, replay
from execution_adapter import EXECUTOR

class EntryLearningTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE scalp_outcomes(market TEXT PRIMARY KEY,side TEXT,resolved REAL)")
        self.a=ActiveRound(self.db)
        self.history=[]

    def seed(self,lane="trend",kind="setup",n=60,wins=True,price=5200):
        cost=price+100
        for i in range(n):
            closes=(i-n-1)*900
            hold=(10000 if wins else 0)-cost
            self.db.execute("""INSERT INTO active_v19(lane,market,closes,side,entered,price,entry_fee,kind,
                exited,exit_price,exit_fee,pnl,hold)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (lane,f"old-{lane}-{i}",closes,"UP",closes-600,price,100,kind,closes,10000 if wins else 0,0,hold,hold))
        self.db.commit()

    def ticks(self,end=360,vote=None,ask=5100):
        for at in range(0,end+1,3):
            btc=100+at*.03
            self.history.append((at,btc,ask/10000,(10100-ask)/10000))
            tick=dict(at=at,opened=0,closes=900,market="new",btc=btc,target=100)
            with patch("traders.decide",return_value=(dict(trend=vote,reversal=None,consensus=None),None)):
                self.a.step(tick,self.history,{"ready":True},None,{"yes":(ask,2),"no":(10100-ask,2)},True)

    def test_temporal_gate(self):
        self.assertFalse(approve(evidence([(5000,5000)]*44),5000))
        self.assertFalse(approve(evidence([(5000,5000)]*45+[(5000,-5000)]*25),5000))
        self.assertTrue(approve(evidence([(5000,5000)]*60),5000))
        self.assertFalse(approve(evidence([(5000,5000)]*60),9700))
        self.assertFalse(approve(evidence([(5000,5000),(5000,-5000)]*40),5000))

    def test_unqualified_and_exploratory_observed_not_scored(self):
        self.ticks(vote="UP")
        r=self.a.report("new",None)
        self.assertEqual(sum(q["closed"]+q["open"] for q in r["lanes"].values()),0)
        self.assertEqual(sum(q["research"]["observed"] for q in r["lanes"].values()),3)
        self.assertEqual(len(r["research_recent"]),3)
        self.assertTrue(all(q["pnl"] is None and q["research"] for q in r["research_recent"]))
        feed=Mock();feed.final.return_value="yes"
        self.a.settle(feed,901);self.a.settle(feed,902)
        self.assertEqual(feed.final.call_count,1)
        settled=self.a.report("new",None)
        for q in settled["research_recent"]:
            self.assertEqual(q["exit_price"],1 if q["side"]=="UP" else 0)
            self.assertAlmostEqual(q["pnl"],q["exit_price"]-q["price"]-q["entry_fee"])
            b=settled["lanes"][q["lane"]]["research"]["practice"]
            self.assertEqual(b["wins"]+b["losses"]+b["flat"],b["settled"])
            self.assertAlmostEqual(b["net"],q["pnl"])
            self.assertEqual(settled["research_equity"][q["lane"]][-1],[1,b["net"]])
        self.assertEqual(self.db.execute("SELECT count(pnl) FROM active_v21_observations").fetchone()[0],3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM active_v19").fetchone()[0],0)
        self.assertEqual(historical(self.db,"trend",900),{})
        self.assertEqual(historical(self.db,"trend",1800)[("setup",1)]["markets"],1)

    def test_legacy_evidence_qualifies_once_and_keeps_old_data(self):
        self.seed()
        self.ticks(vote="UP")
        r=self.a.report("new",None)
        a=r["lanes"]["trend"]
        self.assertEqual(a["round_entries"],1)
        self.assertEqual(a["trade"]["policy_version"],"V21")
        self.assertEqual(a["trade"]["exit_policy"],"hold")
        self.assertEqual(a["trade"]["paper_stake"],1)
        self.assertEqual(a["research"]["qualified"],1)
        self.assertEqual(a["research"]["practice"]["observed"],0)
        self.assertFalse(any(q["lane"]=="trend" for q in r["research_recent"]))
        self.assertEqual(a["closed"],60)
        feed=Mock();feed.final.return_value="no"
        self.a.settle(feed,901)
        r=self.a.report(None,None)
        self.assertEqual(r["lanes"]["trend"]["adaptive"]["closed"],1)
        self.assertAlmostEqual(r["lanes"]["trend"]["adaptive"]["net"],-sum(EXECUTOR.fill(5100))/10000)
        self.assertEqual(historical(self.db,"trend",1800)[("setup",1)]["markets"],61)
        self.assertEqual(r["lanes"]["trend"]["closed"],61)
        self.assertEqual(r["version_equity"]["trend"][-1],[1,r["lanes"]["trend"]["adaptive"]["net"]])
        result=replay(self.db,"trend",1800)
        self.assertEqual(result["markets"],60)
        self.assertGreater(result["qualified"],0)
        self.assertLess(result["qualified"],60)
        self.assertGreater(result["qualified_net"],0)

    def test_losing_or_wrong_lane_and_price_band_do_not_qualify(self):
        self.seed(wins=False)
        self.seed(lane="reversal",wins=True)
        self.ticks(vote="UP")
        self.assertEqual(self.a.report("new",None)["lanes"]["trend"]["round_entries"],0)
        self.assertEqual(self.db.execute("SELECT decision FROM active_v21_observations WHERE lane='trend'").fetchone()[0],"no validated edge")

    def test_exploration_not_scored_even_with_positive_history(self):
        self.seed(kind="exploration")
        self.ticks()
        self.assertEqual(self.a.report("new",None)["lanes"]["trend"]["round_entries"],0)

if __name__=="__main__":
    unittest.main()
