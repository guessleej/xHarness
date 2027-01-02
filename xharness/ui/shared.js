  // ---- what the page and the shared, read-only page have in common ------------
  function h(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;}

  // ---- markdown, built as DOM nodes (model output never becomes HTML) ----------
  function inline(parent,text){
    const re=/(`[^`]+`|\*\*[^*]+\*\*|<br\s*\/?>)/gi;let last=0,m;
    while((m=re.exec(text))){
      if(m.index>last)parent.appendChild(document.createTextNode(text.slice(last,m.index)));
      const t=m[0],code=t[0]==='`';last=re.lastIndex;
      parent.appendChild(t[0]==='<'?h('br'):h(code?'code':'strong',null,code?t.slice(1,-1):t.slice(2,-2)));
    }
    if(last<text.length)parent.appendChild(document.createTextNode(text.slice(last)));
  }
  const LIST=/^\s*([-*+]|\d+[.)])\s+/,TROW=/^\s*\|.*\|\s*$/,TSEP=/^\s*\|[\s:|-]+\|\s*$/,QUOTE=/^\s*>\s?/;
  function cells(line){return line.trim().replace(/^\||\|$/g,'').split('|').map(c=>c.trim());}
  function md(src){
    const frag=document.createDocumentFragment(),lines=(src||'').replace(/\r/g,'').split('\n');let i=0;
    const depth=ln=>ln.match(/^\s*/)[0].replace(/\t/g,'    ').length,numbered=ln=>/^\s*\d/.test(ln);
    function list(){
      const at=depth(lines[i]),ordered=numbered(lines[i]),el=h(ordered?'ol':'ul');let li=null;
      // Items are often a paragraph apart, which starts a new list: keep the number the text gave.
      if(ordered)el.start=parseInt(lines[i],10);
      while(i<lines.length&&LIST.test(lines[i])){
        const ln=lines[i],d=depth(ln);
        if(li&&d>at+1){li.appendChild(list());continue;}
        if(li&&(d<at||numbered(ln)!==ordered))break;
        li=h('li');inline(li,ln.replace(LIST,''));el.appendChild(li);i++;
      }
      return el;
    }
    while(i<lines.length){
      const ln=lines[i];
      const fence=ln.match(/^\s*```/);
      if(fence){const buf=[];i++;while(i<lines.length&&!/^\s*```/.test(lines[i])){buf.push(lines[i]);i++;}i++;
        const pre=h('pre');pre.appendChild(h('code',null,buf.join('\n')));frag.appendChild(pre);continue;}
      const hd=ln.match(/^(#{1,4})\s+(.*)/);
      if(hd){const e=h('h'+Math.min(6,hd[1].length+2));inline(e,hd[2]);frag.appendChild(e);i++;continue;}
      if(TROW.test(ln)&&i+1<lines.length&&TSEP.test(lines[i+1])){
        const wrap=h('div','tablewrap'),table=h('table'),head=h('tr');cells(ln).forEach(c=>{const th=h('th');inline(th,c);head.appendChild(th);});
        table.appendChild(head);i+=2;
        while(i<lines.length&&TROW.test(lines[i])){const tr=h('tr');cells(lines[i]).forEach(c=>{const td=h('td');inline(td,c);tr.appendChild(td);});table.appendChild(tr);i++;}
        wrap.appendChild(table);frag.appendChild(wrap);continue;}
      if(LIST.test(ln)){frag.appendChild(list());continue;}
      if(QUOTE.test(ln)){const buf=[],q=h('blockquote');while(i<lines.length&&QUOTE.test(lines[i]))buf.push(lines[i++].replace(QUOTE,''));
        q.appendChild(md(buf.join('\n')));frag.appendChild(q);continue;}
      if(!ln.trim()){i++;continue;}
      const p=h('p');let first=true;
      // Always takes the line it starts on: half a table, still arriving, belongs to no branch above.
      do{if(!first)p.appendChild(h('br'));inline(p,lines[i]);first=false;i++;}
      while(i<lines.length&&lines[i].trim()&&!/^\s*(```|#{1,4}\s)/.test(lines[i])&&!LIST.test(lines[i])&&!TROW.test(lines[i])&&!QUOTE.test(lines[i]));
      frag.appendChild(p);
    }
    return frag;
  }

  // ---- what a tool call is, in words ------------------------------------------
  const KIND={read:['eye','讀取'],write:['pen','寫入'],edit:['pen','修改'],apply_patch:['pen','修改多個檔案'],run_code:['term','執行程式'],glob:['folder','找檔案'],grep:['search','搜尋'],
    bash:['term','執行'],python_run:['term','執行Python'],chart:['file','畫圖表'],webfetch:['globe','開啟網頁'],browser_open:['globe','開啟網頁'],image_search:['eye','找圖片'],document_convert:['file','轉檔'],document_recalculate:['tool','重新計算'],browser_view:['globe','看網頁'],browser_click:['globe','點網頁'],browser_type:['globe','填網頁'],browser_press:['globe','按鍵'],browser_scroll:['globe','捲動網頁'],browser_tabs:['globe','分頁'],web_search:['globe','搜尋網路'],desktop_look:['eye','看畫面'],desktop_act:['term','操作電腦'],
    todo_write:['list','更新待辦清單'],security_scan:['shield','資安掃描'],ask_user:['help','問你一個問題'],
    subagent:['users','交給子代理'],subagent_batch:['users','交給多個子代理'],discussion:['users','開討論'],discussion_join:['users','加入討論廳'],
    terminal:['term','終端機'],job_start:['term','背景執行'],job_status:['list','查看背景工作'],job_wait:['list','等背景工作'],
    job_stop:['stop','停止背景工作'],goal_done:['check','回報目標'],skill:['layers','載入技能'],
    lsp:['search','查程式碼'],workflow:['users','工作流程'],schedule_add:['list','設提醒'],schedule_list:['list','查看提醒'],
    schedule_cancel:['x','取消提醒']};
