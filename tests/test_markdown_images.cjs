const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
 constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[];this.handlers={};}
 append(...items){this.children.push(...items);}
 setAttribute(name,value){this[name]=value;}
 addEventListener(name,fn){this.handlers[name]=fn;}
}
function fixture(source,assets=[]){
 const document={createElement:tag=>new Element(tag),createTextNode:text=>new Element('#text',text)};
 const context={window:{location:{origin:'https://phone.example'}},document,URL,setTimeout};
 vm.runInNewContext(fs.readFileSync(__dirname+'/../web/markdown.js','utf8'),context);
 const root=new Element('div');context.window.ChatMarkdown.render(root,source,0,assets);return root;
}
const walk=n=>[n,...n.children.flatMap(walk)],images=n=>walk(n).filter(x=>x.tag==='img');
const hash='a'.repeat(64),path='/api/media/review-image-a/poster?v='+hash;
test('a shared private poster renders as a responsive image and an authenticated same-origin link',()=>{
 for(const target of [path,'https://phone.example'+path]){
  const tree=fixture('**Thumbnail A**\n\n![Ocean cable]('+target+')');const [image]=images(tree);
  assert.equal(images(tree).length,1);assert.equal(image.src,path);assert.equal(image.alt,'Ocean cable');
  assert.equal(image.loading,'lazy');assert.equal(image.referrerPolicy,'no-referrer');
  assert.equal(walk(tree).find(x=>x.tag==='a').href,path);assert.equal(image.className,'chat-image');
 }
});
test('submitted Companion photos can be embedded without exposing a filesystem path',()=>{
 const path='/api/photos/'+'b'.repeat(32);assert.equal(images(fixture('![Photo]('+path+')'))[0].src,path);
});
test('untrusted images never cause remote, local, executable, traversal or arbitrary API requests',()=>{
 const targets=['https://other.example'+path,'//other.example'+path,'file:///Users/me/private.jpg',
 '/Users/me/private.jpg','data:image/svg+xml;base64,PHN2Zz4=','javascript:alert(1)',
 '/api/chats','/api/media/review-image-a/video','/api/media/review-image-a/captions',
 '/api/media/review-image-a/poster?token=secret',path+'#fragment',
 '/api/media/review-image-a/video/../poster','https://phone.example.evil'+path,
 'https://name:password@phone.example'+path,'/api/media/%72eview-image-a/poster'];
 for(const target of targets)assert.equal(images(fixture('![Private image]('+target+')')).length,0,target);
});
test('code examples stay inert and ordinary links/strong text keep their formatting',()=>{
 for(const source of ['`![Not an image]('+path+')`','```md\n![Not an image]('+path+')\n```','\\![Not an image]('+path+')'])assert.equal(images(fixture(source)).length,0);
 const tree=fixture('**A** [Watch](https://example.com/watch)');assert.equal(walk(tree).filter(x=>x.tag==='strong').length,1);assert.equal(walk(tree).find(x=>x.tag==='a').href,'https://example.com/watch');
});
test('unmatched opening brackets stay literal before a valid link',()=>{
 const prefix='['.repeat(30000);
 const tree=fixture(prefix+'[Open](https://example.org/)');
 const link=walk(tree).find(x=>x.tag==='a');
 assert.equal(link.href,'https://example.org/');
 assert.equal(link.children.map(x=>x.textContent).join(''),'Open');
 assert.equal(tree.children[0].children[0].textContent,prefix);
});
test('project links show inline images and playable media without exposing local URLs',()=>{
 const url='/api/response/thread/project/24_'+hash;
 const photo={name:'cover.jpg',kind:'image',url,aliases:['/test/cover.jpg']};
 assert.equal(images(fixture('![cover](/test/cover.jpg)',[photo]))[0].src,url);
 const cloud=fixture('![cover](/test/cover.jpg)',[{...photo,cloud:true}]);
 assert.equal(images(cloud).length,0);assert.equal(walk(cloud).find(n=>n.tag==='a').href,url);
 for(const kind of ['video','audio'])for(const prefix of ['!','']){
  const tree=fixture(prefix+'[Play](outputs/test)',[{kind,url,name:'clip',aliases:['outputs/test']}]);
  const media=walk(tree).find(n=>n.tag===kind);
  assert.equal(media.controls,true);assert.equal(media.preload,'none');assert.equal(media.src,url);
  assert.ok(walk(tree).some(n=>n.download==='clip'&&n.href===url));
 }
});
test('desktop thread links navigate to the paired mobile chat',()=>{
 const link=walk(fixture('[Chat](codex://threads/chat-a)')).find(n=>n.tag==='a');
 assert.equal(link.href,'https://phone.example/?chat=chat-a');
});
test('inline, linked and cloud images opt into the viewer while documents keep their normal links',()=>{
 const url='/api/response/chat/project/42_'+hash;
 for(const kind of ['image','file','video','audio']){
  for(const prefix of ['', '!']){
   const root=fixture(prefix+'[Open](output)',[{kind,url,name:'sample',aliases:['output'],cloud:true}]);
   const links=walk(root).filter(n=>n.tag==='a');
   assert.equal(links[0]['data-preview'],kind==='file'?undefined:kind);
   if(kind!=='file')assert.equal(links[0]['aria-haspopup'],'dialog');
   assert.ok(!links.find(link=>link.download&&link['data-preview']));
   assert.equal(images(root).length,0);
  }
 }
 for(const target of ['https://example.org/page','/api/media/short/download','/api/response/chat/shared/report']){
  assert.equal(walk(fixture('[Open]('+target+')')).find(n=>n.tag==='a')['data-preview'],undefined);
 }
});

test('review links open in chat on demand and never embed foreign or malformed clips',()=>{
 for(const target of ['/media?item=clip-v2','https://phone.example/media?item=clip-v2']){
  const tree=fixture('[Review]('+target+')'),link=walk(tree).find(n=>n.tag==='a');
  assert.equal(link['data-preview'],'clip');assert.equal(link['data-clip'],'clip-v2');
  assert.equal(walk(tree).find(n=>n.tag==='video'),undefined);
 }
 for(const target of ['https://other.example/media?item=clip-v2','https://phone.example/media?item=clip-v2&x=1',
   'https://name:pw@phone.example/media?item=clip-v2','/media?item=../file','/media?item=CAPS','/media?item=a%2Fb','/media?item=a#q']){
  assert.equal(walk(fixture('[Watch]('+target+')')).find(n=>n['data-preview']==='clip'),undefined);
 }
 const direct='/api/media/clip-v2/video?v='+hash;
 assert.equal(walk(fixture('[Watch]('+direct+')')).find(n=>n.tag==='a')['data-preview'],'video');
});
