"""Completed BTC/USD bars only. Read outside the three-second trading loop."""
import math
import time

import requests
import cooldown
from traders import ema

KRAKEN = "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=15"
COINBASE = "https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=900"


def compile_bars(rows, cutoff, source):
    bars={}
    for row in rows:
        t=int(row[0])
        if t>=cutoff or t<cutoff-200*900:
            continue
        o,h,l,c=map(float,row[1:5])
        if t%900 or t in bars or not all(math.isfinite(x) and 0<x<1e9 for x in (o,h,l,c)):
            raise ValueError("Bad candle")
        if not l<=min(o,c)<=max(o,c)<=h:
            raise ValueError("Invalid range")
        bars[t]=(o,h,l,c)
    # Exact UTC boundaries, including when a contract starts at :15 or :45.
    def completed(width):
        end=cutoff//width*width
        group=[bars[t] for t in range(end-width,end,900)]
        return dict(end=end,open=group[0][0],high=max(b[1] for b in group),
                    low=min(b[2] for b in group),close=group[-1][3])
    closes=[bars[t][3] for t in range(cutoff-200*900,cutoff,900)]
    return dict(cutoff=cutoff,source=source,ema20=ema(closes,20),ema50=ema(closes,50),
                m15=completed(900),m30=completed(1800),h1=completed(3600))


def fetch(cutoff, asset="BTC"):
    kraken = KRAKEN if asset=="BTC" else KRAKEN.replace("XBTUSD",asset+"USD")
    coinbase = COINBASE.replace("BTC-USD",asset+"-USD")
    for source,url in (("Kraken",kraken),("Coinbase",coinbase)):
        try:
            r=cooldown.get(requests, url,timeout=(2,4),allow_redirects=False)
            r.raise_for_status()
            data=r.json()
            if source=="Kraken":
                if data["error"]:
                    continue
                # Kraken's final row is always uncommitted.
                rows=next(v for k,v in data["result"].items() if k!="last")[:-1]
            else:
                rows=[(a[0],a[3],a[2],a[1],a[4]) for a in data]
            return compile_bars(rows,cutoff,source)
        except (requests.RequestException,ValueError,TypeError,IndexError,KeyError,
                StopIteration,OverflowError,AttributeError):
            continue
    return None


class Feed:
    snapshot=None

    def run(self):
        while True:
            now=time.time()
            boundary=int(now//900)*900
            if now-boundary>=3 and (self.snapshot or {}).get("cutoff")!=boundary:
                bars=fetch(boundary)
                if bars:
                    self.snapshot=bars
                    print("EDGE closed candles",boundary,bars["source"],"15/30/60",flush=True)
                else:
                    print("EDGE candle data pending",flush=True)
            time.sleep(12)
