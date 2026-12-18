"use strict";
window.CompanionNewChat={install({api,post,preparePhoto,isConnected,onCreated,getVersion,draftStore,getRecentProjects=()=>[]}){
 const el=id=>document.getElementById(id),dialog=el('new-chat-dialog'),input=el('new-chat-prompt'),target=el('new-chat-target');
 let photos=[],uploading=false,busy=false,loadingTargets=false,draftId=crypto.randomUUID(),attempt=null,targets=[],version=0,openRequest=0,createdResult=null,restored=false;
 let destinationId='',lastProject='',previewKey='',shortcuts=[];
 function canStart(){
  return !busy&&!loadingTargets&&!uploading&&isConnected()&&Boolean(attempt||(!createdResult&&targets.some(t=>t.available&&t.id===target.value)&&(input.value.trim()||photos.length)));
 }
 function choose(id){
  if(loadingTargets||busy||attempt||createdResult)return;
  target.value=id;destinationId=id;result('');saveDraft();update();
 }
 function renderShortcuts(){
  const panel=el('new-chat-recent');
  shortcuts=[];panel.replaceChildren();
  // Shortcuts always name one specific, available folder. The full picker keeps every root.
  for(const key of new Set(['personal',...(targets.length?getRecentProjects():[])])){
   const matches=targets.filter(t=>t.project_key===key&&t.available);
   if(!key||!matches.length)continue;
   const matchingName=matches.filter(t=>t.name===t.folder);
   const choice=matches.length===1?matches[0]:matchingName.length===1?matchingName[0]:null;
   if(!choice)continue;
   const button=document.createElement('button');
   button.type='button';button.textContent=choice.id==='personal'?'Personal':choice.name;
   button.title=choice.name;button.value=choice.id;
   if(matches.length>1)button.setAttribute('aria-label',choice.name+' · '+choice.folder+' folder');
   button.addEventListener('click',()=>choose(choice.id));panel.append(button);shortcuts.push(button);
   if(shortcuts.length===3)break;
  }
  panel.hidden=shortcuts.length<2;
 }
 function result(message){el('new-chat-result').textContent=message;}
 function update(){
  const locked=busy||Boolean(attempt)||Boolean(createdResult);target.disabled=locked||loadingTargets||!targets.length;input.disabled=locked;
  el('new-chat-close').disabled=busy;el('new-chat-create').disabled=!canStart();
  el('new-chat-retry').hidden=locked||loadingTargets||targets.length>0;
  el('new-chat-count').textContent=input.value.length>=7500?String(8000-input.value.length):'';
  for(const button of shortcuts){button.disabled=target.disabled;button.setAttribute('aria-pressed',String(button.value===target.value));}
  el('new-chat-create').textContent=busy?'Starting…':attempt?'Check previous request':'Start chat';
  el('new-add-photo').disabled=locked||uploading||photos.length>=3||!isConnected();
  const destination=targets.find(t=>t.id===target.value);
  const showFolder=destination&&destination.id!=='personal'&&destination.folder!==destination.name&&targets.filter(t=>t.project_key===destination.project_key).length===1;
  el('new-chat-destination').textContent=loadingTargets?'Loading…':showFolder?destination.folder||'':'';
  el('new-chat-open').hidden=!createdResult?.thread_id;
  const key=JSON.stringify([locked,uploading,photos.map(photo=>photo.id)]);
  if(previewKey===key)return;
  previewKey=key;
  const panel=el('new-photo-drafts');panel.replaceChildren();panel.hidden=!photos.length&&!uploading;
  for(const photo of photos){const card=document.createElement('div');card.className='photo-draft';const image=document.createElement('img');image.src=photo.url;image.alt=photo.name;const remove=document.createElement('button');remove.type='button';remove.textContent='×';remove.className='remove-photo';remove.disabled=locked;remove.setAttribute('aria-label','Remove '+photo.name);
   remove.addEventListener('click',async()=>{photos=photos.filter(p=>p.id!==photo.id);saveDraft();update();try{await post('/api/photos/remove',{draft_id:draftId,photo_id:photo.id});}catch(error){result(error.message);}});card.append(CompanionViewer.thumbnail(image),remove);panel.append(card);}
  if(uploading){const note=document.createElement('span');note.textContent='Adding photo…';note.className='photo-progress';panel.append(note);}
 }
 function witness(value){try{if(value)sessionStorage.setItem('companion-new-chat',JSON.stringify({command_id:value.command_id}));else sessionStorage.removeItem('companion-new-chat');}catch(_){}}
 function saveDraft(){
  if(!draftStore)return;
  if(input.value||photos.length||attempt)draftStore.set('new',{text:input.value,photos,draftId,target:destinationId,project:lastProject,attempt});
  else draftStore.delete('new');
 }
 function restoreDraft(){
  if(restored)return;
  restored=true;const saved=draftStore?.get('new');
  if(saved){input.value=saved.text||'';photos=saved.photos||[];draftId=saved.draftId;destinationId=saved.target||'';lastProject=saved.project||'';attempt=saved.attempt||null;}
 }
 function reset(){restored=false;draftStore?.delete('new');version++;photos=[];uploading=false;busy=false;loadingTargets=false;attempt=null;createdResult=null;draftId=crypto.randomUUID();input.value='';el('new-chat-another').hidden=true;witness(null);result('');update();}
 async function open(projectKey=''){
  restoreDraft();
  const previous=destinationId,preserveDestination=Boolean(input.value.trim()||photos.length||attempt);
  if(!preserveDestination){destinationId='';lastProject=projectKey||'personal';}
  else if(!lastProject)lastProject=projectKey||'personal';
  if(!dialog.open)dialog.showModal();
  loadingTargets=true;targets=[];renderShortcuts();target.replaceChildren(new Option('Loading projects…',''));result('');update();const epoch=version,auth=getVersion(),request=++openRequest;
  try{
   const data=await api('/api/chat-targets');if(epoch!==version||request!==openRequest||auth!==getVersion()||!dialog.open)return;
   if(!data.available)throw new Error('New chat is unavailable while the desktop is disconnected.');
   targets=data.targets||[];target.replaceChildren();
   for(const choice of targets){const option=new Option(choice.name+(targets.filter(t=>t.project_key===choice.project_key).length>1?' · '+choice.folder:'')+(choice.available?'':' · Unavailable'),choice.id);option.disabled=!choice.available;target.append(option);}
   const desired=attempt?.target_id||(preserveDestination&&previous)||targets.find(t=>t.project_key===lastProject&&t.available)?.id;
   destinationId=desired||'';
   if(!targets.some(t=>t.id===desired&&t.available)){
    const missing=new Option('Choose a project…','');missing.disabled=true;target.append(missing);target.value='';
    result('This project is unavailable for new chats. Choose another destination explicitly.');
   }else target.value=desired;
   renderShortcuts();saveDraft();
   {let saved;try{saved=JSON.parse(sessionStorage.getItem('companion-new-chat'));}catch(_){}
    const requestId=attempt?.command_id||(!draftStore?.get('new')&&saved?.command_id);
    if(requestId){const previous=await api('/api/chats/creation?id='+encodeURIComponent(requestId));if(epoch!==version||request!==openRequest||auth!==getVersion())return;createdResult=previous;
     if(['sent','queued'].includes(previous.delivery?.state))attempt=null;
     result(previous.thread_id?'Your previous chat was created. Open it to check delivery before starting another.':previous.message);el('new-chat-another').hidden=false;}
   }
  }catch(error){if(epoch===version&&request===openRequest&&auth===getVersion()){targets=[];renderShortcuts();target.replaceChildren(new Option('Projects unavailable',''));result(error.message);}}
  finally{if(epoch===version&&request===openRequest&&auth===getVersion()){loadingTargets=false;update();}}
 }
 async function addFiles(files){
  if(busy||attempt||createdResult||uploading||!isConnected())return;const epoch=version,auth=getVersion();uploading=true;update();
  try{for(const file of files){if(photos.length>=3){result('Attach up to three photos.');break;}const data_url=await preparePhoto(file);if(epoch!==version||auth!==getVersion())return;const photo=await post('/api/photos',{draft_id:draftId,name:file.name||'Pasted photo',data_url});if(epoch!==version||auth!==getVersion())return;photos.push(photo);saveDraft();update();}}
  catch(error){if(epoch===version)result(error.message);}finally{if(epoch===version){uploading=false;update();}}
 }
 CompanionAttachments.install({addFiles,canAdd:()=>isConnected()&&!busy&&!attempt&&!createdResult&&!uploading,onError:result,getContext:()=>getVersion()+':'+version+':'+draftId,ids:{'photo-menu':'new-photo-menu','add-photo':'new-add-photo','choose-photo':'new-choose-photo','photo-input':'new-photo-input','instruction':'new-chat-prompt','paste-photo':'new-paste-photo'}});
 input.addEventListener('input',()=>{saveDraft();result('');update();});target.addEventListener('change',()=>choose(target.value));
 el('new-chat-retry').addEventListener('click',()=>open(lastProject));
 el('new-chat-close').addEventListener('click',()=>{if(!busy)dialog.close();});dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
 el('new-chat-open').addEventListener('click',async()=>{if(!createdResult?.thread_id)return;dialog.close();await onCreated(createdResult,null);});
 el('new-chat-another').addEventListener('click',()=>{reset();el('new-chat-another').hidden=true;});
 el('new-chat-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!canStart())return;
  const epoch=version,auth=getVersion();attempt=attempt||{command_id:crypto.randomUUID(),target_id:target.value,queue_if_offline:true,message:input.value.trim(),photos:photos.map(p=>p.id),draft_id:draftId};
  saveDraft();if(!draftStore)witness(attempt);busy=true;update();result('Creating your chat and connecting to the desktop…');
  try{
   let response;
   for(let i=0;i<3;i++){
    response=await post('/api/chats/create',attempt);if(epoch!==version||auth!==getVersion())return;
    if(response.delivery?.state!=='pending')break;
    result(response.delivery.message);if(i<2)await new Promise(done=>setTimeout(done,1000));
   }
   createdResult=response;
   if(response.delivery?.state==='unknown'||response.delivery?.state==='rejected'||response.delivery?.state==='blocked'){
    result((response.delivery.message||'Delivery could not be confirmed.')+' Open the chat before sending again.');el('new-chat-another').hidden=false;return;
   }
   const draft=['sent','queued'].includes(response.delivery?.state)?null:{message:attempt.message,photos:[...photos]};
   dialog.close();await onCreated(response,draft,{message:attempt.message,photos:[...photos]});reset();el('new-chat-another').hidden=true;
  }catch(error){if(epoch===version&&auth===getVersion()){
   if(error.result?.state==='rejected'||error.status===400||error.status===403){attempt=null;saveDraft();witness(null);}
   result(error.message+' Your question and photos are kept. An unchanged retry checks the same request.');
  }}finally{if(epoch===version){busy=false;update();}}
 });
 update();return {open,reset,hasDraft:()=>Boolean(input.value.trim()||photos.length||attempt||draftStore?.get('new')),isBusy:()=>busy||uploading};
}};
