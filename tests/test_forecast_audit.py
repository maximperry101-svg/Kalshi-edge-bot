import math
import sqlite3
from unittest import TestCase
from unittest.mock import Mock

import forecast_audit as a

T=1798249500

def tick(i=0,delta=302):
    opened=T+i*900
    return {'market':'KXBTC15M-AUDIT-'+str(i),'opened':opened,'closes':opened+900,'at':opened+delta,
            'yes_ask':.61,'no_ask':.40,'feeds':{'a':1,'b':2,'c':3}}

STATS={'ready':True,'reference':.9,'practice':1.,'prior':.6}

class ForecastAudit(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:');self.addCleanup(self.db.close);a.setup(self.db)

    def test_time_and_quality_gate_no_backfill(self):
        for delta in (0,299,312,850):self.assertIsNone(a.sample(tick(delta=delta),STATS))
        for change in ({'yes_ask':None},{'feeds':{}},{'yes_ask':.2,'no_ask':.4},{'market':'bad'}):
            self.assertIsNone(a.sample({**tick(),**change},STATS))
        for change in ({'ready':False},{'reference':float('nan')},{'practice':1.01},{'prior':None}):
            self.assertIsNone(a.sample(tick(),{**STATS,**change}))
        self.assertIsNotNone(a.sample(tick(delta=300),STATS))
        self.assertIsNotNone(a.sample(tick(delta=311),STATS))

    def test_independent_of_trades_and_one_observation_per_market(self):
        first=a.sample(tick(),STATS);self.assertTrue(a.record(self.db,first));self.assertFalse(a.record(self.db,a.sample(tick(delta=303),{**STATS,'reference':.1})))
        obs=a.Observer();self.assertTrue(obs.offer(tick(),STATS));self.assertFalse(obs.offer(tick(delta=305),STATS));self.assertEqual(obs.inbox.qsize(),1)
        # No trade tables created or required by the audit.
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM forecast_observations").fetchone()[0],1)
        self.assertNotIn('main',a.summary(self.db,T+400)['models'])

    def test_official_result_only_and_brier_same_sample(self):
        for i in range(2):a.record(self.db,a.sample(tick(i),STATS))
        feed=Mock();feed.final.side_effect=[None,'yes','no']
        self.assertEqual(a.resolve(self.db,feed,T+899),0);feed.final.assert_not_called()
        a.resolve(self.db,feed,T+900);self.assertEqual(a.summary(self.db,T+900)['settled'],0)
        self.assertEqual(a.resolve(self.db,feed,T+930),0)
        a.resolve(self.db,feed,T+960);a.resolve(self.db,feed,T+1800)
        s=a.summary(self.db,T+1801);self.assertEqual((s['captured'],s['settled'],s['unresolved']),(2,2,0))
        self.assertAlmostEqual(s['models']['main']['brier'],(.1**2+.9**2)/2)
        self.assertAlmostEqual(s['models']['midpoint']['brier'],((.605-1)**2+.605**2)/2)
        self.assertEqual(s['models']['practice']['bins'][0]['count'],2)
        self.assertEqual(s['models']['practice']['bins'][0]['observed_up'],.5)
        self.assertEqual(s['flat_baseline_brier'],.25)
        a.resolve(self.db,feed,T+2000);self.assertEqual(feed.final.call_count,3)

    def test_daily_report_separates_days_and_preserves_missing_windows(self):
        day=(T//86400)*86400
        for i in range(21):
            opened=day+i*900
            t={**tick(i),'opened':opened,'closes':opened+900,'at':opened+302}
            a.record(self.db,a.sample(t,STATS))
        self.db.execute("UPDATE forecast_observations SET outcome=1 WHERE market != 'KXBTC15M-AUDIT-20'")
        # The first date has 20 resolved of 21 captured, then a completely missed day.
        d=a.chronological_report(self.db,day+2*86400+300)
        self.assertEqual(len(d),2)
        self.assertEqual([(r['captured'],r['settled'],r['expected']) for r in d],[(21,20,96),(0,0,96)])
        self.assertTrue(d[0]['first_recorded_day'])
        self.assertAlmostEqual(d[0]['brier']['main'],.01)
        self.assertEqual(d[1]['brier'],{})
        self.assertEqual(a.chronological_report(self.db,day+3600),[])
        self.assertEqual(len(a.chronological_report(self.db,day+10*86400)),7)

    def test_retry_budget_limits_unavailable_results(self):
        for i in range(10):a.record(self.db,a.sample(tick(i),STATS))
        feed=Mock();feed.final.return_value=None
        self.assertEqual(a.resolve(self.db,feed,T+9000),3)
        self.assertEqual(feed.final.call_count,3)
        # Expired unresolved stays visible but does not trigger more network calls.
        self.assertEqual(a.resolve(self.db,feed,T+9000+a.MAX_RETRY_AGE+1),0)
        self.assertEqual(a.summary(self.db,T+9000+a.MAX_RETRY_AGE+1)['expired_unresolved'],10)
