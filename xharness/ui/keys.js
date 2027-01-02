  // ---- keyboard shortcuts: found by name or by pressing them, and changed in place ---------------
  // Kept by the position of the key (KeyK, Slash), so a Chinese input method or another layout
  // gives the same shortcut. "Mod" is Command on a Mac and Ctrl elsewhere.
  const onMac=/Mac|iPhone|iPad/.test(navigator.platform),TAKEN=/^Mod\+(Shift\+)?Key[NTWQ]$/;
  const SHORTCUTS=[
    {id:'find',name:'搜尋頁面、交談或動作',also:'search palette',combo:'Mod+KeyK',run:()=>findAnything()},
    {id:'keys',name:'查詢與修改快捷鍵',also:'keyboard shortcuts',combo:'Mod+Slash',run:()=>showKeys()},
    {id:'new',name:'開新交談',also:'new chat',combo:'Mod+Shift+KeyO',run:()=>newConversation()},
    {id:'write',name:'回到輸入框',also:'focus message box',combo:'Mod+Shift+KeyL',run:()=>{if(view!=='chat')showView('chat');input.focus();}},
    {id:'tall',name:'展開或收起輸入框',also:'expand draft',combo:'Mod+Shift+KeyE',run:()=>{if(view==='chat')setTall(!tall);}},
    {id:'stop',name:'停止目前的任務',also:'stop',combo:'Mod+Period',run:()=>{if(view==='chat'&&running)stopTask();}},
    {id:'panel',name:'打開或收起右側欄',also:'right panel',combo:'Mod+Backslash',run:()=>{if(view==='chat')$('#btn-review').click();}},
    {id:'files',name:'看檔案',also:'files',combo:'',run:()=>{if(view==='chat')openReview('files');}},
    {id:'web',name:'開網頁',also:'browser',combo:'',run:()=>{if(view==='chat')openReview('web');}},
    {id:'side',name:'在側欄問一句',also:'side question',combo:'',run:()=>{if(view==='chat'&&conv)newSide('');}},
    {id:'plan',name:'開關計畫模式',also:'plan mode',combo:'',run:()=>{if(view==='chat')togglePlan();}},
    {id:'desk',name:'到調度台',also:'desk',combo:'',run:()=>showView('desk')},
    {id:'theme',name:'切換深淺色',also:'dark light theme',combo:'',run:()=>switchTheme()}];
  const FIXED_KEYS=[['送出訊息','Enter'],['在訊息裡換行','Shift+Enter'],['選指令','/'],['提到一個檔案','@'],['存檔（修改檔案時）','Mod+KeyS'],['關閉最上層的視窗','Escape']];
  let keySet={};try{keySet=JSON.parse(readLS('xh-keys')||'{}')||{};}catch(e){}
  const keyOf=s=>typeof keySet[s.id]==='string'?keySet[s.id]:s.combo;
  const KEYCAPS={Mod:onMac?'⌘':'Ctrl',Ctrl:onMac?'⌃':'Ctrl',Alt:onMac?'⌥':'Alt',Shift:onMac?'⇧':'Shift',Slash:'/',Backslash:'\\',Period:'.',Comma:',',Semicolon:';',Quote:'\u0027',
    BracketLeft:'[',BracketRight:']',Minus:'-',Equal:'=',Backquote:'`',Escape:'Esc',ArrowUp:'↑',ArrowDown:'↓',ArrowLeft:'←',ArrowRight:'→'};
  const keyText=combo=>combo.split('+').map(k=>KEYCAPS[k]||k.replace(/^(Key|Digit)/,'')).join(onMac?'':'+');
  function comboOf(e){
    if(/^(Control|Shift|Alt|Meta|Process|Unidentified)/.test(e.key)||!e.code)return '';
    return [(onMac?e.metaKey:e.ctrlKey)&&'Mod',(onMac?e.ctrlKey:e.metaKey)&&'Ctrl',e.altKey&&'Alt',e.shiftKey&&'Shift',e.code].filter(Boolean).join('+');
  }
  const whole=combo=>/^((Mod|Ctrl|Alt)\+|F\d)/.test(combo);
  function bindKey(s,combo){
    if(combo===s.combo)delete keySet[s.id];else keySet[s.id]=combo;
    writeLS('xh-keys',JSON.stringify(keySet));keyHints();
  }
  function keyHints(){const k=keyOf(SHORTCUTS[0]),el=$('#btn-palette kbd');el.textContent=k?keyText(k):'';el.hidden=!k;}
  let keysOpen=null,recording=null;
  document.addEventListener('keydown',e=>{
    if(gateOn||recording||e.repeat||e.isComposing||e.keyCode===229||$('#dlg').classList.contains('on'))return;
    const combo=comboOf(e);if(!whole(combo)||!e.metaKey&&e.target.closest&&e.target.closest('.xterm'))return;
    const s=SHORTCUTS.find(x=>keyOf(x)===combo);if(!s)return;
    if(closeLayer&&!(s.id==='keys'&&keysOpen))return;
    e.preventDefault();s.run();
  });
  function showKeys(){
    if(keysOpen&&keysOpen.isConnected){closeLayer();return;}
    const box=h('div','pal keys glass'),field=h('input'),list=h('div','keylist'),foot=h('div','keyfoot'),msg=h('span','m'),reset=h('button','btn sm quiet','全部還原成預設');
    let note={};
    box.setAttribute('aria-label','快捷鍵');field.placeholder='找動作，或直接按組合鍵查它做什麼';field.setAttribute('aria-label',field.placeholder);msg.textContent='按右邊的鍵就能改，改完馬上生效，只存在這個瀏覽器。';
    reset.type='button';reset.onclick=()=>{keySet={};writeLS('xh-keys','{}');note={};keyHints();paint();};
    const stop=()=>{if(recording){document.removeEventListener('keydown',recording,true);recording=null;}};
    const record=s=>{
      stop();note={id:s.id,text:'按下新的組合鍵；Esc取消，Backspace移除'};
      recording=e=>{
        e.preventDefault();e.stopImmediatePropagation();
        if(e.key==='Escape'){stop();note={};paint();return;}
        if(e.key==='Backspace'||e.key==='Delete'){stop();bindKey(s,'');note={};paint();return;}
        const combo=comboOf(e);if(!combo)return;
        if(!whole(combo)){note.text='要搭配'+KEYCAPS.Mod+'、'+KEYCAPS.Alt+'或用F1到F12，不然打字時會誤觸';paint();return;}
        if(TAKEN.test(combo)){note.text=keyText(combo)+'是瀏覽器自己用的，網頁收不到，換一組試試';paint();return;}
        if(combo==='Mod+KeyS'){note.text=keyText(combo)+'固定用來存檔，換一組試試';paint();return;}
        const other=SHORTCUTS.find(x=>x!==s&&keyOf(x)===combo);stop();
        if(other)bindKey(other,'');
        bindKey(s,combo);note=other?{id:s.id,text:'已改好；原本用這組鍵的「'+other.name+'」現在沒有快捷鍵'}:{};paint();};
      document.addEventListener('keydown',recording,true);paint();};
    const paint=()=>{
      const q=field.value.trim().toLowerCase(),hit=(name,also,combo)=>!q||(name+' '+also).toLowerCase().includes(q)||!!combo&&keyText(combo).toLowerCase().includes(q.replace(/\s/g,''));
      list.textContent='';let n=0;
      SHORTCUTS.filter(s=>hit(s.name,s.also,keyOf(s))).forEach(s=>{
        n++;const mine=note.id===s.id,row=h('div','keyrow'),t=h('span','kn',s.name),b=h('button','keycap'+(mine&&recording?' rec':'')),k=keyOf(s);b.type='button';
        b.textContent=mine&&recording?'請按鍵…':k?keyText(k):'還沒設';b.title='改這個快捷鍵';b.setAttribute('aria-label',s.name+'：'+b.textContent);b.onclick=()=>record(s);
        if(mine)t.appendChild(h('small',null,note.text));row.append(t);
        if(k!==s.combo&&!(mine&&recording))row.appendChild(toolBtn('undo','還原成預設',()=>{const other=SHORTCUTS.find(x=>x!==s&&s.combo&&keyOf(x)===s.combo);if(other)bindKey(other,'');bindKey(s,s.combo);note={};paint();}));
        row.appendChild(b);list.appendChild(row);});
      const fixed=FIXED_KEYS.filter(f=>hit(f[0],'',f[1]));
      if(fixed.length){list.appendChild(h('div','keyh','固定的按鍵'));fixed.forEach(f=>{const row=h('div','keyrow');row.append(h('span','kn',f[0]),h('span','keycap fix',keyText(f[1])));list.appendChild(row);});}
      if(!n&&!fixed.length)list.appendChild(h('div','muted','找不到，換個字或按一組鍵試試'));
      reset.hidden=!Object.keys(keySet).length;};
    field.oninput=()=>{stop();note={};paint();};
    field.addEventListener('keydown',e=>{const combo=comboOf(e);
      if(whole(combo)&&combo!==keyOf(SHORTCUTS[1])&&!/^Mod\+(Shift\+)?Key[ACVXZ]$/.test(combo)){e.preventDefault();e.stopPropagation();field.value=keyText(combo);field.oninput();}});
    foot.append(msg,reset);box.append(field,list,foot);paint();layer(box,field);keysOpen=box;
    const close=closeLayer;closeLayer=now=>{stop();keysOpen=null;close(now);};
  }
  $('#btn-keys').onclick=()=>{whoMenu.classList.remove('open');showKeys();};
  keyHints();
