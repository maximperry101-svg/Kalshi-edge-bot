import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from breakout_budget import Budget, Denied, START, budget_path


class BreakoutBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=budget_path(Path(self.tmp.name)/"bot.db")
        self.budget=Budget(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def reserve(self, i=0, lane="early", side="UP", ask=8500):
        remaining=450 if lane=="early" else 290
        end=1000+i*900
        return self.budget.reserve(lane=lane,market=f"KXBTC15M-TEST-{i}",side=side,
            ask=ask,entered=end-remaining,closes=end,now=end-remaining+1)

    def test_default_disabled_and_separate(self):
        self.assertTrue(self.budget.status()["stopped"])
        self.assertFalse((Path(self.tmp.name)/"bot.db").exists())
        with self.assertRaises(Denied):
            self.reserve()

    def test_shared_cap_and_no_duplicate(self):
        self.budget.arm_for_test()
        first=self.reserve()
        with self.assertRaises(Denied): self.reserve()
        with self.assertRaises(Denied): self.reserve(lane="late",side="DOWN")
        for i in range(1,5): self.reserve(i)
        self.assertEqual(self.budget.status()["pending"],44500)
        with self.assertRaises(Denied): self.reserve(6)
        self.assertEqual(self.budget.status()["cash"],5500)
        self.budget.confirm_no_fill(first["client_id"])
        self.assertEqual(self.budget.status()["cash"],14400)
        with self.assertRaises(Denied): self.reserve()

    def test_winnings_and_losses_persist(self):
        self.budget.arm_for_test()
        r=self.reserve(ask=6000)
        self.budget.confirm_fill(r["client_id"],exchange_id="test-1",cost=6250,count=1)
        with self.assertRaises(Denied): self.budget.settle(r["client_id"],outcome="UP",now=999)
        self.budget.settle(r["client_id"],outcome="UP",now=1000)
        self.assertEqual(self.budget.status()["cash"],START+3750)
        r=self.reserve(1,lane="late",ask=6000)
        self.budget.confirm_fill(r["client_id"],exchange_id="test-2",cost=6250,count=1)
        self.budget.settle(r["client_id"],outcome="DOWN",now=1900)
        again=Budget(self.path)
        self.assertEqual(again.status()["cash"],START-2500)
        self.assertEqual(again.status()["realized_net"],-2500)
        with self.assertRaises(Denied): again.settle(r["client_id"],outcome="UP",now=2000)

    def test_restart_and_ambiguous_fill_halt(self):
        self.budget.arm_for_test()
        r=self.reserve()
        self.budget.recover()
        self.assertTrue(self.budget.status()["stopped"])
        self.assertEqual(self.budget.status()["unknown"],1)
        with self.assertRaises(Denied): self.budget.arm_for_test()
        self.budget.confirm_no_fill(r["client_id"])
        self.budget.arm_for_test()
        r=self.reserve(1)
        with self.assertRaises(Denied):
            self.budget.confirm_fill(r["client_id"],exchange_id="x",cost=9000,count=1)
        self.assertTrue(self.budget.status()["stopped"])
        self.assertEqual(self.budget.status()["unknown"],1)

    def test_concurrent_reservation_never_exceeds_pool(self):
        self.budget.arm_for_test()
        def try_order(i):
            try: return self.reserve(i)
            except Denied: return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(try_order,range(20)))
        self.assertEqual(sum(x is not None for x in result),5)
        self.assertLessEqual(self.budget.status()["exposure"],START)

    def test_stale_and_other_markets_denied(self):
        self.budget.arm_for_test()
        for lane,market,now in (("sweep","KXBTC15M-TEST",551),
                                ("early","KXETH15M-TEST",551),
                                ("early","KXBTC15M-TEST",555)):
            with self.assertRaises(Denied):
                self.budget.reserve(lane=lane,market=market,side="UP",ask=6000,
                    entered=550,closes=1000,now=now)
