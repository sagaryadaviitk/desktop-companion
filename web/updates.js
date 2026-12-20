"use strict";
// One build witness for every chat and a reload guard for mixed/stale responses.
window.CompanionUpdates={install({loadedBuild,hasDraft,isBusy,isInteracting,onBusy,canRestore,reload=()=>location.reload()}){
 const banner=document.getElementById('update-banner');let lastAutomatic='';
 try{lastAutomatic=sessionStorage.getItem('companion-last-update')||'';}catch(_){}
 function requestReload(){
  if(isBusy()){onBusy();return false;}
  if(!canRestore()){
   onBusy('Reload paused to protect unsaved work. Finish the draft and try again.');
   return false;
  }
  reload();return true;
 }
 document.getElementById('update-reload').addEventListener('click',requestReload);
 return {reload:requestReload,check(build){
  const available=typeof build==='string'&&/^[a-f0-9]{16}$/.test(build)&&build!==loadedBuild;
  banner.hidden=!available;
  if(available&&!isBusy()&&!hasDraft()&&!isInteracting()&&canRestore()&&lastAutomatic!==build){
   lastAutomatic=build;try{sessionStorage.setItem('companion-last-update',build);}catch(_){}
   reload();return true;
  }
  return false;
 }};
}};
