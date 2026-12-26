"use strict";
// Browser shell behavior shared by installed Home Screen apps and ordinary tabs.
window.CompanionShell=(()=>{
 const display=window.matchMedia('(display-mode: standalone)'),sizes=new WeakMap();
 const standalone=()=>display.matches||navigator.standalone===true;
 function sync(){document.documentElement.dataset.standalone=String(standalone());}
 sync();display.addEventListener('change',sync);
 function haptic(kind='start'){
  if(typeof navigator.vibrate!=='function')return false;
  try{return navigator.vibrate(kind==='complete'?6:10)===true;}catch(_){return false;}
 }
 // iOS can blur the editor before the keyboard moves, or briefly focus a
 // button while switching fields. Keep the full height until it actually returns.
 // WebKit can publish the final visual viewport after the focus/resize event.
 // Re-read during the transition, coalescing scroll and input bursts per frame.
 function viewportScheduler(apply,clock=window){
  let pending=false,timers=[];
  function request(){
   if(pending)return;
   pending=true;
   clock.requestAnimationFrame(()=>{pending=false;apply();});
  }
  function settle(){
   request();
   for(const id of timers)clock.clearTimeout(id);
   timers=[100,320,650].map(delay=>clock.setTimeout(request,delay));
  }
  return {request,settle};
 }
 function viewportBounds(view,layout){
  if(view&&Math.abs(view.scale-1)>=.05)return null; // Keep native pinch zoom.
  const height=Math.min(view?.height||layout,layout||Infinity);
  if(!(height>0))return null;
  const top=Math.max(0,Math.min(view?.offsetTop||0,layout-height));
  return {height,top};
 }
 function keyboardTracker(){
  let baseline=0,width=0,open=false;
  return {
   reset(){baseline=width=0;open=false;},
   update(visible,layout,currentWidth,editing){
    if(width!==currentWidth){width=currentWidth;baseline=layout;open=false;}
    if(!editing&&!open)baseline=Math.max(layout,visible);
    else baseline=Math.max(baseline,layout,visible);
    open=(editing||open)&&baseline-visible>(open?80:120);
    if(!open&&!editing)baseline=layout;
    return open;
   }
  };
 }
 // Scroll only the dialog's own content and only when the focused control
 // would be clipped. Let readers scroll freely after the keyboard settles.
 function revealEditor(input){
  const dialog=input?.closest('dialog[open]');
  if(!dialog||!input.matches('textarea,input:not([type=radio],[type=checkbox]),select'))return;
  const container=input.closest('.queue-dialog-body')||dialog;
  const action=input.closest('.question-form')?.querySelector('button[type=submit],.primary-button')||
   input.closest('#rename-form')?.querySelector('#rename-save');
  const bounds=container.getBoundingClientRect(),field=input.getBoundingClientRect();
  const actionBottom=action?.getBoundingClientRect().bottom||field.bottom;
  const bottom=actionBottom-field.top<=bounds.height-16?actionBottom:field.bottom;
  if(field.top<bounds.top+6)container.scrollTop+=field.top-bounds.top-6;
  else if(bottom>bounds.bottom-6)container.scrollTop+=bottom-bounds.bottom+6;
 }
 // Bound the editor against the visible viewport, including the keyboard.
 // Leave space for the two headers, attachment tray and bottom controls.
 function draftHeight(height,expanded,phone,photos,prompt=false){
  const preferred=expanded?Math.max(96,Math.min(height*.58,height-220,520)):Math.max(72,Math.min(158,height*.29));
  if(!phone)return preferred;
  const available=height-190-(photos?66:0)-(prompt?44:0);
  return Math.max(44,Math.floor(Math.min(preferred,available)));
 }
 function sizeInput(input,maxHeight=Math.min(160,window.innerHeight*.3),expanded=false,minimum=52){
  const width=input.clientWidth;if(!width)return;
  const signature=JSON.stringify([input.value,width,maxHeight,expanded,minimum]);if(sizes.get(input)===signature)return;
  sizes.set(input,signature);
  if(expanded){input.style.height=maxHeight+'px';return;}
  // Do not collapse a focused, empty textarea on every photo/status update.
  if(!input.value){if(input.style.height!==minimum+'px')input.style.height=minimum+'px';return;}
  // Measure outside the focused editor so typing never temporarily collapses
  // it, scrolls the caret or resizes the transcript twice in one frame.
  const measure=measurementField(input,width);
  const next=Math.min(Math.max(minimum,measure.scrollHeight),maxHeight)+'px';
  if(input.style.height!==next)input.style.height=next;
 }
 let probe;
 function measurementField(input,width){
  if(!input.ownerDocument)return input;
  if(!probe){
   probe=document.createElement('textarea');
   probe.tabIndex=-1;probe.readOnly=true;probe.rows=1;
   probe.setAttribute('aria-hidden','true');
   probe.style.cssText='position:fixed;visibility:hidden;pointer-events:none;top:0;left:0;min-height:0;height:0;max-height:none;overflow:hidden;border:none;box-sizing:border-box;resize:none';
   document.body.append(probe);
  }
  const css=window.getComputedStyle(input);
  for(const key of ['fontFamily','fontSize','fontWeight','lineHeight','letterSpacing','padding','whiteSpace','overflowWrap','wordBreak','tabSize'])probe.style[key]=css[key];
  probe.style.width=width+'px';
  probe.value=input.value;
  const scrollHeight=probe.scrollHeight;
  probe.value='';
  return {scrollHeight};
 }
 function repaintCaret(input){
  requestAnimationFrame(()=>{
   if(document.activeElement!==input||input.disabled||!input.isConnected)return;
   // Re-anchor WebKit's caret after the photo tray changes layout, without a
   // blur/refocus cycle or changing the user's current text selection.
   const {selectionStart:start,selectionEnd:end,selectionDirection:direction}=input;
   if(typeof start==='number'&&typeof end==='number')input.setSelectionRange(start,end,direction||'none');
  });
 }
 function installKeyboard({isMobile}){
  const reply=document.getElementById('instruction'),first=document.getElementById('new-chat-prompt');
  let gesture=null;
  const selecting=input=>window.getSelection?.()?.isCollapsed===false||input.selectionStart!==input.selectionEnd;
  const zoomed=()=>Math.abs((window.visualViewport?.scale||1)-1)>.05;
  const cancel=()=>{gesture=null;};
  document.addEventListener('touchstart',event=>{
   cancel();
   if(!isMobile()||event.touches.length!==1||zoomed()||!document.body.classList.contains('keyboard-open'))return;
   const input=document.activeElement,target=event.target;
   if(!input||!(target instanceof Element))return;
   if(input===reply){
    if(document.querySelector('dialog[open]')||!target.closest('#messages,.composer-area'))return;
   }else if(input!==first||!target.closest('#new-chat-dialog .new-composer'))return;
   if(selecting(input)||target.closest('a,button,input,textarea,select,[contenteditable],.code-block,.table-scroll,.photo-menu'))return;
   const touch=event.touches[0];gesture={input,x:touch.clientX,y:touch.clientY,finger:touch.identifier};
  },{passive:true});
  document.addEventListener('touchmove',event=>{
   if(!gesture)return;
   const {input}=gesture;
   if(event.touches.length!==1||document.activeElement!==input||selecting(input)||zoomed()){cancel();return;}
   const touch=event.touches[0];if(touch.identifier!==gesture.finger){cancel();return;}
   const dy=touch.clientY-gesture.y,dx=Math.abs(touch.clientX-gesture.x);
   if(dy< -12||(dx>18&&dx>Math.abs(dy))){cancel();return;}
   // Only dismiss. Leave native scrolling alone and never reuse this swipe as
   // a refresh gesture; refresh ignores gestures that begin with a keyboard.
   if(dy>=40&&dy>dx*1.5){cancel();input.blur();}
  },{passive:true});
  document.addEventListener('touchend',cancel,{passive:true});
  document.addEventListener('touchcancel',cancel,{passive:true});
 }
 return {standalone,haptic,viewportScheduler,viewportBounds,keyboardTracker,revealEditor,draftHeight,sizeInput,repaintCaret,installKeyboard};
})();
