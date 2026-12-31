'use strict';
// The same read-only client runs on the Edge service and the private phone site.
const Live = (() => {
 const num=Number.isFinite;
 const pad=x=>String(x).padStart(2,'0');
 const lanes=['trend','reversal','consensus'];
 const names={trend:'Pullback',reversal:'Sweep',consensus:'Breakout'};
 const cash=(x,places=2)=>num(x)?'$'+Math.abs(x).toLocaleString('en-US',{minimumFractionDigits:places,maximumFractionDigits:places}):'—';
 const sign=x=>x>0?'+':x<0?'−':'';
 const dollars=x=>num(x)?sign(x)+cash(x):'—';
 const cents=x=>num(x)?Number((x*100).toFixed(2))+'¢':'—';
 const net=x=>num(x)?sign(x)+cents(Math.abs(x)):'—';
 const pc=x=>num(x)?Math.round(x*100)+'%':'—';
 const dir=x=>x==='UP'?'up':x==='DOWN'?'down':'';
 const color=x=>x>0?'up':x<0?'down':'';
 function validate(d,previous,now){
  if(!d||d.mode!=='paper'||!d.build||!d.guide||!num(d.server_time)||!num(d.updated))throw Error('Checking Edge');
  if(Math.abs(d.server_time-now)>8)throw Error('Check the phone clock or feed delay');
  if(d.fresh!==true)return null;
  const t=d.last_tick,h=d.history;
  if(!t||!/^KXBTC15M-[A-Z0-9-]+$/.test(t.market)||![t.at,t.btc,t.target,t.opened,t.closes].every(num)||
   !(t.btc>0&&t.target>0&&t.closes-t.opened===900&&t.opened<=t.at&&t.at<t.closes)||
   t.at>now+2||now-t.at>8||t.closes<=now||!Array.isArray(h)||!h.length||h.length>1000||
   h.some((r,i)=>!Array.isArray(r)||!num(r[0])||!num(r[1])||r[1]<=0||r[0]<t.opened||r[0]>t.at||
     (i&&r[0]<=h[i-1][0])||r.slice(2).some(v=>v!==null&&(!num(v)||v<0||v>1)))||
   h.at(-1)[0]!==t.at||h.at(-1)[1]!==t.btc||Object.keys(t.feeds||{}).length<3||
   !d.scalps?.lanes||!lanes.every(k=>d.scalps.lanes[k])||!Array.isArray(d.scalps.recent))throw Error('Waiting for valid prices');
  if(previous&&(t.at<previous.at||t.opened<previous.opened||
   (t.market===previous.market&&(t.target!==previous.target||t.closes!==previous.closes))))throw Error('Contract changed · rechecking');
  const pair=[t.yes_ask,t.no_ask];
  if(!pair.every(p=>p===null)&&(!pair.every(p=>num(p)&&p>0&&p<1)||pair[0]+pair[1]<=1||
   !num(t.yes_bid)||!num(t.no_bid)||Math.abs(1-t.yes_bid-t.no_ask)>.00005||Math.abs(1-t.no_bid-t.yes_ask)>.00005))
    throw Error('Checking order book');
  return t;
 }
 function display(d,now,advanced,err){
  const t=d?.last_tick;
  if(err)return {reason:err};
  if(!d?.fresh||!t?.market)return {reason:d?.guide?.reason||'Waiting for prices'};
  if(now>=t.closes)return {reason:'Rolling to the next 15m contract'};
  if(now-t.at>8||now<t.at-2)return {reason:'Prices delayed · signals paused'};
  if(!advanced)return {reason:'Confirming a second reading'};
  const lane=d.scalps.lanes.consensus;
  const open=lane.open?.market===t.market?lane.open:null;
  const read=d.guide,left=t.closes-now;
  let title='WAIT',side='',reason=read.reason;
  if(left<=90)reason=left<=60?'Final minute · index averaging':'Closing soon · no new entries';
  if(!num(t.yes_ask)){reason='Waiting for both sides of the book'}
  else if(open){
   title=open.exit_requested?'EXIT PENDING':'PAPER '+open.side;
   if(!open.exit_requested)side=open.side;
   reason='Breakout · '+cents(open.price)+' entry · Holding to settlement';
  }else if(left>90&&read.votes?.consensus){
   if(lane.state==='Checking '+read.votes.consensus){
    title='CHECKING';reason='Testing '+read.votes.consensus+' on the next quote';
   }else if(lane.state!=='Watching')reason=lane.state;
  }else if(lane.state==='Cooldown')reason='Paper exit recorded · cooling down';
  else if(lane.state==='Window limit')reason='Breakout already entered this window';
  return {ok:true,title,side,reason,left};
 }
 function activeProgress(d,ok){
  const a=d?.active_round;
  if(!ok||!a?.lanes||a.market!==d?.last_tick?.market)return null;
  return lanes.every(k=>Number.isInteger(a.lanes[k]?.round_entries)&&a.lanes[k].round_entries>=0)
    ?lanes.reduce((p,k)=>p+a.lanes[k].round_entries,0):null;
 }
 function recordedTrade(l,ok,t){
  const q=l?.trade;
  if(!ok||!q||!t||!num(q.entered)||q.entered<t.opened||q.entered>t.at||!num(q.price))return null;
  return {entered:q.entered,price:q.price,kind:q.kind==='exploration'?'Exploratory':'Strict setup',
          closed:num(q.exited)&&q.exited>=q.entered&&q.exited<=t.at&&num(q.pnl),
          side:q.side==='UP'||q.side==='DOWN'?q.side:'',pnl:q.pnl};
 }
 // Preserve fractional cents from the paper ledger instead of rounding a small
 // win or loss to $0.00. Display amounts in dollars for clarity.
 function paperDollars(value,signed=false){
  return num(value)?(value<0?'−':signed&&value>0?'+':'')+'$'+Math.abs(value).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:4}):'—';
 }
 // Settlement-only normalized return for comparing differently priced paper fills.
 // This is ratio arithmetic, not a share count, order price, or executable stake.
 function paperPerDollar(q){
  if(!q||!num(q.net)||!num(q.cost)||q.cost<=0||q.cost>=1)return null;
  const v=q.net/q.cost;
  return num(v)?v:null;
 }
 function paperDollarLabel(q){
  const v=paperPerDollar(q);
  if(v===null)return null;
  if(v!==0&&Math.abs(v)<.005)return (v>0?'+':'−')+'<1¢';
  return sign(v)+cash(v);
 }
 function paperCashflows(q,closed){
  const paid=num(q.price)&&num(q.entry_fee)?q.price+q.entry_fee:null;
  const received=closed&&num(q.exit_price)&&num(q.exit_fee)?q.exit_price-q.exit_fee:null;
  const fees=num(q.entry_fee)&&(!closed||num(q.exit_fee))?q.entry_fee+(closed?q.exit_fee:0):null;
  return {paid,received,fees,profit:closed&&num(q.pnl)?q.pnl:null};
 }
 // Read-only comparison of the original single-contract paper receipt.
 // Never recompute a signal or submit an order, and never infer a live fill.
 function doubleBreakoutPreview(q,t,now,verified){
  if(!verified||!q||!t||q.lane!=='consensus'||q.strict!==true||q.late||q.asset||
     !['UP','DOWN'].includes(q.side)||q.market!==t.market||q.closes!==t.closes||
     ![q.entered,q.ask,q.price,q.entry_fee,t.opened,t.at,t.closes,now].every(num)||
     q.entered<t.opened||q.entered>t.at||now<t.at-2||now-t.at>8||now>=t.closes||q.exited!=null||q.exit_requested!=null||
     q.ask<=0||q.ask>=1||q.price<=0||q.price>=1||q.entry_fee<0||q.price+q.entry_fee>=1)return null;
  const currentAsk=q.side==='UP'?t.yes_ask:t.no_ask;
  if(!num(currentAsk)||currentAsk<=0||currentAsk>=1)return null;
  const paid=q.price+q.entry_fee;
  return {quantity:2,paid:2*paid,payout:2,profit:2*(1-paid),loss:-2*paid,currentAsk};
 }
 function sizedCashflows(q,closed){
  if(![1,2,5].includes(q?.paper_stake))return null;
  const cf=paperCashflows(q,closed);
  if(!num(cf.paid)||cf.paid<=0)return null;
  const scale=q.paper_stake/cf.paid;
  const value=v=>num(v)?v*scale:null;
  return {paid:q.paper_stake,received:value(cf.received),fees:value(cf.fees),
          profit:value(cf.profit),roi:num(cf.profit)?cf.profit/cf.paid:null};
 }
 function compactTrade(q,closed){
  const sized=sizedCashflows(q,closed);
  return {amounts:sized||paperCashflows(q,closed),estimated:!!sized};
 }
 function compactMoney(amount,signed=false){
  if(!num(amount))return '—';
  if(amount!==0&&Math.abs(amount)<.01)return paperDollars(amount,signed);
  return (amount<0?'−':signed&&amount>0?'+':'')+'$'+Math.abs(amount).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2});
 }
 function paperOutcome(pnl){
  return !num(pnl)?'OPEN':pnl>0?'WON':pnl<0?'LOST':'BREAK EVEN';
 }
 function paperSide(q){
  return q?.side==='UP'?'UP':q?.side==='DOWN'?'DOWN':'Not recorded';
 }
 function activeRecords(a,filter='all'){
  if(!Array.isArray(a?.recent))return [];
  return a.recent.filter(q=>q&&lanes.includes(q.lane)&&(filter==='all'||filter===q.lane)&&Number.isInteger(q.id)&&num(q.entered)&&num(q.price))
   .sort((x,y)=>y.id-x.id);
 }
 function researchRecords(a){
  if(!Array.isArray(a?.research_recent))return [];
  return a.research_recent.filter(q=>q?.research===true&&typeof q.id==='string'&&lanes.includes(q.lane)&&num(q.entered)&&num(q.price))
    .sort((x,y)=>y.entered-x.entered||x.id.localeCompare(y.id));
 }
 function partitionResearch(a,market){
  const rows=researchRecords(a);
  return {current:market?rows.filter(q=>q.market===market):[],
   pending:rows.filter(q=>q.market!==market&&!closedPaper(q)),
   history:rows.filter(q=>q.market!==market&&closedPaper(q))};
 }
 function closedPaper(q){
  return num(q?.exited)&&q.exited>=q.entered&&num(q.pnl);
 }
 function roundMarket(a,verifiedMarket,now){
  if(verifiedMarket)return verifiedMarket;
  if(a?.market)return a.market;
  // On a fresh page during a feed pause, use a known contract's actual
  // closing timestamp, never the newest trade from some earlier round.
  return [...activeRecords(a),...researchRecords(a)].find(q=>num(q.closes)&&q.closes-900<=now&&now<q.closes)?.market||null;
 }
 function partitionPaper(a,market){
  const rows=activeRecords(a);
  return {
   current:market?rows.filter(q=>q.market===market):[],
   pending:rows.filter(q=>q.market!==market&&!closedPaper(q)),
   history:rows.filter(q=>q.market!==market&&closedPaper(q))
  };
 }
 function activeScores(a){
  if(!a?.lanes||!lanes.every(k=>a.lanes[k]))return null;
  return {lanes:Object.fromEntries(lanes.map(k=>[k,{...a.lanes[k],pnl:a.lanes[k].net}])),equity:a.equity};
 }
 function activityText(l,ok){
  if(!ok)return 'Data paused';
  if(l.window?.open>0||l.trade&&l.trade.exited==null)return l.trade?.exit_policy==='hold'?'Open · holding to settlement':'Simulation open';
  const s=l.state||'';
  if(s.startsWith('Research only'))return 'Research only · not qualified';
  if(s.startsWith('Exploration skipped'))return 'Skipping historically losing practice setup';
  if(s==='Round complete'||s==='Entry window closed')return 'Window finished';
  if(s==='Reassessing after exit')return 'Reviewing a completed simulation';
  if(s.includes('fresh')||s.includes('spread')||s==='No usable paper fill')return 'Waiting for usable data';
  if(s.startsWith('Confirming'))return 'Checking data';
  if(s.includes('setup'))return 'No qualifying setup yet';
  return 'Monitoring';
 }
 function describeMove(value,unit='btc'){
  if(!num(value))return {text:'Not enough readings yet',tone:''};
  const rounded=unit==='contract'?Math.round(Math.abs(value)*10000)/100:Math.round(Math.abs(value)*100)/100;
  if(rounded===0)return {text:'Unchanged',tone:''};
  const amount=unit==='contract'?Number(rounded.toFixed(2))+'¢':cash(rounded);
  return {text:(value>0?'Rose ':'Fell ')+amount,tone:color(value)};
 }
 function currentTrades(d){
  const t=d?.last_tick;if(!t||!Array.isArray(d?.scalps?.recent))return [];
  return d.scalps.recent.filter(q=>q&&lanes.includes(q.lane)&&['UP','DOWN'].includes(q.side)&&q.market===t.market&&
   num(q.entered)&&q.entered>=t.opened&&q.entered<=t.at&&q.entered<t.closes).sort((a,b)=>a.entered-b.entered);
 }
 function strictRecords(d,market){
  const recent=Array.isArray(d?.scalps?.recent)?d.scalps.recent:[];
  const cutoff=d?.styles?.after_id??d?.period?.after_id;
  const rows=recent.filter(q=>q&&lanes.includes(q.lane)&&['UP','DOWN'].includes(q.side)&&num(q.entered)&&num(q.price)&&Number.isInteger(q.id))
   .map(q=>({...q,reason:q.reason?.startsWith('Final ')?'Official settlement':q.reason,strict:true}));
  return {current:market?rows.filter(q=>q.market===market).sort((a,b)=>a.entered-b.entered):[],
   history:rows.filter(q=>q.market!==market&&closedPaper(q)&&Number.isInteger(cutoff)&&q.id>cutoff).sort((a,b)=>b.exited-a.exited),
   pending:rows.filter(q=>q.market!==market&&!closedPaper(q))};
 }
 function featuredRecords(d,market){
  const rows=Array.isArray(d?.scalps?.featured)?d.scalps.featured:[];
  const cutoff=d?.styles?.after_id;
  const records=rows.filter(q=>q&&q.lane==='consensus'&&['UP','DOWN'].includes(q.side)&&Number.isInteger(q.id)&&Number.isInteger(cutoff)&&q.id>cutoff&&num(q.entered)&&num(q.price))
   .map(q=>({...q,reason:q.reason?.startsWith('Final ')?'Official settlement':q.reason,strict:true}));
  return {current:market?records.filter(q=>q.market===market).sort((a,b)=>a.entered-b.entered):[],
   history:records.filter(q=>q.market!==market&&closedPaper(q)).sort((a,b)=>b.exited-a.exited),
   pending:records.filter(q=>q.market!==market&&!closedPaper(q))};
 }
 // A new, still-open receipt from the original strict BTC paper ledger only.
 function paperAlertCandidate(d,now,verified,since,seen){
  const t=d?.last_tick;
  if(!verified||d?.mode!=='paper'||d.fresh!==true||!t||!num(now)||!num(since)||
     ![t.at,t.opened,t.closes,t.yes_ask,t.no_ask].every(num)||
     now-t.at>8||now<t.at-2||now>=t.closes)return null;
  return featuredRecords(d,t.market).current.find(q=>
   q.entered>=since&&now-q.entered<=20&&q.entered<=t.at&&
   !seen.has(q.id)&&!!doubleBreakoutPreview(q,t,now,verified))||null;
 }
 function breakoutAlerts(d,now,verified,since,seen){
  const t=d?.last_tick;
  if(!verified||d?.mode!=='paper'||d.fresh!==true||!t?.market?.startsWith('KXBTC15M-')||
     ![now,since,t.at,t.opened,t.closes].every(num)||now-t.at>8||now<t.at-2||now>=t.closes)return [];
  const alerts=[],early=paperAlertCandidate(d,now,verified,since,seen);
  if(early)alerts.push({...early,strategy:'Early'});
  const lane=d.late_breakout,r=lane?.current,id='late-'+t.market;
  if(lane?.market===t.market&&r?.market===t.market&&r.closes===t.closes&&
     r.outcome==null&&r.resolved==null&&!seen.has(id)){
   const q=lateReceipt(r);
   if(q&&q.entered>=since&&q.entered<=t.at&&now-q.entered<=20&&
      q.entered>=t.closes-300&&q.entered<t.closes-270&&
      q.ask>0&&q.ask<1&&q.price>0&&q.entry_fee>=0&&q.price+q.entry_fee<1)
    alerts.push({...q,id,strategy:'Late'});
  }
  return alerts;
 }
 function extraBreakoutAlerts(d,now,since,seen){
  const alerts=[];
  if(d?.mode!=='paper'||!num(now)||!num(since))return alerts;
  for(const asset of ['ETH','SOL']){
   const a=d.crypto_breakout?.[asset];
   if(a?.asset!==asset||!a.market?.startsWith('KX'+asset+'15M-')||
      ![a.at,a.end,a.feeds].every(num)||a.feeds<3||now-a.at>8||now<a.at-2||now>=a.end)continue;
   for(const lane of ['early','late']){
    const r=a.lanes?.[lane]?.current,id=asset+'-'+lane+'-'+a.market;
    if(!r||r.asset!==asset||r.lane!==lane||r.market!==a.market||r.closes!==a.end||
       r.resolved!=null||r.outcome!=null||seen.has(id))continue;
    const q=lateReceipt(r),late=lane==='late';
    if(!q||q.entered<since||q.entered>a.at||now-q.entered>20||
       q.entered<a.end-(late?300:600)||q.entered>=a.end-(late?270:300)||
       q.ask<=0||q.ask>=1||q.price<=0||q.entry_fee<0||q.price+q.entry_fee>=1)continue;
    alerts.push({...q,asset,id,strategy:late?'Late':'Early'});
   }
  }
  return alerts;
 }
 function paperMessage(q,details,et){
  const side=q.side==='UP'?'OVER':'UNDER';
  return {title:(q.asset||'BTC')+' '+q.strategy+' Breakout · Paper'+(details?' · '+side:''),
   body:details?'Fill '+cents(q.price)+' · '+et(q.entered,true)+' ET · Ends '+et(q.closes)+' ET. Check current price.':'New paper entry. Open Edge to view.'};
 }
 function lateReceipt(r){
  if(!r||!['UP','DOWN'].includes(r.side)||![r.observed,r.closes,r.ask,r.fill,r.entry_fee,r.cost].every(num))return null;
  const closed=['UP','DOWN'].includes(r.outcome)&&num(r.resolved)&&num(r.net);
  return {side:r.side,market:r.market,entered:r.observed,closes:r.closes,ask:r.ask/10000,
   price:r.fill/10000,entry_fee:r.entry_fee/10000,mark:!closed&&num(r.mark)?r.mark:null,
   exited:closed?r.resolved:null,pnl:closed?r.net:null,
   exit_price:closed?Number(r.side===r.outcome):null,exit_fee:closed?0:null,
   reason:closed?'Official settlement':r.reason,late:true};
 }
 // Settled results should not depend on a valid live order book or tick.
 function validateResultsPacket(d,now){
  if(d?.mode!=='paper'||!d.build||!num(d.server_time)||Math.abs(d.server_time-now)>8||
   !num(d.updated)||d.updated<0||d.updated>d.server_time+2)throw Error('Results unavailable · retrying');
  return true;
 }
 function resultsStatus(d,now,checked,err){
  if(!num(checked)||!d)return {label:'Checking',detail:'Waiting for paper results'};
  if(err||now-checked>20)return {label:'Cached',detail:'Showing saved results · connection delayed'};
  if(!num(d.updated)||d.updated<=0||now-d.updated>60)return {label:'Delayed',detail:'Connection available · paper service update delayed'};
  return {label:'Results',detail:'Results connection checked'};
 }
 // Compact mode compares closed paper results only, with independent lanes.
 function splitResults(d){
  const paper=d?.mode==='paper'?d:null;
  const score=a=>Number.isInteger(a?.closed)&&a.closed>=0&&Number.isInteger(a?.wins)&&a.wins>=0&&a.wins<=a.closed?laneScore(a):null;
  const l=paper?.late_breakout;
  const strict=paper?.styles||paper?.period;
  return [['BTC','Bitcoin'],['ETH','Ethereum'],['SOL','Solana']].map(([asset,name])=>{
   const a=paper?.crypto_breakout?.[asset]?.lanes;
   const early=asset==='BTC'?strict?.lanes?.consensus:a?.early;
   const late=asset==='BTC'?(l?{closed:l.trades,wins:l.wins,losses:l.trades-l.wins,flat:0,pnl:l.net}:null):a?.late;
   return {asset,name,lanes:[{label:'Early',score:score(early)},{label:'Late',score:score(late)}]};
  });
 }
 // Countdown is only valid for a verified current market; never roll over on a guess.
 function roundCountdown(round,now){
  if(!round?.fresh||!num(round.end)||!num(now)||round.end<=now||round.end-now>900)return '—:—';
  const secs=Math.ceil(round.end-now);
  return pad(Math.floor(secs/60))+':'+pad(secs%60);
 }
 // Independent read-only snapshot: stale/mismatched live data never hides settled totals.
 function splitRounds(d,now,err){
  const blank=()=>({fresh:false,spot:null,target:null,preview:null,end:null,lanes:[{status:'Data paused',trade:null},{status:'Data paused',trade:null}]});
  const out={BTC:blank(),ETH:blank(),SOL:blank()};
  if(err||d?.mode!=='paper'||!num(now)||!num(d.server_time)||Math.abs(now-d.server_time)>8)return out;
  function validRound(asset,market,at,end,spot,feeds){
   return typeof market==='string'&&market.startsWith('KX'+asset+'15M-')&&
    [at,end,spot,feeds].every(num)&&spot>0&&feeds>=3&&end-900<=at&&at<end&&now<end&&now-at<=8&&now>=at-2;
  }
  function pricePreview(p,spot){
   if(!p)return null;
   if(![p.spot,p.up,p.down].every(num)||p.spot!==spot||p.up<=0||p.down<=0||p.up<p.down||
     !['up_met','down_met','up_strict','down_strict'].every(k=>typeof p[k]==='boolean'))
    return {reason:typeof p.reason==='string'?p.reason:'Price conditions unavailable'};
   return {spot:p.spot,up:p.up,down:p.down,up_met:p.up_met,down_met:p.down_met,up_strict:p.up_strict,down_strict:p.down_strict};
  }
  function trade(q,market,at,end,late){
   if(!q||q.market!==market||q.closes!==end||!['UP','DOWN'].includes(q.side)||
      ![q.entered,q.price,q.ask].every(num)||q.price<=0||q.price>=1||q.ask<=0||q.ask>=1||
      q.entered<end-(late?300:600)||q.entered>=end-(late?270:300)||q.entered>at)return null;
   if(q.exited!=null&&(!closedPaper(q)||q.exited>at))return null;
   const closed=closedPaper(q),paid=num(q.entry_fee)&&q.entry_fee>=0&&q.price+q.entry_fee<1?q.price+q.entry_fee:null;
   return {side:q.side,entered:q.entered,price:q.price,paid,closed,pnl:closed?q.pnl:null};
  }
  function lane(current,status,end,at,late,passed=false){
   if(current)return {status:current.closed?'Paper trade '+paperOutcome(current.pnl):'Paper trade OPEN',trade:current};
   if(passed)return {status:'Passed this round',trade:null};
   if(at>=end-(late?270:300))return {status:'Window ended · no paper entry',trade:null};
   return {status:typeof status==='string'&&status?status:'Watching for paper setup',trade:null};
  }
  let t=null;
  try{t=validate(d,null,now)}catch{} // BTC validation must not suppress other assets.
  if(t&&validRound('BTC',t.market,t.at,t.closes,t.btc,Object.keys(t.feeds||{}).length)){
   const early=featuredRecords(d,t.market).current.map(q=>trade(q,t.market,t.at,t.closes,false)).find(Boolean);
   const r=d.late_breakout?.market===t.market?d.late_breakout.current:null;
   const late=trade(lateReceipt(r),t.market,t.at,t.closes,true);
   const state=d.scalps?.lanes?.consensus?.state;
   const why=state==='Watching'?d.guide?.reason:state;
   const passed=r?.market===t.market&&r?.closes===t.closes&&r?.side===null&&num(r.observed)&&r.observed>=t.closes-300&&r.observed<t.closes-270&&r.observed<=t.at;
   out.BTC={fresh:true,spot:t.btc,target:t.target,end:t.closes,preview:pricePreview(d.breakout_preview,t.btc),lanes:[
    lane(early,why,t.closes,t.at,false),lane(late,d.late_breakout?.state,t.closes,t.at,true,passed)]};
  }
  for(const asset of ['ETH','SOL']){
   const a=d.crypto_breakout?.[asset];
   if(a?.asset!==asset||!validRound(asset,a.market,a.at,a.end,a.spot,a.feeds)||!num(a.target)||a.target<=0)continue;
   out[asset]={fresh:true,spot:a.spot,target:a.target,end:a.end,preview:pricePreview(a.breakout_preview,a.spot),lanes:['early','late'].map(k=>{
    const l=a.lanes?.[k],r=l?.current?.asset===asset&&l.current.lane===k?l.current:null,late=k==='late';
    const passed=r?.market===a.market&&r?.closes===a.end&&r?.side===null&&num(r.observed)&&r.observed>=a.end-(late?300:600)&&r.observed<a.end-(late?270:300)&&r.observed<=a.at;
    return lane(trade(lateReceipt(r),a.market,a.at,a.end,late),l?.state,a.end,a.at,late,passed);
   })};
  }
  return out;
 }
 // User-selected display favorites; selection is not a forecast or a strategy change.
 const favoriteKeys=new Set(['BTCEarly','BTCLate','ETHLate','SOLEarly']);
 function favoriteGroups(d,favorites=true){
  return splitResults(d).map(g=>({...g,lanes:g.lanes.map((l,index)=>({...l,index})).filter(l=>favoriteKeys.has(g.asset+l.label)===favorites)})).filter(g=>g.lanes.length);
 }
 function favoriteRecent(d,asset,label,now){
  if(d?.mode!=='paper'||!num(now))return [];
  let rows=[];
  if(asset==='BTC'){
   rows=label==='Early'?featuredRecords(d,null).history:[lateReceipt(d.late_breakout?.latest_trade||d.late_breakout?.latest)];
  }else{
   const key=label.toLowerCase(),lane=d.crypto_breakout?.[asset]?.lanes?.[key];
   rows=(Array.isArray(lane?.recent)?lane.recent:[]).filter(r=>r?.asset===asset&&r.lane===key).map(lateReceipt);
  }
  return rows.filter(q=>q&&typeof q.market==='string'&&q.market.startsWith('KX'+asset+'15M-')&&
   ['UP','DOWN'].includes(q.side)&&num(q.price)&&q.price>0&&q.price<1&&closedPaper(q)&&q.exited<=now)
   .sort((a,b)=>b.exited-a.exited).slice(0,3).map(q=>({side:q.side,price:q.price,entered:q.entered,exited:q.exited,pnl:q.pnl}));
 }
 // Closed recorded SOL paper entries, not predictions or observer records.
 function solRecent(d,now){
  return ['Early','Late'].flatMap(label=>favoriteRecent(d,'SOL',label,now).map(q=>({...q,label})))
   .sort((a,b)=>b.exited-a.exited);
 }
 // Live SOL market display and observation coverage only, not study forecasts.
 function solLive(d,now,round){
  const a=d?.mode==='paper'?d.crypto_breakout?.SOL:null,c=a?.research_coverage;
  if(!round?.fresh||!a||!num(a.at)||!num(now)||now-a.at>8||now<a.at-2||now>=a.end
     ||a.end!==round.end||a.spot!==round.spot||a.target!==round.target)return null;
  const market={spot:a.spot,target:a.target,at:a.at,feeds:a.feeds,coverage:null};
  if(!c||c.market!==a.market||c.closes!==a.end||c.at!==a.at||!Array.isArray(c.slots)||c.slots.length>15)return market;
  const elapsed=a.at-(a.end-900),minute=Math.floor(elapsed/60);
  if(minute<0||minute>14||!c.slots.every((x,i)=>Number.isInteger(x)&&x>=0&&x<=minute&&(i===0||x>c.slots[i-1])))return market;
  if(c.slots.length){
   const last=c.slots.at(-1),offset=c.last_at-(a.end-900)-last*60;
   if(!num(c.last_at)||c.last_at>a.at||offset<0||offset>10)return market;
  }else if(c.last_at!==null)return market;
  const slots=Array.from({length:15},(_,i)=>c.slots.includes(i)?'captured':elapsed-i*60>10?'missed':'pending');
  const entries=Array.isArray(c.virtual_entries)&&c.virtual_entries.length<=2&&c.virtual_entries.every((e,i)=>
   [5,10].includes(e?.minute)&&c.slots.includes(e.minute)&&num(e.entered)&&e.entered<=a.at
   &&e.entered>=a.end-900+e.minute*60&&e.entered<=a.end-900+e.minute*60+10
   &&(i===0||e.minute>c.virtual_entries[i-1].minute))?c.virtual_entries.map(e=>({minute:e.minute,entered:e.entered})):null;
  function recordedFill(e,deadline){
   const r=e.receipt;
   if((e.exited===null&&a.at>deadline)||!r||!['UP','DOWN'].includes(r.side)||!num(r.fill)||!num(r.cost)||r.fill<=0||r.fill>=1||r.cost<r.fill||r.cost>=1)return {};
   if(e.exited!==null&&(!num(r.exit_fill)||r.exit_fill<=0||r.exit_fill>=1))return {};
   return {receipt:{side:r.side,fill:r.fill,cost:r.cost,...(e.exited!==null?{exit_fill:r.exit_fill}:{})}};
  }
  const scalp=Array.isArray(c.scalp_entries)&&c.scalp_entries.length<=2&&c.scalp_entries.every((e,i)=>
   entries?.some(x=>x.minute===e.minute&&x.entered===e.entered)
   &&(e.exited===null||(num(e.exited)&&e.exited>=e.entered+60&&e.exited<=e.entered+75&&e.exited<=a.at))
   &&(i===0||e.minute>c.scalp_entries[i-1].minute))?c.scalp_entries.map(e=>({minute:e.minute,entered:e.entered,exited:e.exited,missing:e.exited===null&&a.at>e.entered+75,...recordedFill(e,e.entered+75)})):null;
  const adaptive=Array.isArray(c.adaptive_entries)&&c.adaptive_entries.length<=2&&c.adaptive_entries.every((e,i)=>
   entries?.some(x=>x.minute===e.minute&&x.entered===e.entered)&&num(e.deadline)&&e.deadline===Math.min(e.entered+300,a.end-5)
   &&(e.exited===null||(num(e.exited)&&e.exited>=e.entered+60&&e.exited<=e.deadline&&e.exited<=a.at))
   &&(i===0||e.minute>c.adaptive_entries[i-1].minute))?c.adaptive_entries.map(e=>({minute:e.minute,entered:e.entered,exited:e.exited,missing:e.exited===null&&a.at>e.deadline,...recordedFill(e,e.deadline)})):null;
  market.coverage={minute,slots,captured:c.slots.length,lastAt:c.last_at,entries,scalp,adaptive};
  return market;
 }
 // Merge a just-closed current paper record with the persistent recent history.
 // Recorded simulated fills remain visible; outcome waits for official settlement.
 function scalpHistory(d,now,feed){
  if(d?.mode!=='paper'||!num(now))return [];
  const seen=new Map();
  const receipt=r=>r&&['UP','DOWN'].includes(r.side)&&[r.fill,r.exit_fill,r.cost].every(num)
   &&r.fill>0&&r.fill<1&&r.exit_fill>0&&r.exit_fill<1&&r.cost>=r.fill&&r.cost<1
   ?{side:r.side,fill:r.fill,exitFill:r.exit_fill,cost:r.cost}:null;
  for(const [variant,history,liveRows,maxHold] of [
   ['Fixed',d.sol_research?.scalp_history,feed?.coverage?.scalp,75],
   ['Adaptive',d.sol_research?.adaptive_history,feed?.coverage?.adaptive,300]]){
   for(const r of (Array.isArray(history)?history:[]).slice(0,10)){
    if(![5,10].includes(r?.minute)||!num(r.entered)||!num(r.exited)||r.exited>now||r.exited<r.entered+60||r.exited>r.entered+maxHold)continue;
    const e=r.evaluated;
    const evaluated=e&&['UP','DOWN'].includes(e.side)&&[e.fill,e.exit_fill,e.net,e.cost,e.resolved,e.closes].every(num)
     &&e.closes>=r.exited&&e.resolved>=e.closes&&e.resolved<=now&&e.fill>0&&e.fill<1&&e.exit_fill>0&&e.exit_fill<1
     &&e.cost>=e.fill&&e.cost<1&&e.net>=-1&&e.net<=1?{side:e.side,fill:e.fill,exitFill:e.exit_fill,net:e.net,cost:e.cost}:null;
    seen.set(variant+':'+r.entered+':'+r.minute,{variant,minute:r.minute,entered:r.entered,exited:r.exited,evaluated,receipt:receipt(r.receipt)|| (evaluated?receipt(e):null)});
   }
   for(const r of liveRows||[]){
    if(!num(r.exited))continue;
    const k=variant+':'+r.entered+':'+r.minute;
    if(!seen.has(k))seen.set(k,{variant,minute:r.minute,entered:r.entered,exited:r.exited,evaluated:null,receipt:receipt(r.receipt)});
    else if(!seen.get(k).receipt)seen.get(k).receipt=receipt(r.receipt);
   }
  }
  return [...seen.values()].sort((a,b)=>b.exited-a.exited).slice(0,10);
 }
 function solStudy(d,now){
  const r=d?.mode==='paper'?d.sol_research:null;
  const count=v=>Number.isSafeInteger(v)&&v>=0;
  if(r?.version!=='sol-minute-observer-v1'||!count(r.settled_rounds)||!num(now)
   ||(r.settled_rounds>0&&(!num(r.latest_settlement)||r.latest_settlement>now-86400)))return null;
  const p=r.paired;
  if(!p||![p.rounds,p.five_matches,p.ten_matches].every(count)||p.rounds>r.settled_rounds||p.five_matches>p.rounds||p.ten_matches>p.rounds)return null;
  const minutes=[];
  for(let m=1;m<=14;m++){
   const x=r.minutes?.[m],keys=['observed','above','below','equal','line_matches','moved','movement_matches','flat'];
   if(!x||!keys.every(k=>count(x[k]))||x.observed>r.settled_rounds||x.above+x.below+x.equal!==x.observed
      ||x.line_matches>x.above+x.below||x.moved+x.flat>x.observed||x.movement_matches>x.moved)return null;
   minutes.push({minute:m,observed:x.observed,lineN:x.above+x.below,lineMatches:x.line_matches,moved:x.moved,movementMatches:x.movement_matches});
  }
  const v=r.validation,keys=['both','five_only','ten_only','neither','majority','movement_rounds','movement_five','movement_ten'];
  let validation=null;
  if(v&&keys.every(k=>count(v[k]))&&v.both+v.five_only+v.ten_only+v.neither===p.rounds
     &&v.both+v.five_only===p.five_matches&&v.both+v.ten_only===p.ten_matches
     &&v.majority<=p.rounds&&v.majority>=Math.ceil(p.rounds/2)&&v.movement_rounds<=p.rounds
     &&v.movement_five<=v.movement_rounds&&v.movement_ten<=v.movement_rounds
     &&Array.isArray(v.days)&&v.days.length<=7&&v.days.every((x,i)=>count(x?.day)&&count(x.rounds)&&x.rounds>=10
       &&x.rounds<=p.rounds&&count(x.five_matches)&&count(x.ten_matches)&&x.five_matches<=x.rounds&&x.ten_matches<=x.rounds
       &&x.day*86400<=now-86400&&(i===0||x.day<v.days[i-1].day))
     &&v.days.reduce((n,x)=>n+x.rounds,0)<=p.rounds){
   validation=Object.fromEntries(keys.map(k=>[k,v[k]]));
   validation.days=v.days.map(x=>({day:x.day,rounds:x.rounds,five_matches:x.five_matches,ten_matches:x.ten_matches}));
  }
  let paper=null;
  if(count(r.virtual_entries_recorded)&&r.paper&&[5,10].every(k=>{
   const x=r.paper[k];return count(x?.closed)&&count(x.wins)&&x.closed<=r.settled_rounds&&x.wins<=x.closed
   &&num(x.net)&&x.net>=-(x.closed-x.wins)&&x.net<=x.wins&&(x.closed||x.net===0);
  })&&r.paper[5].closed+r.paper[10].closed<=r.virtual_entries_recorded){
   paper={entries:r.virtual_entries_recorded,results:[5,10].map(k=>({minute:k,closed:r.paper[k].closed,wins:r.paper[k].wins,net:r.paper[k].net}))};
  }
  let scalp=null;const z=r.scalp;
  if(z&&['eligible','closed','wins','losses','flat','missing'].every(k=>count(z[k]))
   &&count(r.scalp_entries_recorded)&&count(r.scalp_exits_recorded)&&r.scalp_exits_recorded<=r.scalp_entries_recorded
   &&z.eligible<=r.scalp_entries_recorded&&z.closed<=r.scalp_exits_recorded
   &&z.closed===z.wins+z.losses+z.flat&&z.eligible===z.closed+z.missing
   &&num(z.net)&&z.net>=-z.losses&&z.net<=z.wins&&(z.closed||z.net===0)){
    scalp={entries:r.scalp_entries_recorded,exits:r.scalp_exits_recorded,closed:z.closed,wins:z.wins,losses:z.losses,flat:z.flat,missing:z.missing,net:z.net};
  }
  let adaptive=null;const ad=r.adaptive;
  if(ad&&['eligible','closed','wins','paired'].every(k=>count(ad[k]))&&count(r.adaptive_entries_recorded)&&count(r.adaptive_exits_recorded)
    &&r.adaptive_exits_recorded<=r.adaptive_entries_recorded&&ad.eligible<=r.adaptive_entries_recorded&&ad.closed<=r.adaptive_exits_recorded
    &&ad.closed<=ad.eligible&&ad.wins<=ad.closed&&ad.paired<=ad.closed&&num(ad.net)&&Math.abs(ad.net)<=ad.closed
    &&num(ad.fixed_net)&&num(ad.adaptive_net)&&Math.abs(ad.fixed_net)<=ad.paired&&Math.abs(ad.adaptive_net)<=ad.paired){
    adaptive={entries:r.adaptive_entries_recorded,exits:r.adaptive_exits_recorded,closed:ad.closed,wins:ad.wins,net:ad.net,paired:ad.paired,fixedNet:ad.fixed_net,adaptiveNet:ad.adaptive_net};
  }
  return {rounds:r.settled_rounds,paired:{rounds:p.rounds,five:p.five_matches,ten:p.ten_matches},minutes,validation,paper,scalp,adaptive,
   samples:count(r.samples_recorded)?r.samples_recorded:null,online:num(r.checked_at)&&now-r.checked_at>=-2&&now-r.checked_at<=150};
 }
 function archivedResults(d,now){
  const a=d?.mode==='paper'?d.historical_breakout:null;
  const valid=a?.version==='historical-breakout-v1'&&num(now)&&num(a.latest_settlement)&&a.latest_settlement>0&&a.latest_settlement<=now-86400;
  return [['BNB','BNB'],['DOGE','Dogecoin'],['HYPE','Hyperliquid'],['NEAR','NEAR'],['XRP','XRP'],['ZEC','Zcash']].map(([asset,name])=>({
   asset,name,lanes:['early','late'].map(l=>{
    const r=valid?a.assets?.[asset]?.[l]:null;
    const good=Number.isSafeInteger(r?.markets)&&r.markets>=0&&['closed','wins','losses','flat'].every(k=>Number.isSafeInteger(r[k])&&r[k]>=0)&&r.closed<=r.markets&&r.closed===r.wins+r.losses+r.flat&&num(r.pnl)&&r.pnl<=r.wins&&r.pnl>=-r.losses&&(r.closed!==0||r.pnl===0);
    const status=!valid||!r?'No verified archive':!good?'Invalid archive record':r.markets===0?'No archived markets':r.closed===0?'No modeled fills':r.closed<50?'Small sample · not conclusive':'Historical simulation only';
    return {label:l==='early'?'Early':'Late',score:good?laneScore(r):null,markets:good?r.markets:null,status};
   })
  }));
 }
 function windowResults(d,lane){
  const t=d?.last_tick;
  const completed=currentTrades(d).filter(q=>q.lane===lane&&num(q.exited)&&q.exited>=q.entered&&q.exited<=t.at&&num(q.pnl)).sort((a,b)=>a.exited-b.exited);
  const wins=completed.filter(q=>q.pnl>0).length,losses=completed.filter(q=>q.pnl<0).length;
  return {completed,wins,losses,flat:completed.length-wins-losses,pnl:completed.length?completed.reduce((s,q)=>s+q.pnl,0):null};
 }
 function laneScore(a){
  const closed=Number.isInteger(a?.closed)&&a.closed>=0?a.closed:0;
  const wins=Number.isInteger(a?.wins)&&a.wins>=0&&a.wins<=closed?a.wins:0;
  const exact=Number.isInteger(a?.losses)&&Number.isInteger(a?.flat)&&a.losses>=0&&a.flat>=0&&wins+a.losses+a.flat===closed;
  return {closed,wins,losses:exact?a.losses:null,flat:exact?a.flat:null,nonwins:closed-wins,rate:closed?wins/closed:null,pnl:closed&&num(a.pnl)?a.pnl:null};
 }
 function curve(a,points){
  const s=laneScore(a);if(!Array.isArray(points)||points.length<1||points.length>162)return [];
  if(points.some((p,i)=>!Array.isArray(p)||p.length!==2||!Number.isInteger(p[0])||p[0]<0||!num(p[1])||(i&&p[0]<=points[i-1][0])))return [];
  if(points[0][0]!==0||points[0][1]!==0||points.at(-1)[0]!==s.closed||Math.abs(points.at(-1)[1]-(s.pnl??0))>1e-6)return [];
  return points;
 }
 function scores(d,lifetime=false){
  if(!d?.scalps||lifetime)return d;
  const p=d.styles||d.period;
  if(!num(p?.started)||!Number.isInteger(p.after_id)||!lanes.every(k=>p.lanes?.[k]))return null;
  const adjusted=Object.fromEntries(lanes.map(k=>[k,{...d.scalps.lanes[k],...p.lanes[k]}]));
  return {...d,paired:p.paired,scalps:{lanes:adjusted,equity:p.equity,
   recent:d.scalps.recent.filter(q=>q&&q.id>p.after_id)}};
 }
 return {scores,validate,display,activeProgress,recordedTrade,paperDollars,paperPerDollar,paperDollarLabel,paperCashflows,doubleBreakoutPreview,sizedCashflows,compactTrade,compactMoney,paperOutcome,paperSide,activeRecords,closedPaper,roundMarket,partitionPaper,partitionResearch,researchRecords,activeScores,activityText,describeMove,currentTrades,strictRecords,featuredRecords,paperAlertCandidate,breakoutAlerts,extraBreakoutAlerts,paperMessage,lateReceipt,validateResultsPacket,resultsStatus,splitResults,splitRounds,roundCountdown,favoriteGroups,favoriteRecent,solRecent,solLive,scalpHistory,solStudy,archivedResults,windowResults,laneScore,curve,num,pad,lanes,names,cash,sign,dollars,cents,net,pc,dir,color};
})();
if(typeof document!=='undefined') (()=>{
 const {num,pad,lanes,names,cash,sign,dollars,cents,net,pc,dir,color}=Live;
 const $=id=>document.getElementById(id);
 const put=(id,v,cls)=>{const e=$(id);if(e.textContent!==v)e.textContent=v;if(cls!==undefined)e.className=cls};
 const api=location.hostname.endsWith('.up.railway.app')?'':'https://kalshi-edge-bot-production.up.railway.app';
 const et=(at,long=false)=>new Date(at*1000).toLocaleTimeString('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit',...(long?{second:'2-digit'}:{})});
 const short=at=>et(at).replace(/ [AP]M/,'');
 const timestamp=()=>Date.now()/1000;
 const el=(tag,label,cls='')=>{const n=document.createElement(tag);n.textContent=label;n.className=cls;return n};
 const state={split:new URLSearchParams(location.search).get('view')==='split',asset:'FAV',lifetime:false,d:null,previous:null,advanced:false,checked:null,err:'',chart:'spot',tab:'tape',activeTab:'trading',activeFilter:'consensus',historyType:'strict',activeLimit:5,key:'',tight:null,lastChart:null,filter:'all',selected:null,market:null,marketDetails:new Set(),studyDetails:new Set(),favoriteDetails:new Set()};
 let pointer=[],pinAt=null,dragging=false;
 const press=(id,v)=>$(id).setAttribute('aria-pressed',String(v));
 function fit(){
  const tight=state.tight??matchMedia('(max-height: 540px)').matches;
  document.body.classList.toggle('tight',tight);
  press('compact',state.split);
  state.key='';render();
 }
 function chart(d){
  const t=d.last_tick,btc=state.chart==='spot',svg=$('chart'),w=svg.clientWidth,h=svg.clientHeight;
  press('spot',btc);press('odds',!btc);
  put('legend',btc?'BTC price · dashed line = target':'UP bid / ask midpoint');
  svg.setAttribute('aria-label',btc?'BTC estimate against the official target':'UP contract midpoint over this market');
  const rows=d.history.map(([at,spot,y,n])=>[at,btc?spot:num(y)&&num(n)?(1+y-n)/2:null]);
  const vals=rows.map(r=>r[1]).filter(num);
  $('empty').hidden=!!vals.length;
  if(!vals.length){svg.replaceChildren();put('empty','Waiting for both sides');pointer=[];return}
  const baseline=btc?t.target:.5;
  const lo=Math.min(...vals,baseline),hi=Math.max(...vals,baseline);
  const range=Math.max(hi-lo,btc?8:.08);
  const min=(hi+lo)/2-range*.53, max=(hi+lo)/2+range*.53;
  const tiny=h<90;
  const top=tiny?6:12,bottom=h-(tiny?5:22),edge=w-(btc?61:44);
  const X=v=>3+(v-t.opened)/900*(edge-5),Y=v=>top+(max-v)/(max-min)*(bottom-top);
  const ref=Y(baseline),last=vals.at(-1),tint=btc?'#68e9c5':'#aebdff';
  const fmt=v=>btc?cash(v,0):cents(v);
  let out='<defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop stop-color="'+tint+'" stop-opacity=".24"/><stop offset="1" stop-color="'+tint+'" stop-opacity=".01"/></linearGradient></defs>';
  const line=(x1,y1,x2,y2,c,dash='')=>'<line x1="'+x1+'" y1="'+y1+'" x2="'+x2+'" y2="'+y2+'" stroke="'+c+'" stroke-dasharray="'+dash+'"/>';
  const label=(x,y,z,a='start',c='#a8bbcd')=>'<text x="'+x+'" y="'+y+'" fill="'+c+'" font-size="12" text-anchor="'+a+'">'+z+'</text>';
  for(let i=0;i<=3;i++){
   const at=t.opened+i*300,x=X(at);
   out+=line(x,top,x,bottom,'#253241','2 4');
   if(!tiny)out+=label(x,bottom+17,short(at),i===0?'start':i===3?'end':'middle');
  }
  for(const val of [max,(max+min)/2,min]){
   const y=Y(val);
   if(Math.abs(y-ref)<15||tiny)continue;
   out+=line(0,y,edge,y,'#21303d')+label(w-1,y+4,fmt(val),'end');
  }
  const segments=[];let since=-Infinity;pointer=[];
  for(const [at,v] of rows){
   if(!num(v)){since=-Infinity;continue}
   if(at-since>8)segments.push([]);
   const point={x:X(at),y:Y(v),at,v};
   segments.at(-1).push(point);pointer.push(point);since=at;
  }
  for(const s of segments){
   const path=s.map(({x,y},i)=>(i?'L':'M')+x.toFixed(2)+','+y.toFixed(2)).join('');
   out+='<path fill="url(#area)" d="'+path+'L'+s.at(-1).x+','+bottom+'H'+s[0].x+'Z"/><path fill="none" stroke="'+tint+'" stroke-linejoin="round" stroke-width="2.2" d="'+path+'"/>';
  }
  out+=line(0,ref,edge,ref,'#ffc570','5 4')+label(w-1,ref+4,fmt(baseline),'end','#ffc570');
  const end=pointer.at(-1);
  if(end.at===t.at)out+='<circle cx="'+end.x+'" cy="'+end.y+'" r="8" fill="'+tint+'" opacity=".18"/><circle cx="'+end.x+'" cy="'+end.y+'" r="4" fill="'+tint+'"/>';
  svg.setAttribute('viewBox','0 0 '+w+' '+h);
  svg.innerHTML=out;
  if(pinAt!==null)inspectAt(pinAt);else press('latest',true);
 }
 function inspect(p){
  if(!p)return;
  pinAt=p.at;press('latest',false);
  const tip=$('tip');tip.hidden=false;$('crosshair').hidden=false;
  const diff=state.chart==='spot'&&num(state.d?.last_tick?.target)?' · '+dollars(p.v-state.d.last_tick.target)+' vs target':'';
  put('tip',et(p.at,true)+' ET · '+(state.chart==='spot'?cash(p.v):cents(p.v))+diff);
  tip.style.left=Math.max(0,Math.min(p.x-tip.offsetWidth/2,$('chart').clientWidth-tip.offsetWidth))+'px';
  $('crosshair').style.left=p.x+'px';
 }
 function inspectAt(at){if(pointer.length)inspect(pointer.reduce((a,b)=>Math.abs(b.at-at)<Math.abs(a.at-at)?b:a))}
 function inspectX(e){if(pointer.length){const x=e.clientX-$('chart').getBoundingClientRect().left;inspect(pointer.reduce((a,b)=>Math.abs(b.x-x)<Math.abs(a.x-x)?b:a))}}
 const unpin=()=>{pinAt=null;$('tip').hidden=true;$('crosshair').hidden=true;press('latest',true)};
 $('latest').onclick=()=>{unpin();state.selected=null;state.key='';render()};
 $('plot').onpointerdown=e=>{dragging=true;inspectX(e)};
 $('plot').onpointermove=e=>{if(dragging)inspectX(e)};
 $('plot').onpointerup=e=>{if(dragging)inspectX(e);dragging=false};
 $('plot').onpointerleave=$('plot').onpointercancel=()=>{dragging=false};
 $('plot').onkeydown=e=>{
  if(e.key==='Escape'||e.key==='End'){e.preventDefault();unpin();return}
  if(!['ArrowLeft','ArrowRight','Home'].includes(e.key)||!pointer.length)return;
  e.preventDefault();const i=pinAt===null?pointer.length-1:pointer.findIndex(p=>p.at===pinAt);
  inspect(pointer[e.key==='Home'?0:Math.max(0,Math.min(pointer.length-1,(i<0?pointer.length-1:i)+(e.key==='ArrowLeft'?-1:1)))]);
 };
 const laneTint={trend:'#68c6ff',reversal:'#c1aeff',consensus:'#ffc570'};
 function chooseTrade(q,event='entered'){
  state.selected=q.id;state.filter=q.lane;state.tab='tape';
  for(const id of ['tape','compare','models'])press(id,id==='tape');
  if(q.market===state.d?.last_tick?.market&&num(q[event]))pinAt=q[event];
  state.key='';render();
 }
 function timeline(d,ok){
  const host=$('timeline'),detail=$('tradeDetail');host.replaceChildren();detail.hidden=true;
  put('recap',ok?lanes.reduce((n,k)=>n+Live.windowResults(d,k).completed.length,0)+' closed':'Paused');
  if(!ok){host.append(el('p','Paused · waiting for fresh market observations','sub'));return}
  const t=d.last_tick;
  for(const lane of lanes){
   const r=Live.windowResults(d,lane),card=el('div','','window-result'),head=el('div','','lineup');
   head.append(el('strong',names[lane],'window-name'));
   if(r.completed.length)head.append(el('b',net(r.pnl),color(r.pnl)));
   else head.append(el('span','No closed results','sub'));
   card.append(head);
   if(r.completed.length){
    const line=r.wins+' win'+(r.wins===1?'':'s')+' · '+r.losses+' loss'+(r.losses===1?'':'es')+(r.flat?' · '+r.flat+' even':'');
    card.append(el('div',line,'window-summary'));
    const list=el('div','','window-chips');
    for(const q of r.completed){
     const label=q.pnl>0?'Win':q.pnl<0?'Loss':'Even';
     const btn=el('button',label+' '+net(q.pnl),'window-chip '+color(q.pnl));
     btn.type='button';btn.setAttribute('aria-label',names[lane]+' paper '+label+' '+net(q.pnl)+' at '+et(q.exited,true)+' ET; view recorded details');
     btn.setAttribute('aria-pressed',String(state.selected===q.id));btn.onclick=()=>chooseTrade(q,'exited');list.append(btn);
    }
    card.append(list);
   }else card.append(el('div','Results appear when a paper trade closes.','window-summary'));
   host.append(card);
  }
  const q=Live.currentTrades(d).find(q=>q.id===state.selected&&num(q.exited)&&q.exited>=q.entered&&q.exited<=t.at&&num(q.pnl));
  if(q){detail.hidden=false;detail.replaceChildren(el('strong',names[q.lane]+' · completed paper trade · '+et(q.exited,true)+' ET'),el('span','Recorded '+q.side+' entry '+cents(q.price)+' · Exit '+cents(q.exit_price)+' · Result '+net(q.pnl)+' after costs · '+(q.reason||'Recorded')));}
 }
 function equity(host,s,title='Cumulative paper net'){
  const sets=lanes.map(k=>[k,Live.curve(s.lanes[k],s.equity?.[k])]).filter(([,p])=>p.length>1);
  const wrap=el('div','','equity-wrap');wrap.append(el('div',title,'equity-title'));
  if(!sets.length){wrap.append(el('p','No closed-trade curve yet.','sub'));host.append(wrap);return;}
  const W=320,H=145,L=39,R=11,T=13,B=23,values=sets.flatMap(([,p])=>p.map(r=>r[1]));
  let low=Math.min(0,...values),high=Math.max(0,...values);if(high-low<.1){low-=.05;high+=.05;}
  const count=Math.max(...sets.map(([,p])=>p.at(-1)[0]));
  const X=x=>L+x/count*(W-L-R),Y=y=>T+(high-y)/(high-low)*(H-T-B);
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox',`0 0 ${W} ${H}`);svg.setAttribute('role','img');svg.setAttribute('aria-label','Independent cumulative net paper profit by number of closed trades.');
  const line=(a,b,c,d,shade,dash='')=>`<line x1="${a}" y1="${b}" x2="${c}" y2="${d}" stroke="${shade}" stroke-dasharray="${dash}"/>`;
  let out=line(L,Y(0),W-R,Y(0),'#94a6b7','4 4');
  const label=(x,y,text,anchor='start')=>`<text x="${x}" y="${y}" font-size="10" fill="#adbdcc" text-anchor="${anchor}">${text}</text>`;
  out+=label(L-4,Y(0)+3,'$0','end');if(Math.abs(Y(high)-Y(0))>13)out+=label(L-4,T+3,dollars(high),'end');if(Math.abs(Y(low)-Y(0))>13)out+=label(L-4,H-B+3,dollars(low),'end');
  out+=label(L,H-4,'0')+label(W-R,H-4,count+' closed','end');
  const legend=el('div','','equity-legend');
  for(const [lane,p] of sets){
   const path=p.map(([x,y],i)=>(i?'L':'M')+X(x).toFixed(2)+','+Y(y).toFixed(2)).join('');
   out+=`<path d="${path}" fill="none" stroke="${laneTint[lane]}" stroke-width="2.3"/><circle cx="${X(p.at(-1)[0])}" cy="${Y(p.at(-1)[1])}" r="3" fill="${laneTint[lane]}"/>`;
   const n=el('span',names[lane]),dot=el('i','','equity-dot');dot.style.background=laneTint[lane];n.prepend(dot);legend.append(n);
  }
  svg.innerHTML=out;wrap.append(svg,legend,el('p','Each line is its own closed-trade history, after modeled fees. Not combined.','micro'));host.append(wrap);
 }
 const row=(host,k,v,cls='',kind='row')=>{const r=el('div','',kind);r.append(el('span',k),el('b',v,cls));host.append(r)};
 const sub=(host,t)=>host.append(el('p',t,'sub'));
 const br=host=>{const b=el('div','','br');host.append(b);return b};
 function forecastQuality(host,a){
  const box=el('section','','info-card');box.append(el('h3','Forecast quality · paper research'),el('p','A separate auditor records one observation per market at a fixed checkpoint, even when no paper trade occurs. Results appear only after official settlement.','info-note'));host.append(box);
  if(!a||a.state==='starting'){sub(box,'Auditor starting.');return;}
  if(a.state==='unavailable')sub(box,'Audit worker unavailable · last recorded history only.');
  if(!Number.isInteger(a.captured)||!Number.isInteger(a.settled))return;
  row(box,'Captured markets',String(a.captured));row(box,'Officially resolved',String(a.settled));
  if(a.unresolved)row(box,'Still unresolved',String(a.unresolved));
  if(!a.settled){sub(box,'Waiting for the first resolved market. No accuracy estimate yet.');dailyAudit(box,a);return;}
  const labels={main:'Main model',practice:'Practice blend',earlier:'Earlier model',midpoint:'Market midpoint (reference)'};
  const score=x=>num(x)&&x>=0&&x<=1?x.toFixed(3):'—';
  box.append(el('p','Average squared forecast error (Brier score). 0 = perfect; 1 = worst. Lower is better for these observations, not a measure of trading profit.','info-note'));
  for(const k of Object.keys(labels)){const m=a.models?.[k];if(m?.count===a.settled)row(box,labels[k],score(m.brier));}
  row(box,'Always 50% (reference)',score(a.flat_baseline_brier));
  if(a.settled<50)box.append(el('p','Small sample. This is not enough evidence to draw strong conclusions.','warn'));
  const more=el('details','','info-advanced');more.open=state.marketDetails.has('audit');more.addEventListener('toggle',()=>{if(more.open)state.marketDetails.add('audit');else state.marketDetails.delete('audit')});
  more.append(el('summary','What calibration means'));const body=el('div','','info-advanced-body');
  body.append(el('p','The table compares average model estimates with the frequency of actual UP outcomes. It is historical, not a signal for a future market. Each bracket can have very few observations.','info-note'));
  for(const k of Object.keys(labels)){const bins=a.models?.[k]?.bins;if(!Array.isArray(bins)||!bins.length)continue;const card=br(body);card.append(el('strong',labels[k]));for(const b of bins){if(!Number.isInteger(b.count)||b.count<1)continue;row(card,pc(b.average_forecast)+' forecast · '+b.count+' markets',pc(b.observed_up)+' finished UP','','detail');}}
  more.append(body);box.append(more);
  dailyAudit(box,a);
 }
 function dailyAudit(box,a){
  if(!Array.isArray(a.chronological))return;
  const more=el('details','','info-advanced');more.open=state.marketDetails.has('audit-days');
  more.addEventListener('toggle',()=>{if(more.open)state.marketDetails.add('audit-days');else state.marketDetails.delete('audit-days')});
  more.append(el('summary','Accuracy over time (completed days)'));
  const body=el('div','','info-advanced-body');
  body.append(el('p','Separate UTC days, including days with no readings. Captured / 96 shows coverage of scheduled windows, not uptime. Scores use the same officially resolved observations; at least '+String(a.daily_min_settled)+' are needed per day to show descriptive errors. Models may learn over time, so this is not a frozen-model test. No rule is selected or changed.','info-note'));
  if(!a.chronological.length)sub(body,'Waiting for the first complete calendar day.');
  const labels={main:'Main',practice:'Practice blend',earlier:'Earlier model',midpoint:'Market midpoint'};
  for(const day of a.chronological){
   if(!Number.isInteger(day.captured)||!Number.isInteger(day.settled)||day.expected!==96)continue;
   const card=br(body);card.append(el('strong',day.date+' UTC'));
   row(card,'Captured windows',day.captured+' / '+day.expected);
   row(card,'Officially resolved',String(day.settled));
   if(day.first_recorded_day)sub(card,'First recorded day may be partial.');
   if(day.settled<a.daily_min_settled){sub(card,'Small sample · scores withheld');continue;}
   for(const k of Object.keys(labels)){const x=day.brier?.[k];if(num(x)&&x>=0&&x<=1)row(card,labels[k],x.toFixed(3));}
   row(card,'Always 50% (reference)','0.250');
  }
  more.append(body);box.append(more);
 }
 function trials(host,f,ok){
  const box=el('section','','info-card');host.append(box);
  box.append(el('h3','Earlier models · separate learning trials'));
  if(!f?.lanes){sub(box,'Trials unavailable');return}
  sub(box,'Each trial compares selling early with holding the same contract. After '+f.minimum+' resolved markets, it chooses an exit or skips before seeing the outcome.');
  for(const k of ['consensus','reversal','trend']){
   const a=f.lanes[k],r=br(box);
   if(!a)continue;
   row(r,({trend:'Momentum · breakout',reversal:'Reversal · retest',consensus:'Legacy Team · settlement'})[k],a.n+' resolved');
   if(ok&&f.state?.[k])sub(r,f.state[k]);
   if(a.n){
    row(r,'Quick · '+a.quick_wins+'/'+a.n+' wins',net(a.quick),color(a.quick),'detail');
    row(r,'Hold · '+a.hold_wins+'/'+a.n+' wins',net(a.hold),color(a.hold),'detail');
   }
   if(a.n<f.minimum)sub(r,(f.minimum-a.n)+' more results before selection');
   else if(!a.selected&&!a.skipped)sub(r,'Ready for first forward decision');
   else{
    row(r,'Selected · '+(a.selected?a.wins+'/'+a.selected+' wins':'all skipped'),a.selected?net(a.net):'No trades',color(a.net));
    sub(r,'Last resolved choice · '+a.last+' · based on '+a.trained+' earlier markets');
    sub(r,a.skipped+' skipped. On these same post-training opportunities, always selling early earned '+net(a.benchmark_quick)+' and always holding earned '+net(a.benchmark_hold)+'.');
   }
  }
  sub(box,'One contract per trial per market. Only finalized markets count. Skips earn zero. Small samples can mislead. Trials stay separate from lifetime totals.');
  box.append(el('h3','Legacy signal checks'));
  for(const [title,counts] of [['Original',f.original],['Trial',f.trial]]){
   const ranked=Object.entries(counts||{}).sort((a,b)=>b[1]-a[1]);
   if(!ranked.length)continue;
   const r=br(box);row(r,title,ranked.reduce((s,x)=>s+x[1],0)+' checks');
   for(const [key,n] of ranked.slice(0,3))row(r,key,String(n),'','detail');
  }
  sub(box,'Most frequent signal checks since restart. These include repeat quotes and checks during open trades.');
 }
 function compareStyles(host,d){
  const b=d.standings;
  if(!b)return;
  const box=el('section','','info-card');host.append(box);
  box.append(el('h3','Three traders · net after costs'));
  sub(box,b.markets+' completed markets with at least one trade. Skips count as $0. Unfinished markets stay out.');
  const order=lanes.slice().sort((a,c)=>b.lanes[c].net-b.lanes[a].net);
  for(const k of order){
   const v=b.lanes[k];
   row(box,names[k]+' · '+v.closed+' closed',v.closed?net(v.net):'No trades',color(v.net));
  }
  sub(box,'One contract per entry. Traders can enter different numbers of times. Early rankings can change.');
  const a=d.dip_test;
  if(a){
   box.append(el('h3','Breakout · second contract test'));
   if(a.count){
    row(box,'Matched trades',String(a.count));
    row(box,'One contract',net(a.base));
    row(box,'With second contract',net(a.base+a.extra));
    row(box,'Extra cost',net(a.spent));
    row(box,'Change in net',net(a.extra),color(a.extra));
   }else sub(box,'Waiting for a qualifying dip and official result.');
   sub(box,'Hypothetical only. A second contract costs more and can increase losses. Excluded from scores.');
  }
 }
 function paperAmounts(host,q,closed){
  const cf=Live.paperCashflows(q,closed),fmt=Live.paperDollars;
  const box=el('div','','study-money');
  const sized=Live.sizedCashflows(q,closed);
  if(sized){
   sub(box,'Risk-sized paper estimate');
   row(box,'Simulated amount invested',dollars(sized.paid),'','detail');
   if(closed)row(box,q.reason==='Official settlement'?'Estimated settlement received':'Estimated sale received',dollars(sized.received),'','detail');
   row(box,closed?'Modeled total fees':'Modeled buy fee',fmt(sized.fees),'','detail');
   if(closed){
    row(box,sized.profit>0?'Estimated net profit':sized.profit<0?'Estimated net loss':'Estimated net result',dollars(sized.profit),color(sized.profit),'study-net');
    if(num(sized.roi))sub(box,'Return on amount invested: '+(sized.roi>0?'+':'')+(100*sized.roi).toFixed(1)+'%');
   }else sub(box,'Open · final result pending');
   if(q.size_reason)sub(box,q.size_reason);
   sub(box,'Proportional simulation only · original one-contract record below.');
  }
  row(box,'Bought for (incl. fee)',fmt(cf.paid),'','detail');
  if(closed)row(box,q.reason==='Official settlement'?'Settlement received':'Sold for (after fee)',fmt(cf.received),'','detail');
  row(box,closed?'Total fees':'Buy fee',fmt(cf.fees),'','detail');
  sub(box,'Contract prices: buy '+fmt(q.price)+(closed?' · '+(q.reason==='Official settlement'?'payout ':'sell ')+fmt(q.exit_price):''));

  if(closed)row(box,cf.profit>0?'Net profit':cf.profit<0?'Net loss':'Net result',fmt(cf.profit,true),color(cf.profit),'study-net');
  else sub(box,'Open · final profit/loss pending');
  host.append(box);
 }
 function studyDetails(key,label){
  const panel=el('details','','study-details'),summary=el('summary',label);
  panel.open=state.studyDetails.has(key);
  summary.onclick=()=>{if(panel.open)state.studyDetails.delete(key);else state.studyDetails.add(key)};
  panel.append(summary);
  return panel;
 }
 function studyTradeCard(q,ok,prior=false,showLane=true){
  const closed=Live.closedPaper(q),summary=Live.compactTrade(q,closed),c=summary.amounts,fmt=Live.compactMoney;
  const card=el('div','','study-trade compact-trade'),top=el('div','','lineup');
  const name=(showLane?names[q.lane]+' · ':'')+Live.paperSide(q)+(q.research?' · Research':'');
  top.append(el('strong',name),el('span',closed?Live.paperOutcome(q.pnl):prior?'PENDING':q.research?'TRACKING':ok?'OPEN':'LAST OPEN',closed?'study-outcome '+color(q.pnl):'study-open'));
  card.append(top);
  const grid=el('div','','trade-summary');
  for(const [label,value,tone] of [[summary.estimated?'Stake (est.)':'Paid',fmt(c.paid),''],[q.reason==='Official settlement'?'Payout':'Received',closed?fmt(c.received):'—',''],['Net P&L',closed?fmt(c.profit,true):'—',closed?color(c.profit):'']]){
    const cell=el('div','','trade-metric');cell.append(el('small',label),el('b',value,tone));grid.append(cell);
  }
  card.append(grid);
  if(q.strict&&!closed&&ok&&num(q.mark))sub(card,'If sold now (est.): '+fmt(q.mark,true));
  const time=showLane?new Date(q.entered*1000).toLocaleDateString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'})+' · '+et(q.entered):et(q.entered);
  const fill='Buy '+cents(q.price)+(closed&&num(q.exit_price)?' · '+(q.reason==='Official settlement'?'Payout ':'Sell ')+cents(q.exit_price):'');
  sub(card,fill+' · '+time+' ET');
  const detail=studyDetails('trade-'+(q.strict?'strict-':'')+q.id,'Details');
  if(q.position_trial){
   const t=q.position_trial;
   sub(detail,'Position manager trial · '+(t.screen?'Entry screen passed':'Entry screen not passed')+(t.early?' · '+t.reason:' · Hold'));
   if(t.managed_net!=null)sub(detail,'Managed net '+fmt(t.managed_net,true)+(t.hold_net!=null?' · settlement '+fmt(t.hold_net,true):''));
  }
  if(q.sizing_trial){
   const t=q.sizing_trial,v=t.variable;
   sub(detail,'Sizing trial: $'+t.budget+' budget · '+v.quantity+' contracts · '+t.samples+' prior markets · '+t.reason);
   if(closed)sub(detail,'Trial payout '+fmt(v.payout)+' · fixed-control net '+fmt(t.fixed.net,true));
  }
  paperAmounts(detail,q,closed);
  sub(detail,et(q.entered,true)+' ET · '+(q.kind==='exploration'?'Exploratory':'Strict setup'));
  if(q.entry_reason)sub(detail,'Entry: '+q.entry_reason);
  if(q.research)sub(detail,'Research only · '+q.decision+' · '+q.evidence_markets+' prior markets. Not a scored trade.');
  if(q.policy_version==='V21')sub(detail,'V21 · historical entry screen · hold to settlement');
  if(q.policy_version==='V20')sub(detail,'Adaptive paper test · '+(q.exit_policy==='hold'?'hold to settlement':'managed exit')+(q.entry_policy==='audit'?' · practice control':''));
  if(closed)sub(detail,'Closed '+et(q.exited,true)+' ET'+(q.reason?' · '+q.reason:''));
  else if(prior)sub(detail,'Previous round ended; official result not yet recorded.');
  card.append(detail);
  return card;
 }
 function strictStatus(l,ok,records){
  if(!ok)return 'Data paused';
  if(records.some(q=>!Live.closedPaper(q)))return l?.state==='Holding to settlement'?'Holding to result':l?.state==='Exit pending'?'Closing position':'Position open';
  const label=l?.state||'Watching';
  const plain={'Watching':'Watching for a setup','Window limit':'Round entry limit reached','Building 5m range':'Watching first 5 minutes','Window passed':'Entry window ended','Entry window closed':'Entry window closed','Cooldown':'Waiting after exit','Loss limit':'Paused · loss limit','Thin book':'Waiting for liquidity','Waiting':'Waiting for data','Outside 15–85¢':'Price outside entry range'};
  if(label.startsWith('Checking '))return 'Checking '+label.slice(9)+' setup';
  if(label.startsWith('Spread above'))return 'Buy/sell gap too wide';
  return plain[label]||label;
 }
 function simpleResults(host,d,a){
  host.append(el('h2','Trader results','group-title'));
  const scored=Live.scores(d,false);
  sub(host,'Strict paper strategies · profit after modeled costs');
  if(!scored){sub(host,'Waiting for verified score records.');return;}
  const date=(d.styles||d.period).started;
  sub(host,'Since '+new Date(date*1000).toLocaleDateString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'})+' · '+et(date)+' ET');
  const grid=el('div','','result-grid');
  for(const k of lanes){
   const q=Live.laneScore(scored.scalps.lanes[k]),card=el('div','','result-card'),head=el('div','','lineup');
   card.dataset.lane=k;
   head.append(el('strong',names[k]),el('b',q.pnl===null?'—':dollars(q.pnl),color(q.pnl)));
   const metrics=el('div','','result-metrics');
   metrics.append(el('span',q.closed?pc(q.rate)+' win rate':'No closed trades'),el('span',q.closed+' trades'));
   card.append(head,metrics,el('small',q.wins+' won · '+(q.losses??'—')+' lost'+(q.flat?' · '+q.flat+' even':'')));
   grid.append(card);
  }
  host.append(grid);
  equity(host,scored.scalps,'Strict cumulative net');
  const teams=el('div','','study-trade');
  teams.append(el('h3','Breakout team comparison','minor-title'));
  sub(teams,'Separate one-contract paper results · no pooled balances');
  const late=d?.late_breakout;
  const all=[['BTC Early',scored.scalps.lanes.consensus],['BTC Late',late?{closed:late.trades,wins:late.wins,losses:late.trades-late.wins,flat:0,pnl:late.net}:null]];
  for(const asset of ['ETH','SOL'])for(const lane of ['early','late'])all.push([asset+' '+(lane==='early'?'Early':'Late'),d?.crypto_breakout?.[asset]?.lanes?.[lane]]);
  for(const [label,score] of all){const q=Live.laneScore(score);row(teams,label,q.closed?pc(q.rate)+' · '+dollars(q.pnl)+' · '+q.closed+' trades':'No closed trades',color(q.pnl),'detail');}
  host.append(teams);
  if(a?.lanes){
   const panel=studyDetails('results-other','Separate experiment results');
   sub(panel,'Not combined with strict results. Research signals are hypothetical.');
   for(const k of lanes){
    const l=a.lanes[k],p=l?.research?.practice,v=l?.adaptive;
    if(!l)continue;
    panel.append(el('h3',names[k],'minor-title'));
    if(p)row(panel,'Practice research · '+p.settled+' settled',p.settled?dollars(p.net):'Waiting',color(p.net),'detail');
    if(v)row(panel,'Qualified '+v.version+' · '+v.closed+' closed',v.closed?dollars(v.net):'Validating',color(v.net),'detail');
   }
   host.append(panel);
  }
 }
 function activeRounds(d,ok){
  const host=$('activeRounds');host.replaceChildren();
  const a=d?.active_round;
  if(state.activeTab==='performance'){simpleResults(host,d,a);return;}
  if(state.activeTab==='research'){
   host.append(el('h2','Research lab','group-title'));
   sub(host,'Independent paper experiments · not added to trader results.');
   if(a?.lanes)activePerformance(host,d,a);else sub(host,'Waiting for research records.');
   return;
  }
  const market=Live.roundMarket(a,state.market,timestamp());
  const parts=Live.partitionPaper(a,market),research=Live.partitionResearch(a,market),strict=Live.strictRecords(d,market);
  if(state.activeTab==='history'){
   host.append(el('h2','Trade history','group-title'));
   sub(host,'Previous rounds only · paper trades');
   activeTape(host,a||{},parts,research,strict,d);
   return;
  }
  const current=ok&&market===d?.last_tick?.market;
  featuredDashboard(host,d,current,market);
 }
 function featuredReceipt(q,current,prior=false){
  const closed=Live.closedPaper(q),cf=Live.paperCashflows(q,closed),money=Live.paperDollars;
  const card=el('article','','featured-ticket'),header=el('div','','lineup'),side=el('strong',Live.paperSide(q),dir(q.side));
  const result=closed?Live.paperOutcome(q.pnl):prior?'AWAITING RESULT':current?'OPEN':'LAST RECORDED OPEN';
  header.append(side,el('span',result,closed?'study-outcome '+color(q.pnl):'study-open'));
  card.append(header);
  const hero=el('div','','featured-ticket-metrics');
  for(const [label,v,tone] of [['Buy price',cents(q.ask),''],['Paid incl. fee',money(cf.paid),''],[closed?'Net result':'Est. net if sold',closed?money(q.pnl,true):current?money(q.mark,true):'—',closed?color(q.pnl):current?color(q.mark):'']]){
   const cell=el('div','','featured-metric');cell.append(el('small',label),el('b',v,tone));hero.append(cell);
  }
  card.append(hero);
  const stamp=x=>num(x)?new Date(x*1000).toLocaleDateString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'})+' · '+et(x,true)+' ET':'—';
  const data=el('div','','featured-facts');
  row(data,'Quantity','1 contract','','detail');
  row(data,'Quoted price at buy',num(q.ask)?(q.ask*100).toFixed(2).replace(/\.?0+$/,'')+'¢ · '+(q.ask*100).toFixed(2).replace(/\.?0+$/,'')+'% price-implied':'—','','detail');
  row(data,'Modeled fill with slippage',cents(q.price),'','detail');
  row(data,'Buy fee',money(q.entry_fee),'','detail');
  row(data,'Bought at',stamp(q.entered),'','detail');
  if(num(q.signal))row(data,'First qualifying quote',stamp(q.signal)+' · '+cents(q.signal_ask),'','detail');
  if(closed){
   row(data,q.reason==='Official settlement'?'Settlement price':'Sell price',cents(q.exit_price),'','detail');
   row(data,'Received (after fee)',money(cf.received),'','detail');
   row(data,'Exit fee',money(q.exit_fee),'','detail');
   row(data,q.reason==='Official settlement'?'Result recorded at':'Sold at',stamp(q.exited),'','detail');
   sub(data,q.reason==='Official settlement'?'Held to official settlement. No early sale.':(q.reason||'Recorded exit'));
  }else{
   if(current&&!prior)row(data,'Current sell bid',cents(q.asset?q.sellBid:(q.side==='UP'?state.d?.last_tick?.yes_bid:state.d?.last_tick?.no_bid)),'','detail');
   row(data,'Scheduled market close',stamp(q.closes),'','detail');
   if(num(cf.paid))row(data,'If right at settlement',money(1-cf.paid,true),'up','detail');
   if(num(cf.paid))row(data,'If wrong at settlement',money(-cf.paid,true),'down','detail');
   sub(data,prior?'Market ended · waiting for official settlement':current?(q.late?'Final-five-minute paper rule holds to official settlement.':'Original strict rule holds to official settlement.'):'Feed paused · not a current quote.');
  }
  card.append(data);
  return card;
 }
 function breakoutConditions(status,preview,asset,current){
  const box=el('div','','breakout-conditions');
  box.append(el('strong','Paper decision preview','condition-heading'));
  if(!current||!preview){sub(box,'Waiting for verified round data.');status.append(box);return;}
  if(![preview.spot,preview.up,preview.down].every(num)){
   sub(box,preview.reason||'The opening range is not complete.');status.append(box);return;
  }
  const places=asset==='BTC'?2:5;
  row(box,'Current '+asset+' price',cash(preview.spot,places),'','detail');
  for(const side of ['up','down']){
   const level=preview[side],strict=preview[side+'_strict']===true,met=preview[side+'_met']===true;
   const comparator=side==='up'?(strict?'>': '≥'):(strict?'<':'≤');
   const distance=Math.max(0,side==='up'?level-preview.spot:preview.spot-level);
   const cell=el('div','','condition-price '+side);
   cell.append(el('b',side.toUpperCase()+' price condition '+comparator+' '+cash(level,places)));
   sub(cell,met?'Price condition met · other checks still apply':distance===0?'At boundary · waiting for a strict crossing':cash(distance,places)+' away · price condition not met');
   box.append(cell);
  }
  sub(box,'Existing paper rules only. Entry timing, quote confirmation, limits and order-book checks still apply. Levels are rounded; not a prediction or an order.');
  status.append(box);
 }
 function breakoutCard(host,{title,subtitle,score,end,current,clockId,action,reason,records,pending,empty,latest,preview,asset='BTC'}){
  const panel=el('section','','panel breakout-card');
  panel.setAttribute('aria-label',title+' paper trader');
  panel.append(el('h2',title,'featured-title'));
  sub(panel,subtitle);
  const s=Live.laneScore(score),grid=el('div','','featured-stats');
  for(const [label,v,tone] of [['Win rate',s.closed?pc(s.rate):'—',''],['Total net',s.pnl===null?'—':dollars(s.pnl),color(s.pnl)],['Closed trades',score?String(s.closed):'—','']]){
   const cell=el('div','','featured-metric');cell.append(el('small',label),el('b',v,tone));grid.append(cell);
  }
  panel.append(grid);
  sub(panel,score?s.wins+' won · '+(s.losses??'—')+' lost · after modeled costs'+(s.closed&&num(s.pnl)?' · Avg net '+Live.net(s.pnl/s.closed)+'/trade':''):'Waiting for verified score records.');
  const status=el('div','','featured-status'),line=el('div','','lineup');
  line.append(el('strong','This round'),el('span',num(end)?et(end-900)+' – '+et(end)+' ET':'Waiting for round','study-status'));status.append(line);
  const left=current&&num(end)?Math.max(0,Math.ceil(end-timestamp())):null;
  const countdown=el('div','','featured-countdown'),clock=el('b',left===null?'—:—':pad(Math.floor(left/60))+':'+pad(left%60));
  clock.id=clockId;countdown.append(el('span','Time remaining'),clock);status.append(countdown);
  status.append(el('div',action,'featured-action'));
  sub(status,reason||'No additional details.');
  breakoutConditions(status,preview,asset,current);
  panel.append(status);
  if(records.length)for(const r of records)panel.append(featuredReceipt(r,current));
  else if(!pending.length)sub(panel,empty);
  for(const r of pending)panel.append(featuredReceipt(r,false,true));
  if(!records.length&&!pending.length&&latest){
   sub(panel,'Last completed trade');
   panel.append(featuredReceipt(latest,false));
  }
  host.append(panel);
 }
 function cryptoDashboard(host,d,asset){
  const a=d?.crypto_breakout?.[asset],now=timestamp();
  const fresh=!state.err&&a?.market?.startsWith('KX'+asset+'15M-')&&num(a.at)&&now-a.at>=-2&&now-a.at<=8&&num(a.end)&&now<a.end;
  const head=el('div','','featured-status');
  head.append(el('strong',asset+' · 15-minute market'));
  if(fresh){row(head,'Spot / target',cash(a.spot,4)+' / '+cash(a.target,4),'','detail');sub(head,a.feeds+' spot feeds · independent paper study');}
  else sub(head,'Waiting for verified market data');
  host.append(head);
  const recent=$('featuredRecent');recent.replaceChildren();
  recent.append(el('h2','Recent '+asset+' trades','group-title'));
  const closed=[];
  for(const lane of ['early','late']){
   const l=a?.lanes?.[lane],map=r=>{
    const q=Live.lateReceipt(r);
    return q?{...q,asset,late:lane==='late',mark:fresh?q.mark:null,sellBid:q.side==='UP'?a.yes_bid:a.no_bid}:null;
   };
   const ticket=fresh?map(l?.current):null,last=map(l?.latest),pending=(l?.pending||[]).map(map).filter(Boolean);
   const records=ticket?[ticket]:[];
   const previous=last&&Live.closedPaper(last)&&last.market!==a?.market?last:null;
   if(!fresh&&last&&!Live.closedPaper(last)&&!pending.some(q=>q.market===last.market))pending.push(last);
   const action=fresh?(ticket?(Live.closedPaper(ticket)?'Trade complete':'Holding '+ticket.side):(l?.state||'Waiting')):'Waiting for fresh data';
   breakoutCard(host,{title:(lane==='early'?'Early Breakout':'Late Breakout'),subtitle:'Paper only · '+asset+' · '+(lane==='early'?'minutes 5–10':'five minutes left'),score:l,end:fresh?a.end:null,current:fresh,clockId:'alt'+lane+'Clock',action,reason:fresh?(l?.reason||action):'Last recorded trades remain visible.',records,pending,empty:'No paper entry recorded this round.',latest:previous,preview:a?.breakout_preview,asset});
   for(const r of l?.recent||[]){const q=map(r);if(q)closed.push(q);}
  }
  closed.sort((x,y)=>y.exited-x.exited);
  for(const q of closed.slice(0,5)) {const block=featuredReceipt(q,false);block.prepend(el('small',q.late?'Late Breakout':'Early Breakout','sub'));recent.append(block);}
  if(!closed.length)sub(recent,'No settled paper trades yet.');
 }
 function featuredDashboard(host,d,current,market){
  const selector=el('div','','study-filters crypto-selector');
  for(const [asset,label] of [['FAV','Favorites'],['BTC','Bitcoin'],['ETH','Ethereum'],['SOL','Solana']]){
   const b=el('button',label);b.type='button';b.setAttribute('aria-pressed',String(state.asset===asset));
   b.onclick=()=>{state.asset=asset;state.key='';render();};selector.append(b);
  }
  host.append(selector);
  if(state.asset==='FAV'){
   const panel=el('div','','favorite-board');
   panel.append(el('h2','Your four favorite paper traders','group-title'));
   renderFavoriteGroups(panel,d,timestamp(),state.err,true);host.append(panel);return;
  }
  if(state.asset!=='BTC'){cryptoDashboard(host,d,state.asset);return;}

  const q=Live.featuredRecords(d,market),score=Live.scores(d,false)?.scalps?.lanes?.consensus,l=d?.scalps?.lanes?.consensus;
  const end=d?.last_tick?.market===market?d.last_tick.closes:q.current[0]?.closes;
  const currentOpen=q.current.find(x=>!Live.closedPaper(x));
  let action=strictStatus(l,current&&!!l,q.current),reason='';
  if(currentOpen&&current){action='Holding '+currentOpen.side;reason='Waiting for official settlement; no timed early exit.'}
  else if(q.current.length&&q.current.every(Live.closedPaper)){action='Trade complete';reason='Completed trade stays here until the next verified round.'}
  else if(current&&q.pending.length){action='Waiting for previous result';reason='The prior position has not settled.'}
  else if(current&&l){reason=typeof d?.guide?.reason==='string'?d.guide.reason:''}
  else reason='Live prices are not verified. Last recorded trades remain visible.';
  breakoutCard(host,{title:'Early Breakout',subtitle:'Paper only · original strict opening-range rules',score,end,current,clockId:'featuredClock',action,reason,
   records:q.current,pending:q.pending,empty:'No paper entry recorded this round.',latest:q.history[0],preview:d?.breakout_preview});
  const preview=el('div','','featured-status');
  preview.append(el('strong','Two-contract comparison · paper estimate'));
  const doubled=Live.doubleBreakoutPreview(currentOpen,d?.last_tick,timestamp(),current);
  if(doubled){
   sub(preview,'Original paper entry: '+currentOpen.side+' · '+cents(currentOpen.ask));
   row(preview,'2 contracts · modeled cost',cash(doubled.paid),'','detail');
   row(preview,'If correct at settlement',dollars(doubled.profit),'up','detail');
   row(preview,'If incorrect at settlement',dollars(doubled.loss),'down','detail');
   row(preview,'Current ask per contract',cents(doubled.currentAsk),'','detail');
   sub(preview,'Calculated from the recorded paper entry, not a live fill. Current prices and fees may differ.');
  }else sub(preview,'Waiting for an open original strict paper trade and verified prices.');
  sub(preview,'No order is sent. Original one-contract ledger unchanged.');
  host.lastElementChild.append(preview);

  const late=d?.late_breakout,r=late?.market===market?late.current:null,ticket=Live.lateReceipt(r),last=Live.lateReceipt(late?.latest_trade||late?.latest);
  const lateScore=late?{closed:late.trades,wins:late.wins,losses:late.trades-late.wins,flat:0,pnl:late.net}:null;
  const previous=last&&last.market!==market?last:null;
  const pending=previous&&!Live.closedPaper(previous)?[previous]:[];
  let lateAction='Data paused',lateReason='Live prices are not verified. Last recorded trades remain visible.';
  if(ticket&&Live.closedPaper(ticket)){lateAction='Trade complete';lateReason='Completed trade stays here until the next verified round.'}
  else if(ticket&&current){lateAction='Holding '+ticket.side;lateReason='Waiting for official settlement; no timed early exit.'}
  else if(current&&r&&!ticket){lateAction='Passed this round';lateReason=r.reason;}
  else if(current&&late){lateAction=late.state||'Watching for a setup';lateReason=lateAction==='Waiting for five minutes left'?'Watching the market until the final five minutes.':'Checking the strict opening-range setup.';}
  breakoutCard(host,{title:'Late Breakout',subtitle:'Paper only · final 5 minutes',score:lateScore,end,current,clockId:'lateFeaturedClock',action:lateAction,reason:lateReason,
   records:ticket?[ticket]:[],pending,empty:'No paper entry recorded this round.',latest:previous&&Live.closedPaper(previous)?previous:null,preview:d?.breakout_preview});
  if(late?.paired){
   const comparison=el('div','','breakout-comparison');
   row(comparison,'Matched rounds ('+late.paired+') · early / late',dollars(late.early_net)+' / '+dollars(late.late_net),'','detail');
   host.append(comparison);
  }
  const recent=$('featuredRecent');recent.replaceChildren();
  recent.append(el('h2','Recent Breakout trades','group-title'));
  sub(recent,'Previous rounds · original strict ledger');
  if(!q.history.length)sub(recent,'No previous closed trades available yet.');
  for(const [i,r] of q.history.slice(0,3).entries()){
   if(i===0){recent.append(featuredReceipt(r,false));continue;}
   const card=studyTradeCard(r,false);
   const summary=el('div','','featured-recent-time');
   summary.append(el('span','Bought '+et(r.entered,true)+' ET'),el('span','Closed '+et(r.exited,true)+' ET'));
   card.insertBefore(summary,card.lastElementChild);recent.append(card);
  }
  const more=el('button','More trade history','study-more');more.type='button';more.onclick=()=>{state.historyType='strict';state.activeFilter='consensus';state.activeLimit=5;$('activeHistory').click()};recent.append(more);
 }
 function activeTape(host,a,parts,research,strict,d){
  const kind=el('div','','study-filters');
  for(const [key,label] of [['strict','Strict'],['research','Practice'],['scored','Other scored']]){
   const b=el('button',label);b.type='button';b.setAttribute('aria-pressed',String(state.historyType===key));
   b.onclick=()=>{state.historyType=key;state.activeLimit=5;state.key='';render()};kind.append(b);
  }
  host.append(kind);
  const filters=el('div','','study-filters');
  for(const k of ['all',...lanes]){
   const b=el('button',k==='all'?'All teams':names[k]);b.type='button';b.setAttribute('aria-pressed',String(state.activeFilter===k));
   b.onclick=()=>{state.activeFilter=k;state.activeLimit=5;state.key='';render()};filters.append(b);
  }
  host.append(filters);

  const match=q=>state.activeFilter==='all'||q.lane===state.activeFilter;
  const isResearch=state.historyType==='research',isStrict=state.historyType==='strict',group=isStrict?(state.activeFilter==='consensus'?Live.featuredRecords(d,Live.roundMarket(a,state.market,timestamp())):strict):isResearch?research:parts;
  const records=group.history.filter(match).sort((a,b)=>b.exited-a.exited),visible=records.slice(0,state.activeLimit);
  if(group.pending.some(match)){const pending=studyDetails('history-pending-'+state.historyType,'Awaiting settlement · '+group.pending.filter(match).length);for(const q of group.pending.filter(match))pending.append(studyTradeCard(q,false,true));host.append(pending);}
  const closedTotal=lanes.filter(k=>state.activeFilter==='all'||state.activeFilter===k)
   .reduce((n,k)=>n+(isResearch?(a.lanes?.[k]?.research?.practice?.settled||0):(a.lanes?.[k]?.closed||0)),0)-group.current.filter(q=>match(q)&&Live.closedPaper(q)).length;
  sub(host,isStrict?'Showing '+visible.length+' of '+records.length+' available recent strict trades':visible.length+' of '+Math.max(0,closedTotal)+(isResearch?' settled research results':' closed trades'));
  if(!records.length){sub(host,'No completed trades from previous rounds in this view.');return;}
  for(const q of visible)host.append(studyTradeCard(q,true));
  if(visible.length<records.length){
   const more=el('button','Show more closed trades','study-more');more.type='button';
   more.onclick=()=>{state.activeLimit+=15;state.key='';render()};host.append(more);
  }
 }
 function valueAudit(host,a){
  const panel=el('div','','study-trade performance-tile');
  panel.append(el('h3','Price vs. probability · value study','group-title'));
  sub(panel,'Paper only · one contract at minute 5 · official results');
  if(!a){sub(panel,'Waiting for the first audit reading.');host.append(panel);return;}
  sub(panel,a.settled+' settled · '+(a.captured-a.settled)+' tracking');
  for(const [k,label] of [['favorite','Always buy favorite'],['raw_always','Best estimated value, no filter'],['raw_edge','Only estimated edge ≥ 4¢']]){
   const v=a.arms[k];row(panel,label+' · '+v.trades,v.markets?dollars(v.net):'Waiting',color(v.net),'detail');
  }
  const details=studyDetails('value-audit','Calibration, price ranges and skipped trades');
  sub(details,'Matched forward sample · '+a.validation+' settled markets with at least '+a.fit_min+' earlier outcomes in the probability bucket.');
  for(const [k,label] of [['favorite','Favorite'],['raw_always','Best estimated value'],['raw_edge','Raw 4¢ filter'],['calibrated_edge','Calibrated + market-anchored 4¢ filter']]){
   const v=a.matched[k];row(details,label+' · '+v.trades,v.markets?dollars(v.net):'Waiting',color(v.net),'detail');
   if(num(v.per_market))sub(details,'Net per opportunity '+net(v.per_market)+' · '+v.wins+' won');
  }
  for(const [k,label] of [['under32','Under 32¢'],['32to64','32–64¢'],['over64','Over 64¢']]){
   const v=a.bands[k];row(details,label+' · '+v.trades,v.markets?dollars(v.net):'Waiting',color(v.net),'detail');
  }
  const r=a.rejected;sub(details,r.count+' skipped · '+r.missed_wins+' missed wins · '+r.avoided_losses+' avoided losses');
  row(details,'Net if skipped signals were taken',r.count?dollars(r.net_if_taken):'Waiting',color(r.net_if_taken),'detail');
  sub(details,'Actual sampled ask + modeled fee and 1¢ slippage; no historical fill reconstruction or automatic promotion. Estimated value is not guaranteed.');
  panel.append(details);host.append(panel);
 }
 function activePerformance(host,d,a){
  valueAudit(host,d.forecast_audit?.value_audit);
  if(d.breakout_lab){
   const b=d.breakout_lab,panel=el('div','','study-trade performance-tile');
   panel.append(el('h3','Strict Breakout research','group-title'));
   sub(panel,b.settled+' matched settled · '+(b.captured-b.settled)+' tracking · paper only');
   for(const [key,label] of [['strict','Original strict Breakout'],['combined','Price + forecast filter'],['managed','Adaptive exits'],['combined_managed','Combined + adaptive exits']]){
    const v=b.arms[key];row(panel,label+' ('+v.trades+')',b.settled?dollars(v.net):'Waiting',color(v.net),'detail');
   }
   const more=studyDetails('breakout-lab','Price bands and capacity');
   for(const [key,label] of [['under32','Under 32¢'],['32to64','32–64¢'],['over64','Over 64¢']]){
    const v=b.historical[key];if(v)row(more,label+' · '+v.trades+' historic',dollars(v.net),color(v.net),'detail');
   }
   sub(more,'Historical price groups are descriptive, not tested filters.');
   for(const [key,label] of [['price','Price only'],['forecast','Forecast only']]){
    const v=b.arms[key];row(more,label+' ('+v.trades+')',b.settled?dollars(v.net):'Waiting',color(v.net),'detail');
   }
   const c=b.capacity;row(more,'$5 capacity trial · settlement',c.opportunities?dollars(c.net):'Waiting',color(c.net),'detail');
   sub(more,c.contracts+' modeled contracts · '+dollars(c.paid)+' spent · '+c.full_budget_depth+' / '+c.opportunities+' with displayed depth for target size');
   sub(more,'Depth estimate only, not executable fills. Exact same entry sample; no automatic promotion.');
   panel.append(more);host.append(panel);
  }
  const legacy=studyDetails('legacy-active','Older paper records and learning details');
  sub(legacy,'All-time paper net · after modeled costs');
  for(const k of lanes){
   const l=a.lanes[k];if(!l)continue;
   const card=el('div','','study-trade performance-tile'),head=el('div','','lineup');
   head.append(el('strong',names[k]),el('b',l.closed?dollars(l.net):'—',color(l.net)));card.append(head);
   sub(card,(l.closed?pc(l.wins/l.closed):'—')+' win rate · '+l.closed+' trades (1 contract each)');
   const z=l.sized;
   if(l.adaptive?.version==='V21')row(card,'V21 paper net',l.adaptive.closed?dollars(l.adaptive.net):'Validating',color(l.adaptive.net),'detail');
   const detail=studyDetails('performance-'+k,'Details');
   if(l.adaptive?.version==='V21'&&l.research?.practice){
    const p=l.research.practice;
    row(card,'Research net',p.settled?dollars(p.net):'Waiting',color(p.net),'detail');
    sub(card,p.wins+' won · '+p.losses+' lost'+(p.flat?' · '+p.flat+' even':'')+' · '+p.pending+' tracking');
    if(l.adaptive.closed)sub(card,'Qualified: '+l.adaptive.wins+' won · '+(l.adaptive.losses??0)+' lost'+(l.adaptive.flat?' · '+l.adaptive.flat+' even':''));
   }
   row(detail,'Closed outcomes',l.wins+' wins · '+(l.losses??'—')+' losses · '+(l.flat??'—')+' even','','detail');
   sub(detail,l.closed+' closed · '+l.markets+' distinct markets · '+l.exploration+' exploratory entries');
   if(l.paired)row(detail,'Matched hold / early exit',dollars(l.hold)+' / '+dollars(l.managed),'','detail');
   if(z){
    row(detail,'Sized paper net (all sized entries)',z.closed?dollars(z.net):'No closed trades',color(z.net),'detail');
    sub(detail,z.closed+' closed · '+z.one+' × $1 · '+z.two+' × $2 · '+z.five+' × $5 entries');
    if(z.spent>0)sub(detail,'Cumulative paper stake: '+dollars(z.spent)+' · net return '+(100*z.net/z.spent).toFixed(1)+'%');
   }
   if(l.adaptive){
    const v=l.adaptive;
    row(detail,(v.version||'V20')+' results (new rules only)',v.closed?dollars(v.net):'Collecting results',color(v.net),'detail');
    sub(detail,v.closed+' closed · '+v.hold+' hold / '+v.managed+' managed entries');
   }
   if(l.replay)sub(detail,'Historical strict-entry replay: '+l.replay.markets+' recorded markets, '+l.replay.qualified+' passed · hold all '+dollars(l.replay.baseline_net)+' · screened hold '+dollars(l.replay.qualified_net)+'. Retrospective only.');
   if(l.research?.strict&&l.research?.exploration){
    for(const [name,p] of [['All confirmed setups',l.research.strict],['Exploratory signals',l.research.exploration]]){
     row(detail,name,p.settled?dollars(p.net):'Waiting',color(p.net),'detail');
     sub(detail,p.wins+' won · '+p.losses+' lost · '+p.pending+' tracking');
    }
    sub(detail,'All confirmed setups include qualified and unqualified signals. Research net excludes qualified trades; results use one contract after costs.');
   }
   if(l.learning){
    const p=l.learning,e=p.exit,x=p.exploration;
    sub(detail,'Learning: '+(e.prefer_hold?'Hold favored by historical check':'Managed exit remains baseline')+' · '+e.markets+' prior markets.');
    if(num(e.check_hold)&&num(e.check_managed))row(detail,'Recent validation: hold / managed',net(e.check_hold)+' / '+net(e.check_managed),'','detail');
    if(x.suppress_exploration)sub(detail,'Exploration restricted: both exit methods historically lost; small paper control sample remains.');
   }
   card.append(detail);legacy.append(card);
  }
  host.append(legacy);
  if(a.position_lab){
   const p=a.position_lab,o=p.overall,panel=el('div','','study-trade performance-tile');
   panel.append(el('h3','Adaptive position manager','group-title'));
   sub(panel,o.settled+' matched settled · '+(o.captured-o.settled)+' tracking · paper only');
   row(panel,'Hold to settlement',o.settled?dollars(o.hold_net):'Waiting',color(o.hold_net),'detail');
   row(panel,'Managed exits',o.settled?dollars(o.managed_net):'Waiting',color(o.managed_net),'detail');
   row(panel,'Screened + managed',o.settled?dollars(o.screened_net):'Waiting',color(o.screened_net),'detail');
   const pd=studyDetails('position-lab','Details');
   row(pd,'Screened + hold',o.settled?dollars(o.screened_hold):'Waiting',color(o.screened_hold),'detail');
   sub(pd,o.early_exits+' early exits · '+o.improved+' improved · '+o.worsened+' worsened · '+o.screened+' screened entries');
   for(const k of lanes){
    const v=p.lanes[k];if(v)row(pd,names[k],v.settled?dollars(v.managed_net)+' / '+dollars(v.hold_net):'Waiting','','detail');
   }
   sub(pd,'Managed / hold · same entries, one contract, modeled costs. No automatic promotion.');
   panel.append(pd);host.append(panel);
  }
  if(a.paper_sizing){
   const p=a.paper_sizing,o=p.overall,panel=el('div','','study-trade performance-tile');
   panel.append(el('h3','Variable sizing trial','group-title'));
   sub(panel,o.settled+' settled · '+o.pending+' tracking · paper only');
   row(panel,'Fixed $1 control',o.settled?dollars(o.fixed.net):'Waiting',color(o.fixed.net),'detail');
   row(panel,'Variable $0 / $1 / $2 / $5',o.settled?dollars(o.variable.net):'Waiting',color(o.variable.net),'detail');
   const more=studyDetails('sizing-trial','Details');
   sub(more,'Matched first signals only · whole contracts · $5 shared round budget · modeled costs.');
   for(const k of lanes){
    const l=p.lanes[k];if(!l)continue;
    row(more,names[k],l.settled?dollars(l.variable.net)+' / '+dollars(l.fixed.net):'Waiting','','detail');
    sub(more,'Variable / fixed · '+l.sizes['0']+' skipped · '+l.sizes['1']+' × $1 · '+l.sizes['2']+' × $2 · '+l.sizes['5']+' × $5');
   }
   panel.append(more);host.append(panel);
  }
  const curves=studyDetails('research-curves','Experimental performance charts');
  const scored=Live.activeScores(a);
  if(scored&&a.version_equity&&lanes.every(k=>a.lanes[k]?.adaptive?.version==='V21')){
   if(a.research_equity&&lanes.every(k=>a.lanes[k].research?.practice)){
    equity(curves,{lanes:Object.fromEntries(lanes.map(k=>{const p=a.lanes[k].research.practice;return [k,{closed:p.settled,wins:p.wins,pnl:p.net}]})),equity:a.research_equity},'Research cumulative net');
   }
   equity(curves,{lanes:Object.fromEntries(lanes.map(k=>[k,{...a.lanes[k].adaptive,pnl:a.lanes[k].adaptive.net}])),equity:a.version_equity},'V21 qualified cumulative net');
   const older=studyDetails('all-time-equity','All-time chart');equity(older,scored,'All-time cumulative paper net');curves.append(older);
  }else if(scored)equity(curves,scored);
  host.append(curves);
  if(a.brain?.version==='V22'){
   const b=a.brain, panel=el('div','','study-trade performance-tile');
   panel.append(el('h3','V22 Research Team','group-title'));
   sub(panel,b.review+' · block '+b.block+' · '+b.settled_markets+' settled markets');
   sub(panel,'Paper research only · existing traders unchanged');
   const more=studyDetails('v22-brain','Research team results');
   row(more,'Market analyst',b.forecasts+' settled checkpoints','','detail');
   sub(more,'Rising '+b.regimes.rising+' · Falling '+b.regimes.falling+' · Range '+b.regimes.range);
   for(const [key,label] of [['raw','Current forecast'],['calibrated','Calibrated forecast'],['average','Settlement-average proxy'],['midpoint','Market midpoint']]){
    const v=b.forecast_scores[key];row(more,label,num(v)?v.toFixed(4):'Waiting','','detail');
   }
   sub(more,'Forecast error (Brier score) · lower is better. Fixed 5-minute checkpoint.');
   for(const k of lanes){
    const l=b.lanes[k];if(!l)continue;
    more.append(el('strong',names[k]+' · '+l.setups+' genuine setups'));
    for(const [key,label] of [['baseline','All setups'],['forecast','Forecast filter'],['calibrated','Calibrated filter'],['regime','Market regime filter']]){
     const v=l.arms[key];row(more,label+' · '+v.accepted+' / '+v.opportunities,v.opportunities?dollars(v.net):'Waiting',color(v.net),'detail');
     const f=l.validation[key];if(f.opportunities)sub(more,'Forward sample: '+f.accepted+' / '+f.opportunities+' · '+dollars(f.net)+(key==='baseline'?'':' · '+l.review[key]));
    }
   }
   sub(more,'Reviewer: fixed 96-round blocks. Only earlier settled observations train calibration. No automatic promotion, no live orders.');
   panel.append(more);host.append(panel);
  }
  const research=studyDetails('forecast-research','Forecast research');
  forecastQuality(research,d.forecast_audit);host.append(research);
 }
 function paper(d,ok){
  const pos=$('positions'),host=$('content');
  const filters=$('filters');pos.replaceChildren();host.replaceChildren();filters.replaceChildren();filters.hidden=state.tab!=='tape';
  const s=d?.scalps;
  const date=(d?.styles||d?.period)?.started;
  const since=num(date)?new Date(date*1000).toLocaleDateString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'})+' · '+et(date)+' ET':'';
  put('since',state.lifetime?'Includes previous strategies in each slot':since?'Since '+since:'Loading score period…');
  if(!s?.lanes||!lanes.every(k=>s.lanes[k])||!Array.isArray(s.recent)){sub(pos,'Waiting for strategy records');filters.hidden=true;return}
  const cols=el('div','','score-cols');
  for(const name of ['Strategy','Win rate','Net P&L'])cols.append(el('span',name));
  const grid=el('div','','team-grid');pos.append(cols,grid);
  if(!ok)sub(pos,'Feed paused · showing last reported closed results only');
  for(const k of lanes){
   const a=s.lanes[k],o=a.open,score=Live.laneScore(a),card=el('button','','team-card');card.type='button';
   card.setAttribute('aria-pressed',String(state.filter===k));card.setAttribute('aria-label','Filter paper trades for '+names[k]);
   card.onclick=()=>{state.filter=state.filter===k?'all':k;state.tab='tape';for(const id of ['tape','compare','models'])press(id,id==='tape');state.key='';render()};
   const current=o&&o.market===d?.last_tick?.market;
   const status=!ok?'Paused':o&&!current?'Prior market pending':o?(o.exit_requested?'Exit pending':o.side+' @ '+cents(o.price)):(!d.guide?.bars?'Waiting for bars':a.state==='Watching'?({trend:'EMA · 60s scalp',reversal:'Reclaim · 5m swing',consensus:'5m range · hold'})[k]:(a.state||'Watching'));
   const title=el('div','','identity'),metrics=el('div','','metric'),profit=el('div','','metric');
   title.append(el('strong',names[k],'team-name'),el('small',status,'team-state '+(ok&&current?dir(o.side):'')));
   metrics.append(el('strong',score.closed?pc(score.rate):'—'),
     el('small',score.wins+'W · '+(score.losses??score.nonwins)+'L'+(score.flat?' · '+score.flat+'F':'')));
   profit.append(el('strong',score.pnl===null?'$0.00':dollars(score.pnl),'team-net '+color(score.pnl)),el('small',score.closed+' closed'));
   if(ok&&current&&num(o.mark))title.append(el('small','Open '+net(o.mark)));
   card.dataset.lane=k;card.append(title,metrics,profit);
   grid.append(card);
  }
  pos.append(el('p','After costs · Compare traders in Performance','team-foot'));
  if(state.tab==='tape'){
   for(const k of ['all',...lanes]){const b=el('button',k==='all'?'All':names[k]);b.type='button';b.setAttribute('aria-pressed',String(state.filter===k));b.onclick=()=>{state.filter=k;state.selected=null;state.key='';render()};filters.append(b);}
   const trades=s.recent.filter(q=>q&&lanes.includes(q.lane)&&(state.filter==='all'||q.lane===state.filter));
   if(!trades.length)sub(host,'Waiting for the first paper trade in this view.');
   for(const q of trades){
    const item=el('button','','entry entry-btn'),a=el('div',''),b=el('div','');item.type='button';item.setAttribute('aria-pressed',String(state.selected===q.id));
    item.onclick=()=>chooseTrade(q,num(q.exited)?'exited':'entered');
    const current=q.market===d?.last_tick?.market;
    a.append(el('strong',names[q.lane]+' · '+q.side,dir(q.side)),el('small',et(q.entered,true)+' ET'+(current?' · This market':' · Earlier market')));
    b.append(el('strong',num(q.pnl)?dollars(q.pnl):'Open paper',color(q.pnl)),el('small',cents(q.price)+(q.exit_price==null?' entry':' → '+cents(q.exit_price))));
    item.append(a,b);host.append(item);
    if(state.selected===q.id){const note=el('div','','trade-detail');note.append(el('strong',q.reason||'Recorded entry'),el('span',num(q.exited)?'Exited '+et(q.exited,true)+' ET · Net includes modeled costs.':'Not closed. No realized result.'));host.append(note)}
   }
   if(trades.length)sub(host,'Simulated fills · Tap for exit details.');
  }else if(state.tab==='compare'){
   compareStyles(host,d);
   equity(host,s);
   for(const k of lanes){
    const a=s.lanes[k],p=d.paired?.[k],r=br(host);
    row(r,names[k],a.closed?dollars(a.pnl):'No exits',color(a.pnl));
    row(r,a.wins+' wins / '+a.closed+' closed',cents(a.fees)+' fees','','detail');
    if(num(a.gross)&&a.closed){
     row(r,'Before fees & slippage',net(a.gross),color(a.gross),'detail');
     row(r,'Avg win / loss',net(a.avg_win)+' / '+net(a.avg_loss),'','detail');
     row(r,a.markets+' markets · avg net per trade',net(a.pnl/a.closed),color(a.pnl),'detail');
    }
    if(p&&!(k==='consensus'&&!state.lifetime)){row(r,p.count+' matched · '+p.markets+' markets','Early '+net(p.scalp),'','detail');
     row(r,'Held '+net(p.hold),'Difference '+net(p.scalp-p.hold),color(p.scalp-p.hold),'detail')}
   }
   sub(host,'Matched trades compare an early exit with holding to settlement.');
   host.append(el('h3','Lifetime · includes previous rules','group-title'));
   for(const k of lanes){
    const a=state.d.scalps.lanes[k];
    row(host,names[k]+' · '+a.closed+' closed',(a.closed?pc(a.wins/a.closed):'—')+' · '+dollars(a.pnl),color(a.pnl));
   }
   const shadow=d.shadow;
   if(shadow?.lanes){
    const box=el('section','','info-card');host.append(box);
    box.append(el('h3','V18 · Profit test'));
    sub(box,'Independent paper results since launch · 32–64¢ asks · 4¢ estimated settlement edge after entry costs.');
    if(!ok||!shadow.at||d.server_time-shadow.at>10)sub(box,'Waiting for fresh shadow readings');
    for(const k of lanes){
     const a=shadow.lanes[k];if(!a)continue;
     const r=br(box);
     row(r,names[k],a.closed?net(a.net):'No exits',color(a.net));
     sub(r,a.closed+' closed · '+a.open+' open · '+a.trained+' markets learned');
     if(a.closed)row(r,'Average net per trade',net(a.expectancy),color(a.expectancy),'detail');
     if(a.mode==='OBSERVE_ONLY')sub(r,'Loss limit · observing only');
     sub(r,a.scored+' of '+a.rejected+' filtered signals scored · '+a.missed+' missed wins · '+a.avoided+' avoided losses');
    }
    sub(box,'Skipped signals are scored at settlement. Repeat signals may overlap. Small samples can mislead.');
   }
   trials(host,d.forward,ok);
   forecastQuality(host,d.forecast_audit);
   host.append(el('h3','Other lifetime studies','group-title'));
   for(const [label,v] of [['Main',d.comparison?.baseline],['Confirmation',d.comparison?.confirmed],['Opening',d.opening],['Prior main',d.archive?.main],['Prior dip',d.archive?.dip]]){
    if(v&&num(v.pnl)){const r=br(host);row(r,label,dollars(v.pnl),color(v.pnl));const valid=Number.isInteger(v.wins)&&Number.isInteger(v.settled)&&v.settled>0&&v.wins>=0&&v.wins<=v.settled;row(r,valid?pc(v.wins/v.settled)+' wins · '+v.wins+'/'+v.settled+' settled':'No settled win rate','Separate paper ledger','','detail');}
   }
   try{
    const saved=JSON.parse(localStorage.getItem('kalshi-edge.practice.v1')||'null');
    if(Array.isArray(saved?.bets)){
     const settled=saved.bets.filter(b=>['won','lost'].includes(b.status)&&num(b.profit));
     row(host,'Local practice · '+settled.length+' closed',dollars(settled.reduce((v,b)=>v+b.profit,0)));
    }
   }catch{}
   sub(host,'The older studies and local practice keep their own balances. Synthetic outcomes never influence live prices.');
  }else{
   if(ok)marketInfo(host,d);
   else sub(host,'Live market details are paused until fresh readings arrive. Previous paper results remain available in Performance.');
  }
 }
 function marketInfo(host,d){
  const g=d.guide,t=d.last_tick;
  const head=el('div','','market-explain');head.append(el('h3','Market snapshot'),el('p','What has already changed. Not a forecast or a trading recommendation.','info-note'));host.append(head);
  const section=(title,description)=>{const card=el('section','','info-card');card.append(el('h3',title),el('p',description,'info-note'));host.append(card);return card};
  const b=g.bars;
  if(b){
   const context=section('Completed BTC candles',b.source+' · Last closed bars only. Live quotes and official settlement are separate.');
   row(context,'15m EMA 20 / 50',cash(b.ema20)+' / '+cash(b.ema50));
   row(context,'30m range',cash(b.m30.high-b.m30.low));
   row(context,'1h change',dollars(b.h1.close-b.h1.open));
   for(const [k,label] of [['m15','15 min'],['m30','30 min'],['h1','1 hour']]){
    const bar=b[k],r=br(context);
    row(r,label+' · closed '+et(bar.end)+' ET',dollars(bar.close-bar.open),color(bar.close-bar.open));
    row(r,'Open / close',cash(bar.open)+' / '+cash(bar.close),'','detail');
    row(r,'Low / high',cash(bar.low)+' / '+cash(bar.high),'','detail');
   }
  }else sub(host,'Waiting for complete higher-timeframe candles. New entries paused.');
  const move=section('Bitcoin price movement','Changes in the estimated BTC price, not dollars won or lost by a bot.');
  for(const [label,value] of [['Past 12 seconds',g.change],['Past 30 seconds',g.swing]]){
   const m=Live.describeMove(value);row(move,label,m.text,m.tone);
  }
  const contract=section('UP contract price','Change in the midpoint between the sampled buy and sell prices, measured in cents per contract. It is not an executed price.');
  const m=Live.describeMove(g.flow,'contract');row(contract,'Past 12 seconds',m.text,m.tone);
  const feed=section('Where the BTC estimate comes from','Edge uses the median of multiple Bitcoin exchanges. Kalshi uses a different official index and final-minute average for settlement.');
  const prices=Object.entries(t.feeds||{}).filter(([,p])=>num(p)&&p>0);
  row(feed,'Fresh spot sources',String(prices.length));
  row(feed,'Current sampled bid/ask gap',num(t.spread)?cents(t.spread):'Unavailable');
  feed.append(el('p','A spread is the difference between the sampled buy and sell prices.','info-note'));
  // Keep advanced diagnostic panels open across automatic market polling.
  const advanced=(key,title,description)=>{
   const panel=el('details','','info-advanced');panel.open=state.marketDetails.has(key);
   panel.addEventListener('toggle',()=>{if(panel.open)state.marketDetails.add(key);else state.marketDetails.delete(key)});
   const body=el('div','','info-advanced-body');panel.append(el('summary',title),body);body.append(el('p',description,'info-note'));host.append(panel);return body;
  };
  const models=advanced('models','Experimental model estimates','These numbers estimate whether the contract will finish UP. They are not measured win rates. The three models use the same market inputs, so agreement is not independent confirmation. Even a displayed 100% is not certainty.');
  row(models,'Main model · UP estimate',pc(g.reference));row(models,'Practice blend · UP estimate',pc(g.practice));row(models,'Earlier model · UP estimate',pc(g.prior));
  const math=advanced('resale','Paper resale-cost math','A hypothetical one-contract paper entry has fees and modeled slippage. These values are calculated resale thresholds, not current bids, expected profits or suggested trades.');
  row(math,'UP modeled resale threshold',num(t.yes_exit)?cents(t.yes_exit):'No threshold found');row(math,'DOWN modeled resale threshold',num(t.no_exit)?cents(t.no_exit):'No threshold found');
  math.append(el('p','No threshold found means the model found no qualifying resale price, or the order book is unavailable. Reaching a threshold would not guarantee a fill.','info-note'));
  const context=advanced('context','Other bot context','Separate, slower paper experiments for background only. They do not steer the quick-exit teams.');
  const h=d.context?.hourly,lab=d.context?.lab;
  row(context,'Hourly paper trend',h?.state==='fresh'?({BUY:'Rising',SELL:'Falling',HOLD:'Neutral'}[h.signal]||'Waiting'):'Waiting');
  row(context,'Separate paper lab',lab?.latest?.[0]?.side||(lab?.state==='online'?'No matching record':'Unavailable'));
  const sources=advanced('sources','Individual exchange readings','Each value is a sampled exchange price in USD. They can differ from one another and from Kalshi’s settlement index.');
  for(const [name,p] of prices)row(sources,name,cash(p));
 }
 function favoriteDropdown(key,label){
  const detail=el('details','','favorite-dropdown');
  detail.open=state.favoriteDetails.has(key);
  detail.addEventListener('toggle',()=>{if(detail.open)state.favoriteDetails.add(key);else state.favoriteDetails.delete(key);});
  detail.append(el('summary',label));return detail;
 }
 function roundClock(asset,round,now){
  return el('b',Live.roundCountdown(round,now)+' left','round-countdown round-clock-'+asset);
 }
 function syncRoundClocks(live,now){
  if(typeof document==='undefined'||!document.querySelectorAll)return;
  for(const asset of ['BTC','ETH','SOL']){
   const label=Live.roundCountdown(live[asset],now)+' left';
   for(const node of document.querySelectorAll('.round-clock-'+asset)){
    if(node.textContent!==label)node.textContent=label;
   }
  }
 }
 function cardSpot(asset,round){
  const value=round?.fresh&&num(round.spot)&&round.spot>0?cash(round.spot,asset==='BTC'?2:5):'—';
  return el('b',asset+' spot '+value,'split-card-spot');
 }
 function renderPaperGroups(host,groups,live,full,d,now){
  for(const group of groups){
   const section=el('section','','split-group');
   const round=live[group.asset],places=group.asset==='BTC'?2:5;
   const head=el('div','','split-round-head');
   head.append(el('h2',group.name+' · '+group.asset,'split-group-head'));
   const clock=el('div','','round-clock-wrap');
   clock.append(roundClock(group.asset,round,now));
   if(round.fresh)clock.append(el('small','Ends '+et(round.end)+' ET','split-foot'));
   head.append(clock);
   section.append(head);
   if(round.fresh)section.append(el('small','Spot '+cash(round.spot,places)+' · Round line '+cash(round.target,places),'split-foot'));
   const levels=el('div','','split-levels');
   const p=round.preview;
   if(round.fresh&&num(p?.up)&&num(p?.down)){
    for(const side of ['up','down']){
     const level=p[side],strict=p[side+'_strict'],met=p[side+'_met'];
     const comparison=side==='up'?(strict?'>':'≥'):(strict?'<':'≤');
     const distance=Math.max(0,side==='up'?level-round.spot:round.spot-level);
     const item=el('div','','split-level '+side);
     item.append(el('b',side.toUpperCase()+' '+comparison+' '+cash(level,places)),
        el('small',met?'Price condition met':distance===0?'Awaiting crossing':cash(distance,places)+' away','split-foot'));
     levels.append(item);
    }
   }else levels.append(el('small',round.fresh?(p?.reason||'Awaiting verified opening range'):'Live data paused · prior totals retained','split-foot'));
   section.append(levels);
   const pair=el('div','','split-pair'+(group.lanes.length===1?' single-favorite':''));
   for(const l of group.lanes) {
    const i=l.index;
    const card=el('article','','split-card'),s=l.score;
    card.append(el('strong',l.label+' Breakout','split-card-title'),cardSpot(group.asset,round));
    if(s&&s.closed){
     const stats=el('div','','split-stats');
     stats.append(el('b',pc(s.rate)+' wins'),el('b',Live.compactMoney(s.pnl,true),num(s.pnl)?color(s.pnl):''));
     card.append(stats);
     const counts=s.losses===null?s.closed+' closed · '+s.wins+'W':s.closed+' closed · '+s.wins+'W '+s.losses+'L'+(s.flat?' '+s.flat+'E':'');
     card.append(el('small',counts,'split-foot'));
    }else card.append(el('small',s?'No closed trades':'Waiting for results','split-foot'));
    const current=round.lanes[i],q=current.trade;
    const decision=el('div','','split-decision'+(q?' split-recorded':''));
    if(q){
     decision.append(el('b','PAPER '+q.side+' · '+(q.closed?Live.paperOutcome(q.pnl):'OPEN'),dir(q.side)),
      el('small','Fill '+cents(q.price)+' · '+et(q.entered,true)+' ET','split-foot'));
     if(num(q.paid))decision.append(el('small','Paper cost '+Live.paperDollars(q.paid)+' incl. fee','split-foot'));
     if(q.closed&&num(q.pnl))decision.append(el('small','Final paper net '+Live.paperDollars(q.pnl,true),'split-foot '+color(q.pnl)));
    }else decision.append(el('b',round.fresh?'No current paper entry':'Paper status unavailable'),el('small',current.status,'split-foot'));
    card.append(decision);
    if(full){
     const detail=favoriteDropdown('details-'+group.asset+l.label,'More paper details');
     if(s&&s.closed&&num(s.pnl))detail.append(el('small','Average net '+Live.paperDollars(s.pnl/s.closed,true)+' per closed paper trade','split-foot'));
     detail.append(el('small',l.label==='Early'?'Paper entry window: minutes 5–10':'Paper checkpoint: minute 10 through 10:30','split-foot'));
     detail.append(el('small','Paper model holds through official settlement; price condition alone is not an entry.','split-foot'));
     const history=Live.favoriteRecent(d,group.asset,l.label,now);
     if(history.length){detail.append(el('b','Recent closed paper trades','split-foot'));for(const q of history)detail.append(el('small',q.side+' · '+cents(q.price)+' · '+Live.paperDollars(q.pnl,true)+' · '+et(q.exited)+' ET',color(q.pnl)+' split-foot'));}
     else detail.append(el('small','No recent closed receipts in this snapshot. Full coin details remain available.','split-foot'));
     const btn=el('button','Full '+group.name+' paper history','favorite-detail-button');btn.type='button';
     btn.onclick=()=>{state.asset=group.asset;state.key='';render();};detail.append(btn);
     card.append(detail);
    }
    pair.append(card);
   }
   section.append(pair);host.append(section);
  }
 }
 function renderSolStudy(host,d,now,full,live){
  const section=el('section','','split-group');
  const head=el('div','','split-round-head');
  head.append(el('h2','Solana · SOL','split-group-head'),roundClock('SOL',live?.SOL,now));section.append(head);
  const card=el('article','','split-card sol-research-card');
  const s=Live.solStudy(d,now),feed=Live.solLive(d,now,live?.SOL);
  card.append(el('strong','Solana minute study · live','split-card-title'),
   el('small','Observer + virtual checkpoint experiment · no real orders','split-foot'));
  const prices=el('div','','sol-live-prices');
  for(const [label,value] of [['Current SOL spot estimate',feed?.spot],['Market line',feed?.target]]){
   const box=el('div','','sol-live-price');
   box.append(el('small',label,'split-foot'),el('b',num(value)?cash(value,5):'—'));
   prices.append(box);
  }
  card.append(prices,el('small',feed?feed.feeds+' fresh price sources · '+et(feed.at,true)+' ET':'Live market data paused','split-foot'));
  const status=el('div','','split-decision');
  status.append(el('b',s?.online?'OBSERVING':'Checking observer'),
   el('small',s?.online?'Recording fixed minute observations':'Waiting for a verified worker heartbeat','split-foot'));
  card.append(status);
  const coverage=feed?.coverage;
  const progress=el('div','','split-decision');
  progress.append(el('b',coverage?'Round samples '+coverage.captured+' / 15':'Round capture awaiting fresh data'));
  if(coverage){
   const tiles=el('div','','sol-minute-grid');
   coverage.slots.forEach((slot,i)=>tiles.append(el('small',String(i),'sol-minute '+slot)));
   progress.append(tiles,el('small','0 = opening · green = recorded · gray = missed/pending','split-foot'));
   progress.append(el('small',num(coverage.lastAt)?'Latest sample '+et(coverage.lastAt,true)+' ET':'No sample captured yet in this round','split-foot'));
  }
  card.append(progress);
  const practice=el('div','','split-decision');
  practice.append(el('b','Virtual checkpoint entries'));
  if(coverage?.entries){
   for(const m of [5,10]){
    const entry=coverage.entries.find(e=>e.minute===m);
    practice.append(el('small','Minute '+m+' · '+(entry?'PAPER ENTRY RECORDED · '+et(entry.entered,true)+' ET':coverage.minute>=m&&coverage.slots[m]!=='pending'?'No entry recorded':'Waiting for checkpoint'),'split-foot'));
   }
  }else practice.append(el('small','Waiting for verified experiment status','split-foot'));
  practice.append(el('small',s?.paper?s.paper.entries+' total virtual entries · not trade signals':'Virtual entry totals loading','split-foot'));
  if(s?.paper)for(const a of s.paper.results){
   practice.append(el('small','Minute '+a.minute+' · '+a.closed+' evaluated'+(a.closed?' · '+pc(a.wins/a.closed)+' won · '+Live.paperDollars(a.net,true):' · no win rate yet'),'split-foot'));
  }
  card.append(practice);
  const stats=el('div','','split-stats');
  stats.append(el('b',s?.samples!==null&&s?.samples!==undefined?s.samples+' samples':'— samples'),
   el('b',s?s.rounds+' settled':'— settled'));
  card.append(stats,el('small','Official results are released 24 hours after settlement.','split-foot'));
  const p=s?.paired;
  card.append(el('small',p?.rounds?'Minute 5 / 10 historical match: '+pc(p.five/p.rounds)+' / '+pc(p.ten/p.rounds)+' · '+p.rounds+' paired rounds':'Minute 5 / 10: collecting research','split-foot'));
  const panel=favoriteDropdown(full?'sol-study-full':'sol-study-split','Detailed minute research');
  const note=text=>panel.append(el('small',text,'split-foot'));
  const stat=(label,value)=>{const line=el('div','','split-round-head');line.append(el('small',label,'split-foot'),el('b',value));panel.append(line);};
  note('Fixed minute observations including rounds without paper entries. Virtual checkpoint fills use sampled quotes and modeled fees; aggregate results are delayed 24 hours.');
  if(s?.validation&&s.paired.rounds){
   const v=s.validation,n=s.paired.rounds;
   panel.append(el('b','Matched opening-window checks','split-card-title'));
   stat('Both minutes matched settlement',v.both+' / '+n);
   stat('Minute 5 matched; minute 10 did not',v.five_only+' / '+n);
   stat('Minute 10 matched; minute 5 did not',v.ten_only+' / '+n);
   stat('Neither minute matched settlement',v.neither+' / '+n);
   stat('Changed sides between checkpoints',String(v.five_only+v.ten_only));
   stat('Most common settled outcome',pc(v.majority/n));
   note('A descriptive baseline for outcome imbalance, not a forecast.');
   stat('Paired opening-movement matches, 5 / 10',v.movement_rounds?pc(v.movement_five/v.movement_rounds)+' / '+pc(v.movement_ten/v.movement_rounds):'No matched data');
   note(v.movement_rounds+' rounds with non-flat movement and a valid opening sample.');
   panel.append(el('b','Daily checks (UTC)','split-card-title'));
   if(!v.days.length)note('Waiting for at least 10 paired observations on a day.');
   for(const x of v.days){
    const day=new Date(x.day*86400000).toISOString().slice(0,10);
    stat(day+' · '+x.rounds+' rounds',pc(x.five_matches/x.rounds)+' / '+pc(x.ten_matches/x.rounds));
   }
   note('Daily percentages compare minute 5 and 10. Aggregates are descriptive and do not measure returns.');
  }
  if(!s||!s.rounds)note('Waiting for eligible settled results.');
  else{
   for(const x of s.minutes){
    const line=x.lineN?pc(x.lineMatches/x.lineN)+' ('+x.lineN+')':'No data';
    const move=x.moved?pc(x.movementMatches/x.moved)+' ('+x.moved+')':'No data';
    stat('Minute '+x.minute+' · above/below target match',line);
    stat('Movement since opening match',move);
   }
   note('Counts in parentheses are actual observations. Missing/flat samples excluded from corresponding comparisons. Repeated minutes in the same round are not independent; accuracy alone does not establish profitability.');
  }
  card.append(panel);
  const scalper=el('article','','split-card sol-receipts-card');
  const scalpHead=el('div','','split-round-head');
  scalpHead.append(el('strong','SOL Scalper · paper experiment','split-card-title'),roundClock('SOL',live?.SOL,now));scalper.append(scalpHead,cardSpot('SOL',live?.SOL));
  scalper.append(el('small','Paper simulations · 1-minute control and variable exit test','split-foot'));
  const sc=s?.scalp;
  const totals=el('div','','split-stats');
  totals.append(el('b',sc?sc.entries+' control entries':'— control entries'),el('b',sc?sc.exits+' control exits':'— control exits'));
  const ad=s?.adaptive;
  if(ad)totals.append(el('small',ad.entries+' adaptive entries · '+ad.exits+' adaptive exits','split-foot'));
  scalper.append(totals);
  const progressScalp=el('div','','split-decision');
  const current=[...(coverage?.scalp||[]).map(x=>({...x,label:'1-minute control'})),...(coverage?.adaptive||[]).map(x=>({...x,label:'Adaptive exit'}))];
  const open=current.filter(x=>x.exited===null&&!x.missing);
  progressScalp.append(el('b','Active paper trades'+(coverage?.scalp?' · '+open.length:'')));
  if(!coverage?.scalp)progressScalp.append(el('small','Waiting for fresh scalper status','split-foot'));
  else{
   if(!open.length)progressScalp.append(el('small','No active paper position','split-foot'));
   for(const x of open){
    progressScalp.append(el('b','PAPER '+(x.receipt?x.receipt.side+' · ':'')+'OPEN · '+x.label,x.receipt?dir(x.receipt.side):''),
     el('small','1 virtual contract · recorded '+et(x.entered,true)+' ET','split-foot'));
    if(x.receipt)progressScalp.append(el('small','Bought '+cents(x.receipt.fill)+' · paper cost '+Live.paperDollars(x.receipt.cost),'split-foot'));
   }
   for(const x of current.filter(x=>x.missing))progressScalp.append(el('small',x.label+' · missed exit quote, unscored','split-foot'));
  }
  scalper.append(progressScalp,el('small',sc?.closed?sc.closed+' control evaluated · '+pc(sc.wins/sc.closed)+' wins · '+Live.paperDollars(sc.net,true)+' net':'24-hour aggregate research totals pending','split-foot'));
  if(ad)scalper.append(el('small',ad.paired?'Matched '+ad.paired+' trades · fixed '+Live.paperDollars(ad.fixedNet,true)+' / adaptive '+Live.paperDollars(ad.adaptiveNet,true)+' net':'Variable exit comparison collecting paired results','split-foot'));
  scalper.append(el('small','Both arms simulate the same entry; these are separate tests, not two independent bets.','split-foot'));
  section.append(scalper);
  const scalpReceipts=el('article','','split-card sol-receipts-card');
  scalpReceipts.append(el('strong','SOL Scalper · trade history','split-card-title'));
  const hist=Live.scalpHistory(d,now,feed);
  if(!hist.length)scalpReceipts.append(el('small','No completed virtual scalp yet','split-foot'));
  for(const q of hist){
   const line=el('div','','split-decision');
   const title=el('div','','split-round-head');
   title.append(el('b',q.evaluated?'PAPER '+Live.paperOutcome(q.evaluated.net)+' · '+q.evaluated.side:'PAPER CLOSED'+(q.receipt?' · '+q.receipt.side:'')),el('b',q.evaluated?Live.paperDollars(q.evaluated.net,true):'Result pending',q.evaluated?color(q.evaluated.net):'split-foot'));
   const day=new Date(q.exited*1000).toLocaleDateString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'});
   line.append(title,el('small',q.variant+' · '+day+' · Entry '+et(q.entered,true)+' → Exit '+et(q.exited,true)+' ET','split-foot'));
   const fill=q.evaluated||q.receipt;
   if(fill)line.append(el('small','Bought '+cents(fill.fill)+' · Sold '+cents(fill.exitFill)+' · Cost '+Live.paperDollars(fill.cost),'split-foot'));
   if(q.evaluated){
    const per=Live.paperDollarLabel(q.evaluated);
    if(per!==null)line.append(el('small','Per $1 paper cost: '+per,'split-foot '+color(q.evaluated.net)));
   }else line.append(el('small','Recorded exit; result pending official settlement.','split-foot'));
   scalpReceipts.append(line);
  }
  scalpReceipts.append(el('small','Virtual fills with modeled fees/slippage. Per $1 is a normalized historical return, not an actual $1 trade. Fixed and adaptive tests share entries. Evaluated results after settlement; research totals after 24 hours.','split-foot'));
  section.append(scalpReceipts);
  const research=favoriteDropdown(full?'sol-observer-full':'sol-observer-split','SOL minute research · expand');
  research.append(card);section.append(research);
  const receipts=el('article','','split-card sol-receipts-card');
  receipts.append(el('strong','Recent SOL paper trades','split-card-title'),
   el('small','Closed entries from Early and Late Breakout, not the minute observer.','split-foot'));
  const recent=Live.solRecent(d,now);
  if(!recent.length)receipts.append(el('small','No verified closed SOL paper receipts in this snapshot.','split-foot'));
  for(const q of recent){
   const line=el('div','','split-decision');
   const title=el('div','','split-round-head');
   title.append(el('b',q.label+' · '+q.side+' · '+Live.paperOutcome(q.pnl)),el('b',Live.paperDollars(q.pnl,true),color(q.pnl)));
   const date=new Date(q.exited*1000).toLocaleDateString('en-US',{timeZone:'America/New_York',month:'short',day:'numeric'});
   line.append(title,el('small','Paper fill '+cents(q.price)+' · '+et(q.entered,true)+' ET','split-foot'),
    el('small','Settled '+date+' · '+et(q.exited,true)+' ET','split-foot'));
   receipts.append(line);
  }
  const breakoutHistory=favoriteDropdown(full?'sol-breakout-history-full':'sol-breakout-history-split','SOL breakout history · expand');
  breakoutHistory.append(receipts);section.append(breakoutHistory);host.append(section);
 }
 function renderFavoriteGroups(host,d,now,err,full=false){
  const live=Live.splitRounds(d,now,err);
  renderPaperGroups(host,Live.favoriteGroups(d,true),live,full,d,now);
  renderSolStudy(host,d,now,full,live);
  const other=favoriteDropdown(full?'other-full':'other-split','Other paper traders · expand');
  renderPaperGroups(other,Live.favoriteGroups(d,false),live,full,d,now);
  const scored=d?.mode==='paper'?(d.styles||d.period):null;
  for(const k of ['trend','reversal']){
   const q=Live.laneScore(scored?.lanes?.[k]);
   const line=el('div','','split-round-head');line.append(el('b',names[k]),el('small',q.closed?pc(q.rate)+' · '+Live.compactMoney(q.pnl,true)+' · '+q.closed+' closed':'Waiting for results',num(q.pnl)?color(q.pnl):''));
   other.append(line);
  }
  other.append(el('small','All paper research and history remain in their original tabs.','split-foot'));
  host.append(other);
 }
 function splitDashboard(d,now,ok,err){
  const m=Live.splitResults(d),archive=Live.archivedResults(d,now),live=Live.splitRounds(d,now,err),host=$('splitBoard');
  const status=Live.resultsStatus(d,now,state.checked,err);
  document.body.dataset.active=status.label==='Results'?'yes':'no';
  put('assetName','Favorites');
  put('feed',status.label);
  put('splitHealth',status.detail+(num(state.checked)?' · '+et(state.checked)+' ET':''));
  syncRoundClocks(live,now);
  const key=JSON.stringify(['split',m,archive,live,Live.solStudy(d,now),Live.solRecent(d,now),Live.solLive(d,now,live.SOL),Live.scalpHistory(d,now,Live.solLive(d,now,live.SOL))]);
  if(state.key===key)return;
  state.key=key;
  host.replaceChildren();
  renderFavoriteGroups(host,d,now,err);
   const history=$('archiveBoard');history.replaceChildren();
  for(const group of archive){
   const section=el('section','','split-group');
   section.append(el('h2',group.name+(group.name!==group.asset?' · '+group.asset:''),'split-group-head'));
   const pair=el('div','','split-pair');
   for(const l of group.lanes){
    const card=el('article','','split-card'),s=l.score;
    card.append(el('strong',l.label+' Breakout','split-card-title'));
    if(s&&s.closed){
     const stats=el('div','','split-stats');
     stats.append(el('b',pc(s.rate)+' wins'),el('b',Live.compactMoney(s.pnl,true),color(s.pnl)));
     card.append(stats,el('small',s.closed+' closed / '+l.markets+' archived markets','split-foot'),el('small',l.status,'split-foot'));
    }else card.append(el('small',l.status+(s&&l.markets?' · '+l.markets+' markets':''),'split-foot'));
    pair.append(card);
   }
   section.append(pair);history.append(section);
  }
 }
 function toggleSplit(){
  state.split=!state.split;
  if(state.split)state.activeTab='trading';
  const url=new URL(location.href);
  if(state.split)url.searchParams.set('view','split');else url.searchParams.delete('view');
  history.replaceState(null,'',url);
  for(const [id,view] of Object.entries(nav))press(id,view===state.activeTab);
  pause('Refreshing');poll();window.scrollTo(0,0);
 }
 function render(){
  if(document.hidden)return;
  const {d,advanced,err}=state,now=timestamp();
  const v=Live.display(d,now,advanced,err);
  let ok=!!v.ok;
  document.body.classList.toggle('split-view',state.split);
  $('splitPanel').hidden=!state.split;
  $('board').hidden=state.split;
  $('compact').setAttribute('aria-pressed',String(state.split));
  $('compact').setAttribute('aria-label',state.split?'Exit split-screen view':'Open split-screen view');
  $('compact').title=state.split?'Full dashboard':'Split-screen view';
  put('compactLabel',state.split?'Full':'Split');
  if(state.split){splitDashboard(d,now,ok,err);return;}
  document.body.dataset.active=ok?'yes':'no';
  document.body.dataset.view=state.activeTab;
  $('featuredRecent').hidden=state.activeTab!=='trading'||state.asset==='FAV';
  $('liveMarket').hidden=state.activeTab!=='trading'||!['BTC','FAV'].includes(state.asset);
  $('strictArchive').hidden=$('notes').hidden=state.activeTab!=='research';
  const t=d?.last_tick,g=d?.guide;
  const secs=ok?Math.ceil(v.left):0;
  put('feed',ok?'Live · '+Math.max(0,Math.floor(now-t.at))+'s':err?'Paused':'Checking');
  put('clock',ok?pad(Math.floor(secs/60))+':'+pad(secs%60):'—:—',ok&&secs<=60?'down':'');
  for(const id of ['featuredClock','lateFeaturedClock'])if($(id))put(id,ok?pad(Math.floor(secs/60))+':'+pad(secs%60):'—:—',ok&&secs<=60?'down':'');
  const alt=d?.crypto_breakout?.[state.asset],altOk=!err&&num(alt?.at)&&now-alt.at>=-2&&now-alt.at<=8&&num(alt.end)&&now<alt.end;
  const altSecs=altOk?Math.ceil(alt.end-now):0;
  const selected=state.activeTab==='trading'?state.asset:'BTC';
  put('assetName',({FAV:'Favorites',BTC:'Bitcoin',ETH:'Ethereum',SOL:'Solana'})[selected]);
  if(['ETH','SOL'].includes(selected))put('feed',altOk?'Live · '+Math.max(0,Math.floor(now-alt.at))+'s':err?'Paused':'Checking');
  if(selected==='FAV'){const n=Object.values(Live.splitRounds(d,now,err)).filter(r=>r.fresh).length;put('feed',n?n+'/3 feeds':err?'Paused':'Checking');document.body.dataset.active=n?'yes':'no';}
  for(const id of ['altearlyClock','altlateClock'])if($(id))put(id,altOk?pad(Math.floor(altSecs/60))+':'+pad(altSecs%60):'—:—');
  const progress=Live.activeProgress(d,ok);
  put('read',ok?'Paper engine online':'Waiting for data','');
  put('why',progress===null?'Waiting for verified active-study records.':progress+' active-study simulations recorded this window. Older strict trials are separate.');
  if(ok&&state.market!==t.market){state.market=t.market;state.selected=null;unpin()};
  const favoriteRounds=state.asset==='FAV'&&state.activeTab==='trading'?Live.splitRounds(d,now,err):null;
  if(favoriteRounds)syncRoundClocks(favoriteRounds,now);
  const favoriteKey=favoriteRounds?JSON.stringify([favoriteRounds,Live.splitResults(d),Live.solStudy(d,now),Live.solRecent(d,now),Live.solLive(d,now,favoriteRounds.SOL),Live.scalpHistory(d,now,Live.solLive(d,now,favoriteRounds.SOL))]):'';
  const key=[favoriteKey,ok,t?.at,d?.updated,state.chart,state.tab,state.activeTab,state.activeFilter,state.historyType,state.activeLimit,state.filter,state.selected,state.asset,alt?.at,altOk,v.reason].join('/');
  if(key===state.key)return;
  state.key=key;
  $('quick').hidden=true;
  const scored=Live.scores(d,state.lifetime);
  activeRounds(d,ok);if(state.activeTab==='research')paper(scored,ok);
  if(!ok){
   pointer=[];unpin();
   if(state.activeTab==='trading'&&state.chart!=='tv'&&state.lastChart){
    chart(state.lastChart);
    put('legend','Last recorded chart · feed paused');
   }else{$('chart').replaceChildren();$('empty').hidden=false;put('empty',err||'Waiting for fresh market data');}
   for(const id of ['btc','target','ya','na'])put(id,'—');
   for(const id of ['yb','nb'])put(id,'bid —');
   put('motion','Paper only');put('gap','Checking prices','');put('expiry','Target');put('change','');
   put('sources','Spot estimate');put('spread','No verified book');put('contract','Waiting for contract details');return;
  }
  put('btc',cash(t.btc));put('target',cash(t.target));put('expiry',short(t.closes)+' ET target');
  put('gap',cash(t.diff)+(t.diff>0?' above':t.diff<0?' below':' at')+' target',color(t.diff));
  put('change',num(g.swing)?'30s '+dollars(g.swing):'');
  put('motion','Paper only','');
  put('ya',cents(t.yes_ask));put('yb','bid '+cents(t.yes_bid));put('na',cents(t.no_ask));put('nb','bid '+cents(t.no_bid));
  put('spread',num(t.spread)?'Spread '+cents(t.spread):'Book unavailable');
  put('sources',Object.keys(t.feeds).length+' feeds · BTC proxy');
  put('contract',t.market+' · '+et(t.opened)+' to '+et(t.closes)+' ET');
  state.lastChart=d;
  if(state.activeTab==='trading'&&state.chart!=='tv')chart(d);
 }
 let request=null,timer;
 const prefKey='edge.paperAlerts.v1',queueKey='edge.completedResultsQueue.v2',enabledSince={};
 const resultDelay=900; // Allow any early close's 15-minute market to finish.
 let resultBaseline=new Map(),resultQueue=[],sending=new Set();
 const alertKeys=['BTCEarly','BTCLate','SOLEarly','SOLLate','ETHEarly','ETHLate','Details'];
 let alertRegistration=null,alertWanted=false,alertEpoch=0,alertSaved=true;
 const canAlert=()=>!!(alertRegistration&&Notification.permission==='granted');
 function alertState(message){
  press('paperAlerts',alertWanted);
  put('paperAlerts',alertWanted?'Results alerts on · turn off':'Enable results alerts');
  put('paperAlertStatus',message+(alertSaved?'':' · Could not save settings on this device.'));
 }
 function saveAlerts(){
  const choices=Object.fromEntries(alertKeys.map(k=>[k,$('alert'+k).checked]));
  try{
   localStorage.setItem(prefKey,JSON.stringify({enabled:alertWanted,choices}));
   alertSaved=true;
  }catch{alertSaved=false}
 }
 function persistResults(){
  try{localStorage.setItem(queueKey,JSON.stringify({baseline:[...resultBaseline],queue:resultQueue,enabledSince}));}catch{alertSaved=false;}
 }
 function restoreResults(){
  try{
   const p=JSON.parse(localStorage.getItem(queueKey)||'null');
   if(!p||!Array.isArray(p.baseline)||!Array.isArray(p.queue))return;
   const keys=alertKeys.filter(k=>k!=='Details');
   const validScore=s=>s&&Number.isInteger(s.closed)&&s.closed>=0&&Number.isInteger(s.wins)&&s.wins>=0&&s.wins<=s.closed&&Number.isFinite(s.pnl);
   resultBaseline=new Map(p.baseline.filter(x=>Array.isArray(x)&&keys.includes(x[0])&&validScore(x[1])));
   resultQueue=p.queue.filter(q=>q&&keys.includes(q.key)&&q.key===q.asset+q.strategy&&Number.isFinite(q.at)&&q.at<=timestamp()&&timestamp()-q.at<86400&&Number.isInteger(q.total)&&q.total>=q.closed&&validScore(q));
   for(const k of keys)if(Number.isFinite(p.enabledSince?.[k]))enabledSince[k]=p.enabledSince[k];
  }catch{alertSaved=false;}
 }
 function stopAlerts(message){
  ++alertEpoch;
  alertWanted=false;alertRegistration=null;resultBaseline.clear();resultQueue=[];
  $('paperAlerts').disabled=false;
  alertState(message);
 }
 async function startAlerts(manual){
  const epoch=++alertEpoch,button=$('paperAlerts');
  if(!window.isSecureContext||api||!('Notification' in window)||!('serviceWorker' in navigator)){
   stopAlerts('Open Edge directly over HTTPS to enable alerts.');return;
  }
  button.disabled=true;
  let timeout;
  try{
   const permission=manual&&Notification.permission!=='granted'
    ?await Notification.requestPermission():Notification.permission;
   if(epoch!==alertEpoch)return;
   if(permission!=='granted'){
    stopAlerts('Off · allow notifications on this device, then enable alerts.');return;
   }
   const ready=async()=>{
    await navigator.serviceWorker.register('/paper-alerts-sw.js');
    return navigator.serviceWorker.ready;
   };
   const reg=await Promise.race([ready(),new Promise((_,reject)=>{
    timeout=setTimeout(()=>reject(Error('Not ready')),10000);
   })]);
   if(epoch!==alertEpoch)return;
   if(manual)await reg.showNotification('Edge · results alerts enabled',{
    body:'Sound test. No orders placed.',tag:'edge-paper-test',silent:false,renotify:true
   });
   if(epoch!==alertEpoch)return;
   alertRegistration=reg;resultBaseline.clear();resultQueue=[];alertWanted=true;
   if(manual){saveAlerts();persistResults();}else restoreResults();
   alertState('On · completed paper results only · keep Edge open.');
   if(document.hidden&&!request)poll();
  }catch{
   if(epoch===alertEpoch)stopAlerts('Off · could not connect to notifications. Tap Enable to retry.');
  }finally{
   clearTimeout(timeout);
   if(epoch===alertEpoch)button.disabled=false;
  }
 }
 function restoreAlerts(){
  let prefs;
  try{prefs=JSON.parse(localStorage.getItem(prefKey)||'null')}catch{alertSaved=false;stopAlerts('Off');return}
  for(const k of alertKeys){
   const box=$('alert'+k),value=prefs?.choices?.[k];
   const checked=typeof value==='boolean'?value:box.defaultChecked;
   if(checked&&!box.checked&&prefs?.enabled!==true)enabledSince[k]=timestamp();
   box.checked=checked;
  }
  if(prefs?.enabled===true){
   if(!canAlert())return startAlerts(false);
  }else stopAlerts('Off · no phone notifications');
 }
 $('paperAlerts').onclick=()=>{
  if(!alertWanted)return startAlerts(true);
  stopAlerts('Off · no phone notifications');saveAlerts();persistResults();
  if(!alertSaved)alertState('Off');
 };
 for(const k of alertKeys)$('alert'+k).onchange=()=>{
  enabledSince[k]=timestamp();saveAlerts();
  resultQueue=resultQueue.filter(q=>q.key!==k);persistResults();
  if(!alertSaved)alertState(canAlert()?'On':'Off');
 };
 window.addEventListener('storage',event=>{
  if(event.key===prefKey||event.key===null)restoreAlerts();
 });
 restoreAlerts();
 // Independent non-trading device test; does not enable alerts or modify records.
 async function testNotification(button,status){
  button.disabled=true;
  let timeout;
  try{
   if(!window.isSecureContext||api||!('Notification' in window)||!('serviceWorker' in navigator)){
    status.textContent='Test unavailable here. Open Edge directly over HTTPS.';return;
   }
   const permission=Notification.permission==='granted'?'granted':await Notification.requestPermission();
   if(permission!=='granted'){status.textContent='Notifications blocked by this device. Check its notification permission.';return;}
   const ready=async()=>{await navigator.serviceWorker.register('/paper-alerts-sw.js');return navigator.serviceWorker.ready;};
   const reg=await Promise.race([ready(),new Promise((_,reject)=>{timeout=setTimeout(()=>reject(Error('Not ready')),10000);})]);
   await reg.showNotification('Edge · notification test',{body:'Device notification check. No trade or order.',tag:'edge-device-test',silent:false,renotify:true});
   status.textContent='Test sent at '+et(timestamp(),true)+' ET. Check whether your phone displayed it or sounded.';
  }catch{status.textContent='Test failed. Check notification permission and try again.';}
  finally{clearTimeout(timeout);button.disabled=false;}
 }
 if(typeof document.createElement==='function'){
  const panel=$('paperAlertPanel');
  const button=document.createElement('button');button.type='button';button.className='view-btn';
  button.textContent='Test notification';button.style.cssText='margin:4px 6px 4px 0;border:1px solid #4be3b3;color:#4be3b3;padding:10px 14px;border-radius:9px;font-weight:700';
  const status=document.createElement('p');status.className='sub';status.setAttribute('role','status');
  status.textContent='Notification diagnostics · v2 · test works independently of paper results alerts.';
  button.onclick=()=>testNotification(button,status);
  $('paperAlerts').insertAdjacentElement('afterend',button);
  panel.append(status);
 }
 function notifyResults(d,now){
  if(!canAlert()){
   if(alertWanted)stopAlerts('Off · check notification permission on this device.');
   return;
  }
  const epoch=alertEpoch;
  const before=JSON.stringify([Array.from(resultBaseline),resultQueue]);
  for(const a of Live.splitResults(d))for(const lane of a.lanes){
   const key=a.asset+lane.label,s=lane.score;
   if(!s||(s.closed>0&&!num(s.pnl))){resultBaseline.delete(key);continue;}
   const old=resultBaseline.get(key),next={closed:s.closed,wins:s.wins,pnl:s.pnl??0};
   resultBaseline.set(key,next);
   if(!old)continue;
   if(next.closed<old.closed||next.wins<old.wins||
      next.wins-old.wins>next.closed-old.closed){
    resultQueue=resultQueue.filter(q=>q.key!==key);continue;
   }
   if(next.closed===old.closed||!$('alert'+key).checked)continue;
   resultQueue.push({key,asset:a.asset,strategy:lane.label,closed:next.closed-old.closed,
    wins:next.wins-old.wins,pnl:next.pnl-old.pnl,total:next.closed,at:now});
  }
  resultQueue=resultQueue.filter(q=>$('alert'+q.key).checked&&q.at>=(enabledSince[q.key]||0)&&now-q.at<86400);
  if(before!==JSON.stringify([Array.from(resultBaseline),resultQueue]))persistResults();
  const due=resultQueue.filter(q=>now-q.at>=resultDelay&&now>=(q.retryAfter||0));
  for(const q of due){
   const token=q.key+'-'+q.total;if(sending.has(token))continue;sending.add(token);
   const title=q.asset+' '+q.strategy+' Breakout · paper results';
   const body=$('alertDetails').checked
    ?q.closed+' completed · '+q.wins+' won · '+Live.dollars(q.pnl)+' modeled net'
    :'New completed paper results. Open Edge to review.';
   alertRegistration.showNotification(title,{body,silent:false,tag:'edge-results-'+q.key+'-'+q.total,
    timestamp:now*1000,data:{kind:'settled-results'}})
    .then(()=>{if(epoch!==alertEpoch)return;resultQueue=resultQueue.filter(x=>x.key!==q.key||x.total!==q.total);persistResults();alertState('On · last results alert '+et(now,true)+' ET. Keep Edge open.');})
    .catch(()=>{if(epoch!==alertEpoch)return;q.retryAfter=timestamp()+60;persistResults();alertState('Notification delivery failed · will retry. Check device permissions.');})
    .finally(()=>sending.delete(token));
  }
 }
 function pause(reason){
  clearTimeout(timer);request?.abort();request=null;
  state.err=reason;state.advanced=false;state.previous=null;state.key='';render();
 }
 async function poll(){
  if(request||(document.hidden&&!canAlert()))return;
  clearTimeout(timer);
  const c=new AbortController();request=c;
  const start=performance.now(),timeout=setTimeout(()=>c.abort(),4400);
  try{
   const res=await fetch(api+'/guide.json',{cache:'no-store',credentials:'same-origin',referrerPolicy:'no-referrer',signal:c.signal});
   if(!res.ok)throw Error('Feed unavailable · retrying');
   const d=await res.json();
   if(c!==request)return;
   const now=timestamp();
   Live.validateResultsPacket(d,now);
   notifyResults(d,now);
   if(state.split){
    state.previous=null;state.advanced=false;
    state.d=d;state.checked=now;state.err='';
   }else{
    const t=Live.validate(d,state.previous,now),old=state.previous;
    state.advanced=!!(t&&old&&t.market===old.market&&t.at-old.at<=8&&(t.at>old.at||state.advanced));
    state.previous=t;state.d=d;state.checked=now;state.err='';
   }
  }catch(e){
   if(c!==request)return;
   state.err=navigator.onLine?(e.name==='Error'?e.message:'Connection lost · retrying'):'Offline · signals paused';
   state.previous=null;state.advanced=false;
  }finally{
   clearTimeout(timeout);
   if(request===c){
    request=null;
    if(!document.hidden||canAlert())timer=setTimeout(poll,Math.max(500,2500-(performance.now()-start)));
    render();
   }
  }
 }
 const nav={activeTrading:'trading',activePerformance:'performance',activeHistory:'history',activeResearch:'research'};
 for(const [id,view] of Object.entries(nav))$(id).onclick=()=>{
  state.activeTab=view;
  for(const [key,v] of Object.entries(nav))press(key,v===view);
  state.key='';render();window.scrollTo(0,0);
 };
 for(const id of ['current','lifetime'])$(id).onclick=()=>{
  state.lifetime=id==='lifetime';press('current',!state.lifetime);press('lifetime',state.lifetime);
  state.selected=null;state.filter='all';state.key='';$('content').scrollTop=0;render();
 };
 const modes=['tv','spot','odds'];
 function switchChart(name){
  state.chart=name;
  for(const id of modes)press(id,id===name);
  $('tvPanel').hidden=$('tvNote').hidden=name!=='tv';
  $('edgeChart').hidden=name==='tv';
  unpin();state.key='';render();
 }
 for(const name of modes)$(name).onclick=()=>switchChart(name);
 // Mount the widget just once. Price polls and tab changes preserve its controls.
 const fallback=setTimeout(()=>{
  if(window.customElements?.get('tv-advanced-chart'))return;
  put('tvWait','TradingView unavailable. Select BTC chart or UP odds.');
  if(state.chart==='tv')switchChart('spot');
 },12000);
 window.customElements?.whenDefined('tv-advanced-chart').then(()=>{
  clearTimeout(fallback);$('tvWait').hidden=true;
 });
 for(const tab of ['tape','compare','models'])$(tab).onclick=()=>{
  for(const id of ['tape','compare','models'])press(id,id===tab);
  state.tab=tab;$('content').scrollTop=0;state.key='';render();
 };
 $('compact').onclick=toggleSplit;
 document.addEventListener('visibilitychange',()=>{pause('Refreshing');if(!document.hidden||canAlert())poll()});
 window.addEventListener('offline',()=>pause('Offline · signals paused'));
 window.addEventListener('online',()=>{pause('Refreshing');poll()});
 window.addEventListener('pageshow',e=>{if(e.persisted){restoreAlerts();pause('Refreshing');poll()}});
 window.addEventListener('resize',fit);
 if(api&&location.protocol==='https:'){
  $('monitor').href='/monitor.html';$('practice').href='/monitor.html#lab';
  if(['#overview','#lab','#trades','#feed'].includes(location.hash)){
   location.replace('/monitor.html'+location.hash);return;
  }
 }
 setInterval(render,500);fit();poll();
})();
