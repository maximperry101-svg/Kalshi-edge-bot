import json
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch
import bot11 as b
import bot10 as old

NOW=1798249500
MARKET="KXBTC15M-26DEC252100-00"
WINDOW=(MARKET,NOW,NOW+900)
PARTS=(.64,.65,.59)


def quote(y=55,n=46,qty=3):
    return {'yes':(y*100,qty),'no':(n*100,qty)}


def market():
    def iso(t):
        return datetime.fromtimestamp(t,timezone.utc).isoformat()
    return dict(ticker=MARKET,open_time=iso(NOW),close_time=iso(NOW+900),
                status='active',notional_value_dollars='1.0000',market_type='binary',
                strike_type='greater_or_equal',floor_strike=49500)


class RoundTwoTests(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.path=self.folder/'round.db'
        self.db=sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.epoch=b.setup(self.db,NOW)
        self.s=b.Signals()
        self.feed=Mock()
        self.feed.discover.return_value=[market()]
        self.feed.book.return_value=quote()

    def tick(self,offset,fair=.62,book=None,matched=None,extra=.1):
        book=book or quote()
        return self.s.check(self.db,WINDOW,NOW+offset,fair,book,PARTS,
                            lambda t:matched or book,lambda:NOW+offset+extra)

    def counts(self):
        return [self.db.execute('SELECT COUNT(*) FROM fills WHERE lane=?',(lane,)).fetchone()[0]
                for lane in b.LANES]

    def test_direction_and_cost(self):
        self.assertEqual(b.select(.62,quote())[0][0],"UP")
        self.assertEqual(b.select(.38,quote(46,55))[0][0],"DOWN")
        for p,q in [(0.549,quote(48,53)),(.62,quote(58,43)),(.84,quote(71,30)),
                    (.58,quote(44,57)),(.62,quote(54,49)),(.62,quote(55,45)),
                    (.62,quote(qty=.9)),(.691,quote())]:
            self.assertIsNone(b.select(p,q)[0])
        self.assertIsNotNone(b.select(.60,quote())[0])
        self.assertIsNotNone(b.select(.77,quote(70,31))[0])

    def test_entry_window_and_second_look(self):
        self.tick(59)
        self.tick(60,matched=quote(56,45))
        self.tick(67,matched=quote(55,46,0))
        self.tick(73,extra=4.1)
        self.tick(824,extra=1.2)
        self.tick(825)
        self.assertEqual(self.counts(),[0,0])

    def test_reversal_and_duplicate(self):
        self.tick(62)
        for off in (68,74,80):
            self.tick(off,.38,quote(46,55))
        self.assertEqual(self.counts(),[1,0])
        self.tick(86)
        self.tick(92)
        self.tick(98)
        self.assertEqual(self.counts(),[1,1])
        self.assertEqual(b.position(self.db,"confirmation",MARKET)["side"],'UP')

    def test_confirm_needs_subsequent_consistent_samples(self):
        self.tick(100)
        self.tick(105)
        self.tick(109)
        self.tick(115,.50)
        self.tick(120)
        self.tick(137)
        self.assertEqual(self.counts(),[1,0])
        self.tick(142)
        self.assertEqual(self.counts(),[1,1])

    def test_confirmation_expires(self):
        for t in (100,221,226):
            self.tick(t)
        self.assertEqual(self.counts(),[1,0])

    def test_confirmation_cannot_bypass_main(self):
        pick=b.select(.62,quote())[0]
        b.enter(self.db,"confirmation",WINDOW,NOW+200,pick,PARTS)
        self.tick(100,.38,quote(46,55))
        b.enter(self.db,"confirmation",WINDOW,NOW+200,pick,PARTS)
        self.assertEqual(self.counts(),[1,0])

    def test_final_result_once_and_fee(self):
        for t in (60,65,71):
            self.tick(t)
        self.feed.final.return_value='yes'
        b.resolve(self.db,self.feed,NOW+899)
        self.feed.final.assert_not_called()
        self.feed.final.return_value=None
        b.resolve(self.db,self.feed,NOW+903)
        self.assertEqual(b.totals(self.db,"main")["risk"],5674)
        self.feed.final.return_value="yes"
        b.resolve(self.db,self.feed,NOW+908)
        self.feed.final.return_value="no"
        b.resolve(self.db,self.feed,NOW+909)
        self.assertEqual(b.training(self.db)[2],1)
        for lane in b.LANES:
            s=b.scorecard(self.db,lane,'Ready')
            self.assertEqual((s["wins"],s["pnl"],s["at_risk"],s["break_even"]),(1,.4326,0,.5674))

    def test_loss_limit_reserves_all_costs_and_persists(self):
        self.tick(60)
        self.feed.final.return_value="no"
        b.resolve(self.db,self.feed,NOW+902)
        pick=b.select(.62,quote())[0]
        with closing(sqlite3.connect(self.path)) as reopened,patch.object(b,"LIMIT",11347):
            self.assertEqual(b.setup(reopened,NOW+1000),NOW)
            result=b.enter(reopened,'main',('KXBTC15M-B',NOW+900,NOW+1800),NOW+1000,pick,PARTS)
            self.assertEqual(result,"Insufficient loss allowance")
            self.assertEqual(b.totals(reopened,"main")["pnl"],-5674)
            self.assertEqual(b.totals(reopened,"confirmation")["pnl"],0)

    def test_pending_blocks_next_board(self):
        self.tick(60)
        check=b.enter(self.db,"main",("KXBTC15M-B",NOW+900,NOW+1800),NOW+1000,
                      b.select(.62,quote())[0],PARTS)
        self.assertEqual(check,"Awaiting settlement")

    def test_legacy_history_and_new_score(self):
        path=self.folder/'prior.sqlite'
        with closing(sqlite3.connect(path)) as prior:
            for table in ['paper','paper_confirm']:
                prior.execute(f"CREATE TABLE {table}(settled INTEGER,won INTEGER,pnl REAL)")
                prior.execute(f"INSERT INTO {table} VALUES(1,0,-21.8)")
            prior.commit()
        before=path.read_bytes()
        archive=b.previous(path)
        self.tick(60)
        d=b.snapshot(self.db,self.epoch,archive,b.training(self.db),{},('active','active'),NOW+70)
        self.assertEqual(before,path.read_bytes())
        self.assertEqual((d["pnl"],d["bankroll"],d["open_bets"],d["at_risk"]),(0,178.2,1,.5674))
        self.assertEqual(d["archive"]["main"]["pnl"],-21.8)
        self.assertEqual(d["recent_bets"][0]["side"],"UP")
        json.dumps(d,allow_nan=False)

    def test_guard_mode_and_no_duplicate_service(self):
        with patch.object(old,"MODE","live"),self.assertRaises(RuntimeError):
            b.main()
        with patch.object(old,"WATCH_URL","https://example.invalid"),patch.object(old,"main") as read,patch.object(b,'run') as run:
            b.main()
            read.assert_called_once()
            run.assert_not_called()

    def test_market_validity(self):
        with patch.object(old,'exchange_prices',return_value={'a':49500.,'b':49502.}):
            tick,reasons=b.observe(self.db,self.feed,b.training(self.db),[],self.s,lambda: NOW+120)
            self.assertEqual(tick,{})
            self.assertIn('three',reasons[0])
        self.feed.discover.return_value=[dict(market(),status='inactive')]
        with patch.object(old,'exchange_prices',return_value={'a':49500.,'b':49502.,'c':49500.}):
            tick,reasons=b.observe(self.db,self.feed,b.training(self.db),[],self.s,lambda: NOW+120)
            self.assertEqual(tick,{})
            self.feed.book.assert_not_called()

    def test_warmup_and_real_loop_with_synthetic_inputs(self):
        samples=[]
        with patch.object(old,"exchange_prices",return_value=dict(a=49510.,b=49509.,c=49511.)):
            for i in range(11):
                tick,reason=b.observe(self.db,self.feed,b.training(self.db),samples,self.s,lambda:NOW+60+5*i)
                self.assertEqual(reason[0],"Warming up spot data")
            self.assertEqual(self.counts(),[0,0])
            with patch.object(b,'estimate',return_value=(.62,PARTS)):
                for i in [115,120,126]:
                    b.observe(self.db,self.feed,b.training(self.db),samples,self.s,lambda:NOW+i)
        self.assertEqual(self.counts(),[1,1])

    def test_no_feed_no_writes(self):
        with patch.object(old,"exchange_prices",return_value=dict(a=49511.,b=49510.,c=49508.)), \
             patch.object(self.feed,"book",side_effect=ValueError("stale")), self.assertRaises(ValueError):
            b.observe(self.db,self.feed,b.training(self.db),[],self.s,lambda: NOW+120)
        self.assertEqual(self.counts(),[0,0])
