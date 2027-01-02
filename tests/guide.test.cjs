const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs');
const Live=new Function(fs.readFileSync(__dirname+'/../guide.js','utf8')+';return Live;')();
function packet(){
 const at=1060;
 return {build:'16.0',mode:'paper',fresh:true,server_time:at+1,updated:at,
  last_tick:{market:'KXBTC15M-TEST',at,opened:1000,closes:1900,target:49100,btc:49110,
    feeds:{A:49110,B:49115,C:49109},yes_ask:.52,no_ask:.49,yes_bid:.51,no_bid:.48},
  history:[[at-3,49101,.51,.5],[at,49110,.52,.49]],guide:{reason:'Testing',votes:{consensus:null}},
  scalps:{lanes:{trend:{},reversal:{},consensus:{state:'Watching',open:null}},recent:[]}};
}
test('two distinct observations before a reading, age not refreshed by same packet',()=>{
 const d=packet(),t=Live.validate(d,null,1061);
 assert.ok(!Live.display(d,1061,false,'').ok);
 assert.ok(Live.display(d,1061,true,'').ok);
 assert.ok(!Live.display(d,1069,true,'').ok);
 assert.ok(!Live.display(d,1900,true,'').ok);
 assert.ok(!Live.display(d,1061,true,'Paused').ok);
 assert.throws(()=>Live.validate(d,{...t,at:1061},1061));
});
test('invalid, mixed, unbalanced and stale reports are hidden',()=>{
 for(const change of [d=>d.mode='live',d=>d.last_tick.btc=NaN,d=>d.last_tick.feeds={a:1},
     d=>d.history[0][0]=999,d=>d.last_tick.yes_bid=.60,d=>d.server_time=1040,d=>d.last_tick.market='X',
     d=>d.last_tick.at=1080,d=>d.last_tick.no_ask=.31,d=>d.history[1][1]=49112]){
   const d=packet();change(d);assert.throws(()=>Live.validate(d,null,1061));
 }
});
test('open and exiting are strictly same-contract states',()=>{
 const d=packet(),lane=d.scalps.lanes.consensus;
 lane.open={market:'KXBTC15M-OLD',side:'UP',price:.45,mark:-.09};
 const show=()=>Live.display(d,1061,true,'');
 assert.equal(show().title,'WAIT');
 lane.open.market=d.last_tick.market;
 assert.equal(show().title,'PAPER UP');
 lane.open.exit_requested=1060;
 assert.equal(show().title,'EXIT PENDING');
 d.last_tick.yes_ask=null;assert.equal(show().title,'WAIT');
});
test('stale or missing book, thin and first tick are never a confirmed signal',()=>{
 const d=packet();
 d.guide.votes.consensus='DOWN';d.scalps.lanes.consensus.state='Checking DOWN';
 assert.equal(Live.display(d,1060,true,'').title,'CHECKING');
 assert.ok(!Live.display(d,1060,false,'').ok);
 d.fresh=false;assert.ok(!Live.display(d,1060,true,'').ok);
 d.fresh=true;d.last_tick.yes_ask=null;d.last_tick.no_ask=null;
 assert.equal(Live.display(d,1061,true,'').title,'WAIT');
});
test('paper timeline excludes other markets, future readings, and unknown lanes',()=>{
 const d=packet(),t=d.last_tick;
 d.scalps.recent=[{id:1,lane:'trend',side:'UP',market:t.market,entered:1030},{id:2,lane:'reversal',side:'DOWN',market:t.market,entered:1050},
 {id:3,lane:'trend',side:'UP',market:'KXBTC15M-OLD',entered:1040},{id:4,lane:'trend',side:'UP',market:t.market,entered:1061},{id:5,lane:'fake',side:'UP',market:t.market,entered:1021}];
 assert.deepEqual(Live.currentTrades(d).map(q=>q.id),[1,2]);
});
test('all-time scores distinguish break-even, missing data, and realized versus open marks',()=>{
 assert.deepEqual(Live.laneScore({closed:4,wins:1,losses:2,flat:1,pnl:-.2,open:{mark:1}}),{closed:4,wins:1,losses:2,flat:1,nonwins:3,rate:.25,pnl:-.2});
 assert.equal(Live.laneScore({closed:0,wins:0,pnl:0}).rate,null);
 assert.equal(Live.laneScore({closed:3,wins:1,pnl:.1}).losses,null);
});
test('cumulative curves require the exact ledger endpoint and valid increasing counts',()=>{
 const lane={closed:3,wins:1,pnl:-.2};const p=[[0,0],[1,.2],[3,-.2]];
 assert.deepEqual(Live.curve(lane,p),p);
 for(const bad of [[[0,0],[3,1]],[[0,0],[2,.2],[2,-.1],[3,-.2]],[[0,0],[4,-.2]],[[1,0],[3,-.2]]])assert.deepEqual(Live.curve(lane,bad),[]);
});
test('market readings describe observed moves in the correct unit',()=>{
 assert.deepEqual(Live.describeMove(4.63),{text:'Rose $4.63',tone:'up'});
 assert.deepEqual(Live.describeMove(-10.32),{text:'Fell $10.32',tone:'down'});
 assert.deepEqual(Live.describeMove(.012,'contract'),{text:'Rose 1.2¢',tone:'up'});
 assert.deepEqual(Live.describeMove(-.015,'contract'),{text:'Fell 1.5¢',tone:'down'});
 assert.deepEqual(Live.describeMove(null),{text:'Not enough readings yet',tone:''});
 assert.equal(Live.describeMove(0).text,'Unchanged');
 assert.equal(Live.describeMove(.000001,'contract').text,'Unchanged');
});

test('window recap uses only completed same-market simulations and realized net',()=>{
 const d=packet(),t=d.last_tick,base={lane:'trend',side:'UP',market:t.market,entered:1020};
 d.scalps.recent=[{...base,id:1,exited:1040,pnl:.07},{...base,id:2,exited:1050,pnl:-.12},{...base,id:3,exited:1055,pnl:0},{...base,id:4,exited:null,pnl:null,mark:.8},{...base,id:5,exited:1070,pnl:.5},{...base,id:6,exited:1030,pnl:NaN},{...base,id:7,market:'KXBTC15M-OLD',exited:1040,pnl:1},{...base,id:8,exited:1010,pnl:-1}];
 const r=Live.windowResults(d,'trend');assert.deepEqual(r.completed.map(q=>q.id),[1,2,3]);assert.equal(r.wins,1);assert.equal(r.losses,1);assert.equal(r.flat,1);assert.ok(Math.abs(r.pnl+.05)<1e-10);
 assert.equal(Live.windowResults(d,'reversal').pnl,null);
});
test('current scores exclude old tickets and preserve live state and lifetime',()=>{
 const d=packet();
 d.scalps.lanes.trend={state:'Holding',open:{id:1},closed:4,wins:3,pnl:1};
 d.scalps.recent=[{id:6},{id:5}];
 assert.equal(Live.scores(d),null);
 d.period={started:1000,after_id:5,lanes:{trend:{closed:0,wins:0,pnl:0},reversal:{},consensus:{}},equity:{trend:[[0,0]]},paired:{}};
 const s=Live.scores(d);
 assert.equal(s.scalps.lanes.trend.closed,0);
 assert.equal(s.scalps.lanes.trend.open.id,1);
 assert.deepEqual(s.scalps.recent,[{id:6}]);
 assert.deepEqual(s.scalps.equity.trend,[[0,0]]);
 assert.equal(Live.scores(d,true).scalps.lanes.trend.closed,4);
 assert.equal(d.scalps.recent.length,2);
});
test('new rules use the style cutoff while preserving lifetime history',()=>{
 const d=packet();
 d.period={started:1000,after_id:1,lanes:d.scalps.lanes};
 d.styles={started:1050,after_id:3,lanes:d.scalps.lanes};
 d.scalps.recent=[{id:4},{id:3},{id:2}];
 assert.deepEqual(Live.scores(d).scalps.recent,[{id:4}]);
 assert.equal(Live.scores(d,true).scalps.recent.length,3);
});

test('active study reports its own current activity, not strict scoreboard',()=>{
 const d=packet();
 d.scalps.lanes.trend={closed:99,open:{id:101}};
 d.active_round={market:d.last_tick.market,lanes:{trend:{round_entries:2,window:{open:1}},reversal:{round_entries:1},consensus:{round_entries:0}}};
 assert.equal(Live.activeProgress(d,true),3);
 assert.equal(Live.activeProgress(d,false),null);
 assert.equal(Live.activityText(d.active_round.lanes.trend,true),'Simulation open');
 assert.equal(Live.activityText({state:'Waiting for fresh candles and tight spread'},true),'Waiting for usable data');
 assert.equal(Live.activityText({state:'Watching for first setup'},true),'No qualifying setup yet');
 assert.equal(Live.activityText({},false),'Data paused');
 d.active_round.market='OLD';
 assert.equal(Live.activeProgress(d,true),null);
});

test('recorded active paper entry is shown only for the current fresh window',()=>{
 const d=packet(),t=d.last_tick,l={trade:{entered:t.opened+20,price:.48,kind:'exploration',exited:null,side:'UP'}};
 assert.equal(Live.recordedTrade(l,true,t).closed,false);
 assert.equal(Live.recordedTrade(l,true,t).price,.48);
 assert.equal(Live.paperSide(Live.recordedTrade(l,true,t)),'UP');
 assert.equal(Live.paperSide({side:'DOWN'}),'DOWN');
 assert.equal(Live.paperSide({side:null}),'Not recorded');
 assert.equal(Live.recordedTrade(l,false,t),null);
 l.trade.exited=t.at-2;l.trade.pnl=-.04;
 assert.equal(Live.recordedTrade(l,true,t).closed,true);
 assert.equal(Live.recordedTrade(l,true,{...t,opened:t.at}),null);
});

test('active tape filters recorded rows, not strict ledger; progress uses realized net',()=>{
 const a={lanes:{trend:{closed:2,wins:1,losses:1,flat:0,net:-.1},reversal:{closed:0,wins:0,net:0},consensus:{closed:0,wins:0,net:0}},
   equity:{trend:[[0,0],[1,.2],[2,-.1]]},
   recent:[{id:1,lane:'trend',entered:1000,price:.5,pnl:.2,exited:1005},{id:2,lane:'reversal',entered:1030,price:.6,pnl:null,exited:null},{id:3,lane:'trend',entered:1040,price:.4,pnl:-.3,exited:1050},{id:4,lane:'bogus',entered:1050,price:.2}]};
 assert.deepEqual(Live.activeRecords(a,'all').map(q=>q.id),[3,2,1]);
 assert.deepEqual(Live.activeRecords(a,'trend').map(q=>q.id),[3,1]);
 assert.equal(Live.activeRecords(a,'reversal')[0].pnl,null);
 const s=Live.activeScores(a);assert.equal(s.lanes.trend.pnl,-.1);
 assert.deepEqual(Live.curve(s.lanes.trend,s.equity.trend),a.equity.trend);
});

test('paper outcomes use realized net, including even and unresolved',()=>{
 assert.equal(Live.paperOutcome(0.01),'WON');
 assert.equal(Live.paperOutcome(-0.01),'LOST');
 assert.equal(Live.paperOutcome(0),'BREAK EVEN');
 assert.equal(Live.paperOutcome(null),'OPEN');
});

test('paper ticket cash flows reconcile exact modeled fees and preserve fractional cents',()=>{
 const q={price:.65,entry_fee:.016,exit_price:.35,exit_fee:.016,pnl:-.332};
 const c=Live.paperCashflows(q,true);
 assert.equal(Live.paperDollars(c.paid),'$0.666');
 assert.equal(Live.paperDollars(c.received),'$0.334');
 assert.equal(Live.paperDollars(c.fees),'$0.032');
 assert.equal(Live.paperDollars(c.profit),'−$0.332');
 assert.ok(Math.abs(c.received-c.paid-c.profit)<1e-9);
 assert.equal(Live.paperDollars(.0001),'$0.0001');
 assert.equal(Live.paperCashflows(q,false).received,null);
 assert.equal(Live.paperCashflows(q,false).profit,null);
 assert.equal(Live.paperCashflows({price:.65},false).paid,null);
});

test('sized cash flows scale both losses and profits, without rewriting old tickets',()=>{
 const q={price:.65,entry_fee:.016,exit_price:.35,exit_fee:.016,pnl:-.332};
 assert.equal(Live.sizedCashflows(q,true),null);
 for(const stake of [1,2,5]){
  const s=Live.sizedCashflows({...q,paper_stake:stake},true);
  assert.equal(s.paid,stake);
  assert.ok(s.profit<0);
  assert.ok(Math.abs(s.received-s.paid-s.profit)<1e-9);
  assert.equal(Live.sizedCashflows({...q,paper_stake:stake},false).profit,null);
 }
});

test('active round retains every entry including closed trades until verified rollover',()=>{
 const q=(id,market,entered,exited,pnl)=>({id,lane:'trend',market,entered,exited,pnl,price:.5,closes:market==='A'?900:1800});
 const a={market:'A',recent:[q(1,'A',10,20,.1),q(2,'A',30,40,-.1),q(3,'A',50,null,null),q(4,'B',950,null,null)]};
 let p=Live.partitionPaper(a,'A');
 assert.deepEqual(p.current.map(x=>x.id),[3,2,1]);
 assert.deepEqual(p.history,[]);
 assert.deepEqual(p.pending.map(x=>x.id),[4]);
 p=Live.partitionPaper(a,'B');
 assert.deepEqual(p.current.map(x=>x.id),[4]);
 assert.deepEqual(p.history.map(x=>x.id),[2,1]);
 assert.deepEqual(p.pending.map(x=>x.id),[3]);
 a.recent[2].exited=905;a.recent[2].pnl=.2;
 p=Live.partitionPaper(a,'B');
 assert.deepEqual(p.history.map(x=>x.id),[3,2,1]);
 assert.deepEqual(p.pending,[]);
 assert.equal(Live.roundMarket({market:null,recent:a.recent},'A',901),'A');
 assert.equal(Live.roundMarket({market:null,recent:a.recent},null,1000),'B');
});

test('compact receipt uses sized paper results without confusing them with the one-contract ledger',()=>{
 const q={price:.65,entry_fee:.016,exit_price:.35,exit_fee:.016,pnl:-.332};
 const old=Live.compactTrade(q,true);
 assert.equal(old.estimated,false);
 assert.equal(Live.compactMoney(old.amounts.profit,true),'−$0.33');
 const sized=Live.compactTrade({...q,paper_stake:2},true);
 assert.equal(sized.estimated,true);
 assert.equal(Live.compactMoney(sized.amounts.paid),'$2.00');
 assert.ok(Math.abs(sized.amounts.profit+0.996996996996997)<1e-9);
 assert.equal(Live.compactMoney(null),'—');
 assert.equal(Live.compactMoney(.0001,true),'+$0.0001');
});

test('research receipts keep current tracking and settled past results separate',()=>{
 const base={lane:'trend',side:'UP',research:true,price:.5,entry_fee:.02,entered:100,closes:900};
 const old={...base,id:'research:trend:old:setup',market:'old',exited:901,pnl:.48,exit_price:1,exit_fee:0};
 const now={...base,id:'research:trend:now:setup',market:'now',entered:1000,closes:1800,exited:null,pnl:null};
 const pending={...base,id:'research:trend:pending:setup',market:'pending',pnl:null,exited:null};
 const a={research_recent:[old,now,pending],recent:[]};
 const p=Live.partitionResearch(a,'now');
 assert.equal(p.current[0],now);
 assert.equal(p.history[0],old);
 assert.equal(p.pending[0],pending);
 assert.equal(Live.paperOutcome(old.pnl),'WON');
 assert.equal(Live.paperOutcome(-.52),'LOST');
 assert.equal(Live.roundMarket(a,null,1200),'now');
 assert.equal(Live.activeRecords(a).length,0);
 assert.equal(Live.compactTrade(old,true).amounts.received,1);
});
test('strict round receipts preserve completed trades and separate the current-era history',()=>{
 const d=packet(),market=d.last_tick.market;
 d.styles={after_id:3};
 const q=(id,market,exited,pnl)=>({id,market,lane:'trend',side:'UP',entered:1030,price:.5,entry_fee:.02,exited,pnl});
 d.scalps.recent=[q(7,market,1050,.48),q(6,market,null,null),q(5,'OLD',1040,-.52),q(4,'OLD',null,null),q(3,'OLD',1040,.48)];
 d.scalps.recent[0].reason='Final UP';
 let r=Live.strictRecords(d,market);
 assert.deepEqual(r.current.map(q=>q.id),[7,6]);
 assert.equal(r.current[0].reason,'Official settlement');
 assert.equal(d.scalps.recent[0].reason,'Final UP');
 assert.deepEqual(r.history.map(q=>q.id),[5]);
 assert.deepEqual(r.pending.map(q=>q.id),[4]);
 r=Live.strictRecords(d,'NEXT');
 assert.deepEqual(r.history.map(q=>q.id),[7,5]);
 assert.deepEqual(r.pending.map(q=>q.id),[6,4]);
});
test('featured tape keeps only original strict Breakout, separates pending and preserves round receipts',()=>{
 const d=packet();d.styles={after_id:2};
 const q=(id,lane,market,exited,pnl)=>({id,lane,side:'UP',market,entered:1030,price:.71,ask:.70,entry_fee:.015,exited,pnl,reason:exited?'Final UP':'Open'});
 d.scalps.featured=[q(10,'consensus','A',null,null),q(9,'trend','A',1050,.2),q(8,'consensus','OLD',1040,.275),q(7,'consensus','PRIOR',null,null),q(2,'consensus','OLD',1040,.275)];
 d.scalps.recent=[];
 let rows=Live.featuredRecords(d,'A');
 assert.deepEqual(rows.current.map(x=>x.id),[10]);
 assert.deepEqual(rows.history.map(x=>x.id),[8]);
 assert.equal(rows.history[0].reason,'Official settlement');
 assert.deepEqual(rows.pending.map(x=>x.id),[7]);
 rows=Live.featuredRecords(d,'NEXT');
 assert.deepEqual(rows.pending.map(x=>x.id),[10,7]);
 assert.equal(Live.paperCashflows(d.scalps.featured[0],false).paid,.725);
});
test('late receipt reuses original accounting and settlement format without fabricating a first quote',()=>{
 const r={market:'A',side:'DOWN',observed:603,closes:900,ask:6000,fill:6100,cost:6267,entry_fee:167,mark:-.12,reason:'Breakout'};
 const q=Live.lateReceipt(r);
 assert.equal(q.ask,.6);assert.equal(q.price,.61);assert.equal(q.mark,-.12);
 assert.equal(Live.closedPaper(q),false);assert.equal(q.signal,undefined);
 assert.ok(Math.abs(Live.paperCashflows(q,false).paid-.6267)<1e-9);
 const win=Live.lateReceipt({...r,outcome:'DOWN',resolved:901,net:.3733});
 assert.equal(Live.closedPaper(win),true);assert.equal(win.mark,null);
 assert.equal(win.reason,'Official settlement');assert.equal(win.exit_price,1);
 assert.equal(Live.paperOutcome(win.pnl),'WON');
 const loss=Live.lateReceipt({...r,outcome:'UP',resolved:901,net:-.6267});
 assert.equal(loss.exit_price,0);assert.equal(Live.paperOutcome(loss.pnl),'LOST');
 assert.equal(Live.lateReceipt({...r,side:null}),null);
});

test('early and late Breakout use peer cards with identical metrics and round countdown layout',()=>{
 const source=fs.readFileSync(__dirname+'/../guide.js','utf8');
 const code=source.slice(source.indexOf(' function breakoutConditions('),source.indexOf(' function featuredDashboard('));
 const el=(tag,text='',className='')=>({tag,text,className,children:[],append(...nodes){this.children.push(...nodes)},setAttribute(k,v){this[k]=v}});
 const sub=(parent,text)=>parent.append(el('p',text,'sub'));
 const {num,pad,pc,dollars,color,cash}=Live;
 const row=(parent,label,value)=>parent.append(el('p',label+' '+value));
 const card=new Function('Live','el','sub','num','pad','pc','dollars','color','et','timestamp','featuredReceipt','cash','row',code+';return breakoutCard;')
  (Live,el,sub,num,pad,pc,dollars,color,String,()=>600,()=>el('article','','featured-ticket'),cash,row);
 const host=el('div');
 const base={end:900,current:true,action:'Watching',reason:'Checking setup',records:[],pending:[],empty:'No paper entry recorded this round.'};
 card(host,{...base,title:'Early Breakout',subtitle:'Original',score:{closed:99,wins:74,losses:25,flat:0,pnl:.88},clockId:'featuredClock'});
 card(host,{...base,title:'Late Breakout',subtitle:'Final 5 minutes',score:{closed:0,wins:0,losses:0,flat:0,pnl:0},clockId:'lateFeaturedClock'});
 assert.deepEqual(host.children.map(c=>c.className),['panel breakout-card','panel breakout-card']);
 const [early,late]=host.children;
 assert.deepEqual(early.children.map(c=>c.className),late.children.map(c=>c.className));
 assert.equal(early.children[0].text,'Early Breakout');
 assert.equal(late.children[0].text,'Late Breakout');
 const preview={spot:49637,up:49680,down:49550,up_met:false,down_met:false,up_strict:true,down_strict:false};
 const extra=el('div');
 card(extra,{...base,title:'Early',preview,score:null,clockId:'early'});
 assert.match(JSON.stringify(extra),/UP price condition > \$49,680\.00/);
 assert.match(JSON.stringify(extra),/\$43\.00 away/);
 card(extra,{...base,title:'Late',preview,current:false,score:null,clockId:'late'});
 assert.ok(!JSON.stringify(extra.children[1]).includes('49,680'));
 for(const [panel,id] of [[early,'featuredClock'],[late,'lateFeaturedClock']]){
  assert.deepEqual(panel.children[2].children.map(c=>c.children[0].text),['Win rate','Total net','Closed trades']);
  const status=panel.children[4];
  assert.equal(status.children[0].children[0].text,'This round');
  assert.equal(status.children[1].children[0].text,'Time remaining');
  assert.equal(status.children[1].children[1].id,id);
  assert.equal(status.children[1].children[1].text,'05:00');
 }
});

test('compact paper results show six separate scores, never live entries or quotes',()=>{
 const d=packet();
 d.scalps.lanes.consensus={closed:800,wins:1,pnl:-500};
 d.styles={started:100,after_id:2,lanes:{trend:{},reversal:{},consensus:{closed:90,wins:68,losses:22,flat:0,pnl:1.72}}};
 d.late_breakout={trades:3,wins:2,net:.4,current:{side:'DOWN',ask:4800}};
 const score=(closed,wins,pnl)=>({closed,wins,pnl,current:{side:'UP'},reason:'signal'});
 d.crypto_breakout={ETH:{lanes:{early:score(9,6,-.2),late:score(2,2,.7)}},SOL:{lanes:{early:score(10,5,-.1),late:score(4,3,.5)}}};
 const m=Live.splitResults(d);
 assert.deepEqual(m.map(a=>a.asset),['BTC','ETH','SOL']);
 assert.deepEqual(m.flatMap(a=>a.lanes.map(l=>l.score.closed)),[90,3,9,2,10,4]);
 assert.deepEqual(m.flatMap(a=>a.lanes.map(l=>l.score.pnl)),[1.72,.4,-.2,.7,-.1,.5]);
 assert.deepEqual(m.map(a=>a.lanes.map(l=>l.label)),[['Early','Late'],['Early','Late'],['Early','Late']]);
 assert.deepEqual(m.flatMap(a=>a.lanes.map(l=>Object.keys(l))),Array(6).fill(['label','score']));
 assert.ok(!/side|current|ask|target|market|mark|signal/.test(JSON.stringify(m)));
});
test('compact results distinguish absent, invalid, zero and settled data',()=>{
 const d=packet();
 d.late_breakout={trades:0,wins:0,net:0};
 d.crypto_breakout={ETH:{lanes:{early:{closed:1,wins:2,pnl:1},late:{closed:1,wins:1,pnl:.57}}}};
 const m=Live.splitResults(d);
 assert.equal(m[0].lanes[0].score,null);
 assert.equal(m[0].lanes[1].score.closed,0);
 assert.equal(m[0].lanes[1].score.rate,null);
 assert.equal(m[1].lanes[0].score,null);
 assert.equal(m[1].lanes[1].score.pnl,.57);
 assert.equal(m[1].lanes[1].score.losses,null);
 assert.equal(m[2].lanes[0].score,null);
 assert.ok(Live.splitResults({...d,mode:'live'}).every(a=>a.lanes.every(l=>l.score===null)));
});
test('two-contract comparison doubles only an open original strict paper receipt and fails closed',()=>{
 const d=packet(),t=d.last_tick;
 const q={lane:'consensus',strict:true,side:'UP',market:t.market,closes:t.closes,entered:1030,ask:.49,price:.50,entry_fee:.02};
 const p=Live.doubleBreakoutPreview(q,t,1061,true);
 assert.equal(p.quantity,2);assert.equal(p.paid,1.04);assert.equal(p.payout,2);assert.equal(p.profit,.96);assert.equal(p.loss,-1.04);assert.equal(p.currentAsk,.52);
 for(const bad of [{...q,strict:false},{...q,lane:'trend'},{...q,late:true},{...q,market:'other'},{...q,exited:1050},{...q,entry_fee:null},{...q,exit_requested:1059},{...q,closes:2000}])assert.equal(Live.doubleBreakoutPreview(bad,t,1061,true),null);
 assert.equal(Live.doubleBreakoutPreview(q,t,1070,true),null);
 assert.equal(Live.doubleBreakoutPreview(q,t,1061,false),null);
 assert.equal(Live.doubleBreakoutPreview(q,{...t,yes_ask:null},1061,true),null);
 assert.equal(q.price,.50);
});
test('paper alerts only on new verified open original strict entries',()=>{
 const d=packet(),t=d.last_tick;
 d.styles={after_id:10};
 const q={id:11,lane:'consensus',side:'UP',market:t.market,entered:1059,closes:t.closes,ask:.52,price:.52,entry_fee:.02};
 d.scalps.featured=[q];
 const candidate=(now=1061,verified=true,since=1058,seen=new Set())=>Live.paperAlertCandidate(d,now,verified,since,seen);
 assert.equal(candidate().id,11);
 assert.equal(candidate(1061,false),null);
 assert.equal(candidate(1061,true,1060),null);
 assert.equal(candidate(1061,true,1058,new Set([11])),null);
 assert.equal(candidate(1080),null);
 q.exited=1060;q.pnl=.46;assert.equal(candidate(),null);
 delete q.exited;delete q.pnl;
 q.id=10;assert.equal(candidate(),null);
 q.id=11;q.lane='trend';assert.equal(candidate(),null);
 q.lane='consensus';q.market='KXBTC15M-OLD';assert.equal(candidate(),null);
 q.market=t.market;d.fresh=false;assert.equal(candidate(),null);
 d.fresh=true;t.yes_ask=null;assert.equal(candidate(),null);
});

test('independent fresh BTC breakout alerts',()=>{
 const d=packet(),t=d.last_tick;t.at=1604;d.styles={after_id:1};
 d.scalps.featured=[{id:2,lane:'consensus',market:t.market,entered:1599,closes:1900,ask:.52,price:.52,entry_fee:.02,side:'UP'}];
 const r={market:t.market,observed:1602,closes:1900,side:'DOWN',ask:5700,fill:5800,entry_fee:200,cost:6000};
 d.late_breakout={market:t.market,current:r};
 const check=(seen=[],since=1580)=>Live.breakoutAlerts(d,1605,true,since,new Set(seen)).map(x=>x.strategy);
 assert.deepEqual(check(),['Early','Late']);
 assert.deepEqual(check([2]),['Late']);
 assert.deepEqual(check([2,'late-'+t.market]),[]);
 assert.deepEqual(check([],1603),[]);
 for(const override of [{side:null},{market:'other'},{outcome:'UP'},{observed:1599},{observed:1607},{fill:null}]){
 d.late_breakout.current={...r,...override};assert.deepEqual(check([2]),[]);}
 d.late_breakout.current=r;t.at=1626;assert.deepEqual(Live.breakoutAlerts(d,1627,true,1580,new Set()),[]);
});
test('alt alerts verify market, lane, freshness and deduplicate independently',()=>{
 const d={mode:'paper',crypto_breakout:{}};
 for(const asset of ['ETH','SOL']){
  const market='KX'+asset+'15M-TEST';
  const current={asset,market,lane:'late',side:'DOWN',observed:1602,closes:1900,ask:5200,fill:5300,cost:5500,entry_fee:200};
  d.crypto_breakout[asset]={market,asset,feeds:3,end:1900,at:1604,lanes:{late:{current}}};
 }
 const check=(seen=new Set())=>Live.extraBreakoutAlerts(d,1605,1600,seen);
 assert.deepEqual(check().map(q=>q.asset),['ETH','SOL']);
 assert.equal(check(new Set(check().map(q=>q.id))).length,0);
 d.crypto_breakout.SOL.at=1590;assert.equal(check().length,1);d.crypto_breakout.SOL.at=1604;d.crypto_breakout.SOL.lanes.late.current.market='wrong';
 d.crypto_breakout.ETH.lanes.late.current.outcome='DOWN';assert.equal(check().length,0);
});
test('protect details unless opted in and show paper prices and times',()=>{
 const q={asset:'SOL',strategy:'Early',side:'DOWN',price:.56,entered:1020,closes:1500};
 const hidden=Live.paperMessage(q,false,String),shown=Live.paperMessage(q,true,String);
 assert.doesNotMatch(hidden.title+hidden.body,/UNDER|56¢/);
 assert.match(shown.title,/SOL Early Breakout · Paper · UNDER/);
 assert.match(shown.body,/56¢.*1020.*1500/);
 assert.match(Live.paperMessage({...q,side:'UP'},true,String).title,/OVER/);
});
test('restore selected paper alerts silently, honor off and revoked permission',async()=>{
 const source=fs.readFileSync(__dirname+'/../guide.js','utf8');
 const block=source.slice(source.indexOf(' const prefKey='),source.indexOf(' function pause(reason)'));
 const storage=new Map(),sent=[];
 const localStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)};
 const reg={showNotification:async(title,options)=>sent.push({title,options})};
 const navigator={serviceWorker:{register:async()=>reg,ready:Promise.resolve(reg)}};
 const Notification={permission:'default',calls:0,requestPermission:async()=>{
  Notification.calls++;return Notification.permission='granted';
 }};
 let clock=1000;
 function launch(){
  const boxes={},listeners={};
  const $=k=>boxes[k]??={checked:k.startsWith('alertBTC'),defaultChecked:k.startsWith('alertBTC')};
  const window={Notification,isSecureContext:true,addEventListener:(k,fn)=>listeners[k]=fn};
  const init=new Function('window','Notification','navigator','localStorage','$','timestamp','Live',
   "const document={hidden:false},api='',et=String,num=Number.isFinite,press=()=>{},put=(k,v)=>$(k).text=v;"+block+
   ";return {canAlert,notifyResults}");
  return {...init(window,Notification,navigator,localStorage,$,()=>clock,Live),$,listeners};
 }
 const flush=()=>new Promise(r=>setImmediate(r));
 let p=launch();
 assert.equal(Notification.calls,0);
 p.$('alertSOLLate').checked=true;p.$('alertSOLLate').onchange();
 p.$('alertBTCEarly').checked=false;p.$('alertBTCEarly').onchange();
 p.$('alertDetails').checked=true;p.$('alertDetails').onchange();
 await p.$('paperAlerts').onclick();
 assert.equal(sent.length,1);assert.equal(sent[0].options.silent,false);
 clock=1600;p=launch();await flush();
 assert.equal(p.canAlert(),true);assert.equal(sent.length,1);
 assert.equal(p.$('alertBTCEarly').checked,false);
 assert.equal(p.$('alertSOLLate').checked,true);assert.equal(p.$('alertDetails').checked,true);
 const score=(closed,wins,pnl)=>({closed,wins,pnl});
 const packet=(closed,wins,pnl)=>({mode:'paper',crypto_breakout:{SOL:{lanes:{late:score(closed,wins,pnl)}}}});
 clock=1604;p.notifyResults(packet(0,0,0),clock);
 clock=1605;p.notifyResults(packet(3,2,.25),clock);
 p.notifyResults(packet(3,2,.25),clock);await flush();
 assert.equal(sent.length,1);
 clock=2504;p.notifyResults(packet(3,2,.25),clock);await flush();assert.equal(sent.length,1);
 clock=2505;p.notifyResults(packet(3,2,.25),clock);p.notifyResults(packet(3,2,.25),clock);await flush();
 assert.equal(sent.length,2);assert.equal(sent[1].options.silent,false);
 assert.match(sent[1].options.body,/3 completed · 2 won/);
 assert.doesNotMatch(JSON.stringify(sent[1]),/OVER|UNDER|Coinbase|actions|fill/);
 p=launch();await flush();p.notifyResults(packet(3,2,.25),clock);assert.equal(sent.length,2);
 Notification.permission='denied';p=launch();await flush();
 assert.equal(p.canAlert(),false);assert.equal(Notification.calls,1);
 Notification.permission='granted';p=launch();await flush();
 assert.equal(p.canAlert(),true);await p.$('paperAlerts').onclick();
 p=launch();await flush();assert.equal(p.canAlert(),false);assert.equal(sent.length,2);
});

test('additional market cards expose only delayed, aggregate historical research',()=>{
 const d=packet(),r={markets:10,closed:3,wins:2,losses:1,flat:0,pnl:.3,current:{side:'UP'}};
 d.historical_breakout={version:'historical-breakout-v1',latest_settlement:1000,assets:{BNB:{early:r}}};
 const rows=Live.archivedResults(d,100000);
 assert.deepEqual(rows.map(a=>a.asset),['BNB','DOGE','HYPE','NEAR','XRP','ZEC']);
 assert.equal(rows[0].lanes[0].score.pnl,.3);
 assert.equal(rows[0].lanes[0].markets,10);
 assert.equal(rows[0].lanes[0].status,'Small sample · not conclusive');
 assert.equal(rows[0].lanes[1].score,null);
 assert.ok(!/side|current|ask/.test(JSON.stringify(rows)));
 assert.ok(Live.archivedResults(d,2000).every(a=>a.lanes.every(l=>l.score===null)));
 assert.ok(Live.archivedResults({...d,mode:'live'},100000).every(a=>a.lanes.every(l=>l.score===null)));
});

test('archived cards distinguish missing, empty, malformed and small samples',()=>{
 const d=packet(),base={markets:100,closed:0,wins:0,losses:0,flat:0,pnl:0};
 d.historical_breakout={version:'historical-breakout-v1',latest_settlement:1000,assets:{BNB:{early:base}}};
 const read=()=>Live.archivedResults(d,100000)[0].lanes[0];
 assert.equal(read().status,'No modeled fills');
 d.historical_breakout.assets.BNB.early={...base,markets:0};
 assert.equal(read().status,'No archived markets');
 for(const r of [{...base,pnl:.2},{...base,closed:1,wins:1,pnl:1.1},{...base,closed:1,wins:0,losses:1,pnl:.1},{...base,closed:1,wins:0,losses:0},{...base,markets:-1}]){
  d.historical_breakout.assets.BNB.early=r;
  assert.equal(read().status,'Invalid archive record');
  assert.equal(read().score,null);
 }
 delete d.historical_breakout.assets.BNB.early;
 assert.equal(read().status,'No verified archive');
});

test('compact paper scores remain readable despite invalid or absent live quotes',()=>{
 const d=packet();d.last_tick.yes_bid=.05;
 assert.throws(()=>Live.validate(d,null,1061));
 assert.equal(Live.validateResultsPacket(d,1061),true);
 delete d.last_tick;delete d.guide;
 assert.equal(Live.validateResultsPacket(d,1061),true);
 assert.throws(()=>Live.validateResultsPacket({...d,mode:'live'},1061));
 assert.throws(()=>Live.validateResultsPacket({...d,server_time:1000},1061));
 assert.throws(()=>Live.validateResultsPacket({...d,updated:2000},1061));
});
test('compact results distinguish delayed, cached and current record reads',()=>{
 const d=packet();
 assert.equal(Live.resultsStatus(null,1061,null,'').label,'Checking');
 assert.equal(Live.resultsStatus(d,1061,1061,'').label,'Results');
 assert.equal(Live.resultsStatus(d,1061,1060,'Offline').label,'Cached');
 assert.equal(Live.resultsStatus(d,1085,1060,'').label,'Cached');
 assert.equal(Live.resultsStatus(d,1125,1125,'').label,'Delayed');
 assert.equal(Live.resultsStatus({...d,updated:0},1061,1061,'').label,'Delayed');
});

function splitPacket(){
 const d=packet(),t=d.last_tick;
 const now=1604;t.at=1603;d.server_time=now;d.updated=t.at;
 d.history=[[t.at-3,49101,.51,.5],[t.at,49110,.52,.49]];
 d.styles={started:1000,after_id:10,lanes:{consensus:{closed:90,wins:68,losses:22,flat:0,pnl:1.72}}};
 d.scalps.featured=[{id:11,lane:'consensus',side:'UP',market:t.market,entered:1500,closes:t.closes,ask:.52,price:.53}];
 d.late_breakout={market:t.market,state:'Confirming DOWN',trades:10,wins:7,net:1};
 const preview=(spot,up,down)=>({spot,up,down,up_met:false,down_met:false,up_strict:false,down_strict:true});
 d.breakout_preview=preview(t.btc,49120,49090);
 d.crypto_breakout={};
 for(const asset of ['ETH','SOL']){
  const market='KX'+asset+'15M-TEST',spot=asset==='ETH'?1501:60;
  d.crypto_breakout[asset]={asset,market,at:t.at,end:t.closes,spot,target:spot-1,feeds:3,
   breakout_preview:preview(spot,spot+.1,spot-.2),lanes:{early:{state:'Entry window ended',closed:5,wins:4,pnl:.4},
    late:{state:'Holding to settlement',closed:2,wins:1,pnl:.1,current:{asset,lane:'late',market,side:'DOWN',observed:1601,closes:1900,ask:5200,fill:5300,cost:5500,entry_fee:200}}}};
 }
 return {d,now};
}
test('compact paper view derives six independent status cards from the original paper receipts',()=>{
 const {d,now}=splitPacket(),r=Live.splitRounds(d,now,'');
 assert.deepEqual(Object.keys(r),['BTC','ETH','SOL']);
 assert.equal(r.BTC.preview.up,49120);assert.equal(r.BTC.lanes[0].trade.side,'UP');
 assert.equal(r.BTC.lanes[0].trade.price,.53);assert.equal(r.BTC.lanes[0].trade.paid,null);assert.equal(r.BTC.lanes[1].trade,null);
 assert.equal(r.BTC.lanes[1].status,'Confirming DOWN');
 assert.equal(r.ETH.lanes[0].status,'Window ended · no paper entry');
 assert.equal(r.ETH.lanes[1].trade.side,'DOWN');assert.equal(r.SOL.lanes[1].trade.entered,1601);
 assert.equal(r.ETH.target,1500);assert.equal(Live.splitResults(d)[0].lanes[0].score.closed,90);
});
test('compact paper view clears stale, future, cross-market and invalid records without removing scores',()=>{
 const {d,now}=splitPacket();
 assert.ok(Object.values(Live.splitRounds(d,now,'Offline')).every(x=>!x.fresh));
 d.last_tick.yes_bid=.05;let r=Live.splitRounds(d,now,'');assert.equal(r.BTC.fresh,false);assert.equal(r.ETH.fresh,true);
 d.crypto_breakout.SOL.at=now-9;r=Live.splitRounds(d,now,'');assert.equal(r.SOL.fresh,false);assert.equal(r.SOL.lanes[1].trade,null);
 const a=d.crypto_breakout.ETH;a.lanes.late.current.market='OTHER';r=Live.splitRounds(d,now,'');assert.equal(r.ETH.lanes[1].trade,null);
 a.breakout_preview.spot=123;r=Live.splitRounds(d,now,'');assert.equal(r.ETH.preview.up,undefined);
 a.lanes.late.current.market=a.market;a.lanes.late.current.observed=1605;r=Live.splitRounds(d,now,'');assert.equal(r.ETH.lanes[1].trade,null);
 assert.equal(Live.splitResults(d)[0].lanes[0].score.closed,90);
});
test('compact paper card DOM preserves totals, shows distinct paper entries and removes stale conditions',()=>{
 const {d,now}=splitPacket();
 d.crypto_breakout.SOL.lanes.early.recent=[{asset:'SOL',lane:'early',market:'KXSOL15M-PREV',side:'UP',observed:600,closes:900,ask:5000,fill:5100,entry_fee:200,cost:5300,net:.47,outcome:'UP',resolved:906}];
 const a=d.crypto_breakout.SOL;a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601};
 d.sol_research={scalp_history:[{minute:5,entered:400,exited:460,evaluated:{side:'UP',fill:.68,exit_fill:.75,cost:.6953,net:.0415,resolved:906,closes:900}},{minute:5,entered:1301,exited:1361,receipt:{side:'UP',fill:.53,exit_fill:.61,cost:.55}}]};
 const source=fs.readFileSync(__dirname+'/../guide.js','utf8');
 const code=source.slice(source.indexOf(' function favoriteDropdown('),source.indexOf(' function toggleSplit('));
 const el=(tag,text='',className='')=>({tag,text,className,children:[],append(...nodes){this.children.push(...nodes)},replaceChildren(){this.children=[]},addEventListener(){}});
 const clockNodes=[{textContent:''}],boxes={splitBoard:el('div'),archiveBoard:el('div')},state={checked:now,key:'',favoriteDetails:new Set()},document={body:{dataset:{}},querySelectorAll:k=>k==='.round-clock-BTC'?clockNodes:[]};
 const {num,pc,color,cash,cents,dir,names}=Live;
 const render=new Function('Live','el','$','state','document','num','pc','color','cash','cents','dir','put','et','names',code+';return splitDashboard;')
 (Live,el,k=>boxes[k],state,document,num,pc,color,cash,cents,dir,()=>{},String,names);
 render(d,now,true,'');let text=JSON.stringify(boxes.splitBoard);
 assert.match(text,/PAPER UP · OPEN/);assert.match(text,/PAPER DOWN · OPEN/);assert.match(text,/Confirming DOWN/);
 assert.equal(boxes.splitBoard.children.length,3);assert.doesNotMatch(text,/Solana minute study|Other paper traders/);

 assert.match(text,/Fill 53¢/);assert.match(text,/04:56 left/);assert.match(text,/Paper cost \$0.55 incl. fee/);assert.match(text,/BTC spot \$49,110\.00/);assert.match(text,/ETH spot \$1,501\.00000/);assert.match(text,/SOL spot \$60\.00000/);assert.match(text,/UP ≥ \$49,120\.00/);assert.match(text,/90 closed/);
 const original=boxes.splitBoard.children[0];render(d,now+1,true,'');assert.equal(clockNodes[0].textContent,'04:55 left');assert.equal(boxes.splitBoard.children[0],original);
 render(d,now+10,false,'Offline');text=JSON.stringify(boxes.splitBoard);
 assert.doesNotMatch(text,/PAPER UP · OPEN|49,120\.00|04:56 left/);assert.match(text,/—:— left/);assert.match(text,/BTC spot —/);assert.match(text,/ETH spot —/);assert.match(text,/SOL spot —/);assert.match(text,/Paper status unavailable/);assert.match(text,/90 closed/);
});


test('favorites are exactly BTC early/late, ETH late and SOL early, other lanes remain available',()=>{
 const {d,now}=splitPacket();
 const keys=groups=>groups.flatMap(g=>g.lanes.map(l=>g.asset+l.label));
 assert.deepEqual(keys(Live.favoriteGroups(d,true)),['BTCEarly','BTCLate','ETHLate','SOLEarly']);
 assert.deepEqual(keys(Live.favoriteGroups(d,false)),['ETHEarly','SOLLate']);
 assert.deepEqual(Live.favoriteGroups(d,true).map(g=>g.lanes.map(l=>l.index)),[[0,1],[1],[0]]);
 assert.equal(Live.favoriteGroups(d,true)[0].lanes[0].score.closed,90);
 const a=d.crypto_breakout.ETH; a.lanes.late.recent=[{asset:'ETH',lane:'late',market:'KXETH15M-PREV',side:'UP',observed:600,closes:900,ask:5000,fill:5100,entry_fee:200,cost:5300,net:.47,outcome:'UP',resolved:906}];
 assert.deepEqual(Live.favoriteRecent(d,'ETH','Late',now).map(q=>q.pnl),[.47]);
 assert.deepEqual(Live.favoriteRecent(d,'ETH','Early',now),[]);
});


test('full favorites display four cards, expanded details, and preserves the original chart access',()=>{
 const {d,now}=splitPacket();
 const source=fs.readFileSync(__dirname+'/../guide.js','utf8');
 const code=source.slice(source.indexOf(' function favoriteDropdown('),source.indexOf(' function splitDashboard('));
 const el=(tag,text='',className='')=>({tag,text,className,children:[],append(...nodes){this.children.push(...nodes)},addEventListener(k,fn){this[k]=fn}});
 const state={favoriteDetails:new Set(['details-BTCEarly'])};
 const {num,pc,color,cash,cents,dir,names}=Live;
 const fn=new Function('Live','el','state','num','pc','color','cash','cents','dir','et','names',code+';return renderFavoriteGroups;')
 (Live,el,state,num,pc,color,cash,cents,dir,String,names);
 const host=el('div');fn(host,d,now,'',true);
 assert.equal(host.children.length,3);const favorites=host.children.flatMap(g=>g.children.at(-1).children);
 assert.deepEqual(favorites.map(c=>c.children[0].text),['Early Breakout','Late Breakout','Late Breakout','Early Breakout']);
 assert.equal(favorites[0].children.at(-1).open,true);assert.match(JSON.stringify(favorites[0]),/Full Bitcoin paper history/);
 assert.doesNotMatch(JSON.stringify(host),/Sweep|Pullback|Solana minute study/);
 assert.match(source,/asset:'FAV'/);assert.match(source,/!\['BTC','FAV'\]\.includes\(state.asset\)/);
});

test('Solana study shows only delayed, internally consistent aggregate results',()=>{
 const now=1800086400, m={observed:1,above:1,below:0,equal:0,line_matches:1,moved:1,movement_matches:1,flat:0};
 const r={version:'sol-minute-observer-v1',settled_rounds:1,latest_settlement:now-86400,samples_recorded:20,checked_at:now-15,minutes:Object.fromEntries(Array.from({length:14},(_,i)=>[i+1,m])),paired:{rounds:1,five_matches:1,ten_matches:0}};
 const d={mode:'paper',sol_research:r};
 assert.equal(Live.solStudy(d,now).paired.five,1);
 assert.equal(Live.solStudy(d,now).samples,20);
 assert.equal(Live.solStudy(d,now).online,true);
 assert.equal(Live.solStudy(d,now+151).online,false);
 assert.equal(Live.solStudy(d,now-1),null);
 assert.equal(Live.solStudy({...d,mode:'live'},now),null);
 assert.equal(Live.solStudy({...d,sol_research:{...r,paired:{...r.paired,ten_matches:2}}},now),null);
});

test('round count tracks exact live expiry and never invents a new market',()=>{
 const {d,now}=splitPacket();const rounds=Live.splitRounds(d,now,'');
 assert.equal(Live.roundCountdown(rounds.BTC,now),'04:56');
 assert.equal(Live.roundCountdown(rounds.SOL,now+1),'04:55');
 assert.equal(Live.roundCountdown(rounds.BTC,1900),'—:—');
 assert.equal(Live.roundCountdown(Live.splitRounds(d,now+10,'').ETH,now+10),'—:—');
 assert.equal(Live.roundCountdown({fresh:true,end:now+901},now),'—:—');
 assert.equal(rounds.ETH.lanes[1].trade.paid,.55);
});

test('SOL recent history includes closed receipts from both lanes, excludes other assets and future rows',()=>{
 const {d,now}=splitPacket(),r={asset:'SOL',lane:'early',market:'KXSOL15M-PREV',side:'UP',observed:600,closes:900,ask:5000,fill:5100,entry_fee:200,cost:5300,net:.47,outcome:'UP',resolved:906};
 d.crypto_breakout.SOL.lanes.early.recent=[r,{...r,asset:'ETH'},{...r,market:'KXBTC15M-PREV'},{...r,resolved:now+1}];
 d.crypto_breakout.SOL.lanes.late.recent=[{...r,lane:'late',side:'DOWN',net:-.53,resolved:910}];
 const a=Live.solRecent(d,now);assert.deepEqual(a.map(q=>q.label),['Late','Early']);assert.deepEqual(a.map(q=>q.pnl),[-.53,.47]);
 assert.deepEqual(Live.solRecent({...d,mode:'live'},now),[]);
});

test('SOL validation checks matched subset arithmetic and delayed day aggregates',()=>{
 const now=1800086400,m={observed:12,above:6,below:6,equal:0,line_matches:6,moved:12,movement_matches:6,flat:0};
 const v={both:3,five_only:3,ten_only:3,neither:3,majority:8,movement_rounds:12,movement_five:6,movement_ten:6,days:[{day:Math.floor((now-2*86400)/86400),rounds:12,five_matches:6,ten_matches:6}]};
 const r={version:'sol-minute-observer-v1',settled_rounds:12,latest_settlement:now-86400,minutes:Object.fromEntries(Array.from({length:14},(_,i)=>[i+1,m])),paired:{rounds:12,five_matches:6,ten_matches:6},validation:v};
 const parse=r=>Live.solStudy({mode:'paper',sol_research:r},now);
 assert.equal(parse(r).validation.five_only,3);
 assert.equal(parse({...r,validation:{...v,neither:4}}).validation,null);
 assert.equal(parse({...r,validation:{...v,days:[{...v.days[0],day:Math.floor(now/86400)}]}}).validation,null);
 assert.equal(parse({...r,validation:null}).validation,null);
});

test('SOL observer live view labels recorded checkpoints and clears stale or cross-round coverage',()=>{
 const {d,now}=splitPacket(),a=d.crypto_breakout.SOL;
 a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601};
 const read=(now,err='')=>Live.solLive(d,now,Live.splitRounds(d,now,err).SOL);
 assert.equal(read(now).coverage.captured,3);
 assert.equal(read(now).coverage.slots[10],'captured');
 assert.equal(read(now).coverage.slots[4],'missed');
 assert.equal(read(now).coverage.slots[11],'pending');
 assert.equal(read(now+10),null);
 a.research_coverage.market='KXSOL15M-OTHER';assert.equal(read(now).coverage,null);
 a.research_coverage.market=a.market;a.research_coverage.slots=[0,11];assert.equal(read(now).coverage,null);
});

test('SOL checkpoint virtual entry metadata does not expose direction or fill',()=>{
 const {d,now}=splitPacket(),a=d.crypto_breakout.SOL;
 a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601,
   virtual_entries:[{minute:5,entered:1300,side:'UP',fill:.5},{minute:10,entered:1601,side:'DOWN',fill:.4}]};
 const p=Live.solLive(d,now,Live.splitRounds(d,now,'').SOL).coverage;
 assert.deepEqual(p.entries,[{minute:5,entered:1300},{minute:10,entered:1601}]);
 assert.doesNotMatch(JSON.stringify(p),/side|fill/);
 a.research_coverage.virtual_entries[1].entered=now+1;
 assert.equal(Live.solLive(d,now,Live.splitRounds(d,now,'').SOL).coverage.entries,null);
});

test('SOL scalp live status uses actual recorded open and exit timestamps only',()=>{
 const {d,now}=splitPacket(),a=d.crypto_breakout.SOL;
 a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601,
  virtual_entries:[{minute:5,entered:1301},{minute:10,entered:1601}],
  scalp_entries:[{minute:5,entered:1301,exited:1361,pnl:.15,side:'UP'},{minute:10,entered:1601,exited:null,side:'DOWN'}]};
 const p=Live.solLive(d,now,Live.splitRounds(d,now,'').SOL).coverage;
 assert.deepEqual(p.scalp,[{minute:5,entered:1301,exited:1361,missing:false},{minute:10,entered:1601,exited:null,missing:false}]);
 assert.doesNotMatch(JSON.stringify(p),/side|pnl/);
 a.research_coverage.scalp_entries[0].exited=1302;
 assert.equal(Live.solLive(d,now,Live.splitRounds(d,now,'').SOL).coverage.scalp,null);
});

test('SOL scalp history deduplicates recorded closed fills while withholding the evaluated result until settlement',()=>{
 const {d,now}=splitPacket(),a=d.crypto_breakout.SOL;
 const row={minute:5,entered:1301,exited:1361,receipt:{side:"UP",fill:.5,exit_fill:.6,cost:.51},evaluated:{side:'UP',fill:.5,exit_fill:.6,net:.08,cost:.51,resolved:1901,closes:1900}};
 d.sol_research={scalp_history:[row]};
 a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601,
  virtual_entries:[{minute:5,entered:1301},{minute:10,entered:1601}],scalp_entries:[{minute:5,entered:1301,exited:1361},{minute:10,entered:1601,exited:null}]};
 const live=Live.solLive(d,now,Live.splitRounds(d,now,'').SOL);
 const h=Live.scalpHistory(d,now,live);assert.equal(h.length,1);assert.equal(h[0].evaluated,null);assert.deepEqual(h[0].receipt,{side:"UP",fill:.5,exitFill:.6,cost:.51});
 const historical=Live.scalpHistory(d,1901,null);assert.equal(historical[0].evaluated.side,'UP');
 assert.equal(Live.scalpHistory({...d,mode:'live'},now,null).length,0);
 a.research_coverage.scalp_entries[0].receipt={side:'UP',fill:.5,exit_fill:.6,cost:.51};
 d.sol_research={};
 const current=()=>Live.scalpHistory(d,now,Live.solLive(d,now,Live.splitRounds(d,now,'').SOL));
 assert.deepEqual(current()[0].receipt,{side:'UP',fill:.5,exitFill:.6,cost:.51});
 a.research_coverage.scalp_entries[0].receipt.exit_fill=null;
 assert.equal(current()[0].receipt,null);
});

test('adaptive SOL paper position status stays separate and history does not duplicate the control',()=>{
 const {d,now}=splitPacket(),a=d.crypto_breakout.SOL;
 a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601,
  virtual_entries:[{minute:5,entered:1301},{minute:10,entered:1601}],
  scalp_entries:[{minute:5,entered:1301,exited:1361},{minute:10,entered:1601,exited:null}],
  adaptive_entries:[{minute:5,entered:1301,exited:1410,deadline:1601,side:'UP'},{minute:10,entered:1601,exited:null,deadline:1895,side:'DOWN'}]};
 const read=()=>Live.solLive(d,now,Live.splitRounds(d,now,'').SOL);
 const x=read();assert.equal(x.coverage.adaptive.filter(r=>r.exited===null).length,1);
 assert.doesNotMatch(JSON.stringify(x.coverage.adaptive),/side/);
 assert.deepEqual(Live.scalpHistory(d,now,x).map(q=>q.variant),['Adaptive','Fixed']);
 a.research_coverage.adaptive_entries[1].deadline=2000;assert.equal(read().coverage.adaptive,null);
});

test('active paper fill is shown only from a validated recorded receipt',()=>{
 const {d,now}=splitPacket(),a=d.crypto_breakout.SOL;
 a.research_coverage={market:a.market,closes:a.end,at:a.at,slots:[0,5,10],last_at:1601,
  virtual_entries:[{minute:10,entered:1601}],
  scalp_entries:[{minute:10,entered:1601,exited:null,receipt:{side:'DOWN',fill:.53,cost:.55}}],
  adaptive_entries:[{minute:10,entered:1601,exited:null,deadline:1895,receipt:{side:'DOWN',fill:.53,cost:.55}}]};
 const read=(t=now)=>Live.solLive(d,t,Live.splitRounds(d,t,'').SOL);
 assert.deepEqual(read().coverage.scalp[0].receipt,{side:'DOWN',fill:.53,cost:.55});
 assert.deepEqual(read().coverage.adaptive[0].receipt,{side:'DOWN',fill:.53,cost:.55});
 assert.equal(read(now+10),null);
 a.research_coverage.scalp_entries[0].receipt.cost=.1;
 assert.equal(read().coverage.scalp[0].receipt,undefined);
});

test('historical $1 normalized paper returns are signed, rounded and never inferred from an open receipt',()=>{
 assert.equal(Live.paperDollarLabel({net:.0415,cost:.6953}),'+$0.06');
 assert.equal(Live.paperDollarLabel({net:-.0797,cost:.8685}),'−$0.09');
 assert.equal(Live.paperDollarLabel({net:.0001,cost:.5}),'+<1¢');
 assert.equal(Live.paperDollarLabel({net:0,cost:.5}),'$0.00');
 assert.equal(Live.paperDollarLabel({cost:.5}),null);
 assert.equal(Live.paperDollarLabel({net:.4,cost:0}),null);
});

test('rank favorites by modeled net and compare matched history separately',()=>{
 const {d}=splitPacket();
 d.styles.lanes.consensus.pnl=-2.89;
 const source=fs.readFileSync(__dirname+'/../guide.js','utf8');
 const code=source.slice(source.indexOf(' function resultCard('),source.indexOf(' function activeRounds('));
 const el=(tag,text)=>({tag,text,children:[],append(...nodes){this.children.push(...nodes)}});
 const [rank,review]=new Function('Live','el','sub','num','pc','color',code+';return [simpleResults,hybridResults]')(Live,el,(h,t)=>h.append(t),Live.num,Live.pc,Live.color);
 const host=el('main');rank(host,d);
 assert.deepEqual(host.children.slice(2).map(c=>c.children[0].children[0].text),['BTC Late','SOL Early','ETH Late','BTC Early']);
 review(host,d);assert.match(host.children.at(-1),/Waiting for settled/);
 const late={closed:1,wins:1,pnl:.2}, early={closed:1,wins:0,pnl:-.3};
 review(host,{hybrid:{rounds:2,early,late,hybrid:{closed:2,wins:1,pnl:-.1}}});
 assert.match(host.children.at(-2),/1 additional trades.*−\$0.30/);
});

test('forward hybrid card separates additional entries from the originals',()=>{
 const source=fs.readFileSync(__dirname+'/../guide.js','utf8');
 const code=source.slice(source.indexOf(' function resultCard('),source.indexOf(' function activeRounds('));
 const el=(tag,text)=>({tag,text,children:[],append(...nodes){this.children.push(...nodes)}});
 const review=new Function('Live','el','sub','num','pc','color',code+';return hybridResults')(Live,el,(h,t)=>h.append(t),Live.num,Live.pc,Live.color);
 const host=el('main'), row={closed:1,wins:1,pnl:.2},zero={closed:0,wins:0,pnl:0};
 review(host,{fresh:true,server_time:100,session_study:{observed:99,rounds:1,pending:0,passes:1,missing:0,late:zero,early:zero,hybrid:row,extension:row}});
 const body=JSON.stringify(host);
 assert.match(body,/Monitoring BTC/);assert.match(body,/Extra entries/);assert.match(body,/Late passes · 1/);
 assert.doesNotMatch(body,/undefined|NaN/);
});
