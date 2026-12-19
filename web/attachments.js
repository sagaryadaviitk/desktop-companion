"use strict";
// Clipboard images use exactly the same private upload path as selected files.
window.CompanionAttachments={
  files(data){
    const items=Array.from(data?.items||[]).filter(item=>item.kind==='file'&&item.type.startsWith('image/'));
    const files=items.map(item=>item.getAsFile()).filter(Boolean);
    return files.length?files:Array.from(data?.files||[]).filter(file=>file.type.startsWith('image/'));
  },
  install({addFiles,canAdd,onError,getContext,ids={}}){
    const el=id=>document.getElementById(ids[id]||id),menu=el('photo-menu'),trigger=el('add-photo');
    function close(){menu.hidden=true;trigger.setAttribute('aria-expanded','false');}
    async function upload(files){const input=el('instruction'),context=getContext();try{await addFiles(files);if(context===getContext())window.CompanionShell?.repaintCaret(input);}catch(_){onError('This photo could not be added. Try again from the message box.');}}
    trigger.addEventListener('click',()=>{menu.hidden=!menu.hidden;trigger.setAttribute('aria-expanded',String(!menu.hidden));});
    let pickerContext;
    const picker=el('photo-input');
    el('choose-photo').addEventListener('click',()=>{
      close();
      if(!canAdd())return;
      pickerContext=getContext();
      picker.click();
    });
    picker.addEventListener('change',()=>{
      const files=Array.from(picker.files),context=pickerContext;
      picker.value='';pickerContext=undefined;
      if(!files.length)return;
      if(context!==getContext()){onError('The selected chat changed. Choose photos again in the intended chat.');return;}
      if(!canAdd()){onError('Photo not added. Check the connection and try again.');return;}
      return upload(files);
    });
    el('instruction').addEventListener('paste',event=>{
      const files=window.CompanionAttachments.files(event.clipboardData);if(!files.length)return;
      // Mixed text + image paste keeps the browser's text insertion and undo.
      if(!event.clipboardData.getData('text/plain'))event.preventDefault();
      if(canAdd()){close();return upload(files);}else onError('Reconnect to this chat before adding a photo.');
    });
    el('paste-photo').addEventListener('click',async()=>{
      close();if(!canAdd())return;const context=getContext();
      if(!navigator.clipboard?.read){onError('Use Paste in the message box, or choose a photo from your library. This browser does not offer clipboard reading.');return;}
      try{
        const entries=await navigator.clipboard.read(),files=[];
        for(const item of entries){const type=item.types.find(type=>type.startsWith('image/'));if(type)files.push(new File([await item.getType(type)],'Pasted photo',{type}));}
        if(context!==getContext()){onError('The selected chat changed. Paste again in the intended chat.');return;}
        if(files.length)await upload(files);else onError('No photo was found in the clipboard. Copy the photo itself, then paste again.');
      }catch(_){onError('Photo paste was not allowed. Use Paste in the message box or choose a photo from your library.');}
    });
    document.addEventListener('pointerdown',event=>{if(!menu.contains(event.target)&&!trigger.contains(event.target))close();});
    document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!menu.hidden){close();trigger.focus();}});
  }
};

// Keep private previews inside the paired app, including preview links added
// by later chat refreshes. Only retain URLs for the lifetime of the dialog.
window.CompanionViewer=(()=>{
  function thumbnail(img){
    const button=document.createElement('button');
    button.type='button';
    button.className='preview-thumbnail';
    button.dataset.preview='image';
    button.setAttribute('aria-haspopup','dialog');
    button.setAttribute('aria-label','Preview '+(img.alt||'photo'));
    button.append(img);
    return button;
  }

  function entry(trigger){
    const img=trigger.querySelector('img');
    const url=trigger.href||img?.src, kind=trigger.dataset.preview;
    if(!url||!['image','remote','video','audio'].includes(kind))return null;
    const parsed=new URL(url,location.href);
    if(kind==='remote'){
      // Only an external image the reader explicitly loaded can be enlarged.
      if(!img?.naturalWidth||img.src!==url||parsed.protocol!=='https:')return null;
    }else if(parsed.origin!==location.origin||!/^\/api\/(photos|media|response)\//.test(parsed.pathname))return null;
    const filename=trigger.dataset.filename||'';
    const name=filename||img?.alt||trigger.textContent.trim()||'Photo';
    return {kind,url,name,filename};
  }

  function gallery(trigger){
    const current=entry(trigger);
    if(!current)return [];
    if(current.kind!=='image')return [current];
    const group=trigger.closest('.photo-drafts,.queued-photos,#photo-storage-drafts,#messages,#response-assets');
    const items=new Map();
    for(const link of group?.querySelectorAll('[data-preview="image"]')||[]){
      if(link.hidden)continue;
      const item=entry(link);
      if(item&&!items.has(item.url))items.set(item.url,item);
    }
    items.set(current.url,current);
    return [...items.values()];
  }

  // Old review URLs may name a single clip. Never list or preload other clips.
  function clip(id,info){
    if(!/^[a-z0-9][a-z0-9-]{0,79}$/.test(id)||info?.id!==id)return null;
    const asset=role=>{
      const url=info[role+'_url'],prefix='/api/media/'+id+'/'+role+'?v=';
      return typeof url==='string'&&url.startsWith(prefix)&&/^[a-f0-9]{64}$/.test(url.slice(prefix.length))?url:null;
    };
    const url=asset('video');
    if(!url||!['video/mp4','video/webm'].includes(info.mime))return null;
    return {kind:'video',url,download:url.replace('/video?','/download?'),poster:asset('poster'),
      captions:asset('captions'),name:typeof info.title==='string'&&info.title||'Video',
      filename:id+(info.mime==='video/webm'?'.webm':'.mp4')};
  }

  function install({api}={}){
    const get=id=>document.getElementById('viewer-'+id);
    const dialog=document.getElementById('viewer'),stage=get('stage'),save=get('save');
    let items=[],index=0,source=null,media=null,scale=1,origin='',pushed=false;
    let loadingTimer,gesture=null,request=0;
    const captions=get('captions');
    const levels=[1,1.5,2,3,4,6,8];

    function layout(next=scale,x=stage.clientWidth/2,y=stage.clientHeight/2){
      if(!media?.naturalWidth||!stage.clientWidth||!stage.clientHeight)return;
      const relativeX=(stage.scrollLeft+x-media.offsetLeft)/Math.max(1,media.clientWidth);
      const relativeY=(stage.scrollTop+y-media.offsetTop)/Math.max(1,media.clientHeight);
      scale=Math.max(1,Math.min(8,next));
      const fit=Math.min(stage.clientWidth/media.naturalWidth,stage.clientHeight/media.naturalHeight,1);
      media.style.width=Math.round(media.naturalWidth*fit*scale)+'px';
      media.style.height=Math.round(media.naturalHeight*fit*scale)+'px';
      stage.scrollLeft=scale===1?0:relativeX*media.clientWidth+media.offsetLeft-x;
      stage.scrollTop=scale===1?0:relativeY*media.clientHeight+media.offsetTop-y;
      get('out').disabled=scale<=1;
      get('in').disabled=scale>=8;
      get('fit').textContent=scale===1?'Fit':Number(scale.toFixed(1))+'×';
    }

    function release(){
      clearTimeout(loadingTimer);
      request++;
      captions.hidden=true;
      captions.removeAttribute('href');
      gesture=null;
      if(media){
        if(media.pause)media.pause();
        media.removeAttribute('src');
        if(media.load)media.load();
        media=null;
      }
      stage.replaceChildren();
      save.removeAttribute('href');
    }

    async function show(position){
      if(position<0||position>=items.length)return;
      release();
      index=position;
      let item=items[index];
      const image=item.kind==='image'||item.kind==='remote';
      get('name').textContent=item.name;
      get('index').textContent=items.length>1?(index+1)+' of '+items.length:'';
      get('nav').hidden=items.length<2;
      get('prev').disabled=index===0;
      get('next').disabled=index===items.length-1;
      get('zoom').hidden=true;
      get('retry').hidden=true;
      get('status').textContent='Loading…';
      get('feedback').hidden=false;
      save.hidden=true;
      if(item.clip){
        const version=request;
        try{
          const info=await api('/api/media/'+item.clip+'/info');
          if(version!==request)return;
          item=clip(item.clip,info);
          if(!item)throw new Error('This video is unavailable.');
          get('name').textContent=item.name;
        }catch(error){
          if(version===request){
            get('status').textContent=error.message||'Could not load this video.';
            get('retry').hidden=false;
          }
          return;
        }
      }
      save.hidden=item.kind==='remote';
      if(!save.hidden){save.href=item.download||item.url;save.download=item.filename;}
      scale=1;
      const node=document.createElement(image?'img':item.kind);
      media=node;
      if(image){
        node.alt=item.name;
        node.draggable=false;
        if(item.kind==='remote')node.crossOrigin='anonymous';
      }else{
        node.controls=true;
        node.playsInline=true;
        node.preload='metadata';
        node.setAttribute('aria-label',item.name);
        if(item.poster)node.poster=item.poster;
        if(item.captions){
          const track=document.createElement('track');
          track.kind='captions';track.label='English';track.srclang='en';track.src=item.captions;track.default=true;
          node.append(track);
          captions.href=item.captions;captions.download=items[index].clip+'.vtt';captions.hidden=false;
        }
      }
      node.referrerPolicy='no-referrer';
      const ready=()=>{
        if(media!==node)return;
        clearTimeout(loadingTimer);
        get('feedback').hidden=true;
        get('zoom').hidden=!image;
        if(image)layout(1);
      };
      node.addEventListener(image?'load':'loadedmetadata',ready);
      node.addEventListener('error',()=>{
        if(media!==node)return;
        clearTimeout(loadingTimer);
        node.hidden=true;
        get('zoom').hidden=true;
        get('status').textContent='Preview unavailable. Check your connection or reopen the chat if the file changed.';
        get('retry').hidden=false;
        get('feedback').hidden=false;
      });
      loadingTimer=setTimeout(()=>{
        get('status').textContent='Still loading. Cloud files can take longer.';
        get('retry').hidden=false;
      },10000);
      stage.append(node);
      node.src=item.url;
    }

    function dismiss(traverse=true){
      if(!dialog.open)return;
      const goBack=traverse&&pushed&&history.state?.companionPreview;
      pushed=false;
      release();
      dialog.close();
      if(source?.isConnected)source.focus({preventScroll:true});
      items=[];source=null;
      get('name').textContent=get('index').textContent=save.download='';
      if(goBack){
        try{history.back();}catch(_){origin='';}
      }else origin='';
    }
    function handleBack(){
      // Never reselect a chat, clear a draft or jump to the latest message
      // just because the reader dismissed a preview with browser Back.
      const same=origin===location.href;
      if(same&&dialog.open&&history.state?.companionPreview)return true;
      if(dialog.open)dismiss(false);
      origin='';
      return same;
    }
    function open(group,position,trigger){
      for(const player of document.querySelectorAll('#messages audio,#messages video')){
        if(!player.paused)player.pause();
      }
      source=trigger;
      items=group;
      dialog.showModal();
      show(position);
      origin=location.href;
      try{
        if(!history.state?.companionPreview)history.pushState({...history.state,companionPreview:true},'');
        pushed=true;
      }catch(_){pushed=false;origin='';}
    }
    function openVideo(id,trigger=null){
      if(!dialog.open&&typeof id==='string'&&/^[a-z0-9][a-z0-9-]{0,79}$/.test(id)){
        open([{kind:'video',name:'Video',clip:id}],0,trigger);
      }
    }
    document.addEventListener('click',event=>{
      if(event.defaultPrevented||event.button>0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey||dialog.open)return;
      const trigger=event.target.closest('[data-preview]');
      if(!trigger||!dialog.showModal)return;
      if(trigger.dataset.preview==='clip'&&/^[a-z0-9][a-z0-9-]{0,79}$/.test(trigger.dataset.clip||'')){
        event.preventDefault();openVideo(trigger.dataset.clip,trigger);return;
      }
      const group=gallery(trigger);
      if(!group.length)return;
      event.preventDefault();
      open(group,group.findIndex(item=>item.url===entry(trigger).url),trigger);
    });
    get('close').onclick=()=>dismiss();
    dialog.addEventListener('cancel',event=>{event.preventDefault();dismiss();});
    dialog.addEventListener('click',event=>{
      if(event.target===stage&&scale===1)dismiss();
      if(event.target===dialog){
        const rect=dialog.getBoundingClientRect();
        if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)dismiss();
      }
    });
    get('prev').onclick=()=>show(index-1);
    get('next').onclick=()=>show(index+1);
    get('retry').onclick=()=>show(index);
    get('in').onclick=()=>layout(levels.find(n=>n>scale)??8);
    get('out').onclick=()=>layout(levels.filter(n=>n<scale).pop()??1);
    get('fit').onclick=()=>layout(1);
    dialog.addEventListener('keydown',event=>{
      if(event.metaKey||event.ctrlKey||event.altKey||!media?.naturalWidth)return;
      if(event.key==='+'||event.key==='=')get('in').click();
      else if(event.key==='-')get('out').click();
      else if(event.key==='0')layout(1);
      else if(event.key==='ArrowRight'&&scale===1)show(index+1);
      else if(event.key==='ArrowLeft'&&scale===1)show(index-1);
      else return;
      event.preventDefault();
    });
    stage.addEventListener('dblclick',event=>{
      if(event.target!==media||!media.naturalWidth)return;
      const rect=stage.getBoundingClientRect();
      layout(scale===1?2:1,event.clientX-rect.left,event.clientY-rect.top);
    });
    // Zoom only the picture so the close control stays reachable on iOS.
    function distance(a,b){return Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY);}
    stage.addEventListener('touchstart',event=>{
      if(event.touches.length!==2||!media?.naturalWidth)return;
      event.preventDefault();
      const [a,b]=event.touches,rect=stage.getBoundingClientRect();
      gesture={distance:Math.max(1,distance(a,b)),scale,x:(a.clientX+b.clientX)/2-rect.left,y:(a.clientY+b.clientY)/2-rect.top};
    },{passive:false});
    stage.addEventListener('touchmove',event=>{
      if(!gesture||event.touches.length!==2)return;
      event.preventDefault();
      layout(gesture.scale*distance(...event.touches)/gesture.distance,gesture.x,gesture.y);
    },{passive:false});
    for(const type of ['touchend','touchcancel'])stage.addEventListener(type,()=>{gesture=null;});
    if(window.ResizeObserver)new ResizeObserver(()=>layout()).observe(stage);
    else window.addEventListener('resize',()=>layout());
    return {handleBack,openVideo,reset:()=>dismiss(false)};
  }
  return {install,thumbnail,gallery,clip};
})();
