"""SOL five-minute settled-paper receipt audit (offline only).

Accepts a JSON array exported from a historical simulator:
asset="SOL", paper=true, market_id, round_open, round_close, settled_at
(Unix seconds), total_cost_cents (including fees), payout_cents (gross).
All records must be at least 24 hours old. One receipt per market.
No market feeds, trading rules, order submission, or live signals.
"""
import json
import sys
import time
import unittest
from pathlib import Path

DELAY = 86400

def audit(rows, now):
    if not isinstance(rows, list) or type(now) is not int:
        raise ValueError("Expected an array of historical receipts and integer timestamp")
    seen = set()
    records = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid receipt")
        market = row.get("market_id")
        opened, closed, settled, cost, payout = (
            row.get(k) for k in ("round_open", "round_close", "settled_at",
                                  "total_cost_cents", "payout_cents"))
        if (row.get("asset") != "SOL" or row.get("paper") is not True
            or not isinstance(market, str) or not market or market in seen
            or not all(type(x) is int for x in (opened, closed, settled, cost, payout))
            or opened < 0 or closed - opened != 300 or not closed <= settled <= now-DELAY
            or cost <= 0 or payout < 0):
            raise ValueError("Only unique, settled SOL five-minute paper receipts aged 24h+")
        seen.add(market)
        records.append((settled, market, cost, payout))
    records.sort()
    wins = losses = flat = net = spent = gross = streak = longest = peak = drawdown = 0
    worst = 0
    for _, _, cost, payout in records:
        pnl = payout - cost
        wins += pnl > 0
        losses += pnl < 0
        flat += pnl == 0
        streak = streak + 1 if pnl < 0 else 0
        longest = max(longest, streak)
        worst = min(worst, pnl)
        spent += cost
        gross += payout
        net += pnl
        peak = max(peak, net)
        drawdown = max(drawdown, peak-net)
    count = len(records)
    return {"study": "SOL 5-minute historical paper audit", "closed": count,
            "wins": wins, "losses": losses, "flat": flat,
            "win_rate_pct": round(100*wins/count, 2) if count else None,
            "spent_cents": spent, "payout_cents": gross, "net_cents": net,
            "avg_cost_cents": round(spent/count, 2) if count else None,
            "largest_loss_cents": -worst, "max_drawdown_cents": drawdown,
            "longest_losing_streak": longest,
            "status": "historical results" if count else "archive needed"}

class Tests(unittest.TestCase):
    def receipt(self, market="a", cost=70, payout=100):
        return dict(asset="SOL", paper=True, market_id=market, round_open=100,
                    round_close=400, settled_at=401, total_cost_cents=cost,
                    payout_cents=payout)
    def test_empty(self):
        self.assertIsNone(audit([], 100000)["win_rate_pct"])
    def test_totals(self):
        r = audit([self.receipt(), self.receipt("b",80,0)], 100000)
        self.assertEqual((r["closed"],r["net_cents"],r["max_drawdown_cents"]), (2,-50,80))
    def test_fresh(self):
        with self.assertRaises(ValueError):
            audit([self.receipt()], 500)
    def test_wrong_window(self):
        r=self.receipt()
        r["round_close"]=1000
        with self.assertRaises(ValueError):
            audit([r], 100000)
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            audit([self.receipt(),self.receipt()], 100000)
    def test_live(self):
        r=self.receipt()
        r["paper"]=False
        with self.assertRaises(ValueError):
            audit([r], 100000)

if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        unittest.main(argv=[sys.argv[0]])
    elif len(sys.argv)==2:
        print(json.dumps(audit(json.loads(Path(sys.argv[1]).read_text()), int(time.time())), indent=2))
    else:
        sys.exit("Usage: python sol_five_minute_audit.py ARCHIVE.json | --self-test")
