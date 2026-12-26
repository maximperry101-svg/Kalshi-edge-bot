'use strict';
// The same read-only client runs on the Edge service and the private phone site.
const Live = (() => {
 const num=Number.isFinite;
 const pad=x=>String(x).padStart(2,'0');
 const lanes=['trend','reversal','consensus'];
 const names={trend:'Momentum',reversal:'Reversal',consensus:'Team'};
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
   reason='Team in '+cents(open.price)+' · Exit estimate '+net(open.mark);
  }else if(left>90&&read.votes?.consensus){
   if(lane.state==='Checking '+read.votes.consensus){
    title='CHECKING';reason='Testing '+read.votes.consensus+' on the next quote';
   }else if(lane.state!=='Watching')reason=lane.state;
  }else if(lane.state==='Cooldown')reason='Paper exit recorded · cooling down';
  else if(lane.state==='Window limit')reason='Team finished three trades this window';
  return {ok:true,title,side,reason,left};
 }
 return {validate,display,num,pad,lanes,names,cash,sign,dollars,cents,net,pc,dir,color};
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
 const state={d:null,previous:null,advanced:false,err:'',chart:'spot',tab:'tape',key:'',tight:null};
 let pointer=[],cursor=null;
 const press=(id,v)=>$(id).setAttribute('aria-pressed',String(v));
 function fit(){
  const tight=state.tight??matchMedia('(max-height: 540px)').matches;
  document.body.classList.toggle('tight',tight);
  press('compact',tight);
  if(tight)state.chart='spot';
  state.key='';render();
 }
 function chart(d){
  const t=d.last_tick,btc=state.chart==='spot',svg=$('chart'),w=svg.clientWidth,h=svg.clientHeight;
  press('spot',btc);press('odds',!btc);
  put('legend',btc?'Dashed line · target':'UP bid / ask midpoint');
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
  for(const trade of d.scalps.recent.filter(q=>q.market===t.market)){
   for(const event of ['entered','exited']){
    const at=trade[event];if(!num(at)||at<t.opened||at>t.at)continue;
    const p=pointer.reduce((a,b)=>Math.abs(b.at-at)<Math.abs(a.at-at)?b:a);
    if(Math.abs(p.at-at)>4)continue;
    const c=event==='exited'?'#f4f7ff':trade.side==='UP'?'#4be3b3':'#ff8296';
    out+='<circle cx="'+p.x+'" cy="'+p.y+'" r="3.8" fill="'+c+'" stroke="#0a121c" stroke-width="1.5"/>';
   }
  }
  const end=pointer.at(-1);
  if(end.at===t.at)out+='<circle cx="'+end.x+'" cy="'+end.y+'" r="8" fill="'+tint+'" opacity=".18"/><circle cx="'+end.x+'" cy="'+end.y+'" r="4" fill="'+tint+'"/>';
  svg.setAttribute('viewBox','0 0 '+w+' '+h);
  svg.innerHTML=out;
  if(cursor!==null)showPoint(cursor);
 }
 function showPoint(x){
  if(!pointer.length)return;
  const p=pointer.reduce((a,b)=>Math.abs(b.x-x)<Math.abs(a.x-x)?b:a);
  const tip=$('tip');tip.hidden=false;
  put('tip',et(p.at,true)+' · '+(state.chart==='spot'?cash(p.v):cents(p.v)));
  tip.style.left=Math.max(0,Math.min(p.x-tip.offsetWidth/2,$('chart').clientWidth-tip.offsetWidth))+'px';
 }
 const unpin=()=>{cursor=null;$('tip').hidden=true};
 $('plot').onpointerdown=$('plot').onpointermove=e=>{cursor=e.clientX-$('chart').getBoundingClientRect().left;showPoint(cursor)};
 $('plot').onpointerleave=$('plot').onpointercancel=$('plot').onpointerup=unpin;
 const row=(host,k,v,cls='',kind='row')=>{const r=el('div','',kind);r.append(el('span',k),el('b',v,cls));host.append(r)};
 const sub=(host,t)=>host.append(el('p',t,'sub'));
 const br=host=>{const b=el('div','','br');host.append(b);return b};
 function paper(d,ok){
  const pos=$('positions'),host=$('content');
  pos.replaceChildren();host.replaceChildren();
  const s=d?.scalps;
  if(!s){sub(pos,'Waiting for strategy records');return}
  if(!ok)sub(pos,'Signals paused · last reported results');
  for(const k of lanes){
   const a=s.lanes[k],o=a.open;
   const text=o?o.side+' @ '+cents(o.price):ok?a.state:'Paused';
   row(pos,names[k]+' · '+a.entries+'/3',text,o?dir(o.side):'');
   if(o)row(pos,ok&&num(o.mark)?'Net if closed now':'Waiting for a quote',ok?net(o.mark):'—',ok?color(o.mark):'','detail');
  }
  const scoreboard=br(pos);
  sub(scoreboard,'Overall paper performance · recorded history');
  for(const k of lanes){
   const a=s.lanes[k];
   const rate=a.closed>0?pc(a.wins/a.closed):'—';
   row(scoreboard,names[k]+' · '+rate+' wins',a.closed?dollars(a.pnl):'No exits',color(a.pnl));
   row(scoreboard,a.wins+' wins / '+a.closed+' closed','Net after fees','','detail');
  }
  if(state.tab==='tape'){
   if(!s.recent.length)sub(host,'The first confirmed paper entry will appear here. Each strategy runs separately.');
   for(const q of s.recent){
    const item=el('div','','entry'),a=el('div',''),b=el('div','');
    a.append(el('strong',names[q.lane]+' · '+q.side,dir(q.side)),el('small',et(q.entered,true)+' ET'));
    b.append(el('strong',q.pnl===null?q.reason:net(q.pnl),color(q.pnl)),el('small',cents(q.price)+(q.exit_price==null?' entry':' to '+cents(q.exit_price))));
    item.append(a,b);host.append(item);
   }
   sub(host,'Chart dots show simulated entries in green or red and exits in white. Net includes fees and 1¢ slippage per fill.');
  }else if(state.tab==='compare'){
   for(const k of lanes){
    const a=s.lanes[k],p=d.paired?.[k],r=br(host);
    row(r,names[k],a.closed?net(a.pnl):'No exits',color(a.pnl));
    row(r,a.wins+' wins / '+a.closed+' closed',cents(a.fees)+' fees','','detail');
    if(p){row(r,p.count+' matched · '+p.markets+' markets','Early '+net(p.scalp),'','detail');
     row(r,'Held '+net(p.hold),'Difference '+net(p.scalp-p.hold),color(p.scalp-p.hold),'detail')}
   }
   sub(host,'Separate totals since launch. Matched trades compare selling early with holding the same entry to the official result. Small samples can mislead.');
   for(const [label,v] of [['Main',d.comparison?.baseline],['Confirmation',d.comparison?.confirmed],['Opening',d.opening],['Prior main',d.archive?.main],['Prior dip',d.archive?.dip]]){
    if(v&&num(v.pnl))row(host,label+' · '+v.wins+'/'+v.settled,dollars(v.pnl),color(v.pnl));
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
   const g=d.guide,t=d.last_tick;
   if(ok){
    row(host,'12s spot move',dollars(g.change),color(g.change));
    row(host,'30s spot move',dollars(g.swing),color(g.swing));
    row(host,'12s UP midpoint',net(g.flow),color(g.flow));
    row(host,'UP profitable bid',cents(t.yes_exit));
    row(host,'DOWN profitable bid',cents(t.no_exit));
    sub(host,'Minimum whole-cent resale bids for a new one-contract paper entry with modeled fees and slippage.');
    const h=d.context?.hourly;
    row(host,'Hourly paper trend',h?.state==='fresh'?({BUY:'Rising',SELL:'Falling',HOLD:'Neutral'}[h.signal]):'Waiting');
    const lab=d.context?.lab;
    row(host,'Separate paper lab',lab?.latest?.[0]?.side||(lab?.state==='online'?'No match':'Unavailable'));
    sub(host,'Background context only. Slower feeds do not vote on a scalp.');
    row(host,'Main model · UP',pc(g.reference));
    row(host,'Practice blend · UP',pc(g.practice));
    row(host,'Earlier model · UP',pc(g.prior));
    sub(host,'These estimates predict the finish, not a quick resale. They use the same prices and count as one view.');
    for(const [name,p] of Object.entries(t.feeds))row(host,name,cash(p));
   }else sub(host,'Market readings are hidden until the feed is fresh.');
  }
 }
 function render(){
  const {d,advanced,err}=state,now=timestamp();
  const v=Live.display(d,now,advanced,err);
  let ok=!!v.ok;
  document.body.dataset.active=ok?'yes':'no';
  const t=d?.last_tick,g=d?.guide;
  const secs=ok?Math.ceil(v.left):0;
  put('feed',ok?'Live · '+Math.max(0,Math.floor(now-t.at))+'s':err?'Paused':'Checking');
  put('clock',ok?pad(Math.floor(secs/60))+':'+pad(secs%60):'—:—',ok&&secs<=60?'down':'');
  put('read',v.title||'WAIT',dir(v.side));put('why',v.reason);
  const key=[ok,t?.at,d?.updated,state.chart,state.tab,v.reason].join('/');
  if(key===state.key)return;
  state.key=key;
  const other=ok?['trend','reversal'].map(k=>{
   const p=d.scalps.lanes[k].open;
   if(!p||p.market!==t.market)return '';
   return names[k]+' '+p.side+' '+cents(p.price)+' · '+(p.exit_requested?'exiting':net(p.mark));
  }).filter(Boolean):[];
  $('quick').hidden=!other.length;
  put('quick',other.join('   /   '));
  paper(d,ok);
  if(!ok){
   pointer=[];unpin();$('chart').replaceChildren();$('empty').hidden=false;put('empty',err||'Waiting for fresh market data');
   for(const id of ['btc','target','ya','na'])put(id,'—');
   for(const id of ['yb','nb'])put(id,'bid —');
   put('motion','Paper only');put('gap','Checking prices','');put('expiry','Target');put('change','');
   put('sources','Spot estimate');put('spread','No verified book');put('contract','Waiting for contract details');return;
  }
  put('btc',cash(t.btc));put('target',cash(t.target));put('expiry',short(t.closes)+' ET target');
  put('gap',cash(t.diff)+(t.diff>0?' above':t.diff<0?' below':' at')+' target',color(t.diff));
  put('change',num(g.swing)?'30s '+dollars(g.swing):'');
  put('motion',g.lean?'Move '+g.lean+' · Paper':'Paper only',dir(g.lean));
  put('ya',cents(t.yes_ask));put('yb','bid '+cents(t.yes_bid));put('na',cents(t.no_ask));put('nb','bid '+cents(t.no_bid));
  put('spread',num(t.spread)?'Spread '+cents(t.spread):'Book unavailable');
  put('sources',Object.keys(t.feeds).length+' feeds · BTC proxy');
  put('contract',t.market+' · '+et(t.opened)+' to '+et(t.closes)+' ET');
  chart(d);
 }
 let request=null,timer;
 function pause(reason){
  clearTimeout(timer);request?.abort();request=null;
  state.err=reason;state.advanced=false;state.previous=null;state.key='';render();
 }
 async function poll(){
  if(request||document.hidden)return;
  clearTimeout(timer);
  const c=new AbortController();request=c;
  const start=performance.now(),timeout=setTimeout(()=>c.abort(),4400);
  try{
   const res=await fetch(api+'/guide.json',{cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer',signal:c.signal});
   if(!res.ok)throw Error('Feed unavailable · retrying');
   const d=await res.json();
   if(c!==request)return;
   const t=Live.validate(d,state.previous,timestamp()),old=state.previous;
   state.advanced=!!(t&&old&&t.market===old.market&&t.at-old.at<=8&&(t.at>old.at||state.advanced));
   state.previous=t;state.d=d;state.err='';
  }catch(e){
   if(c!==request)return;
   state.err=navigator.onLine?(e.name==='Error'?e.message:'Connection lost · retrying'):'Offline · signals paused';
   state.previous=null;state.advanced=false;
  }finally{
   clearTimeout(timeout);
   if(request===c){
    request=null;
    if(!document.hidden)timer=setTimeout(poll,Math.max(500,2500-(performance.now()-start)));
    render();
   }
  }
 }
 for(const name of ['spot','odds'])$(name).onclick=()=>{state.chart=name;unpin();render()};
 for(const tab of ['tape','compare','models'])$(tab).onclick=()=>{
  for(const id of ['tape','compare','models'])press(id,id===tab);
  state.tab=tab;$('content').scrollTop=0;render();
 };
 $('compact').onclick=()=>{state.tight=!document.body.classList.contains('tight');fit()};
 document.addEventListener('visibilitychange',()=>{pause('Refreshing');if(!document.hidden)poll()});
 window.addEventListener('offline',()=>pause('Offline · signals paused'));
 window.addEventListener('online',()=>{pause('Refreshing');poll()});
 window.addEventListener('pageshow',e=>{if(e.persisted){pause('Refreshing');poll()}});
 window.addEventListener('resize',fit);
 if(api&&location.protocol==='https:'){
  $('monitor').href='/monitor.html';$('practice').href='/monitor.html#lab';
  if(['#overview','#lab','#trades','#feed'].includes(location.hash)){
   location.replace('/monitor.html'+location.hash);return;
  }
 }
 setInterval(render,500);fit();poll();
})();
