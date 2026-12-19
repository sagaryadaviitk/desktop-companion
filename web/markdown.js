"use strict";
// Render conversation formatting with DOM nodes. Message HTML is always text.
window.ChatMarkdown = (() => {
  const node = (tag, text, className) => {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    if (className) result.className = className;
    return result;
  };

  function privateImage(target) {
    let url;
    try {url = new URL(target, window.location.origin);} catch (_) {return null;}
    if (url.origin !== window.location.origin || url.hash || url.username || url.password) return null;
    const path = url.pathname + url.search;
    if (target !== path && target !== url.origin + path) return null;
    return /^\/api\/media\/[a-z0-9][a-z0-9-]{0,79}\/poster(?:\?v=[a-f0-9]{64})?$/.test(path) ||
      /^\/api\/response\/[\w-]+\/(?:generated|shared|output|project)\/[\w-]+$/.test(path) ||
      /^\/api\/photos\/[a-f0-9]{32}$/.test(path) ? path : null;
  }

  function portableAsset(target,responses){
    const direct=responses.find(a=>a.url===target||a.aliases?.includes(target));
    if(direct)return direct;
    try{
      const url=new URL(target);
      if(url.protocol==='file:'&&(!url.hostname||url.hostname==='localhost')&&!url.search){
        return responses.find(a=>a.aliases?.includes(decodeURIComponent(url.pathname)));
      }
      if(['127.0.0.1','localhost','[::1]'].includes(url.hostname)&&!url.username&&!url.password&&!url.search){
        return responses.find(a=>a.url===url.pathname);
      }
    }catch(_){}
    return null;
  }
  function player(asset,label){
    const box=node('span',undefined,'chat-player');
    const media=node(asset.kind);
    media.controls=true;media.playsInline=true;media.preload='none';
    media.setAttribute('aria-label',label||asset.name);
    media.src=asset.url;
    const link=node('a',label||asset.name);
    link.href=asset.url;link.target='_blank';link.rel='noopener noreferrer';
    link.setAttribute('data-preview',asset.kind);
    link.setAttribute('data-filename',asset.name);
    link.setAttribute('aria-haspopup','dialog');
    const save=node('a','Download');save.href=asset.url;save.download=asset.name;
    const status=node('span',asset.cloud?' Loads from cloud storage on demand.':'');
    media.addEventListener('error',()=>{status.textContent=' Playback unavailable. Try downloading the file.';});
    box.append(link,media,save,status);
    return box;
  }

  function inline(parent, text, depth = 0, responses = []) {
    if (depth > 6) {parent.append(document.createTextNode(text));return;}
    const tokens = /\\[\\`*_[\]()#>|!-]|`[^`\n]+`|!\[[^\[\]\n]*\]\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\[\]\n]+\]\((?:[^()\n]|\([^()\n]*\))*\)|\*\*[^*\n]+\*\*|(?<![\w])__[^_\n]+__(?![\w])|~~[^~\n]+~~|\*[^*\n]+\*|(?<![\w])_[^_\n]+_(?![\w])/g;
    let cursor = 0;
    for (const match of text.matchAll(tokens)) {
      parent.append(document.createTextNode(text.slice(cursor, match.index)));
      const token = match[0]; let result;
      if (token[0] === "\\") result = document.createTextNode(token.slice(1));
      else if (token[0] === "`") result = node("code", token.slice(1, -1));
      else if (token[0] === "!") {
        const split = token.lastIndexOf("]("), label = token.slice(2, split);
        const target = token.slice(split + 2, -1).trim().replace(/^<|>$/g, "").trim();
        const asset=portableAsset(target,responses);
        const source = privateImage(asset?.url||target);
        if(asset&&['video','audio'].includes(asset.kind)){
          result=player(asset,label);
        } else if(asset?.kind==='file'){
          result=node('a',label||asset.name);result.href=asset.url;result.target='_blank';result.rel='noopener noreferrer';
        } else if (source && asset?.cloud) {
          result=node('a','Load from cloud · '+(label||asset.name));
          result.href=source;result.target='_blank';result.rel='noopener noreferrer';
        } else if (source) {
          result = node("a", undefined, "chat-image-link");
          result.href = source; result.target = "_blank"; result.rel = "noopener noreferrer";
          const image = node("img", undefined, "chat-image");
          image.src = source; image.alt = label || "Shared image"; image.loading = "lazy";
          image.decoding = "async"; image.referrerPolicy = "no-referrer";
          image.addEventListener('error',()=>{result.textContent=(label||'Image')+' · Tap to retry';});
          result.append(image);
        } else {
          let remote;try {remote=new URL(target);}catch(_){}
          if(remote?.protocol==='https:'&&!remote.username&&!remote.password){
            const link=node('a',label||'Open image');link.href=remote.href;link.target='_blank';link.rel='noopener noreferrer';
            const publicHost=/^[a-z][a-z0-9.-]*\.[a-z]{2,}$/i.test(remote.hostname)&&!/(?:^|\.)(?:localhost|local|internal)$/i.test(remote.hostname);
            if(publicHost&&remote.origin!==window.location.origin&&(!remote.port||remote.port==='443')){
              result=node('span');const show=node('button','Show image');show.type='button';show.className='quiet-button';
              show.addEventListener('click',()=>{show.disabled=true;const image=node('img',undefined,'chat-image');image.alt=label||'Linked image';
                image.crossOrigin='anonymous';image.referrerPolicy='no-referrer';image.addEventListener('error',()=>{image.remove();show.textContent='Open original image';show.hidden=true;});
                image.addEventListener('load',()=>{show.hidden=true;link.setAttribute('data-preview','remote');link.append(image);});image.src=remote.href;});
              result.append(show,document.createTextNode(' '),link);
            }else result=link;
          }else result=node('span',(label||'Image')+' · Image unavailable');
        }
        if(source&&(!asset||asset.kind==='image')){
          result.setAttribute('data-preview','image');
          result.setAttribute('aria-haspopup','dialog');
          if(asset?.name)result.setAttribute('data-filename',asset.name);
        }
      }
      else if (token[0] === "[") {
        const split = token.lastIndexOf("]("), label = token.slice(1, split);
        const target = token.slice(split + 2, -1).trim().replace(/^<|>$/g, "").trim();
        const asset=portableAsset(target,responses);
        if(asset&&['audio','video'].includes(asset.kind)){
          parent.append(player(asset,label));cursor=match.index+token.length;continue;
        }
        let url;
        const localImage=!asset&&privateImage(target);
        const inlinePhoto=localImage&&/^\/api\/(?:photos\/|media\/|response\/[\w-]+\/generated\/)/.test(localImage);
        const chat=/^codex:\/{1,2}threads\/([\w-]{1,100})$/.exec(target);
        if(localImage)url=new URL(localImage,window.location.origin);
        else if(chat)url=new URL('/?chat='+chat[1],window.location.origin);
        else if(/^\/api\/media\/[a-z0-9][a-z0-9-]{0,79}\/(video|poster|download|captions)(?:\?v=[a-f0-9]{64})?$/.test(target)||/^\/media\/?\?item=[a-z0-9][a-z0-9-]{0,79}$/.test(target))url=new URL(target,window.location.origin);
        else try {url = asset?new URL(asset.url,window.location.origin):new URL(target);} catch (_) {}
        if (!asset&&url&&['127.0.0.1','localhost','[::1]'].includes(url.hostname)&&!['127.0.0.1','localhost','[::1]'].includes(new URL(window.location.origin).hostname)){
          result=node('span',label+' (Mac preview)');parent.append(result);cursor=match.index+token.length;continue;
        }
        if (url && !url.username&&!url.password&&["http:", "https:"].includes(url.protocol)) {
          result = node("a"); result.href = url.href; result.target = "_blank"; result.rel = "noopener noreferrer";
        } else {result = node("span"); result.title = target;}
        if(asset?.kind==='image'||asset?.kind==='snapshot'||inlinePhoto){
          result.setAttribute('data-preview','image');
          result.setAttribute('aria-haspopup','dialog');
          if(asset?.name)result.setAttribute('data-filename',asset.name);
        }
        if(!asset&&url?.origin===window.location.origin&&!url.username&&!url.password&&!url.hash){
          const path=url.pathname+url.search;
          const exact=target===path||target===url.origin+path;
          const clip=exact&&/^\/media\/?\?item=([a-z0-9][a-z0-9-]{0,79})$/.exec(path);
          if(clip){
            result.setAttribute('data-preview','clip');
            result.setAttribute('data-clip',clip[1]);
            result.setAttribute('aria-haspopup','dialog');
          }else if(exact&&/^\/api\/media\/[a-z0-9][a-z0-9-]{0,79}\/video(?:\?v=[a-f0-9]{64})?$/.test(path)){
            result.setAttribute('data-preview','video');
            result.setAttribute('aria-haspopup','dialog');
          }
        }
        inline(result, label, depth + 1,responses);
        if(asset?.cloud)result.append(document.createTextNode(' · Load from cloud'));
      } else {
        const double = token.startsWith("**") || token.startsWith("__") || token.startsWith("~~");
        result = node(token.startsWith("~~") ? "del" : double ? "strong" : "em");
        inline(result, token.slice(double ? 2 : 1, double ? -2 : -1), depth + 1,responses);
      }
      parent.append(result); cursor = match.index + token.length;
    }
    parent.append(document.createTextNode(text.slice(cursor)));
  }

  function cells(line) {
    return line.trim().replace(/^\|/, "").replace(/\|$/, "").replace(/\\\|/g, "\u0000").split("|").map(value => value.trim().replace(/\u0000/g, "|"));
  }
  const separator = line => line.includes("|") && cells(line).every(value => /^:?-{3,}:?$/.test(value));
  const bullet = line => /^( {0,12})([-+*]|\d+[.)])\s+(.+)$/.exec(line);
  const fence = line => /^ {0,3}(`{3,}|~{3,})\s*([\w+-]*)\s*$/.exec(line);
  const boundary = line => !line.trim() || fence(line) || /^ {0,3}#{1,6}\s+/.test(line) || /^\s*>/.test(line) || bullet(line) || /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line);

  function render(parent, text, depth = 0, responses = []) {
    const format=(parent,text)=>inline(parent,text,0,responses);
    if (depth > 6) {parent.append(node("p", text)); return;}
    const lines = text.replace(/\r\n?/g, "\n").split("\n"); let index = 0;
    while (index < lines.length) {
      if (!lines[index].trim()) {index++;continue;}
      const opening = fence(lines[index]);
      if (opening) {
        index++; const source = [];
        const closing = new RegExp("^ {0,3}" + opening[1][0] + "{" + opening[1].length + ",}\\s*$");
        while (index < lines.length && !closing.test(lines[index])) source.push(lines[index++]);
        if (index < lines.length) index++;
        const block = node("div", undefined, "code-block"), header = node("div", undefined, "code-heading");
        const copy = node("button", "Copy code", "copy-code"); copy.type = "button";
        copy.addEventListener("click", async () => {
          try {await navigator.clipboard.writeText(source.join("\n"));copy.textContent = "Copied";}
          catch (_) {copy.textContent = "Select to copy";}
          setTimeout(() => {copy.textContent = "Copy code";}, 1800);
        });
        header.append(node("span", opening[2] || "Code"), copy);
        const pre = node("pre"); pre.append(node("code", source.join("\n")));
        block.append(header, pre); parent.append(block); continue;
      }
      const heading = /^ {0,3}(#{1,6})\s+(.+?)(?:\s+#+)?$/.exec(lines[index]);
      if (heading) {const result = node("h" + heading[1].length); format(result, heading[2]); parent.append(result);index++;continue;}
      if (index + 1 < lines.length && lines[index].includes("|") && separator(lines[index + 1])) {
        const wrapper = node("div", undefined, "table-scroll"), table = node("table"), head = node("thead"), row = node("tr");
        const labels = cells(lines[index]);
        for (const label of labels) {const cell = node("th");format(cell, label);row.append(cell);}
        head.append(row);table.append(head); index += 2;
        const body = node("tbody");
        while (index < lines.length && lines[index].trim() && lines[index].includes("|")) {
          const values = cells(lines[index++]), row = node("tr");
          for (let i = 0; i < labels.length; i++) {const cell = node("td");format(cell, values[i] || "");row.append(cell);}
          body.append(row);
        }
        table.append(body);wrapper.append(table);parent.append(wrapper);continue;
      }
      if (/^\s*>/.test(lines[index])) {
        const content = [];
        while (index < lines.length && /^\s*>/.test(lines[index])) content.push(lines[index++].replace(/^\s*> ?/, ""));
        const quote = node("blockquote");render(quote, content.join("\n"), depth + 1,responses);parent.append(quote);continue;
      }
      if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(lines[index])) {parent.append(node("hr"));index++;continue;}
      const first = bullet(lines[index]);
      if (first) {
        const ordered = /^\d/.test(first[2]), list = node(ordered ? "ol" : "ul");
        if (ordered) list.start = parseInt(first[2], 10);
        while (index < lines.length) {
          const match = bullet(lines[index]);
          if (!match || /^\d/.test(match[2]) !== ordered) break;
          const item = node("li");item.className = "indent-" + Math.min(6, Math.floor(match[1].length / 2));
          const content = match[3];
          format(item, content.replace(/^\[([ xX])\]\s+/, (_, checked) => checked.toLowerCase() === "x" ? "☑ " : "☐ "));
          list.append(item);index++;
          while (index < lines.length && /^ {2,}\S/.test(lines[index]) && !bullet(lines[index]) && !fence(lines[index])) {
            item.append(document.createTextNode("\n"));format(item, lines[index++].trim());
          }
        }
        parent.append(list);continue;
      }
      const paragraph = [lines[index++]];
      while (index < lines.length && !boundary(lines[index]) && !(index + 1 < lines.length && separator(lines[index + 1]))) paragraph.push(lines[index++]);
      const result = node("p");format(result, paragraph.join("\n"));parent.append(result);
    }
  }
  return {render};
})();
