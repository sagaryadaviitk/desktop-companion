"use strict";
window.CompanionNewChat={install({api,post,preparePhoto,isConnected,onCreated,getVersion,draftStore,getRecentProjects=()=>[],getModels=()=>[]}){
 const el=id=>document.getElementById(id),dialog=el('new-chat-dialog'),input=el('new-chat-prompt'),target=el('new-chat-target');
 let photos=[],uploading=false,busy=false,loadingTargets=false,draftId=crypto.randomUUID(),attempt=null,targets=[],version=0,openRequest=0,createdResult=null,restored=false;
 let destinationId='',lastProject='',previewKey='',modelId='',modelKey='';
 const model=el('new-chat-model');
 const availableModel=()=>!modelId||getModels().some(item=>item.id===modelId);
 function renderModels(){
  const models=getModels(),missing=!availableModel();
  const key=JSON.stringify([models.map(item=>[item.id,item.name]),missing?modelId:'']);
  if(key!==modelKey){
   modelKey=key;
   model.replaceChildren(new Option('Mac default',''));
   for(const item of models)model.append(new Option(item.name||item.id,item.id));
   if(missing){
    const option=new Option(modelId+' · Unavailable',modelId);
    option.disabled=true;model.append(option);
   }
  }
  if(model.value!==modelId)model.value=modelId;
  const note=el('new-model-note');
  note.hidden=Boolean(attempt||createdResult||(!missing&&models.length));
  note.textContent=note.hidden?'':missing?'Choose an available model or Mac default.':'Only Mac default is available until models load.';
 }
 function refreshModels(){
  if(!dialog.open)return;
  renderModels();update();
 }
 function canStart(){
  return !busy&&!loadingTargets&&!uploading&&isConnected()&&Boolean(attempt||(!createdResult&&availableModel()&&targets.some(t=>t.available&&t.id===target.value)&&(input.value.trim()||photos.length)));
 }
 function choose(id){
  if(loadingTargets||busy||attempt||createdResult)return;
  target.value=id;destinationId=id;result('');saveDraft();update();
 }
 // Put recent projects first inside the picker, retaining every folder exactly once.
 function orderedTargets(items){
  const recent=[...new Set(['personal',...getRecentProjects()])];
  const rank=item=>{const i=recent.indexOf(item.project_key);return i<0?recent.length:i;};
  return [...items].sort((a,b)=>rank(a)-rank(b));
 }
 function result(message){el('new-chat-result').textContent=message;}
 function update(){
  const locked=busy||Boolean(attempt)||Boolean(createdResult);target.disabled=locked||loadingTargets||!targets.length;input.disabled=locked;
  el('new-chat-close').disabled=busy;el('new-chat-create').disabled=!canStart();
  el('new-chat-retry').hidden=locked||loadingTargets||targets.length>0;
  el('new-chat-count').textContent=input.value.length>=7500?String(8000-input.value.length):'';
  model.disabled=locked||(!modelId&&!getModels().length);
  el('new-chat-create').textContent=busy?'Starting…':attempt?'Check previous request':'Start chat';
  el('new-add-photo').disabled=locked||uploading||photos.length>=3||!isConnected();
  const destination=targets.find(t=>t.id===target.value);
  const showFolder=destination&&destination.id!=='personal'&&destination.folder!==destination.name&&targets.filter(t=>t.project_key===destination.project_key).length===1;
  el('new-chat-destination').textContent=showFolder?destination.folder||'':'';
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
  if(input.value||photos.length||attempt)draftStore.set('new',{text:input.value,photos,draftId,target:destinationId,project:lastProject,model:modelId,attempt});
  else draftStore.delete('new');
 }
 function restoreDraft(){
  if(restored)return;
  restored=true;const saved=draftStore?.get('new');
  if(saved){input.value=saved.text||'';photos=saved.photos||[];draftId=saved.draftId;destinationId=saved.target||'';lastProject=saved.project||'';attempt=saved.attempt||null;modelId=attempt?.model||saved.model||'';}
 }
 function reset(){restored=false;modelId='';model.value='';el('new-model-note').hidden=true;draftStore?.delete('new');version++;photos=[];uploading=false;busy=false;loadingTargets=false;attempt=null;createdResult=null;draftId=crypto.randomUUID();input.value='';el('new-chat-another').hidden=true;witness(null);result('');if(dialog.open)renderModels();update();}
 async function open(projectKey=''){
  restoreDraft();
  const previous=destinationId,preserveDestination=Boolean(input.value.trim()||photos.length||attempt);
  if(!preserveDestination){modelId='';destinationId='';lastProject=projectKey||'personal';}
  else if(!lastProject)lastProject=projectKey||'personal';
  if(!dialog.open)dialog.showModal();
  loadingTargets=true;targets=[];renderModels();target.replaceChildren(new Option('Loading projects…',''));result('');update();const epoch=version,auth=getVersion(),request=++openRequest;
  try{
   const data=await api('/api/chat-targets');if(epoch!==version||request!==openRequest||auth!==getVersion()||!dialog.open)return;
   if(!data.available)throw new Error('New chat is unavailable while the desktop is disconnected.');
   targets=orderedTargets(data.targets||[]);target.replaceChildren();
   for(const choice of targets){const option=new Option(choice.name+(targets.filter(t=>t.project_key===choice.project_key).length>1?' · '+choice.folder:'')+(choice.available?'':' · Unavailable'),choice.id);option.disabled=!choice.available;target.append(option);}
   const desired=attempt?.target_id||(preserveDestination&&previous)||targets.find(t=>t.project_key===lastProject&&t.available)?.id;
   destinationId=desired||'';
   if(!targets.some(t=>t.id===desired&&t.available)){
    const missing=new Option('Choose a project…','');missing.disabled=true;target.append(missing);target.value='';
    result('This project is unavailable for new chats. Choose another destination explicitly.');
   }else target.value=desired;
   saveDraft();
   {let saved;try{saved=JSON.parse(sessionStorage.getItem('companion-new-chat'));}catch(_){}
    const requestId=attempt?.command_id||(!draftStore?.get('new')&&saved?.command_id);
    if(requestId){const previous=await api('/api/chats/creation?id='+encodeURIComponent(requestId));if(epoch!==version||request!==openRequest||auth!==getVersion())return;createdResult=previous;
     if(['sent','queued'].includes(previous.delivery?.state))attempt=null;
     result(previous.thread_id?'Your previous chat was created. Open it to check delivery before starting another.':previous.message);el('new-chat-another').hidden=false;}
   }
  }catch(error){if(epoch===version&&request===openRequest&&auth===getVersion()){targets=[];target.replaceChildren(new Option('Projects unavailable',''));result(error.message);}}
  finally{if(epoch===version&&request===openRequest&&auth===getVersion()){loadingTargets=false;update();}}
 }
 async function addFiles(files){
  if(busy||attempt||createdResult||uploading||!isConnected())return;const epoch=version,auth=getVersion();uploading=true;update();
  try{for(const file of files){if(photos.length>=3){result('Attach up to three photos.');break;}const data_url=await preparePhoto(file);if(epoch!==version||auth!==getVersion())return;const photo=await post('/api/photos',{draft_id:draftId,name:file.name||'Pasted photo',data_url});if(epoch!==version||auth!==getVersion())return;photos.push(photo);saveDraft();update();}}
  catch(error){if(epoch===version)result(error.message);}finally{if(epoch===version){uploading=false;update();}}
 }
 CompanionAttachments.install({addFiles,canAdd:()=>isConnected()&&!busy&&!attempt&&!createdResult&&!uploading,onError:result,getContext:()=>getVersion()+':'+version+':'+draftId,ids:{'photo-menu':'new-photo-menu','add-photo':'new-add-photo','choose-photo':'new-choose-photo','photo-input':'new-photo-input','instruction':'new-chat-prompt','paste-photo':'new-paste-photo'}});
 model.addEventListener('change',()=>{
  if(busy||attempt||createdResult)return;
  modelId=model.value;result('');saveDraft();refreshModels();
 });
 input.addEventListener('input',()=>{saveDraft();result('');update();});target.addEventListener('change',()=>choose(target.value));
 el('new-chat-retry').addEventListener('click',()=>open(lastProject));
 el('new-chat-close').addEventListener('click',()=>{if(!busy)dialog.close();});dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
 el('new-chat-open').addEventListener('click',async()=>{if(!createdResult?.thread_id)return;dialog.close();await onCreated(createdResult,null);});
 el('new-chat-another').addEventListener('click',()=>{reset();el('new-chat-another').hidden=true;});
 el('new-chat-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!canStart())return;
  const epoch=version,auth=getVersion();attempt=attempt||{command_id:crypto.randomUUID(),target_id:target.value,...(modelId?{model:modelId}:{}),queue_if_offline:true,message:input.value.trim(),photos:photos.map(p=>p.id),draft_id:draftId};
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
 update();return {open,reset,refreshModels,hasDraft:()=>Boolean(input.value.trim()||photos.length||attempt||draftStore?.get('new')),isBusy:()=>busy||uploading};
}};
