import sqlite3
import unittest
from unittest.mock import Mock,patch
from active_round import ActiveRound, features, comparison, audit_market, stake_evidence

def book(ask=5100):
    return {"yes":(ask,2),"no":(10100-ask,2)}

class ActiveTest(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE scalp_outcomes (market TEXT PRIMARY KEY,side TEXT,resolved REAL)")
        self.a=ActiveRound(self.db,version="V20")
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

    def seed_paired(self,lane,kind,managed,held,n=60,mode="managed"):
        for i in range(n):
            # All fixture rounds predate the current test market.
            start=(i-n-1)*900
            self.db.execute("""INSERT INTO active_v19(lane,market,closes,side,entered,price,
                entry_fee,kind,exited,exit_price,exit_fee,pnl,hold,exit_policy)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (lane,f"OLD-{lane}-{i}",start+900,"UP",start+100,5000,0,kind,
                 start+200,5000+managed,0,managed,held,mode))
        self.db.commit()

    def test_policy_requires_distinct_temporal_validation(self):
        self.assertFalse(comparison([(-500,500)]*44)["prefer_hold"])
        self.assertFalse(comparison([(-500,500)]*30+[(-500,-1000)]*15)["prefer_hold"])
        self.assertTrue(comparison([(-500,500)]*45)["prefer_hold"])
        self.assertTrue(comparison([(-500,-600)]*45)["suppress_exploration"])

    def test_learns_only_from_managed_settled_prior_rounds(self):
        self.seed_paired("trend","setup",-500,500)
        self.seed_paired("reversal","exploration",-600,-700)
        self.seed_paired("consensus","setup",-100,1000,mode="hold")
        with patch("active_round.audit_market",return_value=False):
            self.a.learn("KXBTC15M-A",0)
        self.assertEqual(self.a.learning["trend"]["exit_policy"],"hold")
        self.assertFalse(self.a.learning["reversal"]["exploration_allowed"])
        self.assertEqual(self.a.learning["consensus"]["exit"]["markets"],0)
        self.assertEqual(self.a.learning["consensus"]["exit_policy"],"managed")
        # Hold policy and control selection remain fixed throughout a round.
        with patch("active_round.audit_market",return_value=True):
            self.a.learn("KXBTC15M-A",0)
            self.assertEqual(self.a.learning["trend"]["exit_policy"],"hold")
            self.a.learn("KXBTC15M-B",900)
        self.assertEqual(self.a.learning["trend"]["exit_policy"],"managed")
        self.assertTrue(self.a.learning["reversal"]["exploration_allowed"])

    def test_hold_keeps_contract_open_and_reports_new_version(self):
        self.seed_paired("trend","setup",-500,500)
        self.seed_paired("reversal","exploration",-600,-700)
        with patch("active_round.audit_market",return_value=False):
            for i in range(0,202,3):
                self.tick(i,100+i*.03)
            for i in (204,207,210):
                report=self.tick(i,80,1100)
        q=self.db.execute("SELECT * FROM active_v19 WHERE market='KXBTC15M-A' AND lane='trend'").fetchone()
        self.assertEqual(q["policy_version"],"V20")
        self.assertEqual(q["exit_policy"],"hold")
        self.assertIsNone(q["exited"])
        self.assertEqual(report["lanes"]["trend"]["adaptive"]["hold"],1)
        feed=Mock();feed.final.return_value="no"
        self.a.settle(feed,901)
        report=self.a.report(None,None)
        self.assertEqual(report["lanes"]["trend"]["adaptive"]["closed"],1)
        self.assertEqual(report["recent"][0]["reason"],"Official settlement")

    def test_negative_exploration_skips_without_erasing_history(self):
        self.seed_paired("reversal","exploration",-600,-700)
        with patch("active_round.audit_market",return_value=False):
            for i in range(0,361,3):
                report=self.tick(i,100+i*.03)
        lane=report["lanes"]["reversal"]
        self.assertEqual(lane["round_entries"],0)
        self.assertEqual(lane["closed"],60)
        self.assertIn("Exploration skipped",lane["state"])

    def test_migration_preserves_prior_rows_and_default_managed_policy(self):
        self.seed_paired("trend","setup",-500,500,n=1)
        old=self.db.execute("SELECT id,pnl,hold FROM active_v19").fetchone()
        a=ActiveRound(self.db,version="V20")
        new=self.db.execute("SELECT id,pnl,hold,policy_version,exit_policy FROM active_v19").fetchone()
        self.assertEqual(tuple(old),tuple(new)[:3])
        self.assertEqual(tuple(new)[3:],("V19","managed"))

    def test_report_includes_exact_cash_flows_for_recorded_trade(self):
        for i in range(0,361,3):
            report=self.tick(i,100+i*.03)
        q=report["recent"][0]
        self.assertEqual(q["quantity"],1)
        self.assertGreater(q["entry_fee"],0)
        self.assertIsNone(q["exit_fee"])
        self.assertIsNone(q["exit_price"])
        feed=Mock();feed.final.return_value="yes"
        self.a.settle(feed,901)
        report=self.a.report("KXBTC15M-A",None)
        for q in report["recent"]:
            self.assertAlmostEqual(q["exit_price"]-q["exit_fee"]-q["price"]-q["entry_fee"],q["pnl"])
            latest=report["lanes"][q["lane"]]["trade"]
            self.assertEqual(latest["entry_fee"],q["entry_fee"])
            self.assertEqual(latest["exit_price"],q["exit_price"])
            self.assertEqual(latest["exit_fee"],q["exit_fee"])

    def test_stake_evidence_requires_consistent_positive_net_returns(self):
        self.assertEqual(stake_evidence([.5]*44)["stake"],1)
        self.assertEqual(stake_evidence([.5]*30+[-.5]*15)["stake"],1)
        self.assertEqual(stake_evidence([.2]*45)["stake"],2)
        self.assertEqual(stake_evidence([.2]*90)["stake"],5)
        self.assertEqual(stake_evidence([.5,-.55]*45)["stake"],1)

    def test_sized_paper_rows_are_new_only_and_reconcile(self):
        self.seed_paired("trend","setup",1000,1000,n=90)
        prior=self.a.report(None,None)["lanes"]["trend"]
        self.assertEqual(prior["sized"]["closed"],0)
        with patch("traders.decide",return_value=(dict(trend="UP",reversal=None,consensus=None),None)):
            for i in range(0,60,3):
                self.history.append((i,100+i*.03,.51,.50))
                self.a.step(dict(at=i,opened=0,closes=900,market="KXBTC15M-A",btc=100+i*.03,target=100),
                            self.history,{"ready":True},None,book(),True)
        r=self.a.report("KXBTC15M-A",book())
        q=r["lanes"]["trend"]["trade"]
        self.assertEqual(q["paper_stake"],5)
        self.assertEqual(r["lanes"]["trend"]["sized"]["five"],1)
        self.assertEqual(r["lanes"]["trend"]["sized"]["closed"],0)
        feed=Mock();feed.final.return_value="yes"
        self.a.settle(feed,901)
        r=self.a.report(None,None)
        q=next(x for x in r["recent"] if x["market"]=="KXBTC15M-A")
        self.assertAlmostEqual(r["lanes"]["trend"]["sized"]["net"],5*q["pnl"]/(q["price"]+q["entry_fee"]))
        self.assertEqual(r["lanes"]["trend"]["sized"]["spent"],5)
