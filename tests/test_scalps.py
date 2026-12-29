"""Forward-time paper fills only. No network or external state."""
import json
import sqlite3
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import scalps as s
from opening import fee, top

T = 1798249500
A = "KXBTC15M-26DEC252100-00"
B = "KXBTC15M-26DEC252115-15"


def book(yes=51, no=50, ysize=2, nsize=3):
    return {"yes": (yes*100, ysize), "no": (no*100, nsize)}


class Scalps(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"paper.sqlite"
        self.connect()

    def connect(self):
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        s.setup(self.db)

    def tick(self, sec, side="UP", q=None, ticker=A, all_lanes=False):
        opened = T if ticker == A else T+900
        votes = {k: side for k in s.LANES} if all_lanes else {"trend": side}
        s.step(self.db, ticker, opened, opened+900, T+sec, book() if q is None else q, votes)

    def card(self, lane="trend", ticker=A, q=None):
        obj = s.report(self.db, ticker, q or book())
        json.dumps(obj, allow_nan=False)
        return obj["lanes"][lane]

    def test_entry_and_round_trip_with_both_fees_and_slippage(self):
        q = top({"yes_dollars":[["0.5000","1.12"]], "no_dollars":[["0.4900","1.00"]]})
        self.tick(25, q=q)
        self.assertIsNone(self.card()["open"])
        self.tick(28, q=q)
        pos = self.card()["open"]
        self.assertEqual((pos["price"],pos["signal"],pos["entered"]),(.52,T+25,T+28))
        self.assertEqual(pos["entry_fee"], fee(5200)/10000)
        self.assertEqual(pos["mark"], (4900-5200-fee(5200)-fee(4900))/10000)
        self.assertEqual(self.card()["fees"], 0)
        self.tick(34, q=book(67,34))
        self.assertEqual(self.card()["open"]["reason"], "Exit pending")
        self.tick(37, q=book(64,37))
        card = self.card()
        # Trigger saw 66¢ bid. The next quote had just 63¢, less 1¢ slip = 62¢.
        self.assertIsNone(card["open"])
        self.assertEqual((card["closed"],card["wins"]),(1,1))
        self.assertEqual(card["fees"], (fee(5200)+fee(6200))/10000)
        self.assertEqual(card["pnl"], (6200-5200-fee(5200)-fee(6200))/10000)
        trade = s.report(self.db,A)["recent"][0]
        self.assertEqual((trade["reason"],trade["bid"],trade["exit_price"]),("Profit target",.63,.62))

    def test_fit_recheck_eligibility_and_reject_stale_or_crossed(self):
        self.tick(18)
        self.tick(21)
        self.tick(29)  # stale
        self.tick(29)  # duplicate
        self.tick(28)  # reordered
        self.tick(32)
        self.tick(34, q=book(54,47))  # repriced
        self.assertIsNone(self.card()["open"])
        for i,q in enumerate((book(30,68),book(50,50),book(45,59),book(90,11),
                              book(10,91),book(ysize=Decimal(".44")),book(nsize=.9),
                              book(nsize=float("nan")),{"yes":(0,1)},{})):
            self.tick(35+4*i, q=q)
            self.tick(37+4*i)
            self.assertIsNone(self.card()["open"])
        s.clear()
        self.tick(75)
        self.tick(78, "DOWN")
        self.tick(82, None)
        self.tick(85, "DOWN")
        self.assertIsNone(self.card()["open"])
        self.tick(87, "DOWN")
        self.assertEqual(self.card()["open"]["price"],.51)

    def test_stop_locks_exit_needs_bid_depth_and_survives_restart(self):
        self.tick(20, "DOWN")
        self.tick(22, "DOWN")
        self.tick(26, "DOWN",book(72,29))
        self.assertEqual(self.card()["open"]["trigger_reason"],"Stop")
        self.db.close()
        self.connect()
        self.tick(30, "DOWN",book(68,33,ysize=.8))
        self.assertIsNone(self.card(q=book(68,33,ysize=.8))["open"]["mark"])
        self.tick(33, "DOWN",book(70,31,nsize=.2))
        self.assertEqual(self.card()["pnl"],(2900-5100-fee(5100)-fee(2900))/10000)
        self.assertEqual(self.card()["wins"],0)
        self.assertEqual(self.card()["entries"],1)

    def test_independent_lanes_no_pyramids_three_per_window_and_cooldown(self):
        for t in (40,85,130):
            self.tick(t, all_lanes=True)
            self.tick(t+3, all_lanes=True)
            for delay in (5,8,11):
                self.tick(t+delay, all_lanes=True)
            self.assertEqual(sum(self.card(k)["open"] is not None for k in s.LANES),3)
            self.tick(t+14,"DOWN",all_lanes=True)
            self.tick(t+17,"DOWN",all_lanes=True)
            self.tick(t+30,all_lanes=True)
            self.tick(t+34,all_lanes=True)
            self.assertIsNone(self.card()["open"])
        self.db.close()
        self.connect()
        self.tick(200,all_lanes=True)
        self.tick(203,all_lanes=True)
        for key in s.LANES:
            c = self.card(key)
            self.assertEqual((c["closed"],c["entries"],c["open"]),(3,3,None))
        self.tick(930,ticker=B)
        self.tick(934,ticker=B)
        self.assertEqual(self.card(ticker=B)["entries"],1)

    def test_time_exit_and_final_window(self):
        self.tick(100)
        self.tick(103)
        self.tick(178)
        self.tick(180)
        self.assertEqual(s.report(self.db,A)["recent"][0]["reason"],"Time limit")
        self.tick(790)
        self.tick(794)
        self.tick(835)
        self.tick(838)
        self.assertEqual(s.report(self.db,A)["recent"][0]["reason"],"Closing window")
        self.tick(866)
        self.tick(869)
        self.assertEqual(self.card()["entries"],2)

    def test_missed_exit_and_rollover_wait_for_verified_settlement_only(self):
        self.tick(800, all_lanes=True)
        self.tick(803, all_lanes=True)
        self.tick(899)
        self.tick(900)
        self.tick(926, ticker=B)
        self.tick(929, ticker=B)
        self.assertIsNone(self.card(ticker=B)["open"]["mark"])
        self.assertEqual(self.card(ticker=B)["entries"],0)
        feed = Mock()
        feed.final.side_effect = [ValueError("not ready"),None,"unknown","yes"]
        s.resolve(self.db,feed,T+899)
        feed.final.assert_not_called()
        for now in (930,940,950):
            s.resolve(self.db,feed,T+now)
            self.assertEqual(self.card()["closed"],0)
        s.resolve(self.db,feed,T+960)
        s.resolve(self.db,feed,T+970)
        self.assertEqual(feed.final.call_count,4)
        for k in s.LANES:
            self.assertEqual(self.card(k)["pnl"],(10000-5200-fee(5200))/10000)
            self.assertEqual(self.card(k)["fees"],fee(5200)/10000)
            self.assertEqual(self.card(k)["closed"],1)

    def test_interruption_removes_marks_and_does_not_replay_prior_entry(self):
        self.tick(30)
        s.clear()
        self.tick(33)
        self.assertIsNone(self.card()["open"])
        self.tick(36)
        self.assertIsNotNone(self.card()["open"]["mark"])
        s.clear()
        self.assertIsNone(self.card()["open"]["mark"])
        self.assertEqual(self.card()["state"],"Waiting")
        self.tick(39)
        self.assertIsNotNone(self.card()["open"]["mark"])
        self.assertEqual(self.card()["entries"],1)

    def test_loss_guard_reserves_cost_per_lane(self):
        from unittest.mock import patch
        with patch.object(s,"LIMIT",5200+fee(5200)-1):
            self.tick(20)
            self.tick(23)
            self.assertEqual(self.card()["state"],"Loss limit")
            self.assertIsNone(self.card()["open"])

    def test_equity_uses_closed_ledger_and_exact_loss_counts(self):
        # Read-only reporting over a long, independent synthetic ledger.
        with self.db:
            for i in range(401):
                pnl = (-50,0,100)[i % 3]
                entry_fee,exit_fee=100,100
                self.db.execute('''INSERT INTO scalps(lane,market,opened,closes,side,signal,signal_ask,entered,ask,price,entry_fee,
                    exited,exit_price,exit_fee,pnl,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    ('trend','KXBTC15M-SAMPLE'+str(i),T+i*900,T+(i+1)*900,'UP',T+i*900+20,5000,T+i*900+23,
                     5000,5100,entry_fee,T+i*900+30,5100+entry_fee+exit_fee+pnl,exit_fee,pnl,'Synthetic test'))
        d=s.report(self.db,A);trend=d['lanes']['trend'];curve=d['equity']['trend']
        self.assertEqual((trend['closed'],trend['wins'],trend['losses'],trend['flat']),(401,133,134,134))
        self.assertEqual(curve[0],[0,0.0]);self.assertEqual(curve[-1],[401,trend['pnl']]);self.assertLessEqual(len(curve),162)
        self.assertEqual(d['equity']['reversal'],[[0,0.0]])
        self.assertEqual(d['lanes']['consensus']['closed'],0)
        self.assertEqual(s.report(self.db,A)['equity']['trend'],curve)

    def test_featured_tape_contains_only_strict_breakout_unaffected_by_other_lanes(self):
        def insert(i,lane,strict):
            opened=T+i*900
            c=self.db.execute("""INSERT INTO scalps(lane,market,opened,closes,side,signal,signal_ask,entered,ask,price,entry_fee,
                exited,exit_price,exit_fee,pnl,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (lane,"KXBTC15M-FEATURE"+str(i),opened,opened+900,"UP",opened+300,7000,opened+303,
                 7000,7100,150,opened+905,10000,0,2750,"Final UP"))
            if strict:self.db.execute("INSERT INTO styles_v1(trade,target) VALUES(?,?)",(c.lastrowid,49000))
            return c.lastrowid
        with self.db:
            old=insert(0,"consensus",False)
            focus=insert(1,"consensus",True)
            for i in range(2,30):insert(i,"trend",True)
        d=s.report(self.db,A)
        self.assertNotIn(focus,[r["id"] for r in d["recent"]])
        self.assertEqual([r["id"] for r in d["featured"]],[focus])
        self.assertNotIn(old,[r["id"] for r in d["featured"]])
        self.assertEqual(d["featured"][0]["price"],.71)
        self.assertEqual(d["featured"][0]["pnl"],.275)

    def test_new_period_excludes_existing_open_and_persists_after_restart(self):
        import team
        self.tick(25)
        self.tick(28)
        stamp, cutoff=s.score_start(self.db,T+29)
        self.assertEqual(cutoff,1)
        self.tick(32,q=book(67,34))
        self.tick(36,q=book(65,36))
        self.assertEqual(s.report(self.db,A,after_id=cutoff)['lanes']['trend']['closed'],0)
        self.connect()
        self.assertEqual(s.score_start(self.db,T+60),(stamp,cutoff))
        self.tick(65)
        self.tick(68)
        self.tick(72,q=book(30,71))
        self.tick(76,q=book(31,70))
        self.assertEqual(self.card()['closed'],2)
        cur=s.report(self.db,A,after_id=cutoff)
        a=cur['lanes']['trend']
        self.assertEqual((a['closed'],a['losses'],a['wins']),(1,1,0))
        self.assertEqual(cur['equity']['trend'],[[0,0.0],[1,a['pnl']]])
        feed=Mock()
        feed.final.return_value='yes'
        team.score_holds(self.db,feed,T+920)
        self.assertEqual(team.paired(self.db)['trend']['count'],2)
        self.assertEqual(team.paired(self.db,cutoff)['trend']['count'],1)
        self.assertEqual(team.paired(self.db,cutoff)['trend']['scalp'],a['pnl'])
        self.assertEqual(s.score_start(self.db,T+950),(stamp,cutoff))
