import os, time, math, sqlite3
from datetime import datetime, timezone
import requests

MODE=os.getenv("MODE","paper"); BANKROLL=float(os.getenv("BANKROLL","200"))
MIN_EDGE=float(os.getenv("MIN_EDGE","0.03")); DB=os.getenv("DB_PATH","bot.db")
CAL=0.83; VOL_MULT=0.81
W={"quant":0.54,"momentum":0.09,"meanrev":0.37}

def init():
 c=sqlite3.connect(DB)
 c.execute("CREATE TABLE IF NOT EXISTS paper(id INTEGER PRIMARY KEY,ts TEXT,market TEXT,side TEXT,price REAL,fair REAL,edge REAL,stake REAL,settled INTEGER DEFAULT 0,won INTEGER,pnl REAL)")
 c.execute("CREATE TABLE IF NOT EXISTS boards(market TEXT PRIMARY KEY,first_seen TEXT,last_fair REAL,result TEXT)")
 c.commit(); return c

def cdf(x): return .5*(1+math.erf(x/math.sqrt(2)))
def fnum(v):
 try: return float(v)
 except: return None

def main():
 c=init(); prices=[]; traded=set()
 print(f"V2 BRAIN ONLINE mode={MODE} bankroll={BANKROLL} weights={W}",flush=True)
 while True:
  try:
   p=float(requests.get("https://api.coinbase.com/v2/prices/BTC-USD/spot",timeout=5).json()["data"]["amount"])
   prices.append(p); prices=prices[-600:]
   rets=[math.log(prices[i]/prices[i-1]) for i in range(1,len(prices))]
   vol=(sum(r*r for r in rets)/len(rets))**.5 if len(rets)>10 else 0.0002
   vol=max(vol,0.00005)
   ms=requests.get("https://api.elections.kalshi.com/trade-api/v2/markets",params={"series_ticker":"KXBTC15M","status":"open","limit":5},timeout=10).json().get("markets",[])
   # pick soonest closing
   ms=[m for m in ms if m.get("close_time")]
   ms.sort(key=lambda m:m["close_time"])
   if ms:
    m=ms[0]; target=fnum(m.get("floor_strike")); yes=fnum(m.get("yes_ask_dollars")); no=fnum(m.get("no_ask_dollars"))
    close=datetime.fromisoformat(m["close_time"].replace("Z","+00:00"))
    secs=(close-datetime.now(timezone.utc)).total_seconds()
    if target and secs>0:
     sd=p*vol*VOL_MULT*math.sqrt(secs)
     quant=.5+(cdf((p-target)/max(sd,1e-9))-.5)*CAL
     # momentum: recent drift; meanrev: fade distance
     drift=(prices[-1]-prices[-12])/prices[-12] if len(prices)>=12 else 0
     mom=max(.01,min(.99,quant+drift*8))
     mr=max(.01,min(.99,.5+(quant-.5)*0.65))
     fair=W["quant"]*quant+W["momentum"]*mom+W["meanrev"]*mr
     print(f"BTC ${p:,.0f} target ${target:,.0f} {secs:.0f}s left | fair UP {fair:.1%} (Q{quant:.0%} M{mom:.0%} MR{mr:.0%}) | Kalshi YES {yes} NO {no} | {m.get('ticker')}",flush=True)
     # paper trade once per market if edge after fee
     for side,price,f in [("UP",yes,fair),("DOWN",no,1-fair)]:
      if price and 0.02<price<0.98:
       fee=0.07*price*(1-price); edge=f-price-fee
       key=m["ticker"]+side
       if edge>=MIN_EDGE and key not in traded and secs>45:
        stake=round(min(BANKROLL*0.02, BANKROLL*edge),2)
        c.execute("INSERT INTO paper(ts,market,side,price,fair,edge,stake) VALUES(?,?,?,?,?,?,?)",(datetime.now(timezone.utc).isoformat(),m["ticker"],side,price,f,edge,stake)); c.commit(); traded.add(key)
        print(f"*** PAPER BET {side} @ {price:.2f} fair {f:.1%} edge {edge:.1%} stake ${stake}",flush=True)
   else:
    print(f"BTC ${p:,.0f} no open KXBTC15M market found",flush=True)
  except Exception as e:
   print("loop error:",e,flush=True)
  time.sleep(5)

if __name__=="__main__": main()
