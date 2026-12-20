const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(__dirname+'/../web/attachments.js','utf8');
const id='pilot-review-v2',base='/api/media/'+id+'/',version='?v='+'a'.repeat(64);
const info={id,title:'One video',mime:'video/mp4',video_url:base+'video'+version,
 poster_url:base+'poster'+version,captions_url:base+'captions'+version};
const next=()=>new Promise(resolve=>setImmediate(resolve));
function viewer(){
 const listeners={},nodes={},calls=[];
 function node(tag){
  return {tag,children:[],handlers:{},hidden:false,setAttribute(k,v){this[k]=v;},removeAttribute(k){delete this[k];},
   append(x){this.children.push(x);},replaceChildren(){this.children=[];},addEventListener(k,v){this.handlers[k]=v;},
   showModal(){this.open=true;},close(){this.open=false;},load(){},pause(){}};
 }
 const get=k=>nodes[k]??=node(k);
 const location=new URL('https://phone.example/?chat=abc');
 const root={URL,location,history:{state:{},pushState(v){this.state=v;},back(){}},
  window:{addEventListener(){}},document:{getElementById:get,addEventListener(k,v){listeners[k]=v;},createElement:node,querySelectorAll:()=>[]},
  setTimeout(){return 1;},clearTimeout(){}};
 vm.runInNewContext(source,root);
 const ui=root.window.CompanionViewer;
 const view=ui.install({api:path=>new Promise((resolve,reject)=>calls.push({path,resolve,reject}))});
 return {get,view,calls,ui,listeners};
}
test('the library is gone and initialising the viewer makes no requests',()=>{
 const html=fs.readFileSync(__dirname+'/../web/index.html','utf8');
 assert.doesNotMatch(html,/media-library-open|href="\/media"|Media review|media\.js/);
 assert.deepEqual(viewer().calls,[]);
});
test('a single clip needs an exact same-origin versioned resource for its own ID',()=>{
 const {ui,view,calls}=viewer();
 assert.equal(ui.clip(id,info).url,info.video_url);
 for(const bad of ['../other','A','',null,undefined,'a'.repeat(81)])view.openVideo(bad);
 assert.equal(calls.length,0);
 for(const url of ['/api/chats','https://other.example'+info.video_url,'//other.test/x','/api/media/other/video'+version,info.video_url+'#x',info.video_url+'&extra=1',base+'video'])
  assert.equal(ui.clip(id,{...info,video_url:url}),null);
 assert.equal(ui.clip(id,{...info,id:'other'}),null);
 assert.equal(ui.clip(id,{...info,captions_url:'https://other.example/subs'}).captions,null);
});
test('old links request just the chosen clip with captions, download, retry and close',async()=>{
 const {get,view,calls}=viewer();
 view.openVideo(id);
 assert.equal(get('viewer').open,true);assert.equal(get('viewer-save').hidden,true);
 assert.deepEqual(calls.map(c=>c.path),[base+'info']);
 calls[0].reject(new Error('Offline'));await next();
 assert.equal(get('viewer-retry').hidden,false);assert.equal(get('viewer-status').textContent,'Offline');
 get('viewer-retry').onclick();calls[1].resolve(info);await next();
 const [v]=get('viewer-stage').children;
 assert.equal(v.src,info.video_url);assert.equal(v.playsInline,true);assert.equal(v.controls,true);assert.equal(v.autoplay,undefined);
 assert.equal(v.children[0].src,info.captions_url);assert.equal(get('viewer-captions').href,info.captions_url);
 assert.equal(get('viewer-save').href,base+'download'+version);assert.equal(get('viewer-name').textContent,info.title);
 get('viewer-close').onclick();assert.equal(get('viewer').open,false);assert.equal(get('viewer-stage').children.length,0);
 assert.equal(get('viewer-captions').href,undefined);assert.equal(get('viewer-save').href,undefined);
});
test('closing or revoking before a clip loads prevents late playback',async()=>{
 for(const end of ['close','reset','back']){
  const {view,calls,get}=viewer();view.openVideo(id);
  if(end==='reset')view.reset();
  else if(end==='close')get('viewer-close').onclick();
  else {get('viewer').open=true;get('viewer').handlers.cancel({preventDefault(){}});}
  calls[0].resolve(info);await next();
  assert.equal(get('viewer').open,false);assert.equal(get('viewer-stage').children.length,0);
  assert.equal(get('viewer-save').href,undefined);
 }
});
