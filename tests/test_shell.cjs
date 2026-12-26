const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function fixture({display=false,legacy=false,vibrate}={}){
 const frames=[],media={matches:display,addEventListener:(_,fn)=>media.change=fn},doc={documentElement:{dataset:{}},activeElement:null},navigator={standalone:legacy,vibrate};
 const root={window:{matchMedia:()=>media,innerHeight:800,getComputedStyle:()=>({})},document:doc,navigator,WeakMap,requestAnimationFrame:fn=>frames.push(fn)};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/shell.js','utf8'),root);return {ui:root.window.CompanionShell,doc,media,frames};
}
test('short landscape windows get the same single-pane controls with touch or a mouse',()=>{
 const read=name=>fs.readFileSync(__dirname+'/../web/'+name,'utf8');
 const query=read('app.js').match(/const phoneLayout=window\.matchMedia\("([^"]+)"/)[1];
 assert.equal(query,'(max-width:760px), (max-height:600px)');
 for(const file of ['style.css','theme.css']){
  const rules=read(file).match(/@media\s*\(max-width:760px\),\s*\(max-height:600px\)[^{]*/g);
  assert.ok(rules?.length);
  for(const rule of rules)assert.equal(rule.replace(/^@media/,'').trim(),query);
 }
 const html=read('index.html'),group=html.slice(html.indexOf('<div class="conversation-body">'),html.indexOf('<div class="composer-area">'));
 for(const id of ['reading-area','pending','approvals-banner','questions-banner'])assert.ok(group.includes('id="'+id+'"'));
 assert.match(read('style.css'),/\.conversation-body \{[^}]*overflow-y:auto/);
});
test('Home Screen mode detects display-mode and the iOS legacy flag and follows changes',()=>{
 for(const options of [{display:true},{legacy:true}]){const f=fixture(options);assert.equal(f.ui.standalone(),true);assert.equal(f.doc.documentElement.dataset.standalone,'true');}
 const f=fixture();assert.equal(f.ui.standalone(),false);f.media.matches=true;f.media.change();assert.equal(f.doc.documentElement.dataset.standalone,'true');
});
test('photo and polling updates do not repeatedly collapse an unchanged focused textarea',()=>{
 const f=fixture(),writes=[];let height='';const input={value:'',clientWidth:250,scrollHeight:90,style:{get height(){return height;},set height(value){height=value;writes.push(value);}}};
 f.ui.sizeInput(input);for(let i=0;i<10;i++)f.ui.sizeInput(input);assert.deepEqual(writes,['52px']);
 input.value='A caption';f.ui.sizeInput(input);assert.equal(height,'90px');const size=writes.length;f.ui.sizeInput(input);assert.equal(writes.length,size);
 input.clientWidth=180;input.scrollHeight=180;f.ui.sizeInput(input,120);assert.equal(height,'120px');
 input.value='';f.ui.sizeInput(input);assert.equal(height,'52px');
 f.ui.sizeInput(input,160,false,44);assert.equal(height,'44px');
 input.value='Short';input.scrollHeight=42;f.ui.sizeInput(input,160,false,44);assert.equal(height,'44px');
 f.ui.sizeInput(input,160,false);assert.equal(height,'52px');
});
test('photo layout reanchors the current selection without moving focus or overwriting newer typing',()=>{
 const f=fixture(),ranges=[],input={isConnected:true,disabled:false,selectionStart:2,selectionEnd:4,selectionDirection:'forward',setSelectionRange:(...args)=>ranges.push(args)};
 f.doc.activeElement=input;f.ui.repaintCaret(input);input.selectionStart=6;input.selectionEnd=6;f.frames.shift()();assert.deepEqual(ranges,[[6,6,'forward']]);
 f.ui.repaintCaret(input);f.doc.activeElement={};f.frames.shift()();assert.equal(ranges.length,1);
 f.doc.activeElement=input;input.disabled=true;f.ui.repaintCaret(input);f.frames.shift()();assert.equal(ranges.length,1);
});
test('haptics use the supported vibration API and degrade safely when absent, rejected or disabled',()=>{
 assert.equal(fixture().ui.haptic(),false);assert.equal(fixture({vibrate:()=>false}).ui.haptic(),false);assert.equal(fixture({vibrate:()=>{throw Error('blocked');}}).ui.haptic(),false);
 const values=[],f=fixture({vibrate:n=>{values.push(n);return true;}});assert.equal(f.ui.haptic('start'),true);f.ui.haptic('complete');assert.deepEqual(values,[10,6]);
});

function keyboardFixture(){
 const listeners={},nodes={},classes=new Set(['ready','keyboard-open']);
 const state={mobile:true,dialog:false,blocked:false,outside:false,selecting:false,zoom:1,blurs:0};
 class Element{
  constructor(){this.scrollTop=0;this.hidden=true;this.classList={toggle(){}};}
  addEventListener(name,fn){this[name]=fn;}
  setAttribute(){}
  getBoundingClientRect(){return {top:53,bottom:53};}
  querySelector(){return nodes.icon;}
  closest(selector){if(selector.startsWith('#messages')||selector.startsWith('#chats'))return state.outside?null:nodes.messages;if(selector.startsWith('.topbar'))return null;return state.blocked?this:null;}
 }
 for(const id of ['new-chat-prompt','instruction','messages','manual-refresh','pull-refresh','pull-refresh-label','icon'])nodes[id]=new Element();
 const input=nodes.instruction;input.value='Keep draft';input.selectionStart=input.selectionEnd=7;
 const document={activeElement:input,documentElement:{dataset:{},style:{setProperty(){}}},body:{classList:{contains:name=>classes.has(name)}},getElementById:id=>nodes[id],querySelector:s=>s==='.topbar'?nodes.messages:state.dialog?{}:null,addEventListener:(name,fn,options)=>{(listeners[name]??=[]).push(fn);fn.options=options;}};
 input.blur=()=>{state.blurs++;document.activeElement=null;classes.delete('keyboard-open');};
 const context={window:{matchMedia:()=>({matches:false,addEventListener(){}}),getSelection:()=>({isCollapsed:!state.selecting}),visualViewport:{get scale(){return state.zoom;}}},navigator:{},document,Element,WeakMap,setTimeout:()=>1,clearTimeout(){}};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/shell.js','utf8'),context);context.window.CompanionShell.installKeyboard({isMobile:()=>state.mobile});
 const event=(x=10,y=10,count=1,finger=4)=>({target:nodes.messages,touches:Array.from({length:count},()=>({clientX:x,clientY:y,identifier:finger})),preventDefault(){this.prevented=true;},cancelable:true});
 const fire=(name,e=event())=>(listeners[name]||[]).map(fn=>fn(e));
 return {context,document,classes,state,input,nodes,listeners,event,fire};
}
test('downward message swipe dismisses the keyboard once without changing a draft or preventing native scrolling',()=>{
 const f=keyboardFixture();f.fire('touchstart');const move=f.event(12,65);f.fire('touchmove',move);f.fire('touchmove',f.event(12,100));
 assert.equal(f.state.blurs,1);assert.equal(f.input.value,'Keep draft');assert.equal(move.prevented,undefined);assert.equal(f.listeners.touchmove[0].options.passive,true);
});
test('keyboard dismissal stays within mobile messages and preserves dialogs, other inputs, zoom and interactive content',()=>{
 for(const mode of ['desktop','closed','other-input','dialog','outside','blocked','zoom']){
  const f=keyboardFixture();if(mode==='desktop')f.state.mobile=false;else if(mode==='closed')f.classes.delete('keyboard-open');else if(mode==='other-input')f.document.activeElement={};else if(mode==='zoom')f.state.zoom=1.5;else f.state[mode]=true;
  f.fire('touchstart');f.fire('touchmove',f.event(10,100));assert.equal(f.state.blurs,0,mode);
 }
});
test('short, upward, horizontal, cancelled, multi-finger and changed-finger gestures keep the keyboard open',()=>{
 for(const mode of ['short','up','horizontal','cancel','end','pinch-start','pinch-move','finger']){
  const f=keyboardFixture();f.fire('touchstart',f.event(10,10,mode==='pinch-start'?2:1));
  if(mode==='cancel'||mode==='end')f.fire(mode==='cancel'?'touchcancel':'touchend');
  f.fire('touchmove',mode==='short'?f.event(10,35):mode==='up'?f.event(10,-20):mode==='horizontal'?f.event(90,20):mode==='pinch-move'?f.event(10,100,2):mode==='finger'?f.event(10,100,1,5):f.event(10,100));
  assert.equal(f.state.blurs,0,mode);
 }
});
test('existing or newly started text selection is never dismissed by a swipe',()=>{
 for(const mode of ['message-selection','input-selection','selection-after-start','input-selection-after-start']){
  const f=keyboardFixture();if(mode==='message-selection')f.state.selecting=true;if(mode==='input-selection')f.input.selectionEnd=9;
  f.fire('touchstart');if(mode==='selection-after-start')f.state.selecting=true;if(mode==='input-selection-after-start')f.input.selectionEnd=9;
  f.fire('touchmove',f.event(10,100));assert.equal(f.state.blurs,0,mode);
 }
});
test('focus changes and pinch zoom beginning during a swipe cancel dismissal',()=>{
 for(const mode of ['focus','zoom']){const f=keyboardFixture();f.fire('touchstart');if(mode==='focus')f.document.activeElement={};else f.state.zoom=1.4;f.fire('touchmove',f.event(10,100));assert.equal(f.state.blurs,0,mode);}
});
test('keyboard dismissal cannot also soft refresh or reload; the next separate pull can refresh normally',async()=>{
 const f=keyboardFixture();let soft=0,reloads=0;vm.runInNewContext(fs.readFileSync(__dirname+'/../web/refresh.js','utf8'),f.context);
 f.context.window.CompanionRefresh.install({refresh:async()=>{soft++;return true;},reload:()=>{reloads++;return true;},isMobile:()=>true,isStandalone:()=>true,haptic(){}});
 f.fire('touchstart');f.fire('touchmove',f.event(10,130));await Promise.all(f.fire('touchend'));
 assert.equal(f.state.blurs,1);assert.equal(soft,0);assert.equal(reloads,0);
 f.fire('touchstart');f.fire('touchmove',f.event(10,130));await Promise.all(f.fire('touchend'));assert.equal(soft,1);assert.equal(reloads,0);
});

test('an expanded draft uses the visible viewport and returns to compact height without losing the selection',()=>{
 const {ui}=fixture();
 const input={clientWidth:300,value:'Long draft',scrollHeight:500,style:{},selectionStart:3,selectionEnd:5};
 ui.sizeInput(input,280,true);
 assert.equal(input.style.height,'280px');
 input.scrollHeight=64;
 ui.sizeInput(input,140,true);
 assert.equal(input.style.height,'140px');
 ui.sizeInput(input,140,false);
 assert.equal(input.style.height,'64px');
 assert.deepEqual([input.selectionStart,input.selectionEnd],[3,5]);
});
test('the composer has a full-width text row and model controls before typing',()=>{
 const markup=fs.readFileSync(__dirname+'/../web/index.html','utf8');
 const form=markup.match(/<form id="composer".*?<\/form>/s)[0];
 assert.ok(form.indexOf('id="instruction"')<form.indexOf('id="add-photo"'));
 for(const id of ['model-trigger','expand-draft','add-photo'])assert.match(form,new RegExp('id="'+id+'" type="button"'));
 assert.doesNotMatch(fs.readFileSync(__dirname+'/../web/style.css','utf8'),/not\(\.has-draft\) \.composer-tools/);
});

test('phone draft height reserves space for the header, actions and attachments',()=>{
 const {ui}=fixture();
 for(const height of [260,320,390,436,844]){
  for(const expanded of [false,true]){
   const plain=ui.draftHeight(height,expanded,true,false);
   const photos=ui.draftHeight(height,expanded,true,true);
   assert.ok(photos>=44&&photos<=plain);
   assert.ok(photos<=Math.max(44,height-256));
   assert.ok(plain<=Math.max(44,height-190));
  }
 }
 assert.ok(ui.draftHeight(436,true,true,false)>ui.draftHeight(436,false,true,false));
 assert.equal(ui.draftHeight(844,false,false,false),158);
 assert.equal(ui.draftHeight(350,true,true,true,true),50);
 assert.equal(ui.draftHeight(245,true,true,true,true),44);
});

test('keyboard tracking survives focus transitions and resets when the viewport recovers',()=>{
 const tracker=fixture().ui.keyboardTracker();
 for(const layoutResizes of [true,false]){
  tracker.reset();
  const event=(h,editing)=>tracker.update(h,layoutResizes?h:932,430,editing);
  assert.equal(event(932,false),false);
  assert.equal(event(868,true),false); // Browser chrome, not the keyboard.
  assert.equal(event(458,true),true);
  assert.equal(event(460,false),true); // Tapping Photos blurs before the keyboard moves.
  assert.equal(event(458,true),true);
  assert.equal(event(830,true),true);
  assert.equal(event(932,false),false);
  assert.equal(event(458,false),false);
 }
});
test('rotation and width changes discard the previous keyboard baseline',()=>{
 const tracker=fixture().ui.keyboardTracker();
 assert.equal(tracker.update(458,932,430,true),true);
 assert.equal(tracker.update(390,390,844,true),false);
 assert.equal(tracker.update(245,390,844,true),true);
 tracker.reset();
 assert.equal(tracker.update(244,244,844,true),false);
});
test('revealing a clipped answer includes its action and uses only the containing scroll area',()=>{
 const {ui}=fixture(),box=(top,bottom)=>({getBoundingClientRect:()=>({top,bottom,height:bottom-top})});
 const dialog={...box(0,300),scrollTop:0},inner={...box(50,250),scrollTop:0};
 const elements={'dialog[open]':dialog,'.question-form':{querySelector:()=>box(295,340)}};
 const field={...box(170,270),matches:()=>true,closest:key=>elements[key]};
 ui.revealEditor(field);assert.equal(dialog.scrollTop,46);
 elements['.queue-dialog-body']=inner;delete elements['.question-form'];
 ui.revealEditor(field);assert.equal(inner.scrollTop,26);assert.equal(dialog.scrollTop,46);
 ui.revealEditor({...field,...box(65,220)});assert.equal(inner.scrollTop,26);
 ui.revealEditor({...field,...box(50,125)});assert.equal(inner.scrollTop,20);
});

test('swiping beside attachments dismisses only the matching keyboard and preserves other gestures',()=>{
 for(const isNew of [true,false]){
  for(const action of ['down','horizontal','button','other']){
   const f=keyboardFixture();f.state.dialog=isNew;
   if(isNew){
    const prompt=f.nodes['new-chat-prompt'];prompt.blur=f.input.blur;f.document.activeElement=prompt;
   }
   const start=f.event(),selector=(action==='other'?!isNew:isNew)?'.new-composer':'.composer-area';
   start.target.closest=sel=>sel.includes(selector)||(action==='button'&&sel.includes('button'))?start.target:null;
   f.fire('touchstart',start);
   if(action==='horizontal')f.fire('touchmove',f.event(58,13));
   f.fire('touchmove',f.event(13,74));f.fire('touchmove',f.event(13,104));
   assert.equal(f.state.blurs,action==='down'?1:0,action);
  }
 }
});

test('keyboard settlement catches a silent late resize and coalesces repeated focus and typing',()=>{
 const ui=fixture().ui,frames=[],timers=new Map(),heights=[];
 let id=0;
 const clock={requestAnimationFrame:fn=>frames.push(fn),clearTimeout:key=>timers.delete(key),
  setTimeout(fn,delay){timers.set(++id,{fn,delay});return id;}};
 const view={height:932,offsetTop:0,scale:1};
 const sync=ui.viewportScheduler(()=>heights.push(ui.viewportBounds(view,932).height),clock);
 sync.settle();sync.settle();sync.request();
 assert.equal(frames.length,1);frames.shift()();
 assert.equal(timers.size,3);
 for(const {fn,delay} of timers.values()){
  if(delay>=230)view.height=460;
  fn();frames.shift()();
 }
 assert.deepEqual(heights,[932,932,460,460]);
 view.height=408;sync.request();sync.request();assert.equal(frames.length,1);frames.shift()();
 assert.equal(heights.at(-1),408);
});
test('keyboard bounds handle shifted, stale and zoomed visual viewports',()=>{
 const bounds=fixture().ui.viewportBounds;
 assert.equal(bounds({height:460,offsetTop:134,scale:1},932).top,134);
 assert.equal(bounds({height:460,offsetTop:600,scale:1},932).top,472);
 assert.equal(bounds({height:932,offsetTop:50,scale:1},432).height,432);
 assert.equal(bounds({height:932,offsetTop:50,scale:1},432).top,0);
 assert.equal(bounds({height:400,offsetTop:-5,scale:1},932).top,0);
 assert.equal(bounds({height:300,scale:1.5},932),null);
 assert.equal(bounds(null,932).height,932);
});

test('typing measures offscreen without collapsing the active textarea or retaining draft text',()=>{
 const {ui,doc}=fixture(),writes=[];
 const probe={style:{},setAttribute(){},scrollHeight:64};
 doc.createElement=()=>probe;
 doc.body={append(node){assert.equal(node,probe);}};
 const input={ownerDocument:doc,clientWidth:280,value:'first',style:{
  get height(){return writes.at(-1);},set height(value){writes.push(value);}
 }};
 ui.sizeInput(input,140,false,44);
 input.value+=' second';
 ui.sizeInput(input,140,false,44);
 assert.deepEqual(writes,['64px']);
 assert.equal(probe.value,'');
 probe.scrollHeight=185;
 input.value+='\n'.repeat(9);
 ui.sizeInput(input,120,false,44);
 assert.deepEqual(writes,['64px','120px']);
 assert.equal(probe.value,'');
});

test('composer is outside the scrollable request stack and typing never forces a transcript jump',()=>{
 const read=name=>fs.readFileSync(__dirname+'/../web/'+name,'utf8');
 const app=read('app.js'),html=read('index.html'),css=read('theme.css');
 assert.doesNotMatch(app.slice(app.indexOf('function updateComposer()'),app.indexOf('function jumpLatest()')),/jumpLatest\(|\.scrollTop\s*=/);
 assert.doesNotMatch(app.slice(app.indexOf('const viewportSync='),app.indexOf('CompanionShell.installKeyboard')),/jumpLatest\(|\.scrollTop\s*[+=]/);
 assert.match(css,/body\.chat-open \{position:fixed/);
 assert.match(css,/\.chat-open \.conversation \{overflow:clip/);
 assert.match(css,/\.chat-open \.conversation-body \{min-height:0/);
 assert.match(html,/class="composer-extras">[\s\S]*id="command-result"[\s\S]*id="photo-drafts"[\s\S]*?<\/div>\s*<input id="photo-input"[^>]+>\s*<form id="composer">/);
});
