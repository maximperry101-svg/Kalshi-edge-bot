import sqlite3
from unittest import TestCase
from unittest.mock import Mock
import scalps
import traders as t

class Traders(TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scalps.setup(self.db)
        t.start(self.db,0)

    def tick(self,at,ask=5100,spot=110,vote="UP"):
        scalps.step(self.db,"KXBTC15M-A",0,900,at,
                    {"yes":(ask,2),"no":(10100-ask,2)},dict.fromkeys(scalps.LANES,vote),
                    dict(btc=spot,target=100))

    def test_distinct_time_exits_and_restart(self):
        for at in (300,303,363,366): self.tick(at)
        scalps.setup(self.db)
        self.assertEqual(t.start(self.db,400),(0,0))
        self.tick(603,vote=None)
        self.tick(606,vote=None)
        self.tick(890,3000,vote="DOWN")
        a=scalps.report(self.db,"KXBTC15M-A")["lanes"]
        self.assertEqual([a[k]["closed"] for k in scalps.LANES],[1,1,0])
        self.assertIsNone(a["consensus"]["open"]["exit_requested"])
        self.assertEqual(t.standings(self.db,921)["markets"],0)
        f=Mock()
        f.final.return_value="yes"
        scalps.resolve(self.db,f,922)
        self.assertEqual(t.standings(self.db,923)["markets"],1)
        self.assertEqual(t.dips(self.db)["count"],0)

    def test_dip_one_shadow_only(self):
        for at in (300,303):self.tick(at)
        for at in (315,318):self.tick(at,4400,99)
        self.assertFalse(self.db.execute('SELECT dip_time FROM styles_v1 WHERE dip_time IS NOT NULL').fetchall())
        for at in (321,324,330,333):self.tick(at,4500)
        self.assertEqual(t.dips(self.db)["count"],0)
        f=Mock()
        f.final.return_value="no"
        scalps.resolve(self.db,f,920)
        d=t.dips(self.db)
        self.assertEqual(d["count"],1)
        self.assertEqual(d["extra"],-d["spent"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM scalps WHERE lane='consensus'").fetchone()[0],1)

    def test_range_uses_no_future_data(self):
        points=[(i,100+i%6) for i in range(0,300,3)]+[(303,200)]
        for at,spot,expected in [(299,108,None),(300,108,"UP"),(420,99,None),
                                 (420,97,"DOWN"),(600,108,None)]:
            self.assertEqual(t.breakout(points,0,at,100,spot)[0],expected)
        self.assertIsNone(t.breakout(points[5:],0,302,100,120)[0])
        self.assertIsNone(t.breakout(points[:5]+points[10:],0,302,100,120)[0])

    def test_preview_is_actual_range_and_strict_target_condition(self):
        points=[(i,100) for i in range(0,300,3)]+[(303,1000)]
        bars=dict(cutoff=0,h1=dict(open=110,close=100))
        for target,spot,up,down,side in [(110,110,110,98,None),(110,111,110,98,"UP"),
                (95,95,105,95,None),(95,94,105,95,"DOWN"),(100,105,105,98,"UP")]:
            p=t.breakout_preview(points,0,303,target,spot,bars)
            self.assertEqual((p['up'],p['down']),(up,down))
            actual=t.breakout(points,0,303,target,spot,-10)[0]
            self.assertEqual(actual,side)
            self.assertEqual((p['up_met'],p['down_met']),(side=='UP',side=='DOWN'))
        self.assertNotIn('up',t.breakout_preview(points,0,299,100,100,bars))
        self.assertNotIn('up',t.breakout_preview(points[5:],0,303,100,100,bars))
        self.assertNotIn('up',t.breakout_preview(points,0,303,100,100,None))

    def test_pullback_rejects_uninterrupted_rise_and_wrong_book(self):
        p=[100+i*.75 for i in range(50)]
        self.assertIsNone(t.pullback(p,.02))
        p[-2]-=7
        self.assertEqual(t.pullback(p,.02),"UP")
        self.assertEqual(t.pullback([300-x for x in p],-.02),"DOWN")
        self.assertIsNone(t.pullback(p,-.02))

    def test_sweep_needs_a_return_inside_range(self):
        pts=[(i,100+i%10) for i in range(0,60,3)]+[(60,115),(63,112)]
        self.assertIsNone(t.sweep(pts,-.02))
        self.assertEqual(t.sweep(pts+[(66,105)],-.02),"DOWN")
        self.assertIsNone(t.sweep(pts+[(66,105)],.02))

    def test_time_alignment_and_incomplete_candles(self):
        import candle_context as cc
        cutoff=900*1003
        rows=[(cutoff-i*900,100,110,90,101) for i in range(200,0,-1)]
        rows.extend([(cutoff,999,999,999,999),(cutoff+900,999,999,999,999)])
        b=cc.compile_bars(rows,cutoff,'test')
        self.assertEqual(b['ema50'],101)
        self.assertEqual(b['m15']['end'],cutoff)
        self.assertEqual(b['m30']['end'],cutoff-900)
        self.assertEqual(b['h1']['end'],cutoff-2700)
        self.assertRaises(KeyError,cc.compile_bars,rows[1:],cutoff,'test')
        self.assertRaises(ValueError,cc.compile_bars,rows+[rows[0]],cutoff,'test')

    def test_missing_or_previous_chart_abstains(self):
        for bars in (None,{'cutoff':-900}):
            votes,_=t.decide([],{'opened':0},{},bars)
            self.assertFalse(any(votes.values()))

    def test_higher_timeframes_change_decisions(self):
        points=[(3*i,100,.50,.51) for i in range(100)]
        tick=dict(opened=0,at=305,target=100,btc=103)
        read=dict(ready=True,flow=.02)
        bars=dict(cutoff=0,ema20=102,ema50=101,m30=dict(high=150,low=100),
                  h1=dict(open=120,close=100))
        self.assertIsNone(t.decide(points,tick,read,bars)[0]["consensus"])
        bars["h1"]["close"]=130
        self.assertEqual(t.decide(points,tick,read,bars)[0]["consensus"],"UP")
        pts=[(3*i,100+.75*i-(7 if i==48 else 0),.51,.5) for i in range(50)]
        self.assertEqual(t.decide(pts,tick,read,bars)[0]["trend"],"UP")
        bars['ema20']=98
        self.assertIsNone(t.decide(pts,tick,read,bars)[0]["trend"])
        pts=[(i,100+i%10,.51,.50) for i in range(0,60,3)]+[(60,96,.51,.5),(63,104,.51,.5)]
        self.assertEqual(t.decide(pts,tick,read,bars)[0]["reversal"],"UP")
        bars["m30"]["high"]=400
        self.assertIsNone(t.decide(pts,tick,read,bars)[0]["reversal"])

    def test_kraken_unfinished_row_removed_and_coinbase_fallback(self):
        from unittest.mock import patch
        import candle_context as cc
        rows=[(900*i,100,110,90,101) for i in range(201)]
        with patch.object(cc.requests,"get") as get:
            get.return_value.json.return_value={"error":[],"result":{"XXBTZUSD":rows}}
            self.assertEqual(cc.fetch(180000)["source"],"Kraken")
            get.return_value.json.side_effect=[{"error":["paused"]},
                [(r[0],r[3],r[2],r[1],r[4],1) for r in reversed(rows)]]
            self.assertEqual(cc.fetch(180000)["source"],"Coinbase")
