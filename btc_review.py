"""Read-only BTC review. Replay settled archives separately from forward results."""
from contextlib import closing
from itertools import groupby
import json
import math
from pathlib import Path
import sqlite3
import time

import late_breakout
import scalps
import traders

SNAPSHOT = None
DAY = 86400


def read_db(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True, timeout=2)


def score(values):
    return dict(closed=len(values), wins=sum(x>0 for x in values), pnl=sum(values)/10000)


def replay(events, lab):
    """Require complete range and checkpoint coverage. Never impute missing ticks."""
    first = events[0]
    start, end, key = first['opened'], first['closes'], first['market']
    if end-start != 900 or not key.startswith('KXBTC15M-'):
        return None
    points, quotes = [], []
    for e in events:
        t = e['at']
        if t >= start+630:
            break
        if (e['opened'],e['closes'],e['market'],e['target']) != (start,end,key,first['target']):
            return None
        if not all(math.isfinite(v) and v>0 for v in (e['target'],e['btc'])) or t < start:
            return None
        if t < start+300:
            points.append((t,e['btc']))
        elif t >= start+600:
            if not scalps._valid(e['book']) or abs(t-e['book_time'])>4:
                return None
            quotes.append(e)
    if not traders.opening_range(points,start) or len(quotes)<2 or quotes[0]['at']>start+607:
        return None
    if any(not 0 < b['at']-a['at']<=7 for a,b in zip(quotes,quotes[1:])):
        return None
    # The archived tape didn't store hourly bars. The rule uses only the sign.
    variants = set()
    for sign in (-1,0,1):
        lab.reset()
        lab.db.execute("DELETE FROM late_breakout_l1")  # private in-memory scratch only
        bars = dict(cutoff=start,h1=dict(open=100,close=100+sign))
        for q in quotes:
            lab.step(q,points,q['book'],bars,q['ready'] is True)
            row = lab.db.execute("SELECT side,cost,observed FROM late_breakout_l1").fetchone()
            if row:
                variants.add(tuple(row))
                break
        else:
            return None
    return variants.pop() if len(variants)==1 else None


def archive(db, excluded, now):
    stats = dict(overlap=0, skipped=0, passes=0, unavailable=False, scanned=0)
    values = []
    finals = {m:(side,stamp) for m,side,stamp in db.execute('SELECT market,side,resolved FROM finals')}
    with closing(sqlite3.connect(':memory:')) as scratch:
        lab = late_breakout.LateBreakout(scratch,0)
        seen = set()
        rows = db.execute('SELECT event FROM tape ORDER BY at')
        for market, group in groupby((json.loads(r[0]) for r in rows),lambda e:e['market']):
            if market in seen:
                continue
            seen.add(market)
            stats['scanned'] += 1
            if market in excluded:
                stats['overlap'] += 1
                continue
            side, stamp = finals.get(market,(None,None))
            try:
                events = list(group)
                result = (replay(events,lab) if side in ('UP','DOWN') and
                          events[0]['closes']<=stamp<=now-DAY else None)
            except (TypeError,KeyError,ValueError,IndexError,sqlite3.IntegrityError):
                result = None
            if result is None:
                stats['skipped'] += 1
            elif result[0] is None:
                stats['passes'] += 1
            else:
                values.append(10000*int(result[0]==side)-result[1])
    return dict(stats, **score(values))


def review(db, now):
    seen, values, recent = set(), [], []
    passes = pending = blocked = 0
    start = None
    for key,opened,side,cost,outcome,reason in db.execute(
            'SELECT market,opened,side,cost,outcome,reason FROM late_breakout_l1 WHERE closes<=?',(now,)):
        seen.add(key)
        start = min(start,opened) if start is not None else opened
        if outcome is None:
            pending += 1
        elif side is None:
            passes += 1
            blocked += int(reason=='Quote outside strict fill rules')
        else:
            net = 10000*int(side==outcome)-cost
            values.append(net)
            if opened>=now-7*DAY:
                recent.append(net)
    # Exclude even forward rounds without a captured Late checkpoint.
    seen.update(r[0] for r in db.execute('SELECT market FROM btc_session_v1'))
    return dict(checked=now, start=start, late=score(values), past_week=score(recent),
                passes=passes, blocked=blocked, pending=pending), seen


def run(path, tape):
    global SNAPSHOT
    cached, refresh = None, 0
    while True:
        now = time.time()
        try:
            with closing(read_db(path)) as db:
                report, seen = review(db,now)
            if now >= refresh:
                try:
                    with closing(read_db(tape)) as old:
                        cached = archive(old,seen,now)
                except Exception as exc:
                    cached = dict(unavailable=True)
                    print('BTC archive unavailable',type(exc).__name__,flush=True)
                refresh = now + 6*3600
            SNAPSHOT = dict(report, archive=cached)
            print('BTC review',json.dumps(SNAPSHOT,allow_nan=False),flush=True)
        except Exception as exc:
            print('BTC review delayed',type(exc).__name__,flush=True)
        time.sleep(900)
