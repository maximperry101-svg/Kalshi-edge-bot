import os, time, math, sqlite3, statistics, json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime, timezone
import requests

MODE=os.getenv("MODE","paper"); BANKROLL=float(os.getenv("BANKROLL","200"))
MIN_EDGE=float(os.getenv("MIN_EDGE","0.05")); DB=os.getenv("DB_PATH", (os.getenv("RAILWAY_VOLUME_MOUNT_PATH",".")+"/bot.db"))
CAL=0.55; VOL_MULT=0.81
W={"quant":0.54,"momentum":0.09,"meanrev":0.37}

def init():
 c=sqlite3.connect(DB)
 c.execute("CREATE TABLE IF NOT EXISTS paper(id INTEGER PRIMARY KEY,ts TEXT,market TEXT,side TEXT,price REAL,fair REAL,edge REAL,stake REAL,q REAL,mom REAL,mr REAL,settled INTEGER DEFAULT 0,won INTEGER,pnl REAL)")
 c.execute("CREATE TABLE IF NOT EXISTS dip(id INTEGER PRIMARY KEY,ts TEXT,market TEXT,side TEXT,price REAL,fair REAL,edge REAL,stake REAL,reason TEXT,settled INTEGER DEFAULT 0,won INTEGER,pnl REAL)"); c.commit(); return c

def cdf(x): return .5*(1+math.erf(x/math.sqrt(2)))
def fnum(v):
 try: return float(v)
 except: return None

def exchange_prices():
 out={}
 try: out["coinbase"]=float(requests.get("https://api.coinbase.com/v2/prices/BTC-USD/spot",timeout=5).json()["data"]["amount"])
 except Exception: pass
 try: out["kraken"]=float(requests.get("https://api.kraken.com/0/public/Ticker",params={"pair":"XBTUSD"},timeout=5).json()["result"]["XXBTZUSD"]["c"][0])
 except Exception: pass
 try: out["bitstamp"]=float(requests.get("https://www.bitstamp.net/api/v2/ticker/btcusd/",timeout=5).json()["last"])
 except Exception: pass
 try: out["gemini"]=float(requests.get("https://api.gemini.com/v1/pubticker/btcusd",timeout=5).json()["last"])
 except Exception: pass
 return out

def settle(c):
 rows=c.execute("SELECT id,market,side,price,stake FROM paper WHERE settled=0").fetchall()
 for id_,ticker,side,price,stake in rows:
  try:
   m=requests.get(f"https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}",timeout=10).json().get("market",{})
   result=m.get("result")
   if result in ("yes","no"):
    won=1 if (side=="UP")==(result=="yes") else 0
    fee=0.07*price*(1-price)*(stake/price)
    pnl=(stake/price-stake-fee) if won else (-stake-fee)
    c.execute("UPDATE paper SET settled=1,won=?,pnl=? WHERE id=?",(won,round(pnl,2),id_)); c.commit()
    tot=c.execute("SELECT COUNT(*),SUM(won),ROUND(SUM(pnl),2) FROM paper WHERE settled=1").fetchone()
    print(f"SETTLED {ticker} {side} @ {price:.2f} result={result} {'WON' if won else 'LOST'} pnl ${pnl:+.2f} | RECORD {tot[1]}/{tot[0]} total pnl ${tot[2]}",flush=True)
  except Exception as e:
   print("settle error:",e,flush=True)


def settle_dip(c):
 rows=c.execute("SELECT id,market,side,price,stake FROM dip WHERE settled=0").fetchall()
 for id_,ticker,side,price,stake in rows:
  try:
   m=requests.get(f"https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}",timeout=10).json().get("market",{})
   result=m.get("result")
   if result in ("yes","no"):
    won=1 if (side=="UP")==(result=="yes") else 0
    fee=0.07*price*(1-price)*(stake/price)
    pnl=(stake/price-stake-fee) if won else (-stake-fee)
    c.execute("UPDATE dip SET settled=1,won=?,pnl=? WHERE id=?",(won,round(pnl,2),id_)); c.commit()
    print(f"DIP SETTLED {side} @ {price:.2f} {'WON' if won else 'LOST'} pnl ${pnl:+.2f}",flush=True)
  except Exception as e: print("dip settle error:",e,flush=True)

def overseer(c):
 rows=c.execute("SELECT side,won,q,mom,mr,fair FROM paper WHERE settled=1 AND q IS NOT NULL").fetchall()
 if len(rows)<30:
  print(f"OVERSEER learning: {len(rows)}/30 settled bets before first reweight",flush=True); return
 scores={"quant":0,"momentum":0,"meanrev":0}; cal_err=0
 for side,won,q,mom,mr,fair in rows:
  y=1 if won else 0
  # convert UP predictions to probability of chosen side winning
  pq=q if side=="UP" else 1-q; pm=mom if side=="UP" else 1-mom; pr=mr if side=="UP" else 1-mr
  scores["quant"]+=(pq-y)**2; scores["momentum"]+=(pm-y)**2; scores["meanrev"]+=(pr-y)**2
  cal_err+=fair-y
 n=len(rows)
 # lower Brier = better; softmax-ish inverse weighting with floors/caps
 inv={k:1/(v/n+0.05) for k,v in scores.items()}; tot=sum(inv.values())
 for k in W: W[k]=max(0.05,min(0.70,0.8*W[k]+0.2*(inv[k]/tot)))
 t=sum(W.values())
 for k in W: W[k]/=t
 global CAL
 CAL=max(0.60,min(1.0,CAL-cal_err/n*0.10))
 print(f"OVERSEER reweight after {n} bets: quant {W['quant']:.0%} momentum {W['momentum']:.0%} meanrev {W['meanrev']:.0%} calibration {CAL:.2f} brier Q{scores['quant']/n:.3f} M{scores['momentum']/n:.3f} MR{scores['meanrev']/n:.3f}",flush=True)


LAST={}; HIST=[]
def page(data):
 pnl=data["pnl"]; col="#22c55e" if pnl>=0 else "#ef4444"
 wr=(100*data["wins"]/data["settled"]) if data["settled"] else 0
 lt=data.get("last_tick") or {}
 rows=""
 for b in data["recent_bets"]:
  if not b["settled"]: res='<span style="color:#f59e0b">OPEN</span>'; pl="—"
  elif b["won"]: res='<span style="color:#22c55e">WON</span>'; pl=f"${b['pnl']:+.2f}"
  else: res='<span style="color:#ef4444">LOST</span>'; pl=f"${b['pnl']:+.2f}"
  rows+=f"<tr><td>{b['side']}</td><td>{b['price']*100:.0f}¢</td><td>{b['fair']:.0%}</td><td>{b['edge']:.1%}</td><td>${b['stake']:.2f}</td><td>{res}</td><td>{pl}</td></tr>"
 dip=data.get("dip",{}); dbets=dip.get("bets",[])
 drows=""
 for b in dbets:
  res='<span style="color:#f59e0b">OPEN</span>' if not b["settled"] else ('<span style="color:#22c55e">WON</span>' if b["won"] else '<span style="color:#ef4444">LOST</span>')
  pl="—" if not b["settled"] else f"${b['pnl']:+.2f}"
  drows+=f"<tr><td>{b['side']}</td><td>{b['price']*100:.0f}¢</td><td>{b['fair']:.0%}</td><td>{b['edge']:.1%}</td><td>{res}</td><td>{pl}</td></tr>"
 open_dip=[b for b in dbets if not b["settled"]]
 open_main=[b for b in data["recent_bets"] if not b["settled"]]
 sig=""
 if open_dip:
  b=open_dip[0]; sig=f"<div class=card style='border:2px solid #f59e0b'><h2>🎯 DIP HUNTER SAYS</h2><div class=big>BET {b['side']} @ {b['price']*100:.0f}¢</div><p>$1 copy bet pays about ${1/b['price']:.2f} if it hits · bot fair {b['fair']:.0%} · edge {b['edge']:.1%}<br><span class=muted>{b['reason']}</span></p></div>"
 elif open_main:
  b=open_main[0]; sig=f"<div class=card style='border:2px solid #22c55e'><h2>🎯 MAIN BOT SAYS</h2><div class=big>BET {b['side']} @ {b['price']*100:.0f}¢</div><p>bot fair {b['fair']:.0%} · edge {b['edge']:.1%} · stake ${b['stake']:.2f}</p></div>"
 else:
  sig="<div class=card><h2>🎯 Signal</h2><p class=muted>No bet right now. Waiting for edge…</p></div>"
 hist=json.dumps(data.get("history",[]))
 chart=f"""<div class=card><h2>Live BTC vs target (this board)</h2><canvas id=ch width=800 height=300 style='width:100%'></canvas><p class=muted>White = BTC · orange dashed = target to beat. Above target = UP winning.</p></div><script>const H={hist};const c=document.getElementById('ch'),x=c.getContext('2d');if(H.length>1){{let vs=H.flatMap(h=>[h.btc,h.target]),mn=Math.min(...vs),mx=Math.max(...vs),pad=(mx-mn)*0.15+1;mn-=pad;mx+=pad;const X=i=>i/(H.length-1)*780+10,Y=v=>290-(v-mn)/(mx-mn)*280;x.strokeStyle='#f59e0b';x.setLineDash([6,6]);x.beginPath();H.forEach((h,i)=>i?x.lineTo(X(i),Y(h.target)):x.moveTo(X(i),Y(h.target)));x.stroke();x.setLineDash([]);x.strokeStyle='#fff';x.lineWidth=2.5;x.beginPath();H.forEach((h,i)=>i?x.lineTo(X(i),Y(h.btc)):x.moveTo(X(i),Y(h.btc)));x.stroke();}}</script>"""
 dipcard=f"<div class=card><h2>🕳️ Dip Hunter (shadow, $1 bets)</h2><p>Record <b>{dip.get('record','0/0')}</b> · P&L <b>${dip.get('pnl',0):+.2f}</b></p><table><tr><th>Side</th><th>Paid</th><th>Fair</th><th>Edge</th><th>Result</th><th>P&L</th></tr>{drows}</table></div>"
 sb=[b for b in data["recent_bets"] if b["settled"]]
 stats=""
 if sb:
  ap=sum(b["price"] for b in sb)/len(sb); af=sum(b["fair"] for b in sb)/len(sb); ae=sum(b["edge"] for b in sb)/len(sb)
  stats=f"<div class=card><h2>Diagnosis (last {len(sb)} settled)</h2><p>Avg price paid <b>{ap*100:.0f}¢</b> · avg bot fair <b>{af:.0%}</b> · avg claimed edge <b>{ae:.1%}</b><br><span class=muted>If fair % is much higher than win %, the bot is overconfident.</span></p></div>"
 eq=[]; run=200
 for b in reversed([x for x in data["recent_bets"] if x["settled"]]):
  run+=b["pnl"]; eq.append(round(run,2))
 eqj=json.dumps(eq)
 wb="".join(f"<p>{n} <b>{data['weights'][k]:.0%}</b></p><div style='background:#243140;border-radius:6px;height:10px'><div style='background:#38bdf8;height:10px;border-radius:6px;width:{data['weights'][k]*100:.0f}%'></div></div>" for k,n in [("quant","Quant"),("momentum","Momentum"),("meanrev","Mean-reversion")])
 equity=f"""<div class=card><h2>Equity curve (recent settled)</h2><canvas id=eq width=800 height=180 style='width:100%'></canvas></div><div class=card><h2>Bot team</h2>{wb}<p class=muted>Calibration {data['calibration']:.2f} · edge bar 5% · max price 65¢ · stake $4 flat</p></div><script>const E={eqj};const ec=document.getElementById('eq'),ex=ec.getContext('2d');if(E.length>1){{let mn=Math.min(...E,200),mx=Math.max(...E,200),pd=(mx-mn)*0.2+1;mn-=pd;mx+=pd;const X=i=>i/(E.length-1)*780+10,Y=v=>170-(v-mn)/(mx-mn)*160;ex.strokeStyle='#475569';ex.setLineDash([5,5]);ex.beginPath();ex.moveTo(0,Y(200));ex.lineTo(800,Y(200));ex.stroke();ex.setLineDash([]);ex.strokeStyle=E[E.length-1]>=200?'#22c55e':'#ef4444';ex.lineWidth=2.5;ex.beginPath();E.forEach((v,i)=>i?ex.lineTo(X(i),Y(v)):ex.moveTo(X(i),Y(v)));ex.stroke();}}</script>"""
 board=""
 if lt:
  mm=int(lt.get('secs_left',0))//60; ss=int(lt.get('secs_left',0))%60
  up_e=lt.get('fair_up',0)-(lt.get('yes_ask') or 0); dn_e=(1-lt.get('fair_up',0))-(lt.get('no_ask') or 0)
  tiles=f"<div class=grid><div style='background:#14532d;border-radius:14px;padding:18px;text-align:center'><div style='font-size:20px;font-weight:800;color:#4ade80'>▲ UP</div><div class=big>{(lt.get('yes_ask') or 0)*100:.0f}¢</div><div>bot fair {lt.get('fair_up',0):.0%} · edge {up_e:+.0%}</div></div><div style='background:#450a0a;border-radius:14px;padding:18px;text-align:center'><div style='font-size:20px;font-weight:800;color:#f87171'>▼ DOWN</div><div class=big>{(lt.get('no_ask') or 0)*100:.0f}¢</div><div>bot fair {1-lt.get('fair_up',0):.0%} · edge {dn_e:+.0%}</div></div></div><p style='text-align:center;font-size:22px'>⏱ {mm}:{ss:02d} left</p>"
  board=f"""<div class=card><h2>Current board</h2>{tiles}<p>BTC <b>${lt.get('btc',0):,.0f}</b> · target ${lt.get('target',0):,.0f} · diff ${lt.get('diff',0):+,.0f}<br>{lt.get('secs_left','?')} seconds left · bot fair UP <b>{lt.get('fair_up',0):.0%}</b><br>Kalshi UP ask {lt.get('yes_ask')} · DOWN ask {lt.get('no_ask')}</p></div>"""
 return f"""<!doctype html><html><head><meta name=viewport content='width=device-width,initial-scale=1'><meta http-equiv=refresh content=15><title>Kalshi Edge Bot</title><style>body{{background:#0b0f14;color:#e5e7eb;font-family:system-ui;margin:0;padding:16px}} .card{{background:#121a22;border:1px solid #243140;border-radius:16px;padding:16px;margin:12px 0}} h1{{font-size:22px}} h2{{font-size:16px;color:#9ca3af}} .big{{font-size:44px;font-weight:800}} .grid{{display:grid;grid-template-columns:1fr 1fr;gap:10px}} .num{{font-size:26px;font-weight:700}} table{{width:100%;border-collapse:collapse;font-size:14px}} td,th{{padding:8px 4px;border-bottom:1px solid #243140;text-align:left}} .muted{{color:#9ca3af;font-size:13px}}</style></head><body>
<h1>🤖 Kalshi Edge Bot <span class=muted>{data['mode'].upper()} mode · auto-refresh 15s</span></h1>
<div class=card><h2>OWNER'S BOX</h2><div class=big style='color:{col}'>${data['capital']:,.2f}</div><p style='color:{col};font-size:20px'>P&L ${pnl:+.2f}</p><div class=grid><div>Record<div class=num>{data['record']}</div></div><div>Win rate<div class=num>{wr:.0f}%</div></div><div>Open bets<div class=num>{data['open_bets']}</div></div><div>Money at risk<div class=num>${data['at_risk']:.2f}</div></div></div></div>
{sig}{chart}{board}{stats}{equity}{dipcard}
<div class=card><h2>Recent bets (newest first)</h2><table><tr><th>Side</th><th>Paid</th><th>Bot fair</th><th>Edge</th><th>Stake</th><th>Result</th><th>P&L</th></tr>{rows}</table></div>
<div class=card><h2>Bot team weights</h2><p>Quant {data['weights']['quant']:.0%} · Momentum {data['weights']['momentum']:.0%} · Mean-reversion {data['weights']['meanrev']:.0%}<br><span class=muted>Calibration {data['calibration']:.2f} · raw data at /status.json</span></p></div>
</body></html>"""
class H(BaseHTTPRequestHandler):
 def log_message(self,*a): pass
 def do_GET(self):
  try:
   c=sqlite3.connect(DB)
   r=c.execute("SELECT COUNT(*),COALESCE(SUM(won),0),COALESCE(ROUND(SUM(pnl),2),0) FROM paper WHERE settled=1").fetchone()
   o=c.execute("SELECT COUNT(*),COALESCE(ROUND(SUM(stake),2),0) FROM paper WHERE settled=0").fetchone()
   bets=c.execute("SELECT ts,market,side,price,fair,edge,stake,settled,won,pnl FROM paper ORDER BY id DESC LIMIT 20").fetchall()
   dr=c.execute("SELECT COUNT(*),COALESCE(SUM(won),0),COALESCE(ROUND(SUM(pnl),2),0) FROM dip WHERE settled=1").fetchone()
   dbets=c.execute("SELECT ts,side,price,fair,edge,stake,reason,settled,won,pnl FROM dip ORDER BY id DESC LIMIT 20").fetchall()
   c.close()
   data={"bot":"Kalshi Edge Bot V14","mode":MODE,"bankroll":BANKROLL,"capital":round(BANKROLL+r[2],2),"pnl":r[2],"record":f"{r[1]}/{r[0]}","settled":r[0],"wins":r[1],"open_bets":o[0],"at_risk":o[1],"weights":W,"calibration":CAL,"last_tick":LAST,"dip":{"record":f"{dr[1]}/{dr[0]}","settled":dr[0],"wins":dr[1],"pnl":dr[2],"bets":[{"ts":b[0],"side":b[1],"price":b[2],"fair":b[3],"edge":b[4],"stake":b[5],"reason":b[6],"settled":b[7],"won":b[8],"pnl":b[9]} for b in dbets]},"history":HIST,"recent_bets":[{"ts":b[0],"market":b[1],"side":b[2],"price":b[3],"fair":b[4],"edge":b[5],"stake":b[6],"settled":b[7],"won":b[8],"pnl":b[9]} for b in bets]}
   if self.path.startswith("/status.json"):
    body=json.dumps(data,indent=2).encode(); ctype="application/json"
   else:
    body=page(data).encode(); ctype="text/html; charset=utf-8"
  except Exception as e:
   body=json.dumps({"error":str(e)}).encode(); ctype="application/json"
  self.send_response(200); self.send_header("Content-Type",ctype); self.send_header("Access-Control-Allow-Origin","*"); self.end_headers(); self.wfile.write(body)
def serve():
 port=int(os.getenv("PORT","8080"))
 print(f"STATUS LINK listening on port {port} path /status",flush=True)
 HTTPServer(("0.0.0.0",port),H).serve_forever()

def main():
 threading.Thread(target=serve,daemon=True).start()
 c=init(); prices=[]; traded=set(r[0] for r in c.execute("SELECT DISTINCT market FROM paper")); tick=0
 print(f"V15 NO WATCHDOG UNLIMITED PAPER ONLINE mode={MODE} bankroll={BANKROLL} weights={W} overseer: reweights bots, tunes calibration, shadow variants",flush=True)
 while True:
  tick+=1
  try:
   if tick%12==0:
    settle(c); settle_dip(c); overseer(c)
    r=c.execute("SELECT COUNT(*),COALESCE(SUM(won),0),COALESCE(ROUND(SUM(pnl),2),0) FROM paper WHERE settled=1").fetchone()
    o=c.execute("SELECT COUNT(*),COALESCE(ROUND(SUM(stake),2),0) FROM paper WHERE settled=0").fetchone()
    print(f"OWNER capital ${BANKROLL+r[2]:.2f} pnl ${r[2]:+.2f} record {r[1]}/{r[0]} open {o[0]} bets ${o[1]} at risk mode={MODE}",flush=True)
   ex=exchange_prices()
   if not ex: raise RuntimeError("no exchange prices")
   p=statistics.median(ex.values())
   prices.append(p); prices=prices[-600:]
   rets=[math.log(prices[i]/prices[i-1]) for i in range(1,len(prices))]
   vol=((sum(r*r for r in rets)/len(rets))**.5)/math.sqrt(5) if len(rets)>10 else 0.00009
   vol=max(vol,0.00002)
   ms=requests.get("https://api.elections.kalshi.com/trade-api/v2/markets",params={"series_ticker":"KXBTC15M","status":"open","limit":5},timeout=10).json().get("markets",[])
   ms=[m for m in ms if m.get("close_time")]
   ms.sort(key=lambda m:m["close_time"])
   if ms:
    m=ms[0]; target=fnum(m.get("floor_strike"))
    yes=fnum(m.get("yes_ask_dollars")); no=fnum(m.get("no_ask_dollars"))
    ybid=fnum(m.get("yes_bid_dollars")); last=fnum(m.get("last_price_dollars"))
    close=datetime.fromisoformat(m["close_time"].replace("Z","+00:00"))
    secs=(close-datetime.now(timezone.utc)).total_seconds()
    if target and secs>0:
     lock=(secs/60) if secs<60 else 1
     sd=p*vol*VOL_MULT*math.sqrt(secs)*lock
     quant=.5+(cdf((p-target)/max(sd,1e-9))-.5)*CAL
     drift=(prices[-1]-prices[-12])/prices[-12] if len(prices)>=12 else 0
     mom=quant if secs<120 else max(.01,min(.99,quant+drift*8))
     mr=quant if secs<120 else max(.01,min(.99,.5+(quant-.5)*0.65))
     fair=W["quant"]*quant+W["momentum"]*mom+W["meanrev"]*mr
     exs=" ".join(f"{k[:4]}${v:,.0f}" for k,v in ex.items())
     gap=(fair-yes) if yes else 0
     LAST.update({"time":datetime.now(timezone.utc).isoformat(),"btc":round(p,2),"target":target,"diff":round(p-target,2),"secs_left":round(secs),"fair_up":round(fair,4),"yes_ask":yes,"no_ask":no,"gap":round(gap,4),"market":m.get("ticker")})
     HIST.append({"t":round(time.time()),"btc":round(p,2),"target":target,"fair_up":round(fair,4),"yes":yes,"no":no,"secs":round(secs)}); del HIST[:-180]
     # DIP HUNTER shadow: cheap side 15-35c, 4-13 min left, edge>=6%, at recent extreme + stabilizing
     if 240<=secs<=780 and len(prices)>=30:
      lo=min(prices[-60:]); hi=max(prices[-60:])
      for side,price,f in [("UP",yes,fair),("DOWN",no,1-fair)]:
       if price and 0.15<=price<=0.35:
        fee=0.07*price*(1-price); edge=f-price-fee
        at_extreme=(p<=lo*1.0006) if side=="UP" else (p>=hi*0.9994)
        stabilizing=(prices[-1]>=prices[-6]) if side=="UP" else (prices[-1]<=prices[-6])
        already=c.execute("SELECT COUNT(*) FROM dip WHERE market=?",(m["ticker"],)).fetchone()[0]
        if edge>=0.06 and at_extreme and stabilizing and not already:
         reason=f"dip {side} {price*100:.0f}c fair {f:.0%} at {'support' if side=='UP' else 'resistance'}"
         c.execute("INSERT INTO dip(ts,market,side,price,fair,edge,stake,reason) VALUES(?,?,?,?,?,?,1.0,?)",(datetime.now(timezone.utc).isoformat(),m["ticker"],side,price,f,edge,reason)); c.commit()
         print(f"*** DIP HUNTER {reason} edge {edge:.1%} stake $1.00 COPY SIGNAL",flush=True)
     print(f"BTCmed ${p:,.2f} [{exs}] target ${target:,.2f} diff ${p-target:+,.0f} {secs:.0f}s | fair UP {fair:.1%} (Q{quant:.0%} M{mom:.0%} MR{mr:.0%}) | YES ask {yes} bid {ybid} last {last} NO ask {no} gap {gap:+.1%} | {m.get('ticker')}",flush=True)
     if yes and abs(gap)>0.12:
      print("!! DATA MISMATCH guard: fair vs Kalshi gap >12pts, NO BET until feeds agree",flush=True)
     else:
      cands=[]
      for side,price,f in [("UP",yes,fair),("DOWN",no,1-fair)]:
       if price and 0.15<=price<=0.65:  # no longshot fades vs extreme market
        fee=0.07*price*(1-price); edge=f-price-fee
        cands.append((edge,side,price,f))
      cands.sort(reverse=True)
      if cands:
       edge,side,price,f=cands[0]
       pnl_sofar=c.execute("SELECT COALESCE(SUM(pnl),0) FROM paper WHERE settled=1").fetchone()[0]
       if edge>=MIN_EDGE and m["ticker"] in traded:
        print(f"PASS {side} edge {edge:.1%} but already traded this board (one per board)",flush=True)
       elif edge>=MIN_EDGE and secs<=75:
        print(f"PASS {side} edge {edge:.1%} but only {secs:.0f}s left",flush=True)
       elif edge>=MIN_EDGE and m["ticker"] not in traded and secs>75:
        stake=4.00
        c.execute("INSERT INTO paper(ts,market,side,price,fair,edge,stake,q,mom,mr) VALUES(?,?,?,?,?,?,?,?,?,?)",(datetime.now(timezone.utc).isoformat(),m["ticker"],side,price,f,edge,stake,quant,mom,mr)); c.commit(); traded.add(m["ticker"])
        print(f"*** PAPER BET {side} @ {price:.2f} fair {f:.1%} edge {edge:.1%} stake ${stake} (one per board)",flush=True)
   else:
    print(f"BTCmed ${p:,.2f} no open KXBTC15M market found",flush=True)
  except Exception as e:
   print("loop error:",e,flush=True)
  time.sleep(5)

if __name__=="__main__": main()
