"use strict";
// Transient delivery receipts, independent reads, and deliberate scroll following.
// Command delivery is handled by the composer.
const turnOutcomes={completed:'completed',interrupted:'paused',failed:'failed'};
const inboxClock=new Intl.DateTimeFormat([],{hour:'numeric',minute:'2-digit'});
const inboxDay=new Intl.DateTimeFormat([],{month:'short',day:'numeric'});
const inboxYear=new Intl.DateTimeFormat([],{month:'short',day:'numeric',year:'numeric'});
const shortDate={month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'};
const minuteFormat=new Intl.DateTimeFormat([],shortDate);
const secondFormat=new Intl.DateTimeFormat([],{...shortDate,second:'2-digit'});
const projectPalette=['blue','mint','violet','sand','rose','aqua'];
window.CompanionConversation={
 // A single, display-only first page. Never persist unread receipts, live
 // controls, question IDs, files or the session credential with it.
 inboxPreview(clock=Date.now){
   const key='companion.inbox.v1';
   let scope;
   function clear(){try{sessionStorage.removeItem(key);}catch(_){}}
   function row({id,title,workspace,project_key,preview,preview_role,preview_more,last_activity_at,pinned}){
     if(typeof id!=='string'||!/^[-a-zA-Z0-9_]{1,100}$/.test(id)||typeof title!=='string')throw Error('Invalid chat');
     return {id,title,workspace,project_key,preview,preview_role,preview_more,last_activity_at,pinned,previewOnly:true};
   }
   return {
     clear(){scope=null;clear();},
     available(){try{return Boolean(sessionStorage.getItem(key));}catch(_){return false;}},
     opening(rows){
       try{return Array.isArray(rows)?rows.slice(0,10).map(row):[];}catch(_){return [];}
     },
     restore(session){
       scope=session;
       try{
         const saved=JSON.parse(sessionStorage.getItem(key));
         if(!saved)return [];
         const age=clock()-saved.at;
         if(!scope||saved.scope!==scope||!(age>=0&&age<300000)||!Array.isArray(saved.rows)||saved.rows.length>40){
           clear();return [];
         }
         return saved.rows.map(row);
       }catch(_){clear();return [];}
     },
     save(chats){
       if(!scope)return;
       try{
         const rows=chats.slice(0,40).map(row);
         if(!rows.length){clear();return;}
         const encode=()=>JSON.stringify({scope,at:clock(),rows});
         let value=encode();
         if(value.length>48000){
           for(const item of rows)delete item.preview_more;
           value=encode();
         }
         if(value.length<=48000)sessionStorage.setItem(key,value);
         else clear();
       }catch(_){clear();}
     }
   };
 },
 // Read-only previews stay in this tab. Never carry actions or delivery state across selections.
 recentChats(clock=Date.now){
   const pages=new Map();
   let scope;
   return {
     bind(value){if(scope!==value){pages.clear();scope=value;}},
     clear(){pages.clear();scope=null;},
     remember(id,data){
       pages.delete(id);
       if(!scope||!data.messages?.length)return;
       const messages=data.messages.slice(-24).map(({id,role,phase,text,timestamp,timestamp_precision,photos,ordinal})=>
         ({id,role,phase,text,timestamp,timestamp_precision,photos,ordinal}));
       const page=JSON.stringify({messages,responses:data.responses||[]});
       if(page.length>192*1024)return;
       pages.set(id,{page,time:clock()});
       if(pages.size>6)pages.delete(pages.keys().next().value);
     },
     get(id){
       const entry=pages.get(id);
       if(!entry)return;
       pages.delete(id);
       if(clock()-entry.time>=300000)return;
       pages.set(id,entry);
       return JSON.parse(entry.page);
     }
   };
 },
 projectTone(id){
  if(!id||id==='personal')return 'personal';
  let hash=0;
  for(const char of id)hash=(Math.imul(hash,31)+char.codePointAt(0))>>>0;
  return projectPalette[hash%projectPalette.length];
 },
 // Allocate saved projects first so a newly loaded folder never displaces one.
 projectTones(projects){
  const tones=new Map(),used=new Set();
  const ids=projects.filter(p=>p.kind==='project').map(p=>p.id).sort();
  for(const id of ids){
   if(used.size===projectPalette.length)used.clear();
   const preferred=this.projectTone(id);
   const tone=used.has(preferred)?projectPalette.find(color=>!used.has(color)):preferred;
   tones.set(id,tone);used.add(tone);
  }
  return tones;
 },
 // Include loaded attachments without downloading them or indexing arbitrary message links.
 chatFiles(cards,messages,thread){
  const files=[...(cards||[])],seen=new Set(files.map(card=>card.url));
  const prefix='/api/response/'+thread+'/';
  function add(url,name,message){
   if(seen.has(url))return;
   seen.add(url);
   const when=Number.isFinite(message.timestamp)&&Math.abs(message.timestamp)<=8640000000000000?inboxDay.format(message.timestamp)+' · '+inboxClock.format(message.timestamp):'';
   files.push({kind:'image',name:when?name+' · '+when:name,url,inline:true});
  }
  for(const message of messages){
   const path=prefix+'generated/'+message.id;
   if(message.role==='assistant'&&/^[\w-]+$/.test(message.id)&&message.text==='![Generated image]('+path+')')add(path,'Generated image',message);
   for(const photo of message.photos||[]){
    const url=photo.url||'';
    if(/^\/api\/photos\/[a-f0-9]{32}$/.test(url)||
       (url.startsWith(prefix+'input/'+message.id+'/')&&/^\/api\/response\/[\w-]+\/input\/[\w-]+\/\d{1,3}$/.test(url))){
     add(url,photo.name||'Attached photo',message);
    }
   }
  }
  return files;
 },
 // Only fold a run when its final answer is present in the loaded window.
 // Keep standalone messages, files, questions and ongoing work in the timeline.
 progressGroups(messages){
  const groups=new Map();
  let run=[];
  for(const message of messages){
   const text=message.text||'';
   if(message.role==='assistant'&&message.phase==='commentary'&&!message.question_total&&
      !message.photos?.length&&!/[?？]|\]\(|https?:|:codex-|```|\/api\//i.test(text)){
    run.push(message);
    continue;
   }
   if(run.length&&message.role==='assistant'&&message.phase==='final_answer'&&text.trim()){
    const group={key:String(message.id),count:run.length};
    for(const item of run)groups.set(item.id,group);
   }
   run=[];
  }
  return groups;
 },
 answerReceipt(message){
  const answers=message.answered_questions;
  if(!answers?.length)return '';
  if(answers.length===message.question_total)return answers.length===1?'✓ Reply received on Mac':`✓ ${answers.length} replies received on Mac`;
  return `✓ Mac received ${answers.length===1?'reply':'replies'} for ${answers.length===1?'question':'questions'} ${answers.join(', ')}`;
 },
 // Use local calendar boundaries, including on days shortened by daylight saving.
 inboxTime(value,today=new Date()){
  if(!Number.isFinite(value)||value<=0)return 'Time unavailable';
  const date=new Date(value);
  if(!Number.isFinite(date.getTime()))return 'Time unavailable';
  if(date.toDateString()===today.toDateString())return inboxClock.format(date);
  return (date.getFullYear()===today.getFullYear()?inboxDay:inboxYear).format(date);
 },
 messageTime(value,precision='second'){
  if(!Number.isFinite(value)||value<=0||precision==='unknown')return 'Time unavailable';
  const date=new Date(value);
  if(!Number.isFinite(date.getTime()))return 'Time unavailable';
  return (precision==='second'?secondFormat:minuteFormat).format(date);
 },
 // Tab-scoped drafts survive a reload. Restore only after the paired session is known.
 draftMap(name){
  let scope=null;
  return new class extends Map {
   bind(identity){
    if(!identity||identity===scope)return;
    super.clear();scope=identity;
    try{
     const saved=JSON.parse(sessionStorage.getItem('companion.draft.'+name)||'null');
     if(saved?.scope===scope&&Array.isArray(saved.rows)){
      for(const [key,value] of saved.rows)super.set(key,name==='attempts'?{...value,retrying:true}:value);
     }else sessionStorage.removeItem('companion.draft.'+name);
    }catch(_){}
   }
   save(){if(scope)try{sessionStorage.setItem('companion.draft.'+name,JSON.stringify({scope,rows:[...this]}));}catch(_){}}
   savedForReload(){
    if(!this.size)return true;
    if(!scope)return false;
    try{
     const key='companion.draft.'+name;
     const snapshot=JSON.stringify({scope,rows:[...this]});
     if(sessionStorage.getItem(key)!==snapshot)sessionStorage.setItem(key,snapshot);
     return sessionStorage.getItem(key)===snapshot;
    }catch(_){return false;}
   }
   set(key,value){super.set(key,value);this.save();return this;}
   delete(key){const result=super.delete(key);this.save();return result;}
   clear(){super.clear();scope=null;try{sessionStorage.removeItem('companion.draft.'+name);}catch(_){}}
  };
 },
 replaceWindow(map,data,keepOlder){
  const boundary=data.next_before;
  for(const [id,message] of map){
   if(!keepOlder||message.unindexed||boundary==null||message.ordinal>=boundary)map.delete(id);
  }
  const clients=new Map();
  for(const message of map.values())if(message.role==='user'&&message.client_id)clients.set(message.client_id,message.id);
  for(const message of data.messages){
   if(message.role==='user'&&message.client_id){
    const prior=clients.get(message.client_id);if(prior&&prior!==message.id)map.delete(prior);
    clients.set(message.client_id,message.id);
   }
   map.set(message.id,message);
  }
 },
 queueKey(data){
  return JSON.stringify((data?.pending_instructions||[]).map(item=>item.id));
 },
 pickupAnchor(data){
  return data?.messages?.findLast(message=>message.role==='user')?.id||'';
 },
 queueView(data,working,pickups=[]){
  const waiting=[],queued=[];
  const recorded=new Set(data.messages.filter(message=>message.role==='user'&&message.client_id).map(message=>message.client_id));
  for(const item of data.pending_instructions||[]){
   if(item.client_id&&recorded.has(item.client_id))continue;
   if(item.answer||item.controls_reason||(working&&!pickups.some(receipt=>receipt.queue_id===item.id)))queued.push(item);
   else waiting.push(item);
  }
  return {waiting,queued};
 },
 receipts(){
  const entries=new Map();
  return {
   begin(thread,id,text,photos=[],priorQueue=null,anchor=''){entries.set(id,{thread,id,text,photos:[...photos],priorQueue,anchor,state:'sending',timestamp:Date.now()});},
   settle(thread,id,result,readSequence=0){const item=entries.get(id);if(!item||item.thread!==thread)return;
    if(['sent','steered'].includes(result.state)&&typeof result.client_id==='string'&&result.client_id){Object.assign(item,{state:'accepted',client_id:result.client_id});}
    else if(item.priorQueue!==null&&result.state==='queued'&&result.queue_item_id){
     Object.assign(item,{state:'waiting',queue_id:result.queue_item_id,readSequence});
    }else entries.delete(id);
   },
   observed(thread,sequence,data,now=Date.now()){
    const anchor=window.CompanionConversation.pickupAnchor(data);
    for(const [id,item] of entries){
     if(item.thread!==thread||!item.queue_id||sequence<=item.readSequence)continue;
     const queued=data.pending_instructions?.find(row=>row.id===item.queue_id);
     if(queued){
      Object.assign(item,{state:'waiting',text:queued.text,photos:queued.photos||[],client_id:queued.client_id,missingSince:null});
      continue;
     }
     // The native queue can drain before the history index publishes the message.
     // A remote deletion looks the same during this window. Never report it as sent.
     item.missingSince??=now;
     const newUser=anchor!==item.anchor;
     const ambiguous=newUser&&(!item.client_id||data.messages.some(m=>m.id===anchor&&!m.client_id));
     if(ambiguous||now-item.missingSince>=15000)entries.delete(id);
     else item.state='syncing';
    }
   },
   withdrawn(thread,queueId){
    for(const [id,item] of entries)if(item.thread===thread&&item.queue_id===queueId)entries.delete(id);
   },
   remove(id){entries.delete(id);},
   list(thread,messages=[]){const recorded=new Set(messages.filter(m=>m.role==='user'&&m.client_id).map(m=>m.client_id));
    for(const [id,item]of entries)if(item.thread===thread&&recorded.has(item.client_id))entries.delete(id);
    return [...entries.values()].filter(item=>item.thread===thread);
   },
   hasPending(){return [...entries.values()].some(item=>item.state==='sending');},
   reset(){entries.clear();}
  };
 },
 status(recorded,live,connected,now=Date.now()){
  const age=now-live?.checked_at;
  if(connected&&age>=-1000&&age<=30000&&['working','idle'].includes(live?.status))return live.status;
  if(recorded?.status==='inProgress')return 'recordedWorking';
  return turnOutcomes[recorded?.status]||'ready';
 },
 // Keep execution and delivery decisions independent of the label shown to the reader.
 renderView(job,turn){
  if(!job||turn?.status!=='inProgress'||!turn.turn_id||job.turn_id!==turn.turn_id||
     !Number.isInteger(job.done)||!Number.isInteger(job.total)||job.done<1||job.total<job.done)return null;
  const percent=Math.floor(job.done*100/job.total);
  const count=job.done.toLocaleString()+' / '+job.total.toLocaleString()+' frames';
  if(job.state==='framesReady')return {kind:'completed',icon:'done',label:'Frames ready',count,detail:'All frames saved'};
  if(job.state==='failed')return {kind:'failed',icon:'error',label:'Render error',count,detail:'Check Blender'};
  if(job.state==='quiet')return {kind:'paused',icon:'clock',label:'No new frames',count,detail:'Last frame '+new Date(job.updated).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'})};
  if(job.state!=='rendering')return null;
  const minutes=Math.round(job.seconds/60);
  const detail=Number.isFinite(job.seconds)&&job.seconds>=0?(job.seconds<60?'Under 1 min left':'~'+minutes+' min left'):'Estimating…';
  return {kind:'working',icon:'working',label:'Rendering '+percent+'%',count,detail};
 },
 chatStatus(state,{recorded,questions=0,requests=0,details=[],waiting=false,queued=false}={}){
  // Catalog counts include live input prompts. Only name an approval when its type is known.
  if(questions||requests){
   if(requests&&(!Array.isArray(details)||details.length!==requests)){
    const label=questions===1?'Question':questions+' questions';
    return {kind:'attention',icon:'question',label:questions?label+' · Needs reply':'Needs reply'};
   }
   if(requests===1&&details[0]?.kind==='notice'){
    return {kind:'attention',icon:'approval',label:questions?'Question · Check Mac':'Check Mac'};
   }
   const inputs=requests?details.filter(item=>item.kind==='input').length:0;
   const approvals=requests-inputs;
   questions+=inputs;
   const labels=[];
   if(questions)labels.push(questions===1?'Question':questions+' questions');
   if(approvals)labels.push(approvals===1?'Approval':approvals+' approvals');
   return {kind:'attention',icon:questions?'question':'approval',label:labels.join(' · ')};
  }
  if(waiting)return {kind:'waiting',icon:'clock',label:'Waiting for Mac'};
  // Idle is a runtime observation. Preserve the last known outcome when available.
  if(state==='idle'&&turnOutcomes[recorded])state=turnOutcomes[recorded];
  if(queued&&state!=='working'&&state!=='recordedWorking')return {kind:'queued',icon:'queue',label:'Queued'};
  switch(state){
   case 'working':return {kind:state,icon:'working',label:'In progress'};
   case 'recordedWorking':return {kind:state,icon:'history',label:'Last seen working'};
   case 'completed':return {kind:state,icon:'done',label:'Completed'};
   case 'paused':return {kind:state,icon:'pause',label:'Interrupted'};
   case 'failed':return {kind:state,icon:'error',label:'Failed'};
   case 'idle':return {kind:state,icon:'idle',label:'Ready'};
   case 'ready':if(!recorded)return {kind:state,icon:'idle',label:'No turn yet'};
  }
  return {kind:'unknown',icon:'question',label:'Status unavailable'};
 },
 working(execution,connected=true,now=Date.now()){
  const age=now-execution?.checked_at;
  return connected&&execution?.status==='working'&&typeof execution.turn_id==='string'&&Boolean(execution.turn_id)&&Number.isFinite(age)&&age>=-1000&&age<=15000;
 },
 // Give the next read a chance to register before a reply arrives.
 // Quiet requests wait in the kernel. Back off if tool writes are noisy.
 watchDelay(normal,marker,misses){
   if(!marker||normal>1000)return normal;
   return Math.min(normal,160*2**misses);
 },
 poll({read,enabled,delay,retryAfter=()=>0,random=Math.random,setTimer=setTimeout,clearTimer=clearTimeout}){
  let stopped=false,paused=false,timer=null,running=false,failures=0,wakePending=false;
  function schedule(ms){clearTimer(timer);if(!stopped&&!paused)timer=setTimer(tick,ms);}
  async function tick(){timer=null;if(stopped||paused||running)return;running=true;
   try{if(enabled()){const result=await read();failures=result===false?Math.min(failures+1,16):0;}}
   catch(_){failures=Math.min(failures+1,16);/* Reads report connection state; mutations never enter this scheduler. */}
   finally{
    running=false;
    const cap=Math.min(30000,1000*2**Math.max(0,failures-1));
    const wait=failures?cap*(.5+random()*.5):delay();
    schedule(Math.max(wakePending?0:wait,retryAfter()));wakePending=false;
   }
  }
  schedule(delay());
  return {wake(){if(stopped)return;paused=false;failures=0;if(running)wakePending=true;else schedule(Math.max(0,retryAfter()));},
          pause(){paused=true;wakePending=false;clearTimer(timer);},
          stop(){stopped=true;clearTimer(timer);}};
 },
 async waitForConnection({read,isConnected,isCurrent,retryAfter=()=>0,now=Date.now,sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms)),random=Math.random,timeout=15000}){
  const deadline=now()+timeout;let attempts=0;
  while(isCurrent()&&now()<deadline){
   let fresh=false;try{fresh=await read()!==false;}catch(_){/* Only observational reads are retried. */}
   if(!isCurrent())return 'cancelled';
   if(fresh&&isConnected())return 'connected';
   const remaining=deadline-now();if(remaining<=0)break;
   const cap=Math.min(2000,500*2**Math.min(attempts++,3));
   await sleep(Math.min(remaining,Math.max(retryAfter(),cap*(.5+.5*random()))));
  }
  return isCurrent()?'timeout':'cancelled';
 },
 // A short reader can sit between a keyboard, photo tray and pending actions.
 // A floating action must fit inside it without covering those controls.
 showJump(panel){
  return panel.clientHeight>=64&&panel.scrollHeight-panel.scrollTop-panel.clientHeight>=140;
 },
 scroller(panel,{changed=()=>{},frame=requestAnimationFrame,Resize=window.ResizeObserver,Mutation=window.MutationObserver}={}){
  let following=true,scheduled=false,adjusting=false;
  function visible(){return panel.clientHeight>0;}
  function bottom(){following=true;if(!visible())return;adjusting=true;panel.scrollTop=panel.scrollHeight;frame(()=>{adjusting=false;changed();});}
  function schedule(){
   if(scheduled)return;
   scheduled=true;
   frame(()=>{scheduled=false;if(following)bottom();else if(visible())changed();});
  }
  panel.addEventListener('scroll',()=>{if(!visible()||adjusting)return;following=panel.scrollHeight-panel.scrollTop-panel.clientHeight<100;changed();},{passive:true});
  // Touch/wheel intent cancels a scheduled follow before a late image can pull it back.
  panel.addEventListener('wheel',event=>{if(event.deltaY<0)following=false;},{passive:true});
  let touchY=null;panel.addEventListener('touchstart',event=>{touchY=event.touches[0]?.clientY??null;},{passive:true});
  panel.addEventListener('touchmove',event=>{if(touchY!==null&&event.touches[0]?.clientY>touchY+4)following=false;},{passive:true});
  panel.addEventListener('load',schedule,true);
  const resize=Resize?new Resize(schedule):null;
  function observe(){resize?.disconnect();resize?.observe(panel);for(const child of panel.children)resize?.observe(child);schedule();}
  const mutations=Mutation?new Mutation(observe):null;mutations?.observe(panel,{childList:true});observe();
  return {bottom,following:()=>following,open(){following=true;schedule();},pause(){following=false;},changed:schedule};
 }
};
