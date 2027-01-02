import sqlite3
import unittest
from unittest.mock import Mock, patch

import guide
from late_breakout import compare_history


class FocusTest(unittest.TestCase):
    def test_primary_only_passes_breakout_and_preserves_history(self):
        db, old = sqlite3.connect(":memory:"), sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.addCleanup(old.close)
        feed = Mock()
        t = 1800000000
        engine = guide.Engine(db, old, feed, t, active=True)
        with patch.object(guide.traders, "decide", return_value=(
                dict.fromkeys(guide.traders.RULES, "UP"), "fixture")):
            for at in (t+300,t+303,t+306):
                feed.sample.return_value = (("KXBTC15M-TEST",t,t+900),49490,at,
                    dict(a=49500,b=49501,c=49502),dict(yes=(5100,5),no=(5000,5)),at)
                packet = engine.step(lambda: at)
        self.assertEqual(packet["guide"]["votes"],dict(trend=None,reversal=None,consensus="UP"))
        self.assertEqual(packet["hybrid"]["rounds"],0)
        self.assertEqual(guide.crypto_breakout.FOCUS,{"SOL":("early",),"ETH":("late",)})
        self.assertEqual([r[0] for r in db.execute("SELECT lane FROM scalps")],["consensus"])

    def test_first_entry_even_when_losing_or_flat(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
        CREATE TABLE scalps(id, market, lane, pnl);
        CREATE TABLE styles_v1(trade);
        CREATE TABLE late_breakout_l1(market,side,outcome,cost,closes);
        INSERT INTO scalps VALUES (1,'a','consensus',-4000),(2,'a','consensus',900),
            (3,'b','consensus',0),(4,'d','consensus',NULL);
        INSERT INTO styles_v1 VALUES (1),(2),(3),(4);
        INSERT INTO late_breakout_l1 VALUES ('a','UP','UP',6000,100),
            ('b',NULL,'DOWN',NULL,100),('c','DOWN','DOWN',7000,100),
            ('d','DOWN','UP',8000,100),('e','UP','UP',5000,101),('f','UP',NULL,6000,99);
        """)
        db.execute("PRAGMA query_only=ON")
        h = compare_history(db,0,86500)
        self.assertEqual(h["rounds"],3)
        self.assertEqual(h["hybrid"],dict(closed=3,wins=1,pnl=-.1))
        self.assertEqual(h["late"],dict(closed=2,wins=2,pnl=.7))
        self.assertEqual(h["early"],dict(closed=2,wins=0,pnl=-.4))
