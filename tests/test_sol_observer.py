import sqlite3
import unittest
from unittest.mock import Mock
from sol_observer import Observer,DELAY

T=1800000000
class SolObserverTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.ob=Observer(self.db)
        self.window=("KXSOL15M-TEST",T,T+900)

    def sample(self, sec, price, window=None, age=0):
        self.ob.observe(window or self.window,60,T+sec,dict(a=price,b=price,c=price),T+sec+age)

    def test_fixed_minute_and_delay(self):
        self.sample(2,60)
        self.sample(300,61)
        self.sample(303,59) # first valid observation immutable
        self.sample(600,59)
        self.sample(611,61) # outside window
        self.sample(720,61,age=4)
        self.sample(120,61,window=("KXBTC15M-TEST",T,T+900))
        feed=Mock();feed.final.return_value="yes"
        self.ob.settle(feed,T+899)
        feed.final.assert_not_called()
        self.ob.settle(feed,T+901)
        self.assertEqual(self.ob.report(T+901+DELAY-1)["settled_rounds"],0)
        r=self.ob.report(T+901+DELAY)
        self.assertEqual(r["settled_rounds"],1)
        self.assertEqual(r["minutes"]["5"]["line_matches"],1)
        self.assertEqual(r["minutes"]["10"]["line_matches"],0)
        self.assertEqual(r["minutes"]["5"]["movement_matches"],1)
        self.assertEqual(r["minutes"]["12"]["observed"],0)
        self.assertEqual(r["paired"],dict(rounds=1,five_matches=1,ten_matches=0))
        self.assertNotIn("KXSOL",str(r))

    def test_no_open_is_not_movement_and_missing_settlement_retries(self):
        self.sample(300,61)
        feed=Mock();feed.final.return_value=None
        self.ob.settle(feed,T+1000)
        self.assertEqual(self.ob.report(T+1000+DELAY)["settled_rounds"],0)
        feed.final.return_value="no"
        self.ob.settle(feed,T+1060)
        r=self.ob.report(T+1060+DELAY)
        self.assertEqual(r["minutes"]["5"]["observed"],1)
        self.assertEqual(r["minutes"]["5"]["moved"],0)
        self.assertEqual(r["paired"]["rounds"],0)

    def test_restart_and_ties(self):
        self.sample(1,60)
        self.ob=Observer(self.db)
        self.sample(300,60)
        feed=Mock();feed.final.return_value="yes"
        self.ob.settle(feed,T+1000)
        r=self.ob.report(T+1000+DELAY)
        self.assertEqual(r["minutes"]["5"]["equal"],1)
        self.assertEqual(r["minutes"]["5"]["flat"],1)
        self.assertEqual(r["minutes"]["5"]["line_matches"],0)

    def test_matched_false_starts_and_daily_aggregate(self):
        # Four kinds of paired outcomes, plus a missing checkpoint.
        examples=[(61,61,"yes"),(61,59,"yes"),(59,61,"yes"),(59,59,"yes")]
        for i,(p,q,outcome) in enumerate(examples*3):
            start=T+i*900
            w=("KXSOL15M-"+str(i),start,start+900)
            for minute,spot in [(0,60),(5,p),(10,q)]:
                at=start+minute*60
                self.ob.observe(w,60,at,dict(a=spot,b=spot,c=spot),at)
            feed=Mock();feed.final.return_value=outcome
            self.ob.settle(feed,start+901)
        r=self.ob.report(T+12*900+DELAY+2)
        v=r["validation"]
        self.assertEqual(r["paired"],dict(rounds=12,five_matches=6,ten_matches=6))
        self.assertEqual([v[k] for k in ("both","five_only","ten_only","neither")],[3,3,3,3])
        self.assertEqual(v["movement_rounds"],12)
        self.assertEqual(v["majority"],12)
        self.assertEqual(len(v["days"]),1)
        self.assertEqual(v["days"][0]["rounds"],12)
        self.assertNotIn("KXSOL",str(r))

    def test_live_progress_is_metadata_only_and_round_specific(self):
        self.sample(2,60)
        self.sample(302,61)
        p=self.ob.progress(self.window,60,T+310,T+310)
        self.assertEqual(p["slots"],[0,5])
        self.assertEqual(p["last_at"],T+302)
        self.assertNotIn("spot",p)
        self.assertNotIn("side",p)
        self.assertIsNone(self.ob.progress(self.window,61,T+310,T+310))
        self.assertIsNone(self.ob.progress(self.window,60,T+310,T+314))
        self.assertIsNone(self.ob.progress(self.window,60,T+900,T+900))
        w=("KXSOL15M-NEXT",T+900,T+1800)
        self.assertEqual(self.ob.progress(w,60,T+900,T+900)["slots"],[])

    def test_virtual_checkpoints_paper_only_fresh_and_immutable(self):
        book={"yes":(5200,5),"no":(4900,5)}
        self.sample(300,61)
        self.assertFalse(self.ob.paper_checkpoint(self.window,60,T+300,book,T+295,T+300))
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+300,book,T+300,T+300))
        self.assertFalse(self.ob.paper_checkpoint(self.window,60,T+300,book,T+300,T+300))
        self.sample(600,59)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+600,book,T+600,T+600))
        p=self.ob.progress(self.window,60,T+600,T+600)
        self.assertEqual(p["virtual_entries"],[dict(minute=5,entered=T+300),dict(minute=10,entered=T+600)])
        self.assertNotIn("side",str(p["virtual_entries"]))
        f=Mock();f.final.return_value="yes"
        self.ob.settle(f,T+901)
        self.assertEqual(self.ob.report(T+900+DELAY)["paper"]["5"]["closed"],0)
        r=self.ob.report(T+901+DELAY)
        self.assertEqual(r["paper"]["5"]["wins"],1)
        self.assertEqual(r["paper"]["10"]["wins"],0)
        self.assertGreater(r["paper"]["5"]["net"],0)
        self.assertLess(r["paper"]["10"]["net"],0)

    def test_scalp_short_virtual_exit_and_missing_result(self):
        book={"yes":(5200,5),"no":(4900,5)}
        self.sample(300,61)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+300,book,T+300,T+300))
        self.assertEqual(self.ob.scalp_step(self.window,60,T+359,book,T+359,T+359),0)
        self.assertEqual(self.ob.scalp_step(self.window,60,T+360,book,T+355,T+360),0)
        sale={"yes":(6200,5),"no":(3900,5)}
        self.assertEqual(self.ob.scalp_step(self.window,60,T+360,sale,T+360,T+360),1)
        self.assertEqual(self.ob.scalp_step(self.window,60,T+361,sale,T+361,T+361),0)
        self.sample(600,59)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+600,book,T+600,T+600))
        self.assertEqual(self.ob.scalp_step(self.window,60,T+676,sale,T+676,T+676),0)
        p=self.ob.progress(self.window,60,T+677,T+677)
        self.assertEqual(p["scalp_entries"][0]["exited"],T+360)
        self.assertIsNone(p["scalp_entries"][1]["exited"])
        self.assertNotIn("side",str(p["virtual_entries"]))
        f=Mock();f.final.return_value="yes"
        self.ob.settle(f,T+901)
        self.assertEqual(self.ob.report(T+900+DELAY)["scalp"]["closed"],0)
        r=self.ob.report(T+901+DELAY)["scalp"]
        self.assertEqual((r["eligible"],r["closed"],r["wins"],r["missing"]),(2,1,1,1))
        self.assertGreater(r["net"],0)

    def test_scalp_history_receipt_is_preserved_until_official_settlement(self):
        book={"yes":(5200,5),"no":(4900,5)}
        self.sample(300,61)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+300,book,T+300,T+300))
        self.assertEqual(self.ob.scalp_step(self.window,60,T+360,book,T+360,T+360),1)
        p=self.ob.report(T+361)["scalp_history"]
        self.assertEqual(len(p),1)
        self.assertEqual((p[0]["minute"],p[0]["entered"],p[0]["exited"]),(5,T+300,T+360))
        self.assertEqual(p[0]["receipt"]["side"],"UP")
        self.assertEqual(p[0]["receipt"]["fill"],.53)
        self.assertGreater(p[0]["receipt"]["exit_fill"],0)
        self.assertNotIn("evaluated",p[0])
        self.assertEqual(self.ob.progress(self.window,60,T+361,T+361)["scalp_entries"][0]["receipt"],p[0]["receipt"])
        f=Mock();f.final.return_value="yes"
        self.ob.settle(f,T+901)
        self.assertNotIn("evaluated",self.ob.report(T+900)["scalp_history"][0])
        self.assertEqual(self.ob.report(T+901)["scalp_history"][0]["evaluated"]["side"],"UP")
        self.assertEqual(self.ob.report(T+901)["scalp"]["closed"],0)

    def test_retry_later_fresh_quote_inside_checkpoint_only(self):
        self.sample(300,61)
        self.assertFalse(self.ob.paper_checkpoint(self.window,60,T+300,None,None,T+300))
        book={"yes":(5200,5),"no":(4900,5)}
        self.assertFalse(self.ob.paper_checkpoint(self.window,60,T+304,book,T+299,T+304))
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+306,book,T+306,T+306))
        # Trade time is the real valid quote, not the earlier observation.
        p=self.ob.progress(self.window,60,T+307,T+307)
        self.assertEqual(p["scalp_entries"][0]["entered"],T+306)
        self.assertFalse(self.ob.paper_checkpoint(self.window,60,T+309,book,T+309,T+309))
        self.sample(600,59)
        self.assertFalse(self.ob.paper_checkpoint(self.window,60,T+611,book,T+611,T+611))
        self.assertEqual(self.ob.progress(self.window,60,T+612,T+612)["virtual_entries"][0]["entered"],T+306)

    def test_adaptive_scap_uses_only_past_peak_and_real_quotes(self):
        entry={"yes":(5200,5),"no":(4900,5)}
        peak={"yes":(6500,5),"no":(3600,5)}
        retreat={"yes":(6200,5),"no":(3900,5)}
        self.sample(300,61)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+300,entry,T+300,T+300))
        self.assertEqual(self.ob.adaptive_step(self.window,60,T+320,peak,T+320,T+320),0)
        self.assertEqual(self.ob.adaptive_step(self.window,60,T+350,retreat,T+350,T+350),0)
        self.assertEqual(self.ob.adaptive_step(self.window,60,T+362,retreat,T+362,T+362),1)
        self.assertEqual(self.ob.adaptive_step(self.window,60,T+363,peak,T+363,T+363),0)
        p=self.ob.progress(self.window,60,T+364,T+364)["adaptive_entries"][0]
        self.assertEqual(p["exited"],T+362)
        self.assertNotIn("side",p)
        self.assertEqual(self.ob.scalp_step(self.window,60,T+364,retreat,T+364,T+364),1)
        f=Mock();f.final.return_value="yes";self.ob.settle(f,T+901)
        self.assertEqual(self.ob.report(T+901)["adaptive"]["paired"],0)
        r=self.ob.report(T+901+DELAY)["adaptive"]
        self.assertEqual(r["paired"],1)
        self.assertAlmostEqual(r["adaptive_net"],r["fixed_net"])

    def test_adaptive_time_cap_before_contract_expiry(self):
        book={"yes":(5200,5),"no":(4900,5)}
        self.sample(600,59)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+600,book,T+600,T+600))
        self.assertEqual(self.ob.adaptive_step(self.window,60,T+884,book,T+884,T+884),0)
        self.assertEqual(self.ob.adaptive_step(self.window,60,T+886,book,T+886,T+886),1)
        self.assertEqual(self.ob.progress(self.window,60,T+887,T+887)["adaptive_entries"][0]["exited"],T+886)

    def test_open_virtual_receipts_only_come_from_recorded_ledger(self):
        book={"yes":(5200,5),"no":(4900,5)}
        self.sample(300,61)
        self.assertTrue(self.ob.paper_checkpoint(self.window,60,T+300,book,T+300,T+300))
        p=self.ob.progress(self.window,60,T+310,T+310)
        for k in ("scalp_entries","adaptive_entries"):
            self.assertEqual(p[k][0]["receipt"]["side"],"UP")
            self.assertEqual(p[k][0]["receipt"]["fill"],.53)
            self.assertGreater(p[k][0]["receipt"]["cost"],.53)
        self.assertNotIn("receipt",self.ob.progress(self.window,60,T+376,T+376)["scalp_entries"][0])
        self.assertIsNone(self.ob.progress(("KXSOL15M-OTHER",T,T+900),60,T+310,T+314))
