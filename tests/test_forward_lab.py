import sqlite3
import unittest
from unittest.mock import Mock

import forward_lab as f
import scalps
import team

Q = {"yes":(5100,2),"no":(5000,2)}
W = ("KXBTC15M-A",1000,1900)
R = dict(ready=True,reason="Estimated move does not cover costs",flow=.02,
         votes=dict(trend="UP",reversal=None,consensus=None),
         practice=.57,reference=.57,prior=.57)


class LabTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scalps.setup(self.db)
        self.lab = f.Lab(self.db)
        self.feed = Mock()
        self.feed.final.return_value = None
        team.score_holds(self.db,self.feed,1000,True)

    def tick(self, at, q=Q, read=R, window=W):
        self.lab.tick(window,49000,[(at-66,49000,.48),(at-6,49003,.49),
                                    (at,49010,.505)],read,q)

    def rows(self):
        return self.db.execute("SELECT * FROM forward_v1 WHERE lane='consensus'").fetchall()

    def test_more_team_coverage_but_no_duplicate_or_original_fills(self):
        self.tick(1100)
        self.assertFalse(self.rows())
        self.tick(1103)
        self.tick(1106)
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.rows()[0]["price"],5200)
        self.assertEqual(self.db.execute("SELECT count(*) FROM scalps").fetchone()[0],0)
        self.assertEqual(self.lab.report()["trial"]["Team trial qualified"],3)

    def test_reset_and_depth(self):
        self.tick(1100)
        self.lab = f.Lab(self.db)
        self.tick(1103)
        self.tick(1112)
        self.tick(1115,dict(Q,yes=(5100,.9)))
        self.tick(1118)
        self.tick(1121,dict(yes=(5100,2),no=(5200,2)))
        self.tick(1124)
        self.tick(1124)
        self.tick(1127)
        self.assertFalse(self.rows())

    def test_retest_requires_prior_support_or_resistance(self):
        for sign,side in [(1,"UP"),(-1,"DOWN")]:
            read=dict(R,flow=sign*.02,votes=dict(trend=None,reversal=side))
            pts=[(0,100,.5),(32,100+sign*12,.5),(60,100,.5),(67,100+sign*6,.5)]
            self.assertEqual(f.signals(pts,read,Q)[0]["reversal"],side)
            self.assertIsNone(f.signals(pts[1:],read,Q)[0]["reversal"])

    def test_exits_require_new_quote_and_final_outcome(self):
        self.tick(1100)
        self.tick(1103)
        self.tick(1106,dict(yes=(6700,2),no=(3400,2)))
        self.assertIsNone(self.rows()[0]["quick"])
        self.lab = f.Lab(self.db)
        self.tick(1109,dict(yes=(6300,2),no=(3800,2)))
        profit=6100-5200-f.fee(5200)-f.fee(6100)
        self.assertEqual(self.rows()[0]["quick"],profit)
        team.score_holds(self.db,self.feed,1905,True)
        self.lab.settle(1905)
        self.assertEqual(self.lab.totals["consensus"]["n"],0)
        self.feed.final.return_value="no"
        team.score_holds(self.db,self.feed,1920,True)
        self.lab.settle(1920)
        self.lab.settle(1923)
        a=self.lab.totals["consensus"]
        self.assertEqual((a["n"],a["selected"],a["quick"],a["hold"]),
                         (1,0,profit/10000,(-5200-f.fee(5200))/10000))

    def test_missing_exit_uses_final(self):
        self.tick(1100)
        self.tick(1103)
        self.feed.final.return_value="yes"
        team.score_holds(self.db,self.feed,1901,True)
        self.lab.settle(1901)
        a=self.lab.totals["consensus"]
        self.assertEqual(a["quick"],a["hold"])
        self.assertGreater(a["hold"],0)

    def test_selector_noisy_and_negative_samples(self):
        self.assertEqual(f.choose([(1,2)]*19),"observe")
        self.assertEqual(f.choose([(1,2)]*20),"hold")
        self.assertEqual(f.choose([(2,1)]*20),"quick")
        self.assertEqual(f.choose([(-1,-2)]*20),"skip")
        self.assertEqual(f.choose([(500,-1),(-490,-1)]*10),"skip")

    def test_frozen_policy_and_post_training_totals(self):
        for i in range(21):
            self.db.execute("""INSERT INTO forward_v1
             (lane,market,closes,quick,hold,resolved,policy)
             VALUES('consensus',?,?,?,?,?,'observe')""",
             (str(i),900-i*900,500,100,1104 if i==20 else 990))
        self.lab.refresh()
        self.tick(1100)
        self.tick(1103)
        a=self.db.execute("SELECT * FROM forward_v1 WHERE market=? AND lane='consensus'",(W[0],)).fetchone()
        self.assertEqual((a["trained"],a["policy"]),(20,"quick"))
        self.feed.final.return_value="no"
        team.score_holds(self.db,self.feed,1901,True)
        self.lab.settle(1901)
        b=f.Lab(self.db).totals["consensus"]
        self.assertEqual((b["selected"],b["wins"]),(1,0))
        self.assertEqual(b["net"],b["benchmark_quick"])

    def test_trial_loss_cap(self):
        self.db.execute("""INSERT INTO forward_v1(lane,market,closes,quick,hold,resolved,policy)
         VALUES('consensus','old',900,-199900,0,901,'observe')""")
        self.lab.refresh()
        self.tick(1100)
        self.tick(1103)
        self.assertEqual(self.lab.state["consensus"],"Trial loss limit")
