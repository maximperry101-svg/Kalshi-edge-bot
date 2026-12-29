import sqlite3
import unittest
from unittest.mock import Mock
from research_team import ResearchTeam, BLOCK, regime, average_forecast
from active_round import ActiveRound

def sample(opened=0, market="A", raw=.75, seconds=303):
    at=opened+seconds
    tick=dict(market=market,opened=opened,closes=opened+900,at=at,
              fair_up=raw,btc=49100,target=49090,yes_ask=.50,no_ask=.51)
    points=[(t,t-at+49100,.50,.51) for t in range(at-120,at+1,3)]
    return tick,points

class TeamTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.brain=ResearchTeam(self.db)

    def test_fixed_checkpoint_idempotence_and_official_settlement(self):
        t,h=sample(seconds=290)
        self.assertFalse(self.brain.capture(t,h,"forecast"))
        t,h=sample()
        self.assertTrue(self.brain.capture(t,h,"forecast"))
        self.assertFalse(self.brain.capture(t,h,"forecast"))
        self.brain.resolve("A","UP",899)
        self.assertEqual(self.brain.report()["forecasts"],0)
        self.brain.resolve("A","UP",901)
        self.brain.resolve("A","DOWN",902)
        self.assertEqual(self.brain.report()["forecasts"],1)
        self.assertAlmostEqual(self.brain.report()["forecast_scores"]["raw"],.0625)

    def test_lanes_and_paired_outcomes_without_repeat_entries(self):
        t,h=sample(raw=.8)
        self.assertTrue(self.brain.capture(t,h,"trend","UP",5200))
        self.assertFalse(self.brain.capture(t,h,"trend","DOWN",4200))
        self.assertTrue(self.brain.capture(t,h,"reversal","DOWN",4200))
        self.brain.resolve("A","UP",902)
        r=self.brain.report()
        self.assertEqual(r["settled_markets"],1)
        self.assertEqual(r["lanes"]["trend"]["arms"]["baseline"]["net"],.48)
        self.assertEqual(r["lanes"]["trend"]["arms"]["regime"]["accepted"],1)
        self.assertEqual(r["lanes"]["reversal"]["arms"]["baseline"]["net"],-.42)
        self.assertEqual(r["lanes"]["reversal"]["arms"]["forecast"]["accepted"],0)

    def test_frozen_calibration_excludes_late_and_same_block_results(self):
        for i in range(13):
            t,h=sample(i*900,str(i),.75)
            self.brain.capture(t,h,"forecast")
            self.brain.resolve(str(i),"DOWN",t["closes"]+2 if i<12 else BLOCK+10)
        t,h=sample(BLOCK,"next",.75)
        self.brain.capture(t,h,"forecast")
        row=self.db.execute("SELECT fit_count,calibrated FROM research_v22 WHERE market='next'").fetchone()
        self.assertEqual(row["fit_count"],12)
        self.assertAlmostEqual(row["calibrated"],.75-9/32)
        t,h=sample(BLOCK+900,"next2",.75)
        self.brain.capture(t,h,"forecast")
        self.assertEqual(self.db.execute("SELECT fit_count FROM research_v22 WHERE market='next2'").fetchone()[0],12)
        self.brain.resolve("next","UP",BLOCK+901)
        self.assertEqual(self.brain.report()["validation_forecasts"],1)

    def test_gap_and_future_samples_not_used(self):
        t,h=sample()
        self.assertEqual(regime(h,t["at"])[0],"rising")
        self.assertEqual(regime(h[:20]+h[25:],t["at"])[0],"unknown")
        self.assertEqual(regime(h+[(t["at"]+3,1,.5,.51)],t["at"]),regime(h,t["at"]))
        self.assertGreater(average_forecast(t,2),.5)

    def test_v22_only_market_is_settled_by_existing_engine(self):
        self.db.execute("CREATE TABLE scalp_outcomes(market TEXT PRIMARY KEY,side TEXT,resolved REAL)")
        a=ActiveRound(self.db)
        t,h=sample()
        a.brain.capture(t,h,"forecast")
        f=Mock();f.final.return_value="yes"
        a.settle(f,901)
        self.assertEqual(a.report(None,None)["brain"]["forecasts"],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM active_v19").fetchone()[0],0)
        f.final.assert_called_once_with("A")

    def test_restart_preserves_origin_and_history(self):
        t,h=sample()
        self.brain.capture(t,h,"forecast")
        self.brain.resolve("A","UP",901)
        b=ResearchTeam(self.db)
        self.assertEqual(b.report()["settled_markets"],1)
        t,h=sample(BLOCK,"B")
        self.assertTrue(b.capture(t,h,"forecast"))
        self.assertEqual(b.report()["block"],2)
