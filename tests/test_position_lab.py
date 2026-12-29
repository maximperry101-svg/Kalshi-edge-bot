import sqlite3
import unittest
from unittest.mock import Mock
import entry_learning
import position_lab
from active_round import ActiveRound
from unittest.mock import patch

BOOK={"yes":(5100,10),"no":(5000,10)}
F=dict(candle=1,momentum=1,flow=.02,local=1,low=90,high=110,mid=100)
C=dict(regime="rising",raw=.8,proxy=.78,pressure=.4,vol=1)
OPPOSE=dict(candle=-2,momentum=-4,flow=-.03,local=-1,low=90,high=110,mid=100)
BAD=dict(regime="falling",raw=.15,proxy=.20,pressure=-.5,vol=1)
def tick(at=100,market="A",btc=105):
    return dict(at=at,market=market,btc=btc,target=100,opened=0,closes=900,fair_up=.8)

class PositionTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        entry_learning.setup(self.db)
        self.p=position_lab.PositionLab(self.db)
        self.db.execute("INSERT INTO active_v21_observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            ("trend","A","setup",900,100,"UP",5200,200,"research only",0,None,None))
        self.p.capture(tick(),[],BOOK,F,"trend","setup","UP",5400,C)

    def test_supporting_pattern_holds_despite_loss(self):
        quote={"yes":(4100,10),"no":(6000,10)}
        for t in (200,203,206):
            self.p.step(tick(t),[],quote,F,{},C)
        self.assertEqual(self.p.live["trend"]["status"],"Holding · supporting")
        self.assertFalse(self.p.receipt("trend","A","setup")["early"])

    def test_confirmed_exit_then_matched_settlement(self):
        self.p.step(tick(130),[],BOOK,OPPOSE,{"trend":"DOWN"},BAD)
        self.assertFalse(self.p.pending)
        self.p.step(tick(200),[],BOOK,OPPOSE,{"trend":"DOWN"},BAD)
        self.assertFalse(self.p.receipt("trend","A","setup")["early"])
        self.p.step(tick(203),[],BOOK,OPPOSE,{"trend":"DOWN"},BAD)
        r=self.p.receipt("trend","A","setup")
        self.assertTrue(r["early"])
        self.assertEqual(r["exited"],203)
        self.assertEqual(self.p.report("A")["overall"]["settled"],0)
        self.db.execute("UPDATE active_v21_observations SET resolved=901,pnl=-5400")
        report=self.p.report("A")["overall"]
        self.assertEqual(report["hold_net"],-.54)
        self.assertEqual(report["managed_net"],r["managed_net"])
        self.assertEqual(report["improved"],1)
        self.assertEqual(report["screened"],1)
        self.assertEqual(report["screened_hold"],-.54)

    def test_gap_and_recovery_cancel_confirmation(self):
        for t in (200,220):
            self.p.step(tick(t),[],BOOK,OPPOSE,{},BAD)
        self.assertFalse(self.p.receipt("trend","A","setup")["early"])
        self.p.step(tick(223),[],BOOK,F,{},C)
        self.assertFalse(self.p.pending)
        self.p.reset()
        self.assertEqual(self.p.report("A")["live"],{})

    def test_hard_adverse_trigger_without_normal_hold_delay(self):
        book={"yes":(1500,10),"no":(8600,10)}
        self.p.step(tick(103),[],book,F,{},C)
        self.p.step(tick(106),[],book,F,{},C)
        self.assertEqual(self.p.receipt("trend","A","setup")["reason"],"Hard adverse move")

    def test_side_pressure_and_missing_forecast(self):
        r=self.db.execute("SELECT * FROM active_v21_observations").fetchone()
        row=dict(r);row.update(lane="trend",anchor=105,side="DOWN")
        a=position_lab.assess(row,tick(200),F,None,dict(C,proxy=None), (5000,4900,100,-600))
        self.assertIsNone(a["reason"])
        self.assertIsNone(a["forecast"])
        self.assertEqual(a["book_pressure"],-.4)
        self.assertEqual(a["strike_gap"],-5)

    def test_active_round_integration_without_changing_observation(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE scalp_outcomes(market TEXT PRIMARY KEY,side TEXT,resolved REAL)")
        a=ActiveRound(db)
        history=[]
        for at in range(0,361,3):
            t=tick(at,btc=100+at*.03)
            history.append((at,t["btc"],.51,.5))
            with patch("traders.decide",return_value=(dict(trend="UP",reversal=None,consensus=None),None)):
                a.step(t,history,{"ready":True},None,BOOK,True)
        report=a.report("A",BOOK)
        self.assertGreater(report["position_lab"]["overall"]["captured"],0)
        self.assertEqual(report["position_lab"]["overall"]["settled"],0)
        feed=Mock();feed.final.return_value="yes"
        a.settle(feed,901)
        report=a.report(None,None)
        self.assertEqual(report["position_lab"]["overall"]["captured"],report["position_lab"]["overall"]["settled"])
        self.assertEqual(sum(l["closed"] for l in report["lanes"].values()),0)
