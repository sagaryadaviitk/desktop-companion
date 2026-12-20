const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
function fixture(storage=new Map()){
 const nodes={'update-banner':{hidden:true},'update-reload':{addEventListener(n,f){this.click=f;}}};let draft=false,busy=false,interacting=false,reloads=0,restorable=true,warnings=0;
 const context={window:{},document:{getElementById:id=>nodes[id]},sessionStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)}};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/updates.js','utf8'),context);
 const updater=context.window.CompanionUpdates.install({loadedBuild:'a'.repeat(16),hasDraft:()=>draft,isBusy:()=>busy,isInteracting:()=>interacting,reload:()=>reloads++,canRestore:()=>restorable,onBusy:()=>warnings++});
 return {nodes,check:updater.check,reload:updater.reload,setDraft:v=>draft=v,setBusy:v=>busy=v,setInteracting:v=>interacting=v,setRestorable:v=>restorable=v,reloads:()=>reloads,warnings:()=>warnings};
}
test('idle tabs update once per build even if stale responses persist across a reload',()=>{
 const storage=new Map(),f=fixture(storage);assert.equal(f.check('b'.repeat(16)),true);assert.equal(f.reloads(),1);f.check('b'.repeat(16));assert.equal(f.reloads(),1);
 const reloaded=fixture(storage);assert.equal(reloaded.check('b'.repeat(16)),false);assert.equal(reloaded.nodes['update-banner'].hidden,false);
});
test('drafts, uploads, operations, and focused inputs prevent automatic reload',()=>{
 for(const mode of ['setDraft','setBusy','setInteracting']){
  const f=fixture();f[mode](true);f.check('b'.repeat(16));assert.equal(f.reloads(),0);assert.equal(f.nodes['update-banner'].hidden,false);
  f[mode](false);assert.equal(f.check('b'.repeat(16)),true);
 }
});
test('manual update restores a saved draft without confirmation and waits for ongoing operations',()=>{
 const f=fixture();f.setBusy(true);f.nodes['update-reload'].click();assert.equal(f.reloads(),0);assert.equal(f.warnings(),1);
 f.setBusy(false);f.setDraft(true);f.nodes['update-reload'].click();assert.equal(f.reloads(),1);
});
test('same, missing, and malformed builds never trigger a reload',()=>{
 const f=fixture();for(const build of ['a'.repeat(16),null,'bad','b'.repeat(100)]){assert.equal(f.check(build),false);assert.equal(f.nodes['update-banner'].hidden,true);}assert.equal(f.reloads(),0);
});

test('Home Screen Reload app uses the same draft and in-flight guards without needing an update banner',()=>{
 const f=fixture();f.setDraft(true);f.setRestorable(false);assert.equal(f.reload(),false);assert.equal(f.reloads(),0);assert.equal(f.warnings(),1);f.setRestorable(true);assert.equal(f.reload(),true);assert.equal(f.reloads(),1);
 f.setBusy(true);assert.equal(f.reload(),false);assert.equal(f.reloads(),1);assert.equal(f.warnings(),2);
});

test('a fresh status can update an idle phone tab while its chat catalog is still loading',async()=>{
 const f=fixture(),source=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const fragment=source.slice(source.indexOf('async function refreshWorkspace('),source.indexOf('async function changeCatalog('));
 let releaseCatalog;
 const catalog=new Promise(done=>{releaseCatalog=done;}),store={bind(){}};
 const ctx={workspaceEpoch:0,catalogEpoch:0,lastStatusCheck:0,statusError:"",selectedData:null,statusPromise:null,authVersion:1,catalogPageSize:40,catalogLimit:40,catalogRevision:'',refreshing:false,connected:false,csrf:'',currentStatus:null,
  inboxPreview:{save(){}},recentChats:store,drafts:store,photoDrafts:store,commandAttempts:store,newChatDrafts:store,questionDrafts:{bind(){}},modelAttempts:store,updater:f,el:()=>({open:false}),
  api:path=>path==='/api/status'?Promise.resolve({build:'b'.repeat(16)}):catalog};
 vm.runInNewContext(fragment,ctx);
 const refresh=ctx.refreshWorkspace();
 await new Promise(resolve=>setImmediate(resolve));
 const beforeCatalog=f.reloads();
 ctx.authVersion++;releaseCatalog({});await refresh;
 assert.equal(beforeCatalog,1);
});

test('reload from the list protects drafts in other chats and never persists approval input',()=>{
 const app=fs.readFileSync(__dirname+'/../web/app.js','utf8'),storage=new Map();
 const ctx={window:{},approvalUI:{hasDraft:()=>false},sessionStorage:{
  getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)}};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/conversation.js','utf8'),ctx);
 const stores=['drafts','photoDrafts','newChatDrafts','questionDrafts','commandAttempts','modelAttempts'];
 for(const name of stores){ctx[name]=ctx.window.CompanionConversation.draftMap(name);ctx[name].bind('browser');}
 vm.runInNewContext(app.slice(app.indexOf('function canRestoreDrafts()'),app.indexOf('if(window.CompanionUpdates)')),ctx);
 ctx.drafts.set('other','keep me');ctx.photoDrafts.set('other',[{id:'photo'}]);
 assert.equal(ctx.canRestoreDrafts(),true);
 for(const name of ['drafts','photoDrafts']){
  const restored=ctx.window.CompanionConversation.draftMap(name);restored.bind('browser');
  assert.equal(JSON.stringify(restored.get('other')),JSON.stringify(ctx[name].get('other')));
 }
 ctx.approvalUI.hasDraft=()=>true;
 assert.equal(ctx.canRestoreDrafts(),false);assert.equal(storage.size,2);
 ctx.approvalUI.hasDraft=()=>false;
 ctx.sessionStorage.setItem=()=>{throw Error('Storage full');};
 ctx.drafts.set('other','newer');assert.equal(ctx.canRestoreDrafts(),false);
});

function workspaceFixture(){
 const app=fs.readFileSync(__dirname+'/../web/app.js','utf8');
 const jobs=[],nodes={},classes=new Set(['booting']),el=id=>nodes[id]??={hidden:true,open:false,value:''};
 const store={bind(){}};
 const ctx={el,document:{body:{classList:{contains:key=>classes.has(key),add:(...names)=>names.forEach(key=>classes.add(key)),remove:(...names)=>names.forEach(key=>classes.delete(key)),toggle:(key,on)=>on?classes.add(key):classes.delete(key)}}},
   authVersion:0,workspaceEpoch:0,catalogEpoch:0,lastStatusCheck:0,statusPromise:null,catalogLimit:40,catalogRevision:'',catalogMore:false,
   catalogError:'',statusError:'',selectedData:null,refreshPromise:null,catalogReads:new Set(),
   inboxView:'recent',recentLimit:40,catalogPageSize:40,shownCount:40,markingAll:false,
   chats:[],projects:[],connected:true,csrf:'fixture',currentStatus:null,initialSelectionPending:true,starting:false,
   inboxPreview:{save(){}},recentChats:store,drafts:store,photoDrafts:store,commandAttempts:store,newChatDrafts:store,questionDrafts:store,modelAttempts:store,
   applyReadAcknowledgements(){},renderProjects(){},renderChats(){},renderUsage(){},renderPower(){},updateComposer(){},
   showNotice(message){ctx.notice=message;},newChatFlow:null,updater:null,refreshChat:async()=>true,
   api(path){return new Promise((resolve,reject)=>jobs.push({path,resolve,reject}));}};
 el('chat-filter').value='active';
 vm.runInNewContext(app.slice(app.indexOf('function showHistoryConnection('),app.indexOf('// Move the actual controls')),ctx);
 const take=path=>{const i=jobs.findIndex(job=>job.path===path);assert(i>=0,'Missing '+path);return jobs.splice(i,1)[0];};
 return {ctx,el,take,classes,jobs};
}

const page={chats:[{id:'A'}],projects:[],has_more:true,revision:'page'};
const statusOk={csrf:'test',draft_scope:'scope',mode:'remote',control:{available:true}};

test('the first inbox renders before slow status and remains readable on status failure',async()=>{
 const {ctx,el,take,classes}=workspaceFixture();
 const read=ctx.refreshAll();
 const status=take('/api/status');
 take('/api/chats?limit=40').resolve(page);
 assert.equal(await read,true);
 assert(classes.has('ready')&&classes.has('home-open'));assert.equal(ctx.chats[0].id,'A');
 status.reject(new Error('slow owner'));await ctx.statusPromise;
 assert.equal(ctx.chats[0].id,'A');assert.equal(el('new-chat').disabled,true);
 assert.equal(el('sidebar-retry').hidden,false);
 const retry=ctx.refreshAll();take('/api/status').resolve(statusOk);
 take('/api/chats?limit=40').resolve({unchanged:true});
 assert.equal(await retry,true);
 assert.equal(el('new-chat').disabled,false);assert.equal(el('sidebar-retry').hidden,true);
});

test('a first list failure surfaces a usable retry even after a later status succeeds',async()=>{
 const {ctx,el,take,classes}=workspaceFixture();
 const read=ctx.refreshAll();
 take('/api/chats?limit=40').reject(new Error('history busy'));
 assert.equal(await read,false);
 take('/api/status').resolve(statusOk);await ctx.statusPromise;
 assert(classes.has('booting'));assert.equal(el('startup-retry').hidden,false);
 assert.match(el('startup-message').textContent,/history busy/);
 const retry=ctx.refreshAll();
 take('/api/chats?limit=40').resolve(page);assert.equal(await retry,true);
 assert(!classes.has('booting'));assert.equal(el('sidebar-retry').hidden,true);
 const follow=ctx.refreshAll(true);take('/api/status').resolve(statusOk);
 take('/api/chats?limit=40').reject(new Error('transient'));
 assert.equal(await follow,false);assert.equal(ctx.chats[0].id,'A');
});

test('rapid complete catalog, recent, complete ignores late pages even at the same limit',async()=>{
 const {ctx,take,jobs}=workspaceFixture();
 const old=ctx.changeCatalog(null),previous=take('/api/chats');
 const middle=ctx.changeCatalog(40),limited=take('/api/chats?limit=40');
 const fresh=ctx.changeCatalog(null);
 take('/api/chats').resolve({...page,chats:[{id:'new'}],revision:'new'});
 assert.equal(await fresh,true);
 previous.resolve(page);limited.reject(new Error('old'));
 assert.equal(await old,false);assert.equal(await middle,false);
 assert.equal(ctx.chats[0].id,'new');assert.equal(ctx.catalogRevision,'new');assert.equal(ctx.catalogError,'');
 assert.equal(jobs.length,1);take('/api/status').resolve(statusOk);await ctx.statusPromise;
});

test('clearing a filter restores the explicitly loaded page and status is shared',async()=>{
 const {ctx,take,el,jobs}=workspaceFixture();
 ctx.catalogLimit=ctx.recentLimit=80;
 el('search').value='later';ctx.resetCatalogView();
 assert.equal(ctx.shownCount,40);take('/api/chats').resolve(page);await ctx.refreshPromise;
 el('search').value='';ctx.resetCatalogView();
 assert.equal(ctx.shownCount,80);
 take('/api/chats?limit=80').resolve(page);await ctx.refreshPromise;
 assert.equal(jobs.length,1);take('/api/status').resolve(statusOk);await ctx.statusPromise;
 assert.equal(ctx.catalogLimit,80);assert.equal(ctx.catalogMore,true);
});

test('revoked or suspended sessions ignore late list and control responses',async()=>{
 for(const field of ['workspaceEpoch','authVersion']){
  const {ctx,take,classes,el}=workspaceFixture();
  const old=ctx.refreshAll();const probe=ctx.statusPromise;ctx[field]++;
  take('/api/status').resolve(statusOk);take('/api/chats?limit=40').resolve(page);
  await Promise.all([old,probe]);assert.equal(ctx.chats.length,0);assert.equal(ctx.currentStatus,null);
  assert(classes.has('booting'));assert.equal(el('sidebar-retry').hidden,true);
 }
});
