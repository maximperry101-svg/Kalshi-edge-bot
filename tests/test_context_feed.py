import json
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import requests

import context_feed as feed


NOW = int(datetime(2026, 12, 26, 21, 6, tzinfo=timezone.utc).timestamp())
HOUR = NOW - 6 * 60 - 3600
TICKER = "KXBTC15M-26DEC261615-15"
WAIT = {"state": "waiting"}


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


class ContextFeedTests(unittest.TestCase):
    def setUp(self):
        self.btc = {"symbol": "BTC-USD", "price": 49350.25, "candle_time": HOUR,
                    "signal": "HOLD", "ts": stamp(NOW - 180), "note": "exclude"}
        self.hourly = {"monitor": {"state": "online", "checked_at": stamp(NOW - 50)},
                       "recent_signals": [dict(self.btc, symbol="ETH-USD", signal="BUY"), self.btc]}
        self.worker = {"state": "idle", "last_cycle": stamp(NOW - 10)}
        self.entry = {"status": "open", "side": "yes", "created_at": stamp(NOW - 30),
                      "ticker": TICKER, "analysis": "exclude"}
        self.health = {"ok": True, "agent": self.worker}
        self.lab = {"status": self.worker, "config": {"paper_only": True},
                    "paper": {"trades": [self.entry]}, "events": ["exclude"]}
        self.responses = {feed.HOURLY: self.hourly, feed.LAB + "/health": self.health,
                          feed.LAB + "/api/status": self.lab}

    def collect(self, at=NOW):
        with patch.object(feed, "_read", side_effect=self.responses.__getitem__):
            return feed.fetch(at)

    def test_matching_only_with_normalized_side_and_order(self):
        self.lab["paper"]["trades"].extend([
            dict(self.entry, side="no", created_at=stamp(NOW)),
            dict(self.entry, status="settled"), dict(self.entry, side="unknown"),
            dict(self.entry, ticker="KXBTC15M-26DEC261600-00"),
            dict(self.entry, ticker="KXNFL-OTHER"), dict(self.entry, created_at="bad"),
            dict(self.entry, created_at=stamp(NOW + 2)),
            dict(self.entry, created_at=stamp(NOW - 361)),
        ])
        self.assertEqual(self.collect(), {
            "hourly": {"state": "fresh", "candle_time": HOUR,
                       "signal": "HOLD", "price": 49350.25},
            "lab": {"state": "online", "latest": [
                {"ticker": TICKER, "created_at": stamp(NOW), "side": "DOWN"},
                {"ticker": TICKER, "created_at": stamp(NOW - 30), "side": "UP"}]}})
        # Opening of the next market invalidates the previous ticker immediately.
        self.assertEqual(self.collect(NOW + 540)["lab"], {"state": "online", "latest": []})

    def test_stale_or_incomplete_hour_excluded(self):
        for bad in ({"candle_time": HOUR - 3600}, {"candle_time": HOUR + 3600},
                    {"signal": "HOLD!"}, {"ts": stamp(HOUR + 20)}, {"ts": "bad"},
                    {"price": True}, {"price": float("nan")}, {"price": -100}):
            self.hourly["recent_signals"] = [dict(self.btc, **bad)]
            self.assertEqual(self.collect()["hourly"], WAIT)
        self.hourly["recent_signals"] = [self.btc]
        self.hourly["monitor"]["state"] = "degraded"
        self.assertEqual(self.collect()["hourly"], WAIT)
        self.hourly["monitor"]["state"] = "online"
        self.assertEqual(self.collect(NOW + 1200)["hourly"], WAIT)

    def test_lab_health_rejects_error_despite_ok(self):
        self.worker.update(state="error", last_error="database or disk is full", last_cycle=None)
        with patch.object(feed, "_read", side_effect=self.responses.__getitem__) as read:
            self.assertEqual(feed.fetch(NOW)["lab"], WAIT)
            self.assertEqual(read.call_count, 2)
        self.worker.update(state="idle", last_error=None, last_cycle=stamp(NOW - 2200))
        self.assertEqual(self.collect()["lab"], WAIT)
        self.worker["last_cycle"] = stamp(NOW)
        self.lab["config"]["paper_only"] = False
        self.assertEqual(self.collect()["lab"], WAIT)

    def test_feed_failures_isolated(self):
        with patch.object(feed, "_read", side_effect=[requests.Timeout(), self.health, self.lab]):
            status = feed.fetch(NOW)
            self.assertEqual(status["hourly"], WAIT)
            self.assertEqual(status["lab"]["state"], "online")
        self.responses[feed.LAB + "/health"] = {"ok": True, "agent": None}
        status = self.collect()
        self.assertEqual(status["lab"], WAIT)
        self.assertEqual(status["hourly"]["state"], "fresh")

    def test_only_bounded_public_get(self):
        with patch.object(requests, "get") as get:
            response = MagicMock(status_code=200)
            get.return_value.__enter__.return_value = response
            response.iter_content.side_effect = [[json.dumps(self.hourly).encode()],
                                                 [b"x" * (feed.MAX_BYTES + 1)]]
            result = feed.fetch(NOW)
            self.assertEqual(result["lab"], WAIT)
            self.assertEqual(result["hourly"]["state"], "fresh")
            self.assertEqual([c.args[0] for c in get.call_args_list],
                             [feed.HOURLY, feed.LAB + "/health"])
            for call in get.call_args_list:
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertLessEqual(max(call.kwargs["timeout"]), 2)
            response.status_code = 302
            self.assertEqual(feed.fetch(NOW), {"hourly": WAIT, "lab": WAIT})


if __name__ == "__main__":
    unittest.main()
