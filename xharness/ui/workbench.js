  // ---- the plus menu and what this conversation is set to ---------------------------------
  function plusMenu(open){$('#plus-menu').classList.toggle('open',open);$('#btn-plus').setAttribute('aria-expanded',String(open));}
  $('#btn-plus').onclick=e=>{e.stopPropagation();plusMenu(!$('#plus-menu').classList.contains('open'));};
  document.addEventListener('click',()=>plusMenu(false));
  $('#btn-attach').onclick=()=>$('#file-input').click();
  $('#btn-plan').onclick=()=>togglePlan();
  ['folders','machines'].forEach(k=>{$('#btn-'+k).onclick=e=>{e.stopPropagation();plusMenu(false);chooseOpened(k);};});
  $('#btn-cmds').onclick=()=>{if(input.value.trim()){toast('指令要在空白的輸入框使用，先送出或清掉現在的文字。');return;}input.value='/';input.focus();updatePop();};
  function paintCtx(){
    $('#btn-plan').setAttribute('aria-checked',String(planOn));$('#btn-plan .ms').textContent=planOn?'開著':'';
    const box=$('#ctx');box.textContent='';
    const chip=(ic,text,title,go)=>{const b=h('button','ctxchip');b.type='button';b.title=title;b.append(icon(ic),h('span',null,text));b.onclick=e=>{e.stopPropagation();go();};box.appendChild(b);};
    if(planOn)chip('list','計畫模式','模型只查看、提出計畫；按一下關閉',togglePlan);
    for(const k in opened){const on=opened[k].on;$('#btn-'+k+' .ms').textContent=on.length||'';
      if(on.length)chip(k==='folders'?'folder':'term',on.length===1?on[0]:on[0]+'等'+on.length+'個'+opened[k].word,opened[k].ask,()=>chooseOpened(k));}
  }

  // ---- bytes: what api() cannot carry because it is not JSON ------------------------------
  async function fetchBlob(path,opts){
    const headers=Object.assign({'X-XHarness-Client':'1'},opts&&opts.headers);if(token)headers['Authorization']='Bearer '+token;
    const r=await fetch(path,Object.assign({},opts,{headers}));
    if(r.ok)return r.blob();
    const d=await r.json().catch(()=>({}));
    if(r.status===401)showGate(true,d.auth==='users'?'users':'token');
    throw new Error(d.error||'HTTP '+r.status);
  }
  function saveBlob(blob,name){const a=h('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
  const emptyNote=(title,text)=>{const e=h('div','empty');e.append(h('b',null,title),document.createTextNode(text));return e;};
  function toolBtn(ic,title,go){const b=h('button','iconbtn');b.type='button';b.title=title;b.setAttribute('aria-label',title);b.appendChild(icon(ic));b.onclick=go;return b;}
  function toggleBtn(text,on,go){const b=h('button','btn sm quiet'+(on?' on':''),text);b.type='button';b.setAttribute('aria-pressed',String(on));b.onclick=go;return b;}

  // ---- the right column: tabs opened when they are needed ----------------------------------
  const PANES={
    files:{name:'檔案',icon:'folder',why:'看工作目錄與開放的資料夾，直接預覽文件',show:()=>loadFiles()},
    changes:{name:'變更',icon:'pen',why:'這段交談改了哪些檔案、改了什麼',show:()=>renderChanges()},
    web:{name:'網頁',icon:'globe',why:'開網頁來看，跟助理用同一組分頁',show:()=>webShow(),hide:()=>webHide()},
    term:{name:'終端機',icon:'term',why:'在這台伺服器上執行指令',open:()=>openTerminal()},
    time:{name:'時間線',icon:'list',why:'每一步花的時間和用量',show:()=>{timeSig='';loadTimeline();}},
    side:{name:'側欄對話',icon:'aside',why:'在旁邊問一句，不打斷主對話',show:()=>{if(!$('#side-thread').childElementCount)sideHint();}},
    jobs:{name:'背景與提醒',icon:'bookmark',why:'在背景跑的指令和排好的提醒',show:()=>renderJobs()},
    agents:{name:'代理',icon:'users',why:'這段交談派出去的代理在做什麼',show:()=>{roles=null;board=null;renderAgents();}},
    tools:{name:'工具',icon:'tool',why:'助理現在能用哪些工具',show:()=>loadTools()},
    memory:{name:'記憶',icon:'note',why:'助理記住的事，可以修改或刪除',show:()=>loadMemory()}};
  let rvTab='',ptabs=[];
  const paneN={};
  const paneOf=id=>ptabs.find(t=>t.id===id);
  const panelOpen=()=>view==='chat'&&document.body.classList.contains('review-open');
  function paneCount(kind,n,hot){
    if(paneN[kind]&&paneN[kind].n===n&&paneN[kind].hot===!!hot)return;
    paneN[kind]={n,hot:!!hot};paintTabs();if(!rvTab)paintStart();}
  const countMark=kind=>{const c=paneN[kind];return c&&c.n?h('span','cnt'+(c.hot?' hot':''),String(c.n)):null;};
  function paintTabs(){
    const box=$('#ptabs');box.textContent='';
    ptabs.forEach(t=>{
      const w=h('div','ptab'+(t.id===rvTab?' on':'')),b=h('button','pt');b.type='button';b.setAttribute('role','tab');b.setAttribute('aria-selected',String(t.id===rvTab));b.title=t.title;
      b.append(icon(t.icon),h('span',null,t.title));const n=countMark(t.id);if(n)b.appendChild(n);b.onclick=()=>rvShow(t.id);
      const x=h('button','px');x.type='button';x.title='關閉分頁';x.setAttribute('aria-label','關閉'+t.title);x.appendChild(icon('x'));x.onclick=()=>closeTab(t.id);
      w.append(b,x);box.appendChild(w);});
    $('#p-add').classList.toggle('on',!rvTab);
    const on=box.querySelector('.on');if(on)box.scrollLeft=Math.max(0,on.offsetLeft+on.offsetWidth-box.clientWidth);
  }
  function paintStart(){
    const box=$('#rv-start');box.textContent='';box.appendChild(h('div','pstart-h','開在右側，跟對話並排看'));
    Object.entries(PANES).forEach(([id,p])=>{
      if(id==='term'&&!admin)return;
      const b=h('button','pstart');b.type='button';const ic=h('span','ic');ic.appendChild(icon(p.icon));
      const t=h('span','tt');t.append(h('b',null,p.name),h('span',null,p.why));b.append(ic,t);
      const n=countMark(id);if(n)b.appendChild(n);b.onclick=()=>p.open?p.open():rvShow(id);box.appendChild(b);});
  }
  function rvShow(id){
    const p=PANES[id],before=paneOf(rvTab);
    if(p&&!paneOf(id))ptabs.push({id,title:p.name,icon:p.icon,el:$('#rv-'+id),show:p.show,hide:p.hide});
    const t=paneOf(id);if(before&&before!==t&&before.hide)before.hide();
    rvTab=t?id:'';
    [...$('#pbody').children].forEach(el=>{el.hidden=el!==(t?t.el:$('#rv-start'));});
    paintTabs();if(!t)paintStart();else if(t.show)t.show();
  }
  async function closeTab(id){
    const mine=paneOf(id);if(mine&&mine.unsaved&&mine.unsaved()&&!await askConfirm('不存檔就關閉？','你在「'+mine.title+'」改的內容還沒有存，關掉就沒有了。','不存檔關閉'))return;
    const at=ptabs.findIndex(t=>t.id===id);if(at<0)return;
    const [t]=ptabs.splice(at,1);if(t.hide)t.hide();if(t.close)t.close();if(!PANES[id])t.el.remove();
    if(rvTab!==id){paintTabs();return;}
    const next=ptabs[Math.min(at,ptabs.length-1)];rvTab='';rvShow(next?next.id:'');if(!next)closeReview();
  }
  function openReview(tab){
    document.body.classList.add('review-open');$('#btn-review').classList.add('on');$('#btn-review').setAttribute('aria-expanded','true');
    rvShow(tab||rvTab||(changes.length?'changes':''));
  }
  function closeReview(){
    const t=paneOf(rvTab);if(t&&t.hide)t.hide();
    document.body.classList.remove('review-open');panelMax(false);$('#btn-review').classList.remove('on');$('#btn-review').setAttribute('aria-expanded','false');}
  function panelMax(on){document.body.classList.toggle('panel-max',on);const b=$('#p-max');b.setAttribute('aria-pressed',String(on));b.title=on?'還原大小':'放大';b.setAttribute('aria-label',b.title);panelSized();}
  function panelSized(){const t=paneOf(rvTab);if(t&&t.sized)t.sized();}
  $('#btn-review').onclick=()=>panelOpen()?closeReview():openReview();
  $('#review-close').onclick=closeReview;$('#p-add').onclick=()=>rvShow('');$('#p-max').onclick=()=>panelMax(!document.body.classList.contains('panel-max'));
  const panelWidth=w=>{$('#review').style.setProperty('--panel-w',Math.round(Math.max(360,w))+'px');};
  if(+readLS('xh-panel-w'))panelWidth(+readLS('xh-panel-w'));
  $('#pgrip').onpointerdown=e=>{
    e.preventDefault();const grip=$('#pgrip'),right=$('#review').getBoundingClientRect().right;grip.setPointerCapture(e.pointerId);
    grip.onpointermove=m=>panelWidth(right-m.clientX);
    grip.onpointerup=()=>{grip.onpointermove=grip.onpointerup=null;writeLS('xh-panel-w',String($('#review').offsetWidth));panelSized();};};
  addEventListener('resize',panelSized);

  // ---- differences: one drawing for this conversation's changes and for code review ---------
  let diffSplit=readLS('xh-diff-split')==='1',diffWrap=readLS('xh-diff-wrap')!=='0';
  function diffTools(redraw){
    const box=h('span','dtools');
    box.append(toggleBtn('並排',diffSplit,()=>{diffSplit=!diffSplit;writeLS('xh-diff-split',diffSplit?'1':'0');redraw();}),
      toggleBtn('換行',diffWrap,()=>{diffWrap=!diffWrap;writeLS('xh-diff-wrap',diffWrap?'1':'0');redraw();}));
    return box;
  }
  function parseDiff(lines){
    let o=0,n=0;
    return lines.map(l=>{const at=l.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)/);if(at){o=+at[1];n=+at[2];return {k:'@',x:l};}
      const k=l[0]==='+'||l[0]==='-'?l[0]:' ',r={k,x:l.slice(1)};if(k!=='+')r.old=o++;if(k!=='-')r.new=n++;return r;});
  }
  // `pick(row)` lets a line be commented on; `below(row)` is what hangs under it.
  function diffRows(rows,opts){
    opts=opts||{};const box=h('div','dv'+(diffWrap?' wrap':'')+(diffSplit?' split':'')+(opts.pick?' can':''));
    const num=(row,n)=>{const c=h(opts.pick&&n!=null?'button':'span','n',n==null?'':String(n));if(opts.pick&&n!=null){c.type='button';c.title=fill('在第%s行留言',n);c.onclick=()=>opts.pick(row,c.closest('.dl'));}return c;};
    const cls={'+':' a','-':' d'};
    const side=(row,key)=>{const c=h('div','half'+(row?cls[row.k]||'':' none'));if(row)c.append(num(row,row[key]),h('span','x',row.x||' '));return c;};
    const put=(el,mine)=>{box.appendChild(el);if(opts.below)mine.forEach(r=>{const b=r&&opts.below(r);if(b)box.appendChild(b);});};
    for(let i=0;i<rows.length;i++){
      const r=rows[i];
      if(r.k==='@'){box.appendChild(h('div','dl hunk',r.x));continue;}
      if(!diffSplit){const el=h('div','dl'+(cls[r.k]||''));el.append(num(r,r.old),num(r,r.new),h('span','k',r.k),h('span','x',r.x||' '));put(el,[r]);continue;}
      let pairs=[[r,r]];
      if(r.k!==' '){const gone=[],come=[];
        while(i<rows.length&&rows[i].k==='-')gone.push(rows[i++]);
        while(i<rows.length&&rows[i].k==='+')come.push(rows[i++]);
        i--;pairs=Array.from({length:Math.max(gone.length,come.length)},(_,j)=>[gone[j],come[j]]);}
      pairs.forEach(([a,b])=>{const el=h('div','dl two');el.append(side(a,'old'),side(b,'new'));put(el,a===b?[a]:[a,b]);});
    }
    return box;
  }

  // ---- changes this conversation made --------------------------------------------------------
  const STATUS={pending:'等你許可',applied:'已套用',skipped:'沒有套用',denied:'已拒絕'};
  let turnFrom=0,changeAt='';
  function delta(added,removed){const d=h('span','delta');d.append(h('span','a','+'+added),h('span','d','−'+removed));return d;}
  function byPath(list){
    const found=new Map();
    list.forEach(c=>{const f=found.get(c.path)||{path:c.path,added:0,removed:0,items:[]};f.added+=c.added;f.removed+=c.removed;f.items.push(c);found.set(c.path,f);});
    return [...found.values()];
  }
  function openChange(path){changeAt=path;openReview('changes');}
  function renderChanges(){
    const pend=changes.filter(c=>c.status==='pending').length,cnt=$('#review-cnt'),files=byPath(changes);
    cnt.hidden=!files.length;cnt.textContent=files.length;cnt.classList.toggle('hot',!!pend);paneCount('changes',files.length,pend>0);
    if(rvTab!=='changes')return;
    const box=$('#rv-changes'),top=box.scrollTop;box.textContent='';
    if(!files.length){box.appendChild(emptyNote('這段交談還沒有改任何檔案','助理寫入或修改檔案時，差異會出現在這裡；需要許可的會先停下來等你。'));return;}
    const f=files.find(x=>x.path===changeAt)||files[files.length-1],bar=h('div','pv-bar'),pick=h('select','modelsel');
    pick.setAttribute('aria-label','選一個改過的檔案');
    files.forEach(x=>{const o=h('option',null,shortPath(x.path)+'  +'+x.added+' −'+x.removed);o.value=x.path;pick.appendChild(o);});pick.value=f.path;
    pick.onchange=()=>{changeAt=pick.value;box.scrollTop=0;renderChanges();};
    bar.append(pick,h('span','grow'),diffTools(renderChanges));
    if(!f.items[f.items.length-1].deleted)bar.appendChild(toolBtn('eye','預覽這個檔案',()=>openFile('',f.path)));
    box.appendChild(bar);
    f.items.slice().reverse().forEach(c=>{
      const line=h('div','dv-h');line.append(h('span','pill '+c.status,STATUS[c.status]||c.status),
        h('span','p',c.deleted?'刪除這個檔案':c.created?'新建立的檔案':c.path),delta(c.added,c.removed));box.appendChild(line);
      if(c.note)box.appendChild(h('div','muted',c.note));
      else if(!(c.diff||[]).length)box.appendChild(h('div','muted',c.created?'新檔案是空的。':'內容沒有改變。'));
      else box.appendChild(diffRows(parseDiff(c.diff)));
      if(c.truncated)box.appendChild(h('div','muted','差異太長，只列出前面的部分。'));});
    box.scrollTop=top;
  }
  function changeCard(){
    const files=byPath(changes.slice(turnFrom).filter(c=>c.status==='applied'));turnFrom=changes.length;
    if(!files.length)return;
    const card=h('div','tchg');card.appendChild(h('div','tchg-h',fill('這一輪改了%s個檔案',files.length)));
    files.forEach(f=>{const b=h('button','chrow-b');b.type='button';b.title=f.path+'：在右側看差異';b.append(icon('file'),h('span','p',shortPath(f.path)),delta(f.added,f.removed),h('span','go','看差異'));
      b.onclick=()=>openChange(f.path);card.appendChild(b);});
    transcript.appendChild(card);toBottom();
  }

  // ---- files -----------------------------------------------------------------------------------
  let filesAt={root:'',path:'',find:''},filesSig='',filesUse='';
  const workUrl=(what,root,path,more)=>'/api/work/'+what+'?'+new URLSearchParams(Object.assign({root,path},more));
  async function loadFiles(){
    try{const d=await api('/api/files');uploadsOn=!!d.workspace;filesUse=uploadsOn?'上傳區已用'+humanSize(d.used_bytes)+' / '+humanSize(d.max_total_bytes)+'，單檔上限'+humanSize(d.max_file_bytes):'';}catch(e){}
    if(rvTab!=='files')return;
    const at=Object.assign({},filesAt);let rows,roots;
    try{
      roots=(await api('/api/work/roots')).roots;
      if(!roots.includes(at.root)){filesAt={root:'',path:'',find:''};return loadFiles();}
      rows=at.find?{entries:(await api(workUrl('find',at.root,'',{q:at.find}))).map(f=>({name:f.path,full:f.path,bytes:f.bytes})),more:0}:await api(workUrl('list',at.root,at.path));
    }catch(e){if(at.path){filesAt.path='';return loadFiles();}$('#rv-files').textContent='';$('#rv-files').appendChild(emptyNote('讀不到檔案',e.message));filesSig='';return;}
    if(JSON.stringify(at)!==JSON.stringify(filesAt))return;
    const sig=JSON.stringify([at,roots,rows,filesUse]);if(sig===filesSig)return;filesSig=sig;
    drawFiles(roots,rows);
  }
  function drawFiles(roots,rows){
    const box=$('#rv-files');
    if(!box.querySelector('.fbar')){
      box.textContent='';const bar=h('div','pv-bar fbar'),root=h('select','modelsel'),find=h('input','ffind');root.id='f-root';root.setAttribute('aria-label','選一個資料夾');
      root.onchange=()=>{filesAt={root:root.value,path:'',find:''};find.value='';loadFiles();};
      find.placeholder='找檔名';find.setAttribute('aria-label','找檔名');find.autocomplete='off';let wait=0;
      find.oninput=()=>{clearTimeout(wait);wait=setTimeout(()=>{filesAt.find=find.value.trim();loadFiles();},250);};imeSafeEnter(find,()=>{});
      bar.append(root,find,toolBtn('upload','上傳檔案',()=>$('#file-input').click()));box.append(bar,h('div','fcrumb'),h('div','flist'),h('div','muted fuse'));
    }
    const pick=$('#f-root');pick.textContent='';roots.forEach(r=>{const o=h('option',null,r||'我的工作目錄');o.value=r;pick.appendChild(o);});pick.value=filesAt.root;pick.hidden=roots.length<2;
    const crumb=box.querySelector('.fcrumb'),list=box.querySelector('.flist'),go=path=>{filesAt.path=path;loadFiles();};crumb.textContent='';
    if(filesAt.find)crumb.appendChild(h('span','muted','檔名含「'+filesAt.find+'」'));
    else{const parts=filesAt.path?filesAt.path.split('/'):[],b=h('button','linkbtn',filesAt.root||'我的工作目錄');b.type='button';b.onclick=()=>go('');crumb.appendChild(b);
      parts.forEach((p,i)=>{const s=h('button','linkbtn',p);s.type='button';s.onclick=()=>go(parts.slice(0,i+1).join('/'));crumb.append(h('span','m','/'),s);});}
    list.textContent='';
    if(!rows.entries.length)list.appendChild(h('div','muted',filesAt.find?'沒有符合的檔案。':'這個資料夾是空的。把檔案拖到輸入框，或按上面的上傳。'));
    rows.entries.forEach(f=>{
      const path=f.full||(filesAt.path?filesAt.path+'/':'')+f.name,row=h('div','row'),open=h('button','fopen');open.type='button';open.title=path;
      open.append(icon(f.dir?'folder':'file'),h('span','rn',f.name),h('span','rm',f.dir?'':humanSize(f.bytes)));open.onclick=()=>f.dir?go(path):openFile(filesAt.root,path);row.appendChild(open);
      if(!f.dir){row.appendChild(toolBtn('clip','附加到下一則訊息',()=>{
        queued.push({name:f.name,path:(filesAt.root?filesAt.root+'/':'')+path,bytes:f.bytes});
        if(filesAt.root&&!opened.folders.on.includes(filesAt.root))useFolder(filesAt.root);
        renderQueued();toast('送出下一則訊息時會附上'+f.name);}));
        if(uploadsOn&&!filesAt.root&&filesAt.path==='uploads'&&!filesAt.find)row.appendChild(toolBtn('x','刪除',async()=>{
          if(!await askConfirm('刪除'+f.name+'？','檔案會從你的工作區移除，助理之後讀不到。','刪除'))return;
          try{await api('/api/files',{method:'POST',body:{action:'delete',name:f.name}});loadFiles();toast('已刪除'+f.name);}catch(e){toast('刪除失敗：'+e.message,true);}}));}
      list.appendChild(row);});
    if(rows.more)list.appendChild(h('div','muted',fill('還有%s個沒有列出，請用檔名找。',rows.more)));
    box.querySelector('.fuse').textContent=filesUse;
  }
  async function useFolder(name){
    const names=opened.folders.on.concat(name);
    if(!conv){setOpened('folders',names);return;}
    try{setOpened('folders',(await api('/api/conversations/'+conv+'/folders',{method:'POST',body:{names}})).names);}catch(e){toast(e.message,true);}
  }
  function filesMoved(){if(panelOpen()&&rvTab==='files')loadFiles();ptabs.forEach(t=>{if(t.again)t.again();});}

  // ---- one file, drawn from the data the server took out of it: nothing in it runs ---------------
  function openFile(root,path){
    const id='file:'+root+'/'+path;
    if(!paneOf(id)){
      const el=h('div','pv pfile');el.hidden=true;el.appendChild(h('div','muted','讀取中…'));$('#pbody').appendChild(el);
      const tab={id,title:path.split('/').pop(),icon:'file',el,seen:'',raw:false,urls:[]};
      tab.unsaved=()=>!!tab.edit&&tab.edit.field.value!==tab.edit.was;
      tab.load=async()=>{
        if(tab.edit)return;      // what is being typed outlives a change made elsewhere
        let d;try{d=await api(workUrl('view',root,path));}catch(e){tab.seen='';el.textContent='';el.appendChild(emptyNote('打不開這個檔案',e.message));return;}
        const sig=d.mtime+'/'+d.bytes+tab.raw;if(tab.edit||tab.seen===sig)return;tab.seen=sig;drawFile(tab,root,path,d);};
      tab.show=()=>{if(!tab.seen)tab.load();};tab.again=()=>{if(rvTab===id&&panelOpen())tab.load();else tab.seen='';};
      tab.close=()=>tab.urls.forEach(u=>URL.revokeObjectURL(u));ptabs.push(tab);}
    openReview(id);
  }
  function drawFile(tab,root,path,d){
    const el=tab.el,old=el.querySelector('.fview'),top=old?old.scrollTop:0,bar=h('div','pv-bar'),body=h('div','fview k-'+d.kind);el.textContent='';
    tab.urls.splice(0).forEach(u=>URL.revokeObjectURL(u));
    const name=h('span','p',(root?root+'/':'')+d.path);name.title=name.textContent;bar.append(name,h('span','m',humanSize(d.bytes)),h('span','grow'));
    if(d.kind==='markdown'||d.kind==='html')bar.appendChild(toggleBtn('原始內容',tab.raw,()=>{tab.raw=!tab.raw;tab.seen='';tab.load();}));
    if(d.write&&!d.cut&&/^(text|markdown|html|sheet)$/.test(d.kind)&&!/\.(xls.|ods)$/i.test(d.name))bar.appendChild(toolBtn('pen','修改這個檔案',()=>editFile(tab,root,path,d)));
    if(d.recalculate)bar.appendChild(toolBtn('refresh','重新計算所有公式',e=>officeDo(tab,root,path,'recalculate',{},e.currentTarget)));
    if((d.convert||[]).length){
      const to=h('select','modelsel');to.setAttribute('aria-label','轉成其他格式');to.appendChild(h('option',null,'轉成…'));
      d.convert.forEach(x=>{const o=h('option',null,x);o.value=x;to.appendChild(o);});
      to.onchange=()=>{const x=to.value;to.selectedIndex=0;officeDo(tab,root,path,'convert',{to:x},to);};bar.appendChild(to);}
    bar.append(toolBtn('copy','複製路徑',async()=>toast(await copyText(d.path)?'已複製':'複製失敗，請手動選取')),
      toolBtn('save','下載',async()=>{try{saveBlob(await fetchBlob(workUrl('raw',root,path)),d.name);}catch(e){toast('下載失敗：'+e.message,true);}}));
    el.append(bar,body);
    if(d.cut)el.insertBefore(h('div','cutnote','檔案太大，只顯示前面的部分；要看全部請下載。'),body);
    if(d.pending)el.insertBefore(h('div','cutnote',fill('有%s個公式還沒有算出結果',d.pending)+(d.recalculate?'，按上面的「重新計算所有公式」就會補上。':'，用Excel打開存檔後就會有。')),body);
    const shape=tab.raw?'text':d.kind;
    if(shape==='text')body.appendChild(h('pre','ftext',d.text));
    else if(shape==='markdown'){const m=h('div','m-ai');m.appendChild(md(d.text));body.appendChild(m);}
    else if(shape==='html'){const f=h('iframe');f.setAttribute('sandbox','');f.title=d.name;f.srcdoc=d.text;body.appendChild(f);}
    else if(shape==='image')fetchBlob(workUrl('raw',root,path)).then(b=>{const im=h('img');im.alt=d.name;im.src=URL.createObjectURL(new Blob([b],{type:d.mime}));tab.urls.push(im.src);body.appendChild(im);}).catch(e=>body.appendChild(h('div','muted',e.message)));
    else if(shape==='pdf')drawPdf(tab,body,root,path,d.pages);
    else if(shape==='doc'){const page=h('div','fpage');drawBlocks(page,d.blocks);body.appendChild(page);}
    else if(shape==='sheet')drawSheets(body,d.sheets);
    else if(shape==='slides')drawSlides(body,d);
    else body.appendChild(emptyNote('這種檔案不能在這裡預覽',d.why||'請下載後用原本的程式開啟。'));
    body.scrollTop=top;
  }
  async function editFile(tab,root,path,d){
    let got;try{got=await api(workUrl('text',root,path));}catch(e){toast(e.message,true);return;}
    const el=tab.el,bar=h('div','pv-bar'),note=h('div','cutnote'),field=h('textarea','fedit'),save=h('button','btn sm primary','存檔'),back=h('button','btn sm quiet','取消');
    const name=h('span','p',(root?root+'/':'')+d.path);name.title=name.textContent;note.hidden=true;save.type=back.type='button';
    field.value=got.text;field.spellcheck=false;field.setAttribute('aria-label','修改'+d.name);tab.edit={field,was:field.value};
    const leave=()=>{tab.edit=null;tab.seen='';tab.load();};
    const put=async stamp=>{
      if(save.disabled)return;save.disabled=true;const text=field.value;
      try{const r=await api('/api/work/save',{method:'POST',body:{root,path,text,stamp}});got.stamp=r.stamp;tab.edit.was=text;toast('已存檔');leave();}
      catch(e){save.disabled=false;if(e.status!==409){toast(e.message,true);return;}
        note.textContent=e.message;note.hidden=false;
        const mine=h('button','btn sm','用我的內容蓋過去'),theirs=h('button','btn sm quiet','放棄我的，看新的');mine.type=theirs.type='button';theirs.onclick=leave;
        mine.onclick=async()=>{try{await put((await api(workUrl('text',root,path))).stamp);}catch(x){toast(x.message,true);}};note.append(mine,theirs);}};
    save.onclick=()=>put(got.stamp);back.onclick=async()=>{if(tab.unsaved()&&!await askConfirm('放棄修改？','這個檔案會維持原本的內容。','放棄修改'))return;leave();};
    field.onkeydown=e=>{if((e.metaKey||e.ctrlKey)&&!e.shiftKey&&!e.altKey&&e.code==='KeyS'){e.preventDefault();save.click();}};
    bar.append(name,h('span','grow'),back,save);el.replaceChildren(bar,note,field);field.focus({preventScroll:true});field.setSelectionRange(0,0);field.scrollTop=0;
  }
  addEventListener('beforeunload',e=>{if(ptabs.some(t=>t.unsaved&&t.unsaved()))e.preventDefault();});
  async function officeDo(tab,root,path,action,more,btn){
    if(btn.disabled)return;btn.disabled=true;toast(action==='convert'?'轉檔中，大檔案要一兩分鐘…':'重新計算中…');
    try{const r=await api('/api/work/'+action,{method:'POST',body:Object.assign({root,path},more)});
      if(action==='convert'){toast('已轉成'+r.path.split('/').pop());openFile(root,r.path);filesMoved();}
      else{toast(r.failed?fill('算完了，有%s個公式算不出來：',r.failed)+r.errors.slice(0,5).map(x=>x.cell+' '+x.value).join('、'):fill('%s個公式都算好了',r.formulas),!!r.failed);tab.seen='';tab.load();}
    }catch(e){toast(e.message,true);}
    btn.disabled=false;
  }
  // ---- pictures found on the web: thumbnails come through this server, the link goes to the page they are on ----
  const foundPics=[];
  function pictureCard(ev){
    const card=h('div','fmade pics'),grid=h('div','picgrid');
    card.appendChild(h('div','fmade-h',ev.by==='picture'?(ev.query?fill('這張圖看起來是「%s」，相似的圖片',ev.query):'相似的圖片'):fill('「%s」的圖片',ev.query)));
    ev.items.forEach(p=>{const a=h('a','pic'),box=h('span','pimg');a.href=p.url;a.target='_blank';a.rel='noopener noreferrer';a.title=p.title+' '+p.url;
      a.append(box,h('span','pt2',p.title),h('span','m',p.site));grid.appendChild(a);
      if(p.thumb)fetchBlob('/api/browse/thumb?u='+encodeURIComponent(p.thumb)).then(b=>{const im=h('img');im.alt=p.title;im.onload=()=>URL.revokeObjectURL(im.src);im.src=URL.createObjectURL(b);box.appendChild(im);}).catch(()=>box.appendChild(icon('eye')));
      else box.appendChild(icon('eye'));});
    card.append(grid,h('div','m','按圖片開啟原網頁；圖片的權利屬於原網站，使用前請確認授權。'));transcript.appendChild(card);toBottom();
  }

  // ---- web pages: the tabs the assistant browses in, seen and used by the person too -----------------
  const web={tab:'',mark:'',tabs:[],timer:0,busy:0,turn:0,line:Promise.resolve(),el:null};
  function webHide(){clearInterval(web.timer);web.timer=0;}
  function webClear(){web.tab=web.mark='';web.tabs=[];web.turn++;web.line=Promise.resolve();if(web.el){web.el.url.value='';webPaint();}paneCount('web',0);if(rvTab==='web'&&panelOpen())webLook();}
  function webBuild(){
    const box=$('#rv-web'),bar=h('div','pv-bar webbar'),url=h('input','ffind'),strip=h('div','side-tabs'),note=h('div','cutnote'),screen=h('div','webscreen'),im=h('img'),keys=h('textarea'),none=h('div');
    box.textContent='';url.placeholder='輸入網址或要找的字';url.setAttribute('aria-label',url.placeholder);url.autocomplete='off';url.spellcheck=false;im.alt='';note.hidden=true;
    keys.setAttribute('aria-label','網頁畫面：點一下就能操作，打字會送到網頁，Esc離開');keys.autocomplete='off';keys.spellcheck=false;
    bar.append(toolBtn('back','上一頁',()=>webDo('back')),toolBtn('ahead','下一頁',()=>webDo('forward')),toolBtn('refresh','重新載入',()=>webDo('refresh')),url,toolBtn('plus','另開一個網頁',()=>{web.tab=web.mark='';url.value='';webPaint();url.focus();}));
    screen.append(im,keys);box.append(bar,strip,note,screen,none);web.el={url,strip,note,screen,im,keys,none};
    imeSafeEnter(url,()=>{const t=url.value.trim();if(!t)return;
      webDo('go',{url:/^https?:\/\//i.test(t)?t:/^[^\s/]+(\.[^\s/]+|:\d+)(\/\S*)?$/.test(t)?'https://'+t:'https://duckduckgo.com/?q='+encodeURIComponent(t)},true);});
    keys.onclick=e=>{const r=im.getBoundingClientRect(),k=im.naturalWidth/r.width;if(!web.tab||!im.naturalWidth)return;webDo('click',{x:Math.round((e.clientX-r.left)*k),y:Math.round((e.clientY-r.top)*k)});};
    let waiting=0;keys.addEventListener('wheel',e=>{e.preventDefault();if(waiting||Math.abs(e.deltaY)<4)return;waiting=setTimeout(()=>{waiting=0;},260);webDo('scroll',{up:e.deltaY<0});},{passive:false});
    let touch=0;keys.addEventListener('touchstart',e=>{touch=e.touches[0].clientY;},{passive:true});
    keys.addEventListener('touchend',e=>{const far=e.changedTouches[0].clientY-touch;if(Math.abs(far)>40)webDo('scroll',{up:far>0});},{passive:true});
    let pend='';const put=()=>{if(!keys.value)return;const first=!pend;pend+=keys.value;keys.value='';if(first)webDo('type',()=>{const text=pend;pend='';return {text};});};
    keys.addEventListener('input',e=>{if(!e.isComposing)put();});keys.addEventListener('compositionend',put);
    keys.addEventListener('keydown',e=>{if(e.isComposing||e.keyCode===229||e.metaKey||e.ctrlKey||e.altKey)return;
      if(e.key==='Escape'){e.stopPropagation();keys.blur();return;}
      if(/^(Enter|Tab|Backspace|Delete|Arrow(Up|Down|Left|Right)|PageUp|PageDown|Home|End)$/.test(e.key)&&!(e.key==='Tab'&&e.shiftKey)){e.preventDefault();webDo('press',{key:e.key});}});
  }
  function webPaint(){
    const {strip,screen,none,url,note}=web.el,sig=JSON.stringify([web.tabs,web.tab]);paneCount('web',web.tabs.length);screen.hidden=!web.tab;none.hidden=!!web.tab;
    if(!web.tab)note.hidden=true;
    if(strip.dataset.sig===sig)return;strip.dataset.sig=sig;strip.textContent='';strip.hidden=web.tabs.length<2&&!(web.tabs.length&&!web.tab);
    web.tabs.forEach(t=>{const w=h('span','webtab'+(t.id===web.tab?' on':'')),b=h('button',t.id===web.tab?'on':null,t.title||t.url);b.type='button';b.title=t.url;b.onclick=()=>{web.tab=t.id;web.mark='';webPaint();webLook();};
      w.append(b,toolBtn('x','關掉這個網頁',()=>webDo('close',{tab:t.id})));strip.appendChild(w);});
    const on=web.tabs.find(t=>t.id===web.tab);if(on&&document.activeElement!==url)url.value=on.url;
  }
  async function webTake(d){
    web.tabs=d.tabs;if(!d.tabs.some(t=>t.id===web.tab)&&(web.tab||!web.fresh)){const last=d.tabs[d.tabs.length-1];web.tab=last?last.id:'';web.mark='';}
    web.fresh=true;const v=d.view,{im,none}=web.el;
    if(v&&v.image){const next=new Image();next.src='data:image/png;base64,'+v.image;try{await next.decode();}catch(e){}im.src=next.src;im.alt=v.title;web.mark=v.mark;web.tab=v.id;}
    if(!d.tabs.length){const on=d.on?'1':'0';if(none.dataset.on!==on){none.dataset.on=on;none.replaceChildren(d.on?emptyNote('在上面輸入網址','網頁開在瀏覽器服務那台機器上。助理開的網頁也會出現在這裡，你們用的是同一組分頁；要登入的網站請自己登入，助理不填密碼。')
      :emptyNote('還沒有設定瀏覽器服務','管理者在xharness.toml的[tools]寫上browser，填瀏覽器服務的網址，重新啟動後就能在這裡看網頁，助理也能上網查資料。'));}}
    webPaint();
  }
  async function webLook(){
    if(web.busy||document.hidden||gateOn||!panelOpen()||rvTab!=='web')return;
    const turn=web.turn,at=web.tab;
    try{const d=await api('/api/browse'+(conv?'/'+conv+'?'+new URLSearchParams({tab:at,mark:web.mark}):''));
      if(turn!==web.turn||web.busy||at!==web.tab)return;web.el.note.hidden=true;await webTake(d);if(web.tab&&web.tab!==at)webLook();}
    catch(e){if(turn===web.turn&&web.tab){web.el.note.textContent=e.message;web.el.note.hidden=false;}}
  }
  // One at a time, in the order they were made: a click before the page it lands on.
  function webDo(action,more,opens){
    const turn=web.turn;if(!opens&&!web.tab&&action!=='close')return;
    web.busy++;web.el.screen.classList.add('busy');
    web.line=web.line.then(async()=>{
      if(turn!==web.turn)return;
      try{if(!conv)await newConversation();
        const d=await api('/api/browse/'+action+'/'+conv,{method:'POST',body:Object.assign({tab:web.tab,mark:web.mark},typeof more==='function'?more():more)});
        web.el.note.hidden=true;if(d.view)web.tab=d.view.id;if(action==='go')web.el.url.blur();await webTake(d);}
      catch(e){toast(e.message,true);}
    }).finally(()=>{web.busy--;if(!web.busy)web.el.screen.classList.remove('busy');if(action==='close')webLook();});
  }
  function webShow(){if(!web.el)webBuild();webPaint();webLook();if(!web.timer)web.timer=setInterval(webLook,2500);}
  function drawPdf(tab,body,root,path,pages){
    const near=()=>[...body.children].forEach((p,i)=>{
      if(p.dataset.asked||p.offsetTop>body.scrollTop+body.clientHeight*2||p.offsetTop+p.offsetHeight<body.scrollTop-body.clientHeight)return;
      p.dataset.asked='1';fetchBlob(workUrl('page',root,path,{n:i+1})).then(b=>{const im=h('img');im.alt=fill('第%s頁',(i+1));im.src=URL.createObjectURL(b);tab.urls.push(im.src);p.textContent='';p.appendChild(im);p.style.aspectRatio='auto';})
        .catch(e=>{p.textContent=fill('第%s頁：',(i+1))+e.message;});});
    for(let i=1;i<=pages;i++)body.appendChild(h('div','ppage',fill('第%s頁',i)));
    body.onscroll=near;requestAnimationFrame(near);
  }
  function drawBlocks(box,blocks){
    blocks.forEach(b=>{
      if(b.t==='img'){const im=h('img');im.alt='文件裡的圖片';im.src=b.src;box.appendChild(im);return;}
      if(b.t==='table'){const wrap=h('div','tablewrap'),t=h('table');b.rows.forEach(r=>{const tr=h('tr');r.forEach(c=>{if(c.joined)return;const td=h('td');if(c.span>1)td.colSpan=c.span;drawBlocks(td,c.blocks);tr.appendChild(td);});t.appendChild(tr);});
        wrap.appendChild(t);box.appendChild(wrap);return;}
      const p=h(b.t==='h'?'h'+Math.min(6,(b.level||1)+2):'p');if(b.align)p.style.textAlign=b.align;if(b.depth)p.style.marginLeft=b.depth*1.5+'em';
      if(b.mark)p.appendChild(h('span','mk',b.mark+' '));
      b.runs.forEach(r=>{const s=h('span',[r.b&&'b',r.i&&'i',r.u&&'u'].filter(Boolean).join(' ')||null,r.x);p.appendChild(s);});box.appendChild(p);});
  }
  function drawSheets(body,sheets){
    const tabs=h('div','side-tabs'),wrap=h('div','gridwrap');
    const letter=n=>{let s='';for(n++;n;n=Math.floor((n-1)/26))s=String.fromCharCode(65+(n-1)%26)+s;return s;};
    const show=i=>{
      [...tabs.children].forEach((b,j)=>b.classList.toggle('on',i===j));wrap.textContent='';
      const s=sheets[i],wide=Math.max(1,...s.rows.map(r=>r.length)),t=h('table','grid-t'),head=h('tr'),skip=new Set(),span={};
      (s.merges||[]).forEach(([r1,c1,r2,c2])=>{span[r1+','+c1]=[r2-r1+1,c2-c1+1];for(let r=r1;r<=r2;r++)for(let c=c1;c<=c2;c++)if(r!==r1||c!==c1)skip.add(r+','+c);});
      head.appendChild(h('th'));for(let c=0;c<wide;c++)head.appendChild(h('th',null,letter(c)));t.appendChild(head);
      s.rows.forEach((row,r)=>{const tr=h('tr');tr.appendChild(h('th',null,String(r+1)));
        for(let c=0;c<wide;c++){if(skip.has(r+','+c))continue;const td=h('td',null,row[c]==null?'':String(row[c])),m=span[r+','+c];if(m){td.rowSpan=m[0];td.colSpan=m[1];}
          if(/^[-+]?[\d,]*\.?\d+%?$/.test(td.textContent))td.className='num';tr.appendChild(td);}
        t.appendChild(tr);});
      wrap.appendChild(t);if(s.cut)wrap.appendChild(h('div','muted','這張工作表很大，只顯示前面的部分；要看全部請下載。'));};
    sheets.forEach((s,i)=>{const b=h('button',null,s.name||'內容');b.type='button';b.onclick=()=>show(i);tabs.appendChild(b);});
    if(sheets.length>1)body.appendChild(tabs);body.appendChild(wrap);if(sheets.length)show(0);
  }
  function drawSlides(body,d){
    const pt=s=>s*12700/d.w*100+'cqw',part=(v,all)=>v/all*100+'%';
    const lines=(box,rows)=>rows.forEach(l=>{const p=h('p');if(l.align)p.style.textAlign=l.align;p.style.fontSize=pt(l.s||18);if(l.mark)p.appendChild(h('span',null,l.mark+' '));
      l.runs.forEach(r=>{const s=h('span',r.b?'b':null,r.x);s.style.fontSize=pt(r.s||18);if(r.c)s.style.color=r.c;p.appendChild(s);});if(!l.runs.length)p.appendChild(h('br'));box.appendChild(p);});
    d.slides.forEach((s,i)=>{
      const frame=h('div','slide');frame.style.aspectRatio=d.w+'/'+d.h;frame.style.background=s.back;frame.setAttribute('aria-label',fill('第%s張',(i+1)));
      s.boxes.forEach(b=>{
        const e=h('div','sbox '+(b.anchor==='ctr'?'mid':b.anchor==='b'?'low':''));Object.assign(e.style,{left:part(b.x,d.w),top:part(b.y,d.h),width:part(b.w,d.w),height:part(b.h,d.h)});
        if(b.fill)e.style.background=b.fill;if(b.round)e.style.borderRadius=b.round==='ellipse'?'50%':'1.2cqw';if(b.clip){const cut='polygon(evenodd,'+b.clip.map(p=>p[0]+'% '+p[1]+'%').join(',')+')',skin=h('div','skin');skin.style.clipPath=cut;if(b.fill)skin.style.background=b.fill;e.style.background='none';e.appendChild(skin);}
        if(b.turn)e.style.transform='rotate('+b.turn+'deg)';
        if(b.img){const im=h('img');im.alt='投影片裡的圖片';im.src=b.img;(e.querySelector('.skin')||e).appendChild(im);}
        if(b.text)lines(e,b.text);
        if(b.table){const t=h('table');b.table.forEach(r=>{const tr=h('tr');r.forEach(c=>{const td=h('td');lines(td,c);tr.appendChild(td);});t.appendChild(tr);});e.appendChild(t);}
        frame.appendChild(e);});
      const hold=h('div','slidewrap');hold.append(frame,h('div','m',fill('第%s張，共',(i+1))+d.slides.length+'張'));body.appendChild(hold);});
  }
  // What a request produced: one press opens it here, the other saves it for the program it belongs to.
  function fileRows(items){
    const card=h('div','fmade');card.appendChild(h('div','fmade-h','做好的檔案'));
    items.forEach(f=>{const row=h('div','fmade-r'),open=h('button','fmade-o'),name=f.path.split('/').pop(),save=h('button','btn sm','下載');open.type=save.type='button';
      open.title=f.path;open.append(icon('file'),h('span','p',name),h('span','m',humanSize(f.bytes)),h('span','go','開啟'));open.onclick=()=>openFile('',f.path);
      save.onclick=async()=>{save.disabled=true;try{saveBlob(await fetchBlob(workUrl('raw','',f.path)),name);}catch(e){toast('下載失敗：'+e.message,true);}save.disabled=false;};
      row.append(open,save);card.appendChild(row);});
    return card;
  }
  function fileCard(items){transcript.appendChild(fileRows(items));toBottom();}
  // A file named in a reply opens beside it.
  function linkFiles(el){
    el.querySelectorAll('code').forEach(c=>{
      if(c.closest('pre')||!/^(?!https?:)(?!\/)[^\s:*?"<>|]+\.[A-Za-z][A-Za-z0-9]{0,7}(:\d+)?$/.test(c.textContent)||!/[/\\]|\.(md|txt|docx|xlsx|pptx|pdf|html?|csv|json|toml|ya?ml|py|js|ts|css|sh|png|jpe?g|svg)(:\d+)?$/i.test(c.textContent))return;
      const path=c.textContent.replace(/:\d+$/,'').replace(/^\.\//,'');c.classList.add('flink');c.tabIndex=0;c.setAttribute('role','button');c.title='在右側開啟';
      const go=()=>openFile('',path);c.onclick=go;c.onkeydown=e=>{if(e.key==='Enter')go();};});
  }

  // ---- terminals -----------------------------------------------------------------------------------
  let xterm=null;
  function loadXterm(){
    return xterm||(xterm=new Promise((ok,bad)=>{
      const css=h('link');css.rel='stylesheet';css.href='/ui/xterm.css';const js=h('script');js.src='/ui/xterm.js';js.onload=ok;js.onerror=()=>{xterm=null;bad(new Error('終端機元件載入失敗'));};document.head.append(css,js);}));
  }
  async function openTerminal(){
    openReview('');
    try{
      const d=await api('/api/terminals');if(d.why){toast(d.why,true);return;}
      const unseen=d.items.filter(s=>s.running&&!paneOf('term:'+s.id));
      if(unseen.length){unseen.forEach(addTerminal);openReview('term:'+unseen[0].id);return;}
      const s=await api('/api/terminals/open',{method:'POST',body:{rows:24,cols:80}});addTerminal(s);openReview('term:'+s.id);
    }catch(e){toast('開不了終端機：'+e.message,true);}
  }
  function addTerminal(s){
    const el=h('div','pv pterm'),host=h('div','tscreen'),id='term:'+s.id,at='/api/terminals/'+s.id;el.hidden=true;el.appendChild(host);$('#pbody').appendChild(el);
    let term=null,source=null,after=0,over=false,sending=Promise.resolve(),pend='',shown=false,opening=0;
    const fit=()=>{
      const grid=host.querySelector('.xterm-screen');if(!term||!grid||!host.clientWidth||!grid.offsetWidth)return;
      const cols=Math.max(20,Math.floor((host.clientWidth-16)/(grid.offsetWidth/term.cols))),rows=Math.max(5,Math.floor(host.clientHeight/(grid.offsetHeight/term.rows)));
      if(cols!==term.cols||rows!==term.rows){term.resize(cols,rows);if(!over)api(at+'/resize',{method:'POST',body:{rows,cols}}).catch(()=>{});}};
    const write=text=>{if(over)return;const empty=!pend;pend+=text;
      if(empty)sending=sending.then(()=>{const text=pend;pend='';return api(at+'/write',{method:'POST',body:{text}});}).catch(e=>toast(e.message,true));};
    const listen=async()=>{
      const turn=++opening;let url=at+'?after='+after;
      try{if(token)url+='&ticket='+encodeURIComponent((await api('/api/tickets',{method:'POST'})).ticket);}catch(e){return;}
      if(!shown||over||turn!==opening)return;
      const es=source=new EventSource(url);
      es.onmessage=e=>{const d=JSON.parse(e.data);after=d.at;const text=atob(d.data),bytes=new Uint8Array(text.length);for(let i=0;i<text.length;i++)bytes[i]=text.charCodeAt(i);term.write(bytes);
        if('code' in d){over=true;es.close();term.write('\r\n\x1b[2m這個終端機已經結束，可以關閉這個分頁。\x1b[0m\r\n');}};
      es.onerror=()=>{es.close();if(source===es&&shown&&!over)setTimeout(()=>{if(source===es&&shown)listen();},2000);};};
    ptabs.push({id,title:s.name,icon:'term',el,
      show:async()=>{
        if(shown)return;shown=true;
        try{await loadXterm();}catch(e){shown=false;toast(e.message,true);return;}
        if(!term){term=new Terminal({fontFamily:getComputedStyle(document.documentElement).getPropertyValue('--mono'),fontSize:14,scrollback:5000,
            theme:{background:'#0d1922',foreground:'#dbe4ea',cursor:'#e0484f'}});term.open(host);term.onData(write);}
        fit();term.focus();listen();},
      sized:fit,hide:()=>{shown=false;if(source){source.close();source=null;}},
      close:()=>{over=true;if(term)term.dispose();api(at+'/close',{method:'POST',body:{}}).catch(()=>{});}});
  }

  // ---- speaking and being read to ----------------------------------------------------------------------
  let voice={},rec=null,reading=null;
  async function loadVoice(){try{voice=(await api('/api/speech')).offered;}catch(e){voice={};}$('#btn-mic').hidden=!voice.listen;}
  async function toWav(blob){
    const ctx=new AudioContext(),sound=await ctx.decodeAudioData(await blob.arrayBuffer());ctx.close();
    const off=new OfflineAudioContext(1,Math.max(1,Math.ceil(sound.duration*16000)),16000),src=off.createBufferSource();src.buffer=sound;src.connect(off.destination);src.start();
    const wave=(await off.startRendering()).getChannelData(0),out=new DataView(new ArrayBuffer(44+wave.length*2)),word=(at,s)=>[...s].forEach((c,i)=>out.setUint8(at+i,c.charCodeAt(0)));
    word(0,'RIFF');out.setUint32(4,36+wave.length*2,true);word(8,'WAVEfmt ');out.setUint32(16,16,true);out.setUint16(20,1,true);out.setUint16(22,1,true);
    out.setUint32(24,16000,true);out.setUint32(28,32000,true);out.setUint16(32,2,true);out.setUint16(34,16,true);word(36,'data');out.setUint32(40,wave.length*2,true);
    wave.forEach((v,i)=>out.setInt16(44+i*2,Math.max(-1,Math.min(1,v))*32767,true));
    return new Blob([out.buffer],{type:'audio/wav'});
  }
  // The bars are the sound itself, read straight off the stream; with motion turned off they are not drawn.
  function drawWave(canvas,sound){
    const look=sound.context.createAnalyser(),g=canvas.getContext('2d'),bars=canvas.classList.contains('small')?14:56;
    look.fftSize=256;look.smoothingTimeConstant=.75;sound.connect(look);
    const level=new Uint8Array(look.frequencyBinCount),color=getComputedStyle(canvas).color;let frame=0;
    const draw=()=>{
      frame=requestAnimationFrame(draw);look.getByteFrequencyData(level);
      const w=canvas.width=canvas.clientWidth*devicePixelRatio,t=canvas.height=canvas.clientHeight*devicePixelRatio,step=w/bars,half=bars/2;
      g.fillStyle=color;
      for(let i=0;i<bars;i++){
        const far=Math.abs(i+.5-half)/half,tall=Math.max(step*.5,level[2+Math.floor(far*46)]/255*(1-far*.45)*t);
        g.beginPath();g.roundRect(i*step+step*.25,(t-tall)/2,step*.5,tall,step*.25);g.fill();}};
    if(!calm.matches)draw();
    return ()=>{cancelAnimationFrame(frame);look.disconnect();};
  }
  function micLook(state){const b=$('#btn-mic');b.classList.toggle('rec',state==='rec');b.disabled=state==='busy';b.title=state==='rec'?'說完了':'用說的';b.setAttribute('aria-label',b.title);
    hint.textContent=state==='rec'?'正在聽，說完再按一次麥克風。':state==='busy'?'正在轉成文字…':'';}
  async function dictate(){
    if(rec){rec.stop();return;}
    if(!navigator.mediaDevices){toast('瀏覽器只在https網站開放麥克風。請改用https網址，或請管理者到「管理」換上憑證。',true);return;}
    let mic;try{mic=await navigator.mediaDevices.getUserMedia({audio:true});}catch(e){toast(e.name==='NotAllowedError'?'瀏覽器沒有允許使用麥克風，請在網址列左邊的設定打開。':'找不到可以用的麥克風。',true);return;}
    const parts=[],ears=new AudioContext(),wave=h('canvas','wave');wave.setAttribute('aria-hidden','true');input.after(wave);
    const stopWave=drawWave(wave,ears.createMediaStreamSource(mic));rec=new MediaRecorder(mic);rec.ondataavailable=e=>parts.push(e.data);
    const limit=setTimeout(()=>rec&&rec.stop(),120000);
    rec.onstop=async()=>{
      clearTimeout(limit);stopWave();wave.remove();ears.close();mic.getTracks().forEach(t=>t.stop());const kind=rec.mimeType;rec=null;micLook('busy');
      try{const wav=await toWav(new Blob(parts,{type:kind})),answer=await fetchBlob('/api/speech/listen',{method:'POST',body:wav,headers:{'Content-Type':'audio/wav'}});
        const text=JSON.parse(await answer.text()).text;if(text){input.setRangeText(text,input.selectionStart,input.selectionEnd,'end');autosize();}else toast('沒有聽到說話的聲音，請再說一次。');}
      catch(e){toast('聽不出來：'+e.message,true);}
      micLook('');input.focus();};
    rec.start();micLook('rec');
  }
  $('#btn-mic').onclick=dictate;
  function spoken(el){const c=el.cloneNode(true);c.querySelectorAll('pre,table').forEach(x=>x.remove());c.querySelectorAll('p,li,h3,h4,h5,h6').forEach(x=>x.append('\n'));
    const out=[];(c.textContent.match(/[^。！？!?\n]+[。！？!?\n]*/g)||[]).forEach(s=>{for(s=s.trim();s;s=s.slice(300)){const t=s.slice(0,300),last=out.length-1;if(last>=0&&out[last].length+t.length<200)out[last]+=t;else out.push(t);}});return out;}
  const sayPart=text=>fetchBlob('/api/speech/speak',{method:'POST',body:JSON.stringify({text}),headers:{'Content-Type':'application/json'}});
  function stopReading(){if(!reading)return;const r=reading;reading=null;r.sound.pause();r.look(false);if(r.hush)r.hush();if(r.end)r.end();}
  // Routing the sound through a context that has not started would mute it, so the wave waits for that.
  async function showVoice(r){
    const ctx=new AudioContext();await Promise.race([ctx.resume(),new Promise(ok=>setTimeout(ok,300))]);
    if(ctx.state!=='running'||reading!==r){ctx.close();return;}
    const wave=h('canvas','wave small'),from=ctx.createMediaElementSource(r.sound);wave.setAttribute('aria-hidden','true');
    from.connect(ctx.destination);r.button.after(wave);const stop=drawWave(wave,from);
    r.hush=()=>{stop();wave.remove();ctx.close();};
  }
  async function readAloud(el,button){
    const again=reading&&reading.button===button;stopReading();if(again)return;
    const parts=spoken(el);if(!parts.length){toast('這則回覆沒有可以唸的文字。');return;}
    const look=on=>{button.classList.toggle('on',on);button.title=on?'停止朗讀':'唸給我聽';button.setAttribute('aria-label',button.title);};
    const mine=reading={button,look,sound:new Audio(),end:null,hush:null};look(true);showVoice(mine);
    try{
      let next=sayPart(parts[0]);
      for(let i=0;i<parts.length&&reading===mine;i++){
        const url=URL.createObjectURL(await next);if(i+1<parts.length){next=sayPart(parts[i+1]);next.catch(()=>{});}
        if(reading===mine){mine.sound.src=url;await new Promise((ok,bad)=>{mine.end=ok;mine.sound.onended=ok;mine.sound.onerror=()=>bad(new Error('這段聲音播不出來'));mine.sound.play().catch(bad);});}
        URL.revokeObjectURL(url);}
    }catch(e){if(reading===mine)toast('唸不出來：'+e.message,true);}
    if(reading===mine)stopReading();
  }
  const SPEECH={listen:{name:'把說話轉成文字',why:'輸入框會出現麥克風。',url:'http://speech-server:8978/v1',option:'語言代碼',hint:'例如zh；留白由模型自己判斷。'},
    speak:{name:'把回覆唸出來',why:'每則回覆下面會出現朗讀鈕。',url:'http://speech-server:8979/v1',option:'聲音名稱',hint:'照服務的說明填，例如female；留白用預設。'}};
  async function loadSpeechAdmin(){
    const box=$('#spk-list');let d;try{d=await api('/api/speech');}catch(e){box.textContent=e.message;return;}
    box.textContent='';voice=d.offered;$('#btn-mic').hidden=!voice.listen;setFacts({speech:Object.values(d.offered).filter(Boolean).length});
    Object.entries(SPEECH).forEach(([part,about])=>{
      const set=d.set[part],form=h('form','chform'),row=mcpFormRow(form);form.autocomplete='off';
      const head=h('h3',null,about.name);form.append(head,h('div','m',set?'使用中。'+(set.outside?'這是外部服務，聲音與文字會離開這台伺服器。':'服務在內部網路，內容不會外流。'):'還沒設定。設定後'+about.why));
      const field=(props)=>Object.assign(h('input','field'),{spellcheck:false},props);
      const url=row('服務網址',field({id:'spk-'+part+'-url',value:set?set.url:'',placeholder:about.url,inputMode:'url'}),'支援OpenAI格式的語音服務，通常以/v1結尾。');
      const model=row('模型名稱',field({id:'spk-'+part+'-model',value:set?set.model:''}));
      const option=row(about.option,field({id:'spk-'+part+'-option',value:set&&set.option||''}),about.hint);
      const key=row('金鑰',field({id:'spk-'+part+'-key',type:'password',autocomplete:'new-password',placeholder:set&&set.has_key?'已保存；要換才填':'服務需要才填'}),'加密後保存，之後不會再顯示。');
      const ca=row('對方的CA憑證',Object.assign(h('textarea','field'),{id:'spk-'+part+'-ca',rows:2,placeholder:set&&set.has_ca?'已保存；要換才貼':'對方用自建CA的憑證時，貼上PEM內容'}));
      const acts=h('div','acts'),save=h('button','btn primary','儲存');save.type='submit';
      if(set){const off=h('button','btn quiet','停用');off.type='button';off.onclick=async()=>{if(!await askConfirm('停用「'+about.name+'」？','同仁就不能再用；設定與金鑰會一起刪除。','停用'))return;
          try{await api('/api/speech/remove',{method:'POST',body:{part}});toast('已停用');loadSpeechAdmin();}catch(e){toast(e.message,true);}};acts.appendChild(off);
        if(part==='speak'){const t=h('button','btn','試聽');t.type='button';t.onclick=()=>{const p=h('div');p.textContent='你好，這是朗讀的聲音。';const b=h('button');readAloud(p,b);};acts.appendChild(t);}}
      acts.appendChild(save);form.appendChild(acts);imeGuard([url,model,option,key]);
      form.onsubmit=async e=>{e.preventDefault();save.disabled=true;
        try{await api('/api/speech/save',{method:'POST',body:{part,url:url.value,model:model.value,option:option.value,key:key.value,ca:ca.value}});toast('已儲存，同仁重新整理後就能用');await loadSpeechAdmin();}
        catch(err){toast(err.message,true);save.disabled=false;}};
      box.appendChild(form);});
  }

  // ---- signing a phone in, and the devices already signed in -------------------------------------------
  // Only the buttons close it: a click that lands outside must not end a pairing half way.
  function sheet(title,onClose){
    const back=h('div','dlg-back on popdlg'),box=h('div','dlg'),head=h('div','sheet-h'),body=h('div','sheet-b');box.setAttribute('role','dialog');box.setAttribute('aria-modal','true');box.setAttribute('aria-label',title);
    const close=()=>{back.remove();document.removeEventListener('keydown',esc,true);if(onClose)onClose();},esc=e=>{if(e.key==='Escape'&&!$('#dlg').classList.contains('on')){e.stopPropagation();close();}};
    head.append(h('h3',null,title),toolBtn('x','關閉',close));box.append(head,body);back.appendChild(box);document.body.appendChild(back);document.addEventListener('keydown',esc,true);head.querySelector('button').focus();
    return {body,close};
  }
  function qrPicture(rows){
    const n=rows.length,ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');let d='';
    rows.forEach((r,y)=>[...r].forEach((c,x)=>{if(c==='1')d+='M'+(x+4)+' '+(y+4)+'h1v1h-1z';}));
    svg.setAttribute('viewBox','0 0 '+(n+8)+' '+(n+8));svg.setAttribute('class','qr');svg.setAttribute('role','img');svg.setAttribute('aria-label','用手機相機掃描的條碼');path.setAttribute('d',d);svg.appendChild(path);return svg;
  }
  function pairPhone(){
    let timer=0,last='',mode='';const s=sheet('在手機上開啟',()=>clearInterval(timer)),box=s.body,local=/^(localhost|127\.|\[::1\])/.test(location.host);
    const view=h('div','pairv'),form=h('form','pairf'),where=Object.assign(h('input','field'),{id:'pair-base',value:local?'':location.origin,placeholder:'https://xharness.example.com:3080',inputMode:'url',spellcheck:false}),go=h('button','btn','更新條碼');
    go.type='submit';const label=h('label',null,'手機連得到的網址');label.htmlFor='pair-base';form.append(label,where,go);box.append(view,form);imeGuard([where]);
    const say=(title,text)=>{view.textContent='';view.appendChild(emptyNote(title,text));};
    const start=async()=>{
      clearInterval(timer);last='';
      try{const d=await api('/api/pair/start',{method:'POST',body:{base:where.value.trim()}});view.textContent='';view.append(qrPicture(d.rows),h('div','m','用手機的相機掃描，再回到這裡按「允許」。'),h('div','m left'));mode='wait';}
      catch(e){say('現在不能配對',e.message);return;}
      timer=setInterval(look,1500);};
    const look=async()=>{
      let d;try{d=await api('/api/pair/state');}catch(e){return;}
      if(d.state==='waiting'){const left=view.querySelector('.left');if(left)left.textContent='條碼'+d.seconds+'秒後失效';return;}
      if(d.state===last)return;last=d.state;
      if(d.state==='asking'){mode='ask';view.textContent='';const acts=h('div','acts'),no=h('button','btn quiet','拒絕'),yes=h('button','btn primary','允許');
        const say2=async allow=>{yes.disabled=no.disabled=true;try{await api('/api/pair/decide',{method:'POST',body:{allow}});}catch(e){toast(e.message,true);}if(!allow)s.close();};no.onclick=()=>say2(false);yes.onclick=()=>say2(true);acts.append(no,yes);
        view.append(emptyNote('「'+d.device+'」要用你的帳號登入','確認這是你手上的手機再允許；允許後，它能做你能做的所有事。'),acts);yes.focus();}
      else{clearInterval(timer);if(d.state==='done')say('「'+d.device+'」已經登入','之後可以在頭像選單「已登入的裝置」把它登出。');else if(mode!=='ask')say('條碼已經失效','按「更新條碼」再掃一次。');}};
    form.onsubmit=e=>{e.preventDefault();start();};
    if(local)say('先填手機連得到的網址','你現在用的是只有這台電腦打得開的網址。請填這台伺服器在公司網路上的位址。');else start();
  }
  async function signedIn(){
    const s=sheet('已登入的裝置');
    const draw=async()=>{
      let d;try{d=(await api('/api/devices')).devices;}catch(e){s.body.textContent=e.message;return;}
      s.body.textContent='';
      d.forEach(x=>{const row=h('div','row'),t=h('span','rn');t.append(h('b',null,x.device||'沒有記下名稱的裝置'),h('span','m',x.since?'登入於'+tpe(x.since*1000):'較早以前登入'));row.appendChild(t);
        if(x.this)row.appendChild(h('span','pill idle','這一台'));
        else{const b=h('button','btn sm','登出');b.onclick=async()=>{b.disabled=true;try{await api('/api/devices/sign-out',{method:'POST',body:{id:x.id}});toast('已登出');}catch(e){toast(e.message,true);}draw();};row.appendChild(b);}
        s.body.appendChild(row);});};
    draw();
  }
  const otherLang=document.documentElement.lang==='en'?['','中文']:['en','English'];
  const switchLang=()=>{document.cookie='xh-lang='+otherLang[0]+';path=/;SameSite=Lax;max-age='+(otherLang[0]?31536000:0)+(location.protocol==='https:'?';Secure':'');location.reload();};
  document.querySelectorAll('[data-other-lang]').forEach(x=>{x.textContent=otherLang[1];x.lang=otherLang[0]||'zh-Hant';});
  $('#btn-lang').onclick=$('#gate [data-other-lang]').onclick=switchLang;
  $('#btn-pair').onclick=()=>{whoMenu.classList.remove('open');pairPhone();};
  $('#btn-devices').onclick=()=>{whoMenu.classList.remove('open');signedIn();};
  // This page, opened on the phone by the code it scanned.
  async function phoneSide(code){
    const back=h('div','gate on phone'),card=h('div','card'),title=h('h2',null,'等待允許'),text=h('p',null,'請到電腦上按「允許」，這支手機就會登入。');card.append(title,text);back.appendChild(card);document.body.appendChild(back);
    const stop=why=>{title.textContent='沒有登入';text.textContent=why;const b=h('button','btn','改用帳號登入');b.onclick=()=>back.remove();card.appendChild(b);};
    const ask=async(path,body)=>{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-XHarness-Client':'1'},body:JSON.stringify(body)}),d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||'HTTP '+r.status);return d;};
    try{
      const {claim}=await ask('/api/pair/claim',{code});
      for(;;){const d=await ask('/api/pair/collect',{claim});if(d.token){token=d.token;saveToken();location.reload();return;}await new Promise(ok=>setTimeout(ok,1500));}
    }catch(e){stop(e.message);}
  }

  // ---- code review -----------------------------------------------------------------------------------------
  const FG_LISTS={review:'等我審',mine:'我開的',involved:'跟我有關'},FG_STATE={open:'進行中',draft:'草稿',merged:'已合併',closed:'已關閉'},FG_CHECK={ok:'通過',bad:'沒過',wait:'進行中'};
  let fg={hosts:null,which:'review',items:[],at:null,change:null,file:'',tab:'talk'};
  const fgKey=at=>[at.host,at.repo,at.number].join(' '),readJson=(key,none)=>{try{return JSON.parse(readLS(key))||none;}catch(e){return none;}};
  const drafts=()=>readJson('xh-fg-drafts',{}),fgDrafts=()=>drafts()[fgKey(fg.at)]||[];
  function keepDrafts(at,list){const all=drafts();if(list.length)all[fgKey(at)]=list;else delete all[fgKey(at)];writeLS('xh-fg-drafts',JSON.stringify(all));}
  const fgWhere=()=>({host:fg.at.host,repo:fg.at.repo,number:fg.at.number});
  async function countReviews(){try{const d=await api('/api/forge');if(d.hosts.some(x=>x.login))setFacts({reviews:(await api('/api/forge/list?which=review')).items.length});}catch(e){}}
  async function openForge(){
    try{const d=await api('/api/forge');fg.hosts=d.hosts;fg.admin=d.admin;}catch(e){$('#fg-side').textContent=e.message;return;}
    if(!fg.hosts.some(x=>x.login)){fg.items=[];fgForm(true);drawFgSide();drawFgMain();return;}
    drawFgSide(true);if(!fg.change)drawFgMain();await fgList();
  }
  async function fgList(){
    const which=fg.which;let d;try{d=await api('/api/forge/list?which='+which);}catch(e){toast(e.message,true);return;}
    if(which!==fg.which)return;
    fg.items=d.items;if(which==='review')setFacts({reviews:d.items.length});
    drawFgSide();d.failed.forEach(f=>toast(f.host+'：'+f.why,true));
  }
  function drawFgSide(busy){
    const box=$('#fg-side');box.textContent='';if(!fg.hosts.some(x=>x.login)){box.hidden=true;return;}box.hidden=false;
    const seg=h('div','seg');Object.entries(FG_LISTS).forEach(([k,t])=>{const b=h('button',k===fg.which?'on':null,t);b.type='button';b.onclick=()=>{fg.which=k;drawFgSide(true);fgList();};seg.appendChild(b);});box.appendChild(seg);
    const list=h('div','fgitems');box.appendChild(list);
    if(busy){list.appendChild(h('div','muted','讀取中…'));return;}
    if(!fg.items.length)list.appendChild(emptyNote(fg.which==='review'?'沒有等你審的變更':'這裡沒有變更','有人指定你審閱時會出現在這裡。'));
    fg.items.forEach(x=>{const b=h('button','fgitem'+(fg.at&&fgKey(fg.at)===fgKey(x)?' on':''));b.type='button';const n=(drafts()[fgKey(x)]||[]).length;
      b.append(h('b',null,x.title),h('span','m',x.repo+' #'+x.number+'・'+x.author+(x.updated?'・'+ago(Date.parse(x.updated)/1000):'')));if(n)b.appendChild(h('span','pill waiting',n+'則草稿'));
      b.onclick=()=>fgOpen(x);list.appendChild(b);});
  }
  async function fgOpen(at,tab){
    fg.at={host:at.host,repo:at.repo,number:at.number};fg.change=null;fg.file='';fg.tab=tab||'talk';const key=fgKey(at);drawFgSide();$('#fg-main').textContent='';$('#fg-main').appendChild(h('div','muted','讀取中…'));
    try{const d=await api('/api/forge/change?'+new URLSearchParams(fgWhere()));if(fgKey(fg.at)!==key)return;fg.change=d;drawFgMain();if(innerWidth<1100)$('#fg-main').scrollIntoView();}
    catch(e){if(fgKey(fg.at)===key){$('#fg-main').textContent='';$('#fg-main').appendChild(emptyNote('讀不到這個變更',e.message));}}
  }
  function noteEl(n){const el=h('div','fgnote'),b=h('div','m-ai');b.appendChild(md(n.body));el.append(h('div','m',n.who+(n.at?'・'+ago(Date.parse(n.at)/1000):'')),b);return el;}
  function threadEl(t){
    const el=h('div','fgthread');if(t.path&&fg.tab==='talk'){const go=h('button','linkbtn',t.path+(t.line?':'+t.line:''));go.type='button';go.onclick=()=>{fg.file=t.path;fg.tab='files';drawFgMain();};el.appendChild(go);}
    if(t.verdict)el.appendChild(h('span','pill '+(t.verdict==='核准'?'idle':t.verdict==='要求修改'?'waiting':''),t.verdict));if(t.stale)el.appendChild(h('span','pill','程式後來改過'));
    t.notes.filter(n=>n.body||!t.verdict).forEach(n=>el.appendChild(noteEl(n)));if(!t.notes.some(n=>n.body)&&t.verdict)el.appendChild(h('div','m',t.notes[0].who));
    if(t.id){const b=h('button','linkbtn','回覆');b.type='button';b.onclick=()=>{b.hidden=true;el.appendChild(noteBox('寫回覆…','送出回覆',async body=>{await api('/api/forge/reply',{method:'POST',body:{...fgWhere(),thread:t.id,body}});toast('已回覆');fgOpen(fg.at,fg.tab);},()=>{b.hidden=false;}));};el.appendChild(b);}
    return el;
  }
  function noteBox(ask,word,save,cancel,text){
    const el=h('div','fgbox'),t=Object.assign(h('textarea','field'),{rows:3,placeholder:ask,value:text||''}),acts=h('div','acts'),no=h('button','btn sm quiet','取消'),ok=h('button','btn sm primary',word);t.setAttribute('aria-label',ask);
    no.type=ok.type='button';no.onclick=()=>{el.remove();cancel&&cancel();};ok.onclick=async()=>{const body=t.value.trim();if(!body){t.focus();return;}ok.disabled=true;try{await save(body);}catch(e){toast(e.message,true);ok.disabled=false;}};
    acts.append(no,ok);el.append(t,acts);setTimeout(()=>t.focus());return el;
  }
  function drawFgMain(){
    const box=$('#fg-main'),top=box.scrollTop;box.textContent='';const c=fg.change;
    if(!fg.hosts||!fg.hosts.some(x=>x.login)){box.hidden=true;return;}box.hidden=false;
    if(!c){box.appendChild(emptyNote('從左邊選一個變更','可以看每個檔案的差異、在某一行留言，也可以先請助理看過一遍。'));return;}
    const head=h('div','fghead'),t=h('div','tt'),acts=h('div','fgacts');
    t.append(h('h2',null,c.title),h('div','m',fg.at.repo+' #'+fg.at.number+'・'+c.author+'・'+c.from+' → '+c.to));head.append(h('span','pill '+(c.state==='open'?'idle':c.state==='draft'?'waiting':''),FG_STATE[c.state]||c.state),t);
    const link=h('a','btn sm','在主機上開啟');link.href=c.url;link.target='_blank';link.rel='noopener noreferrer';
    const ai=h('button','btn sm','請助理先審');ai.type='button';ai.onclick=()=>fgAssist(ai);acts.append(link,ai);
    if(c.state==='open'||c.state==='draft'){const say=h('button','btn sm primary','送出審閱'+(fgDrafts().length?'（'+fgDrafts().length+'則留言）':''));say.type='button';say.onclick=()=>fgVerdict();acts.appendChild(say);
      const m=h('button','btn sm','合併');m.type='button';m.disabled=!c.can_merge;m.title=c.can_merge?'合併到'+c.to:c.why||'現在不能合併';m.onclick=fgMerge;acts.appendChild(m);}
    box.append(head,acts);if(!c.can_merge&&c.why&&c.state==='open')box.appendChild(h('div','m',c.why));
    const added=c.files.reduce((n,f)=>n+f.added,0),removed=c.files.reduce((n,f)=>n+f.removed,0),seg=h('div','seg fgseg');
    [['talk','說明與留言'],['files','檔案（'+c.files.length+'）']].forEach(([k,w])=>{const b=h('button',fg.tab===k?'on':null,w);b.type='button';b.onclick=()=>{fg.tab=k;drawFgMain();};seg.appendChild(b);});
    const line=h('div','pv-bar');line.append(seg,delta(added,removed));box.appendChild(line);
    if(fg.tab==='talk'){
      if(c.checks.length){const ck=h('div','fgchecks');c.checks.forEach(x=>{const s=h(x.url?'a':'span','pill '+({ok:'idle',bad:'error',wait:'waiting'}[x.state]||''),x.name+'・'+(FG_CHECK[x.state]||'略過'));if(x.url){s.href=x.url;s.target='_blank';s.rel='noopener noreferrer';}ck.appendChild(s);});box.appendChild(ck);}
      const about=h('div','m-ai fgbody');about.appendChild(c.body?md(c.body):h('p','m','作者沒有寫說明。'));box.appendChild(about);c.threads.forEach(x=>box.appendChild(threadEl(x)));
    }else{
      const f=c.files.find(x=>x.path===fg.file)||c.files[0];
      if(!f)box.appendChild(emptyNote('沒有檔案變更',''));
      else{fg.file=f.path;const pick=h('select','modelsel'),mine=fgDrafts();pick.setAttribute('aria-label','選一個檔案');
        c.files.forEach(x=>{const o=h('option',null,x.path+'  +'+x.added+' −'+x.removed+(mine.some(d=>d.path===x.path)?'・有草稿':''));o.value=x.path;pick.appendChild(o);});pick.value=f.path;pick.onchange=()=>{fg.file=pick.value;drawFgMain();};
        line.append(h('span','grow'),diffTools(drawFgMain));const fl=h('div','pv-bar');fl.append(pick,h('span','m','點行號就能留言'));box.appendChild(fl);
        const rows=diffRows(f.lines,{pick:(row,at)=>{const side=row.k==='-'?'old':'new',lineNo=row[side];if(at.nextElementSibling&&at.nextElementSibling.classList.contains('fgbox'))return;
            at.after(noteBox(fill('對第%s行留言，先存成草稿…',lineNo),'存成草稿',async body=>{keepDrafts(fg.at,fgDrafts().concat({path:f.path,line:lineNo,side,body}));drawFgMain();drawFgSide();}));},
          below:row=>{const side=row.k==='-'?'old':'new',here=x=>x.path===f.path&&x.side===side&&x.line===row[side],old=c.threads.filter(here),own=mine.filter(here);if(!old.length&&!own.length)return null;
            const el=h('div','fgunder');old.forEach(x=>el.appendChild(threadEl(x)));own.forEach(d=>el.appendChild(draftEl(d)));return el;}});
        box.appendChild(rows);if(f.cut)box.appendChild(h('div','muted','這個檔案太大或不是文字，完整內容請到主機上看。'));}
    }
    box.scrollTop=top;
  }
  function draftEl(d){
    const el=h('div','fgthread draft'),body=h('div','m-ai');body.appendChild(md(d.body));el.append(h('span','pill waiting','草稿'),body);
    const drop=()=>keepDrafts(fg.at,fgDrafts().filter(x=>!(x.path===d.path&&x.line===d.line&&x.side===d.side&&x.body===d.body)));
    const ed=h('button','linkbtn','修改'),rm=h('button','linkbtn','刪除');ed.type=rm.type='button';rm.onclick=()=>{drop();drawFgMain();drawFgSide();};
    ed.onclick=()=>el.replaceWith(noteBox('修改留言','存成草稿',async text=>{drop();keepDrafts(fg.at,fgDrafts().concat({...d,body:text}));drawFgMain();},drawFgMain,d.body));el.append(ed,rm);return el;
  }
  function fgVerdict(){
    const s=sheet('送出審閱'),form=h('form'),pick=h('div','fgpick'),c=fg.change,own=c.me===c.author;let verdict='comment';form.autocomplete='off';
    [['comment','只留言'],['approve','核准'],['change','要求修改']].filter(([k])=>c.verdicts.includes(k)).forEach(([k,t])=>{const l=h('label','fp-i'),r=h('input');r.type='radio';r.name='fg-verdict';r.checked=k===verdict;r.disabled=own&&k!=='comment';r.onchange=()=>{verdict=k;};l.append(r,h('span',null,t));pick.appendChild(l);});
    const text=Object.assign(h('textarea','field'),{rows:4,placeholder:'整體意見（選填）'});text.setAttribute('aria-label','整體意見');const n=fgDrafts().length,acts=h('div','acts'),go=h('button','btn primary','送到主機');go.type='submit';acts.appendChild(go);
    form.append(pick,...(own?[h('p','m','這是你自己開的變更，主機只收留言。')]:[]),text,h('p','m',n?n+'則草稿留言會一起送出，以你的帳號署名。':'會以你的帳號署名。'),acts);s.body.appendChild(form);
    form.onsubmit=async e=>{e.preventDefault();go.disabled=true;try{await api('/api/forge/review',{method:'POST',body:{...fgWhere(),verdict,body:text.value,comments:fgDrafts(),head:c.head}});keepDrafts(fg.at,[]);s.close();toast('已送出');fgOpen(fg.at);fgList();}catch(err){toast(err.message,true);go.disabled=false;}};
  }
  function fgMerge(){
    const s=sheet('合併到'+fg.change.to),pick=h('select','field'),acts=h('div','acts'),go=h('button','btn primary','合併');pick.setAttribute('aria-label','合併方式');
    [['merge','保留每個commit，加一個合併commit'],['squash','壓成一個commit'],['rebase','接在最後面，不留合併commit']].forEach(([k,t])=>{const o=h('option',null,t);o.value=k;pick.appendChild(o);});
    acts.appendChild(go);s.body.append(h('p',null,'「'+fg.change.title+'」會合併進'+fg.change.to+'，以你的帳號執行，不能在這裡復原。'),pick,acts);
    go.onclick=async()=>{go.disabled=true;try{await api('/api/forge/merge',{method:'POST',body:{...fgWhere(),method:pick.value,head:fg.change.head}});s.close();toast('已合併');fgOpen(fg.at);fgList();}catch(e){toast(e.message,true);go.disabled=false;}};
  }
  const fgChats=()=>readJson('xh-fg-chats',{});
  function linkChat(key,at){const all=fgChats();all[key]=at;writeLS('xh-fg-chats',JSON.stringify(Object.fromEntries(Object.entries(all).slice(-50))));}
  const fgOfChat=()=>{const all=fgChats();return all[convSession]||all['live:'+conv];};
  async function fgAssist(button){
    button.disabled=true;const at=fgWhere(),c=fg.change;
    try{const {path}=await api('/api/forge/brief',{method:'POST',body:at});newChat('');
      input.value='請審閱「'+c.title+'」（'+at.repo+' #'+at.number+'）。說明與完整差異在'+path+'，請用read工具讀取。\n\n找會出錯、有資安疑慮或會影響使用者的地方，不必講排版。每一條意見單獨一行，用「檔案:行號 意見」開頭，行號用差異裡新檔案的行號；沒有問題就直接說沒有。';
      await send();if(conv){linkChat('live:'+conv,at);if(convSession)linkChat(convSession,at);}}
    catch(e){toast('交不出去：'+e.message,true);}finally{button.disabled=false;}
  }
  async function fgBring(text){
    const at=fgOfChat();if(!at)return;
    try{const {comments}=await api('/api/forge/findings',{method:'POST',body:{...at,text}}),had=drafts()[fgKey(at)]||[],fresh=comments.filter(c=>!had.some(d=>d.path===c.path&&d.line===c.line&&d.body===c.body));
      if(!comments.length){toast('這則回覆裡沒有對得上差異的「檔案:行號」。');return;}
      keepDrafts(at,had.concat(fresh));showView('forge');await fgOpen(at,'files');if(fresh.length){fg.file=fresh[0].path;drawFgMain();}toast('帶回'+fresh.length+'則草稿，看過再送出');}
    catch(e){toast(e.message,true);}
  }
  $('#fg-hosts').onclick=()=>fgForm($('#fg-form').hidden);
  function fgForm(open){
    const box=$('#fg-form');box.hidden=!open;box.textContent='';if(!open)return;
    const first=!fg.hosts.some(x=>x.login),card=h('div','chform');card.append(h('h3',null,first?'先登入程式碼主機':'主機與登入'),h('p','m','每個人貼自己的權杖，審閱與留言都記在本人名下。權杖加密後保存，不會再顯示。'));
    fg.hosts.forEach(x=>{
      const row=h('div','fghost'),t=h('span','rn');t.append(h('b',null,x.label),h('span','m',x.url));row.appendChild(t);
      if(x.login){row.appendChild(h('span','pill idle','以'+x.login+'登入'));const out=h('button','btn sm quiet','登出');out.type='button';out.onclick=()=>act('sign-out',{host:x.id},'已登出');row.appendChild(out);}
      else{const f=h('form','fgtoken'),key=Object.assign(h('input','field'),{type:'password',autocomplete:'new-password',placeholder:x.kind==='github'?'個人存取權杖（需要repo權限）':'個人存取權杖（需要api權限）'}),go=h('button','btn sm primary','登入');key.setAttribute('aria-label',x.label+'的權杖');go.type='submit';imeGuard([key]);f.append(key,go);f.onsubmit=e=>{e.preventDefault();go.disabled=true;act('sign-in',{host:x.id,token:key.value},'已登入').finally(()=>{go.disabled=false;});};row.appendChild(f);}
      if(fg.admin&&!x.fixed){const rm=h('button','btn sm quiet','移除');rm.type='button';rm.onclick=async()=>{if(await askConfirm('移除'+x.id+'？','大家在這台主機上保存的權杖會一起刪除。','移除'))act('host-remove',{host:x.id},'已移除');};row.appendChild(rm);}
      card.appendChild(row);});
    if(fg.admin){const more=document.createElement('details'),f=h('form'),row=mcpFormRow(f);more.className='fgmore';f.autocomplete='off';more.append(h('summary',null,'加入公司自己的GitLab或GitHub Enterprise'),f);
      const kind=row('種類',h('select','field'));[['gitlab','GitLab'],['github','GitHub Enterprise']].forEach(([k,t])=>{const o=h('option',null,t);o.value=k;kind.appendChild(o);});
      const url=row('網址',Object.assign(h('input','field'),{placeholder:'https://git.example.com',inputMode:'url',spellcheck:false})),ca=row('CA憑證',Object.assign(h('textarea','field'),{rows:2,placeholder:'用自建CA的憑證時，貼上PEM內容'}));
      const acts=h('div','acts'),go=h('button','btn primary','加入');go.type='submit';acts.appendChild(go);f.appendChild(acts);imeGuard([url]);f.onsubmit=e=>{e.preventDefault();act('host-add',{kind:kind.value,url:url.value,ca:ca.value},'已加入');};card.appendChild(more);}
    box.appendChild(card);
    async function act(what,body,done){try{await api('/api/forge/'+what,{method:'POST',body});toast(done);const d=await api('/api/forge');fg.hosts=d.hosts;const some=fg.hosts.some(x=>x.login);if(!some){fg.at=fg.change=null;fg.items=[];}fgForm(!(what==='sign-in'&&first));drawFgSide(some);drawFgMain();if(some)fgList();}catch(e){toast(e.message,true);}}
  }
