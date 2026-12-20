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
 const ctx={authVersion:1,catalogLimit:40,catalogRevision:'',refreshing:false,connected:false,csrf:'',currentStatus:null,
  drafts:store,photoDrafts:store,commandAttempts:store,newChatDrafts:store,questionDrafts:{bind(){}},modelAttempts:store,updater:f,el:()=>({open:false}),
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
