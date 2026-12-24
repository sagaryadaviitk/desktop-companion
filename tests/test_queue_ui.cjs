const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
 constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.handlers={};this.value='';this.textContent='';this.open=false;this.disabled=false;this.hidden=false;this.classList={contains:()=>false};}
 append(...nodes){this.children.push(...nodes);} replaceChildren(...nodes){this.children=[...nodes];}
 addEventListener(name,fn){this.handlers[name]=fn;} setAttribute(name,value){this[name]=value;}
 querySelectorAll(selector){return walk(this).filter(n=>n!==this&&n.tag===selector);}
 showModal(){this.open=true;} close(){this.open=false;} focus(){}
 emit(name){return this.handlers[name]?.({preventDefault(){}});}
}
function walk(root){return [root,...root.children.flatMap(walk)];}
test('a left swipe reveals only Archive and does not open the chat or confirmation',async()=>{
 const rowSource=app.slice(app.indexOf('function chatRow('),app.indexOf('function openArchive('));
 const card=new Element('button'),opened=[];
 card.setPointerCapture=()=>{};
 const doc=document();
 doc.createElement=tag=>{
  const node=new Element(tag),classes=new Set();
  node.style={setProperty(){},removeProperty(){}};
  node.classList={add:name=>classes.add(name),remove:name=>classes.delete(name),contains:name=>classes.has(name),toggle(name,on){if(on)classes.add(name);else classes.delete(name);}};
  node.offsetWidth=96;
  return node;
 };
 doc.addEventListener=()=>{};
 const context={document:doc,canArchive:()=>true,chatCard:()=>card,closeArchiveRow:null,openArchive:id=>opened.push(id)};
 vm.runInNewContext(rowSource,context);
 const row=context.chatRow({id:'chat',title:'Idle chat'}),[archive]=row.children;
 assert.equal(archive.textContent,'Archive');assert.equal(archive.inert,true);
 const event=(x,y)=>({pointerId:1,isPrimary:true,button:0,clientX:x,clientY:y,type:'pointerup'});
 card.handlers.pointerdown(event(200,100));card.handlers.pointermove(event(195,151));card.handlers.pointerup(event(195,151));
 assert.equal(archive.inert,true);
 card.handlers.pointerdown(event(200,100));card.handlers.pointermove(event(130,103));card.handlers.pointerup(event(130,103));
 assert.equal(archive.inert,false);assert.ok(row.classList.contains('archive-revealed'));assert.deepEqual(opened,[]);
 let intercepted=false;card.handlers.click({detail:1,stopImmediatePropagation(){intercepted=true;}});
 assert.equal(intercepted,true);
 await archive.emit('click');assert.deepEqual(opened,['chat']);
 card.handlers.pointerdown(event(130,100));card.handlers.pointermove(event(200,105));card.handlers.pointerup(event(200,105));
 assert.equal(archive.inert,true);
});
function document(){const nodes=new Map();return {nodes,body:new Element(),createElement:tag=>new Element(tag),getElementById(id){if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);}};}
function archiveFixture(reply){
 const doc=document(),calls=[];
 const context={el:id=>doc.getElementById(id),chats:[{id:'chat',title:'Idle chat'}],canArchive:()=>true,
  connected:true,authVersion:0,csrf:'test',archiveRequest:null,archiving:false,refreshPromise:null,
  drafts:new Map(),photoDrafts:new Map(),sendingChats:new Set(),
  crypto:{randomUUID:()=> 'archive-id'},renderChats(){},refreshAll:async()=>{},
  api:async(path,options)=>{calls.push(JSON.parse(options.body));return reply(calls.length);}};
 vm.runInNewContext(app.slice(app.indexOf('function openArchive('),app.indexOf('function chatCard(')),context);
 context.openArchive('chat');
 return {doc,context,calls,confirm:()=>doc.getElementById('archive-confirm').emit('click')};
}
test('archive keeps the dialog open while waiting and on verified success',async()=>{
 let complete;
 const f=archiveFixture(()=>new Promise(resolve=>{complete=resolve;}));
 const confirmation=f.confirm();
 assert.equal(f.doc.getElementById('archive-status').textContent,'Archiving on your Mac…');
 assert.equal(f.doc.getElementById('archive-confirm').disabled,true);
 assert.notEqual(f.context.chats[0].archived,true);
 complete({state:'archived'});
 await confirmation;
 assert.equal(f.context.chats[0].archived,true);
 assert.equal(f.doc.getElementById('archive-heading').textContent,'Chat archived');
 assert.equal(f.doc.getElementById('archive-dialog').open,true);
 await f.confirm();
 assert.equal(f.doc.getElementById('archive-dialog').open,false);
 assert.equal(f.calls.length,1);
});
test('archive displays a definite refusal without requesting status or changing the list',async()=>{
 const f=archiveFixture(async()=>{throw Object.assign(Error('Codex still has this chat open.'),{result:{state:'rejected',message:'Codex still has this chat open.'}});});
 await f.confirm();
 assert.equal(f.doc.getElementById('archive-dialog').open,true);
 assert.equal(f.doc.getElementById('archive-status').textContent,'Codex still has this chat open.');
 assert.equal(f.doc.getElementById('archive-confirm').textContent,'Try again');
 assert.notEqual(f.context.chats[0].archived,true);
 assert.equal(f.calls.length,1);
});
test('a lost archive response checks the original request without sending another archive',async()=>{
 const f=archiveFixture(async count=>{
  if(count===1)throw Error('Connection lost');
  return count===2?{state:'unknown',message:'Still checking.'}:{state:'archived'};
 });
 await f.confirm();
 assert.equal(f.doc.getElementById('archive-confirm').textContent,'Check status');
 assert.notEqual(f.context.chats[0].archived,true);
 await f.confirm();
 assert.equal(f.context.chats[0].archived,true);
 assert.deepEqual(f.calls.map(call=>[call.command_id,call.check_only]),[['archive-id',false],['archive-id',true],['archive-id',true]]);
});
function queueFixture(){
 let latest,sent;
 const doc=document(),calls=[],results=[];let refreshes=0,fail=false;const item={id:'queue-1',revision:'a'.repeat(64),text:'Original',editable_text:'Original',can_steer:true,can_edit:true,can_delete:true,attachment_count:1,photos:[{id:'photo-1',name:'Screenshot',url:'/api/photos/photo-1'}]};
 const data={id:'chat-1',control:{live:{queue_steer:true,execution:{turn_id:'turn-1'}}},pending_instructions:[item]},context={window:{},document:doc,crypto:{randomUUID:()=>`request-${calls.length+1}`}};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/queue.js','utf8'),context);
 const ui=context.window.CompanionQueue.install({document:doc,formatTime:String,getChat:()=>latest||data,isConnected:()=>true,request:async(path,payload)=>{calls.push({path,payload});if(fail)throw Error('Acknowledgement lost');return {state:path.endsWith('edit')?'updated':'deleted',message:'Saved'};},send:async(item,chat)=>{sent={item,chat};if(fail)throw Error('Connection refused');},refresh:async()=>refreshes++,onResult:(...args)=>results.push(args)});
 const rendered=ui.render(data);return {ui,doc,calls,results,data,item,rendered,setChat:chat=>latest=chat,sent:()=>sent,setFail:value=>fail=value,refreshes:()=>refreshes};
}
test('a queued row shows the time recorded by the Mac',()=>{
 const f=queueFixture();
 f.item.timestamp=1700000000123;
 assert.ok(walk(f.ui.render(f.data)).some(n=>n.textContent==='Queued on Mac · 1700000000123'));
});
test('queued photos have a count and thumbnails; editing preserves the entry rather than sending again',async()=>{
 const f=queueFixture();assert.match(f.rendered.children[0].textContent,/1 photo/);assert.equal(walk(f.rendered).filter(n=>n.tag==='img')[0].src,'/api/photos/photo-1');
 await walk(f.rendered).find(n=>n.dataset.action==='edit').emit('click');assert.equal(f.doc.getElementById('queue-dialog').open,true);assert.equal(f.doc.getElementById('queue-message').value,'Original');assert.equal(f.calls.length,0);
 f.doc.getElementById('queue-message').value='Edited';await f.doc.getElementById('queue-form').emit('submit');
 assert.equal(f.calls.length,1);assert.equal(f.calls[0].path,'/api/queue/edit');assert.equal(f.calls[0].payload.queue_id,'queue-1');assert.equal(f.calls[0].payload.message,'Edited');assert.equal('photos' in f.calls[0].payload,false);assert.equal(f.doc.getElementById('queue-dialog').open,false);assert.equal(f.refreshes(),1);
});
test('delete requires its own review and cannot edit or delete a changed queue item',async()=>{
 const f=queueFixture();await walk(f.rendered).find(n=>n.dataset.action==='delete').emit('click');assert.equal(f.calls.length,0);assert.equal(f.doc.getElementById('queue-message').readOnly,true);
 f.data.pending_instructions=[{...f.item,revision:'b'.repeat(64)}];await f.doc.getElementById('queue-form').emit('submit');assert.equal(f.calls.length,0);assert.match(f.doc.getElementById('queue-error').textContent,/changed or left/);
 f.data.pending_instructions=[f.item];await f.doc.getElementById('queue-form').emit('submit');assert.equal(f.calls[0].path,'/api/queue/delete');assert.equal('message' in f.calls[0].payload,false);
});
test('a failed edit retains the draft and reuses its request identity on an explicit retry',async()=>{
 const f=queueFixture();f.setFail(true);await walk(f.rendered).find(n=>n.dataset.action==='edit').emit('click');f.doc.getElementById('queue-message').value='Keep this draft';await f.doc.getElementById('queue-form').emit('submit');
 assert.equal(f.doc.getElementById('queue-dialog').open,true);assert.equal(f.doc.getElementById('queue-message').value,'Keep this draft');assert.equal(f.ui.isBusy(),false);assert.equal(f.calls.length,1);
 await f.doc.getElementById('queue-form').emit('submit');assert.equal(f.calls[0].payload.command_id,f.calls[1].payload.command_id);
 f.ui.reset();assert.equal(f.doc.getElementById('queue-dialog').open,false);assert.equal(f.doc.getElementById('queue-message').value,'');
});
const app=fs.readFileSync(__dirname+'/../web/app.js','utf8');
test('finishing a queue edit rebuilds both row presentations even if a poll saw the edit first',async()=>{
 const setup=app.slice(app.indexOf('queueUI=CompanionQueue.install('),app.indexOf('onResult:showCommandResult});')+'onResult:showCommandResult});'.length);
 const ctx={CompanionQueue:{install:options=>options},CompanionConversation:{messageTime:String},sendQueued(){},showCommandResult(){},
  pendingSignature:'disabled queued row',lastSignature:'disabled receipt',conversationRevision:'already-polled-edit'};
 let refreshed=false;
 ctx.refreshChat=async fresh=>{
  assert.equal(fresh,true);
  assert.deepEqual([ctx.pendingSignature,ctx.lastSignature,ctx.conversationRevision],['','','']);
  refreshed=true;
 };
 vm.runInNewContext(setup,ctx);
 await ctx.queueUI.refresh();
 assert.ok(refreshed);
});
function composerFixture(result){
 const doc=document(),drafts=new Map([['chat-1','My photo message']]),photos=new Map([['chat-1',[{id:'one'},{id:'two'}]]]);doc.getElementById('instruction').value='My photo message';const calls=[];
 const context={el:id=>doc.getElementById(id),selected:'chat-1',chatRefreshPromise:null,selectedData:{control:{available:true,live:{}},last_recorded_turn:{turn_id:'turn-1'}},sendingChats:new Set(),connected:true,csrf:'test',chatRequestVersion:2,CompanionConversation:{pickupAnchor:()=>'',queueKey:()=>'[]'},document:doc,conversationPoll:{wake(){}},photoUploads:new Map(),photoDrafts:photos,drafts,deliveryMode:'queue',authVersion:0,commandAttempts:new Map(),crypto:{randomUUID:()=> 'composer-identity'},queueUI:{reveal(){}},deliveryReceipts:{begin(){},settle(){},remove(){}},renderMessages(){},jumpLatest(){},updateComposer(){},showCommandResult(){},refreshChat:async()=>{},api:async(path,options)=>{(context.paths??=[]).push(path);calls.push(JSON.parse(options.body));return result(context,doc);}};
 vm.runInNewContext(app.slice(app.indexOf('el("composer").addEventListener("submit"'),app.indexOf("el('connect-chat').addEventListener")),context);
 return {doc,context,calls,drafts,photos,submit:()=>doc.getElementById('composer').emit('submit')};
}
test('confirmed photo queue acceptance clears only the submitted composer text and attachments',async()=>{
 const f=composerFixture(async()=>({state:'queued',message:'Queued'}));await f.submit();assert.equal(f.doc.getElementById('instruction').value,'');assert.equal(f.drafts.has('chat-1'),false);assert.equal(f.photos.get('chat-1').length,0);assert.equal(f.context.commandAttempts.size,0);
 const newer=composerFixture(async(context,doc)=>{doc.getElementById('instruction').value='New draft';context.drafts.set('chat-1','New draft');context.photoDrafts.get('chat-1').push({id:'three'});return {state:'queued',message:'Queued'};});await newer.submit();assert.equal(newer.doc.getElementById('instruction').value,'New draft');assert.equal(newer.photos.get('chat-1')[0].id,'three');
});
test('uncertain submission keeps its draft and never retries without another user action',async()=>{
 const f=composerFixture(async()=>{throw Error('Acknowledgement unconfirmed');});await f.submit();assert.equal(f.calls.length,1);assert.equal(f.doc.getElementById('instruction').value,'My photo message');assert.equal(f.photos.get('chat-1').length,2);assert.equal(f.context.commandAttempts.size,1);
});
function questionFixture(count=1,fail=false){
 const doc=document();doc.getElementById('questions-dialog').open=true;const questions=Array.from({length:count},(_,i)=>({id:'q'+i,revision:'r'+i,title:'Question '+i,options:[],delivery:'unanswered'}));
 const context={document:doc,el:id=>doc.getElementById(id),note:(tag,text,cls)=>{const n=new Element(tag);n.textContent=text;n.className=cls;return n;},selected:'chat',selectedData:{questions,control:{available:true,live:{}}},renderApprovals(){},connected:true,authVersion:0,csrf:'test',chatRequestVersion:0,questionSignature:'',questionDrafts:new Map(),questionBusy:new Set(),questionErrors:new Map(),showCommandResult(){},refreshChat:async()=>{},api:async()=>{if(fail)throw Error('Unconfirmed');return {state:'steered',message:'Accepted'};}};
 context.currentStatus=null;
 vm.runInNewContext(app.slice(app.indexOf('function displayQuestions('),app.indexOf("el('questions-banner').addEventListener")),context);context.renderQuestions();return {context,doc};
}
test('a late chat response cannot reopen questions retired by a fresher desktop observation',()=>{
 const {context:c,doc}=questionFixture(2);
 const data=c.selectedData;
 data.id='chat';data.last_recorded_turn={turn_id:'current'};
 data.control.live.execution={turn_id:'current',checked_at:10};
 const observation={checked_at:11,status:'working',turn_id:'current',async_question_ids:['q1']};
 c.currentStatus={execution:{chat:observation}};
 c.renderQuestions();
 assert.equal(doc.getElementById('questions-summary').textContent,'1 question for you');
 assert.equal(c.displayQuestions(data)[0].id,'q1');
 assert.equal(data.questions.length,2);
 observation.checked_at=9;
 assert.equal(c.displayQuestions(data).length,2);
 observation.checked_at=12;delete observation.async_question_ids;
 assert.equal(c.displayQuestions(data).length,2);
 observation.turn_id='new-turn';
 c.renderQuestions();
 assert.equal(doc.getElementById('questions-dialog').open,false);
 assert.equal(doc.getElementById('questions-banner').hidden,true);
});
test('accepted final answers close the question panel; remaining questions and errors keep it open',async()=>{
 for(const [count,fail,open] of [[1,false,false],[2,false,true],[1,true,true]]){
  const f=questionFixture(count,fail),form=walk(f.doc.getElementById('question-cards')).find(n=>n.tag==='form'),textarea=form.children.find(n=>n.tag==='textarea');textarea.value='My answer';await textarea.emit('input');await form.emit('submit');assert.equal(f.doc.getElementById('questions-dialog').open,open);
  assert.equal(f.context.selectedData.questions.length,fail?count:count-1);
  assert.equal(f.doc.getElementById('questions-banner').hidden,!open);
  assert.equal(f.context.chatRequestVersion,fail?0:1);
  if(count===2)assert.equal(f.context.selectedData.questions[0].id,'q1');
 }
 const f=questionFixture();f.context.selectedData.questions=[];f.context.questionSignature='';f.context.renderQuestions();assert.equal(f.doc.getElementById('questions-dialog').open,false);
});

test('an unconfirmed legacy request only checks the original receipt even if the turn changes',async()=>{
 const f=composerFixture(async()=>{throw Error('Lost response');});
 f.context.commandAttempts.set('chat-1',{id:'previous',retrying:true,mode:'steer',turn:'original-turn',message:'My photo message',photos:['one','two']});
 await f.submit();f.context.selectedData.control.live={send_now:true,execution:{turn_id:'another-turn'}};await f.submit();
 assert.deepEqual([...f.context.paths],['/api/command/receipt','/api/command/receipt']);
 assert.deepEqual(f.calls[1],f.calls[0]);assert.equal(f.calls[1].mode,'steer');assert.equal(f.calls[1].expected_turn_id,'original-turn');
});
test('a missing legacy receipt keeps the draft and requires a new explicit send',async()=>{
 const f=composerFixture(async()=>({state:'missing'}));
 let notice;f.context.showCommandResult=value=>notice=value;
 f.context.commandAttempts.set('chat-1',{id:'old',retrying:true,mode:'steer',turn:'original-turn',message:'My photo message',photos:['one','two']});
 await f.submit();
 assert.deepEqual([...f.context.paths],['/api/command/receipt']);
 assert.match(notice,/Check your Mac/);assert.equal(f.context.commandAttempts.size,0);
 assert.equal(f.doc.getElementById('instruction').value,'My photo message');assert.equal(f.photos.get('chat-1').length,2);
 await f.submit();assert.equal(f.context.paths[1],'/api/command');assert.notEqual(f.calls[1].command_id,'old');
 assert.equal(f.calls[1].mode,'auto');assert.ok(!('expected_turn_id' in f.calls[1]));
});
test('idle Send now only submits the displayed queue revision to the send endpoint',async()=>{
 const calls=[],ctx={authVersion:1,selected:'chat-1',csrf:'fake',deliveryReceipts:{begin(){},settle(){}},
  renderMessages(){},showCommandResult(){},api:async(path,options)=>{calls.push([path,JSON.parse(options.body)]);return {state:'sent'};}};
 vm.runInNewContext(app.slice(app.indexOf('async function sendQueued('),app.indexOf('queueUI=CompanionQueue.install(')),ctx);
 await ctx.sendQueued({id:'entry',revision:'revision',text:'Draft'},{id:'chat-1'});
 assert.deepEqual(calls,[['/api/queue/send',{thread_id:'chat-1',queue_id:'entry',revision:'revision',expected_turn_id:null}]]);
});
test('new messages use automatic delivery even if the desktop advertises steering',async()=>{
 const f=composerFixture(async()=>({state:'queued'}));
 f.context.selectedData.control.live={steer:true,execution:{turn_id:'active'}};
 await f.submit();assert.equal(f.calls[0].mode,'auto');assert.ok(!('expected_turn_id' in f.calls[0]));
});

test('photo-only queued captions can be saved without losing their photos',async()=>{
 const f=queueFixture();await walk(f.rendered).find(n=>n.dataset.action==='edit').emit('click');
 f.doc.getElementById('queue-message').value='';await f.doc.getElementById('queue-form').emit('submit');
 assert.equal(f.calls.length,1);assert.equal(f.calls[0].payload.message,'');assert.equal(f.calls[0].payload.queue_id,'queue-1');
});
test('a known rejection gets a fresh identity on explicit resubmission',async()=>{
 let count=0,fail=true;
 const f=composerFixture(async()=>{if(fail)throw Object.assign(Error('No message submitted'),{status:409,result:{state:'rejected',retryable:true}});return {state:'queued'};});
 f.context.crypto.randomUUID=()=>`new-request-${++count}`;f.context.selectedData.control.live={steer:true,execution:{turn_id:'old-turn'}};
 await f.submit();assert.equal(f.context.commandAttempts.size,0);fail=false;f.context.selectedData.control.live.execution.turn_id='new-turn';await f.submit();
 assert.equal(f.calls[1].mode,'auto');assert.notEqual(f.calls[0].command_id,f.calls[1].command_id);
});
test('a read-only viewer never enables restored queue mutations',async()=>{
 const f=queueFixture();f.data.control.available=false;const rendered=f.ui.render(f.data);
 for(const button of walk(rendered).filter(n=>n.dataset.action)){assert.equal(button.disabled,true);await button.emit('click');}
 assert.equal(f.calls.length,0);assert.equal(f.doc.getElementById('queue-dialog').open,false);
});

test('badge counts only exact unanswered IDs present in the desktop observation',()=>{
  const {context}=questionFixture();
  vm.runInNewContext(app.slice(app.indexOf('function questionCount(chat)'),app.indexOf('function approvalCount(chat)')),context);
  const chat={id:'chat',question_count:1,unanswered_question_ids:['two']};
  context.currentStatus={execution:{chat:{question_count:1,async_question_ids:['one']}}};
  assert.equal(context.questionCount(chat),0);
  context.currentStatus.execution.chat.async_question_ids.push('two');
  assert.equal(context.questionCount(chat),1);
  context.connected=false;assert.equal(context.questionCount(chat),1);
});

test('the attention link and To reply agree on ordinary questions, approvals and scoped chats',()=>{
 const {context,doc}=questionFixture();
 const chats=[{id:'chat',question_count:2},{id:'other',question_count:1},
  {id:'child',subagent:true,question_count:1},{id:'old',archived:true,question_count:2}];
 Object.assign(context,{chats,catalogMore:false,currentStatus:{execution:{other:{approval_count:1},child:{approval_count:1}}}});
 vm.runInNewContext(app.slice(app.indexOf('function mainChats()'),app.indexOf("el('other-requests').addEventListener"))+
   app.slice(app.indexOf('function questionCount(chat)'),app.indexOf('function renderApprovals()')),context);
 const button=doc.getElementById('other-requests');
 assert.deepEqual([...context.waitingForReply()].sort(),['chat','other']);
 context.updateOtherRequests();assert.equal(button.textContent,'Another chat needs attention ›');
 context.currentStatus.execution={};context.updateOtherRequests();assert.equal(button.hidden,false);
 chats[1].question_count=0;context.updateOtherRequests();assert.equal(button.hidden,true);
 context.currentStatus.execution={elsewhere:{approval_count:1}};context.catalogMore=true;
 assert.deepEqual([...context.waitingForReply()].sort(),['chat','elsewhere']);
 context.connected=false;context.updateOtherRequests();assert.equal(button.hidden,true);
});

test('working and main counts use the same scope while dedicated archived and subagent filters still work',()=>{
 const nodes={search:{value:''},'project-filter':{value:''},'chat-filter':{value:'working'}};
 const ctx={chats:[{id:'work'},{id:'other',subagent:true},{id:'closed',archived:true},{id:'done'}],
  el:id=>nodes[id],workingChat:c=>c.id!=='done',inboxView:'working'};
 vm.runInNewContext(app.slice(app.indexOf('function visibleChats()'),app.indexOf('function renderProjects()')),ctx);
 for(const [view,ids]of [['working',['work']],['active',['work','done']],['archived',['closed']],['subagents',['other']]]){
  nodes['chat-filter'].value=view;assert.deepEqual([...ctx.visibleChats()].map(row=>row.id),ids);
 }
});

test('idle mobile Send uses inline feedback and preserves a failed open warning',async()=>{
 for(const opened of [true,false]){
  const f=composerFixture(async()=>({state:'queued',desktop_opened:opened,queue_item_id:'native',message:opened?'queued':'Open the chat on your Mac.'}));
  let wake=0,notice=null,revealed=false;
  Object.assign(f.context,{deliveryMode:'queue_and_open',queueUI:{reveal(){revealed=true;}},conversationPoll:{wake(){wake++;}},showCommandResult(message){notice=message;}});
  await f.submit();
  assert.equal(wake,1);assert.equal(revealed,!opened);assert.equal(f.calls.length,1);assert.equal(f.calls[0].mode,'auto');
  assert.equal(notice,opened?'Queued on your Mac.':'Open the chat on your Mac.');
 }
});

test('a waiting bubble keeps its photo and offers the same edit control as the queue',async()=>{
 const f=queueFixture();f.data.control.live={};const card=f.ui.waitingMessage(f.item,f.data,'Waiting for Mac');
 const nodes=walk(card);
 assert.equal(nodes.filter(n=>n.textContent==='Original').length,1);
 assert.ok(nodes.some(n=>n.tag==='img'));assert.ok(nodes.some(n=>n.textContent==='Waiting for Mac'));
 const options=nodes.find(n=>n.tag==='details');assert.equal(options.open,false);
 await walk(options).find(n=>n.dataset.action==='edit').emit('click');
 assert.equal(f.doc.getElementById('queue-message').value,'Original');
 assert.equal(f.calls.length,0);
});

test('working chats only offer Edit and Delete even with live access',()=>{
 const f=queueFixture();
 for(const row of [f.rendered,f.ui.waitingMessage(f.item,f.data,'Waiting')]){
  assert.deepEqual(walk(row).map(n=>n.dataset.action).filter(Boolean),['edit','delete']);
 }
});
test('Send now requires the displayed chat to still be idle',async()=>{
 for(const live of [{queue_steer:true,execution:{turn_id:'turn-1'}},{send_now:true},{}]){
  const f=queueFixture(),current={...f.data,control:{available:true,live}};
  const idle=f.ui.render({...f.data,control:{live:{send_now:true}}});
  f.setChat(current);
  await walk(idle).find(n=>n.dataset.action==='send').emit('click');
  assert.equal(f.sent()?.item,live.send_now?f.item:undefined);
  assert.equal(f.refreshes(),1);
 }
});

test('recorded activity after a refused connection exposes Edit and Delete but does not offer Steer',()=>{
 const f=queueFixture();
 f.data.control.live={stage:'listener_refused',queue_steer_reconnect:true};
 f.data.last_recorded_turn={status:'inProgress',turn_id:'turn-1'};
 for(const container of [f.ui.render(f.data),f.ui.waitingMessage(f.item,f.data,'Waiting')]){
  const actions=walk(container).map(node=>node.dataset.action);
  assert.ok(actions.includes('edit'));assert.ok(actions.includes('delete'));assert.ok(!actions.includes('steer'));
 }
});

test('a queued question displays delivery status without offering another send or steer',()=>{
 const f=questionFixture(),ctx=f.context,chat=ctx.selectedData;
 chat.control.live={queue_steer:true,execution:{turn_id:'turn-1'}};
 Object.assign(chat.questions[0],{delivery:'queued',queued_message:{id:'queued-answer',revision:'rev',can_steer:true}});
 ctx.renderQuestions();
 const nodes=walk(f.doc.getElementById('question-cards'));
 assert.ok(nodes.some(n=>n.textContent==='Your reply is queued.'));
 assert.ok(!nodes.some(n=>/Steer|Send reply/.test(n.textContent)));
});

test('a chat waiting for acknowledgement leaves another chat able to send',async()=>{
 let acknowledge;
 const f=composerFixture(async ctx=>ctx.selected==='chat-1'?new Promise(resolve=>acknowledge=resolve):{state:'queued'});
 const a=f.submit();
 await f.submit();
 assert.equal(f.calls.length,1);
 f.context.selected='chat-2';f.doc.getElementById('instruction').value='Independent';
 await f.submit();
 assert.deepEqual(f.calls.map(c=>c.thread_id),['chat-1','chat-2']);
 assert.deepEqual([...f.context.sendingChats],['chat-1']);
 acknowledge({state:'queued'});await a;
 assert.equal(f.context.sendingChats.size,0);
});
test('a changed draft reconciles the original uncertain send before sending itself',async()=>{
 let n=0;
 const f=composerFixture(async()=>{if(!n++)throw Error('Lost acknowledgement');return {state:'queued'};});
 const paths=[],api=f.context.api;f.context.api=(url,opts)=>{paths.push(url);return api(url,opts);};
 await f.submit();
 const input=f.doc.getElementById('instruction');
 input.value='Second message';f.drafts.set('chat-1',input.value);
 await f.submit();
 assert.equal(input.value,'Second message');assert.equal(f.drafts.get('chat-1'),input.value);
 await f.submit();
 assert.deepEqual(paths,['/api/command','/api/command/receipt','/api/command']);
 assert.deepEqual(f.calls.map(c=>c.message),['My photo message','My photo message','Second message']);
 assert.deepEqual(f.calls[0],f.calls[1]);
});

function modelFixture(direct=false){
 const doc=document(),el=id=>doc.getElementById(id),calls=[],opened=[];
 const context={el,Option:class{constructor(name,value){this.name=name;this.value=value;}},
   selected:'chat',selectedData:{id:'chat',control:{available:true,model_copy:true,live:{model_selection:direct}},
     details:{model:'a',reasoning_effort:'max'},last_recorded_turn:{turn_id:'turn-1',status:'completed'}},
   workingChat:()=>false,connected:true,selectionVersion:1,authVersion:1,modelSaving:false,
   modelAttempts:new Map(),commandAttempts:new Map(),photoUploads:new Map(),drafts:new Map([['chat','text']]),
   currentStatus:{models:[{name:'A',id:'a',efforts:['high','max']},{name:'B',id:'b',efforts:['high','max']}]},
   effortLabel:String,crypto:{randomUUID:()=> 'request-'+calls.length},showCommandResult(){},updateComposer(){},
   selectChat:async id=>{opened.push(id);context.selected=id;},refreshChat:async()=>{},refreshAll:async()=>{},
   post:async(path,data)=>{calls.push([path,data]);return {...data,thread_id:direct?'chat':'copy',state:direct?'updated':'created'};}};
 vm.runInNewContext(app.slice(app.indexOf('let modelDialogChat='),app.indexOf('let nextQueuePreparation=')),context);
 el('model-trigger').emit('click');
 el('effort-choice').value='high';el('effort-choice').emit('change');
 el('model-choice').value='b';el('model-choice').emit('change');
 return {context,calls,opened,el,submit:()=>el('model-form').emit('submit')};
}
test('model copy needs explicit review for the current turn and copies only unsent text',async()=>{
 const f=modelFixture();
 assert.equal(f.el('effort-choice').value,'high');
 await f.submit();assert.equal(f.calls.length,0);
 f.context.selectedData.last_recorded_turn.turn_id='turn-2';
 await f.submit();assert.equal(f.calls.length,0);
 assert.equal(f.el('model-apply').textContent,'Confirm & open copy');
 await f.submit();
 assert.equal(f.calls.length,1);
 const [path,data]=f.calls[0];
 assert.equal(path,'/api/model/copy');
 assert.deepEqual({...data},{thread_id:'chat',model:'b',effort:'high',command_id:'request-0',turn_id:'turn-2',confirmed:true});
 assert.deepEqual(f.opened,['copy']);
 assert.deepEqual([...f.context.drafts],[['chat','text'],['copy','text']]);
});
test('direct model setting verifies the result and never creates a chat',async()=>{
 const f=modelFixture(true);
 await f.submit();
 assert.equal(f.calls[0][0],'/api/model');
 assert.equal(f.el('model-dialog').open,false);
 assert.equal(f.opened.length,0);
});
test('reconnection during copy review cannot silently change the original',async()=>{
 const f=modelFixture();
 await f.submit();
 f.context.selectedData.control.live.model_selection=true;
 await f.submit();
 assert.equal(f.calls.length,0);
 assert.equal(f.el('model-apply').textContent,'Apply to this chat');
});
test('model picker guards stale, busy, offline, read-only and queued chats',async()=>{
 for(const change of [c=>c.selected='other',c=>c.connected=false,c=>c.selectedData.archived=true,
    c=>c.selectedData.control.available=false,c=>c.selectedData.pending_instructions=[{}],
    c=>c.commandAttempts.set('chat',{}),c=>c.photoUploads.set('chat',1),c=>c.workingChat=()=>true]){
  const f=modelFixture();await f.submit();change(f.context);await f.submit();
  assert.equal(f.calls.length,0);
 }
});
test('lost model receipt reuses the original token and rejects mismatched replies',async()=>{
 const f=modelFixture(),ids=[];
 f.context.post=async(path,data)=>{ids.push(data.command_id);if(ids.length===1)throw Error('lost');return {...data,state:'created',model:'wrong',thread_id:'copy'};};
 let count=0;f.context.crypto.randomUUID=()=>String(++count);
 for(let i=0;i<4;i++)await f.submit();
 assert.deepEqual(ids,['1','1']);assert.equal(f.opened.length,0);assert.equal(f.el('model-dialog').open,true);
});
test('failed connection preserves the answer, then a waiting agent acknowledges it once',async()=>{
 const f=questionFixture(),{context:c}=f;
 const form=()=>walk(c.el('question-cards')).find(n=>n.tag==='form');
 const textarea=()=>form().children.find(n=>n.tag==='textarea');
 textarea().value='Keep this answer';await textarea().emit('input');
 c.api=async()=>{throw Object.assign(Error('No connection'),{result:{retryable:true}});};
 await form().emit('submit');assert.equal(textarea().value,'Keep this answer');
 c.selectedData.questions[0].receiver_ready=true;c.renderQuestions();
 assert.ok(walk(form()).some(n=>n.textContent==='Connected again. Tap Send reply.'));
 c.api=async(path,opts)=>{assert.equal(JSON.parse(opts.body).answer,'Keep this answer');return {state:'received'};};
 await form().emit('submit');assert.equal(c.selectedData.questions.length,0);
 assert.equal(c.el('questions-dialog').open,false);
});
test('dispatch starts before transcript layout and only a stale read is cancelled after acceptance',async()=>{
 const trace=[];
 const f=composerFixture(async()=>{trace.push('post');return {state:'sent',client_id:'ok'};});
 Object.assign(f.context,{deliveryMode:'send',chatRefreshPromise:{waiting:true},
  cancelConversationReads(){trace.push('cancel read');},conversationPoll:{wake(){trace.push('wake');}},
  renderMessages(){trace.push('render');}});
 await f.submit();
 assert.equal(trace[0],'post');
 assert.deepEqual(trace.slice(-2),['cancel read','wake']);
 assert.equal(f.calls.length,1);
});
