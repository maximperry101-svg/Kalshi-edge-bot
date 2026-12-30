import copy
import json
from pathlib import Path
import tempfile
import unittest

import historical_breakout as h


def fixture(asset="BNB", market="archived-001", outcome="UP"):
    opened=1000
    obs=[]
    for s in range(0,630,5):
        obs.append(dict(at=opened+s,spot=100.01 if s>=300 else 100,
                        yes_ask=5000,no_ask=5100,yes_size=10,no_size=10,feeds=3))
    return dict(asset=asset,market=market,opened=opened,closes=1900,
                settled_at=1905,target=100,hour_move=0,outcome=outcome,observations=obs)


class HistoricalBreakoutTests(unittest.TestCase):
    def test_aggregate_and_isolated_by_asset(self):
        d=h.replay([fixture(),fixture("DOGE",outcome="DOWN")],100000)
        for lane in h.LANES:
            self.assertEqual(d["assets"]["BNB"][lane]["wins"],1)
            self.assertEqual(d["assets"]["DOGE"][lane]["losses"],1)
            self.assertEqual(d["assets"]["ZEC"][lane]["markets"],0)
        self.assertNotIn("observations",json.dumps(d))
        self.assertNotIn("side",json.dumps(d))

    def test_reject_current_unsettled_and_duplicate(self):
        m=fixture()
        for now in (1900,1905,1905+h.DELAY-1):
            with self.assertRaises(ValueError): h.replay([m],now)
        with self.assertRaises(ValueError): h.replay([dict(m,outcome=None)],100000)
        with self.assertRaises(ValueError): h.replay([m,m],100000)

    def test_missing_quotes_do_not_generate_simulated_trades(self):
        m=fixture()
        for o in m["observations"]: o["yes_ask"]=None
        d=h.replay([m],100000)
        self.assertEqual(d["assets"]["BNB"]["early"]["closed"],0)

    def test_report_reader_rejects_nonhistorical_and_strips_extras(self):
        d=h.replay([fixture()],100000)
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"results.json"
            self.assertIsNone(h.read_report(100000,p))
            d["assets"]["BNB"]["early"]["side"]="UP"
            p.write_text(json.dumps(d))
            r=h.read_report(100000,p)
            self.assertIsNotNone(r)
            self.assertNotIn("side",r["assets"]["BNB"]["early"])
            self.assertIsNone(h.read_report(1905,p))
            d["assets"]["BNB"]["early"]["wins"]=100
            p.write_text(json.dumps(d))
            self.assertIsNone(h.read_report(100000,p))
