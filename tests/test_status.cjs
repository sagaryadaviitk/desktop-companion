const {test}=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const vm=require('node:vm');
function fixture(){
 class Element{constructor(){this.dataset={};this.children=[];this.listeners={};this.open=false;}addEventListener(name,fn){this.listeners[name]=fn;}showModal(){this.open=true;}close(){this.open=false;this.listeners.close?.();}append(...items){this.children.push(...items);}replaceChildren(...items){this.children=items;}setAttribute(name,value){this[name]=value;}focus(){}}
 const nodes={};for(const id of ['system-dialog','system-summary','system-summary-title','system-summary-detail','system-checked','system-components','system-refresh','system-error','system-close','system-map','system-map-path','system-map-support','system-map-links','system-map-detail','system-map-detail-title','system-map-detail-state','system-map-detail-text','system-map-count','system-map-progress'])nodes[id]=new Element();
 let calls=[],version=1,fail=false,deferred=null,timer;
 const data={summary:{state:'warning',title:'Tunnel needs attention',detail:'Local work is available.'},components:[{id:'server',title:'Desktop service',state:'ready',detail:'Available',action:'restart'},{id:'tunnel',title:'Tunnel',state:'unexpected-value',detail:'Not verified'}],checked_at:1792516681};
 const context={window:{},document:{hidden:false,addEventListener(name,fn){this[name]=fn;},getElementById:id=>nodes[id],createElement:()=>new Element(),createElementNS:()=>new Element()},setInterval:(fn,ms)=>{assert.equal(ms,15000);assert.equal(timer,undefined);return timer=fn;},clearInterval:fn=>{assert.equal(fn,timer);timer=undefined;}};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/status.js','utf8'),context);
 const flow=context.window.CompanionHealth.install({getVersion:()=>version,api:async(...args)=>{calls.push(args);if(deferred)await deferred;if(fail)throw new Error('Connection interrupted');return data;}});
 return {nodes,flow,calls,context,data,fail:()=>fail=true,tick:()=>timer?.(),polling:()=>!!timer,pending:promise=>deferred=promise,signOut:()=>version++};
}
test('component checks run only while viewed, use only the read endpoint, and allowlist states',async()=>{
 const f=fixture();f.tick();assert.equal(f.calls.length,0);await f.flow.open();assert.deepEqual(f.calls,[['/api/components']]);assert.equal(f.nodes['system-components'].children.length,2);assert.equal(f.nodes['system-components'].children[1].dataset.state,'unknown');assert.equal(f.nodes['system-summary'].dataset.state,'warning');f.nodes['system-close'].listeners.click();f.tick();assert.equal(f.calls.length,1);
});
test('component timer is absent until opened, pauses in the background and is released on close or sign-out',async()=>{
 const f=fixture(),doc=f.context.document;
 assert.equal(f.polling(),false);await f.flow.open();assert.equal(f.polling(),true);
 await f.tick();assert.equal(f.calls.length,2);
 doc.hidden=true;doc.visibilitychange();assert.equal(f.polling(),false);
 doc.hidden=false;await doc.visibilitychange();assert.equal(f.polling(),true);assert.equal(f.calls.length,3);
 f.nodes['system-dialog'].close();assert.equal(f.polling(),false);
 await doc.visibilitychange();assert.equal(f.calls.length,3);
 await f.flow.open();assert.equal(f.polling(),true);f.flow.reset();assert.equal(f.polling(),false);
});

test('an interrupted check retains results but removes any claim of current healthy status',async()=>{
 const f=fixture();await f.flow.open();f.fail();await f.nodes['system-refresh'].listeners.click();assert.equal(f.nodes['system-summary-title'].textContent,'Last known status');assert.equal(f.nodes['system-components'].dataset.stale,'true');assert.equal(f.nodes['system-map'].dataset.stale,'true');assert.match(f.nodes['system-map-count'].textContent,/Last known/);assert.equal(f.nodes['system-components'].children.length,2);assert.equal(f.nodes['system-refresh'].disabled,false);assert.match(f.nodes['system-error'].textContent,/Connection interrupted/);
});
test('map nodes reveal the exact check without another request, and missing checks cannot count as ready',async()=>{
 const f=fixture();await f.flow.open();assert.equal(f.nodes['system-map-progress'].value,1);assert.equal(f.nodes['system-map-progress'].max,14);const tunnel=f.nodes['system-map-path'].children[2];tunnel.listeners.click();assert.equal(f.nodes['system-map-detail-title'].textContent,'Tunnel');assert.equal(f.nodes['system-map-detail-state'].textContent,'Unavailable');assert.equal(f.nodes['system-map-detail-text'].textContent,'Not verified');assert.equal(f.calls.length,1);assert.equal(tunnel['aria-pressed'],'true');assert.equal(f.nodes['system-map-links'].children.length,5);
});
test('map reflects a tunnel failure between healthy endpoints and retains unchanged node identity on refresh',async()=>{
 const f=fixture();f.data.components=['phone','cloudflare','tunnel','desktop','server','gateway','network','background','awake','lid','history','access','queue','inbox'].map(id=>({id,title:id,state:id==='tunnel'?'warning':'ready',detail:id+' check'}));await f.flow.open();assert.equal(f.nodes['system-map-count'].textContent,'13 / 14 ready');const tunnel=f.nodes['system-map-path'].children[2];assert.equal(f.nodes['system-map-links'].children[1].dataset.state,'warning');assert.equal(f.nodes['system-map-links'].children[3].dataset.state,'ready');await f.nodes['system-refresh'].listeners.click();assert.equal(f.nodes['system-map-path'].children[2],tunnel);f.flow.reset();assert.equal(f.nodes['system-map'].hidden,true);
});
test('logout clears component data and ignores an old in-flight reply',async()=>{
 const f=fixture();let finish;f.pending(new Promise(resolve=>finish=resolve));const opening=f.flow.open();f.signOut();f.flow.reset();finish();await opening;assert.equal(f.nodes['system-components'].children.length,0);assert.equal(f.nodes['system-summary-title'].textContent,'Checking your Mac');assert.equal(f.nodes['system-refresh'].disabled,false);
});

test('Mac sleep preferences distinguish the local guard from the installed lid helper',()=>{
 const status=fixture().context.window.CompanionStatus;
 assert.equal(status.sleepPolicy({}), '');
 assert.match(status.sleepPolicy({idle_policy:'off'}),/Normal idle sleep/);
 assert.match(status.sleepPolicy({idle_policy:'always',low_battery_cutoff_percent:20}),/any battery level.*pauses below 20%/);
 assert.match(status.sleepPolicy({idle_policy:'cutoff',low_battery_cutoff_percent:0}),/below 20%.*no battery cutoff/);
});

test('phone connectivity stays separate from a waiting, stalled or confirmed paired inbox',async()=>{
 const f=fixture();
 f.data.components=['phone','cloudflare','tunnel','desktop','server','gateway','network','background','awake','lid','history','access','queue','inbox'].map(id=>({id,title:id,state:'ready',detail:id+' check'}));
 for(const state of ['idle','opening','warning','ready']){
  f.data.components.at(-1).state=state;
  f.data.summary={state,title:'Inbox '+state,detail:'Browser '+state};
  if(!f.calls.length)await f.flow.open();else await f.nodes['system-refresh'].listeners.click();
  assert.equal(f.nodes['system-map-count'].textContent,(state==='ready'?14:13)+' / 14 ready');
  assert.equal(f.nodes['system-summary'].dataset.state,['opening','idle'].includes(state)?'unknown':state);
  assert.equal(f.nodes['system-summary-detail'].textContent,'Browser '+state);
  if(['idle','opening'].includes(state))assert.equal(f.nodes['system-summary-title'].textContent,'Inbox '+state);
  assert.equal(f.nodes['system-map-support'].children[0].dataset.state,state);
  assert.equal(f.nodes['system-map-path'].children[0].dataset.state,'ready');
 }
});

function resourceFixture(){
 class Node {
  constructor(){this.children=[];this.listeners={};this.textContent='';}
  addEventListener(type,listener){this.listeners[type]=listener;}
  setAttribute(name,value){this[name]=value;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
 }
 const nodes={},window=new Node(),document=new Node(),navigator={onLine:true};
 document.getElementById=id=>nodes[id]??=new Node();
 document.createElement=()=>new Node();
 const context={window,document,navigator};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/status.js','utf8'),context);
 const calls=[],data={cpu_percent:17.3,memory:{used:13*2**30,total:18*2**30},disk:{used:180*2**30,total:460*2**30},checked_at:1792516681};
 let reply=async()=>data,version=1;
 const flow=window.CompanionResources.install({api:async(...args)=>{calls.push(args);return reply();},getVersion:()=>version});
 const dialog=nodes['host-dialog'],button=nodes['resource-refresh'],checked=nodes['resource-checked'];
 const flatten=node=>[node.textContent,...node.children.flatMap(flatten)].join(' ');
 return {flow,dialog,button,checked,window,document,navigator,calls,data,
  text:()=>flatten(nodes['resource-readings']),rows:()=>nodes['resource-readings'].children,
  setReply:f=>reply=f,logout(){version++;flow.reset();},open(){dialog.open=true;return flow.refresh();}};
}

test('an older page without resource elements can still initialize',()=>{
 const {context}=fixture();
 assert.equal(context.window.CompanionResources.install({}),null);
});

test('resource snapshot waits for a visible open panel and renders capacity without background timers',async()=>{
 const f=resourceFixture();
 await f.flow.refresh();assert.equal(f.calls.length,0);
 await f.open();assert.deepEqual(f.calls,[['/api/resources']]);
 assert.match(f.text(),/CPU.*17%.*Memory.*13.*18 GiB.*72%.*Disk.*180.*460 GiB.*39%.*280 GiB free/);
 assert.match(f.checked.textContent,/Snapshot/);assert.equal(f.button.disabled,false);
 await f.button.listeners.click();assert.match(f.checked.textContent,/Same snapshot/);
 f.dialog.open=false;f.dialog.listeners.close();await f.flow.refresh();
 assert.equal(f.rows().length,0);assert.equal(f.calls.length,2);
});

test('genuine zero, full volume, missing and impossible readings are distinct',async()=>{
 const f=resourceFixture();f.data.cpu_percent=0;f.data.disk.used=f.data.disk.total;f.data.memory=null;
 await f.open();assert.match(f.text(),/CPU.*0%.*Memory.*Unavailable.*Disk.*100%.*0 GiB free/);
 Object.assign(f.data,{cpu_percent:.2,memory:{used:1,total:2**30},disk:{used:999,total:1000}});
 await f.flow.refresh();assert.match(f.text(),/CPU.*<1%.*Memory.*<0.1.*<1%.*Disk.*>99%/);
 Object.assign(f.data,{cpu_percent:Infinity,memory:{total:10,used:11},disk:{total:0,used:0}});
 await f.button.listeners.click();assert.equal(f.rows().length,0);assert.match(f.checked.textContent,/unavailable/i);
 Object.assign(f.data,{cpu_percent:101,memory:{total:2**30,used:0},disk:{total:10,used:-1},checked_at:null});
 await f.flow.refresh();assert.match(f.text(),/CPU.*Unavailable.*Memory.*0%.*Disk.*Unavailable/);
 assert.match(f.checked.textContent,/time unavailable/i);
});

test('failed refresh hides old values, exposes retry, and recovers from an older server',async()=>{
 const f=resourceFixture();await f.open();
 for(const status of [404,503]){
  f.setReply(async()=>{throw Object.assign(new Error('private detail'),{status});});
  await f.button.listeners.click();assert.equal(f.rows().length,0);
  assert.match(f.checked.textContent,status===404?/update/i:/unavailable/i);
  assert.doesNotMatch(f.checked.textContent,/private/);assert.equal(f.button.disabled,false);
 }
 f.setReply(async()=>f.data);await f.button.listeners.click();assert.match(f.text(),/17%/);
});

test('duplicate taps, close, re-open and sign-out cannot reveal an earlier sample',async()=>{
 const f=resourceFixture();let resolve;
 f.setReply(()=>new Promise(done=>resolve=done));
 const first=f.open();await f.flow.refresh();assert.equal(f.calls.length,1);assert.equal(f.button.disabled,true);
 f.dialog.open=false;f.dialog.listeners.close();
 f.setReply(async()=>({...f.data,cpu_percent:77}));await f.open();
 resolve(f.data);await first;assert.match(f.text(),/77%/);assert.doesNotMatch(f.text(),/17%/);
 f.setReply(()=>new Promise(done=>resolve=done));const pending=f.flow.refresh();f.logout();resolve(f.data);
 await pending;assert.equal(f.rows().length,0);assert.equal(f.checked.textContent,'');
});

test('offline and hidden panels do no work and request one snapshot on return',async()=>{
 const f=resourceFixture();f.document.hidden=true;await f.open();assert.equal(f.calls.length,0);
 f.document.hidden=false;await f.document.listeners.visibilitychange();assert.equal(f.calls.length,1);
 f.navigator.onLine=false;f.window.listeners.offline();assert.equal(f.rows().length,0);
 await f.flow.refresh();assert.match(f.checked.textContent,/offline/i);assert.equal(f.calls.length,1);
 f.navigator.onLine=true;await f.window.listeners.online();assert.equal(f.calls.length,2);
 f.document.hidden=true;f.document.listeners.visibilitychange();assert.equal(f.rows().length,0);
 f.dialog.open=false;f.document.hidden=false;await f.document.listeners.visibilitychange();assert.equal(f.calls.length,2);
});

test('Mac panel and weekly allowance keep hidden details idle and clear stale power claims',()=>{
 const {context}=fixture(),nodes={};
 function make(){
  return {children:[],dataset:{},classList:{toggle(){}},open:false,textContent:'',
   setAttribute(){},append(...items){this.children.push(...items);},replaceChildren(){this.children=[];}};
 }
 const el=id=>nodes[id]??=make();
 const app=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const ctx={el,document:{createElement:make},CompanionStatus:context.window.CompanionStatus,navigator:{onLine:true},
  currentStatus:{power:{closed_lid_enabled:true,source:'battery',battery_percent:19},usage:{weekly:[{id:'codex',remaining_percent:42}]}},
  statusError:'',shortTime:()=>''};
 vm.runInNewContext(app.slice(app.indexOf('function renderUsage()'),app.indexOf('resourceFlow=window.CompanionResources')),ctx);
 ctx.renderUsage();
 assert.equal(el('weekly-value').textContent,'42% left');assert.equal(el('usage-details').children.length,0);
 el('usage-dialog').open=true;ctx.renderUsage();
 assert.equal(el('usage-details').children[0].children[0].textContent,'42% remaining');
 const details=()=>{ctx.renderHostStatus();return el('host-details').children.map(item=>item.textContent).join(' ');};
 assert.match(details(),/19%.*operation is enabled/);
 ctx.statusError='Timed out';assert.doesNotMatch(details(),/operation is enabled/);
 ctx.statusError='';ctx.navigator.onLine=false;assert.match(details(),/unavailable/);
 ctx.navigator.onLine=true;assert.match(details(),/operation is enabled/);
 ctx.currentStatus=null;assert.match(details(),/unavailable/);
});
