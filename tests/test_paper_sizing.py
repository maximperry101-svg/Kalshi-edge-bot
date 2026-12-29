import sqlite3
import unittest
import entry_learning
import paper_sizing

class SizingTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        entry_learning.setup(self.db)
        paper_sizing.setup(self.db)

    def observation(self,lane,market,kind="setup",side="UP",entered=100,closes=900,resolved=None,pnl=None):
        self.db.execute("INSERT INTO active_v21_observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (lane,market,kind,closes,entered,side,5100,200,"research only",0,resolved,pnl))

    def test_matched_receipt_and_duplicate(self):
        self.observation("trend","A")
        tick=dict(market="A",opened=0,at=100,fair_up=.9)
        paper_sizing.capture(self.db,tick,"trend","setup","UP",5100,200)
        paper_sizing.capture(self.db,tick,"trend","exploration","UP",5100,200)
        self.db.execute("UPDATE active_v21_observations SET resolved=901,pnl=4700")
        r=paper_sizing.receipt(self.db,"trend","A","setup")
        self.assertEqual(r["budget"],1)
        self.assertEqual(r["variable"],dict(quantity=1,paid=.53,payout=1,net=.47))
        self.assertEqual(paper_sizing.report(self.db)["overall"]["opportunities"],1)

    def test_tiers_and_skip(self):
        for n,expected in [(10,1),(60,2),(90,5)]:
            stats=entry_learning.evidence([(5300,4700)]*n)
            self.assertEqual(paper_sizing.choose(stats,5300,"setup",.9)[0],expected)
        self.assertEqual(paper_sizing.choose(entry_learning.evidence([(5300,-5300)]*90),5300,"setup",.9)[0],0)
        self.assertEqual(paper_sizing.choose(entry_learning.evidence([(5300,4700)]*90),5300,"exploration",.9)[0],1)

    def test_no_future_or_cross_lane_and_shared_cap(self):
        for i in range(90):
            self.observation("trend",str(i),entered=i*900,closes=i*900+800,resolved=i*900+850,pnl=4700)
        self.observation("trend","future",entered=1,closes=2,resolved=999999,pnl=-5300)
        t=dict(market="A",opened=100000,at=100100,fair_up=.95)
        for lane in ("trend","reversal","consensus"):
            self.observation(lane,"A",entered=t["at"],closes=100900)
            paper_sizing.capture(self.db,t,lane,"setup","UP",5100,200)
        r=paper_sizing.receipt(self.db,"trend","A","setup")
        self.assertEqual((r["samples"],r["budget"],r["variable"]["quantity"]),(90,5,9))
        self.assertEqual(paper_sizing.receipt(self.db,"reversal","A","setup")["budget"],0)
        self.assertEqual(paper_sizing.report(self.db)["overall"]["sizes"],{"0":2,"1":0,"2":0,"5":1})
