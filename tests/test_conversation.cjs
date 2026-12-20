const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const scope={window:{},setTimeout,clearTimeout,Date};vm.runInNewContext(fs.readFileSync(__dirname+'/../web/conversation.js','utf8'),scope);const ui=scope.window.CompanionConversation;
test('accepted messages remain visible through saved-history lag and reconcile only by exact client identity',()=>{
 const r=ui.receipts();r.begin('chat','request','Same text',[{id:'photo'}]);assert.equal(r.list('chat')[0].state,'sending');
 r.settle('chat','request',{state:'sent',client_id:'client-one'});assert.equal(r.list('chat',[])[0].state,'accepted');
 assert.equal(r.list('other').length,0);assert.equal(r.list('chat',[{role:'user',client_id:'different',text:'Same text'}]).length,1);
 assert.equal(r.list('chat',[{role:'assistant',client_id:'client-one'}]).length,1);
 assert.equal(r.list('chat',[{role:'user',client_id:'client-one'}]).length,0);
});
test('queued, rejected and uncertain requests never masquerade as delivered conversation messages',()=>{
 const r=ui.receipts();for(const state of ['queued','unknown','rejected']){r.begin('chat','request','Draft');r.settle('chat','request',{state});assert.equal(r.list('chat').length,0);}
 r.begin('chat','request','Draft');r.remove('request');assert.equal(r.list('chat').length,0);
 r.begin('chat','request','Private draft');r.reset();assert.equal(r.list('chat').length,0);
});
test('working indicator requires a recent live active turn and disappears for stale, disconnected and idle states',()=>{
 const live={status:'working',turn_id:'turn',checked_at:1000};assert.equal(ui.working(live,true,2000),true);
 for(const [value,connected,now]of [[live,false,2000],[live,true,17000],[{...live,status:'idle'},true,2000],[{status:'working'},true,2000],[{...live,checked_at:30000},true,2000]])assert.equal(ui.working(value,connected,now),false);
});
test('polls do not overlap and schedule the next read after completion; hidden views are skipped',async()=>{
 let callback,reads=0,resolve,enabled=true,nextDelay=1500;const timers=[];
 const p=ui.poll({read:()=>{reads++;return new Promise(r=>resolve=r);},enabled:()=>enabled,delay:()=>nextDelay,setTimer:(fn,ms)=>{callback=fn;timers.push(ms);return timers.length;},clearTimer:()=>{}});
 const tick=callback();assert.equal(reads,1);assert.equal(timers.length,1);await callback();assert.equal(reads,1);resolve();await tick;assert.equal(timers.length,2);
 enabled=false;nextDelay=5000;await callback();assert.equal(reads,1);assert.equal(timers.at(-1),5000);p.stop();await callback();assert.equal(reads,1);
});
test('reopening follows the latest message through delayed image/layout growth while deliberate history scrolling stays put',()=>{
 const events={},frames=[],observers=[];let resize;const panel={clientHeight:300,scrollHeight:1000,scrollTop:700,children:[],addEventListener:(name,fn)=>events[name]=fn};
 class Resize{constructor(fn){resize=fn;}observe(){}disconnect(){}}
 class Mutation{constructor(fn){observers.push(fn);}observe(){}}
 const s=ui.scroller(panel,{frame:fn=>frames.push(fn),Resize,Mutation});function flush(){while(frames.length)frames.shift()();}
 flush();panel.clientHeight=0;events.scroll();assert.equal(s.following(),true);
 panel.clientHeight=300;panel.scrollTop=10;s.open();flush();assert.equal(panel.scrollTop,1000);
 panel.scrollHeight=1500;events.load();flush();assert.equal(panel.scrollTop,1500);
 panel.scrollTop=200;events.scroll();assert.equal(s.following(),false);panel.scrollHeight=1800;resize();flush();assert.equal(panel.scrollTop,200);
 s.open();events.wheel({deltaY:-10});flush();assert.equal(panel.scrollTop,200);
 s.open();flush();assert.equal(panel.scrollTop,1800);
});

test('read failures back off exponentially with bounded jitter and recover to the active cadence',async()=>{
 let callback,fail=true;const waits=[];
 const p=ui.poll({read:async()=>!fail,enabled:()=>true,delay:()=>750,random:()=>0,setTimer:(fn,ms)=>{callback=fn;waits.push(ms);return waits.length;},clearTimer:()=>{}});
 for(let i=0;i<9;i++)await callback();
 assert.deepEqual(waits.slice(1,6),[500,1000,2000,4000,8000]);assert.equal(waits.at(-1),15000);
 fail=false;await callback();assert.equal(waits.at(-1),750);p.stop();
});

test('wakeups coalesce during a read and paused/offline views create no timer after completion',async()=>{
 let callback,resolve,reads=0;const waits=[];
 const p=ui.poll({read:()=>{reads++;return new Promise(r=>resolve=r);},enabled:()=>true,delay:()=>1000,setTimer:(fn,ms)=>{callback=fn;waits.push(ms);return waits.length;},clearTimer:()=>{}});
 const first=callback();p.wake();p.wake();assert.equal(reads,1);resolve(true);await first;assert.equal(waits.at(-1),0);
 const second=callback();p.pause();const count=waits.length;resolve(true);await second;assert.equal(waits.length,count);
 p.wake();assert.equal(waits.at(-1),0);p.stop();
});

test('server Retry-After is a minimum delay even when a view is explicitly resumed',async()=>{
 let callback;const waits=[];
 const p=ui.poll({read:async()=>false,enabled:()=>true,delay:()=>750,retryAfter:()=>20000,random:()=>1,setTimer:(fn,ms)=>{callback=fn;waits.push(ms);return waits.length;},clearTimer:()=>{}});
 await callback();assert.equal(waits.at(-1),20000);p.wake();assert.equal(waits.at(-1),20000);p.stop();
});

test('accepted receipts in another chat retain exact identity without indefinitely blocking app reload',()=>{
 const receipts=ui.receipts();receipts.begin('A','request-A','Message');assert.equal(receipts.hasPending(),true);
 receipts.settle('A','request-A',{state:'sent',client_id:'client-A'});receipts.list('B',[]);
 assert.equal(receipts.hasPending(),false);assert.equal(receipts.list('A',[]).length,1);
 receipts.begin('B','request-B','Another message');assert.equal(receipts.hasPending(),true);
 receipts.settle('B','request-B',{state:'steered',client_id:'client-B'});assert.equal(receipts.hasPending(),false);
 receipts.list('A',[{role:'user',client_id:'different',text:'Message'}]);assert.equal(receipts.list('A').length,1);
 receipts.list('A',[{role:'user',client_id:'client-A'}]);assert.equal(receipts.list('A').length,0);
});

 test('a pending wake respects server cooldown and a cancelled callback cannot read while paused',async()=>{
 let callback,resolve,reads=0;const waits=[];
 const p=ui.poll({read:()=>{reads++;return new Promise(r=>resolve=r);},enabled:()=>true,delay:()=>750,retryAfter:()=>20000,setTimer:(fn,ms)=>{callback=fn;waits.push(ms);return waits.length;},clearTimer:()=>{}});
 const tick=callback();p.wake();resolve(true);await tick;assert.equal(waits.at(-1),20000);
 p.pause();await callback();assert.equal(reads,1);p.stop();
 });

test('connection confirmation polls fresh reads until loaded, without reopening the desktop',async()=>{
 let clock=0,reads=0;const waits=[];
 const outcome=await ui.waitForConnection({read:async()=>{reads++;return true;},isConnected:()=>reads===3,isCurrent:()=>true,now:()=>clock,sleep:async ms=>{waits.push(ms);clock+=ms;},random:()=>1});
 assert.equal(outcome,'connected');assert.equal(reads,3);assert.deepEqual(waits,[500,1000]);
});
test('connection confirmation has a bounded deadline and cannot confirm stale reads',async()=>{
 let clock=0,reads=0;const waits=[];
 const outcome=await ui.waitForConnection({read:async()=>{reads++;return false;},isConnected:()=>true,isCurrent:()=>true,now:()=>clock,sleep:async ms=>{waits.push(ms);clock+=ms;},random:()=>1,timeout:3200});
 assert.equal(outcome,'timeout');assert.equal(clock,3200);assert.equal(reads,3);assert.ok(waits.every(ms=>ms<=2000));
});
test('changing chat or browser session cancels connection confirmation before another read',async()=>{
 let current=true,reads=0;
 const outcome=await ui.waitForConnection({read:async()=>{reads++;current=false;return true;},isConnected:()=>true,isCurrent:()=>current,now:()=>0,sleep:async()=>assert.fail('cancelled wait must not sleep')});
 assert.equal(outcome,'cancelled');assert.equal(reads,1);
});
test('composer automatically queues during work and sends when idle without offering steering',()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 assert.doesNotMatch(fs.readFileSync(__dirname+'/../web/index.html','utf8'),/mode-steer|mode-queue|Steer/);
 const start=source.indexOf("  const live=selectedData?.control?.live||{}");
 const fragment=source.slice(start,source.indexOf("  el('connect-chat').hidden",start));
 for(const [live,working,label] of [
  [{send_now:true},false,'Send message'],[{},false,'Send via Mac queue'],
  [{stage:'listener_refused'},true,'Queue follow-up'],[{steer:true,execution:{status:'working'}},true,'Queue follow-up']]){
  const send={setAttribute(k,v){this[k]=v;},querySelector:()=>({})},status={classList:{toggle(){}}};
  const ctx={el:id=>({'send':send,'control-status':status})[id],available:true,connected:true,sending:false,
   input:{value:'Draft'},photoCount:0,uploading:0,commandAttempts:new Map(),selected:'chat',
   selectedData:{control:{live,queue_and_open:true}},workingChat:()=>working,deliveryMode:'queue'};
  vm.runInNewContext(fragment,ctx);
  assert.equal(send['aria-label'],label);assert.equal(send.disabled,false);
  assert.doesNotMatch(status.textContent,/steer/i);
  if(working)assert.match(status.textContent,/current reply/);
 }
});

test('manual sync lives in Chat options and reflects owner connection and pending feedback',()=>{
 const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');assert.match(html.match(/<dialog id="chat-actions-dialog".*?<\/dialog>/s)[0],/id="connect-chat"/);assert.equal(html.slice(0,html.indexOf('<dialog id="chat-actions-dialog"')).includes('id="connect-chat"'),false);
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const fragment=source.slice(source.indexOf("  el('connect-chat').hidden="),source.indexOf('  const model=live.model'));
 for(const [live,pending,available,connected,showConnect,showOpen]of [
  [{connected:true,execution:{status:'unknown'}},false,true,true,false,false],
  [{connected:false},true,true,true,true,false],[{connected:false},false,true,true,true,false],
  [{stage:'listener_refused'},true,true,true,true,false],[{stage:'listener_refused'},false,true,true,true,false],
  [{stage:'listener_refused'},false,false,true,false,false],[{stage:'listener_refused'},false,true,false,false,false]]){
  const button={setAttribute(name,value){this[name]=value;}},menu={};
  vm.runInNewContext(fragment,{el:id=>id==='connect-chat'?button:menu,available,connected,refused:live.stage==='listener_refused',live,connectingChat:pending,sending:false});
  assert.equal(button.hidden,!showConnect);
  assert.equal(button.disabled,pending);assert.equal(button['aria-busy'],String(pending));
  if(showConnect)assert.match(button.textContent,pending?/Syncing/:/Sync with Mac/);
 }

});

test('Connect opens the exact chat once and waits for verified connection; an uncertain open is never replayed',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const fragment=source.slice(source.indexOf("el('connect-chat').addEventListener('click'"),source.indexOf('\nif(window.CompanionUpdates)'));
 for(const fail of [false,true]){
  let click,posts=0,reads=0,clock=0;const messages=[];
  const ctx={el:()=>({addEventListener(_,fn){click=fn;}}),readRetryAt:0,desktopOpenRequest:null,followDesktopSelection:false,document:{body:{classList:{contains:()=>false}}},selected:'chat-A',selectionVersion:4,authVersion:2,connectingChat:false,csrf:'test',selectedData:{control:{live:{connected:false}}},updateComposer(){},showCommandResult:message=>messages.push(message),
   api:async(path,options)=>{if(!options){assert.equal(path,'/api/chat/connection?id=chat-A');return ++reads===2?{connected:true}:{connected:false,stage:'listener_refused'};}posts++;assert.equal(path,'/api/chat/connect');assert.equal(JSON.parse(options.body).thread_id,'chat-A');if(fail)throw Error('Open acknowledgement lost');return {message:'Opening'};},
   refreshChat:async fresh=>{assert.equal(fresh,true);ctx.selectedData.control.live.connected=true;return true;},
   CompanionConversation:{waitForConnection:options=>ui.waitForConnection({...options,now:()=>clock,sleep:async ms=>clock+=ms})}};
  vm.runInNewContext(fragment,ctx);await click();assert.equal(posts,1);assert.equal(ctx.connectingChat,false);
  if(fail){assert.equal(reads,0);assert.match(messages.at(-1),/acknowledgement lost/);}
  else{assert.equal(reads,2);assert.equal(messages.at(-1),'Synced with Mac.');}
 }
});

test('persistent refusal leaves Sync and queue available without repeating the open',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const start=source.indexOf("el('connect-chat').addEventListener('click'"),fragment=source.slice(start,source.indexOf('\nif(window.CompanionUpdates)',start));
 let click;const calls=[],messages=[];
 const ctx={el:()=>({addEventListener(_,fn){click=fn;}}),readRetryAt:0,desktopOpenRequest:null,followDesktopSelection:true,
  document:{body:{classList:{contains:()=>false}}},selected:'A',selectionVersion:1,authVersion:1,connectingChat:false,
  csrf:'test',conversationRevision:'old',selectedData:{control:{available:true,live:{connected:false,send_now:true}}},updateComposer(){},
  refreshChat:async()=>true,showCommandResult:m=>messages.push(m),CompanionConversation:{...ui,waitForConnection:async options=>{await options.read();assert.equal(options.isCurrent(),true);return 'timeout';}},
  api:async(path)=>{calls.push(path);return path==='/api/chat/connect'?{state:'opening',message:'Opening'}:{connected:false,stage:'listener_refused'};}};
 vm.runInNewContext(fragment,ctx);await click();
 assert.deepEqual(calls,['/api/chat/connect','/api/chat/connection?id=A']);
 assert.equal(ctx.selectedData.control.live.stage,'listener_refused');assert.equal(ctx.selectedData.control.live.send_now,false);
 assert.equal(ctx.selectedData.control.available,true);assert.equal(ctx.followDesktopSelection,false);assert.equal(ctx.conversationRevision,'');
 assert.match(messages.at(-1),/controls are still offline/);
});

test('connection confirmation respects server cooldown without exceeding its confirmation window',async()=>{
 let clock=0,reads=0;
 const outcome=await ui.waitForConnection({read:async()=>{reads++;return false;},isConnected:()=>false,isCurrent:()=>true,retryAfter:()=>60000,now:()=>clock,sleep:async ms=>clock+=ms});
 assert.equal(outcome,'timeout');assert.equal(reads,1);assert.equal(clock,15000);
});

test('explicit navigation follows a confirmed connection once and ignores stale or read-only selections',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const fragment=source.slice(source.indexOf('async function openSelectedChat'),source.indexOf('async function selectChat'));
 const ctx={selected:'A',selectionVersion:1,authVersion:1,connected:true,followDesktopSelection:false,
   selectedData:{control:{available:true,live:{connected:false}}},document:{body:{classList:{contains:()=>false}}}};
 const opens=[];ctx.connectChat=async()=>opens.push(ctx.selected);
 ctx.selectChat=async id=>{ctx.selected=id;ctx.selectionVersion++;return true;};
 vm.runInNewContext(fragment,ctx);
 await ctx.openSelectedChat('B');assert.deepEqual(opens,[]);
 ctx.followDesktopSelection=true;await ctx.openSelectedChat('A');await ctx.openSelectedChat('A');assert.deepEqual(opens,['A']);
 ctx.selectedData.control.live.stage='listener_refused';await ctx.openSelectedChat('refused');assert.deepEqual(opens,['A']);
 delete ctx.selectedData.control.live.stage;ctx.selectedData.control.live.connected=true;await ctx.openSelectedChat('B');assert.deepEqual(opens,['A']);
 ctx.selectedData.control.live.connected=false;ctx.selectedData.archived=true;await ctx.openSelectedChat('C');assert.deepEqual(opens,['A']);
 ctx.selectedData.archived=false;let finish;ctx.selectChat=id=>{ctx.selected=id;ctx.selectionVersion++;return new Promise(r=>finish=r);};
 const pending=ctx.openSelectedChat('D');ctx.selectionVersion++;finish(true);await pending;assert.deepEqual(opens,['A']);
 assert.ok(source.includes("button.addEventListener('click',()=>openSelectedChat(chat.id))"));
});

test('a slow desktop open settles before the most recent selection opens; superseded selections are skipped',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const fragment=source.slice(source.indexOf("el('connect-chat').addEventListener('click'"),source.indexOf('\nif(window.CompanionUpdates)'));
 const opened=[];let finishFirst;
 const ctx={el:()=>({addEventListener(){}}),desktopOpenRequest:null,followDesktopSelection:true,
   document:{body:{classList:{contains:()=>false}}},selected:'A',selectionVersion:1,authVersion:1,connectingChat:false,
   csrf:'test',readRetryAt:0,selectedData:{control:{live:{connected:true}}},updateComposer(){},showCommandResult(){},
   refreshChat:async()=>true,api:(_url,opts)=>{const id=JSON.parse(opts.body).thread_id;opened.push(id);
     return id==='A'?new Promise(r=>finishFirst=r):Promise.resolve({message:'Opened'});},
   CompanionConversation:{waitForConnection:async()=>'connected'}};
 vm.runInNewContext(fragment,ctx);
 const a=ctx.connectChat();
 ctx.selected='B';ctx.selectionVersion++;ctx.connectingChat=false;const b=ctx.connectChat();
 ctx.selected='C';ctx.selectionVersion++;ctx.connectingChat=false;const c=ctx.connectChat();
 assert.deepEqual(opened,['A']);finishFirst({message:'Opened'});await Promise.all([a,b,c]);
 assert.deepEqual(opened,['A','C']);assert.equal(ctx.desktopOpenRequest,null);assert.equal(ctx.connectingChat,false);
});

test('reload restores a pending send for a receipt check only within the same pairing',()=>{
 const data=new Map();scope.sessionStorage={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)};
 const first=ui.draftMap('attempts');first.bind('pair-a');first.set('chat',{id:'one',message:'hello'});
 const next=ui.draftMap('attempts');next.bind('pair-a');
 assert.equal(next.get('chat').id,'one');assert.equal(next.get('chat').retrying,true);
 next.bind('pair-b');assert.equal(next.size,0);assert.equal(data.size,0);
});

test('authoritative history drops withdrawn items and reconciles aliases without merging repeated text',()=>{
 const row=(id,ordinal,client_id)=>({id,ordinal,client_id,role:'user',text:'same'});
 const map=new Map([['old',row('old',1,'first')],['stale',row('stale',4,'second')],['alias',row('alias',2,'third')]]);
 ui.replaceWindow(map,{next_before:3,messages:[row('canonical',3,'third'),row('again',5,'fourth')]},true);
 assert.deepEqual([...map.keys()],['old','canonical','again']);
 ui.replaceWindow(map,{next_before:null,messages:[]},true);assert.equal(map.size,0);
});

test('the Working filter can distinguish saved in-progress history and a fresh desktop observation',()=>{
 const saved={status:'inProgress'};
 assert.equal(ui.status(saved,{status:'unknown',checked_at:1000},true,2000),'recordedWorking');
 assert.equal(ui.status(saved,{status:'idle',checked_at:1000},true,2000),'idle');
 assert.equal(ui.status(saved,{status:'idle',checked_at:1000},true,32000),'recordedWorking');
 assert.equal(ui.status({status:'completed'},null,false),'completed');
});

test('idle sends appear inline until the exact native message arrives',()=>{
 const pending={id:'queue-a',client_id:'client-a',text:'Same text'},answer={id:'answer',answer:true};
 const data={pending_instructions:[pending,answer],messages:[{role:'user',client_id:'other',text:'Same text'}]};
 let view=ui.queueView(data,false);
 assert.equal(view.waiting[0],pending);assert.equal(view.queued[0],answer);
 assert.equal(ui.queueView(data,true).queued.length,2);
 data.messages.push({role:'user',client_id:'client-a'});
 view=ui.queueView(data,false);
 assert.equal(view.waiting.length,0);assert.equal(view.queued.length,1);
});

test('pickup keeps one bubble across a queue-to-history gap and reconciles by client ID',()=>{
 const r=ui.receipts(),empty={messages:[],pending_instructions:[]};
 r.begin('chat','id','Draft',[],1);r.settle('chat','id',{state:'queued',queue_item_id:'queue-a'},4);
 r.observed('chat',4,empty);assert.equal(r.list('chat')[0].state,'waiting');
 const queue={id:'queue-a',client_id:'client-a',text:'Edited'};
 r.observed('chat',5,{messages:[],pending_instructions:[queue]});
 assert.equal(r.list('chat')[0].text,'Edited');
 assert.equal(ui.queueView({messages:[],pending_instructions:[queue]},true,r.list('chat')).waiting.length,1);
 r.observed('chat',6,empty,1000);assert.equal(r.list('chat')[0].state,'syncing');
 const history=[{role:'user',client_id:'other',id:'other',text:'Edited'}];
 r.observed('chat',7,{messages:history},2000);assert.equal(r.list('chat',history).length,1);
 history.push({role:'user',client_id:'client-a',id:'actual'});assert.equal(r.list('chat',history).length,0);
});
test('deleted queues leave no permanent delivery receipt, including after edits on another device',()=>{
 const r=ui.receipts(),empty={messages:[]};
 for(const id of ['local','remote','old-server']){
  r.begin('chat',id,'Text',[],1);r.settle('chat',id,{state:'queued',queue_item_id:id},3);
 }
 r.withdrawn('other','local');assert.equal(r.list('chat').length,3);
 r.withdrawn('chat','local');assert.equal(r.list('chat').length,2);
 r.observed('chat',4,empty,100);r.observed('chat',5,empty,15100);assert.equal(r.list('chat').length,0);
 r.begin('chat','legacy','Text',[],1);r.settle('chat','legacy',{state:'queued',queue_item_id:'q'},4);
 r.observed('chat',5,{messages:[{role:'user',id:'new'}]},100);assert.equal(r.list('chat').length,0);
});

test('Details refreshes a renamed project and live model without replacing unchanged panels', () => {
  class Element {
    constructor() { this.children = []; this.dataset = {}; this.scrollTop = 0; this.textContent = ''; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    querySelectorAll() { return []; }
  }
  const nodes = new Map();
  const context = {
    el(id) { if (!nodes.has(id)) nodes.set(id, new Element()); return nodes.get(id); },
    document: {createElement: () => new Element()},
    panelSignature: '', activeView: 'details', currentStatus: {}, projects: [{id:'p1', name:'Old project'}]
  };
  const source = fs.readFileSync(__dirname + '/../web/app.js', 'utf8');
  vm.runInNewContext(source.slice(source.indexOf('function renderPanels('), source.indexOf('async function openSelectedChat(')), context);
  const data = {id:'chat', title:'Original title', project_keys:['p1'], control:{live:{model:'first'}}};
  const details = context.el('details-panel');
  const fieldValues = () => details.children.flatMap(child => child.children.map(field => field.textContent));
  context.renderPanels(data);
  assert.ok(fieldValues().includes('Old project'));
  const initialChildren = details.children;
  context.renderPanels(data);
  assert.equal(details.children, initialChildren);
  context.projects[0].name = 'New project';
  context.renderPanels(data);
  assert.ok(fieldValues().includes('New project'));
  data.control.live.model = 'second';
  context.renderPanels(data);
  assert.ok(fieldValues().includes('second'));
  data.title = 'Renamed chat';
  context.renderPanels(data);
  assert.ok(fieldValues().includes('Renamed chat'));
  data.changes = [
    {path:'generated.txt',status:'completed',diff:'',truncated:true},
    {path:'empty.txt',status:'completed',diff:'',truncated:false},
    {path:'normal.txt',status:'completed',diff:'+ ok',truncated:true}
  ];
  context.renderPanels(data);
  const fileCards=context.el('changes-panel').children.filter(item=>item.dataset.path);
  const lines=node=>[node.textContent,...node.children.flatMap(lines)].join(' ');
  assert.match(lines(fileCards[0]),/Preview unavailable.*Mac/);
  assert.doesNotMatch(lines(fileCards[0]),/No patch text/);
  assert.match(lines(fileCards[1]),/No patch text recorded/);
  assert.match(lines(fileCards[2]),/\+ ok.*shortened/);
});

test('message times keep the local date at rollover and show only recorded precision', () => {
  const first=new Date(2026,11,3,23,59,7).getTime(), second=first+5000;
  const format=(t,seconds)=>new Date(t).toLocaleString([],{
    month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',...(seconds?{second:'2-digit'}:{})
  });
  for(const t of [first,second,first+60000])assert.equal(ui.messageTime(t),format(t,true));
  assert.notEqual(ui.messageTime(first),ui.messageTime(second));
  assert.equal(ui.messageTime(first,'minute'),format(first,false));
  for(const t of [null,0,NaN,Infinity])assert.equal(ui.messageTime(t),'Time unavailable');
  assert.equal(ui.messageTime(first,'unknown'),'Time unavailable');
});

function networkFixture(fetch){
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8'),timers=[];
 const ctx={fetch,authVersion:1,readRetryAt:0,loadedBuild:'fixture',AbortController,TypeError,DOMException,
  document:{hidden:false},navigator:{onLine:true},clearTimeout(){},
  setTimeout(fn,ms){timers.push(ms);if(ms<1000)queueMicrotask(fn);},
  lockScreen(){ctx.authVersion++;}};
 vm.runInNewContext(source.slice(source.indexOf('const refreshReads='),source.indexOf('function lockScreen(')),ctx);
 return {ctx,timers};
}
function reply(status,body={},retry=null){
 return {status,ok:status===200,headers:{get:name=>name==='Retry-After'?retry:null},json:async()=>body};
}
test('one short retry recovers a dropped or failed gateway read under the original timeout',async()=>{
 for(const path of ['/api/chat?id=A','/api/chats?limit=40','/api/status','/api/auth/status']){
  for(const error of [502,504,530,'reset']){
   const calls=[];
   const {ctx,timers}=networkFixture(async(url,opts)=>{
    calls.push({url,opts});
    if(calls.length===1){if(error==='reset')throw new TypeError('reset');return reply(error);}
    return reply(200,{title:'Recovered'});
   });
   const data=await ctx.api(path,{headers:{'If-None-Match':'saved'}});
   assert.equal(data.title,'Recovered');assert.equal(calls.length,2);
   assert.equal(calls[0].opts.signal,calls[1].opts.signal);
   assert.equal(calls[1].opts.headers['If-None-Match'],'saved');
   assert.equal(timers[0],8000);assert.ok(timers[1]>0&&timers[1]<500);
  }
 }
});
test('no additional attempt for writes, authentication errors, busy servers or changed sessions',async()=>{
 for(const [status,path,options,change] of [[502,'/api/command',{method:'POST'}],[502,'/api/chat?id=A',{method:'POST'}],
  [502,'/api/chat/connection?id=A'],[401,'/api/status'],[429,'/api/status'],[503,'/api/status'],
  [502,'/api/status',{},'hidden'],[502,'/api/status',{},'offline'],[502,'/api/status',{},'auth'],[502,'/api/status',{},'timeout']]){
  let calls=0;
  const {ctx}=networkFixture(async()=>{
   calls++;
   if(change==='auth')ctx.authVersion++;
   if(change==='hidden')ctx.document.hidden=true;
   if(change==='offline')ctx.navigator.onLine=false;
   return reply(status,{auth_required:status===401},change==='timeout'?'5':null);
  });
  await assert.rejects(ctx.api(path,options));assert.equal(calls,1);
 }
});
test('a second gateway failure returns to normal polling and a concurrent rate limit cannot be shortened',async()=>{
 let calls=0;
 const {ctx}=networkFixture(async()=>{calls++;return reply(502);});
 await assert.rejects(ctx.api('/api/status'));assert.equal(calls,2);
 ctx.readRetryAt=Date.now()+15000;const deadline=ctx.readRetryAt;
 ctx.fetch=async()=>reply(503,{},'1');await assert.rejects(ctx.api('/api/status'));
 assert.equal(ctx.readRetryAt,deadline);
 ctx.fetch=async()=>reply(503);await assert.rejects(ctx.api('/api/status'));
 assert.equal(ctx.readRetryAt,deadline);
});

function installChatStatus(ctx,source){
 const badge=()=>({
  dataset:{},label:{},use:{setAttribute(name,value){this[name]=value;}},
  get textContent(){return this.label.textContent;},
  querySelector(selector){return selector==='use'?this.use:this.label;},
  cloneNode(){return Object.assign(badge(),{dataset:{...this.dataset},label:{...this.label},use:{...this.use},title:this.title});}
 });
 ctx.el('chat-status-template').content={firstElementChild:badge()};
 for(const id of ['activity','mobile-state','mobile-activity']){
  ctx.el(id).replaceChildren=function(...parts){
   this.firstElementChild=parts.find(item=>typeof item!=='string');
   this.textContent=parts.map(item=>typeof item==='string'?item:item.textContent).join('');
  };
 }
 vm.runInNewContext(source.slice(source.indexOf('function chatStatusBadge('),source.indexOf('function chatCard(')),ctx);
}

test('unchanged transcripts still switch between confirmed and saved work in all three status lines',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const nodes={'mobile-state':{dataset:{}}},lines=['mobile-state','activity','mobile-activity'];
 let checked=Date.now()-45000;
 const ctx={currentStatus:null,CompanionConversation:ui,el:id=>nodes[id]??={},api:async()=>({unchanged:true,checked_at:checked}),
  document:{body:{classList:{contains:()=>false}}},deliveryReceipts:ui.receipts(),selected:'A',connected:true,csrf:'test',
  selectedData:{id:'A',messages:[],waitingForPickup:[],activityView:{time:'10 AM',queued:0},last_recorded_turn:{status:'inProgress'},
    control:{live:{connected:true,execution:{status:'working',turn_id:'turn'}}}},
  selectionVersion:1,chatRequestVersion:1,conversationRevision:'unchanged',conversationNeedsScroll:false,renderQuestions(){},renderMessages(){}};
 installChatStatus(ctx,source);
 vm.runInNewContext(source.slice(source.indexOf('function displayQuestions('),source.indexOf('function renderQuestions(){'))+
    source.slice(source.indexOf('function renderChatActivity('),source.indexOf('function markChatStale(')),ctx);
 const verify=async(kind,icon,label)=>{
  assert.equal(await ctx.readCurrentChat(),true);
  for(const id of lines){
   const node=nodes[id],badge=node.firstElementChild;
   assert.equal(badge.dataset.state,kind);
   assert.equal(badge.use.href,'#status-'+icon);
   assert.equal(node.textContent,id==='mobile-state'?label:'Synced with Mac · '+label+' · 10 AM');
  }
 };
 await verify('recordedWorking','history','Last seen working');
 assert.match(nodes.activity.firstElementChild.title,/Live confirmation is pending/);
 checked=Date.now();
 await verify('working','working','In progress');
 const same=nodes['mobile-state'].firstElementChild;
 await verify('working','working','In progress');
 assert.equal(nodes['mobile-state'].firstElementChild,same);
 checked-=45000;
 await verify('recordedWorking','history','Last seen working');
});

test('offline cancels an old chat refresh, keeps the draft and lets the outstanding send settle',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 let resolveChat,resolveSend,pauses=0,composerAvailable=true;
 const {ctx}=networkFixture((url,opts)=>new Promise(resolve=>{
  if(opts.method==='POST')resolveSend=resolve;else resolveChat=resolve;
 }));
 const nodes={instruction:{value:'draft text'},'mobile-state':{dataset:{state:'working'}}};
 Object.assign(ctx,{connected:true,selected:'A',selectedData:{control:{available:true,live:{connected:true}}},
  chatRequestVersion:5,selectionVersion:1,conversationRevision:'saved',displayedRevision:'rev',currentStatus:{execution:{}},
  el:id=>nodes[id]??={},renderPanels(){},renderQuestions(){},renderApprovals(){},updateOtherRequests(){},renderMessages(){},showNotice(){},
  updateComposer(){composerAvailable=ctx.connected&&ctx.selectedData.control.available;},pauseReads(){pauses++;}});
 ctx.document.body={classList:{contains:()=>false,toggle(){}}};
 installChatStatus(ctx,source);
 vm.runInNewContext(source.slice(source.indexOf('async function readCurrentChat('),source.indexOf('async function refreshAll('))+
  source.slice(source.indexOf('function goOffline('),source.indexOf("window.addEventListener('offline'")),ctx);
 const pending=ctx.readCurrentChat(),delivery=ctx.api('/api/command',{method:'POST'});
 ctx.goOffline();
 assert.equal(nodes['mobile-state'].dataset.state,'offline');
 assert.equal(nodes['mobile-activity'].textContent,'Reconnecting · showing the last saved update');
 assert.equal(nodes.connection.textContent,'Disconnected');assert.equal(nodes['new-chat'].disabled,true);
 assert.equal(pauses,1);assert.equal(composerAvailable,false);assert.equal(ctx.selectedData.control.live.connected,false);
 assert.equal(ctx.conversationRevision,'');assert.equal(ctx.displayedRevision,null);assert.equal(nodes.instruction.value,'draft text');
 resolveChat(reply(304));resolveSend(reply(200,{state:'sent'}));
 await pending;assert.equal((await delivery).state,'sent');
 assert.equal(ctx.connected,false);assert.equal(composerAvailable,false);assert.equal(vm.runInNewContext('refreshReads.size',ctx),0);
});
test('authentication change while waiting for a retry cancels the second read',async()=>{
 let calls=0;
 const {ctx}=networkFixture(async()=>{calls++;return reply(502);});
 ctx.setTimeout=(fn,ms)=>{if(ms<500){ctx.authVersion++;fn();}};
 await assert.rejects(ctx.api('/api/status'),/session changed/);assert.equal(calls,1);
});
test('a sustained outage spends one fast retry per endpoint and rearms only after a good read',async()=>{
 let calls=0,status=502;
 const {ctx}=networkFixture(async()=>{calls++;return reply(status);});
 const read=()=>ctx.api('/api/chat?id=A');
 await assert.rejects(read());await assert.rejects(read());assert.equal(calls,3);
 await assert.rejects(ctx.api('/api/status'));assert.equal(calls,5);
 status=304;assert.equal((await read()).unchanged,true);
 status=502;await assert.rejects(read());assert.equal(calls,8);
 status=200;await read();
 status=502;await assert.rejects(read());assert.equal(calls,11);
});
test('workspace success leaves the selected chat retry visible until chat recovery',()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8'),nodes={'mobile-state':{dataset:{}}};
 const ctx={chatWarning:null,el:id=>nodes[id]??={},selected:'A',selectedData:null,currentStatus:null,renderQuestions(){},
  renderMessages(){},updateComposer(){},document:{body:{classList:{contains:()=>false}}}};
 installChatStatus(ctx,source);
 vm.runInNewContext(source.slice(source.indexOf('function showNotice('),source.indexOf('function updateComposer('))+
  source.slice(source.indexOf('function markChatStale('),source.indexOf('function showHistoryConnection(')),ctx);
 ctx.markChatStale('A','Service interrupted');
 ctx.showNotice('');
 assert.equal(nodes.notice.hidden,false);assert.match(nodes['notice-text'].textContent,/Service interrupted/);
 ctx.selected='B';ctx.showNotice('');assert.equal(nodes.notice.hidden,true);
});

test('a draft prepares only an empty queue client, never its contents or a retry',async()=>{
 const source=fs.readFileSync(__dirname+'/../web/app.js','utf8'),requests=[];
 const input={value:'Private draft',addEventListener(_,fn){this.type=fn;}};
 const ctx={el:()=>input,selected:'chat',drafts:new Map(),updateComposer(){},connected:true,selectedData:{control:{available:true}},
  deliveryMode:'queue',commandAttempts:new Map(),post:async(...args)=>{requests.push(args);throw Error('optional');}};
 vm.runInNewContext(source.slice(source.indexOf('let nextQueuePreparation'),source.indexOf('el("instruction").addEventListener("keydown"')),ctx);
 for(const change of [{connected:false},{connected:true,deliveryMode:'send'}]){
  Object.assign(ctx,change);input.type();
 }
 ctx.deliveryMode='queue_and_open';ctx.commandAttempts.set('chat',{retrying:true});input.type();
 ctx.commandAttempts.clear();input.value='  ';input.type();
 assert.equal(requests.length,0);
 input.value='Private draft';input.type();input.type();
 assert.equal(ctx.drafts.get('chat'),input.value);
 assert.equal(JSON.stringify(requests),'[["/api/command/prepare",{}]]');
});
test('saved questions distinguish missing, partial and complete Mac receipts',()=>{
 assert.equal(ui.answerReceipt({question_total:2}),'');
 assert.equal(ui.answerReceipt({question_total:2,answered_questions:[2]}),'✓ Mac received reply for question 2');
 assert.equal(ui.answerReceipt({question_total:3,answered_questions:[1,3]}),'✓ Mac received replies for questions 1, 3');
 assert.equal(ui.answerReceipt({question_total:2,answered_questions:[1,2]}),'✓ 2 replies received on Mac');
 assert.equal(ui.answerReceipt({question_total:1,answered_questions:[1]}),'✓ Reply received on Mac');
});

const appSource=fs.readFileSync(__dirname+'/../web/app.js','utf8');
function navigationFixture({length=2,back=()=>{}}={}){
 const classes=new Set(['chat-open']),nodes={},timers=[],urls=[];
 const state={view:'chat',id:'A',companion:true,fromList:true};
 const ctx={selected:'A',URL,location:{href:'https://phone.example/?embedded=1&chat=A'},
  history:{length,state,back,replaceState(next,_,url){this.state=next;urls.push(url);}},
  el:id=>nodes[id]??={},document:{body:{classList:{add:n=>classes.add(n),remove:n=>classes.delete(n),contains:n=>classes.has(n)}}},
  setTimeout:fn=>timers.push(fn),renderChats(){},cancelConversationReads(){}};
 vm.runInNewContext(appSource.slice(appSource.indexOf('function showList()'),appSource.indexOf('function newChatProject()')),ctx);
 ctx.backToChats();
 assert.equal(classes.has('chat-open'),false);assert.equal(classes.has('home-open'),true);
 return {ctx,timers,urls};
}
test('Chats returns immediately even if traversal stalls, throws or has no previous entry',()=>{
 const stalled=navigationFixture();
 assert.equal(stalled.urls.length,0);stalled.timers[0]();
 assert.deepEqual(stalled.urls,['/?embedded=1']);
 assert.deepEqual(navigationFixture({back(){throw Error('restricted');}}).urls,['/?embedded=1']);
 let called=false;
 assert.deepEqual(navigationFixture({length:1,back(){called=true;}}).urls,['/?embedded=1']);
 assert.equal(called,false);
});
test('browser navigation back to the inbox dismisses chat-specific sheets',()=>{
 const {ctx}=navigationFixture();
 for(const id of ['file-sheet','chat-actions-dialog','questions-dialog','approvals-dialog']){
  const sheet=ctx.el(id);
  sheet.open=true;sheet.close=()=>{sheet.open=false;};
  ctx.showList();
  assert.equal(sheet.open,false);
 }
});
test('the navigation fallback leaves a newer history entry alone',()=>{
 const {ctx,timers,urls}=navigationFixture();
 ctx.history.state={view:'chat',id:'B'};
 timers[0]();assert.deepEqual(urls,[]);
});
test('leaving a chat cancels its pending poll without losing sends or workspace reads',async()=>{
 const pending=[];
 const {ctx}=networkFixture((path,{signal})=>new Promise(resolve=>pending.push({signal,resolve})));
 ctx.chatRequestVersion=10;ctx.chatRefreshPromise={};
 const poll=ctx.api('/api/chat?id=A'),send=ctx.api('/api/command',{method:'POST'}),list=ctx.api('/api/chats');
 ctx.cancelConversationReads();
 assert.equal(ctx.chatRequestVersion,11);assert.equal(ctx.chatRefreshPromise,null);
 assert.deepEqual(pending.map(p=>p.signal.aborted),[true,false,false]);
 for(const p of pending)p.resolve(reply(200,{ok:true}));
 await assert.rejects(poll);assert.equal((await send).ok,true);assert.equal((await list).ok,true);
});
test('phone history reveals cached batches before paging the Mac and preserves a reader’s anchor',async()=>{
 const map=new Map(),requests=[];
 const messages=(start,count)=>Array.from({length:count},(_,i)=>({id:String(start+i),ordinal:start+i}));
 const ctx={messageMap:map,selected:'A',selectionVersion:1,loadedEarlier:false,loadingEarlier:false,nextBefore:120,
  selectedData:null,CompanionConversation:ui,conversationScroll:{pause(){},following:()=>true},
  renderMessages(){},api:async url=>{requests.push(url);return {messages:messages(0,120),next_before:null};}};
 vm.runInNewContext(appSource.slice(appSource.indexOf('const phonePageSize='),appSource.indexOf('function renderMessages('))+
  appSource.slice(appSource.indexOf('async function loadEarlier('),appSource.indexOf('async function refreshChat('))+
  'visibleMessageCount=phonePageSize;this.visible=()=>orderedMessages().slice(-visibleMessageCount);',ctx);
 ctx.updateMessageWindow({messages:messages(120,120),next_before:120});
 assert.equal(ctx.visible().length,24);assert.equal(ctx.visible()[0].ordinal,216);
 ctx.updateMessageWindow({messages:messages(121,120),next_before:121});
 assert.equal(ctx.visible().length,24);assert.equal(ctx.visible()[0].ordinal,217);
 await ctx.loadEarlier();assert.equal(ctx.visible().length,48);
 ctx.updateMessageWindow({messages:messages(120,121),next_before:120});
 assert.equal(ctx.visible()[0].ordinal,193);
 for(let i=0;i<4;i++)await ctx.loadEarlier();
 assert.equal(requests.length,0);
 await ctx.loadEarlier();assert.equal(requests.length,1);
 for(let i=0;i<4;i++)await ctx.loadEarlier();
 assert.equal(ctx.visible().length,241);assert.equal(ctx.visible()[0].ordinal,0);
});
test('only progress leading directly to a saved final answer is grouped',()=>{
 const progress={id:'p',phase:'commentary',text:'Reading the details.',role:'assistant'};
 const final={id:'f',phase:'final_answer',text:'Finished',role:'assistant'};
 const groups=ui.progressGroups([progress,{...progress,id:'p2'},final]);
 assert.equal(groups.size,2);
 assert.equal(groups.get('p').count,2);
 assert.equal(groups.get('p2').key,'f');
 for(const end of [null,{...final,role:'user'},{...final,phase:''},{...final,text:''}]){
  assert.equal(ui.progressGroups([progress,...(end?[end]:[])]).size,0);
 }
});
test('questions, links, attachments and code stay visible in completed replies',()=>{
 const progress={id:'1',phase:'commentary',text:'Checking',role:'assistant'};
 const final={id:'2',phase:'final_answer',text:'Done',role:'assistant'};
 for(const fields of [{question_total:1},{photos:[{}]},{text:'Are you ready?'},{text:'[See](/image.jpg)'},{text:'https://example.org'},{text:'```sh\nls\n```'}]){
  assert.equal(ui.progressGroups([{...progress,...fields},final]).size,0);
 }
});

test('latest messages only appears away from the end with room above the composer',()=>{
 const panel={clientHeight:600,scrollHeight:1000,scrollTop:400};
 assert.equal(ui.showJump(panel),false);
 panel.scrollTop=261;assert.equal(ui.showJump(panel),false);
 panel.scrollTop=260;assert.equal(ui.showJump(panel),true);
 panel.clientHeight=63;assert.equal(ui.showJump(panel),false);
 panel.clientHeight=0;assert.equal(ui.showJump(panel),false);
 panel.clientHeight=640;panel.scrollHeight=500;panel.scrollTop=0;assert.equal(ui.showJump(panel),false);
});

test('inbox dates switch from time to day at local midnight and retain old years',()=>{
 const date=new Date(2026,11,17,23,59),stamp=date.getTime();
 assert.equal(ui.inboxTime(stamp,date),date.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'}));
 assert.equal(ui.inboxTime(stamp,new Date(2026,11,18)),date.toLocaleDateString([],{month:'short',day:'numeric'}));
 assert.equal(ui.inboxTime(stamp,new Date(2027,0,1)),date.toLocaleDateString([],{month:'short',day:'numeric',year:'numeric'}));
 for(const value of [null,0,-1,NaN,1e20])assert.equal(ui.inboxTime(value),'Time unavailable');
});

test('inbox status preserves recorded outcomes while the owner is idle',()=>{
 for(const [recorded,label] of [['completed','Completed'],['interrupted','Interrupted'],['failed','Failed']]){
  const state=ui.status({status:recorded},{status:'idle',checked_at:1000},true,2000);
  assert.equal(state,'idle');
  assert.equal(ui.chatStatus(state,{recorded}).label,label);
  assert.equal(ui.chatStatus('working',{recorded}).label,'In progress');
 }
 assert.equal(ui.chatStatus('idle',{recorded:'inProgress'}).label,'Ready');
 assert.equal(ui.chatStatus('ready').label,'No turn yet');
 assert.equal(ui.chatStatus('ready',{recorded:'unknown'}).label,'Status unavailable');
});
test('fresh work, saved work and queued follow-ups have distinct labels',()=>{
 const saved={status:'inProgress'},live={status:'working',checked_at:1000};
 const label=(online,now)=>ui.chatStatus(ui.status(saved,live,online,now),{queued:true}).label;
 assert.equal(label(true,2000),'In progress');
 assert.equal(label(true,32000),'Last seen working');
 assert.equal(label(false,2000),'Last seen working');
 assert.equal(ui.chatStatus('completed',{queued:true}).label,'Queued');
 assert.equal(ui.chatStatus('idle',{waiting:true}).label,'Waiting for Mac');
});
test('questions and live requests take priority, without guessing request types',()=>{
 const status=options=>ui.chatStatus('working',{waiting:true,...options});
 assert.equal(status({questions:1}).label,'Question');
 assert.equal(status({questions:3}).label,'3 questions');
 assert.equal(status({requests:1}).label,'Needs reply');
 assert.equal(status({requests:1,questions:2,details:null}).label,'2 questions · Needs reply');
 assert.equal(status({requests:1,details:[{kind:'input'}]}).label,'Question');
 assert.equal(status({requests:1,details:[{kind:'command'}]}).label,'Approval');
 assert.equal(status({requests:2,details:[{kind:'files'},{kind:'input'}]}).label,'Question · Approval');
 assert.equal(status({questions:2,requests:1,details:[{kind:'permissions'}]}).label,'2 questions · Approval');
});
test('chat files merge generated images and attached photos once within their own thread',()=>{
 const url='/api/response/t/generated/one',input='/api/response/t/input/two/1',photo='/api/photos/'+'e'.repeat(32);
 const messages=[{id:'one',role:'assistant',text:'![Generated image]('+url+')'},
  {id:'two',photos:[{url:input},{url:photo},{url:input},{url:input.replace('/t/','/stranger/')},{url:'https://example.org'}]},
  {id:'three',role:'user',text:'![Generated image](/api/response/t/generated/three)'}];
 const files=ui.chatFiles([],messages,'t');
 assert.deepEqual(Array.from(files,x=>x.url),[url,input,photo]);assert.ok(files.every(x=>x.inline));
 assert.equal(ui.chatFiles([{url}],messages,'t').length,3);assert.equal(ui.chatFiles([],messages.slice(0,1),'other').length,0);
});

test('project tones are stable across list order and keep Personal distinct',()=>{
 const projects=['project:a','project:b','project:c','personal'];
 const tones=projects.map(ui.projectTone);
 assert.equal(new Set(tones).size,4);
 assert.deepEqual(projects.reverse().map(ui.projectTone).reverse(),tones);
});

test('six saved projects get distinct colors even when their hashes collide',()=>{
 const projects=['a','g','m','s','y','z'].map(id=>({id,kind:'project'}));
 const tones=ui.projectTones(projects);
 assert.equal(new Set(tones.values()).size,6);
 assert.deepEqual([...ui.projectTones([{id:'folder',kind:'folder'},...projects.reverse()])],[...tones]);
});

test('frame progress is specific to an active turn and never claims the chat has finished',()=>{
 const t={turn_id:'a',status:'inProgress'},job={turn_id:'a',done:999,total:1000,state:'rendering',seconds:91};
 assert.equal(ui.renderView(job,t).label,'Rendering 99%');
 assert.equal(ui.renderView(job,t).detail,'~2 min left');
 assert.equal(ui.renderView(job,{...t,turn_id:'b'}),null);
 assert.equal(ui.renderView(job,{...t,status:'completed'}),null);
 assert.equal(ui.renderView({...job,state:'framesReady',done:1000},t).label,'Frames ready');
 assert.equal(ui.renderView({...job,state:'quiet',updated:1000},t).kind,'paused');
 assert.equal(ui.renderView({...job,state:'failed'},t).kind,'failed');
});
test('tab previews are limited, isolated, expire and never restore commands or receipts',()=>{
 let now=0;
 const cache=ui.recentChats(()=>now);
 const page={control:{available:true},pending_instructions:['queued'],questions:['pending'],
   messages:Array.from({length:30},(_,id)=>({id,text:'hello',answered_questions:[1]})),responses:[{url:'a'}]};
 cache.bind('session');
 for(let i=0;i<6;i++)cache.remember(i,page);
 const preview=cache.get(0);
 assert.deepEqual(Object.keys(preview),['messages','responses']);
 assert.equal(preview.messages.length,24);
 assert.deepEqual(Object.keys(preview.messages[0]),['id','text']);
 assert.equal(preview.messages[0].id,6);
 preview.responses[0].url='edited';
 cache.remember(6,page);
 assert.equal(cache.get(1),undefined);
 assert.equal(cache.get(0).responses[0].url,'a');
 cache.remember(0,{messages:[{text:'x'.repeat(200000)}]});
 assert.equal(cache.get(0),undefined);
 now=300000;
 assert.equal(cache.get(6),undefined);
 cache.remember(4,page);cache.bind('other');
 assert.equal(cache.get(4),undefined);
 cache.remember(5,page);cache.clear();
 assert.equal(cache.get(5),undefined);
});
test('inbox preview is pairing-bound, display-only and bounded even for long previews',()=>{
 const data=new Map();let time=100;
 scope.sessionStorage={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v),removeItem:k=>data.delete(k)};
 const inbox=ui.inboxPreview(()=>time);
 const rows=Array.from({length:45},(_,n)=>({id:'id'+n,title:'chat',preview:'text',preview_more:'z'.repeat(1200),
    control:{available:true},questions:['hidden'],unread:true,has_queued_messages:true,message_revision:'hidden'}));
 inbox.restore('A');inbox.save(rows);
 const saved=ui.inboxPreview(()=>time).restore('A');
 assert.equal(saved.length,40);assert.equal(saved[0].previewOnly,true);
 assert.equal(saved[0].control,undefined);assert.equal(saved[0].unread,undefined);
 assert.equal(saved[0].preview_more,undefined);assert.equal(saved[0].preview,'text');
 assert(![...data.values()][0].includes('hidden'));
 assert.equal(inbox.restore('B').length,0);assert.equal(data.size,0);
 inbox.save(rows);time+=300000;assert.equal(inbox.restore('B').length,0);
 inbox.save(rows);inbox.clear();assert.equal(data.size,0);
 scope.sessionStorage={getItem(){throw Error('blocked')},setItem(){throw Error('full')}};
 assert.equal(inbox.restore('A').length,0);inbox.save(rows);
});
test('event-assisted refresh backs off noisy writes and keeps the idle fallback',()=>{
 assert.deepEqual([0,1,2,3].map(n=>ui.watchDelay(750,'active',n)),[160,320,640,750]);
 assert.equal(ui.watchDelay(750,'',0),750);
 assert.equal(ui.watchDelay(3000,'active',0),3000);
});

test('a slow selected chat cannot roll back a fresher inbox status and changes wake the workspace',()=>{
 const row={id:'chat',title:'First title',archived:false,last_recorded_turn:{turn_id:'turn',status:'inProgress'},question_count:1};
 let wakes=0;
 const newer={checked_at:20,status:'idle',async_question_ids:[]};
 const ctx={currentStatus:{execution:{chat:newer}},chats:[row],workspacePoll:{wake:()=>wakes++},questionCount:r=>r.question_count};
 vm.runInNewContext(appSource.slice(appSource.indexOf('function reconcileChatSummary('),appSource.indexOf('function markChatStale(')),ctx);
 const old={checked_at:10,status:'working',turn_id:'turn'},data={...row,control:{live:{execution:old}},questions:[{delivery:'unanswered'}]};
 ctx.reconcileChatSummary(data);assert.equal(ctx.currentStatus.execution.chat,newer);assert.equal(wakes,0);
 const latest={checked_at:30,status:'working',turn_id:'turn'};
 ctx.reconcileChatSummary({...data,questions:[],control:{live:{execution:latest}}});
 assert.equal(ctx.currentStatus.execution.chat,latest);assert.equal(wakes,1);
 ctx.reconcileChatSummary({...data,title:'Renamed on Mac'});
 ctx.reconcileChatSummary({...data,archived:true});
 ctx.reconcileChatSummary({...data,pending_instructions:[{id:'queued'}]});
 ctx.reconcileChatSummary({...data,last_recorded_turn:{turn_id:'turn',status:'completed'}});
 ctx.reconcileChatSummary({...data,last_recorded_turn:{turn_id:'other',status:'inProgress'}});
 assert.equal(wakes,6);
 ctx.reconcileChatSummary({...data,id:'other',title:'Other chat'});
 assert.equal(wakes,6);
});
