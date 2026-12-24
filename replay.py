"""Offline comparison. Pipe chronologically ordered [UTC timestamp, log message] JSON lines.

Use one service only. This replays rounded logged quotes with the original forecasts
and V10 fee estimate. It never contacts a service, writes a ledger or trains the bot.
Prices are hypothetical fills. Missing samples cannot be reconstructed.
"""
import json
import re
import sys
from datetime import datetime, timezone
from paper_lab import Confirmation, candidate, profit, score, STOP_PNL

TICK = re.compile(r'BTCmed .+? (\d+)s \| fair UP ([\d.]+)% .*?YES ask (\S+) .*?NO ask (\S+) .*?\| (KXBTC15M-[\w-]+)$')
RESULT = re.compile(r'SETTLED (KXBTC15M-[\w-]+) .*?result=(yes|no)\b')


def replay(rows):
    confirm = Confirmation()
    trades = {'baseline':{}, 'confirmed':{}}
    results = {}
    last = None
    tick_count = 0
    for stamp, message in rows:
        dt = datetime.fromisoformat(stamp.replace("Z","+00:00"))
        at = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
        if last is not None and at < last:
            raise ValueError("Use chronological rows from one service")
        last = at
        result = RESULT.match(message)
        if result:
            market, outcome = result.groups()
            if market in results and results[market] != outcome:
                raise ValueError("Conflicting results for "+market)
            results[market] = outcome
            for ledger in trades.values():
                if market in ledger:
                    b = ledger[market]
                    won = (b["side"]=="UP") == (outcome=="yes")
                    b.update(settled=True, won=int(won), pnl=profit(b['price'], b['stake'], won))
            continue
        match = TICK.match(message)
        if not match:
            if message.startswith(('BTCmed', 'loop error')):
                confirm.last = None
            continue
        secs, fair, yes, no, market = match.groups()
        if market in results:
            continue
        tick_count += 1
        try:
            pick = candidate(float(fair)/100,float(yes),float(no),int(secs),200,.03)
        except ValueError:
            pick = None
        delayed = confirm.observe(market,at,int(secs),pick)
        for key, entry in [('baseline',pick),('confirmed',delayed)]:
            ledger = trades[key]
            if not entry or market in ledger:
                continue
            if round(sum(b['pnl'] or 0 for b in ledger.values()),2) <= STOP_PNL:
                continue
            ledger[market]=dict(side=entry.side, price=entry.price, stake=entry.stake,
                                when=stamp, settled=False, won=None, pnl=None)
    summary = {k:score((b['settled'],b['won'],b['pnl']) for b in ledger.values())
               for k,ledger in trades.items()}
    return dict(summary=summary,ticks=tick_count,trades=trades)


if __name__ == '__main__':
    print(json.dumps(replay(json.loads(line) for line in sys.stdin if line.strip()),indent=2))
