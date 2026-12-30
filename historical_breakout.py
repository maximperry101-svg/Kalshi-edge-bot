"""Offline Breakout study for archived, officially settled markets.

No network, account access, order placement, live polling or ledger writes.
Input is a JSON array of historical market observations. Output is aggregate
research only, with no individual directions, timestamps or actionable records.
"""
import json
import math
from pathlib import Path
import sys
import time

import traders
from opening import fee
from scalps import SLIP, LIMIT

ASSETS = ("BNB", "DOGE", "HYPE", "NEAR", "XRP", "ZEC")
LANES = ("early", "late")
DELAY = 86400
VERSION = "historical-breakout-v1"
REPORT = Path(__file__).with_name("historical_breakout_results.json")


def number(v):
    return type(v) in (float, int) and math.isfinite(v)


def parse_market(m, now):
    asset, market = m["asset"], m["market"]
    opened, closes, settled = (m[k] for k in ("opened", "closes", "settled_at"))
    target, hour = m["target"], m["hour_move"]
    if (asset not in ASSETS or not isinstance(market,str) or not market or
            not all(number(x) for x in (opened,closes,settled,target,hour)) or
            closes-opened!=900 or target<=0 or not closes<=settled<=now-DELAY or
            m.get("outcome") not in ("UP","DOWN")):
        raise ValueError("Only fully settled, at least 24-hour-old supported markets are accepted")
    points = m["observations"]
    if not isinstance(points,list) or len(points)>2000:
        raise ValueError("Invalid observations")
    previous = opened-1
    for p in points:
        at, spot = p["at"], p["spot"]
        if (not number(at) or not number(spot) or spot<=0 or not opened<=at<closes or at<=previous):
            raise ValueError("Invalid or non-chronological observation")
        previous=at
    return asset,market,opened,closes,settled,target,hour,points


def replay(markets, now):
    """Uses chronological archived quotes and the original normalized range rule.
    Unlike the live engine, report data is aggregated and only produced after
    official settlement and a full day delay. No assumptions about missing quotes.
    """
    if not number(now) or not isinstance(markets,list):
        raise ValueError("Expected a market archive array")
    prepared = [(parse_market(m,now),m["outcome"]) for m in markets]
    prepared.sort(key=lambda x:x[0][2])
    seen=set()
    rows={a:{l:dict(closed=0,wins=0,losses=0,flat=0,pnl=0,markets=0) for l in LANES} for a in ASSETS}
    max_settled=None
    for (asset,market,opened,closes,settled,target,hour,points),outcome in prepared:
        if (asset,market) in seen:
            raise ValueError("Duplicate archived market")
        seen.add((asset,market)); max_settled=max(max_settled or settled,settled)
        history=[]; pending={}; finished=set(); previous=None
        scale=50000/target
        for lane in LANES: rows[asset][lane]["markets"]+=1
        for p in points:
            at,spot=p["at"],p["spot"]
            y,n,ys,ns,feeds=(p.get(k) for k in ("yes_ask","no_ask","yes_size","no_size","feeds"))
            if type(feeds) is not int or feeds<3:
                previous=None; pending.clear(); continue
            history.append((at,spot*scale))
            valid=(type(y) is int and type(n) is int and 0<y<10000 and 0<n<10000 and
                   10000<y+n<=10200 and all(number(v) and v>=1 for v in (ys,ns)) )
            if not valid:
                previous=None; pending.clear(); continue
            ready=previous is not None and 0<at-previous<=7
            previous=at
            if not ready:
                pending.clear(); continue
            for lane in LANES:
                if lane in finished: continue
                late=lane=="late"
                start,end=(600,630) if late else (300,600)
                if not opened+start<=at<opened+end:
                    pending.pop(lane,None); continue
                side,reason=traders.breakout(history,opened,at,50000,spot*scale,hour*scale,late=late)
                if reason=="Incomplete opening range":
                    pending.pop(lane,None); continue
                ask=y if side=="UP" else n if side=="DOWN" else None
                if side and not 1500<=ask<=8500:
                    side,ask,reason=None,None,"Quote outside strict fill rules"
                if not side and not late:
                    pending.pop(lane,None); continue
                key=(side,reason if late else None)
                old=pending.get(lane); pending[lane]=(key,at,ask)
                if not old or old[0]!=key or not 1<=at-old[1]<=7 or (side and ask>old[2]+100):
                    continue
                if not side:
                    finished.add(lane); continue
                cost=ask+SLIP+fee(ask+SLIP); r=rows[asset][lane]
                if not late and r["pnl"]-cost < -LIMIT:
                    continue
                pnl=10000*int(side==outcome)-cost
                r["closed"]+=1; r["wins"]+=int(pnl>0); r["losses"]+=int(pnl<0); r["flat"]+=int(pnl==0); r["pnl"]+=pnl
                finished.add(lane)
    for lanes in rows.values():
        for r in lanes.values(): r["pnl"]/=10000
    return dict(version=VERSION,latest_settlement=max_settled,assets=rows)


def read_report(now, path=REPORT):
    """Fail closed; expose only validated historical aggregates."""
    try:
        d=json.loads(path.read_text())
        if d.get("version")!=VERSION or not number(d.get("latest_settlement")) or d["latest_settlement"]>now-DELAY:
            return None
        result={}
        for asset in ASSETS:
            result[asset]={}
            for lane in LANES:
                r=d["assets"][asset][lane]
                c,w,l,f,m=(r[k] for k in ("closed","wins","losses","flat","markets"))
                if (not all(type(x) is int and x>=0 for x in (c,w,l,f,m)) or c!=w+l+f or c>m or
                    not number(r["pnl"]) or abs(r["pnl"])>c):
                    return None
                result[asset][lane]=dict(closed=c,wins=w,losses=l,flat=f,markets=m,pnl=r["pnl"])
        return dict(version=VERSION,latest_settlement=d["latest_settlement"],assets=result)
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None


if __name__=="__main__":
    if len(sys.argv)!=2:
        sys.exit("Usage: python historical_breakout.py ARCHIVED_MARKETS.json")
    with open(sys.argv[1]) as f:
        result=replay(json.load(f),time.time())
    print(json.dumps(result,indent=2,allow_nan=False))
