"use strict";
// This also runs in old documents in place of a missing build. It must not
// depend on app.js, a particular DOM revision, or access to browser storage.
(()=>{
 const build='__BUILD__',page=document.querySelector('meta[name=companion-build]')?.content;
 if(window.CompanionStartup){
  window.CompanionStartup.check(build);
  return;
 }
 const booting=()=>!document.body||document.body.classList.contains('booting');
 const target=new URL(location.href);
 const retried=target.searchParams.has('recover');
 target.searchParams.set('recover',String(Date.now()));
 let failed=false,navigating=false,inboxPage='',reportedAt=-Infinity,reportedOK,reporting;
 function showRetry(){
  if(!booting())return;
  const message=document.getElementById('startup-message');
  if(!message)return;
  message.textContent=navigator.onLine===false?'You’re offline. Reconnect and reload the page.':'The app files didn’t finish loading. Reload the page to try again.';
  let link=document.querySelector('.startup-reload');
  if(!link){
   link=document.createElement('a');
   link.className='startup-reload quiet-button';link.textContent='Reload page';
   message.after(link);
  }
  link.href=target.href;
 }
 function retry(){
  if(!failed||navigating||!booting())return;
  if(!retried&&!document.hidden&&navigator.onLine!==false){
   navigating=true;
   try{location.replace(target.href);}catch(_){navigating=false;}
  }
  showRetry();
 }
 function recover(){
  if(failed||!booting())return;
  failed=true;
  clearTimeout(timer);
  // A stale parser-blocking script may run before the old page has a body.
  if(!document.body)document.addEventListener('readystatechange',showRetry,{once:true});
  document.addEventListener('visibilitychange',retry);
  window.addEventListener('online',retry);
  retry();
 }
 function interrupted(event){
  if(event.target===window||event.target?.tagName==='SCRIPT')recover();
 }
 const timer=setTimeout(recover,8000);
 window.addEventListener('error',interrupted,true);
 window.CompanionStartup={
  started(){
   clearTimeout(timer);
   window.removeEventListener('error',interrupted,true);
   return !failed;
  },
  check(current){
   if(current&&current!==page&&booting())recover();
   return failed;
  },
  complete(id){
   inboxPage=id;
   reporting=null;
   reportedAt=-Infinity;
   if(!retried||failed)return;
   const url=new URL(location.href);
   url.searchParams.delete('recover');
   try{history.replaceState(history.state,'',url.href);}catch(_){}
  },
  async rendered(request,ok=true){
   // A live list has reached the DOM. Never count a cached preview, a
   // background tab, or sign-in alone as evidence of a working inbox.
   if(!inboxPage||document.hidden||(ok&&!document.body.classList.contains('ready')))return;
   const id=inboxPage;
   // Never let a delayed success reach the Mac after a subsequent failure.
   while(reporting)await reporting;
   if(id!==inboxPage||document.hidden)return;
   if(reportedOK===ok&&performance.now()-reportedAt<25000)return;
   reportedAt=performance.now();reportedOK=ok;
   const header=ok?'X-Companion-Rendered':'X-Companion-Inbox-Failed';
   reporting=request('/api/ready',{headers:{[header]:id}}).catch(()=>{
    if(inboxPage===id)reportedAt=-Infinity;
   });
   await reporting;
   if(inboxPage===id)reporting=null;
  }
 };
 window.CompanionStartup.check(build);
})();
