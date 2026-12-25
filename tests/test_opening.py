import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from email.utils import formatdate
from http.server import HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import urlopen

import bot10
import opening as op

T0 = 1798182000
KEY = 'KXBTC15M-26DEC250615-15'


def market(key=KEY, start=T0, **overrides):
    def stamp(epoch):
        return datetime.fromtimestamp(epoch, timezone.utc).isoformat()
    d = dict(ticker=key, status="active", market_type="binary", strike_type="greater_or_equal",
             notional_value_dollars="1.0000", open_time=stamp(start), close_time=stamp(start+900))
    return dict(d, **overrides)


def quote(y=52, n=49, qty=10):
    return op.top({"yes_dollars": [[str((100-n)/100), str(qty)]],
                   "no_dollars": [[str((100-y)/100), str(qty)]]})


class OpeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name)/'independent.db')
        self.db = self.connect()
        self.feed = Mock()
        self.feed.discover.return_value = [market()]
        self.feed.book.return_value = quote()
        self.feed.final.return_value = None

    def connect(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        op.initialize(db)
        return db

    def check_at(self, offset, key=KEY, start=T0, db=None):
        self.feed.discover.return_value = [market(key, start)]
        return op.step(db or self.db, self.feed, lambda: start + offset)

    def test_rule_and_depth(self):
        self.assertEqual(op.choose(quote(55,47))[0], "yes")
        self.assertEqual(op.choose(quote(43,58))[0], "no")
        self.assertEqual(op.choose(quote(58,43))[0], "yes")
        for q in [quote(51,51), quote(59,42), quote(42,59), quote(52,49,.5)]:
            self.assertIsNone(op.choose(q)[0])
        for book in [{}, {"yes_dollars":[["0.52","100"]],"no_dollars":[["0.52","10"]]},
                     {"yes_dollars":[["NaN","10"]],"no_dollars":[["0.50","10"]]},
                     {"yes_dollars":[["0.51","0"]],"no_dollars":[["0.40","10"]]}]:
            with self.assertRaises(ValueError):
                op.top(book)

    def test_active_market_only(self):
        for change in [dict(status='inactive'),dict(ticker="KXETH15M-1"),
                       dict(strike_type='less'),dict(market_type='scalar')]:
            self.assertIsNone(op.active_market([market(**change)], T0+1))
        self.assertIsNone(op.active_market([market(),market()],T0))
        self.assertIsNone(op.active_market([market()],T0-1))
        self.assertIsNone(op.active_market([market()],T0+900))

    def test_half_open_entry_window(self):
        self.assertEqual(self.check_at(-1)["trades"],0)
        self.assertEqual(self.check_at(119.9)["trades"],1)
        self.assertEqual(self.check_at(120,'KXBTC15M-SECOND',T0+900)["trades"],1)
        self.assertEqual(self.feed.book.call_count,2)

    def test_only_one_after_restart_with_cooldown(self):
        s = self.check_at(35)
        self.assertEqual(s['trades'],1)
        self.assertIsNone(s['mean_price'])
        self.assertEqual(s['pnl'],0)
        self.assertEqual(s['at_risk'],.5375)
        other=self.connect()
        self.assertEqual(self.check_at(38,db=other)['trades'],1)
        self.assertEqual(self.check_at(34,'KXBTC15M-NEXT',T0+900,other)['trades'],1)
        self.assertEqual(self.check_at(35,'KXBTC15M-NEXT',T0+900,other)['trades'],2)
        self.assertEqual(self.feed.book.call_count,4)

    def test_cooldown_and_pending_loss_guard(self):
        self.check_at(1)
        self.assertEqual(op.totals(self.db)['risk'],5375)
        with patch.object(op, 'LOSS_LIMIT', 11000):
            s=self.check_at(5,'KXBTC15M-NEXT',T0+900)
            self.assertEqual(s['trades'],1)
            self.assertEqual(s['guard'],'Loss limit')
            self.feed.final.return_value = "no"
            s=self.check_at(10,'KXBTC15M-NEXT',T0+900)
            self.assertEqual(s['trades'],1)
            self.assertEqual(s['pnl'],-.5375)
            self.assertEqual(s['guard'],'Loss limit')
        self.assertEqual(op.guard(dict(pnl=-194030,risk=0,last_entry=None),T0),'Loss limit')
        self.assertIsNone(op.guard(dict(pnl=-194029,risk=0,last_entry=None),T0))

    def test_first_touch_cancel_and_retry(self):
        self.feed.book.side_effect=[quote(63,38),quote(53,48),quote(60,41)]
        s=self.check_at(0)
        self.assertEqual(s['recent'][0]['state'],'watching')
        s=self.check_at(10)
        self.assertEqual(s['recent'][0]['state'],'unfilled')
        self.assertEqual(s['trades'],0)
        self.assertEqual(self.check_at(20,db=self.connect())['trades'],0)
        self.assertEqual(self.feed.book.call_count,3)

    def test_stale_or_flipped_recheck(self):
        self.feed.book.side_effect=[quote(),quote(46,55)]
        self.assertEqual(self.check_at(1)['trades'],0)
        self.feed.book.side_effect=[quote(),quote()]
        times=iter([T0+905,T0+906,T0+912])
        op.evaluate(self.db,self.feed,('KXBTC15M-TEST',T0+900,T0+1800),lambda: next(times))
        self.assertEqual(op.totals(self.db)['trades'],0)

    def test_cutoff_while_request_in_flight(self):
        times=iter([T0+118,T0+119,T0+120])
        op.evaluate(self.db,self.feed,(KEY,T0,T0+900),lambda: next(times))
        self.assertEqual(op.totals(self.db)['trades'],0)

    def test_cost_payout_finality_and_persistence(self):
        self.assertEqual(op.fee(5000),175)
        self.assertEqual(op.fee(5800),171)
        self.feed.book.side_effect = [quote(48,53),quote(43,58)]
        s=self.check_at(0)
        self.assertEqual(s['recent'][0]['signal'],.53)
        self.assertEqual(s['recent'][0]['side'],'no')
        self.assertEqual(s['recent'][0]['price'],.58)
        self.assertEqual(s['at_risk'],.5971)
        self.assertEqual(self.check_at(901)['settled'],0)
        self.feed.final.return_value='no'
        s=self.check_at(930)
        self.assertEqual((s['wins'],s['pnl'],s['fees'],s['at_risk']),(1,.4029,.0171,0))
        self.assertEqual((s['win_rate'],s['mean_price'],s['break_even']),(1,.58,.5971))
        self.feed.final.return_value='yes'
        self.assertEqual(self.check_at(950,db=self.connect())['pnl'],.4029)
        json.dumps(s, allow_nan=False)

    def test_unverified_attempt_no_fabricated_fill(self):
        self.feed.book.side_effect = [quote(),ValueError("stale")]
        with self.assertRaises(ValueError):
            self.check_at(5)
        s=self.check_at(15,db=self.connect())
        self.assertEqual(s['trades'],0)
        self.assertEqual(s['recent'][0]['state'],'unfilled')

    @patch('opening.time.time',return_value=T0)
    def test_http_is_read_only_fresh_and_official(self,clock):
        session=Mock()
        feed=op.Quotes(session)
        response=session.get.return_value
        response.status_code=200
        response.headers={'Date':formatdate(T0,usegmt=True)}
        response.json.return_value={'orderbook_fp':{'yes_dollars':[['0.4500','2.00']],
                                                     'no_dollars':[['0.5400','20.00']]}}
        self.assertEqual(op.choose(feed.book(KEY))[0],'no')
        response.headers['Age']='10'
        with self.assertRaises(ValueError):
            feed.book(KEY)
        response.headers={'Date':formatdate(T0-12,usegmt=True)}
        with self.assertRaises(ValueError):
            feed.book(KEY)
        for state,key,expected in [('determined',KEY,None),('disputed',KEY,None),
                                    ('finalized','WRONG',None),('finalized',KEY,'yes')]:
            response.json.return_value={'market':dict(status=state,ticker=key,result="yes")}
            self.assertEqual(feed.final(KEY),expected)
        self.assertTrue(all(call[0]=='get' and call.args[0].startswith(op.READ_API+'/markets/')
                            for call in session.method_calls))

    @patch.object(bot10,'WATCH_URL','')
    def test_mobile_view_and_compatibility(self):
        with HTTPServer(('127.0.0.1',0),bot10.H) as srv:
            th=threading.Thread(target=srv.handle_request,daemon=True)
            th.start()
            with urlopen('http://127.0.0.1:%d/opening'%srv.server_port,timeout=3) as r:
                self.assertEqual(r.headers.get_content_type(),'text/html')
                self.assertIn('Opening leader',r.read().decode())
            th.join(2)

    def test_observer_does_not_start_study(self):
        with patch.object(bot10,'WATCH_URL','watch'),patch.object(bot10,'HTTPServer'), \
             patch.object(bot10.threading,'Thread') as worker:
            bot10.serve()
            worker.assert_not_called()

    def test_primary_starts_with_separate_storage(self):
        with patch.object(bot10,'WATCH_URL',''),patch.object(bot10,'HTTPServer'), \
             patch.object(bot10.threading,'Thread') as worker:
            bot10.serve()
            self.assertIs(worker.call_args.kwargs['target'],op.run)
            self.assertEqual(worker.call_args.kwargs['args'],(bot10.DB+'.opening.sqlite3',))
