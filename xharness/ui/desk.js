  // ---- motion: numbers that roll, a lens that slides, lists that move to their new place --------------
  const SPRING=getComputedStyle(root).getPropertyValue('--spring').trim()||'ease-out';
  const still=()=>calm.matches||document.hidden;
  function roll(el,to){
    const goal=String(to);if(el.dataset.v===goal)return;
    const from=Number(el.dataset.v||0),end=Number(goal);el.dataset.v=goal;
    if(!Number.isFinite(from)||!Number.isFinite(end)||still()){el.textContent=Number.isFinite(end)?fmtNum(end):goal;return;}
    const began=performance.now();
    const step=now=>{
      if(el.dataset.v!==goal)return;
      const p=Math.min(1,Math.max(0,(now-began)/600));
      el.textContent=fmtNum(Math.round(from+(end-from)*(1-(1-p)**3)));
      if(p<1)requestAnimationFrame(step);};
    requestAnimationFrame(step);
  }
  const lensOn=new WeakMap(),lensFit=new ResizeObserver(all=>all.forEach(x=>lens(x.target,lensOn.get(x.target))));
  function lens(box,el){
    lensOn.set(box,el);
    let l=box.querySelector(':scope>.lens');
    if(!l){l=h(box.tagName==='OL'?'li':'span','lens');l.setAttribute('aria-hidden','true');box.prepend(l);lensFit.observe(box);}
    l.hidden=!el;if(!el||!el.offsetWidth)return;
    l.style.width=el.offsetWidth+'px';l.style.height=el.offsetHeight+'px';
    l.style.transform='translate('+el.offsetLeft+'px,'+el.offsetTop+'px)';
    if(!l.classList.contains('live'))requestAnimationFrame(()=>requestAnimationFrame(()=>l.classList.add('live')));
  }
  function segment(box,choices,value,pick){
    const sig=JSON.stringify([choices,value]);if(box.dataset.sig===sig)return;
    const same=box.dataset.sig&&JSON.stringify(JSON.parse(box.dataset.sig)[0])===JSON.stringify(choices);box.dataset.sig=sig;
    if(!same){
      box.querySelectorAll('button').forEach(b=>b.remove());
      choices.forEach(([v,label,why])=>{const b=h('button',null,label);b.type='button';b.dataset.v=v;if(why)b.title=why;box.appendChild(b);});}
    box.querySelectorAll('button').forEach(b=>{
      const on=b.dataset.v===value;b.classList.toggle('on',on);b.setAttribute('aria-pressed',String(on));b.onclick=()=>pick(b.dataset.v);
      if(on)lens(box,b);});
  }
  // Nodes are kept by key, so a poll repaints only what changed; one that lands elsewhere slides there.
  function slide(box,items,keyOf,make,paint){
    const old=new Map([...box.children].map(n=>[n.dataset.key,n])),from=new Map([...old].map(([k,n])=>[k,n.getBoundingClientRect()]));
    const next=items.map(x=>{const k=keyOf(x);let n=old.get(k);if(!n){n=make(x);n.dataset.key=k;}if(paint)paint(n,x);return n;});
    if(next.length===box.children.length&&next.every((n,i)=>box.children[i]===n))return;
    box.replaceChildren(...next);
    if(still()||!from.size)return;
    next.forEach(n=>{const a=from.get(n.dataset.key),b=n.getBoundingClientRect();
      if(!a)n.animate([{opacity:0,transform:'scale(.85)'},{opacity:1,transform:'none'}],{duration:420,easing:SPRING});
      else if(a.left!==b.left||a.top!==b.top)n.animate([{transform:'translate('+(a.left-b.left)+'px,'+(a.top-b.top)+'px)'},{transform:'none'}],{duration:560,easing:SPRING});});
  }
  document.addEventListener('pointermove',e=>{
    const c=e.target.closest&&e.target.closest('.gcard');if(!c)return;
    const b=c.getBoundingClientRect();c.style.setProperty('--mx',e.clientX-b.left+'px');c.style.setProperty('--my',e.clientY-b.top+'px');},{passive:true});

  // Light bends at a pane's edge: a displacement map drawn to the pane's own size. Only Chromium applies
  // an SVG filter to a backdrop; elsewhere the pane keeps its plain blur.
  function bendEdge(el,n){
    const w=el.offsetWidth,t=el.offsetHeight;if(!w||!t||innerWidth<1024){el.style.backdropFilter='';return;}
    const canvas=document.createElement('canvas');canvas.width=w;canvas.height=t;
    const g=canvas.getContext('2d'),map=g.createImageData(w,t),r=Math.min(parseFloat(getComputedStyle(el).borderRadius)||0,w/2,t/2),rim=20;
    for(let y=0;y<t;y++)for(let x=0;x<w;x++){
      const px=x+.5-w/2,py=y+.5-t/2,qx=Math.abs(px)-w/2+r,qy=Math.abs(py)-t/2+r,ax=Math.max(qx,0),ay=Math.max(qy,0),len=Math.hypot(ax,ay);
      const depth=r-len-Math.min(Math.max(qx,qy),0),bend=depth<rim?(1-Math.max(0,depth)/rim)**2:0,at=(y*w+x)*4;
      const nx=len?ax/len:+(qx>qy),ny=len?ay/len:+(qx<=qy);
      map.data[at]=128-127*bend*nx*Math.sign(px);map.data[at+1]=128-127*bend*ny*Math.sign(py);map.data[at+2]=128;map.data[at+3]=255;}
    g.putImageData(map,0,0);
    const id='lq-'+n,before=document.getElementById(id);if(before)before.remove();
    const f=document.createElementNS('http://www.w3.org/2000/svg','filter'),size='x="0" y="0" width="'+w+'" height="'+t+'"';
    f.id=id;f.setAttribute('color-interpolation-filters','sRGB');f.setAttribute('filterUnits','userSpaceOnUse');
    Object.entries({x:0,y:0,width:w,height:t}).forEach(([k,v])=>f.setAttribute(k,v));
    f.innerHTML='<feImage href="'+canvas.toDataURL()+'" '+size+' result="m"/><feDisplacementMap in="SourceGraphic" in2="m" scale="44" xChannelSelector="R" yChannelSelector="G"/>';
    $('#lq-defs').appendChild(f);el.style.backdropFilter='blur(12px) url(#'+id+') saturate(1.7) brightness(var(--lift))';
  }
  if(navigator.userAgentData&&navigator.userAgentData.brands.some(b=>b.brand==='Chromium'))
    document.querySelectorAll('[data-lq]').forEach((el,i)=>{let wait=0;
      // The map is cut to one size: until it is redrawn, the plain blur covers the whole pane.
      new ResizeObserver(()=>{el.style.backdropFilter='';clearTimeout(wait);wait=setTimeout(()=>bendEdge(el,i),160);}).observe(el);});

  // ---- what the desk and the board both read --------------------------------------------------------
  const JOB_HUES=['blue','violet','cyan','amber','pink','green'];
  let week=null,weekSig='',liveAt=0,wasRunning=null,dayQuota=null,pickWait='',pickRun='',weekUnit='tasks',nowView='who',boardScope='all';
  const justSeen=new Map();   // what was ticked moments ago, until a poll that started earlier can no longer undo it
  const hueOf=name=>'var(--c-'+JOB_HUES[[...String(name)].reduce((n,c)=>n+c.codePointAt(0),0)%JOB_HUES.length]+')';
  const waitKey=x=>x.kind+':'+x.conv+':'+x.id;
  const workOf=it=>it.conv&&deskSeen?deskSeen.work.find(w=>w.conv===it.conv):null;
  const stopwatch=s=>{s=Math.max(0,Math.floor(s));const two=n=>String(n).padStart(2,'0');return (s>=3600?Math.floor(s/3600)+':'+two(Math.floor(s%3600/60)):Math.floor(s/60))+':'+two(s%60);};
  const clockOf=c=>stopwatch((c.elapsed||0)+(Date.now()-liveAt)/1000);
  const runningNow=()=>liveConvs.filter(c=>c.running).sort((a,b)=>(a.state==='waiting')-(b.state==='waiting'));
  function jobTitle(it){const w=workOf(it);return (w&&w.request)||(it.chat.kind==='assistant'&&it.title)||plainText(it.last)||chatName(it);}
  function jobTag(it){
    const name=it.chat.kind==='group'||it.chat.kind==='colleague'?chatName(it):it.chat.kind==='channel'?'外部頻道':'助理';
    const t=h('span','gtag');t.style.setProperty('--c',hueOf(name));t.append(h('i'),h('span',null,name));return t;
  }
  const jobFace=it=>it.chat.kind==='group'?groupAvatar(it.members||[]):avatar(it.colleague&&it.colleague.avatar,34);
  function progress(el,part,all){const v=(all?part/all*100:0)+'%';if(el.style.getPropertyValue('--v')!==v)el.style.setProperty('--v',v);}
  function lanes(){
    const done=week?week.done:{},since=Date.now()/1000-7*86400,out={ask:[],run:[],review:[],done:[]};
    chatData.items.forEach(it=>{
      if(!it.session)return;
      const mark=justSeen.get(it.session);
      if(mark){if(Date.now()-mark.at>8000)justSeen.delete(it.session);else it.unread=!mark.seen;}
      if(it.pending)out.ask.push(it);
      else if(it.state!=='idle')out.run.push(it);
      else if(!done[it.session])return;
      else if(it.unread)out.review.push(it);
      else if(done[it.session]>since)out.done.push(it);});
    return out;
  }
  async function loadWeek(){
    const sig=new Date(Date.now()+288e5).toISOString().slice(0,10)+chatData.items.filter(it=>it.session&&it.state==='idle').map(it=>it.session+Math.round(it.time)).join();
    if(week&&sig===weekSig)return;
    try{week=await api('/api/desk/finished');weekSig=sig;}catch(e){}
  }
  async function renderDesk(){
    let d;try{[d]=await Promise.all([api('/api/desk'),loadWeek()]);}catch(e){return;}
    deskSeen=d;setDeskBadge(d.waiting.length);paintWork();
  }
  function paintWork(){
    if(!deskSeen)return;
    if(view==='desk')paintDesk();else if(view==='board')paintBoard();
    paintBell();
  }
  // Called after every poll of the chats: say which work just ended, unless the person is looking at it.
  function workMoved(){
    const now=new Map(runningNow().map(c=>[c.id,c]));
    if(wasRunning)wasRunning.forEach((c,id)=>{
      const it=!now.has(id)&&chatData.items.find(x=>x.conv===id);
      if(!it||(view==='chat'&&conv===id))return;
      const name=jobTitle(it);say(fill('「%s」做完了',name.length>11?name.slice(0,10)+'…':name),'去看',()=>openChat(it));});
    wasRunning=now;paintWork();paintIsle();
  }
  async function setSeen(it,seen,quiet){
    const put=v=>{it.unread=!v;justSeen.set(it.session,{seen:v,at:Date.now()});paintWork();};
    put(seen);
    try{await api('/api/chats/seen',{method:'POST',body:{session:it.session,seen}});}
    catch(e){put(!seen);toast('沒有存起來：'+e.message,true);return;}
    if(!quiet)say(seen?'已驗收':'放回等你驗收','復原',()=>setSeen(it,!seen,true));
  }
  function tickBox(it){
    const c=h('button','gck');c.type='button';c.setAttribute('role','checkbox');c.appendChild(icon('check'));
    c.onclick=e=>{e.stopPropagation();setSeen(it,it.unread);};return c;
  }
  function paintTick(c,it){c.setAttribute('aria-checked',String(!it.unread));c.setAttribute('aria-label',fill('驗收通過：%s',jobTitle(it)));}
  function nothing(title,text,label,act){
    const n=h('div','gnone');n.append(h('b',null,title),h('span',null,text));
    if(label){const b=h('button','btn sm',label);b.type='button';b.onclick=act;n.appendChild(b);}
    return n;
  }
  function gaps(box,key,make){if(box.dataset.gap!==key){box.dataset.gap=key;box.replaceChildren(make());}}
  function paintList(box,items,empty,draw){
    if(!items.length){gaps(box,'1',empty);return;}
    if(box.dataset.gap){delete box.dataset.gap;box.replaceChildren();}
    draw();
  }

  // ---- the desk -------------------------------------------------------------------------------------
  function deskEmpty(){
    const d=h('div','dempty');d.append(h('h3',null,'還沒有進行中的工作'),h('p',null,'調度台是你指揮群組做事的地方，照這四步開始：'));
    const ol=h('div','dsteps');[['準備同事','到「團隊」新增幾位同事，每位只負責一件事。'],['開群組','選一位組長，帶這幾位組員。'],
      ['交代工作','在群組說要做什麼，組長拆開分給組員同時做。'],
      ['判斷例外','規則沒寫到的狀況會來「等你判斷」；勾「記成規則」，下次就照辦。']].forEach(([t,x],i)=>{
        const st=h('div','dstep');st.style.setProperty('--c','var(--sp-'+(i+1)+')');st.append(h('span','dn',String(i+1)),h('b',null,t),h('span',null,x));ol.appendChild(st);});
    const a=h('div','acts'),m=h('button','btn primary','準備同事'),g=h('button','btn','開群組'),n=h('button','btn','交代一件事');
    g.onclick=()=>openGroupForm();m.onclick=()=>{loadMates();showView('team');};n.onclick=()=>newConversation();
    a.append(m,g,n);d.append(ol,a);return d;
  }
  function paintDesk(){
    const L=lanes(),wait=deskSeen.waiting,hour=new Date(Date.now()+288e5).getUTCHours(),name=me&&me.display;
    const hello=hour<11?'早安':hour<18?'午安':'晚安';setText($('#desk-hi'),name?hello+'，'+name:hello);
    setText($('#desk-sub'),new Date().toLocaleDateString('zh-TW',{timeZone:'Asia/Taipei',month:'long',day:'numeric',weekday:'long'})+'・'+
      (wait.length?fill('%s件等你判斷',wait.length):'沒有等你判斷的事')+'，'+fill('%s件進行中',L.run.length));
    const fresh=railFacts.groups===0&&!chatData.items.some(it=>it.session),start=$('#desk-start');
    if(fresh!==!!start.firstChild)start.replaceChildren(...(fresh?[deskEmpty()]:[]));
    deskTiles();paintToday(L);paintWait(wait);paintRun();paintTodo(L);paintWeek();paintTeams();paintPeople();
  }
  function deskTiles(){
    if(!deskSeen||view!=='desk')return;
    const L=lanes(),n=deskSeen.waiting.length;
    heroTiles($('#desk-tiles'),[{icon:'bell',hue:'red',n,label:'等你判斷',hot:n>0},
      {icon:'work',hue:'blue',n:L.run.length,label:'進行中',go:()=>showView('board')},
      {icon:'flag',hue:'orange',n:week?L.review.length:'—',label:'等你驗收',go:()=>showView('board')},
      {icon:'done',hue:'green',n:week?week.days[6].tasks:'—',label:'今天做完'}]);
  }
  const RING_R=[74,56,38];
  function paintToday(L){
    const midnight=week?Date.parse(week.days[6].day+'T00:00:00+08:00')/1000:0,today=it=>week&&week.done[it.session]>=midnight;
    const ok=L.done.filter(today).length,all=ok+L.review.filter(today).length;
    const parts=deskSeen.work.reduce((n,w)=>[n[0]+(w.counts.done||0),n[1]+w.total],[0,0]);
    const rows=[['pink','驗收',all?ok+' / '+all:'還沒有',all?ok/all:0],['green','組員交回',parts[1]?parts[0]+' / '+parts[1]:'還沒有',parts[1]?parts[0]/parts[1]:0]];
    if(dayQuota)rows.push(['cyan','今日配額',Math.round(dayQuota.used/dayQuota.limit*100)+'%',dayQuota.used/dayQuota.limit]);
    const svg=$('#desk-rings'),list=$('#desk-legend');
    if(list.children.length!==rows.length){
      svg.innerHTML=rows.map((x,i)=>{const c='cx="84" cy="84" r="'+RING_R[i]+'"',round=2*Math.PI*RING_R[i];
        return '<g style="--c:var(--c-'+x[0]+')"><circle class="bg" '+c+'/><circle class="fg" '+c+' stroke-dasharray="'+round+'" stroke-dashoffset="'+round+'"/></g>';}).join('');
      list.replaceChildren(...rows.map(x=>{const li=h('li'),s=h('small');s.style.setProperty('--c','var(--c-'+x[0]+')');s.append(h('i'),document.createTextNode(x[1]));li.append(s,h('b'));return li;}));
      void svg.getBoundingClientRect();}
    rows.forEach((x,i)=>{setText(list.children[i].lastChild,x[2]);
      const arc=svg.children[i].lastChild,share=Math.min(1,x[3]);
      arc.style.opacity=share?1:0;arc.style.strokeDashoffset=2*Math.PI*RING_R[i]*(1-share);});
  }
  // Every waiting card stays in the page and only the chosen one shows, so switching never loses what was typed.
  function paintWait(wait){
    const count=$('#desk-waitn'),box=$('#desk-wait');roll(count,wait.length);count.classList.toggle('hot',wait.length>0);
    if(!wait.some(x=>waitKey(x)===pickWait))pickWait=wait.length?waitKey(wait[0]):'';
    const sent=()=>{const c=box.querySelector(':scope>.dcard:not([hidden])');
      if(c&&!still())c.animate([{opacity:1,transform:'none'},{opacity:0,transform:'translateX(70px) rotate(3deg) scale(.95)'}],{duration:260,easing:'ease-in',fill:'forwards'});
      setTimeout(renderDesk,250);};
    syncKeyed(box,wait,waitKey,x=>PKIND[x.kind]?planTodo(x):decideCard(x,x.conv,sent),()=>nothing('都判斷完了','組員遇到規則沒寫到的狀況，會出現在這裡。'));
    [...box.children].forEach(c=>{c.hidden=c.dataset.key!=='_empty'&&c.dataset.key!==pickWait;});
    syncSig($('#desk-queue'),wait.filter(x=>waitKey(x)!==pickWait),waitKey,x=>waitText(x),x=>{
      const li=h('li'),b=h('button');b.type='button';b.append(h('b',null,waitText(x)),h('span',null,x.title));
      b.onclick=()=>{pickWait=waitKey(x);paintWait(deskSeen.waiting);};li.appendChild(b);return li;});
  }
  function waitText(x){return x.kind==='approval'?plainText(x.summary):x.question||x.text||PKIND[x.kind]||x.title;}
  function paintRun(){
    const runs=runningNow(),box=$('#desk-run'),log=$('#desk-log'),seg=$('#run-mode'),c=runs.find(x=>x.id===pickRun)||runs[0];
    pickRun=c?c.id:'';seg.hidden=!c;
    if(!c){log.replaceChildren();delete log.dataset.sig;gaps(box,'1',()=>nothing('現在沒有在跑的工作','交代一件事，這裡會開始計時。','交代一件事',()=>newConversation()));delete box.dataset.sig;return;}
    delete box.dataset.gap;
    const title=x=>{const it=chatData.items.find(y=>y.conv===x.id);return it?jobTitle(it):x.title||x.preview||'交談';};
    const sig=JSON.stringify([runs.map(x=>[x.id,title(x)]),c.id]);
    if(box.dataset.sig!==sig){
      box.dataset.sig=sig;
      const row=h('div','grun'),dial=h('div','dial'),tx=h('div','grun-t'),acts=h('div','grow2'),see=h('button','btn sm','看過程'),halt=h('button','btn sm','停止');
      dial.innerHTML='<svg viewBox="0 0 116 116" aria-hidden="true"><circle cx="58" cy="58" r="53"/><circle cx="58" cy="58" r="53" stroke-dasharray="333"/></svg>';
      dial.append(h('b'),h('small'));see.type=halt.type='button';
      see.onclick=()=>openById(c.id,c.session);halt.onclick=()=>stopWork(c.id,title(c));
      if(runs.length>1){const pick=h('select');pick.setAttribute('aria-label','看哪一件工作');
        runs.forEach(x=>{const o=h('option',null,title(x));o.value=x.id;pick.appendChild(o);});pick.value=c.id;
        pick.onchange=()=>{pickRun=pick.value;paintRun();};tx.appendChild(pick);}
      else tx.appendChild(h('b',null,title(c)));
      acts.append(see,halt);tx.appendChild(acts);row.append(dial,tx);box.replaceChildren(row);}
    const dial=box.querySelector('.dial'),n=c.work_counts||{},total=c.work.length,back=(n.done||0)+(n.failed||0);
    dial.classList.toggle('any',!total&&c.state==='running');
    dial.querySelector('circle+circle').style.strokeDashoffset=333*(1-(total?Math.max(.02,back/total):.25));
    setText(dial.querySelector('b'),clockOf(c));setText(dial.querySelector('small'),c.state==='waiting'?'等你回答':total?fill('交回%s件',back+'/'+total):'執行中');
    const modes=(meta.access_modes||[]).filter(m=>accessLabel(m)!=='全部放行'||m===c.access);seg.hidden=modes.length<2;
    segment(seg,modes.map(m=>[m,accessLabel(m),(ACCESS_TEXT[m]||[])[1]]),c.access,async m=>{
      try{await api('/api/conversations/'+c.id+'/access',{method:'POST',body:{mode:m}});c.access=m;paintRun();toast(ACCESS_TEXT[m][1]);}
      catch(e){toast('沒有改成功：'+e.message,true);}});
    drawPieces(log,c.work.slice(-4));
  }
  function drawPieces(box,pieces){
    const sig=JSON.stringify(pieces.map(w=>[w.id,w.state]));if(box.dataset.sig===sig)return;box.dataset.sig=sig;
    box.replaceChildren(...pieces.map(w=>{const li=h('li',w.state),t=h('span',null,(w.who?w.who+'：':'')+w.task);t.title=w.task;li.appendChild(t);return li;}));
  }
  async function stopWork(id,title){
    if(!await askConfirm('停止這件工作？',title,'停止'))return;
    try{await api('/api/conversations/'+id+'/stop',{method:'POST',body:{}});toast('已要求停止');refreshTasks();}catch(e){toast('停止失敗：'+e.message,true);}
  }
  function paintTodo(L){
    const box=$('#desk-todo'),rows=L.review.concat(L.done).slice(0,5);
    paintList(box,rows,()=>nothing(week?'沒有等你驗收的工作':'讀取中','工作做完後會排在這裡，等你看過。'),()=>slide(box,rows,it=>it.session,it=>{
      const li=h('li'),m=h('button','gm'),b=h('b'),line=h('span','gmeta');m.type='button';line.append(jobTag(it),h('span'));
      m.append(b,line);m.onclick=()=>openWork(it);li.append(tickBox(it),m,jobFace(it));return li;},
      (li,it)=>{li.classList.toggle('done',!it.unread);paintTick(li.firstChild,it);setText(li.querySelector('.gm b'),jobTitle(it));setText(li.querySelector('.gmeta').lastChild,ago(week.done[it.session]));}));
  }
  const short=new Intl.NumberFormat('zh-TW',{notation:'compact',maximumFractionDigits:1});
  function paintWeek(){
    segment($('#week-unit'),[['tasks','件數'],['tokens','用量']],weekUnit,v=>{weekUnit=v;paintWeek();});
    if(!week)return;
    const box=$('#week-bars'),pick=rows=>rows.map(d=>d[weekUnit]),v=pick(week.days),top=Math.max(1,...v)*1.18,sum=a=>a.reduce((x,y)=>x+y,0),before=sum(pick(week.before));
    if(!box.children.length){week.days.forEach((d,i)=>{const c=h('div',i===6?'today':null),s=h('span');s.append(h('i'),h('em'));c.append(s,h('small'));box.appendChild(c);});void box.offsetWidth;}
    week.days.forEach((d,i)=>{const c=box.children[i],share=v[i]/top*100+'%',day=i===6?'今天':new Date(d.day+'T00:00:00+08:00').toLocaleDateString('zh-TW',{timeZone:'Asia/Taipei',weekday:'short'});
      if(c.style.getPropertyValue('--h')!==share)c.style.setProperty('--h',share);
      setText(c.querySelector('em'),weekUnit==='tasks'?String(v[i]):short.format(v[i]));setText(c.lastChild,day);});
    const total=sum(v);if(weekUnit==='tasks')roll($('#week-sum'),total);else{delete $('#week-sum').dataset.v;setText($('#week-sum'),short.format(total));}
    setText($('#week-note'),weekUnit==='tasks'?fill('件做完，前7天%s件',before):fill('token，前7天%s',short.format(before)));
  }
  function paintTeams(){
    const box=$('#desk-teams'),rows=chatData.items.filter(it=>it.session&&it.chat.kind==='group').slice(0,5);
    paintList(box,rows,()=>nothing('還沒有群組','選一位組長帶幾位組員，交代的事由組長拆開分下去。','開群組',()=>openGroupForm()),()=>slide(box,rows,it=>it.session,it=>{
      const b=h('button'),t=h('span'),p=h('span','gpb');b.type='button';p.style.setProperty('--c',hueOf(chatName(it)));p.appendChild(h('i'));
      t.append(h('b'),h('small'));b.append(jobFace(it),t,p,h('span','n'));b.onclick=()=>openWork(it);return b;},
      (b,it)=>{const w=workOf(it),n=w?w.counts:{},total=w?w.total:0,back=(n.done||0)+(n.failed||0);b.title=jobTitle(it);
        setText(b.querySelector('b'),jobTitle(it));
        setText(b.querySelector('small'),chatName(it)+'・'+(it.pending?'等你判斷':it.state!=='idle'?'進行中':it.unread?'等你驗收':ago(it.time)));
        progress(b.querySelector('.gpb'),back,total);setText(b.querySelector('.n'),total?back+'/'+total:'—');}));
  }
  function paintPeople(){
    segment($('#now-seg'),[['who','組員'],['feed','動態']],nowView,v=>{nowView=v;$('#desk-now').replaceChildren();paintPeople();});
    const busy={};deskSeen.work.forEach(w=>w.now.forEach(x=>{busy[x.who]=x;}));
    chatData.items.forEach(it=>{if(it.chat.kind==='colleague'&&it.state!=='idle')busy[it.chat.colleague]={state:it.pending?'waiting':'running',task:jobTitle(it)};});
    const rank={waiting:0,running:1};
    const rows=nowView==='who'?mateData.items.map(m=>{const b=busy[m.name];return {key:m.name,face:()=>avatar(m.avatar,34),name:m.name,text:b?b.task:m.description||'',state:b?b.state:'idle'};}).sort((a,b)=>(rank[a.state]??2)-(rank[b.state]??2))
      :chatData.items.filter(it=>it.session).slice(0,6).map(it=>({key:it.session,face:()=>jobFace(it),name:jobTitle(it),text:chatName(it)+'・'+ago(it.time),state:it.pending?'waiting':it.state}));
    paintList($('#desk-now'),rows,()=>nowView==='who'?nothing('還沒有同事','新增幾位同事，每位只負責一件事。','準備同事',()=>{loadMates();showView('team');}):nothing('還沒有動態','交代過的事會依時間排在這裡。'),
      ()=>slide($('#desk-now'),rows,x=>x.key,x=>{const li=h('li'),t=h('span');t.append(h('b'),h('small'));li.append(x.face(),t,h('span'));return li;},
        (li,x)=>{const t=li.children[1],p=li.lastChild;setText(t.firstChild,x.name);setText(t.lastChild,x.text);p.className='pill '+x.state;setText(p,MSTATE[x.state]);p.hidden=nowView==='feed'&&x.state==='idle';}));
  }

  // ---- the board ------------------------------------------------------------------------------------
  const LANES=[['ask','等你判斷','沒有等你判斷的事'],['run','進行中','現在沒有在跑的工作'],['review','等你驗收','沒有等你驗收的工作'],['done','已完成','7天內驗收過的會在這裡']];
  LANES.forEach(([id,name])=>{const s=h('section','col'),t=h('h2',null,name);s.dataset.c=id;t.appendChild(h('span','gcnt'+(id==='ask'?' hot':'')));s.append(t,h('ul'));$('#board-cols').appendChild(s);});
  function paintBoard(){
    segment($('#board-scope'),[['all','全部'],['group','群組'],['solo','助理與同事']],boardScope,v=>{boardScope=v;paintBoard();});
    const L=lanes(),plans=boardScope==='solo'?[]:deskSeen.waiting.filter(x=>PKIND[x.kind]);
    LANES.forEach(([id,,empty],i)=>{
      const col=$('#board-cols').children[i],box=col.lastChild,rows=L[id].filter(it=>boardScope==='all'||(it.chat.kind==='group')===(boardScope==='group')).map(it=>({key:it.session,it}));
      if(id==='ask')plans.forEach(plan=>rows.push({key:waitKey(plan),plan}));
      const count=col.querySelector('.gcnt');roll(count,rows.length);count.classList.toggle('hot',id==='ask'&&rows.length>0);
      paintList(box,rows,()=>{const li=h('li','gnone');li.appendChild(h('span',null,week?empty:'讀取中'));return li;},()=>slide(box,rows,x=>x.key,x=>x.plan?planTicket(x.plan):ticket(x.it,id),(li,x)=>{if(x.it)paintTicket(li,x.it,id);}));});
  }
  function planTicket(x){
    const li=h('li','tk'),t=h('span','gtag'),f=h('div','tkf');t.style.setProperty('--c','var(--c-amber)');t.append(h('i'),h('span',null,'行動計畫'));
    f.appendChild(h('span',null,PKIND[x.kind]));li.append(t,h('b',null,x.text||x.title),f);
    const open=()=>{if(x.plan)planSel=x.plan;planOpen=x.kind==='plan'?'':x.id;showView('plans');};
    li.tabIndex=0;li.setAttribute('role','button');li.onclick=open;li.onkeydown=e=>{if(e.key==='Enter')open();};return li;
  }
  function ticket(it,lane){
    const li=h('li','tk'),f=h('div','tkf'),p=h('span','gpb'),own=lane==='review'||lane==='done';
    p.style.setProperty('--c',hueOf(chatName(it)));p.appendChild(h('i'));f.append(h('span'),p,own?tickBox(it):jobFace(it));
    li.append(jobTag(it),h('b'),f);li.tabIndex=0;li.setAttribute('role','button');li.classList.toggle('can',own);
    li.onkeydown=e=>{if(e.key==='Enter'&&e.target===li)openWork(li.item);};
    if(own)li.onpointerdown=e=>dragTicket(e,li,lane);else li.onclick=()=>openWork(li.item);
    return li;
  }
  function paintTicket(li,it,lane){
    li.item=it;setText(li.children[1],jobTitle(it));
    const f=li.lastChild,w=workOf(it),total=lane==='run'&&w?w.total:0,back=total?(w.counts.done||0)+(w.counts.failed||0):0,tick=f.querySelector('.gck');
    setText(f.firstChild,lane==='ask'?'等你回答':total?fill('交回%s件',back+'/'+total):lane==='run'?'執行中':ago(week.done[it.session]));
    f.children[1].hidden=!total;progress(f.children[1],back,total);
    if(tick){const fresh=tick.cloneNode(true);fresh.onclick=e=>{e.stopPropagation();setSeen(it,it.unread);};tick.replaceWith(fresh);paintTick(fresh,it);}
  }
  // Only "seen or not" is the person's to change, so those two columns trade cards; the others follow the work itself.
  function dragTicket(ev,li,lane){
    if(ev.button||ev.target.closest('.gck'))return;
    const b=li.getBoundingClientRect(),dx=ev.clientX-b.left,dy=ev.clientY-b.top,cols=[...$('#board-cols').children],may=c=>c==='review'||c==='done';
    let fly=null,over=null,last=ev.clientX;
    const move=e=>{
      if(!fly){if(Math.hypot(e.clientX-ev.clientX,e.clientY-ev.clientY)<6)return;
        fly=li.cloneNode(true);fly.classList.add('fly');fly.style.width=b.width+'px';document.body.appendChild(fly);li.classList.add('ghost');cols.forEach(c=>c.classList.toggle('no',!may(c.dataset.c)));}
      fly.style.left=e.clientX-dx+'px';fly.style.top=e.clientY-dy+'px';fly.style.rotate=Math.max(-7,Math.min(7,(e.clientX-last)*.9))+'deg';last=e.clientX;
      const at=document.elementFromPoint(e.clientX,e.clientY),c=at&&at.closest('.col');
      if(c!==over){if(over)over.classList.remove('over');if(c&&may(c.dataset.c))c.classList.add('over');over=c;}};
    const end=e=>{
      ['pointermove','pointerup','pointercancel'].forEach(t=>removeEventListener(t,t==='pointermove'?move:end));
      if(!fly){if(e.type==='pointerup')openWork(li.item);return;}
      fly.remove();li.classList.remove('ghost');cols.forEach(c=>c.classList.remove('over','no'));
      const to=over&&e.type==='pointerup'?over.dataset.c:lane;if(to===lane)return;
      if(may(to))setSeen(li.item,to==='done');
      else toast(to==='ask'?'要你判斷的事由組員送來，不能自己拖進去。':'做完的工作要重做，請點開交談再交代一次。');};
    addEventListener('pointermove',move);addEventListener('pointerup',end);addEventListener('pointercancel',end);
  }

  // ---- layers: one at a time, focus goes back where it came from --------------------------------------
  let closeLayer=null;
  function layer(el,focus){
    if(closeLayer)closeLayer(true);
    const from=document.activeElement,veil=h('div','veil');
    const key=e=>{if(e.key==='Escape'&&!e.isComposing)closeLayer();};
    closeLayer=now=>{closeLayer=null;document.removeEventListener('keydown',key);veil.remove();
      if(el.classList.contains('sheet')&&!now&&!still()){el.classList.add('bye');setTimeout(()=>el.remove(),280);}else el.remove();
      if(from&&from.focus)from.focus({preventScroll:true});};
    veil.onclick=()=>closeLayer();document.addEventListener('keydown',key);el.setAttribute('role','dialog');el.setAttribute('aria-modal','true');
    document.body.append(veil,el);focus.focus({preventScroll:true});
  }
  function openWork(it){
    const s=h('aside','sheet glass'),hd=h('header'),x=h('button','iconbtn'),facts=h('div','gfacts'),acts=h('div','grow2');
    const live=liveConvs.find(c=>c.id===it.conv),pieces=live?live.work:[];
    x.type='button';x.setAttribute('aria-label','關閉');x.appendChild(icon('x'));x.onclick=()=>closeLayer();hd.append(jobTag(it),x);
    const people=it.chat.kind==='group'?peopleOf(it.chat).join('、'):it.chat.kind==='colleague'?chatName(it):'助理';
    [['負責',people],['狀態',it.pending?'等你判斷':it.state!=='idle'?'進行中':it.unread?'等你驗收':'已完成'],
      live&&live.running?['已經跑了',clockOf(live)]:['最後更新',ago(it.time)],pieces.length?['分工',fill('%s件',pieces.length)]:null].filter(Boolean)
      .forEach(([k,v])=>{const d=h('div');d.append(h('small',null,k),h('b',null,v));facts.appendChild(d);});
    s.append(hd,h('h2',null,jobTitle(it)),facts);s.setAttribute('aria-label',jobTitle(it));
    if(pieces.length){const ul=h('ul','glog');drawPieces(ul,pieces);s.append(h('h3',null,'分給組員的工作'),ul);}
    if(it.last&&it.state==='idle')s.append(h('h3',null,'最後的答覆'),h('p','said',it.last));
    const add=(cls,label,act)=>{const b=h('button','btn'+cls,label);b.type='button';b.onclick=()=>{closeLayer();act();};acts.appendChild(b);};
    if(it.pending)add(' primary','去判斷',()=>judge(it.conv));
    add(it.pending||it.unread?'':' primary','打開交談',()=>openChat(it));
    if(it.state==='idle'&&it.unread)add(' primary','驗收通過',()=>setSeen(it,true));
    if(live&&live.running)add('','停止',()=>stopWork(live.id,jobTitle(it)));
    s.appendChild(acts);layer(s,x);
  }
  function judge(id){const x=deskSeen&&deskSeen.waiting.find(w=>w.conv===id);if(x)pickWait=waitKey(x);if(view==='desk')paintWork();else showView('desk');}
  function findAnything(){
    const box=h('div','pal glass'),field=h('input'),list=h('ul');let hits=[],at=0;
    field.placeholder='搜尋頁面、交談或動作';field.setAttribute('aria-label',field.placeholder);list.setAttribute('role','listbox');
    const all=[['note','開新交談','動作',()=>newConversation()],['users','開群組','動作',()=>openGroupForm()],['eye','切換深淺色','動作',switchTheme]];
    Object.keys(AREAS).forEach(a=>{if($('#areas [data-area="'+a+'"]').hidden)return;
      AREAS[a].items.forEach(p=>{if(!p.cond||railFacts[p.cond])all.push([p.icon||'layers',p.title,AREAS[a].label,()=>go(p.id)]);});});
    chatData.items.forEach(it=>{if(it.session)all.push(['note',jobTitle(it),chatName(it),()=>openChat(it)]);});
    const mark=()=>[...list.children].forEach((li,i)=>{li.setAttribute('aria-selected',String(i===at));if(i===at)li.scrollIntoView({block:'nearest'});});
    const run=()=>{const x=hits[at];if(x){closeLayer(true);x[3]();}};
    const paint=()=>{const q=field.value.trim().toLowerCase();hits=all.filter(x=>(x[1]+' '+x[2]).toLowerCase().includes(q)).slice(0,30);at=0;
      list.replaceChildren(...(hits.length?hits.map((x,i)=>{const li=h('li');li.setAttribute('role','option');li.append(icon(x[0]),h('span',null,x[1]),h('small',null,x[2]));
        li.onclick=()=>{at=i;run();};li.onpointermove=()=>{if(at!==i){at=i;mark();}};return li;}):[h('li',null,'找不到，換個字試試')]));mark();};
    field.oninput=paint;imeSafeEnter(field,run);
    field.addEventListener('keydown',e=>{if(e.isComposing||e.keyCode===229||!hits.length||!/^Arrow(Up|Down)$/.test(e.key))return;
      e.preventDefault();at=(at+(e.key==='ArrowDown'?1:hits.length-1))%hits.length;mark();});
    box.append(field,list);paint();layer(box,field);
  }
  $('#btn-palette').onclick=findAnything;
  document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&!e.altKey&&e.key.toLowerCase()==='k'&&!gateOn){e.preventDefault();findAnything();}});

  // ---- notifications ----------------------------------------------------------------------------------
  function bellItems(){
    const wait=(deskSeen?deskSeen.waiting:[]).map(x=>['help',waitText(x),x.title,()=>{pickWait=waitKey(x);showView('desk');paintWork();}]);
    return wait.concat(lanes().review.slice(0,5).map(it=>['check',fill('「%s」做完了',jobTitle(it)),ago(week.done[it.session]),()=>openWork(it)]));
  }
  function paintBell(){$('#bell-dot').hidden=!bellItems().length;}
  $('#btn-bell').onclick=async e=>{
    e.stopPropagation();const menu=$('#bell-menu'),open=!menu.classList.contains('open');
    if(open){if(!deskSeen)await renderDesk();
      const items=bellItems().slice(0,8);
      menu.replaceChildren(...(items.length?items.map(([i,text,sub,act])=>{const b=h('button','mitem'),t=h('span','btx');b.type='button';b.setAttribute('role','menuitem');
        t.append(h('b',null,text),h('small',null,sub));b.append(icon(i),t);b.onclick=act;return b;}):[h('div','mhead','沒有新的通知')]));}
    menu.classList.toggle('open',open);$('#btn-bell').setAttribute('aria-expanded',String(open));};
  document.addEventListener('click',()=>{$('#bell-menu').classList.remove('open');$('#btn-bell').setAttribute('aria-expanded','false');});

  // ---- the status capsule ------------------------------------------------------------------------------
  const isle=$('#isle');let notice=null,noticeEnds=0;
  function shapeIsle(kind,id,node){
    if(isle.dataset.id===id)return;
    isle.dataset.id=id;isle.dataset.kind=kind;isle.replaceChildren(node);isle.classList.remove('off');isle.style.width=Math.min(node.scrollWidth,innerWidth-24)+'px';
  }
  function paintIsle(){
    if(notice){shapeIsle('say',notice.id,notice.node);return;}
    const runs=runningNow().filter(c=>!(view==='chat'&&conv===c.id)),c=runs[0];
    if(!c){isle.dataset.id='';isle.classList.add('off');isle.style.width='0';return;}
    const it=chatData.items.find(x=>x.conv===c.id),node=h('div'),see=h('button',null,c.state==='waiting'?'去判斷':'看過程');
    see.type='button';see.onclick=()=>c.state==='waiting'?judge(c.id):openById(c.id,c.session);
    node.append(h('span','spin'),h('b',null,it?jobTitle(it):c.title||c.preview||'交談'),h('time',null,clockOf(c)));
    if(runs.length>1)node.appendChild(h('span','more','+'+(runs.length-1)));
    node.appendChild(see);shapeIsle('run',[c.id,c.state,runs.length,clockOf(c).length,innerWidth<1024].join(),node);
    setText(isle.querySelector('time'),clockOf(c));
  }
  function say(text,label,act){
    const node=h('div'),ok=h('span','ok');ok.appendChild(icon('check'));node.append(ok,h('b',null,text));
    const close=()=>{notice=null;clearTimeout(noticeEnds);paintIsle();};
    if(label){const b=h('button',null,label);b.type='button';b.onclick=()=>{close();act();};node.appendChild(b);}else node.appendChild(h('span'));
    notice={id:'say'+Date.now(),node};clearTimeout(noticeEnds);noticeEnds=setTimeout(close,6000);paintIsle();
  }
  setInterval(()=>{if(!document.hidden&&!gateOn){paintIsle();const c=view==='desk'&&liveConvs.find(x=>x.id===pickRun&&x.running),b=c&&$('#desk-run .dial b');if(b)setText(b,clockOf(c));}},1000);
  document.querySelectorAll('[data-goto]').forEach(b=>{b.type='button';b.onclick=()=>showView(b.dataset.goto);});
