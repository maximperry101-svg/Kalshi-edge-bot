import json
import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from http.server import HTTPServer
from urllib.request import urlopen

import bot10 as bot
from paper_lab import (BASE_CAL, BASE_WEIGHTS, Confirmation, candidate, comparison,
                       fit, profit, record, score, settle_market, training_rows)


def pick(fair=.59, yes=.50, no=.51, left=300):
    return candidate(fair,yes,no,left,200,.03)


class PaperTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for ctx in (patch.object(bot,'DB',str(Path(tmp.name)/"paper.db")),
                    patch.object(bot,'WATCH_URL',''), patch.object(bot,'MODE','paper'),
                    patch.dict(os.environ,{"RAILWAY_VOLUME_MOUNT_PATH":tmp.name})):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.c = bot.init()
        self.addCleanup(self.c.close)
        self.first = bot.FIRST

    def add(self, i=1, result=None, table='paper', stamp=None):
        ticker="KXBTC15M-TEST-"+str(i)
        inserted=record(self.c,table,stamp or self.first,ticker,pick(),(.58,.60,.57))
        if result:
            settle_market(self.c,ticker,result)
        return inserted

    def test_repeat_fit_and_restart(self):
        for n in range(4):
            self.add(n,'yes')
        bot.overseer(self.c)
        self.assertEqual(bot.CAL,BASE_CAL)
        self.add(4,'no')
        self.assertTrue(bot.overseer(self.c))
        trained = (bot.W.copy(),bot.CAL)
        self.assertAlmostEqual(bot.CAL,.851)
        for _ in range(60):
            self.assertFalse(bot.overseer(self.c))
        self.assertEqual((bot.W,bot.CAL),trained)
        db=bot.init()
        db.close()
        self.assertEqual((bot.W,bot.CAL),trained)
        self.assertEqual(len(training_rows(self.c)),5)
        self.assertEqual(bot.FIRST,self.first)
        self.add(5,'no')
        self.assertTrue(bot.overseer(self.c))
        self.assertAlmostEqual(bot.CAL,BASE_CAL-(.59-4/6)*.1)
        self.assertAlmostEqual(sum(bot.W.values()),1)

    def test_side_and_legacy_data(self):
        x=[('UP',1,.9,.6,.4,.6)]*5
        y=[('DOWN',1,.1,.4,.6,.6)]*5
        self.assertEqual(fit(x),fit(y))
        self.assertEqual(fit(x[:4]),(BASE_WEIGHTS,BASE_CAL))
        self.add(1,'yes')
        self.c.execute('UPDATE paper SET mom=NULL')
        self.assertEqual(training_rows(self.c),[])

    def test_trial_separate_and_settlement_idempotent(self):
        self.assertTrue(self.add(1))
        self.assertFalse(self.add(1))
        self.assertTrue(self.add(1,table='paper_confirm'))
        self.assertFalse(self.add(1,table='paper_confirm'))
        self.assertEqual(bot.status()['open_bets'],1)
        self.assertEqual(bot.status()['at_risk'],4)
        self.assertEqual(settle_market(self.c,"KXBTC15M-TEST-1",''),[])
        self.assertEqual(len(settle_market(self.c,"KXBTC15M-TEST-1",'yes')),2)
        self.assertEqual(settle_market(self.c,"KXBTC15M-TEST-1",'no'),[])
        self.add(2,'no',table='paper_confirm')
        snap=bot.status()
        self.assertEqual(snap['pnl'],3.86)
        self.assertEqual(snap['comparison']['confirmed']['pnl'],-.28)
        self.assertEqual(snap['comparison']['confirmed']['max_drawdown'],4.14)
        self.assertEqual(len(training_rows(self.c)),1)
        self.assertEqual(snap['record'],'1/1')

    def test_both_use_one_result(self):
        self.add(1);self.add(1,table='paper_confirm')
        with patch.object(bot.requests,'get') as get:
            get.return_value.json.return_value={'market':{'result':'no'}}
            bot.settle(self.c); bot.settle(self.c)
            get.assert_called_once()
        self.assertEqual(bot.status()['pnl'],-4.14)

    def test_risk_and_window(self):
        self.assertEqual(pick().stake,4)
        self.assertEqual(pick(.42).side,'DOWN')
        for x in (pick(.52),pick(.85),pick(left=75),pick(left=901),
                  pick(yes=0),pick(no=None),pick(.14,.07,.94)):
            self.assertIsNone(x)
        for i in range(5):
            self.add(i,'no')
        self.assertFalse(self.add(5))
        self.assertTrue(self.add(5,table='paper_confirm'))

    def test_comparison_skips_old_trades(self):
        self.add(1,'yes',stamp='2020-02-01T18:15:00+00:00')
        self.add(2,'no')
        self.add(3)
        self.assertEqual(comparison(self.c,self.first)['baseline'],
                         dict(settled=1,wins=0,open_bets=1,pnl=-4.14,max_drawdown=4.14))
        self.assertEqual(bot.status()['settled'],2)

    def test_consecutive_confirmation(self):
        observe=Confirmation().observe
        self.assertIsNone(observe("A",1,451,pick()))
        self.assertIsNone(observe("A",6,446,pick()))
        self.assertIsNone(observe("A",11,441,None))
        self.assertIsNone(observe("A",16,436,pick()))
        self.assertIsNone(observe("B",21,431,pick()))
        self.assertIsNone(observe("B",26,426,pick(.42)))
        self.assertIsNone(observe("B",50,402,pick(.42)))
        self.assertEqual(observe("B",55,397,pick(.42)),pick(.42))
        self.assertIsNone(observe("B",60,75,pick(.42)))

    def test_fee_and_drawdown(self):
        self.assertEqual(profit(.59,4,True),2.66)
        self.assertEqual(profit(.44,4,False),-4.16)
        self.assertEqual(profit(.68,4,True),1.79)
        self.assertEqual(score([(1,0,-4),(1,1,5),(1,0,-3)])['max_drawdown'],4)

    def test_existing_snapshot_and_backup(self):
        self.add(42,'yes')
        expected=bot.status()['recent_bets']
        bot.init().close()
        with closing(sqlite3.connect(bot.DB+'.before-confirmation.sqlite3')) as copy:
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM paper").fetchone()[0],1)
        self.assertEqual(bot.status()['recent_bets'],expected)

    def test_legacy_read_only_endpoint(self):
        self.add(1)
        with HTTPServer(('127.0.0.1',0),bot.H) as srv:
            th=threading.Thread(target=srv.handle_request,daemon=True);th.start()
            with urlopen('http://127.0.0.1:%d/status'%srv.server_port,timeout=3) as r:
                self.assertEqual(r.headers['Access-Control-Allow-Origin'],'*')
                self.assertEqual(r.headers['Cache-Control'],'no-store')
                d=json.load(r)
            th.join(2)
        self.assertEqual(d["bot"],"Kalshi Edge Bot V10")
        self.assertEqual(d['mode'],'paper')
        self.assertEqual(d['recent_bets'][0]['stake'],4)
        self.assertEqual(d['learning']['settled'],0)
        self.assertEqual(d['comparison']['confirmed']['pnl'],0)

    def test_observer_never_opens_ledger(self):
        d=bot.status()
        d['last_tick']={'time':datetime.now(timezone.utc).isoformat(),'secs_left':400}
        with patch.object(bot,'WATCH_URL','https://example.invalid/status'), \
             patch.object(bot,'init') as init,patch.object(bot,'serve'), \
             patch.object(bot.requests,'get') as get, \
             patch.object(bot.time,'sleep',side_effect=KeyboardInterrupt):
            get.return_value.json.return_value=d
            with self.assertRaises(KeyboardInterrupt):
                bot.main()
            init.assert_not_called()
            self.assertEqual(bot.REPORT['state'],'current')
            self.assertEqual(bot.REPORT['role'],'observer')
            get.assert_called_once()

    def test_non_paper_disabled(self):
        with patch.object(bot,'MODE','live'),self.assertRaises(RuntimeError):
            bot.main()

    def test_main_loop_matches_paper_and_handles_repeated_ticks(self):
        market={'ticker':'KXBTC15M-TEST-90','floor_strike':50000,
                'yes_ask_dollars':.43,'no_ask_dollars':.58,
                'close_time':(datetime.now(timezone.utc)+timedelta(seconds=300)).isoformat()}
        with patch.object(bot,'exchange_prices',return_value={'test':50000}), \
             patch.object(bot,'serve'),patch.object(bot.requests,'get') as get, \
             patch.object(bot.time,'sleep',side_effect=[None,None,KeyboardInterrupt]):
            get.return_value.json.return_value={'markets':[market]}
            with self.assertRaises(KeyboardInterrupt):
                bot.main()
        self.assertEqual(bot.status()['open_bets'],1)
        self.assertEqual(bot.status()['comparison']['confirmed']['open_bets'],0)


    def test_replay_does_not_peek_or_store_results(self):
        from replay import replay
        q='BTCmed sample 315s | fair UP 58.0% (Q60%) | YES ask 0.50 bid 0.49 last 0.5 NO ask 0.51 gap +8% | KXBTC15M-TEST-1'
        rows=[["2026-01-01T12:00:00Z",q],["2026-01-01T12:00:05Z",q],
              ["2026-01-01T12:06:00Z","SETTLED KXBTC15M-TEST-1 UP @ 0.5 result=yes WON"]]
        self.assertEqual(replay(rows[:1])['trades']['confirmed'],{})
        self.assertEqual(replay(rows[:2])['summary']['confirmed']['open_bets'],1)
        self.assertEqual(replay(rows)['summary']['confirmed']['pnl'],3.86)
        self.assertEqual(bot.status()['settled'],0)
        with self.assertRaises(ValueError):
            replay(reversed(rows))

    def test_full_new_window_can_enter_both_ledgers(self):
        market={'ticker':'KXBTC15M-TEST-99','floor_strike':50000,
                'yes_ask_dollars':.43,'no_ask_dollars':.58,
                'close_time':(datetime.now(timezone.utc)+timedelta(seconds=260)).isoformat()}
        with patch.object(bot,'FIRST','2020-01-01T00:00:00+00:00'), \
             patch.object(bot,'exchange_prices',return_value={'test':50000}), \
             patch.object(bot,'serve'),patch.object(bot.requests,'get') as get, \
             patch.object(bot.time,'sleep',side_effect=[None,None,KeyboardInterrupt]):
            get.return_value.json.return_value={'markets':[market]}
            with self.assertRaises(KeyboardInterrupt):
                bot.run_paper(self.c)
            data=bot.status()
            self.assertEqual(data['comparison']['baseline']['open_bets'],1)
            self.assertEqual(data['comparison']['confirmed']['open_bets'],1)
            self.assertEqual(data['at_risk'],4)

if __name__=='__main__':
    unittest.main()
