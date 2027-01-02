  // ---- read-only links to a conversation ---------------------------------------------------------------
  const twTime=s=>new Date(s*1000).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  function copyRow(label,value,secret){
    const row=h('div','copyrow'),out=h('input','field'),b=h('button','btn','複製');out.value=value;out.readOnly=true;out.setAttribute('aria-label',label);out.onfocus=()=>out.select();b.type='button';
    b.onclick=async()=>{const ok=await copyText(value);toast(ok?'已複製':'複製不了，請自己選取',!ok);};if(secret)out.autocomplete='off';
    const box=h('div');row.append(out,b);box.append(h('div','cl',label),row);return box;
  }
  function shareChat(){
    if(!convSession){toast('這段交談還沒有內容可以分享',true);return;}
    const session=convSession,s=sheet('分享這段交談'),made=h('div'),list=h('div'),days=h('div','seg'),steps=h('input'),l=h('label','tickrow'),go=h('button','btn primary','建立連結');let keep=7;
    [[1,'1天'],[7,'7天'],[30,'30天']].forEach(([n,t])=>{const b=h('button',n===keep?'on':null,t);b.type='button';b.onclick=()=>{keep=n;[...days.children].forEach(x=>x.classList.toggle('on',x===b));};days.appendChild(b);});
    steps.type='checkbox';l.append(steps,document.createTextNode('也顯示助理做了哪些步驟（只有名稱，不含內容）'));go.type='button';
    s.body.append(h('p',null,'拿到連結的人不用登入，就能看到你問的與助理答的，包含之後新增的內容。檔案、工具讀到的資料不會顯示；文字裡若有不該外流的內容，請先不要分享。'),
      h('div','cl','連結有效'),days,l,h('div','acts'),made,list);s.body.querySelector('.acts').appendChild(go);
    const draw=async()=>{let d;try{d=await api('/api/shares/'+session);}catch(e){list.textContent=e.message;return;}
      list.textContent='';if(d.links.length)list.appendChild(h('div','cl','還有效的連結'));
      d.links.forEach(x=>{const row=h('div','row'),b=h('button','btn sm','收回');b.type='button';row.append(h('span','rn',twTime(x.created)+'建立，到'+twTime(x.expires)+'為止'+(x.steps?'・含步驟名稱':'')),b);
        b.onclick=async()=>{b.disabled=true;try{await api('/api/shares/revoke',{method:'POST',body:{id:x.id}});toast('已收回，這條連結打不開了');made.textContent='';}catch(e){toast(e.message,true);}draw();};list.appendChild(row);});};
    go.onclick=async()=>{go.disabled=true;
      try{const d=await api('/api/shares/create',{method:'POST',body:{session,days:keep,steps:steps.checked}});
        made.replaceChildren(copyRow('連結只顯示這一次，請現在複製',(d.base||location.origin)+d.path));draw();}
      catch(e){toast(e.message,true);}go.disabled=false;};
    draw();
  }
  $('#btn-share').onclick=shareChat;

  // ---- what GitHub may start ------------------------------------------------------------------------------
  let trig={items:[],events:[],base:''};
  const TRIG_STATE={started:['done','已開始工作'],skipped:['','沒有動作'],failed:['failed','沒有開始'],ping:['idle','連線測試成功']};
  const trigUrl=id=>(trig.base||location.origin)+'/api/hooks/github/'+id;
  async function renderTriggers(){
    let d;try{d=await api('/api/triggers');}catch(e){toast(e.message,true);return;}
    const sig=JSON.stringify(d);setFacts({triggers:d.items.filter(x=>x.enabled).length});if(sig===trig.sig)return;
    trig=Object.assign(d,{sig});const box=$('#trig-list'),open=new Set([...box.querySelectorAll('details[open]')].map(x=>x.dataset.id));box.textContent='';
    if(!d.items.length){box.appendChild(emptyNote('還沒有觸發規則','例如：有人開議題就先查原因、合併請求開了就先看一遍、GitHub Actions沒通過就找出哪裡壞掉。按「新增規則」開始。'));return;}
    d.items.forEach(x=>box.appendChild(trigCard(x,open.has(x.id))));
  }
  function trigCard(x,open){
    const c=h('div','chcard trig'),top=h('div','trig-h'),acts=h('div','acts'),log=h('details');
    top.append(h('b',null,x.name),h('span','pill '+(x.enabled?'done':'stopped'),x.enabled?'使用中':'已停用'));
    const btn=(t,f)=>{const b=h('button','btn sm',t);b.type='button';b.onclick=f;acts.appendChild(b);};
    const act=async(action,done)=>{try{const d=await api('/api/triggers/'+action,{method:'POST',body:{id:x.id}});if(done)toast(done);if(d.secret)trigSetup(x.id,d.secret);}catch(e){toast(e.message,true);}renderTriggers();};
    btn('修改',()=>trigForm(x));btn('GitHub設定',()=>trigSetup(x.id,''));btn(x.enabled?'停用':'啟用',()=>act(x.enabled?'off':'on'));
    btn('刪除',async()=>{if(await askConfirm(fill('刪除「%s」？',x.name),'之後GitHub送來的事件不會再開始工作。已經開的交談會留著。GitHub那邊的Webhook要自己刪。','刪除'))act('delete','已刪除');});
    log.dataset.id=x.id;log.open=open;log.appendChild(h('summary',null,x.recent.length?fill('最近收到的事件（%s）',x.recent.length):'還沒有收到事件'));
    x.recent.forEach(r=>{const st=TRIG_STATE[r.state]||['',r.state],row=h('div','row'),t=h('span','rn');
      t.append(h('b',null,(r.number?'#'+r.number+' ':'')+(r.title||r.event)),h('span','m',twTime(r.at)+'・'+r.event+(r.by?'・'+r.by:'')+(r.reason?'・'+r.reason:'')));row.append(t,h('span','pill '+st[0],st[1]));
      if(r.session){const b=h('button','btn sm','打開交談');b.type='button';b.onclick=async()=>{showView('chat');try{await openById(null,r.session);}catch(e){toast(e.message,true);}};row.appendChild(b);}
      log.appendChild(row);});
    c.append(top,h('div','m',x.repo+'・'+x.events.map(id=>(trig.events.find(e=>e.id===id)||{label:id}).label).join('、')+(x.match?'・'+fill('要有「%s」',x.match):'')),h('div','trig-p',x.prompt),acts,log);return c;
  }
  // The secret is shown once, right when it is made; later only the address and a way to make a new one.
  function trigSetup(id,secret){
    const s=sheet('在GitHub加上Webhook'),row=trig.items.find(x=>x.id===id),ol=h('ol'),repo=row&&row.repo;
    [repo?fill('到GitHub的%s，打開Settings → Webhooks → Add webhook。',repo):'到GitHub儲存庫，打開Settings → Webhooks → Add webhook。','把下面的網址與密鑰貼到Payload URL與Secret，Content type選application/json。',
      '事件選Let me select individual events，勾下面列出的項目，按Add webhook。','回到這一頁，「最近收到的事件」出現「連線測試成功」就接好了。'].forEach(t=>ol.appendChild(h('li',null,t)));
    s.body.append(ol,copyRow('Payload URL',trigUrl(id)));
    if(secret)s.body.append(copyRow('Secret（只顯示這一次，請現在複製）',secret,true));
    else{const b=h('button','btn','產生新的密鑰');b.type='button';b.onclick=async()=>{if(!await askConfirm('產生新的密鑰？','舊的密鑰馬上失效，要到GitHub換成新的，事件才收得到。','產生'))return;
      try{const d=await api('/api/triggers/renew',{method:'POST',body:{id}});s.close();trigSetup(id,d.secret);}catch(e){toast(e.message,true);}};s.body.append(h('div','cl','密鑰已經加密保存，不能再看一次'),b);}
    if(row)s.body.append(h('div','cl','要勾的事件'),h('p',null,[...new Set(row.events.map(e=>(trig.events.find(k=>k.id===e)||{}).github))].join('、')));
    if(/^https?:\/\/(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(trigUrl(id)))s.body.append(h('p','cutnote','這是內部網路的網址，GitHub連不到。請管理者在xharness.toml的[web]設定public_url，填GitHub連得到的https網址，並讓防火牆放行這條路徑。'));
  }
  function trigForm(x){
    const f=$('#trig-form');f.textContent='';const box=h('form','rform trigf'),err=h('div','err'),acts=h('div','acts'),picks=h('div','gpick'),cancel=h('button','btn','取消'),ok=h('button','btn primary',x?'儲存':'新增');
    const line=(label,el,hint)=>{const l=h('label');l.append(h('span','cl',label),el);if(hint)l.appendChild(h('span','m',hint));return l;};
    const text=(v,ph)=>{const i=h('input','field');i.value=v||'';i.placeholder=ph;i.autocomplete='off';return i;};
    const name=text(x&&x.name,'例：先看新的合併請求'),repo=text(x&&x.repo,'擁有者/名稱'),match=text(x&&x.match,'例：@xharness'),prompt=h('textarea','field');prompt.rows=4;prompt.maxLength=4000;prompt.value=x?x.prompt:'';prompt.placeholder='例：讀這個議題，找出最可能的原因與要改的檔案，寫成一段可以直接貼回去的說明。';
    const boxes=trig.events.map(e=>{const l=h('label'),c=h('input');c.type='checkbox';c.value=e.id;c.checked=!!(x&&x.events.includes(e.id));l.append(c,document.createTextNode(e.label));picks.appendChild(l);return c;});
    const model=h('select','field'),access=h('select','field'),opt=(sel,v,t)=>{const o=h('option',null,t);o.value=v;sel.appendChild(o);};
    opt(model,'','預設模型');models.providers.forEach(p=>opt(model,p.name,p.name+'・'+p.model));opt(access,'','照預設');meta.access_modes.forEach(m=>opt(access,m,accessLabel(m)));model.value=(x&&x.provider)||'';access.value=(x&&x.access)||'';
    const any=h('input'),al=h('label','tickrow');any.type='checkbox';any.checked=!!(x&&x.anyone);al.append(any,document.createTextNode('儲存庫成員以外的人也能觸發（公開儲存庫請小心，任何人寫的內容都會交給助理）'));
    const ev=h('div');ev.append(h('span','cl','發生什麼事時'),picks);const two=h('div','two'),two2=h('div','two');two.append(line('名稱',name),line('儲存庫',repo));two2.append(line('模型',model),line('做事前要不要先問你',access));
    cancel.type='button';cancel.onclick=()=>{f.textContent='';};acts.append(cancel,ok);
    box.append(h('h2',null,x?'修改規則':'新增規則'),two,ev,line('收到後要做什麼',prompt),line('只在內容有這段文字時才做（可不填）',match),two2,al,err,acts);imeGuard([name,repo,match]);
    box.onsubmit=async e=>{e.preventDefault();ok.disabled=true;err.textContent='';
      try{const d=await api('/api/triggers/save',{method:'POST',body:{id:x?x.id:'',name:name.value,repo:repo.value,events:boxes.filter(c=>c.checked).map(c=>c.value),prompt:prompt.value,match:match.value,provider:model.value,access:access.value,anyone:any.checked,enabled:!x||x.enabled}});
        f.textContent='';await renderTriggers();if(d.secret)trigSetup(d.id,d.secret);else toast('已儲存');}
      catch(e){err.textContent=e.message;}ok.disabled=false;};
    f.appendChild(box);name.focus();
  }
  $('#trig-add').onclick=()=>trigForm(null);
