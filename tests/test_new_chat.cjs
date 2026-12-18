const {test}=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const vm=require('node:vm');
function fixture(storage=new Map(),targetWait=null,draftStore,extra=[]){
 let seq=0,auth=1,posts=[],created=[],fail=false,delivery='sent';const nodes={};
 class Element{constructor(){this.dataset={};this.value='';this.hidden=false;this.disabled=false;this.listeners={};this.children=[];this.open=false;this.options=[];}addEventListener(n,f){this.listeners[n]=f;}replaceChildren(...items){this.children=items;this.options=[];if(this===nodes['new-chat-target'])this.value='';}append(...items){this.children.push(...items);this.options.push(...items);if(this===nodes['new-chat-target']&&!this.value)this.value=items[0]?.value||'';}setAttribute(){}showModal(){this.open=true;}close(){this.open=false;}}
 for(const id of ['new-chat-model','new-model-note','new-chat-retry','new-chat-count','new-chat-dialog','new-chat-prompt','new-chat-target','new-chat-result','new-chat-close','new-chat-create','new-chat-destination','new-add-photo','new-photo-drafts','new-chat-open','new-chat-another','new-chat-form'])nodes[id]=new Element();
 let attachment,models=[{id:'one',name:'One'},{id:'two',name:'Two'}];
 const root={window:{},document:{getElementById:id=>nodes[id],createElement:()=>new Element()},crypto:{randomUUID:()=> 'uuid-request-123456-'+seq++},Option:class{constructor(text,value){Object.assign(this,{text,value});}},sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)},setTimeout:done=>done(),CompanionAttachments:{install(options){attachment=options;}}};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/attachments.js','utf8'),root);
 root.CompanionViewer=root.window.CompanionViewer;
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/new_chat.js','utf8'),root);
 const flow=root.window.CompanionNewChat.install({draftStore,getModels:()=>models,getRecentProjects:()=>['project:one','project:one','missing'],api:async path=>{if(path.startsWith('/api/chats/creation'))return{state:'created',thread_id:'previous-chat'};if(typeof targetWait==='function')await targetWait();else if(targetWait)await targetWait;return{available:true,targets:[{id:'personal',name:'Personal chat',project_key:'personal',available:true},{id:'project-target',name:'Scripts',folder:'scripts',project_key:'project:one',available:true},...extra]};},post:async(path,payload)=>{posts.push({path,payload:JSON.parse(JSON.stringify(payload))});if(path==='/api/photos')return{id:'a'.repeat(32),url:'/api/photos/test',name:'Photo'};if(fail){fail=false;throw new Error('Lost connection');}return{state:'created',thread_id:'created-chat',delivery:{state:delivery,message:'Delivery '+delivery}};},preparePhoto:async()=> 'data:image/jpeg;base64,OWN_PHOTO',isConnected:()=>true,getVersion:()=>auth,onCreated:async(...args)=>created.push(args)});
 return {nodes,flow,models:v=>{models=v;flow.refreshModels();},pick(id,value){const el=nodes['new-chat-'+id];el.value=value;el.listeners.change();},posts,created,storage,attachment:()=>attachment,fail:()=>fail=true,delivery:v=>delivery=v,signOut:()=>auth++,type(value){nodes['new-chat-prompt'].value=value;nodes['new-chat-prompt'].listeners.input();},submit:()=>nodes['new-chat-form'].listeners.submit({preventDefault(){}})};
}
test('project context is selected, but closing and reopening keeps the drafted destination',async()=>{
 const f=fixture();await f.flow.open('project:one');assert.equal(f.nodes['new-chat-target'].value,'project-target');assert.equal(f.nodes['new-chat-create'].disabled,true);
 f.type('Explain this problem');f.nodes['new-chat-close'].listeners.click();await f.flow.open('personal');assert.equal(f.nodes['new-chat-target'].value,'project-target');assert.equal(f.flow.hasDraft(),true);
});
test('project picker stays disabled during loading and an unavailable project never silently becomes Personal',async()=>{
 let release;const wait=new Promise(resolve=>release=resolve),f=fixture(new Map(),wait);f.nodes['new-chat-target'].value='personal';const opening=f.flow.open('project:one');f.type('Question before projects finish loading');assert.equal(f.nodes['new-chat-target'].disabled,true);assert.equal(f.nodes['new-chat-create'].disabled,true);await f.submit();assert.equal(f.posts.length,0);release();await opening;assert.equal(f.nodes['new-chat-target'].value,'project-target');assert.equal(f.nodes['new-chat-target'].disabled,false);
 const missing=fixture();await missing.flow.open('project:missing');missing.type('Keep the intended project');assert.equal(missing.nodes['new-chat-target'].value,'');assert.equal(missing.nodes['new-chat-create'].disabled,true);
});
test('new-chat photo paste uses its own scope and submits a question without a naming field',async()=>{
 const f=fixture();await f.flow.open('project:one');f.type('Question about photo');await f.attachment().addFiles([{name:'Own.png'}]);
 assert.equal(f.posts[0].path,'/api/photos');assert.ok(f.posts[0].payload.draft_id);assert.equal(f.posts[0].payload.thread_id,undefined);
 await f.submit();const request=f.posts.find(p=>p.path==='/api/chats/create').payload;
 assert.equal(request.target_id,'project-target');assert.equal(request.message,'Question about photo');assert.equal(request.photos[0],'a'.repeat(32));assert.equal(request.title,undefined);assert.equal(request.model,undefined);assert.equal(f.created.length,1);assert.equal(f.created[0][1],null);assert.equal(f.flow.hasDraft(),false);assert.equal(f.storage.size,0);
});
test('lost acknowledgement keeps immutable input and retries the exact same creation identity',async()=>{
 const f=fixture();await f.flow.open('personal');f.type('Do not duplicate this');f.fail();await f.submit();assert.equal(f.nodes['new-chat-prompt'].disabled,true);assert.equal(f.created.length,0);
 const saved=JSON.parse(f.storage.get('companion-new-chat'));assert.deepEqual(Object.keys(saved),['command_id']);assert.equal(JSON.stringify(saved).includes('Do not duplicate'),false);
 await f.submit();assert.deepEqual(f.posts[0].payload,f.posts[1].payload);assert.equal(f.created.length,1);
});
test('only a known pending connection can poll; unknown delivery never automatically resends',async()=>{
 const pending=fixture();await pending.flow.open();pending.type('First question');pending.delivery('pending');await pending.submit();assert.equal(pending.posts.length,3);assert.equal(pending.created[0][1].message,'First question');
 const uncertain=fixture();await uncertain.flow.open();uncertain.type('Keep this question');uncertain.delivery('unknown');await uncertain.submit();assert.equal(uncertain.posts.length,1);assert.equal(uncertain.created.length,0);assert.equal(uncertain.flow.hasDraft(),true);assert.equal(uncertain.nodes['new-chat-open'].hidden,false);
});
test('a reload witness opens the previous chat and cannot create again until explicitly reset',async()=>{
 const storage=new Map([['companion-new-chat',JSON.stringify({command_id:'known-request-123456'})]]);const f=fixture(storage);await f.flow.open();assert.equal(f.nodes['new-chat-create'].disabled,true);assert.equal(f.nodes['new-chat-open'].hidden,false);assert.equal(f.attachment().canAdd(),false);await f.nodes['new-chat-open'].listeners.click();assert.equal(f.created[0][0].thread_id,'previous-chat');assert.equal(f.posts.length,0);
 f.nodes['new-chat-another'].listeners.click();assert.equal(f.storage.size,0);assert.equal(f.flow.hasDraft(),false);
});

test('a reloaded paired tab restores a new-chat draft, photo references and the original submission',async()=>{
 const store=new Map(),first=fixture(new Map(),null,store);await first.flow.open('project:one');first.type('Keep my first question');await first.attachment().addFiles([{name:'Sample.jpg'}]);
 const next=fixture(new Map(),null,store);await next.flow.open();assert.equal(next.nodes['new-chat-prompt'].value,'Keep my first question');assert.equal(next.nodes['new-chat-target'].value,'project-target');next.fail();await next.submit();
 const request=next.posts[0].payload;const reload=fixture(new Map(),null,store);await reload.flow.open();assert.equal(reload.posts.length,0);assert.equal(reload.nodes['new-chat-open'].hidden,false);await reload.submit();assert.deepEqual(reload.posts[0].payload,request);assert.equal(store.has('new'),false);
});

test('a queued first question opens the selected chat without copying the prompt into a second draft',async()=>{
 const f=fixture();await f.flow.open('project:one');f.type('First message');f.delivery('queued');await f.submit();
 assert.equal(f.posts.length,1);assert.equal(f.posts[0].payload.queue_if_offline,true);assert.equal(f.posts[0].payload.target_id,'project-target');
 assert.equal(f.created[0][0].delivery.state,'queued');assert.equal(f.created[0][1],null);assert.equal(f.flow.hasDraft(),false);
});
test('recent destinations are unique and typing preserves existing previews',async()=>{
 const f=fixture();await f.flow.open();
 const choices=f.nodes['new-chat-target'].children;
 assert.equal(choices.length,2);f.pick('target','project-target');
 assert.equal(f.nodes['new-chat-target'].value,'project-target');
 await f.attachment().addFiles([{name:'Photo.png'}]);
 const first=f.nodes['new-photo-drafts'].children[0];assert.ok(first);
 f.type('A more detailed question');assert.equal(f.nodes['new-photo-drafts'].children[0],first);
});
test('a lost draft destination must be replaced explicitly, even on the next open',async()=>{
 const store=new Map([['new',{target:'missing',draftId:'draft',text:'Keep this question'}]]);
 const f=fixture(new Map(),null,store);
 for(let n=0;n<2;n++){
  await f.flow.open('personal');assert.equal(f.nodes['new-chat-target'].value,'');
  await f.submit();assert.equal(f.posts.length,0);f.nodes['new-chat-close'].listeners.click();
 }
 await f.flow.open();f.pick('target','project-target');await f.submit();
 assert.equal(f.posts[0].payload.target_id,'project-target');
});
test('project lookup failure offers read-only retry with the intended project and draft',async()=>{
 let count=0;const f=fixture(new Map(),async()=>{if(!count++)throw new Error('Offline');});
 await f.flow.open('project:one');f.type('Pending');await f.submit();assert.equal(f.posts.length,0);
 const retry=f.nodes['new-chat-retry'];assert.equal(retry.hidden,false);await retry.listeners.click();
 assert.equal(retry.hidden,true);assert.equal(f.nodes['new-chat-target'].value,'project-target');
 assert.equal(f.nodes['new-chat-prompt'].value,'Pending');assert.equal(f.posts.length,0);
});

test('one ordered project picker preserves each folder and explicit selections',async()=>{
 const root={project_key:'project:one',name:'Scripts',folder:'Library',id:'root-two',available:true};
 const other={...root,project_key:'unrelated',name:'Other',id:'other'};
 const f=fixture(new Map(),null,new Map(),[other,root]);await f.flow.open();
 const choices=f.nodes['new-chat-target'].children;
 assert.deepEqual(choices.map(o=>o.value),['personal','project-target','root-two','other']);
 assert.deepEqual(choices.slice(1,3).map(o=>o.text),['Scripts · scripts','Scripts · Library']);
 f.pick('target','root-two');f.type('Use that folder');await f.flow.open();
 assert.equal(f.nodes['new-chat-target'].value,'root-two');
});
test('a restored missing model blocks delivery until explicitly replaced without dropping photos',async()=>{
 const store=new Map(),f=fixture(new Map(),null,store);await f.flow.open();
 f.pick('model','two');f.type('Remember this');await f.attachment().addFiles([{name:'Photo.png'}]);
 const restored=fixture(new Map(),null,store);restored.models([{id:'one'}]);await restored.flow.open();
 assert.equal(restored.nodes['new-chat-model'].value,'two');assert.equal(restored.nodes['new-model-note'].hidden,false);
 await restored.submit();assert.equal(restored.posts.length,0);
 restored.pick('model','one');assert.equal(restored.nodes['new-model-note'].hidden,true);await restored.submit();
 assert.equal(restored.posts[0].payload.model,'one');assert.equal(restored.posts[0].payload.photos.length,1);
});
test('catalog updates unlock the picker and an ambiguous retry preserves the exact model',async()=>{
 const f=fixture();f.models([]);await f.flow.open();f.type('Keep this');
 assert.equal(f.nodes['new-chat-model'].disabled,true);assert.equal(f.nodes['new-chat-create'].disabled,false);
 f.models([{id:'one'}]);assert.equal(f.nodes['new-chat-model'].disabled,false);
 f.pick('model','one');f.fail();await f.submit();f.models([]);
 assert.equal(f.nodes['new-chat-model'].disabled,true);await f.submit();
 assert.equal(f.posts[0].payload.model,'one');assert.deepEqual(f.posts[0],f.posts[1]);
 await f.flow.open();assert.equal(f.nodes['new-chat-model'].value,'');
});
