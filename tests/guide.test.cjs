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
