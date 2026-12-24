"use strict";
let readRetryAt=0;
const el = id => document.getElementById(id);
let chats = [], selected = null, selectedData = null, csrf = "", lastSignature = "", currentStatus=null, pairingTimer=null;
let earlierResponses=new Map();
let messageMap = new Map(), nextBefore = null, loadedEarlier = false, loadingEarlier = false;
const drafts=CompanionConversation.draftMap('text'),newChatDrafts=CompanionConversation.draftMap('new-chat');
let projects=[], projectTones=new Map(), projectSignature="", panelSignature="", activeView="conversation", initialSelectionPending=true, conversationNeedsScroll=true;
let pendingSignature="",selectionVersion=0,authVersion=0,connected=false,starting=false;
const sendingChats=new Set();
const commandAttempts=CompanionConversation.draftMap('attempts');
const inboxPreview=CompanionConversation.inboxPreview();
const recentChats=CompanionConversation.recentChats();
let previewResponses=[];
const messageSignatures=new WeakMap();
let inboxView="recent",homeSignature="",deliveryMode="queue",markingAll=false,modelSaving=false;
let archiveRequest=null,archiving=false,closeArchiveRow=null;
const readAcknowledgements=new Map(),modelAttempts=CompanionConversation.draftMap('model-attempts');
const readRequests=new Set();
let displayedRevision=null,readFrame=0,refreshPromise=null,chatRequestVersion=0;
const catalogPageSize=40;
let catalogRevision='',conversationRevision='',chatRefreshPromise=null,catalogLimit=catalogPageSize;
let recentLimit=catalogPageSize,shownCount=catalogPageSize,catalogMore=false;
let workspaceEpoch=0,catalogEpoch=0,statusPromise=null,catalogError='',statusError='';
let lastStatusCheck=0;
const deliveryReceipts=CompanionConversation.receipts();
let conversationScroll=null,approvalUI=null,photoStorageBusy=false;
const loadedBuild=document.querySelector('meta[name=companion-build]').content;
let updater=null;
function hasUnsentDraft(){return Boolean(approvalUI?.hasDraft())||Boolean(newChatFlow?.hasDraft())||[...drafts.values()].some(value=>value.trim())||[...photoDrafts.values()].some(value=>value.length)||[...questionDrafts.values()].some(value=>typeof value==='string'?value.trim():value?.answer||value?.text);}
function executionStatus(chat){
  const selectedLive=selectedData?.id===chat.id?selectedData.control?.live?.execution:null;
  const catalogLive=currentStatus?.execution?.[chat.id];
  const latest=(selectedLive?.checked_at||0)>(catalogLive?.checked_at||0)?selectedLive:catalogLive;
  return CompanionConversation.status(chat.last_recorded_turn,latest,connected);
}
const workingChat=chat=>['working','recordedWorking'].includes(executionStatus(chat));
const questionDrafts=CompanionConversation.draftMap('questions'),questionBusy=new Set();
const questionErrors=new Map();
let questionSignature='';
const photoDrafts=CompanionConversation.draftMap('photos'),photoUploads=new Map();
let resultTimer=null;
let desktopOpenRequest=null;
let newChatFlow=null,healthFlow=null,resourceFlow=null,queueUI=null,connectingChat=false,followDesktopSelection=false,renamingChat=false;
function showCommandResult(message,temporary=false){clearTimeout(resultTimer);el("command-result").textContent=message;if(temporary)resultTimer=setTimeout(()=>{if(el("command-result").textContent===message)el("command-result").textContent="";},7000);}
const phoneLayout=window.matchMedia("(max-width:760px), (max-height:600px)");
const mobile=()=>phoneLayout.matches;
phoneLayout.addEventListener('change',()=>{if(document.body.classList.contains('ready'))renderChats();});
if(new URLSearchParams(location.search).get("embedded")==="1")document.body.classList.add("embedded");
const shortTime=value=>CompanionConversation.messageTime(value,'minute');

const refreshReads=new Set(),retryUsed=new Set(),conversationReads=new Set(),catalogReads=new Set();
let watchMarker='',watchMisses=0;
function cancelConversationReads(){
  watchMarker='';watchMisses=0;
  // Leave workspace reads and all command acknowledgements alone.
  chatRequestVersion++;
  chatRefreshPromise=null;
  for(const controller of conversationReads)controller.abort();
}
let chatWarning=null;
async function api(path, options = {}) {
  const version=authVersion,controller=new AbortController(),reading=!options.method||options.method==='GET',timer=setTimeout(()=>controller.abort(),reading?8000:20000);
  const endpoint=path.split('?')[0];
  const refresh=reading&&['/api/status','/api/auth/status','/api/chats','/api/chat'].includes(endpoint);
  if(refresh||(reading&&endpoint==='/api/resources'))refreshReads.add(controller);
  if(reading&&endpoint==='/api/chats')catalogReads.add(controller);
  if(reading&&endpoint==='/api/chat'&&!/[?&]before=/.test(path))conversationReads.add(controller);
  try{
    const request=()=>fetch(path,{cache:"no-store",...options,headers:{...options.headers,'X-Companion-UI':loadedBuild},signal:controller.signal});
    // One brief edge interruption can otherwise discard the current chat's
    // validator and force a full history reload. Keep the original deadline.
    const canRetry=()=>refresh&&!retryUsed.has(endpoint)&&version===authVersion&&!controller.signal.aborted&&!document.hidden&&navigator.onLine!==false&&Date.now()>=readRetryAt;
    let response;
    try{response=await request();}
    catch(error){if(!(error instanceof TypeError)||!canRetry())throw error;}
    if(!response||([502,504,530].includes(response.status)&&!response.headers.get('Retry-After')&&canRetry())){
      await new Promise(resolve=>setTimeout(resolve,150+Math.random()*150));
      if(canRetry()){
        // A continuing outage must not double traffic on every backoff tick.
        retryUsed.add(endpoint);
        response?.body?.cancel().catch(()=>{});
        response=await request();
      }else if(!response)throw new TypeError('Connection interrupted');
    }
    if(refresh&&controller.signal.aborted)throw new DOMException('Read cancelled','AbortError');
    if(response.status===304&&refresh&&version===authVersion)retryUsed.delete(endpoint);
    if(response.status===304&&path.startsWith('/api/chat?')){if(version!==authVersion)throw new Error('The browser session changed.');return {unchanged:true,watch:response.headers.get('X-Companion-Watch'),checked_at:Number(response.headers.get('X-Companion-Execution-Checked-At'))};}
    if(response.status===304&&(path==='/api/chats'||path.startsWith('/api/chats?limit='))){if(version!==authVersion)throw new Error('The browser session changed.');return {unchanged:true};}
    const data=await response.json().catch(()=>null);
    if(refresh&&controller.signal.aborted)throw new DOMException('Read cancelled','AbortError');
    if(version!==authVersion)throw new Error("The browser session changed. Please reconnect.");
    if(!response.ok){
      if(reading&&[429,502,503,504,530].includes(response.status)){
        const header=response.headers.get('Retry-After'),seconds=Number(header);
        const wait=header?(Number.isFinite(seconds)?seconds*1000:Date.parse(header)-Date.now()):0;
        if(Number.isFinite(wait)&&wait>0)readRetryAt=Math.max(readRetryAt,Date.now()+Math.min(60000,wait));
      }
      if(response.status===401&&data?.auth_required)lockScreen();throw Object.assign(new Error(data?.error||data?.message||(response.status===429?"Too many attempts. Wait a moment and try again.":`Your Mac could not complete the request (${response.status}). Try again.`)),{result:data,status:response.status});
    }
    if(!data)throw new Error("The connection returned an unexpected response. Try again.");
    if(refresh)retryUsed.delete(endpoint);
    if(path.startsWith('/api/chat?')){
      data.view_revision=response.headers.get('ETag')||'';
      data.watch=response.headers.get('X-Companion-Watch');
    }
    return data;
  }catch(error){
    if(error.name==="AbortError")throw new Error(navigator.onLine===false?"Your browser is offline.":"The connection timed out. Check your connection and try again.");
    if(error instanceof TypeError)throw new Error("Your Mac could not be reached. Check your connection and try again.");
    throw error;
  }finally{clearTimeout(timer);refreshReads.delete(controller);conversationReads.delete(controller);catalogReads.delete(controller);}
}

function lockScreen(){
  inboxPreview.clear();recentChats.clear();previewResponses=[];
  viewer.reset();
  el('file-search').value='';
  retryUsed.clear();chatWarning=null;
  renderResponses([]);
  followDesktopSelection=false;connectingChat=false;
  earlierResponses.clear();authVersion++;selectionVersion++;sendingChats.clear();deliveryReceipts.reset();chatRefreshPromise=null;connected=false;currentStatus=null;pendingSignature="";commandAttempts.clear();
  inboxView="recent";homeSignature="";deliveryMode="queue";readAcknowledgements.clear();modelAttempts.clear();
  displayedRevision=null;readRequests.clear();refreshPromise=null;cancelAnimationFrame(readFrame);el('pull-refresh').hidden=true;
  catalogRevision='';conversationRevision='';recentLimit=shownCount=catalogLimit=catalogPageSize;
  workspaceEpoch++;lastStatusCheck=0;starting=false;catalogMore=false;catalogError=statusError='';statusPromise=null;
  for(const controller of refreshReads)controller.abort();
  photoDrafts.clear();photoUploads.clear();clearTimeout(resultTimer);renderPhotoDrafts();questionDrafts.clear();questionBusy.clear();questionErrors.clear();questionSignature='';el('questions-banner').hidden=true;el('question-cards').replaceChildren();
  for(const id of ['file-sheet','filter-sheet','usage-dialog','model-dialog','phone-dialog','photo-storage-dialog','questions-dialog','host-dialog','new-chat-dialog','account-dialog','chat-actions-dialog','system-dialog'])if(el(id).open)el(id).close();
  newChatFlow?.reset();newChatDrafts.clear();el('new-chat').disabled=true;
  if(el('archive-dialog').open)el('archive-dialog').close();
  archiveRequest=null;archiving=false;
  healthFlow?.reset();resourceFlow?.reset();el('host-details').replaceChildren();el('usage-details').replaceChildren();
  el('other-requests').hidden=true;
  queueUI?.reset();approvalUI?.reset();el('photo-storage-drafts').replaceChildren();el('photo-storage-status').textContent='';
  chats=[];projects=[];selected=null;selectedData=null;csrf="";lastSignature="";panelSignature="";projectSignature="";initialSelectionPending=true;messageMap.clear();nextBefore=null;loadedEarlier=false;
  el("chat-rows").replaceChildren();el("messages").replaceChildren();el("pending").replaceChildren();el("instruction").value="";
  drafts.clear();
  el('inbox-message').textContent='';
  el("search").value="";el("chat-filter").value="active";el("projects").hidden=true;el("projects-toggle").setAttribute("aria-pressed","false");
  renderPower();
  el('weekly-level').setAttribute('stroke-dasharray','0 100');
  el('weekly-value').textContent='Checking…';el('weekly-usage').dataset.tone='neutral';el('weekly-usage').classList.remove('low','stale');el('inbox-overview').replaceChildren();el('home-chats').replaceChildren();
  for(const id of ["projects","changes-panel","details-panel"])el(id).replaceChildren();
  el("project-filter").replaceChildren(new Option("All projects & folders",""));el("workspace-summary").textContent="";
  el("render-progress").hidden=true;el("title").textContent="Choose a conversation";el("activity").textContent="";el("command-result").textContent="";
  el("instruction").disabled=true;el("send").disabled=true;
  document.body.classList.remove("booting","ready","chat-open");document.body.classList.add("signed-out");
  setView("conversation");updateComposer();
}

function showNotice(message){
  if(!message&&chatWarning?.id===selected&&!document.body.classList.contains('home-open'))message=chatWarning.message;
  el("notice-text").textContent=message;el("notice").hidden=!message;
}
let expandedChat=null;
function effortLabel(value){return value==='xhigh'?'Extra high':value.charAt(0).toUpperCase()+value.slice(1);}
function updateComposer(){
  const sending=sendingChats.has(selected);
  el('chat-options').disabled=!selectedData;
  const panel=el("messages"),atBottom=conversationScroll?.following()??panel.scrollHeight-panel.scrollTop-panel.clientHeight<100;
  const input=el("instruction"),available=Boolean(selectedData?.control?.available);
  const photoCount=(photoDrafts.get(selected)||[]).length,uploading=photoUploads.get(selected)||0;
  document.querySelector('.composer-area').classList.toggle('has-draft',Boolean(input.value.trim()||photoCount));
  el('add-photo').disabled=!available||!connected||sending||uploading>0||photoCount>=3;
  renderPhotoDrafts();
  // A temporary connection failure must never prevent drafting. Sending still
  // requires a fresh, available control channel below.
  input.disabled=selectedData?Boolean(selectedData.archived):!chats.some(chat=>chat.id===selected&&!chat.archived);
  if(!available||!connected){
    pendingSignature='';
    for(const button of document.querySelectorAll('.queue-action'))button.disabled=true;
  }
  el('queue-save').disabled=!available||!connected||Boolean(queueUI?.isBusy());
  const live=selectedData?.control?.live||{},canSend=live.send_now===true;
  const refused=live.stage==='listener_refused';
  input.placeholder=!available?'Draft a message…':'Message Codex…';
  const active=Boolean(available&&!canSend&&workingChat(selectedData));
  deliveryMode=canSend?'send':selectedData?.control?.queue_and_open&&!active?'queue_and_open':'queue';
  const retrying=Boolean(commandAttempts.get(selected)?.retrying);
  el("send").disabled=!available||!connected||sending||uploading>0||!retrying&&!input.value.trim()&&!photoCount;
  const label=retrying?'Check previous send':deliveryMode==='send'?'Send message':deliveryMode==='queue_and_open'?'Send via Mac queue':'Queue follow-up';
  el("send").setAttribute("aria-label",sending?'Sending…':label);el('send').querySelector('.send-label').textContent=label;
  const status=el('control-status');
  status.classList.toggle('desktop-unavailable',(refused||active)&&available&&connected);
  if(!selectedData)status.textContent='Checking Mac…';
  else status.textContent=!connected?'You can keep drafting. Reconnect to send your message.':
    !available?(selectedData.control.reason||'Sending is unavailable. You can keep drafting.'):
    retrying?'Check the previous request before sending a new message.':
    active?'Follow-ups wait until the current reply finishes.':
    deliveryMode==='queue_and_open'?'':canSend?'Send a new message to this desktop chat.':'Messages stay queued until the Mac picks them up.';
  el('connect-chat').hidden=!available||!connected||live.connected===true||live.model_selection===true;
  el('connect-chat').disabled=connectingChat||sending;
  el('connect-chat').textContent=connectingChat?'Syncing with Mac…':'Sync with Mac';
  el('connect-chat').setAttribute('aria-busy',String(connectingChat));
  const model=live.model||selectedData?.details?.model;
  status.classList.toggle('routine',available&&connected&&!active&&!retrying&&deliveryMode==='send');
  const modelName=(currentStatus?.models||[]).find(item=>item.id===model)?.name||model;
  const effort=live.effort||selectedData?.details?.reasoning_effort;
  el('model-label').textContent=modelName&&modelName!=='Unknown'?modelName:'Model';
  el('effort-label').textContent=effort?effortLabel(effort):'';
  el('model-trigger').disabled=!selectedData||sending||modelSaving;
  el('model-trigger').setAttribute('aria-label','Model and reasoning, '+el('model-label').textContent+(effort?', '+effortLabel(effort):''));
  const expand=el('expand-draft');
  if(expandedChat!==selected||(!input.value&&document.activeElement!==input))expandedChat=null;
  const expanded=Boolean(expandedChat);
  const phone=mobile(),composer=el('composer');
  const writing=phone&&Boolean(input.value||photoCount||uploading||document.activeElement===input||
    composer.classList.contains('writing')&&composer.contains(document.activeElement));
  composer.classList.toggle('writing',writing);
  expand.hidden=phone?!writing:!input.value;
  expand.setAttribute('aria-pressed',String(expanded));
  expand.setAttribute('aria-label',expanded?'Collapse draft':'Expand draft');
  expand.querySelector('path').setAttribute('d',expanded?'M20 10h-6V4m0 6 7-7M4 14h6v6m0-6-7 7':'M14 4h6v6m0-6-7 7M4 14v6h6m-6 0 7-7');
  const count=input.value.length;el("composer-meta").hidden=count<7000;el("draft-count").textContent=count>=7000?`${count.toLocaleString()} / 8,000`:"";el("draft-count").classList.toggle("limit",count>=8000);
  const height=CompanionShell.viewportBounds(window.visualViewport,window.innerHeight)?.height||window.innerHeight;
  const promptVisible=!el('questions-banner').hidden||!el('approvals-banner').hidden;
  const limit=CompanionShell.draftHeight(height,expanded,phone,photoCount>0||uploading>0,promptVisible);
  CompanionShell.sizeInput(input,limit,expanded,phone?44:52);
  if(atBottom&&activeView==="conversation")jumpLatest();
}
function jumpLatest(){const panel=el("messages");if(conversationScroll)conversationScroll.bottom();else panel.scrollTop=panel.scrollHeight;conversationNeedsScroll=false;updateJump();scheduleMarkViewed();}
function updateJump(){const panel=el("messages");el("jump-latest").hidden=!selected||activeView!=="conversation"||!CompanionConversation.showJump(panel);}

function inConversation(){return selected&&activeView==='conversation'&&!document.hidden&&!document.querySelector('dialog[open]')&&!document.body.classList.contains('home-open')&&(!mobile()||document.body.classList.contains('chat-open'));}
function scheduleMarkViewed(){cancelAnimationFrame(readFrame);readFrame=requestAnimationFrame(()=>markViewed());}
function applyReadAcknowledgements(){for(const chat of chats)if(readAcknowledgements.has(chat.id)&&readAcknowledgements.get(chat.id)===chat.message_revision)chat.unread=false;}
async function markViewed(){
  const revision=selectedData?.message_revision,id=selected;
  const panel=el('messages'),version=authVersion,key=version+':'+id;
  if(!connected||!revision||displayedRevision!==revision||!inConversation()||panel.clientHeight===0||panel.scrollHeight-panel.scrollTop-panel.clientHeight>100||readRequests.has(key)||readAcknowledgements.get(id)===revision)return;
  readRequests.add(key);
  try{await api('/api/read-state',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:id,revision,operation:'read'})});if(version!==authVersion)return;readAcknowledgements.set(id,revision);const chat=chats.find(chat=>chat.id===id);if(chat?.message_revision===revision)chat.unread=false;renderChats();}
  catch(_){/* A newer revision must be displayed before it can be marked seen. */}
  finally{readRequests.delete(key);if(version===authVersion&&id===selected&&selectedData?.message_revision!==revision)scheduleMarkViewed();}
}

function mainChats(){return chats.filter(chat=>!chat.archived&&!chat.subagent);}
function waitingForReply(main=mainChats()){
  const waiting=new Set(main.filter(chat=>questionCount(chat)>0||approvalCount(chat)>0).map(chat=>chat.id));
  // A live approval can belong to a chat outside the first page. Once the
  // complete list arrives, only count rows the To reply filter can display.
  if(connected&&catalogMore)for(const [id,state] of Object.entries(currentStatus?.execution||{})){
    if(state?.approval_count&&!chats.some(chat=>chat.id===id))waiting.add(id);
  }
  return waiting;
}
function updateOtherRequests(waiting=waitingForReply()){
  const button=el('other-requests');
  const home=document.body.classList.contains('home-open');
  const other=waiting.size-Number(waiting.has(selected));
  button.hidden=!connected||!other||home;
  if(!button.hidden)button.textContent=other===1?'Another chat needs attention ›':other+' other chats need attention ›';
}
el('other-requests').addEventListener('click',()=>{
  chooseInbox('reply');
});
function renderHome(visible=visibleChats()){
  const main=mainChats(),unread=main.filter(chat=>chat.unread);
  const waiting=waitingForReply(main);
  updateOtherRequests(waiting);
  const replies=waiting.size;
  for(const [view,count] of [['unread',unread.length],['reply',replies]]){
    const badge=el(view+'-count');
    badge.hidden=!count;
    badge.textContent=count>99?'99+':String(count);
    badge.title=String(count);
    el('quick-'+view).setAttribute('aria-label',(view==='reply'?'To reply':'Unread')+(count?' '+count:''));
  }
  for(const view of ['recent','unread','working','reply'])el('quick-'+view).setAttribute('aria-pressed',String(inboxView===view));
  const project=el('project-filter').selectedOptions[0]?.textContent||'All projects',filter=el('chat-filter').selectedOptions[0]?.textContent||'Main chats';
  el('filter-summary').textContent=project.replace(' & folders','')+' · '+filter;
  const applied=[el('project-filter').value&&project,!['active','working'].includes(el('chat-filter').value)&&filter].filter(Boolean);
  el('reset-filters').hidden=!applied.length;
  el('reset-filters').textContent=applied.join(' · ')+'  ×';
  el('reset-filters').setAttribute('aria-label','Clear filters '+applied.join(', '));
  el('mark-all-read').disabled=markingAll||!connected||!visible.some(chat=>chat.unread);
  el('mark-all-read').textContent=markingAll?'Marking…':'Mark seen';
  if(mobile()){
    // Only the sidebar is visible on phones. Drop the desktop grid on resize.
    if(homeSignature){el('home-chats').replaceChildren();homeSignature='';}
    return;
  }
  const signature=JSON.stringify([new Date().toDateString(),visible.map(chat=>[chat.id,chat.previewOnly,chat.last_recorded_turn?.status,chat.has_queued_messages,chat.title,chat.preview,chat.preview_role,chat.last_activity_at,chat.updated_at,chat.unread,questionCount(chat),approvalCount(chat),requestKinds(chat),chat.project_keys,executionStatus(chat),jobLabel(chat),canArchive(chat)]),statsKey(main),projects.map(p=>[p.id,p.name,p.chat_count]),inboxView,el('project-filter').value,el('chat-filter').value,el('search').value]);
  if(signature===homeSignature)return;homeSignature=signature;
  const stats=[[String(unread.length),'Unread updates'],[String(main.filter(workingChat).length),'Chats in progress'],[String(projects.filter(p=>p.kind==='project').length),'Projects']];
  el('inbox-overview').replaceChildren();el('home-stats').replaceChildren();
  for(const [index,[number,label]]of stats.entries())for(const id of ['inbox-overview','home-stats']){
    const button=document.createElement('button');button.className='home-stat';button.type='button';
    const value=document.createElement('strong');value.textContent=number;const name=document.createElement('span');name.textContent=id==='inbox-overview'?(index===0?'Unread':index===1?'Working':'Projects'):label;button.append(value,name);
    button.addEventListener('click',()=>{if(index===2){el('browse-options').open=true;el('projects').hidden=false;el('projects-toggle').setAttribute('aria-pressed','true');void changeCatalog(null);goHome();}else chooseInbox(index===0?'unread':'working');});el(id).append(button);
  }
  el('home-chats').replaceChildren();
  for(const chat of visible)el('home-chats').append(chatRow(chat,true));
  if(!visible.length){const empty=document.createElement('p');empty.className='empty-message';empty.textContent=inboxView==='unread'?'You’re caught up. New replies will appear here.':'No chats match these filters.';el('home-chats').append(empty);}
  el('home-chats-heading').textContent=inboxView==='reply'?'Needs your response':inboxView==='unread'?'Unread conversations':inboxView==='working'?'Working now':'Recent conversations';
  const fresh=visible.filter(chat=>chat.unread).length;el('home-updated').textContent=fresh?`${fresh} with unread updates`:inboxView==='unread'?'You’re caught up':`${visible.length} conversations`;
}
function statsKey(chats){return [chats.length,chats.filter(chat=>chat.unread).length,chats.filter(chat=>executionStatus(chat)==='working').length];}

function projectLabel(chat){const keys=chat.project_keys||[chat.project_key],filter=el('project-filter').value;return projects.find(project=>project.id===filter&&keys.includes(project.id))||projects.find(project=>project.kind==='project'&&keys.includes(project.id))||projects.find(project=>keys.includes(project.id))||{id:chat.project_key||'',name:chat.workspace||'Personal chat',kind:'folder'};}
function canArchive(chat){
  return Boolean(!chat.previewOnly&&connected&&currentStatus?.control?.available&&!chat.archived&&!chat.subagent&&!chat.has_queued_messages&&!workingChat(chat));
}
function chatRow(chat,home=false){
  const card=chatCard(chat,home);
  if(!canArchive(chat))return card;
  const row=document.createElement('div'),option=document.createElement('button');
  row.className='chat-row';option.className='quiet-button chat-row-action';option.type='button';
  option.textContent='Archive';option.setAttribute('aria-label','Archive '+chat.title);
  option.inert=true;
  option.addEventListener('click',()=>openArchive(chat.id));row.append(option,card);
  let gesture=null,revealed=false,suppressClick=false;
  const close=()=>reveal(false);
  function reveal(open){
    if(open&&closeArchiveRow!==close)closeArchiveRow?.();
    if(open)closeArchiveRow=close;
    else if(closeArchiveRow===close)closeArchiveRow=null;
    revealed=open;row.classList.toggle('archive-revealed',open);option.inert=!open;
    card.setAttribute('aria-expanded',String(open));
  }
  card.setAttribute('aria-expanded','false');
  card.setAttribute('aria-keyshortcuts','ArrowLeft');
  card.addEventListener('pointerdown',event=>{
    if(!event.isPrimary||event.button!==0)return;
    suppressClick=false;
    gesture={id:event.pointerId,x:event.clientX,y:event.clientY,dragging:false};
  });
  card.addEventListener('pointermove',event=>{
    if(gesture?.id!==event.pointerId)return;
    const dx=event.clientX-gesture.x,dy=event.clientY-gesture.y;
    if(!gesture.dragging){
      if(Math.abs(dy)>12&&Math.abs(dy)>Math.abs(dx)){suppressClick=true;gesture=null;return;}
      if(Math.abs(dx)<12||Math.abs(dx)<2*Math.abs(dy))return;
      if(dx>0&&!revealed){suppressClick=true;gesture=null;return;}
      gesture.dragging=true;card.setPointerCapture(event.pointerId);row.classList.add('archive-dragging');
    }
    const width=option.offsetWidth;
    const shift=Math.min(width,Math.max(0,(revealed?width:0)-dx));
    row.style.setProperty('--archive-drag',String(-shift)+'px');
  });
  function finishSwipe(event){
    if(gesture?.id!==event.pointerId)return;
    if(gesture.dragging){
      const dx=event.clientX-gesture.x;
      suppressClick=true;
      if(event.type==='pointerup'&&Math.abs(dx)>=36)reveal(dx<0);
      row.classList.remove('archive-dragging');
      row.style.removeProperty('--archive-drag');
    }
    gesture=null;
  }
  card.addEventListener('pointerup',finishSwipe);
  card.addEventListener('pointercancel',finishSwipe);
  card.addEventListener('click',event=>{
    if(event.detail&&(suppressClick||revealed)){
      event.stopImmediatePropagation();
      if(!suppressClick)close();
    }
  },true);
  row.addEventListener('keydown',event=>{
    if(event.key==='ArrowLeft'&&event.target===card){event.preventDefault();reveal(true);option.focus();}
    if(revealed&&(event.key==='Escape'||event.key==='ArrowRight')){event.preventDefault();close();card.focus();}
  });
  return row;
}
document.addEventListener('pointerdown',event=>{
  if(!event.target.closest('.archive-revealed')&&!el('archive-dialog').open)closeArchiveRow?.();
});
function openArchive(id){
  const chat=chats.find(item=>item.id===id);
  if(!chat||!canArchive(chat)||el('archive-dialog').open)return;
  archiveRequest={id,command:crypto.randomUUID(),checking:false,done:false};
  el('archive-heading').textContent='Archive chat?';
  el('archive-title').textContent=chat.title;
  el('archive-help').hidden=false;el('archive-status').hidden=true;
  el('archive-confirm').textContent='Archive';el('archive-confirm').disabled=false;
  el('archive-cancel').hidden=false;el('archive-cancel').disabled=false;
  el('archive-dialog').showModal();
}
function showArchiveStatus(message,state){
  const status=el('archive-status');
  status.textContent=message;status.dataset.state=state;status.hidden=false;
}
el('archive-cancel').addEventListener('click',()=>el('archive-dialog').close());
el('archive-dialog').addEventListener('cancel',event=>{if(archiving)event.preventDefault();});
el('archive-confirm').addEventListener('click',async()=>{
  const request=archiveRequest;
  if(!request||archiving)return;
  if(request.done){el('archive-dialog').close();return;}
  if(!connected){showArchiveStatus('Reconnect to your Mac and try again.','error');return;}
  const {id,command}=request,version=authVersion,confirm=el('archive-confirm'),cancel=el('archive-cancel');
  if(!request.checking&&(sendingChats.has(id)||drafts.get(id)?.trim()||photoDrafts.get(id)?.length)){
    showArchiveStatus('Finish or clear the draft in this chat before archiving.','error');return;
  }
  const archive=async checkOnly=>{
    try{
      return await api('/api/chat/archive',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},
        body:JSON.stringify({thread_id:id,command_id:command,check_only:checkOnly})});
    }catch(error){
      if(error.result?.state)return error.result;
      if(error.status>=400&&error.status<500)return {state:'rejected',message:error.message};
      throw error;
    }
  };
  archiving=true;confirm.disabled=true;cancel.disabled=true;
  showArchiveStatus(request.checking?'Checking on your Mac…':'Archiving on your Mac…','pending');
  try{
    let result;
    try{result=await archive(request.checking);}
    catch(error){
      if(version!==authVersion)return;
      if(request.checking)throw error;
    }
    if(version!==authVersion)return;
    if(!request.checking&&(!result||result.state==='unknown')){
      request.checking=true;
      showArchiveStatus('Checking on your Mac…','pending');
      result=await archive(true);
    }
    if(version!==authVersion)return;
    if(result.state==='archived'){
      const markArchived=()=>{
        chats=chats.map(chat=>chat.id===id?{...chat,archived:true}:chat);
        renderChats();
      };
      markArchived();request.done=true;
      el('archive-heading').textContent='Chat archived';
      el('archive-help').hidden=true;cancel.hidden=true;confirm.textContent='Done';
      showArchiveStatus('Find this chat under Archived.','success');
      confirm.disabled=false;confirm.focus();
      const catalogRead=refreshPromise;
      // Reapply after an older in-flight catalog read, without delaying confirmation.
      void Promise.resolve(catalogRead).then(()=>{
        if(version!==authVersion)return;
        if(catalogRead)markArchived();
        return refreshAll(true,true);
      });
    }else{
      request.checking=result.state==='unknown';
      if(result.state==='rejected')request.command=crypto.randomUUID();
      confirm.textContent=request.checking?'Check status':'Try again';
      showArchiveStatus(result.message,'error');
    }
  }catch(problem){
    if(version===authVersion){
      confirm.textContent='Check status';
      showArchiveStatus(problem.message,'error');
    }
  }finally{
    if(version===authVersion){archiving=false;confirm.disabled=false;cancel.disabled=false;}
  }
});
function requestKinds(chat){
  return currentStatus?.execution?.[chat.id]?.approvals?.map(item=>item.kind);
}
function chatStatusBadge({kind,icon,label}){
  const badge=el('chat-status-template').content.firstElementChild.cloneNode(true);
  badge.dataset.state=kind;
  badge.querySelector('use').setAttribute('href','#status-'+icon);
  badge.querySelector('.status-label').textContent=label;
  badge.title=kind==='recordedWorking'?'The latest saved turn is in progress. Live confirmation is pending.':label;
  return badge;
}
function showChatStatus(status,prefix='',suffix=''){
  const mobile=el('mobile-state'),activity=el('activity');
  // Leave the icon in place while new messages arrive with the same status.
  if(mobile.dataset.state!==status.kind||mobile.textContent!==status.label){
    mobile.dataset.state=status.kind;
    mobile.replaceChildren(chatStatusBadge(status));
  }else if(activity.textContent===prefix+status.label+suffix)return;
  for(const line of [activity,el('mobile-activity')]){
    line.replaceChildren(prefix,mobile.firstElementChild.cloneNode(true),suffix);
  }
}
function renderJob(chat){
  return connected&&currentStatus?.renders?.[chat.id];
}
function jobLabel(chat){
  return CompanionConversation.renderView(renderJob(chat),chat.last_recorded_turn)?.label;
}
function showRenderProgress(data,status){
  const job=renderJob(data);
  const view=CompanionConversation.renderView(job,data.last_recorded_turn);
  const panel=el('render-progress');
  panel.hidden=!view;
  if(!view)return status;
  panel.dataset.state=view.kind;
  el('render-frames').textContent='Blender · '+view.count;
  el('render-estimate').textContent=view.detail;
  const meter=el('render-meter');
  meter.max=job.total;meter.value=job.done;
  return status.kind==='attention'?status:view;
}
function chatCard(chat,home=false){
  const button=document.createElement('button');button.type='button';button.className=(home?'home-chat':'chat')+(!home&&chat.id===selected&&!document.body.classList.contains('home-open')?' selected':'')+(chat.unread?' unread':'');button.dataset.chat=chat.id;
  button.setAttribute('aria-pressed',String(!home&&chat.id===selected&&!document.body.classList.contains('home-open')));button.title=chat.title;
  const heading=document.createElement('span');heading.className='chat-title';heading.textContent=chat.title;
  const preview=document.createElement('span');preview.className='chat-preview';preview.textContent=chat.preview?(chat.preview_role==='user'?'You: ':'')+chat.preview:'Open the recorded conversation';
  const meta=document.createElement('span'),workspace=document.createElement('span'),project=projectLabel(chat);
  meta.className='chat-meta';
  workspace.className='project-label';
  workspace.dataset.projectTone=projectTones.get(project.id)||CompanionConversation.projectTone(project.id||project.name);
  workspace.append(el('folder-icon').content.cloneNode(true),project.name);
  workspace.title=(project.kind==='project'?'Project: ':'Folder: ')+project.name;
  const time=document.createElement('time'),stamp=chat.last_activity_at||chat.last_message_at||chat.updated_at;
  time.textContent=CompanionConversation.inboxTime(stamp);
  time.title=shortTime(stamp);
  time.setAttribute('aria-label',time.title);
  const tags=document.createElement('span');tags.className='chat-tags';
  const state=executionStatus(chat);
  const status=CompanionConversation.chatStatus(state,{
    recorded:chat.last_recorded_turn?.status,questions:questionCount(chat),
    requests:approvalCount(chat),details:currentStatus?.execution?.[chat.id]?.approvals,queued:chat.has_queued_messages
  });
  button.classList.add(['working','recordedWorking'].includes(state)?'working-chat':'idle-chat');
  const headingRow=document.createElement('span');headingRow.className='chat-heading-row';headingRow.append(heading);
  if(chat.archived||chat.subagent){const kind=document.createElement('span');kind.textContent=chat.archived?'Archived':'Subagent';tags.append(kind);}
  if(chat.unread){
    const dot=document.createElement('span');
    dot.className='unread-dot';
    dot.setAttribute('role','img');
    dot.setAttribute('aria-label','Unread updates');
    headingRow.append(dot);
  }
  headingRow.append(time);
  const render=CompanionConversation.renderView(renderJob(chat),chat.last_recorded_turn);
  meta.append(workspace,tags,chatStatusBadge(chat.previewOnly?{kind:'offline',icon:'history',label:'Updating…'}:status.kind==='attention'?status:render||status));
  button.append(headingRow,preview,meta);button.addEventListener('click',()=>openSelectedChat(chat.id));return button;
}

function chooseInbox(view){
  inboxView=view;
  if(view==='reply'){el('search').value='';el('project-filter').value='';}
  el('chat-filter').value=view==='working'?'working':'active';
  resetCatalogView();
  goHome();
}
function goHome(){
  const wasChat=new URLSearchParams(location.search).has('chat');
  showList();
  if(wasChat)writeListURL(true);
}

function renderUsage(){
  const usage=currentStatus?.usage,weekly=usage?.weekly||[],main=weekly.find(item=>item.id==='codex')||weekly[0];
  const presentation=CompanionStatus.allowance(main?.remaining_percent,usage?.stale);
  el('weekly-value').textContent=presentation.value!==null?`${presentation.value}% left`:usage?.loading||!usage?'Checking…':'Unavailable';
  el('weekly-usage').dataset.tone=presentation.tone;
  el('weekly-level').setAttribute('stroke-dasharray',(presentation.value??0)+' 100');
  el('weekly-usage').setAttribute('aria-label','Weekly allowance: '+el('weekly-value').textContent+(usage?.stale?' · Last known reading':''));
  el('weekly-usage').classList.toggle('stale',Boolean(usage?.stale));
  el('weekly-usage').title=main?.resets_at?`Resets ${shortTime(main.resets_at*1000)}${usage.stale?' · Last known reading':''}`:usage?.reason||'Weekly account allowance';
  if(!el('usage-dialog').open)return;
  const panel=el('usage-details');panel.replaceChildren();
  for(const item of weekly){const card=document.createElement('div');card.className='usage-card';card.dataset.tone=CompanionStatus.allowance(item.remaining_percent,usage.stale).tone;const heading=document.createElement('strong');heading.textContent=`${item.remaining_percent}% remaining`;const label=document.createElement('p');label.textContent=(item.id==='codex'||!item.label?'Account weekly allowance':item.label)+(usage.stale?' · Last known reading':'');const meter=document.createElement('meter');meter.min=0;meter.max=100;meter.value=item.remaining_percent;meter.setAttribute('aria-label',(item.label||'Weekly allowance')+' remaining');const reset=document.createElement('p');reset.textContent=item.resets_at?'Resets '+new Date(item.resets_at*1000).toLocaleString():'Reset time not reported';card.append(heading,label,meter,reset);panel.append(card);}
  const note=document.createElement('p');note.textContent=weekly.length?`Last checked ${shortTime(usage.checked_at*1000)}. ${usage.stale?'Reconnecting to refresh this reading.':'Refreshes about once a minute.'}`:usage?.reason||'Checking your local account…';panel.append(note);
}

function renderPower(power={},stale=false){
  const presentation=CompanionStatus.power(power,stale),button=el('host-power');
  button.dataset.tone=presentation.tone;button.title=presentation.title+' · Click for Mac status';button.setAttribute('aria-label',presentation.title+' · Mac status');
  el('battery-level').setAttribute('width',String(15*(presentation.percent??0)/100));
  el('host-battery').textContent=presentation.battery;el('host-lid').textContent=presentation.lid;el('host-power-icon').toggleAttribute('hidden',!presentation.charging);
}

function renderHostStatus(){
  const panel=el('host-details'),power=currentStatus?.power||{},check=currentStatus?.computer_use||{};
  panel.replaceChildren();
  const add=(tag,value)=>{const node=document.createElement(tag);node.textContent=value;panel.append(node);return node;};
  add('h3','Background work');
  if(!currentStatus||statusError||navigator.onLine===false){
    add('p','Power and Locked Use status are unavailable. Check again when your Mac reconnects.');
    return;
  }
  add('p',CompanionStatus.power(power).title);
  const sleep=CompanionStatus.sleepPolicy(power);
  if(sleep)add('p',sleep);
  add('p',power.closed_lid_enabled===true?'Closed-lid background operation is enabled. Shell work and connected tools can continue while the screen locks.':'Closed-lid background operation could not be verified.');
  add('h3','Desktop apps while locked');
  if(check.update_available)add('p',`Locked Use update available: ${check.installed_version||'not detected'} → ${check.available_version}. On your Mac, open Raycast → Desktop Companion → Unattended mode → Update Locked Use… and complete the macOS prompt.`);
  add('p',check.state==='blocked'?'Last native app test: blocked. macOS automatic unlock did not complete.':check.state==='passed'?'Last native app test: passed.':'Native app access while locked has not been verified.');
  if(check.checked_at)add('p',`Checked ${shortTime(check.checked_at*1000)}${check.stale?' · Previous test; not a current access guarantee.':''}`);
  if(check.state==='blocked')add('p','Recovery: manually unlock once, confirm Locked use is enabled, then lock again and start a fresh native-app test from your phone. Local keyboard or pointer input can pause automatic unlock. Companion cannot clear that macOS/ChatGPT safeguard.');
  if(check.locked_use_installed===true)add('p','The app’s Locked Use component was installed at that check. This alone does not prove native app access.');
  add('p','ChatGPT Settings → Computer Use → Locked use controls this separately. ChatGPT also requires an active, trusted Computer Use turn. Keeping the Mac awake or sending a message does not guarantee that native Chrome or another desktop app can be opened while locked.');
  const link=add('a','Open the official Locked Use guide');link.href='https://learn.chatgpt.com/docs/computer-use#locked-use';link.target='_blank';link.rel='noopener noreferrer';
}
resourceFlow=window.CompanionResources?.install({api,getVersion:()=>authVersion});
el('host-power').addEventListener('click',()=>{
  renderHostStatus();el('host-dialog').showModal();resourceFlow?.refresh();
});
el('host-close').addEventListener('click',()=>el('host-dialog').close());

async function sendQueued(instruction,data){
  const target=data.id,version=authVersion;
  const result=await api('/api/queue/send',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:target,queue_id:instruction.id,revision:instruction.revision,expected_turn_id:null})});
  if(version===authVersion){
    deliveryReceipts.begin(target,'queue:'+instruction.id,instruction.text,instruction.photos||[]);
    deliveryReceipts.settle(target,'queue:'+instruction.id,result);
    if(target===selected){renderMessages();showCommandResult(result.message,true);}
  }
  return result;
}

queueUI=CompanionQueue.install({formatTime:CompanionConversation.messageTime,getChat:()=>selectedData,isConnected:()=>Boolean(connected&&selectedData?.control?.available),
 request:(path,payload)=>api(path,{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify(payload)}),
 onDeleted:(thread,id)=>deliveryReceipts.withdrawn(thread,id),
 send:sendQueued,refresh:async()=>{
  // A poll can render the edited row while its acknowledgement is still in flight.
  pendingSignature='';lastSignature='';conversationRevision='';
  await refreshChat(true);
 },onResult:showCommandResult});

let photoSignature='';
function renderPhotoDrafts(){
  const photos=photoDrafts.get(selected)||[],uploading=photoUploads.get(selected)||0,panel=el('photo-drafts');
  const sending=sendingChats.has(selected);
  const signature=JSON.stringify([selected,photos,uploading,sending,el('add-photo').disabled]);if(signature===photoSignature)return;photoSignature=signature;
  panel.replaceChildren();panel.hidden=!photos.length&&!uploading;
  el('photo-limit').textContent=photos.length?`${photos.length} of 3 photos attached`:'Up to 3 photos per message';
  panel.setAttribute('aria-label',`Attached photos, ${photos.length} of 3`);
  if(el('add-photo').disabled){
    el('photo-menu').hidden=true;
    el('add-photo').setAttribute('aria-expanded','false');
  }
  for(const photo of photos){const card=document.createElement('div');card.className='photo-draft';const img=document.createElement('img');img.src=photo.url;img.alt=photo.name;const remove=document.createElement('button');remove.type='button';remove.className='remove-photo';remove.textContent='×';remove.disabled=sending;remove.setAttribute('aria-label','Remove '+photo.name);remove.addEventListener('click',async()=>{const target=selected;photoDrafts.set(target,(photoDrafts.get(target)||[]).filter(p=>p.id!==photo.id));updateComposer();try{await api('/api/photos/remove',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:target,photo_id:photo.id})});}catch(error){showCommandResult(error.message);}});card.append(CompanionViewer.thumbnail(img),remove);panel.append(card);}
  if(uploading){const note=document.createElement('span');note.className='photo-progress';note.textContent=photos.length?'Adding…':'Adding photo…';note.setAttribute('role','status');panel.append(note);}
}

async function preparePhoto(file){
  if(!file.type.startsWith('image/')||file.size>25*1024*1024)throw new Error('Choose a photo under 25 MB.');
  const url=URL.createObjectURL(file),image=new Image();
  try{
    image.src=url;await image.decode();
    if(image.width*image.height>50_000_000)throw new Error('This photo is too large. Choose a smaller image.');
    const scale=Math.min(1,2048/Math.max(image.width,image.height)),canvas=document.createElement('canvas');canvas.width=Math.round(image.width*scale);canvas.height=Math.round(image.height*scale);
    const context=canvas.getContext('2d');context.fillStyle='#fff';context.fillRect(0,0,canvas.width,canvas.height);context.drawImage(image,0,0,canvas.width,canvas.height);
    const result=canvas.toDataURL('image/jpeg',.88);if(result.length>5_590_000)throw new Error('This photo is too large. Choose a smaller image.');return result;
  }catch(error){throw new Error(error.message.includes('large')?error.message:'This photo cannot be opened in your browser. Try a JPEG, PNG, or a screenshot.');}
  finally{URL.revokeObjectURL(url);}
}
async function addPhotoFiles(files){
  const target=selected,version=authVersion;
  if(!target||!files.length||!connected||!selectedData?.control?.available||sendingChats.has(selected))return;
  if(photoUploads.get(target)){showCommandResult('A photo is still being added. Try pasting again in a moment.');return;}
  photoUploads.set(target,1);updateComposer();
  try{for(const file of files){if((photoDrafts.get(target)||[]).length>=3){showCommandResult('Attach up to three photos per message.');break;}const data_url=await preparePhoto(file);if(version!==authVersion)return;const photo=await api('/api/photos',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:target,name:file.name||'Pasted photo',data_url})});if(version!==authVersion)return;photoDrafts.set(target,[...(photoDrafts.get(target)||[]),photo]);if(selected===target)updateComposer();}}
  catch(error){if(version===authVersion&&selected===target)showCommandResult(error.message);}
  finally{photoUploads.delete(target);if(version===authVersion&&selected===target)updateComposer();}
}
if(window.CompanionAttachments)CompanionAttachments.install({addFiles:addPhotoFiles,canAdd:()=>Boolean(selected&&connected&&selectedData?.control?.available&&!sendingChats.has(selected)),onError:showCommandResult,getContext:()=>authVersion+':'+selected});
else el('add-photo').addEventListener('click',()=>el('photo-input').click());

approvalUI=CompanionApprovals.create({heading:el('approvals-heading'),dialog:el('approvals-dialog'),banner:el('approvals-banner'),panel:el('approval-cards'),close:el('approvals-close'),summary:el('approvals-summary'),
  submit:payload=>api('/api/approvals/respond',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify(payload)}),
  changed:result=>{if(result)showCommandResult(result.message,true);refreshChat(true);workspacePoll.wake();}});
function questionCount(chat){
  if(chat.archived)return 0;
  const live = connected ? currentStatus?.execution?.[chat.id] : null;
  if(live?.turn_id&&chat.last_recorded_turn?.turn_id&&live.turn_id!==chat.last_recorded_turn.turn_id)return 0;
  if(Array.isArray(chat.unanswered_question_ids) && Array.isArray(live?.async_question_ids)){
    const pending = new Set(live.async_question_ids);
    return chat.unanswered_question_ids.filter(id => pending.has(id)).length;
  }
  return Number.isInteger(live?.question_count)
    ? Math.min(live.question_count, chat.question_count ?? live.question_count)
    : chat.question_count || 0;
}
function approvalCount(chat){return connected&&!chat.archived?currentStatus?.execution?.[chat.id]?.approval_count||0:0;}
function renderApprovals(){
  const live=selectedData?.control?.live,requests=live?.execution?.approvals||[];
  const ready=live?.connected||requests.every(item=>item.kind==='notice')||live?.permission_channel&&requests.every(item=>item.source==='permission_hook');
  approvalUI.update({thread:selected,visible:Boolean(selected&&!document.body.classList.contains('home-open')),
    connected:Boolean(connected&&ready&&!selectedData?.archived),requests});
}
async function renderPhotoStorage(){
 const version=authVersion,panel=el('photo-storage-drafts');
 try{
  const data=await api('/api/photos/storage');if(version!==authVersion)return;
  const mb=n=>(n/1048576).toFixed(1)+' MB';
  el('photo-storage-status').textContent=`${mb(data.used_bytes)} of ${mb(data.capacity_bytes)} used · ${mb(data.protected_bytes)} kept for submitted messages`;
  panel.replaceChildren();
  if(!data.drafts.length){const p=document.createElement('p');p.textContent='No unsent photos in this browser. Submitted attachments are protected and cannot be purged here.';p.className='panel-help';panel.append(p);}
  for(const photo of data.drafts){
   const row=document.createElement('div');row.className='photo-storage-row';
   const img=document.createElement('img');img.src=photo.url;img.alt=photo.name;img.loading='lazy';
   const text=document.createElement('span');text.textContent=photo.name+' · '+shortTime(photo.created_at*1000);
   const remove=document.createElement('button');remove.type='button';remove.className='quiet-button';remove.textContent='Remove';
   remove.addEventListener('click',async()=>{
    if(photoStorageBusy)return;photoStorageBusy=true;remove.disabled=true;
    try{await api('/api/photos/drafts/remove',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({photo_id:photo.id})});if(version!==authVersion)return;
     for(const [id,photos]of photoDrafts)photoDrafts.set(id,photos.filter(p=>p.id!==photo.id));updateComposer();await renderPhotoStorage();
    }catch(error){if(version===authVersion)el('photo-storage-status').textContent=error.message;}
    finally{photoStorageBusy=false;remove.disabled=false;}
   });row.append(CompanionViewer.thumbnail(img),text,remove);panel.append(row);
  }
 }catch(error){if(version===authVersion)el('photo-storage-status').textContent=error.message;}
}
el('photo-storage-open').addEventListener('click',()=>{el('account-dialog').close();el('photo-storage-dialog').showModal();renderPhotoStorage();});
el('photo-storage-close').addEventListener('click',()=>el('photo-storage-dialog').close());
function displayQuestions(data){
  if(!data||data.archived)return [];
  const questions=data.questions||[],observed=connected&&currentStatus?.execution?.[data.id];
  // A delayed chat response may predate a more recent owner observation.
  // Restrict what is shown without changing the saved list or its drafts.
  if(!observed?.checked_at||observed.checked_at<=(data.control?.live?.execution?.checked_at||data.snapshot_at||0))return questions;
  if(observed.turn_id&&data.last_recorded_turn?.turn_id&&observed.turn_id!==data.last_recorded_turn.turn_id)return [];
  if(!Array.isArray(observed.async_question_ids))return questions;
  const pending=new Set(observed.async_question_ids);
  return questions.filter(q=>pending.has(q.id));
}
function renderQuestions(){
  renderApprovals();
  const questions=displayQuestions(selectedData),banner=el('questions-banner');
  const listed=questions.every(q=>q.delivery==='queued'&&selectedData.pending_instructions?.some(row=>row.id===q.queued_message?.id));
  banner.hidden=!selected||!questions.length||listed||document.body.classList.contains('home-open');
  const unanswered=questions.filter(q=>q.delivery==='unanswered').length,queued=questions.filter(q=>q.delivery==='queued').length;
  el('questions-summary').textContent=unanswered?`${unanswered} question${unanswered===1?'':'s'} for you`:queued?`${queued} repl${queued===1?'y':'ies'} queued`:'Reply delivery status';
  const actionLabel=el('questions-action');
  if(actionLabel)actionLabel.textContent=unanswered?'View & reply →':'View status →';
  banner.dataset.state=questions.some(q=>q.delivery==='unknown')?'warning':'normal';
  if(!el('questions-dialog').open)return;
  const available=Boolean(connected&&selectedData?.control?.available&&!selectedData.archived);
  const live=selectedData?.control?.live;
  const writable=Boolean(live?.steer||live?.send_now);
  const signature=JSON.stringify([selected,questions,available,writable,[...questionBusy],[...questionErrors]]);
  if(signature===questionSignature)return;questionSignature=signature;
  const panel=el('question-cards'),position=el('questions-dialog').scrollTop;
  // Keep the user's input node and selection intact when a five-second poll changes nothing.
  panel.replaceChildren();
  const note=(tag,value,className)=>{const node=document.createElement(tag);node.textContent=value;if(className)node.className=className;return node;};
  if(!selectedData){panel.append(note('p','This chat could not refresh. Close this panel and reconnect; your drafts are kept.','question-feedback'));return;}
  if(!questions.length){el('questions-dialog').close();return;}
  const ordered=questions.slice().sort((a,b)=>Number(a.delivery!=='unanswered')-Number(b.delivery!=='unanswered'));
  for(const [index,question] of ordered.entries()){
    const key=selected+':'+question.id+':'+question.revision,submitted=question.delivery!=='unanswered',busy=questionBusy.has(key);
    const card=document.createElement('section');card.className='question-card';card.dataset.question=question.id;
    const labelText=submitted?'REPLY STATUS':unanswered===1?'1 QUESTION LEFT':`QUESTION ${index+1} OF ${unanswered}`;
    card.append(note('span',labelText,'question-eyebrow'),note('h3',question.title));
    const form=document.createElement('form');form.className='question-form';
    const textarea=document.createElement('textarea');textarea.id='question-answer-'+index;textarea.rows=3;textarea.maxLength=4000;textarea.placeholder=question.options.length?'Or write your own answer…':'Type your answer…';textarea.value=questionDrafts.get(key)||'';
    if(question.queued_answer)textarea.value=question.queued_answer;
    textarea.disabled=submitted||busy;textarea.setAttribute('aria-label','Your answer to question '+(index+1));
    const options=document.createElement('fieldset');options.className='question-options';options.append(note('legend','Suggested answers'));
    for(const [optionIndex,option] of question.options.entries()){
      const label=document.createElement('label');label.className='question-option';
      const radio=document.createElement('input');radio.type='radio';radio.name='question-'+index;radio.value=option;radio.disabled=submitted||busy;radio.checked=textarea.value===option;
      radio.addEventListener('change',()=>{textarea.value=option;questionDrafts.set(key,option);update();});label.append(radio,note('span',option));options.append(label);
    }
    if(question.options.length && !submitted)form.append(options);
    const label=note('label',question.options.length?'Your answer':'Reply');label.htmlFor=textarea.id;
    const ready=writable||question.receiver_ready;
    const submit=note('button',busy?'Sending…':submitted?'Reply submitted':ready?'Send reply':'Connect & send','primary-button');submit.type='submit';
    const failure=questionErrors.get(key);
    const retry=ready&&failure?.retryable?'Connected again. Tap Send reply.':failure?.message;
    const feedback=note('p',(!submitted&&retry)||(question.delivery==='queued'?'Your reply is queued.':question.delivery==='unknown'?'Delivery is unconfirmed. Check the desktop queue and conversation before trying again.':question.delivery==='steered'||question.delivery==='sent'?'Reply delivered to the desktop chat.':submitted?'A reply was already attempted. Check the conversation on your Mac.':!available?'Replies are unavailable until this chat reconnects. Your draft is kept.':question.receiver_ready?'Your agent is waiting on the Mac.':!ready?'Opens this chat on your Mac. If it can’t connect, your draft stays here.':''),'question-feedback');feedback.setAttribute('role','status');
    function update(){submit.disabled=!available||submitted||busy||!textarea.value.trim();}
    textarea.addEventListener('input',()=>{questionDrafts.set(key,textarea.value);for(const radio of options.querySelectorAll('input'))radio.checked=radio.value===textarea.value;update();});
    form.addEventListener('submit',async event=>{
      event.preventDefault();if(submit.disabled||!connected||questionBusy.has(key))return;
      const target=selected,version=authVersion,answer=textarea.value.trim();questionErrors.delete(key);questionBusy.add(key);renderQuestions();
      try{
        const result=await api('/api/questions/answer',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:target,question_id:question.id,revision:question.revision,answer})});
        if(version!==authVersion)return;
        if(selected===target && selectedData){
          const matches=q=>q.id===question.id && q.revision===question.revision;
          if(['sent','steered','received'].includes(result.state)){
            selectedData.questions=selectedData.questions.filter(q=>!matches(q));
          }else{
            const current=selectedData.questions.find(matches);
            if(current){current.delivery=result.state;current.queued_answer=answer;}
          }
          questionDrafts.delete(key);
          // Fence any pre-submit poll before it can restore the old card.
          chatRequestVersion++;
          renderQuestions();
          if(selectedData.questions.every(q=>q.delivery==='queued'))el('questions-dialog').close();
          showCommandResult(result.message,true);

        }
      }catch(error){if(version===authVersion)questionErrors.set(key,{message:error.message+' Your draft is kept.',retryable:error.result?.retryable});}
      finally{questionBusy.delete(key);if(version===authVersion&&selected===target){await refreshChat(true);renderQuestions();}}
    });
    if(!submitted)form.append(label,textarea,feedback,submit);
    else if(question.queued_answer)form.append(note('p',question.queued_answer,'queued-answer'));
    if(submitted)form.append(feedback);
    card.append(form);panel.append(card);update();
  }
  el('questions-dialog').scrollTop=position;
}
el('questions-banner').addEventListener('click',()=>{questionSignature='';el('questions-dialog').showModal();renderQuestions();});
el('questions-close').addEventListener('click',()=>el('questions-dialog').close());
const keyboard=CompanionShell.keyboardTracker();
let lastHeight=0,lastEditor=null,lastWidth=0,lastTop=0;
const viewportSync=CompanionShell.viewportScheduler(()=>{
  const bounds=CompanionShell.viewportBounds(window.visualViewport,window.innerHeight);
  if(!bounds)return;
  const {height,top}=bounds,editor=document.activeElement,width=window.innerWidth;
  const editing=editor?.matches("input,textarea,select");
  const open=keyboard.update(height,window.innerHeight,width,Boolean(editing));
  const root=document.documentElement;
  if(top!==lastTop){
    root.style.setProperty("--viewport-top",top+"px");
    lastTop=top;
  }
  if(lastHeight===height&&lastWidth===width&&lastEditor===editor&&
      open===document.body.classList.contains("keyboard-open"))return;
  const panel=el("messages"),atBottom=conversationScroll?.following()??panel.scrollHeight-panel.scrollTop-panel.clientHeight<100;
  document.body.classList.toggle("keyboard-open",open);
  document.body.classList.toggle("short-keyboard",open&&height<370);
  root.style.setProperty("--app-height",height+"px");
  lastHeight=height;lastWidth=width;lastEditor=editor;
  if(open&&editing)CompanionShell.revealEditor(editor);
  updateComposer();if(atBottom&&activeView==="conversation")jumpLatest();else updateJump();
});
window.visualViewport?.addEventListener("resize",viewportSync.request);
window.visualViewport?.addEventListener("scroll",viewportSync.request);
window.addEventListener("resize",viewportSync.request);
window.addEventListener("orientationchange",()=>{keyboard.reset();viewportSync.settle();});
window.addEventListener("pageshow",viewportSync.settle);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)viewportSync.settle();});
for(const type of ["focusin","focusout"])document.addEventListener(type,event=>{
  if(event.target.matches("input,textarea,select"))viewportSync.settle();
});
document.addEventListener("input",viewportSync.request);
el("instruction").addEventListener("pointerdown",viewportSync.settle);

// If banners or attachments exhaust the space, scroll only the outer stack.
// The message history and the textarea keep their own independent positions.
function keepComposerVisible(){
  if(document.activeElement!==el("instruction")||!document.body.classList.contains("keyboard-open"))return;
  const stack=document.querySelector(".conversation"),form=el("composer").getBoundingClientRect();
  const bottom=stack.getBoundingClientRect().bottom;
  if(form.bottom>bottom+1)stack.scrollTop+=Math.ceil(form.bottom-bottom);
}
if(window.ResizeObserver){
  const observer=new ResizeObserver(keepComposerVisible);
  for(const target of document.querySelectorAll(".conversation,.composer-area,#composer,#photo-drafts,#control-status"))observer.observe(target);
}
CompanionShell.installKeyboard({isMobile:mobile});
conversationScroll=CompanionConversation.scroller(el("messages"),{changed:()=>{updateJump();scheduleMarkViewed();}});
// Keep the keyboard and draft selection in place when jumping while writing.
el("jump-latest").addEventListener("pointerdown",event=>{
  if(document.activeElement===el('instruction'))event.preventDefault();
});
el("jump-latest").addEventListener("click",jumpLatest);
viewportSync.request();

function visibleChats(){
  const query = el("search").value.trim().toLowerCase();
  const project=el("project-filter").value,filter=el("chat-filter").value;
  return chats.filter(chat=> (inboxView!=='unread'||chat.unread)&&(inboxView!=='reply'||questionCount(chat)>0||approvalCount(chat)>0)&&(!project||(chat.project_keys||[chat.project_key]).includes(project))&&(!query||`${chat.title} ${chat.workspace} ${projectLabel(chat).name} ${chat.preview||''} ${chat.id}`.toLowerCase().includes(query))&&
    (filter==="all"||filter==="active"&&!chat.archived&&!chat.subagent||filter==="archived"&&chat.archived||filter==="pinned"&&chat.pinned||filter==="subagents"&&chat.subagent||filter==="working"&&!chat.archived&&!chat.subagent&&workingChat(chat)));
}

function renderProjects(){
  const signature=JSON.stringify(projects);
  if(signature===projectSignature)return;projectSignature=signature;
  projectTones=CompanionConversation.projectTones(projects);
  const selectedProject=el("project-filter").value;
  el("project-filter").replaceChildren(new Option("All projects & folders",""));el("projects").replaceChildren();
  let group="";
  for(const project of projects){
    el("project-filter").append(new Option(`${project.name} · ${project.chat_count}`,project.id));
    const kind=project.kind==="project"?"Saved projects":"Other folders";
    if(kind!==group){const label=document.createElement("p");label.className="chat-group";label.textContent=kind;el("projects").append(label);group=kind;}
    const button=document.createElement("button");button.type="button";button.className="project-card";button.title=project.name;
    const title=document.createElement("span");title.textContent=project.name;
    const count=document.createElement("span");count.textContent=project.chat_count;
    button.append(title,count);button.addEventListener("click",()=>{el("project-filter").value=project.id;el("projects").hidden=true;el("projects-toggle").setAttribute("aria-pressed","false");applyFilter();});el("projects").append(button);
  }
  if(projects.some(project=>project.id===selectedProject))el("project-filter").value=selectedProject;
  if(selectedData)renderPanels(selectedData);
}

function syncChatSelection(){
  const active=document.body.classList.contains('chat-open')?selected:null;
  for(const button of el('chats').querySelectorAll('[data-chat]')){
    const pressed=button.dataset.chat===active;
    if(button.classList.contains('selected')===pressed)continue;
    button.classList.toggle('selected',pressed);
    button.setAttribute('aria-pressed',String(pressed));
  }
}

function renderChats() {
  const visible=visibleChats();
  renderHome(visible);
  el("chat-count").textContent = `${visible.length}`;
  el("workspace-summary").textContent=`${projects.filter(project=>project.kind==="project").length} projects · ${chats.length} chats · ${chats.filter(chat=>chat.archived).length} archived`;
  const ordered=mobile()?visible.slice(0,shownCount):visible;
  const more=el('catalog-more');
  more.hidden=ordered.length>=visible.length&&(!catalogLimit||!catalogMore);
  more.textContent=ordered.length<visible.length?'Show more chats':'Load more chats';
  const panel=el("chats"),oldTop=panel.scrollTop,focused=document.activeElement?.dataset.chat;
  const rows=el("chat-rows"),day=new Date().toDateString();
  const existing=new Map(Array.from(rows.children,row=>[row.chatId,row]));
  const nextIds=new Set(ordered.map(chat=>chat.id));
  for(const [id,row] of existing)if(!nextIds.has(id))row.remove();
  // Patch changed cards in place. A background update should not tear down a
  // gesture, keyboard focus or all the other rows' handlers.
  for(const [index,chat] of ordered.entries()){
    const project=projectLabel(chat);
    const signature=JSON.stringify([day,chat.previewOnly,chat.title,chat.preview,chat.preview_role,chat.last_activity_at||chat.last_message_at||chat.updated_at,
      chat.last_recorded_turn?.status,chat.unread,chat.archived,chat.subagent,chat.has_queued_messages,
      executionStatus(chat),jobLabel(chat),approvalCount(chat),requestKinds(chat),questionCount(chat),canArchive(chat),
      project.id,project.name,project.kind,projectTones.get(project.id)]);
    let row=existing.get(chat.id);
    if(row?.chatSignature!==signature){
      const previous=row;
      row=chatRow(chat);
      row.chatId=chat.id;
      row.chatSignature=signature;
      previous?.replaceWith(row);
    }
    const here=rows.children[index];
    if(here!==row)rows.insertBefore(row,here||null);
  }
  while(rows.children.length>ordered.length)rows.lastElementChild.remove();
  syncChatSelection();
  if (!visible.length) {const text=document.createElement("p");text.className="empty-message";text.textContent=inboxView==='working'?'No chats in this view have a live or recorded turn in progress.':inboxView==='unread'?'You’re caught up. New replies will appear here.':'No chats match these filters.';rows.append(text);}
  panel.scrollTop=oldTop;if(focused)[...panel.querySelectorAll("button")].find(button=>button.dataset.chat===focused)?.focus({preventScroll:true});
}

function applyFilter(){
  el('questions-banner').hidden=true;el('approvals-banner').hidden=true;
  inboxView=el('chat-filter').value==='working'?'working':'recent';
  initialSelectionPending=false;
  resetCatalogView();
  renderChats();
  if(selected&&!visibleChats().some(chat=>chat.id===selected)){
    cancelConversationReads();selected=null;selectedData=null;selectionVersion++;lastSignature="";panelSignature="";messageMap.clear();nextBefore=null;pendingSignature="";
    for(const id of ["messages","changes-panel","details-panel","pending"])el(id).replaceChildren();
    el("render-progress").hidden=true;el("title").textContent="Choose a conversation";el("activity").textContent="Select a chat from this project or filter.";el("instruction").value="";el("instruction").disabled=true;el("send").disabled=true;el("control-status").textContent="Choose an existing chat to queue a follow-up.";
    writeListURL(false);
    document.body.classList.remove("chat-open");
    document.body.classList.add('home-open');el('home-screen').hidden=false;
    el("command-result").textContent="";renderChats();updateComposer();updateJump();
  }
}

function setView(view){
  activeView=view;
  document.body.classList.toggle('inspecting',view!=='conversation');
  for(const name of ["conversation","changes","details"]){
    el("tab-"+name).setAttribute("aria-selected",String(name===view));
    el("tab-"+name).tabIndex=name===view?0:-1;
    el(name==="conversation"?"reading-area":name+"-panel").hidden=name!==view;
  }
  if(view==="conversation"&&conversationNeedsScroll){el("messages").scrollTop=el("messages").scrollHeight;conversationNeedsScroll=false;}
  updateJump();
  if(view==='conversation')markViewed();
}

function recoveryCard(data,item){
  const note=(tag,value,className)=>{const node=document.createElement(tag);node.textContent=value;if(className)node.className=className;return node;};
  const card=document.createElement('details');card.className='queue-recovery';
  card.append(note('summary',item.title||'Delivery needs review'),note('p',item.confirmed?'Saved before the queue changed.':item.message),note('p',item.text,'pending-text'));
  const actions=note('div','','recovery-actions'),copy=note('button','Copy to draft','quiet-button'),dismiss=note('button','Dismiss','quiet-button');
  copy.type=dismiss.type='button';
  copy.addEventListener('click',()=>{
    if(((drafts.get(data.id)||'').trim()||(photoDrafts.get(data.id)||[]).length)&&!window.confirm('Replace your current draft with this saved version?'))return;
    drafts.set(data.id,item.text);photoDrafts.set(data.id,item.photos||[]);el('instruction').value=item.text;
    setView('conversation');updateComposer();showCommandResult('Copied to your draft.');
  });
  dismiss.addEventListener('click',async()=>{
    dismiss.disabled=true;
    try{await post('/api/queue/recovery/dismiss',{thread_id:data.id,queue_id:item.id});await refreshChat();}
    catch(error){dismiss.disabled=false;showCommandResult(error.message);}
  });
  actions.append(copy,dismiss);card.append(actions);return card;
}

function renderPanels(data){
  const projectNames=projects.filter(project=>(data.project_keys||[data.project_key]).includes(project.id)).map(project=>project.name).join(", ");
  const fields=[
    ["Chat",data.title], ["ID",data.id],
    ["Project",projectNames||data.workspace||"Without a project"],
    ["Folder",data.details?.folder||"Not recorded"],
    ["Model",data.control?.live?.model||data.details?.model||"Not recorded"],
    ["Reasoning",data.control?.live?.effort||data.details?.reasoning_effort||"Not recorded"],
    ["Branch",data.details?.branch||"Not recorded"],
    ["Type",data.subagent?"Subagent chat":"Main chat"],
    ["Archive",data.archived?"Archived":"Active"],
    ["Source",data.details?.history_source||"Local desktop history"]
  ];
  const previous=(data.queue_recovery||[]).filter(item=>item.confirmed);
  const signature=JSON.stringify([fields,data.plans,data.changes,previous,data.control?.live?.model_selection,data.control?.live?.reason,currentStatus?.computer_use?.state]);
  if(signature===panelSignature)return;panelSignature=signature;
  const positions=["changes-panel","details-panel"].map(id=>[id,el(id).scrollTop]);
  const text=(tag,value,className)=>{const item=document.createElement(tag);item.textContent=value;if(className)item.className=className;return item;};
  el('tab-changes').hidden=!data.changes?.length;
  if(activeView==='changes'&&!data.changes?.length)setView('conversation');
  const changes=el("changes-panel");
  const expanded=new Set([...changes.querySelectorAll("details[open]")].map(item=>item.dataset.path));
  changes.replaceChildren(text("h3","Recorded file changes"),text("p","Latest edit recorded for each file in this chat.","panel-help"));
  if(!data.changes?.length)changes.append(text("p","No file patches are present in this chat’s recent saved activity.","empty-message"));
  for(const change of data.changes||[]){
    const card=document.createElement("details");
    card.className="change-card";card.dataset.path=change.path;card.open=expanded.has(change.path);
    card.append(text("summary",change.path),text("p","Recorded status: "+change.status,"panel-help"));
    if(change.diff){
      const pre=document.createElement("pre");pre.append(text("code",change.diff));card.append(pre);
    }else if(!change.truncated)card.append(text("p","No patch text recorded.","panel-help"));
    if(change.truncated)card.append(text("p",change.diff
      ?"Patch preview shortened. Review the full change on your Mac."
      :"Preview unavailable for this large set of changes. Review the file on your Mac.","panel-help"));
    changes.append(card);
  }
  const details=el("details-panel");details.replaceChildren(text("h3","Conversation details"));
  const list=document.createElement("dl");for(const [label,value]of fields)list.append(text("dt",label),text("dd",value));details.append(list);
  for(const plan of data.plans||[]){details.append(text('h4','Saved plan'));const body=document.createElement('div');ChatMarkdown.render(body,plan.text);details.append(body);}
  details.append(text('h4','Questions for you'),text('p','Assistant questions include the same saved choices and a free-text answer. Replies use the desktop question format and go directly to a connected active chat. If the desktop can’t receive an answer, your draft stays in the question panel. An acknowledged answer clears its question. Queued and unconfirmed replies show delivery status. Live approvals have a separate Review panel. Secure macOS dialogs and sign-ins require your Mac.','panel-help'));
  details.append(text("h4","Your drafts and privacy"),text("p","This tab restores saved message text and uploaded photo selections when you reload. Signing out clears these drafts. Unsubmitted question and approval answers may need to be entered again after a reload.","panel-help"));
  details.append(text('h4','Live controls'),text('p',data.control?.live?.model_selection?'The shared desktop connection can change this chat’s model for subsequent turns.':data.control?.live?.reason||'The shared desktop control connection is unavailable.','panel-help'));
  details.append(text('h4','Desktop apps while locked'),text('p',currentStatus?.computer_use?.state==='blocked'?'The last native Chrome test could not unlock the locked Mac, even though Locked Use was installed. Background work and direct message delivery are separate. Tap Mac battery above for the check details.':'Tap Mac battery above to see the last locked-screen desktop-app check.','panel-help'));
  details.append(text("h4","Continue in the desktop app"),text("p","Use the desktop app to attach other file types, manage worktrees, or work in chats hosted elsewhere.","panel-help"));
  if(previous.length){
    const history=document.createElement('details');history.className='queue-recovery queue-versions';
    history.append(text('summary','Previous queue versions'));
    for(const item of previous)history.append(recoveryCard(data,item));
    details.append(history);
  }
  for(const [id,position]of positions)el(id).scrollTop=position;
}

async function openSelectedChat(id){
  const opening=selected!==id||document.body.classList.contains('home-open');
  const load=selectChat(id),version=selectionVersion,session=authVersion;
  if(await load!==true||!opening||!followDesktopSelection||version!==selectionVersion||session!==authVersion)return;
  if(selected!==id||document.body.classList.contains('home-open')||!connected||!selectedData?.control?.available||selectedData.archived)return;
  const live=selectedData.control.live;
  if(live?.stage!=='listener_refused'&&!live?.connected&&!live?.model_selection)await connectChat();
}

async function selectChat(id,navigate=true) {
  if(el('filter-sheet').open)el('filter-sheet').close();
  if(el('model-dialog').open&&id!==selected)el('model-dialog').close();
  if(el('approvals-dialog').open)el('approvals-dialog').close();el('approvals-banner').hidden=true;
  const reopening=document.body.classList.contains('home-open');
  if(el('questions-dialog').open)el('questions-dialog').close();el('questions-banner').hidden=true;questionSignature='';
  const url=new URL(location.href);url.searchParams.set("chat",id);
  if(navigate&&(!document.body.classList.contains("chat-open")||selected!==id)){
    try{
      if(!history.state?.companion)writeListURL(false);
      const fromList=history.state?.view==='list';
      history.pushState({companion:true,view:"chat",id,fromList},"",url.pathname+url.search);
    }catch(_){/* Browser history may be rate limited. Keep local navigation usable. */}
  }
  document.body.classList.remove('home-open');el('home-screen').hidden=true;
  if(id===selected&&selectedData){
    updateOtherRequests();document.activeElement?.blur();document.body.classList.add("chat-open");
    if(reopening){
      // Keep the transcript and draft but do not re-open saved actions until
      // the Mac revalidates this chat, including an unchanged response.
      setView("conversation");syncChatSelection();conversationNeedsScroll=true;conversationScroll.open();jumpLatest();
    }else renderQuestions();
    updateComposer();return refreshChat(true);
  }
  document.activeElement?.blur();cancelConversationReads();selectionVersion++;connectingChat=false;
  earlierResponses.clear();renderResponses([]);
  if(chatWarning){chatWarning=null;showNotice('');}
  visibleMessageCount=mobile()?phonePageSize:Infinity;
  selected=id;updateOtherRequests();conversationRevision=''; conversationScroll.open();selectedData=null;displayedRevision=null;deliveryMode='queue'; lastSignature="";panelSignature="";pendingSignature="";conversationNeedsScroll=true; messageMap.clear();nextBefore=null;loadedEarlier=false;loadingEarlier=false;el("command-result").textContent="";
  el("instruction").value=drafts.get(id)||"";
  el("instruction").disabled=true; el("send").disabled=true;
  el("messages").replaceChildren();el("pending").replaceChildren();el("title").textContent=chats.find(chat=>chat.id===id)?.title||"Loading conversation…";el("activity").textContent="Loading the recorded conversation…";
  el("workspace").textContent='';el('render-progress').hidden=true;el('mobile-state').textContent='Loading…';el('mobile-state').dataset.state='loading';
  for(const id of ["changes-panel","details-panel"])el(id).replaceChildren();
  document.body.classList.add("chat-open");
  previewResponses=[];
  setView("conversation");updateComposer();syncChatSelection();
  const fresh=refreshChat();
  const chat=chats.find(item=>item.id===id);
  if(chat){
    el("workspace").textContent=projectLabel(chat).name||chat.workspace||'Personal';
    const page=recentChats.get(id);
    if(page){
      previewResponses=page.responses;
      CompanionConversation.replaceWindow(messageMap,page,false);
      el('mobile-state').textContent='Last viewed · Updating…';
      renderMessages();
    }else if(chat.preview){
      const preview=document.createElement('div');
      preview.className='message chat-opening';
      const label=document.createElement('strong');
      label.className='message-role';
      label.textContent=chat.preview_role==='user'?'You · Preview':'ChatGPT · Preview';
      const body=document.createElement('div');
      body.className='message-text';body.textContent=chat.preview+(chat.preview_more||'');
      preview.append(label,body);el('messages').append(preview);
    }
  }
  return fresh;
}

// Keep the complete read for receipts and history, but lay out only the
// latest phone messages until the reader asks for earlier ones.
const phonePageSize=24;
let visibleMessageCount=Infinity;
function orderedMessages(){
  return [...messageMap.values()].sort((a,b)=>(a.ordinal??a.timestamp??0)-(b.ordinal??b.timestamp??0));
}
function updateMessageWindow(data){
  // Keep the first visible batch anchored while reading older history. A
  // sliding server window must not grow an idle phone's DOM on every poll.
  const anchored=Number.isFinite(visibleMessageCount)&&
    (visibleMessageCount>phonePageSize||!conversationScroll.following());
  const first=anchored?orderedMessages().slice(-visibleMessageCount)[0]:null;
  CompanionConversation.replaceWindow(messageMap,data,loadedEarlier);
  if(first&&messageMap.has(first.id)){
    const index=orderedMessages().findIndex(message=>message.id===first.id);
    visibleMessageCount=Math.max(visibleMessageCount,messageMap.size-index);
  }
}
function renderMessages(preservePosition=false){
  const allMessages=orderedMessages();
  const anchorId=CompanionConversation.pickupAnchor(selectedData);
  const queueKey=CompanionConversation.queueKey(selectedData);
  const responses=selectedData?.responses||previewResponses;
  const receipts=!selectedData?[]:deliveryReceipts.list(selected,allMessages).filter(item=>{
    if(item.priorQueue==null)return true;
    if(selectedData?.pending_instructions?.some(row=>row.id===item.queue_id))return false;
    if(item.queue_id)return Boolean(item.client_id)||item.anchor===anchorId;
    return item.anchor===anchorId&&item.priorQueue===queueKey;
  });
  const execution=selectedData?.control?.live?.execution;
  const working=CompanionConversation.working(execution,connected);
  const liveStatus=working&&CompanionConversation.chatStatus('working',{
    requests:execution.approval_count,details:execution.approvals,
    questions:selectedData.questions?.filter(q=>q.delivery==='unanswered').length
  });
  const waiting=selectedData?.waitingForPickup||[];
  const messages=allMessages.slice(-visibleMessageCount);
  const hasEarlier=messages.length<allMessages.length||nextBefore!==null;
  const signature=JSON.stringify([mobile(),messages,Boolean(selectedData),responses,hasEarlier,loadingEarlier,receipts,waiting,working,
    waiting.length&&[connected,selectedData.control.available,queueUI.canSendNow(selectedData)],
    liveStatus?.icon]);
  if(signature===lastSignature)return;
  const panel=el("messages"),nearBottom=conversationScroll?.following()??panel.scrollHeight-panel.scrollTop-panel.clientHeight<100;
  const first=!lastSignature,oldTop=panel.scrollTop,top=panel.getBoundingClientRect().top;
  const existing=new Map([...panel.querySelectorAll("article[data-message]")].map(article=>[article.dataset.message,article]));
  const previousGroups=new Map([...panel.querySelectorAll('details.progress-run')].map(group=>[group.dataset.answer,group]));
  const groups=mobile()?CompanionConversation.progressGroups(messages):new Map();
  const anchor=(!nearBottom||preservePosition)&&[...panel.children].find(item=>
    item.matches('article[data-message],details.progress-run')&&item.getBoundingClientRect().bottom>top);
  const anchorOffset=anchor?anchor.getBoundingClientRect().top-top:0;
  let historyNote=panel.querySelector(".history-note");
  if(!historyNote){historyNote=document.createElement("div");historyNote.className="history-note";panel.prepend(historyNote);}
  const historySignature=JSON.stringify([Boolean(selectedData),hasEarlier,loadingEarlier,Boolean(messages.length)]);
  if(historyNote.dataset.signature!==historySignature){historyNote.replaceChildren();historyNote.dataset.signature=historySignature;
  if(!selectedData)historyNote.textContent="Last viewed messages";
  else if(hasEarlier){
    const button=document.createElement("button");button.type="button";button.className="earlier-button";button.textContent=loadingEarlier?"Loading earlier messages…":"Load earlier messages";button.disabled=loadingEarlier;
    button.addEventListener("click",loadEarlier);historyNote.append(button);
  }else{const text=document.createElement("span");text.textContent=messages.length?"Beginning of the recorded conversation":"Conversation history";historyNote.append(text);}
  }
  let previous=historyNote;
  const retained=new Set();
  let run=null,inside=null;
  for(const message of messages){
    const assets=responses.filter(card=>message.text.includes(card.url)||card.aliases?.some(alias=>message.text.includes(alias))||message.text.includes('file://'));
    const key=String(message.id),signature=JSON.stringify([message,assets]);retained.add(key);
    let article=existing.get(key);
    if(!article||messageSignatures.get(article)!==signature){
    const replacement=document.createElement("article");replacement.className=`message ${message.role}`;replacement.dataset.message=key;messageSignatures.set(replacement,signature);
    const heading=document.createElement("div");heading.className="message-heading";
    const avatar=document.createElement("span");avatar.className="message-avatar";avatar.textContent=message.role==="user"?"Y":"DC";avatar.setAttribute("aria-hidden","true");
    const role=document.createElement("span");role.className="message-role";role.textContent=message.role==="user"?"You":"ChatGPT";
    const time=document.createElement("time");
    time.textContent=CompanionConversation.messageTime(message.timestamp,message.timestamp_precision);
    if(time.textContent!=="Time unavailable"){
      time.title="Recorded on your Mac";
      if(!message.timestamp_precision||message.timestamp_precision==='second')time.dateTime=new Date(message.timestamp).toISOString();
    }
    const copy=document.createElement("button");copy.type="button";copy.className="copy-message";copy.setAttribute("aria-label","Copy message");
    const showCopyIcon=()=>copy.replaceChildren(el('copy-icon').content.cloneNode(true));
    showCopyIcon();
    copy.addEventListener("click",async()=>{try{await navigator.clipboard.writeText(message.text);copy.textContent="Copied";}catch(_){copy.textContent="Select to copy";}setTimeout(showCopyIcon,1800);});
    heading.append(avatar,role,time);
    if(message.phase==="commentary"){const phase=document.createElement("span");phase.className="message-phase";phase.textContent="Progress update";heading.append(phase);}
    heading.append(copy);
    const body=document.createElement("div");body.className="message-text";ChatMarkdown.render(body,message.text,0,assets);
    replacement.append(heading,body);
    const answerReceipt=CompanionConversation.answerReceipt(message);
    if(answerReceipt){
      const status=document.createElement('p');status.className='answer-receipt';
      status.textContent=answerReceipt;replacement.append(status);
    }
    if(message.photos?.length){
      const photos=document.createElement('div');photos.className='message-photos';
      for(const photo of message.photos){
        if(!/^\/api\/(?:photos\/[a-f0-9]{32}|response\/[\w-]+\/input\/[\w-]+\/\d{1,3})$/.test(photo.url))continue;
        const link=document.createElement('a');link.href=photo.url;link.dataset.preview='image';
        link.setAttribute('aria-haspopup','dialog');link.target='_blank';link.rel='noopener noreferrer';
        const img=document.createElement('img');img.alt=photo.name||'Attached photo';img.loading='lazy';img.decoding='async';
        img.addEventListener('error',()=>{link.textContent='Photo unavailable · Tap to retry';});
        img.src=photo.url;link.append(img);photos.append(link);
      }
      replacement.append(photos);
    }
    if(article)article.replaceWith(replacement);article=replacement;
    }
    const group=groups.get(message.id);
    if(group){
      if(run?.dataset.answer!==group.key){
        run=previousGroups.get(group.key);
        previousGroups.delete(group.key);
        if(!run){
          run=document.createElement('details');
          run.className='progress-run';run.dataset.answer=group.key;
          const summary=document.createElement('summary');
          summary.addEventListener('click',()=>{
            // Let the reader inspect progress without a resize jumping to the end.
            // A short update or a collapse can still leave us at the bottom.
            conversationScroll.pause();
            requestAnimationFrame(()=>{
              if(!summary.isConnected||!panel.clientHeight)return;
              if(panel.scrollHeight-panel.scrollTop-panel.clientHeight<2)conversationScroll.bottom();
              else updateJump();
            });
          });
          run.append(summary);
          // If a final answer arrives while the reader is reviewing the updates,
          // leave them expanded so the visible text does not disappear.
          run.open=!first&&!nearBottom&&existing.has(key);
        }
        inside=run.firstElementChild;
        const label=group.count===1?'1 progress update':group.count+' progress updates';
        if(inside.textContent!==label)inside.textContent=label;
        if(previous.nextElementSibling!==run)previous.after(run);
        previous=run;
      }
      if(inside.nextElementSibling!==article)inside.after(article);
      inside=article;
    }else{
      if(previous.nextElementSibling!==article)previous.after(article);
      previous=article;
    }
  }
  for(const group of previousGroups.values())group.remove();
  for(const [key,article]of existing)if(!retained.has(key))article.remove();
  panel.querySelector(".empty-message")?.remove();
  if(!messages.length&&!receipts.length&&!waiting.length){const text=document.createElement("p");text.className="empty-message";text.textContent=selectedData?.archived?'No messages are saved in this chat.':'No messages yet. Write your first message below to get started.';panel.append(text);}
  renderConversationTail(panel,receipts,liveStatus,waiting);
  if((first||nearBottom)&&!preservePosition&&activeView==="conversation")jumpLatest();
  else if(anchor?.isConnected)panel.scrollTop=oldTop+anchor.getBoundingClientRect().top-top-anchorOffset;
  else panel.scrollTop=oldTop;
  lastSignature=signature;
  updateJump();
}

function mergeResponses(latest=[]){
  const cards=new Map(earlierResponses);
  for(const card of latest)cards.set(card.url,card);
  return [...cards.values()];
}

function renderResponses(cards){
  const panel=el('response-assets');
  el('open-files').hidden=!cards.length;
  el('file-count').textContent=cards.length>99?'99+':cards.length;
  el('open-files').setAttribute('aria-label','Chat files and links, '+cards.length);
  if(!cards.length&&el('file-sheet').open)el('file-sheet').close();
  const signature=JSON.stringify(cards);
  if(panel.dataset.signature===signature)return;
  panel.dataset.signature=signature;panel.hidden=!cards.length;panel.replaceChildren();
  for(const card of cards){
    const link=document.createElement('a');link.href=card.url;link.target='_blank';link.rel='noopener noreferrer';
    if(card.kind==='file'&&/\.(?:xlsx|docx|pptx|zip|csv)$/i.test(card.name))link.download=card.name;
    if(card.kind==='image'&&!card.inline&&!card.cloud&&!card.url.includes('/project/')){
      const image=document.createElement('img');image.src=card.url;image.loading='lazy';image.alt=card.name;link.append(image);
    }
    const preview=['image','snapshot','video','audio'].includes(card.kind);
    if(preview){
      link.dataset.preview=card.kind==='snapshot'?'image':card.kind;
      link.dataset.filename=card.name;
      link.setAttribute('aria-haspopup','dialog');
    }
    const label=document.createElement('span');
    const pull=card.kind==='link'&&card.url.match(/^https:\/\/github.com\/[^/]+\/([^/]+)\/pull\/(\d+)$/);
    const name=pull?pull[1]+' #'+pull[2]:card.name;
    link.dataset.kind=card.kind;
    link.title=card.name;
    label.textContent=(card.cloud?'☁ ':'')+name+(preview||link.hasAttribute('download')?'':' ↗');
    link.append(label);panel.append(link);
  }
  filterFiles();
}
function renderConversationTail(panel,receipts,liveStatus,waiting){
  let tail=panel.querySelector('.conversation-live');
  if(!tail){tail=document.createElement('div');tail.className='conversation-live';panel.append(tail);}
  const openOptions=new Set([...tail.querySelectorAll('.waiting-options[open]')].map(node=>node.dataset.queueId));
  tail.replaceChildren();
  for(const item of waiting){
    const card=queueUI.waitingMessage(item,selectedData,'Waiting for Mac');
    const options=card.querySelector('.waiting-options');
    if(options&&openOptions.has(item.id))options.open=true;
    tail.append(card);
  }
  for(const receipt of receipts){
    if(receipt.priorQueue!=null){
      const label={sending:'Sending…',waiting:'Waiting for Mac',syncing:'Syncing with Mac…'}[receipt.state];
      const card=queueUI.waitingMessage(receipt,selectedData,label);
      card.dataset.request=receipt.id;tail.append(card);continue;
    }
    const card=document.createElement('div');card.className='delivery-receipt';card.dataset.request=receipt.id;
    const state=document.createElement('small');
    state.textContent=receipt.state==='accepted'?'Accepted by Mac · Syncing conversation…':'Sending to your Mac…';
    card.setAttribute('role','status');card.append(state);
    tail.append(card);
  }
  if(liveStatus){
    const indicator=document.createElement('div');
    indicator.className='working-indicator';indicator.setAttribute('role','status');
    const label=liveStatus.kind==='attention'?'Waiting for your response…':'Working on your Mac…';
    indicator.append(chatStatusBadge({...liveStatus,label}));
    tail.append(indicator);
  }
}

async function loadEarlier(){
  if(loadingEarlier||!selected)return;
  if(visibleMessageCount<messageMap.size){
    conversationScroll.pause();
    visibleMessageCount+=phonePageSize;
    renderMessages(true);
    return;
  }
  if(nextBefore===null)return;
  const id=selected,cursor=nextBefore,version=selectionVersion;conversationScroll.pause();loadingEarlier=true;renderMessages();
  try{
    const data=await api(`/api/chat?id=${encodeURIComponent(id)}&before=${cursor}`);
    if(id!==selected||version!==selectionVersion)return;
    for(const card of data.responses||[])earlierResponses.set(card.url,card);
    for(const message of data.messages)messageMap.set(message.id,message);
    if(selectedData){
      selectedData.responses=mergeResponses(selectedData.responses);
      renderResponses(CompanionConversation.chatFiles(selectedData.responses,messageMap.values(),id));
    }
    visibleMessageCount+=phonePageSize;
    nextBefore=data.next_before??null;loadedEarlier=true;loadingEarlier=false;renderMessages(true);
  }catch(error){if(id===selected&&version===selectionVersion){loadingEarlier=false;renderMessages();el("command-result").textContent=`Earlier messages could not load: ${error.message}`;}}
}

async function refreshChat(fresh=false,watch=false){
  if(!selected||document.body.classList.contains('home-open'))return true;
  const key=authVersion+':'+selectionVersion+':'+selected;
  if(chatRefreshPromise?.key===key){
    const previous=chatRefreshPromise.promise;
    if(!fresh)return previous;
    if(chatRefreshPromise.waiting){
      cancelConversationReads();
      return refreshChat();
    }
    await previous;
    if(key!==authVersion+':'+selectionVersion+':'+selected)return;
    return refreshChat();
  }
  if(!watch){watchMarker='';watchMisses=0;}
  const marker=watch&&conversationRevision?(watchMarker||'now'):'';
  const task=readCurrentChat(marker);chatRefreshPromise={key,promise:task,waiting:marker&&marker!=='now'};
  try{return await task;}finally{if(chatRefreshPromise?.promise===task)chatRefreshPromise=null;}
}
function renderChatActivity(data){
  const live=data.control.live,execution=live?.execution;
  const snapshot=currentStatus?.execution?.[data.id];
  const latest=(snapshot?.checked_at||0)>(execution?.checked_at||0)?snapshot:execution;
  const state=CompanionConversation.status(data.last_recorded_turn,latest,connected);
  const status=CompanionConversation.chatStatus(state,{
    recorded:data.last_recorded_turn?.status,requests:execution?.approval_count,details:execution?.approvals,
    questions:displayQuestions(data).filter(q=>q.delivery==='unanswered').length,
    waiting:data.waitingForPickup.length,queued:data.activityView.queued
  });
  const sync=live?.connected?'Synced with Mac':'Viewing Mac history';
  showChatStatus(showRenderProgress(data,status),sync+' · ',' · '+data.activityView.time);
}
async function readCurrentChat(marker='') {
  if (!selected||document.body.classList.contains('home-open')) return true;
  const id=selected,version=selectionVersion,request=++chatRequestVersion;
  try {
    const headers=conversationRevision?{'If-None-Match':conversationRevision}:{};
    if(marker)headers['X-Companion-Watch']=marker;
    const data=await api(`/api/chat?id=${encodeURIComponent(id)}`,{headers});
    if(id!==selected||version!==selectionVersion||request!==chatRequestVersion||document.body.classList.contains('home-open'))return;
    if(marker){
      watchMarker=data.watch||'';
      watchMisses=data.unchanged&&marker!=='now'&&marker!==watchMarker?Math.min(3,watchMisses+1):0;
    }
    if(csrf&&!connected){
      connected=true;
      showHistoryConnection(true);
    }
    deliveryReceipts.observed(id,request,data.unchanged?selectedData:data);
    if(data.unchanged&&selectedData){
      renderQuestions();
      // The transcript ETag omits the live check time. Work may have gone stale or just been confirmed.
      const execution=selectedData.control?.live?.execution;
      if(execution){
        if(Number.isFinite(data.checked_at)&&data.checked_at>0)execution.checked_at=data.checked_at;
        renderChatActivity(selectedData);
      }
      renderMessages();if(conversationNeedsScroll&&activeView==='conversation')jumpLatest();return true;
    }
    recentChats.remember(id,data);
    previewResponses=[];
    el('messages').querySelector('.chat-opening')?.remove();
    data.responses=mergeResponses(data.responses);conversationRevision=data.view_revision||'';selectedData=data;
    chatWarning=null;
    if(connected)showNotice('');
    reconcileChatSummary(data);
    renderQuestions();
    renderPanels(data);
    el("title").textContent=data.title; el("workspace").textContent=projectLabel(data).name||data.workspace||'Personal';
    const queue=CompanionConversation.queueView(data,workingChat(data),deliveryReceipts.list(id,data.messages));
    data.waitingForPickup=queue.waiting;
    data.activityView={
      queued:queue.queued.length,
      time:shortTime(Math.max(data.updated_at||0,...data.messages.map(message=>message.timestamp||0)))
    };
    renderChatActivity(data);
    const available=data.control.available;
    const signature=JSON.stringify([queue.queued,available,queueUI.canSendNow(data),data.queue_recovery]);
    if(signature!==pendingSignature){pendingSignature=signature;el("pending").replaceChildren();
      const queued=queueUI.render(data,queue.queued);if(queued)el('pending').append(queued);
      for(const item of data.queue_recovery||[])if(!item.confirmed)el('pending').append(recoveryCard(data,item));

    }
    updateMessageWindow(data);
    renderResponses(CompanionConversation.chatFiles(data.responses,messageMap.values(),id));
    if(!loadedEarlier)nextBefore=data.next_before??null;
    renderMessages();
    displayedRevision=data.message_revision;
    updateComposer();
    if(conversationNeedsScroll&&activeView==='conversation')jumpLatest();
    scheduleMarkViewed();
    if(el('model-dialog').open)renderModelDialog();
    return true;
  }catch(error){if(id===selected&&version===selectionVersion&&request===chatRequestVersion){
    markChatStale(id,error.message);
  }return false;}
}

function reconcileChatSummary(data){
  const id=data.id,live=data.control?.live?.execution,snapshot=currentStatus?.execution?.[id];
  if(currentStatus&&live&&(live.checked_at||0)>=(snapshot?.checked_at||0)){
    currentStatus.execution=currentStatus.execution||{};
    currentStatus.execution[id]=live;
  }
  // A selected conversation polls faster than the workspace. Refresh the
  // actual list on a material change, leaving its revision and ordering intact.
  const row=chats.find(chat=>chat.id===id);
  if(!row||row.previewOnly)return;
  const pending=data.questions.filter(q=>q.delivery==='unanswered').length;
  if(row.title!==data.title||row.archived!==data.archived||
     row.last_recorded_turn?.turn_id!==data.last_recorded_turn?.turn_id||
     row.last_recorded_turn?.status!==data.last_recorded_turn?.status||
     Boolean(row.has_queued_messages)!==Boolean(data.pending_instructions?.length)||
     questionCount(row)!==pending)workspacePoll.wake();
}

function markChatStale(id,message){
  if(selectedData)selectedData={...selectedData,control:{...selectedData.control,available:false,reason:'Reconnecting. Your draft is kept; sending resumes after a fresh check.',live:{connected:false,execution:{status:'unknown'}}}};
  conversationRevision='';displayedRevision=null;
  el('render-progress').hidden=true;
  if(currentStatus?.execution)currentStatus.execution[id]={status:'unknown'};
  showChatStatus({kind:'offline',icon:'reconnect',label:'Reconnecting'},'',' · showing the last saved update');
  if(selectedData)renderPanels(selectedData);
  renderQuestions();if(selectedData)renderMessages();updateComposer();
  el("control-status").textContent='Reconnecting. Your draft is kept; sending resumes after a fresh check.';
  chatWarning={id,message:`Showing the last conversation update. ${message}`};
  showNotice(chatWarning.message);
}

function showHistoryConnection(online){
  document.body.classList.toggle('disconnected',!online);
  el('connection').textContent=online?'History connected':'Disconnected';
  el('connection-dot').className=online?'dot connected':'dot offline';
  el('footer-connection').textContent=online?'Mac history online':'Connection interrupted';
}

function showStartupError(message){
  if(!document.body.classList.contains('booting'))return;
  el('startup-message').textContent=message;
  el('startup-retry').hidden=false;
}
function showWorkspaceState(){
  const message=catalogError||statusError;
  el('sidebar-retry').hidden=!message;
  showNotice(message);
  if(message)el('footer-connection').textContent=catalogError?'Couldn’t refresh chats':'Checking Mac status…';
}
async function refreshAll(force=false,skipChat=false){
  if(refreshPromise){
    if(force!==true)return refreshPromise;
    const before=workspaceEpoch;
    await refreshPromise;
    if(before!==workspaceEpoch)return false;
    if(refreshPromise)return refreshPromise;
  }
  if(force===true)catalogRevision='';
  const task=refreshWorkspace(skipChat,force===true);refreshPromise=task;
  try{return await task;}finally{if(refreshPromise===task)refreshPromise=null;}
}
async function refreshWorkspace(skipChat=false,force=false){
  const version=authVersion,epoch=workspaceEpoch,scope=catalogEpoch,limit=catalogLimit;
  const current=()=>version===authVersion&&epoch===workspaceEpoch&&scope===catalogEpoch;
  // Status and history have independent deadlines. A busy owner or an
  // account lookup should not prevent browsing the inbox.
  if(force||!currentStatus||statusError||Date.now()-lastStatusCheck>=1500)void refreshStatus();
  try{
    const list=await api(limit?'/api/chats?limit='+limit:'/api/chats',catalogRevision?{headers:{'If-None-Match':'"'+catalogRevision+'"'}}:{});
    if(!current())return false;
    if(!list.unchanged){
      if(!Array.isArray(list.chats))throw new Error('The Mac returned an incomplete list.');
      chats=list.chats;projects=list.projects||[];catalogRevision=list.revision||'';
      if(limit===catalogPageSize)inboxPreview.save(chats);
      catalogMore=Boolean(limit&&list.has_more);
      applyReadAcknowledgements();renderProjects();
    }
    catalogError='';
    if(csrf)connected=true;
    renderChats();
    document.body.classList.remove('booting','signed-out','disconnected');document.body.classList.add('ready');
    showHistoryConnection(true);showWorkspaceState();
    if(initialSelectionPending){
      initialSelectionPending=false;
      document.body.classList.add('home-open');el('home-screen').hidden=false;
    }else if(!skipChat&&await refreshChat(force)===false)return false;
    if(!current())return false;
    updateComposer();
    globalThis.CompanionStartup?.rendered(api);
    return true;
  }catch(error){
    if(!current())return false;
    catalogError='The chat list could not refresh. '+error.message;
    globalThis.CompanionStartup?.rendered(api,false);
    if(statusError&&!selectedData?.control?.available){
      connected=false;showHistoryConnection(false);updateComposer();
    }
    showStartupError(catalogError);
    showWorkspaceState();
    return false;
  }
}

function refreshStatus(){
  if(statusPromise)return statusPromise;
  const task=readStatus().finally(()=>{if(statusPromise===task)statusPromise=null;});
  statusPromise=task;
  return task;
}
async function readStatus(){
  const version=authVersion,epoch=workspaceEpoch;
  const current=()=>version===authVersion&&epoch===workspaceEpoch;
  try{
    const status=await api('/api/status',{headers:{'X-Companion-Power':'summary'}});
    if(!current())return;
    // A selected chat can finish a fresher live check while status is pending.
    const live=selectedData?.control?.live?.execution;
    const snapshot=status.execution?.[selectedData?.id];
    const independentRequest=value=>value?.hook_count||value?.approvals?.some(item=>item.kind==='notice');
    if(!independentRequest(live)&&!independentRequest(snapshot)&&live?.checked_at&&live.checked_at>(status.execution?.[selectedData.id]?.checked_at||0)&&Date.now()-live.checked_at<=15000){
      status.execution={...status.execution,[selectedData.id]:live};
    }
    const updateRender=selectedData?.activityView&&(currentStatus?.renders?.[selectedData.id]||status.renders?.[selectedData.id]);
    csrf=status.csrf;currentStatus=status;connected=true;
    const newer=selectedData?.activityView&&snapshot?.checked_at>(live?.checked_at||selectedData.snapshot_at||0);
    if((updateRender||newer)&&!chatWarning)renderChatActivity(selectedData);
    if(newer&&!chatWarning&&selectedData.questions?.length)renderQuestions();
    for(const store of [drafts,photoDrafts,commandAttempts,newChatDrafts,modelAttempts,questionDrafts,recentChats])store.bind(status.draft_scope);
    if(updater?.check(status.build))return;
    statusError='';lastStatusCheck=Date.now();
    newChatFlow?.refreshModels();
    if(el('model-dialog').open)renderModelDialog();
    if(!document.body.classList.contains('booting'))renderChats();
    renderUsage();renderPower(status.power||{});
    el('new-chat').disabled=!status.control?.available;
    el('phone-setup').hidden=!status.phone_setup_available;
    el('sign-out-area').hidden=status.mode!=='remote';
    el('account-description').textContent=status.mode==='remote'?'This browser is paired with your Mac.':'You’re viewing Companion on this Mac.';
    el('location-badge').textContent=status.mode==='remote'?'Paired browser':'On this Mac';
    showHistoryConnection(true);showWorkspaceState();
    if(el('host-dialog').open)renderHostStatus();
    updateComposer();
    if(status.phone_setup_available&&el('phone-dialog').open)await showDevices();
  }catch(error){
    if(!current())return;
    statusError='Mac status could not refresh. '+error.message;
    el('new-chat').disabled=true;
    if(currentStatus){
      currentStatus.renders={};
      el('render-progress').hidden=true;
      currentStatus.execution={};
      if(currentStatus.usage)currentStatus.usage.stale=true;
      currentStatus.control={available:false};
    }
    renderPower(currentStatus?.power||{},true);renderUsage();
    if(el('host-dialog').open)renderHostStatus();
    if(catalogError&&!selectedData?.control?.available){
      connected=false;showHistoryConnection(false);
    }
    if(!document.body.classList.contains('booting'))renderChats();
    showWorkspaceState();updateComposer();
  }
}

async function changeCatalog(limit){
  if(document.body.classList.contains('signed-out'))return false;
  if(limit>999)limit=null;
  if(catalogLimit===limit)return refreshPromise||!catalogError;
  catalogEpoch++;catalogLimit=limit;catalogRevision='';
  // An old full search must never block, replace, or re-expand Recent.
  for(const controller of catalogReads)controller.abort();
  refreshPromise=null;
  return refreshAll(false,true);
}
function needsFullCatalog(){
  return inboxView!=='recent'||el('chat-filter').value!=='active'||el('project-filter').value||
    el('search').value.trim()||!el('projects').hidden||el('filter-sheet').open||markingAll;
}
function resetCatalogView(){
  el('chats').scrollTop=0;
  const full=needsFullCatalog();
  shownCount=full?catalogPageSize:recentLimit;
  void changeCatalog(full?null:recentLimit);
}
// Move the actual controls on layout changes. Their current selection, listeners,
// pairing and draft state stay shared with the desktop layout.
const filterBar=document.querySelector('.browse-toolbar');
function placePhoneControls(){
  const phone=mobile();
  for(const id of ['file-sheet','filter-sheet'])if(el(id).open)el(id).close();
  if(phone){
    el('file-list').append(el('response-assets'));
    el('filter-content').append(filterBar,el('projects'));
    el('browse-options').open=true;
  }else{
    el('files-home').after(el('response-assets'));
    el('inbox-message').before(filterBar);
    el('browse-options').open=false;
    el('chats').before(el('projects'));
  }
  filterFiles();
  if(selectedData){
    if(document.body.classList.contains('chat-open'))renderMessages(true);
    else lastSignature='';
  }
}
function filterFiles(){
  const query=mobile()?el('file-search').value.trim().toLowerCase():'';
  let count=0;
  for(const link of el('response-assets').children){
    link.hidden=!!query&&!(link.title+' '+link.textContent).toLowerCase().includes(query);
    if(!link.hidden)count++;
  }
  el('file-empty').hidden=!!count||!query;
}
placePhoneControls();
phoneLayout.addEventListener('change',placePhoneControls);
el('file-search').addEventListener('input',filterFiles);
el('open-files').addEventListener('click',()=>{
  el('file-search').value='';filterFiles();
  el('file-sheet').showModal();el('file-list').scrollTop=0;
});
el('files-close').addEventListener('click',()=>el('file-sheet').close());
el('open-filters').addEventListener('click',()=>{el('filter-sheet').showModal();void changeCatalog(null);});
el('filter-sheet').addEventListener('close',()=>{
  el('projects').hidden=true;el('projects-toggle').setAttribute('aria-pressed','false');
  if(!needsFullCatalog()){shownCount=recentLimit;void changeCatalog(recentLimit);}
});
el('filters-close').addEventListener('click',()=>el('filter-sheet').close());
el('reset-filters').addEventListener('click',()=>{
  el('project-filter').value='';el('chat-filter').value='active';applyFilter();
});
el('projects').addEventListener('click',event=>{
  if(el('filter-sheet').open&&event.target.closest('button'))el('filter-sheet').close();
});
for(const button of document.querySelectorAll('.chat-shortcuts button')){
  button.addEventListener('click',()=>{
    el('chat-actions-dialog').close();
    if(button.dataset.control)el(button.dataset.control).click();
    else{
      const view=button.dataset.view;
      setView(el('tab-'+view).hidden?'conversation':view);
      el(activeView==='conversation'?'messages':activeView+'-panel').focus({preventScroll:true});
    }
  });
}

el('catalog-more').addEventListener('click',()=>{
  shownCount+=catalogPageSize;
  if(!needsFullCatalog()){
    recentLimit=shownCount;
    void changeCatalog(recentLimit);
  }
  renderChats();
});
el('search').addEventListener('input',()=>{resetCatalogView();renderChats();});
el('home').addEventListener('click',goHome);
for(const view of ['recent','unread','working','reply'])el('quick-'+view).addEventListener('click',()=>chooseInbox(view));
el('weekly-usage').addEventListener('click',()=>{el('usage-dialog').showModal();renderUsage();});el('usage-close').addEventListener('click',()=>el('usage-dialog').close());
el('mark-all-read').addEventListener('click',async()=>{
  if(markingAll||!connected)return;markingAll=true;el('inbox-message').textContent='';renderHome();const version=authVersion;
  try{if(await changeCatalog(null)!==true||version!==authVersion||catalogError)return;
    for(const chat of visibleChats().filter(chat=>chat.unread)){await api('/api/read-state',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:chat.id,revision:chat.message_revision,operation:'read'})});if(version!==authVersion)return;chat.unread=false;readAcknowledgements.set(chat.id,chat.message_revision);}renderChats();}
  catch(error){if(version===authVersion)el('inbox-message').textContent=error.message;}
  finally{markingAll=false;if(version===authVersion&&!needsFullCatalog())void changeCatalog(recentLimit);renderHome();}
});
el('expand-draft').addEventListener('pointerdown',event=>event.preventDefault());
el('expand-draft').addEventListener('click',()=>{
  el('instruction').focus({preventScroll:true});
  expandedChat=expandedChat===selected?null:selected;
  updateComposer();
});
let modelDialogChat=null,copyReview=null,modelOptions='',modelRoute=null;
function modelState(){
  const data=selectedData,live=data?.control?.live||{},turn=data?.last_recorded_turn;
  const current=live.model||data?.details?.model||'',effort=live.effort||data?.details?.reasoning_effort||'';
  const available=connected&&data?.control?.available&&!data.archived&&!data.subagent&&data.id===modelDialogChat;
  const direct=available&&live.model_selection===true;
  const canCopy=available&&data.control.model_copy&&turn?.status==='completed'&&turn.turn_id&&
    !data.pending_instructions?.length&&!workingChat(data)&&!commandAttempts.has(selected)&&!photoUploads.has(selected);
  return {current,effort,direct,canCopy,available,turnId:turn?.turn_id};
}
function renderModelDialog(changed=false){
  const state=modelState(),models=currentStatus?.models||[],choice=el('model-choice'),efforts=el('effort-choice');
  const options=JSON.stringify([models,state.current,state.effort]);
  const previousEffort=modelOptions&&efforts.value;
  if(modelOptions!==options){
    const previous=choice.value;
    choice.replaceChildren();
    for(const m of models)choice.append(new Option(m.name,m.id));
    const initial=models.some(m=>m.id===state.current)?state.current:'';
    if(!initial)choice.prepend(new Option('Choose a model',''));
    choice.value=modelOptions&&models.some(m=>m.id===previous)?previous:initial;
    modelOptions=options;changed=true;
  }
  const active=models.find(m=>m.id===state.current),model=models.find(m=>m.id===choice.value);
  if(changed){
    efforts.replaceChildren();
    const levels=model?.efforts||[];
    for(const level of levels)efforts.append(new Option(effortLabel(level),level));
    const preferred=previousEffort||state.effort||model?.default_effort;
    efforts.value=levels.includes(preferred)?preferred:levels.includes(model?.default_effort)?model.default_effort:levels[0]||'';
    if(!levels.length)efforts.append(new Option('Model default',''));
  }
  if(modelRoute!==null&&modelRoute!==state.direct){
    el('model-result').textContent='Your connection changed. Review the new action before applying it.';
    copyReview=null;
  }
  modelRoute=state.direct;
  const enabled=Boolean(models.length&&!modelSaving&&(state.direct||state.canCopy));
  choice.disabled=!enabled;efforts.disabled=!enabled||!model?.efforts.length;
  const key=JSON.stringify([selected,state.direct,state.turnId,choice.value,efforts.value]);
  if(!enabled||state.direct||key!==copyReview)copyReview=null;
  el('model-current').textContent='Current · '+(active?.name||state.current||'Unknown')+(state.effort?' · '+effortLabel(state.effort):'');
  el('live-control-help').textContent=!state.available?'Model changes are unavailable for this chat.':
    !models.length?'Waiting for the account’s model list…':
    state.direct?'Changes apply to the next message in this chat.':
    !state.canCopy?'This Mac can’t change the open chat directly. Finish the current reply and any pending messages before making a copy.':
    copyReview?'Create a separate chat with this history and your selected settings? Your original stays intact. Draft text is copied without sending. Any attached photos stay here.':
    'This Mac can’t switch models in place. Continue in a separate copy with your conversation history.';
  const apply=el('model-apply');
  apply.disabled=!enabled||!model||(!state.direct&&!efforts.value)||(choice.value===state.current&&efforts.value===state.effort);
  apply.textContent=modelSaving?'Saving…':state.direct?'Apply to this chat':copyReview?'Confirm & open copy':'Review copy';
  el('model-close').disabled=modelSaving;
  return {key,state};
}
el('model-trigger').addEventListener('click',()=>{
  if(!selectedData||modelSaving)return;
  modelDialogChat=selected;modelOptions='';copyReview=null;modelRoute=null;
  el('model-result').textContent='';renderModelDialog();el('model-dialog').showModal();
});
el('model-dialog').addEventListener('cancel',event=>{if(modelSaving)event.preventDefault();});
el('model-close').addEventListener('click',()=>el('model-dialog').close());
for(const id of ['model-choice','effort-choice'])el(id).addEventListener('change',()=>{
  el('model-result').textContent='';renderModelDialog(id==='model-choice');
});
el('model-form').addEventListener('submit',async event=>{
  event.preventDefault();
  if(modelSaving||modelDialogChat!==selected||!el('model-dialog').open)return;
  const previousRoute=modelRoute;
  const {key,state}=renderModelDialog();
  if(previousRoute!==state.direct||el('model-apply').disabled)return;
  const copying=!state.direct;
  if(copying&&copyReview!==key){copyReview=key;renderModelDialog();return;}
  const target=selected,version=authVersion,selection=selectionVersion;
  const model=el('model-choice').value,effort=el('effort-choice').value||null;
  const token=modelAttempts.get(key)||crypto.randomUUID();
  modelAttempts.set(key,token);
  const payload={thread_id:target,model,effort,command_id:token};
  if(copying)Object.assign(payload,{turn_id:state.turnId,confirmed:true});
  const current=()=>version===authVersion&&selection===selectionVersion&&selected===target;
  copyReview=null;modelSaving=true;el('model-result').textContent=copying?'Creating and checking the copy…':'Checking the saved model…';
  el('model-apply').disabled=true;el('model-close').disabled=true;
  el('model-choice').disabled=true;el('effort-choice').disabled=true;
  try{
    const result=await post(copying?'/api/model/copy':'/api/model',payload);
    if(version!==authVersion)return;
    if(result.state!==(copying?'created':'updated')||result.model!==model||effort&&result.effort!==effort||
       copying&&(!result.thread_id||result.thread_id===target))throw Error('Check the result on your Mac before trying again.');
    modelAttempts.delete(key);
    if(!current())return;
    el('model-dialog').close();
    if(copying){
      const text=drafts.get(target);
      if(text&&!drafts.has(result.thread_id))drafts.set(result.thread_id,text);
      await selectChat(result.thread_id);
      if(version!==authVersion||selected!==result.thread_id)return;
      void refreshAll(true,true);
    }else{
      await refreshChat(true);if(!current())return;
    }
    showCommandResult(result.message,true);
  }catch(error){
    if(current()){
      if(error.result?.state==='rejected')modelAttempts.delete(key);
      el('model-result').textContent=error.message;
    }
  }finally{
    modelSaving=false;
    if(version===authVersion){updateComposer();if(el('model-dialog').open)renderModelDialog();}
  }
});
let nextQueuePreparation=0;
el("instruction").addEventListener("input",()=>{
  const text=el("instruction").value;
  if(selected)drafts.set(selected,text);
  updateComposer();
  if(!selected||!connected||!selectedData?.control?.available||!text.trim()||commandAttempts.has(selected))return;
  if(!['queue','queue_and_open'].includes(deliveryMode)||Date.now()<nextQueuePreparation)return;
  nextQueuePreparation=Date.now()+30000;
  // An empty hint only. Send never waits for it or retries a mutation.
  void post('/api/command/prepare',{}).catch(()=>{});
});
el("instruction").addEventListener("keydown",event=>{if(event.key==="Enter"&&(event.metaKey||event.ctrlKey)&&!event.isComposing){event.preventDefault();if(!el("send").disabled)el("composer").requestSubmit();}});
el("project-filter").addEventListener("change",applyFilter);el("chat-filter").addEventListener("change",applyFilter);
el("projects-toggle").addEventListener("click",()=>{el("projects").hidden=!el("projects").hidden;void changeCatalog(needsFullCatalog()?null:recentLimit);el("projects-toggle").setAttribute("aria-pressed",String(!el("projects").hidden));});
const views=["conversation","changes","details"];
for(const name of views){const tab=el("tab-"+name);tab.addEventListener("click",()=>setView(name));tab.addEventListener("keydown",event=>{const visible=views.filter(view=>!el('tab-'+view).hidden),index=visible.indexOf(name);let next;if(event.key==="ArrowRight")next=(index+1)%visible.length;else if(event.key==="ArrowLeft")next=(index+visible.length-1)%visible.length;else if(event.key==="Home")next=0;else if(event.key==="End")next=visible.length-1;else return;event.preventDefault();setView(visible[next]);el("tab-"+visible[next]).focus();});}
for(const id of ['refresh','notice-retry','sidebar-retry'])el(id).addEventListener('click',()=>refreshAll(true));
if(window.CompanionRefresh)CompanionRefresh.install({refresh:()=>refreshAll(true),reload:()=>updater?.reload(),isMobile:mobile});
else el('manual-refresh').addEventListener('click',()=>refreshAll(true));
for(const dialog of document.querySelectorAll('dialog'))dialog.addEventListener('close',scheduleMarkViewed);
function showList(){
  cancelConversationReads();
  for(const id of ['file-sheet','chat-actions-dialog','approvals-dialog','questions-dialog']){
    if(el(id).open)el(id).close();
  }
  el('approvals-banner').hidden=true;
  el('questions-banner').hidden=true;
  document.activeElement?.blur();
  document.body.classList.remove('chat-open');
  document.body.classList.add('home-open');
  el('home-screen').hidden=false;
  renderChats();
}
function writeListURL(push){
  const url=new URL(location.href);
  url.searchParams.delete('chat');
  try{
    history[push?'pushState':'replaceState']({companion:true,view:'list'},'',url.pathname+url.search);
  }catch(_){/* A restricted history API must not block the list. */}
}
function backToChats(){
  showList();
  const entry=history.state;
  // Only traverse a known list entry. A restored web app may have lost it.
  if(entry?.companion&&entry.view==='chat'&&entry.fromList&&entry.id===selected&&history.length>1){
    try{
      history.back();
      setTimeout(()=>{
        if(document.body.classList.contains('home-open')&&history.state===entry)writeListURL(false);
      },500);
      return;
    }catch(_){/* Fall through when traversal is unavailable. */}
  }
  writeListURL(false);
}
function newChatProject(){return el('project-filter').value||(!document.body.classList.contains('home-open')?selectedData?.project_key:'')||'personal';}
function post(path,payload){return api(path,{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify(payload)});}
if(window.CompanionNewChat)newChatFlow=CompanionNewChat.install({api,post,preparePhoto,draftStore:newChatDrafts,getModels:()=>currentStatus?.models||[],getRecentProjects:()=>mainChats().flatMap(chat=>chat.project_keys||[chat.project_key]),isConnected:()=>connected,getVersion:()=>authVersion,onCreated:async(result,draft,submitted)=>{
  if(submitted&&['sent','queued'].includes(result.delivery?.state)){
    const id='initial:'+result.thread_id;
    deliveryReceipts.begin(result.thread_id,id,submitted.message,submitted.photos,result.delivery.state==='queued'?CompanionConversation.queueKey(null):null);
    deliveryReceipts.settle(result.thread_id,id,result.delivery,chatRequestVersion);
  }
  inboxView='recent';el('search').value='';el('project-filter').value='';el('chat-filter').value='active';
  shownCount=recentLimit;
  if(catalogLimit===recentLimit)await refreshAll(true,true);
  else await changeCatalog(recentLimit);
  await selectChat(result.thread_id);
  if(draft){drafts.set(result.thread_id,draft.message);photoDrafts.set(result.thread_id,draft.photos);el('instruction').value=draft.message;updateComposer();}
  if(result.delivery?.state!=='queued'||!result.desktop_opened)showCommandResult(result.delivery?.message||result.message,['queued','sent'].includes(result.delivery?.state));
}});
el('new-chat').addEventListener('click',()=>newChatFlow?.open(newChatProject()));
el('chat-options').addEventListener('click',()=>{if(!selectedData)return;
  el('mobile-model').textContent=[el('model-label').textContent,el('effort-label').textContent].filter(Boolean).join(' · ');
  el('mobile-power').textContent=[el('host-battery').textContent,el('host-lid').textContent].join(' ').trim();
  el('mobile-usage').textContent=el('weekly-value').textContent;
  for(const button of document.querySelectorAll('[data-view]')){
    button.hidden=el('tab-'+button.dataset.view).hidden;
    button.setAttribute('aria-pressed',String(activeView===button.dataset.view));
  }
  for(const button of document.querySelectorAll('[data-control]'))button.disabled=el(button.dataset.control).disabled;
  el('chat-actions-title').textContent=selectedData.title;el('chat-actions-result').textContent='';el('rename-form').hidden=true;el('chat-link-fallback').hidden=true;el('chat-rename').disabled=!selectedData.control?.available;el('chat-new').disabled=!currentStatus?.control?.available;el('chat-actions-dialog').showModal();});
el('chat-actions-close').addEventListener('click',()=>{if(!renamingChat)el('chat-actions-dialog').close();});
el('chat-actions-dialog').addEventListener('cancel',event=>{if(renamingChat)event.preventDefault();});
el('chat-rename').addEventListener('click',()=>{el('rename-title').value=selectedData?.title||'';el('rename-form').hidden=false;el('rename-title').focus();el('rename-title').select();});
el('rename-cancel').addEventListener('click',()=>el('rename-form').hidden=true);
el('chat-new').addEventListener('click',()=>{const project=selectedData?.project_key||'personal';el('chat-actions-dialog').close();newChatFlow?.open(project);});
el('chat-copy-link').addEventListener('click',async()=>{const url=new URL(currentStatus?.public_origin||location.origin);url.searchParams.set('chat',selected);try{await navigator.clipboard.writeText(url.href);el('chat-actions-result').textContent='Chat link copied. Opening it still requires a paired browser.';}catch(_){el('chat-link-fallback').value=url.href;el('chat-link-fallback').hidden=false;el('chat-link-fallback').select();el('chat-actions-result').textContent='Select and copy this chat link.';}});
el('rename-form').addEventListener('submit',async event=>{event.preventDefault();if(renamingChat||!selected)return;const target=selected,title=el('rename-title').value.trim();if(!title)return;renamingChat=true;for(const id of ['rename-save','rename-cancel','rename-title','chat-actions-close'])el(id).disabled=true;el('chat-actions-result').textContent='Saving name…';try{const result=await post('/api/chat/rename',{command_id:crypto.randomUUID(),thread_id:target,title});catalogRevision='';await refreshAll(true);el('rename-form').hidden=true;el('chat-actions-title').textContent=result.title;el('chat-actions-result').textContent=result.message;}catch(error){el('chat-actions-result').textContent=error.message;}finally{renamingChat=false;for(const id of ['rename-save','rename-cancel','rename-title','chat-actions-close'])el(id).disabled=false;}});
el("back").addEventListener("click",backToChats);
const viewer=CompanionViewer.install({api});
window.addEventListener("popstate",()=>{if(viewer.handleBack())return;const id=new URLSearchParams(location.search).get("chat");if(id&&chats.some(chat=>chat.id===id))selectChat(id,false);else showList();});
el("login-form").addEventListener("submit",async event=>{
  event.preventDefault();el("login-submit").disabled=true;el("login-error").textContent="";
  try{await api("/api/auth/login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code:el("pairing-code-input").value,name:el("device-name").value})});el("pairing-code-input").value="";document.body.classList.remove('signed-out');document.body.classList.add('booting');await initialize();}
  catch(error){el("login-error").textContent=error.message;}
  finally{el("login-submit").disabled=false;}
});
el('account-trigger').addEventListener('click',()=>{
  el('reload-result').textContent='';
  el('refresh-help').textContent='Pull down at the top of the list or chat to refresh without losing your draft.'+
    (CompanionShell.standalone()?' Pull down from the header to reload the app.':'');
  el('account-dialog').showModal();
});
el('manual-refresh').addEventListener('click',()=>{if(el('account-dialog').open)el('account-dialog').close();});
el('account-close').addEventListener('click',()=>el('account-dialog').close());
if(window.CompanionHealth)healthFlow=CompanionHealth.install({api,getVersion:()=>authVersion});
el('system-open').addEventListener('click',()=>{el('account-dialog').close();healthFlow?.open();});
el("logout").addEventListener("click",async()=>{try{await api("/api/auth/logout",{method:"POST",headers:{"X-Companion-CSRF":csrf}});lockScreen();}catch(error){showNotice(error.message);}});
async function showDevices(){
  const result=await api("/api/devices");el("devices").replaceChildren();
  if(!result.devices.length){const text=document.createElement("p");text.textContent="No browsers are currently paired.";el("devices").append(text);}
  for(const device of result.devices){
    const row=document.createElement("div");row.className="device-row";
    const label=document.createElement("span");label.textContent=`${device.name} · ${device.expires === 0 ? "Never expires" : `Expires ${shortTime(device.expires*1000)}`}`;
    const revoke=document.createElement("button");revoke.className="quiet-button";revoke.textContent="Revoke";
    revoke.addEventListener("click",async()=>{try{await api("/api/devices/revoke",{method:"POST",headers:{"Content-Type":"application/json","X-Companion-CSRF":csrf},body:JSON.stringify({device_id:device.id})});await showDevices();}catch(error){el("device-error").textContent=error.message;}});
    row.append(label,revoke);el("devices").append(row);
  }
}
el("phone-setup").addEventListener("click",async()=>{el('account-dialog').close();
  el("phone-address").textContent=currentStatus?.public_origin||"Remote address not yet active";
  el("phone-help").textContent=currentStatus?.public_origin?"Pairing grants access to your conversation text and instruction queue. Your Mac must remain awake and connected.":"The authenticated gateway is ready locally. A remote connection still needs to be started.";
  el("pair-create").disabled=!currentStatus?.public_origin;el("private-code-area").hidden=true;el("private-pairing-code").textContent="";el("device-error").textContent="";
  el("phone-dialog").showModal();try{await showDevices();}catch(error){el("device-error").textContent=error.message;}
});
el("pair-create").addEventListener("click",async()=>{
  el("pair-create").disabled=true;
  try{
    const result=await api("/api/pairing",{method:"POST",headers:{"X-Companion-CSRF":csrf}});
    el("private-pairing-code").textContent=result.code;el("private-code-area").hidden=false;
    clearTimeout(pairingTimer);pairingTimer=setTimeout(()=>{el("private-pairing-code").textContent="Code expired";},Math.max(0,result.expires_at-Date.now()));
  }catch(error){el("device-error").textContent=error.message;}
  finally{el("pair-create").disabled=false;}
});
el("phone-close").addEventListener("click",()=>el("phone-dialog").close());
el("phone-dialog").addEventListener("close",()=>{
  clearTimeout(pairingTimer);el("private-pairing-code").textContent="";el("private-code-area").hidden=true;
  api("/api/pairing/cancel",{method:"POST",headers:{"X-Companion-CSRF":csrf}}).catch(()=>{});
});
el("composer").addEventListener("submit",async event=>{
  event.preventDefault();
  const message=el("instruction").value.trim();
  const draftPhotos=(photoDrafts.get(selected)||[]).map(photo=>photo.id);
  const prior=commandAttempts.get(selected);
  if((!prior?.retrying&&!message&&!draftPhotos.length)||sendingChats.has(selected)||photoUploads.get(selected)||!connected||!selectedData?.control.available)return;
  const target=selected,version=authVersion,original=el("instruction").value;
  let attempt=prior;
  if(!attempt||!attempt.retrying&&(attempt.mode!=='auto'||attempt.message!==message||JSON.stringify(attempt.photos)!==JSON.stringify(draftPhotos))){
    attempt={message,mode:'auto',pickup:deliveryMode==='queue_and_open',photos:draftPhotos,id:crypto.randomUUID()};
  }
  const {photos,mode}=attempt;
  commandAttempts.set(target,attempt);
  const checking=Boolean(attempt.retrying);
  const pickup=attempt.pickup??(mode==='queue_and_open');
  deliveryReceipts.begin(target,attempt.id,attempt.message,(photoDrafts.get(target)||[]).filter(photo=>photos.includes(photo.id)),pickup&&!checking?CompanionConversation.queueKey(selectedData):null,pickup?CompanionConversation.pickupAnchor(selectedData):'');
  sendingChats.add(target);
  el("command-result").textContent=checking?'Checking previous send…':pickup?'':deliveryMode==='send'?'Starting the next desktop turn…':'Queueing for the selected desktop chat…';
  try{
    const payload={command_id:attempt.id,thread_id:target,message:attempt.message,mode,photos};
    // Older tabs saved the turn as part of the receipt fingerprint.
    if(checking&&mode==='steer')payload.expected_turn_id=attempt.turn;
    const delivery=api(checking?"/api/command/receipt":"/api/command",{method:"POST",headers:{"Content-Type":"application/json","X-Companion-CSRF":csrf},body:JSON.stringify(payload)});
    // Dispatch before layout work. A local rendering failure cannot change
    // the delivery outcome or turn it into a retry.
    try{renderMessages();jumpLatest();updateComposer();}catch(error){console.error(error);}
    const result=await delivery;
    if(version!==authVersion)return;
    if(checking&&!['sent','steered','queued'].includes(result.state)){
      deliveryReceipts.remove(attempt.id);
      if(result.state==='missing'&&mode!=='auto'){
        commandAttempts.delete(target);
        if(selected===target)showCommandResult('No receipt found. Check your Mac before sending this draft as a new message.');
        return;
      }
      if(result.state==='missing'){attempt.retrying=false;commandAttempts.set(target,attempt);}
      if(result.state==='rejected')commandAttempts.delete(target);
      if(selected===target)showCommandResult(result.message||'Delivery is still unconfirmed. Check again before sending.');
      return;
    }
    if(version!==authVersion)return;
    deliveryReceipts.settle(target,attempt.id,result,chatRequestVersion);
    commandAttempts.delete(target);
    if(result.state==='queued'&&result.desktop_opened!==true&&selected===target)queueUI.reveal();
    photoDrafts.set(target,(photoDrafts.get(target)||[]).filter(photo=>!photos.includes(photo.id)));
    if(message===attempt.message&&drafts.get(target)===original)drafts.delete(target);
    if(selected===target){showCommandResult(result.desktop_opened===true?'Queued on your Mac.':result.message,true);if(message===attempt.message&&el("instruction").value===original)el("instruction").value="";}
  }catch(error){if(version!==authVersion)return;attempt.retrying=true;const rejected=!checking&&(error.result?.state==='rejected'||error.status>=400&&error.status<500&&error.result?.state!=='unknown'&&error.status!==429);if(rejected)commandAttempts.delete(target);else commandAttempts.set(target,attempt);deliveryReceipts.remove(attempt.id);if(version===authVersion&&selected===target)el("command-result").textContent=rejected?`${error.message} Your draft is kept. Refresh and send again when ready.`:`${error.message} Your draft is kept. Check ${mode==='queue'?'the queued follow-ups':'the desktop conversation'} before retrying; an unchanged retry uses the same request ID.`;}
  finally{
    if(version===authVersion){
      sendingChats.delete(target);
      if(selected===target){
        renderMessages();updateComposer();
        if(!document.hidden){
          // A pre-send read cannot confirm this command. Cancel only reads,
          // then schedule one immediate check through the existing poller.
          if(chatRefreshPromise)cancelConversationReads();
          conversationPoll.wake();
        }
      }
    }
  }
});
el('connect-chat').addEventListener('click',()=>{if(el('chat-actions-dialog').open)el('chat-actions-dialog').close();return connectChat();});
async function connectChat(){
  if(connectingChat||!selected)return;
  const target=selected,version=authVersion,selection=selectionVersion;
  const isCurrent=()=>target===selected&&version===authVersion&&selection===selectionVersion&&!document.body.classList.contains('home-open');
  connectingChat=true;updateComposer();
  try{
    // Opening is requested exactly once. Its acknowledgement is not proof that
    // the desktop has finished loading the chat; only fresh reads confirm that.
    // Serialize desktop window opens across rapid selections. Only the currently
    // selected chat may start a request after an earlier open has settled.
    if(desktopOpenRequest)await desktopOpenRequest.catch(()=>{});
    if(!isCurrent())return;
    const opening=api('/api/chat/connect',{method:'POST',headers:{'Content-Type':'application/json','X-Companion-CSRF':csrf},body:JSON.stringify({thread_id:target})});
    desktopOpenRequest=opening;
    let result;
    try{result=await opening;}finally{if(desktopOpenRequest===opening)desktopOpenRequest=null;}
    if(!isCurrent())return;
    showCommandResult(result.message);
    let observed;
    const outcome=await CompanionConversation.waitForConnection({read:async()=>{
      observed=await api('/api/chat/connection?id='+encodeURIComponent(target));
      return true;
    },isCurrent,retryAfter:()=>Math.max(0,readRetryAt-Date.now()),
      isConnected:()=>observed?.connected===true});
    if(!isCurrent())return;
    if(observed?.stage==='listener_refused'){
      followDesktopSelection=false;
      if(selectedData){
        selectedData.control.live={...observed,send_now:false,steer:false,model_selection:false,execution:{status:'unknown'}};
        conversationRevision='';
      }
      const refreshed=await refreshChat(true);
      if(isCurrent())showCommandResult(refreshed?'History synced. Desktop controls are still offline. You can queue a message.':'Sync is incomplete. Your draft is saved.');
      return;
    }
    if(outcome==='connected'){
      followDesktopSelection=true;
      await refreshChat(true);
      if(!isCurrent())return;
      showCommandResult('Synced with Mac.',true);
    }
    else if(outcome==='timeout')showCommandResult('The chat was opened, but its live connection could not be confirmed. Check the chat on your Mac, then try Connect again. Your draft is kept.');
  }catch(error){if(isCurrent())showCommandResult(error.message);}
  finally{if(version===authVersion&&selection===selectionVersion){connectingChat=false;updateComposer();}}
}
function canRestoreDrafts(){
  // Live approval forms stay in memory. Never persist their contents.
  return !approvalUI?.hasDraft()&&[drafts,photoDrafts,newChatDrafts,questionDrafts,commandAttempts,modelAttempts].every(store=>store.savedForReload());
}
if(window.CompanionUpdates)updater=CompanionUpdates.install({loadedBuild,hasDraft:hasUnsentDraft,canRestore:canRestoreDrafts,isBusy:()=>photoStorageBusy||approvalUI?.busy()||sendingChats.size>0||deliveryReceipts.hasPending()||photoUploads.size>0||questionBusy.size>0||queueUI?.isBusy()||modelSaving||renamingChat||archiving||newChatFlow?.isBusy()||connectingChat,isInteracting:()=>Boolean(document.querySelector('dialog[open]'))||document.activeElement?.matches('input,textarea,select'),onBusy:(message='Wait for the current operation to finish before reloading.')=>{
  if(el('account-dialog').open)el('reload-result').textContent=message;
  else if(document.body.classList.contains('home-open')||!selected){
    const notice=el('inbox-message');
    notice.textContent=message;
    setTimeout(()=>{if(notice.textContent===message)notice.textContent='';},7000);
  }else showCommandResult(message,true);
}});
el('app-reload').addEventListener('click',()=>updater?.reload());
window.addEventListener('pagehide',pauseReads);
window.addEventListener('pageshow',event=>{if(event.persisted&&!document.body.classList.contains('signed-out'))wakeReads();});
function wakeReads(){workspacePoll.wake();conversationPoll.wake();}
function pauseReads(){
  workspacePoll.pause();conversationPoll.pause();
  workspaceEpoch++;lastStatusCheck=0;refreshPromise=statusPromise=null;starting=false;
  cancelConversationReads();
  for(const controller of refreshReads)controller.abort();
}
document.addEventListener("visibilitychange",()=>{if(document.hidden)pauseReads();else if(!document.body.classList.contains("signed-out")){scheduleMarkViewed();wakeReads();}});
window.addEventListener('online',wakeReads);
function goOffline(){
  pauseReads();
  if(document.body.classList.contains('signed-out'))return;
  // Invalidate only reads. A pending command must still receive its receipt.
  for(const controller of refreshReads)controller.abort();
  connected=false;chatRequestVersion++;renderApprovals();updateOtherRequests();
  showHistoryConnection(false);
  if(el('host-dialog').open)renderHostStatus();
  el('new-chat').disabled=true;
  const message='Your browser is offline. Updates will resume when you reconnect.';
  if(document.body.classList.contains('booting'))showStartupError(message);
  else if(selected)markChatStale(selected,'Your browser is offline.');
  else {catalogError=message;showWorkspaceState();}
}
window.addEventListener('offline',goOffline);
const pollingEnabled=()=>!document.hidden&&navigator.onLine!==false&&!document.body.classList.contains('signed-out');
const workspacePoll=CompanionConversation.poll({enabled:pollingEnabled,read:()=>document.body.classList.contains('booting')?initialize():refreshAll(false,true),delay:()=>inConversation()?(currentStatus?.renders?.[selected]?5000:15000):inboxView==='working'?2000:5000,retryAfter:()=>Math.max(0,readRetryAt-Date.now())});
function conversationDelay(){
  const live=selectedData?.control?.live;
  const recentPickup=selectedData?.waitingForPickup?.some(item=>Date.now()-item.timestamp<15000)||
    selectedData?.pending_instructions?.some(item=>item.answer&&Date.now()-item.timestamp<30000);
  if(sendingChats.has(selected)||recentPickup||deliveryReceipts.list(selected).some(item=>item.state!=='waiting'||Date.now()-item.timestamp<15000)||CompanionConversation.working(live?.execution,connected))return 750;
  const recorded=selectedData?.last_recorded_turn;
  const newest=messageMap.size?Array.from(messageMap.values()).at(-1)?.timestamp:0;
  const lastUpdate=Math.max(newest||0,selectedData?.updated_at||0,(recorded?.started_at||0)*1000);
  if(recorded?.status==='inProgress'&&Date.now()-lastUpdate<120000)return 1000;
  return live?.transport==='shared'?1000:3000;
}
const conversationPoll=CompanionConversation.poll({
  enabled:()=>pollingEnabled()&&Boolean(selected)&&!document.body.classList.contains('home-open'),
  read:()=>{
    const normal=conversationDelay();
    const busy=normal===750||(normal===1000&&selectedData?.last_recorded_turn?.status==='inProgress');
    return refreshChat(false,busy&&!sendingChats.has(selected)&&!selectedData?.control?.live?.execution?.approval_count);
  },
  delay:()=>{
    const normal=conversationDelay();
    const active=normal===750||selectedData?.last_recorded_turn?.status==='inProgress';
    return CompanionConversation.watchDelay(normal,active&&watchMarker,watchMisses);
  },retryAfter:()=>Math.max(0,readRetryAt-Date.now())});
async function initialize(){
  if(starting)return;
  const epoch=workspaceEpoch;
  if(window.CompanionStartup?.check())return false;
  starting=true;
  el('startup-message').textContent='Checking your connection…';
  try{
    const auth=await api('/api/auth/status',inboxPreview.available()?{}:{headers:{'X-Companion-Inbox':'preview'}});
    if(epoch!==workspaceEpoch)return;
    if(window.CompanionStartup?.check(auth.build))return false;
    window.CompanionStartup?.complete(auth.inbox_page);
    if(!auth.authenticated){lockScreen();return false;}
    if(!auth.csrf||!auth.draft_scope)throw new Error('Session details are missing. Try again.');
    el('startup-message').textContent='Loading your conversations…';
    csrf=auth.csrf;connected=true;
    for(const store of [drafts,photoDrafts,commandAttempts,newChatDrafts,modelAttempts,questionDrafts,recentChats])store.bind(auth.draft_scope);
    // Only restore after the current pairing is verified. Always fetch the
    // live list, even if a previous tab had a matching validator.
    const saved=inboxPreview.restore(auth.draft_scope);
    const opening=saved.length?saved:inboxPreview.opening(auth.opening_rows);
    const params=new URLSearchParams(location.search),requested=params.get('chat');
    if(initialSelectionPending&&opening.length){
      chats=opening;catalogRevision='';
      document.body.classList.remove('booting','signed-out');document.body.classList.add('ready');
      renderChats();
      if(!requested||!/^[A-Za-z0-9_-]{1,100}$/.test(requested)){
        initialSelectionPending=false;
        document.body.classList.add('home-open');el('home-screen').hidden=false;
      }
    }
    const video=params.get('media');
    if(video&&/^[a-z0-9][a-z0-9-]{0,79}$/.test(video)){
      params.delete('media');
      try{history.replaceState(history.state,'',location.pathname+(params.toString()?'?'+params:''));}catch(_){}
      viewer.openVideo(video);
    }
    if(initialSelectionPending&&requested&&/^[A-Za-z0-9_-]{1,100}$/.test(requested)){
      initialSelectionPending=false;
      document.body.classList.remove('booting');document.body.classList.add('ready');
      void selectChat(requested,false);
    }
    return await refreshAll(false,true);
  }catch(error){if(epoch===workspaceEpoch)showStartupError(error.message);return false;}
  finally{if(epoch===workspaceEpoch)starting=false;}
}
el('startup-retry').addEventListener('click',initialize);
if(window.CompanionStartup?.started()!==false)initialize();
