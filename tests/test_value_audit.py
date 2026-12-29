import sqlite3
from unittest import TestCase
from unittest.mock import Mock

import forecast_audit as audit
import value_audit as value

T = 1798249500

class ValueStudy(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        audit.setup(self.db)

    def observation(self,i=0,p=.72,y=7200,n=2900):
        start=T+i*900
        tick=dict(market=f"KXBTC15M-E1-{i}",opened=start,closes=start+900,at=start+302,
                  yes_ask=y/10000,no_ask=n/10000,feeds={"a":1,"b":2,"c":3})
        stats=dict(ready=True,reference=p,practice=p,prior=p)
        return audit.sample(tick,stats),tick

    def test_quote_cost_gate_and_depth(self):
        item,tick=self.observation()
        self.assertEqual(value.quotes(tick,{"yes":(7200,2),"no":(2900,1)}),(7200,2900))
        for book in (None,{"yes":(7200,.9),"no":(2900,1)},
                     {"yes":(7100,1),"no":(2900,1)},{"yes":(7200,1),"no":(2900,float("nan"))}):
            self.assertIsNone(value.quotes(tick,book))
        audit.record(self.db,item,(7200,2900))
        y,n=self.db.execute("SELECT yes_cost,no_cost FROM value_audit_e1").fetchone()
        self.assertGreater(y,7300)
        self.assertGreater(n,3000)
        self.assertEqual(value.candidate(.45,y,n)[0],0)
        self.assertLess(value.candidate(.72,y,n)[1],.04)

    def test_original_sample_preserved_and_pnl_only_after_official_result(self):
        item,tick=self.observation(p=.6,y=2000,n=8100)
        self.assertTrue(audit.record(self.db,item,(2000,8100)))
        self.assertFalse(audit.record(self.db,item,(3000,7100)))
        report=value.report(self.db)
        self.assertEqual((report["captured"],report["settled"]),(1,0))
        feed=Mock();feed.final.return_value="yes"
        audit.resolve(self.db,feed,T+899)
        self.assertEqual(value.report(self.db)["settled"],0)
        audit.resolve(self.db,feed,T+900)
        r=value.report(self.db)
        self.assertEqual(r["arms"]["raw_edge"]["trades"],1)
        self.assertEqual(r["arms"]["favorite"]["wins"],0)
        cost=self.db.execute("SELECT yes_cost FROM value_audit_e1").fetchone()[0]
        self.assertAlmostEqual(r["arms"]["raw_edge"]["net"],1-cost/10000)
        self.assertEqual(r["bands"]["under32"]["trades"],1)
        self.assertEqual(r["validation"],0)
        self.assertEqual(feed.final.call_count,1)

    def test_rejected_results_not_counted_as_break_even(self):
        for i in range(2):
            item,_=self.observation(i)
            audit.record(self.db,item,(7200,2900))
        feed=Mock();feed.final.side_effect=["yes","no"]
        audit.resolve(self.db,feed,T+1800)
        r=value.report(self.db)
        self.assertEqual(r["arms"]["raw_edge"]["trades"],0)
        self.assertEqual(r["arms"]["raw_edge"]["net"],0)
        self.assertEqual(r["rejected"]["count"],2)
        self.assertEqual(r["rejected"]["missed_wins"],1)
        self.assertEqual(r["rejected"]["avoided_losses"],1)
        self.assertAlmostEqual(r["rejected"]["net_if_taken"],r["arms"]["raw_always"]["net"])

    def test_calibration_excludes_late_results_and_freezes_forward_estimate(self):
        for i in range(26):
            item,_=self.observation(i)
            audit.record(self.db,item)
            self.db.execute("UPDATE forecast_observations SET outcome=0,resolved=? WHERE market=?",
                            (item[2] if i<25 else T+100000,item[0]))
        self.db.commit()
        item,_=self.observation(26)
        audit.record(self.db,item,(7200,2900))
        adj,n=self.db.execute("SELECT adjusted,fit_count FROM value_audit_e1").fetchone()
        self.assertEqual(n,25)
        self.assertAlmostEqual(adj, (.72-.72*25/50+item[-1])/2)
        self.db.execute("UPDATE forecast_observations SET outcome=1,resolved=? WHERE market=?",(item[2],item[0]))
        r=value.report(self.db)
        self.assertEqual(r["validation"],1)
        self.assertTrue(all(v["markets"]==1 for v in r["matched"].values()))
        self.assertEqual(self.db.execute("SELECT adjusted FROM value_audit_e1").fetchone()[0],adj)

    def test_queue_records_prices_only_when_supplied(self):
        _,tick=self.observation()
        stats=dict(ready=True,reference=.72,practice=.72,prior=.72)
        obs=audit.Observer()
        self.assertTrue(obs.offer(tick,stats,{"yes":(7200,1),"no":(2900,1)}))
        item,pair=obs.inbox.get_nowait()
        self.assertEqual(pair,(7200,2900))
        self.assertTrue(audit.record(self.db,item,pair))
        self.assertEqual(value.report(self.db)["captured"],1)
