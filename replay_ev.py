"""Offline only. Replay an isolated V18 tape or chronological Railway log JSONL."""
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import scalps
import traders
from ev_shadow import Shadow, calibrated, gate
from execution_adapter import EXECUTOR

QUOTE = re.compile(r'V11 quote (\S+) at=(\S+) BTC=(\S+) target=(\S+) seconds=(\S+) fair=(\S+) yes=(\S+) qty=(\S+) no=(\S+) qty=(\S+) feeds=(\d+)')
ENTRY = re.compile(r'ROUND 2 paper main (\S+) (UP|DOWN) 1 @ (\S+) fee=\S+ model=(\S+)')
FINAL = re.compile(r'ROUND 2 settled (\S+) (yes|no)')


def stats(values):
    return dict(closed=len(values),net=round(sum(values)/10000,4),
                cents_per_trade=round(sum(values)/len(values)/100,3) if values else None)


def compare(events):
    """Cold start both policies. No access to outcomes before their release."""
    with closing(sqlite3.connect(':memory:')) as control, closing(sqlite3.connect(':memory:')) as trial:
        scalps.setup(control)
        sim = Shadow(trial)
        results = {}
        source = SimpleNamespace(final=results.get)
        ticks = 0
        for e in sorted(events,key=lambda event:event['at']):
            if 'result' in e:
                market=e['market']
                if results.setdefault(market,e['result'])!=e['result']:
                    raise ValueError("Conflicting results")
                scalps.resolve(control,source,e['at'])
                sim.settle(market,e['result'],e['at'])
                continue
            ticks+=1
            if e.get('reset'):
                scalps.clear()
            scalps.step(control,e['market'],e['opened'],e['closes'],e['at'],e['book'],e['votes'],e)
            sim.tick(e,record=False)
        report=dict(ticks=ticks,lanes={})
        for lane in traders.RULES:
            row={}
            for key,db,table in [('before',control,'scalps'),('after',trial,'trades')]:
                pnl=[p for p, in db.execute(f"SELECT pnl FROM {table} WHERE lane=?",(lane,))]
                row[key]=dict(stats([p for p in pnl if p is not None]),pending=pnl.count(None))
            report['lanes'][lane]=row
        report['shadow']=sim.report()
        return report


def tape(path):
    with closing(sqlite3.connect(Path(path).absolute().as_uri()+'?mode=ro',uri=True)) as db:
        events=[json.loads(e) for e, in db.execute('SELECT event FROM tape ORDER BY at')]
        events.extend(dict(market=m,result='yes' if s=='UP' else 'no',at=t)
                      for m,s,t in db.execute('SELECT market,side,resolved FROM finals'))
    return compare(events)


def filter_result(entries, finals):
    before,after=[],[]
    with closing(sqlite3.connect(':memory:')) as db:
        Shadow(db)
        seen=set()
        for at,m,side,ask,raw in sorted(entries):
            if m not in finals or m in seen:
                continue
            seen.add(m)
            result,resolved=finals[m]
            if resolved<=at:
                raise ValueError("Entry after result")
            won=int((side=='UP')==(result=='yes'))
            bucket,prob,_=calibrated(db,'main',raw,at)
            db.execute("INSERT INTO reliability VALUES(?,?,?,?,?,?,?,?)",
                       ('main',m,bucket,raw,side,None,won,resolved))
            net=won*10000-sum(EXECUTOR.fill(ask))
            before.append(net)
            if gate(ask,prob)=='accepted':
                after.append(net)
    return dict(before=stats(before),after=stats(after))


def round2(db):
    """Read-only sensitivity check. Same one-cent slippage and fees on both arms."""
    entries,finals=[],{}
    for at,m,side,ask,raw,won,resolved in db.execute("""SELECT entered,market,side,price,fair,won,resolved
            FROM fills WHERE lane='main' AND won IS NOT NULL AND resolved IS NOT NULL ORDER BY entered"""):
        entries.append((at,m,side,ask,raw))
        finals[m]=('yes' if (side=='UP')==bool(won) else 'no',resolved)
    return filter_result(entries,finals)


def historical(rows):
    """V11 lacks higher-timeframe candles. Use unfiltered local patterns in BOTH arms.
    Separately evaluate price/edge filters on logged Round 2 Main fills only.
    """
    events, history, entries, finals = [], [], [], {}
    last_market=None
    for stamp,message in rows:
        logged=datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp()
        if match:=FINAL.fullmatch(message):
            m,result=match.groups()
            finals.setdefault(m,(result,logged))
            events.append(dict(result=result,at=logged,market=m))
        if match:=ENTRY.match(message):
            m,side,price,prob=match.groups()
            entries.append((logged,m,side,round(float(price)*10000),float(prob)))
        match=QUOTE.fullmatch(message)
        if not match:
            continue
        m,ts,*fields=match.groups()
        at=datetime.fromisoformat(ts).timestamp()
        btc,target,left,fair,y,yq,n,nq,feeds=map(float,fields)
        end=round(at+left)
        if feeds<3 or end%900 or not 0<left<=900 or not 1<y+n<=2:
            history=[]
            continue
        if last_market!=m or (history and at-history[-1][0]>7):
            history=[]
        last_market=m
        mid=(1+y-n)/2
        history.append((at,btc,mid))
        votes=dict.fromkeys(traders.RULES)
        if at-history[0][0]>=30:
            flow=mid-min(history,key=lambda r:abs(at-r[0]-12))[2]
            votes['reversal']=traders.sweep([(t,p) for t,p,_ in history],flow)
            if not votes['reversal']:
                votes['trend']=traders.pullback([p for _,p,_ in history],flow)
            votes['consensus']=traders.breakout(history,end-900,at,target,btc)[0]
        events.append(dict(at=at,opened=end-900,closes=end,market=m,btc=btc,target=target,
            fair_up=fair,book={'yes':(round(y*10000),yq),'no':(round(n*10000),nq)},
            votes=votes,ready=len(history)>=2,reset=len(history)==1))
    report=compare(events)
    report['markets']=len({e['market'] for e in events if 'book' in e})
    report['main_hold_only_same_costs']=filter_result(entries,finals)
    return report


if __name__=='__main__':
    data=tape(sys.argv[1]) if len(sys.argv)>1 else historical(json.loads(s) for s in sys.stdin if s.strip())
    print(json.dumps(data,indent=2))
