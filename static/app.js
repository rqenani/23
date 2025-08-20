
// ===== Helpers =====
function saveToken(t){ localStorage.setItem('token', t); }
function token(){ return localStorage.getItem('token'); }
function clearToken(){ localStorage.removeItem('token'); }
function authHeaders(){
  const h={'Content-Type':'application/json'};
  const t=token(); if(t) h['Authorization']='Bearer '+t;
  return h;
}
async function api(path, opts={}){
  const res = await fetch(path, Object.assign({headers: authHeaders()}, opts));
  if(res.status===401){ clearToken(); location.href='/'; return; }
  if(!res.ok){ throw new Error(await res.text().catch(()=>res.statusText)); }
  return res.json();
}
function formatTs(ts){ if(!ts) return ''; return ts.slice(0,19).replace('T',' '); }
function escapeHtml(t){ return t.replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#039;'}[m])); }

// ===== Login =====
async function tryLogin(){
  const u=document.getElementById('username').value.trim();
  const p=document.getElementById('password').value;
  const out=document.getElementById('loginMsg');
  out.textContent='Duke u futur...';
  try{
    const data=await api('/api/login',{method:'POST',body:JSON.stringify({username:u,password:p})});
    saveToken(data.token); location.href='/chat';
  }catch(e){ out.textContent='Gabim hyrjeje: '+e.message; }
}
async function trySignup(){
  const u=document.getElementById('username').value.trim();
  const p=document.getElementById('password').value;
  const n=document.getElementById('display_name').value.trim()||u;
  const out=document.getElementById('loginMsg');
  out.textContent='Duke krijuar llogari...';
  try{
    const data=await api('/api/signup',{method:'POST',body:JSON.stringify({username:u,password:p,display_name:n})});
    saveToken(data.token); location.href='/chat';
  }catch(e){ out.textContent='Gabim regjistrimi: '+e.message; }
}

// ===== Notification sound =====
let soundEnabled=false;
let audioCtx=null;
function beep(){
  try{
    if(!soundEnabled) return;
    if(!audioCtx){ audioCtx=new (window.AudioContext||window.webkitAudioContext)(); }
    const o=audioCtx.createOscillator();
    const g=audioCtx.createGain();
    o.connect(g); g.connect(audioCtx.destination);
    o.type='sine'; o.frequency.value=880;
    g.gain.setValueAtTime(0.001, audioCtx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.1, audioCtx.currentTime+0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime+0.2);
    o.start(); o.stop(audioCtx.currentTime+0.21);
  }catch(e){/* ignore */}
}
function toggleSound(btn){
  soundEnabled = !soundEnabled;
  btn.textContent = soundEnabled ? '🔔 Tingull: On' : '🔔 Tingull: Off';
  if(soundEnabled && audioCtx && audioCtx.state==='suspended'){ audioCtx.resume(); }
}

// ===== Chat State =====
const state = {
  me:null, users:[], thread:'global', ws:null, unread:{}, titleBase: document.title, isAdmin:false, isSuper:false, displayMap:{},
};

function setTitleBadge(n){ document.title = n>0 ? `(${n}) ${state.titleBase}` : state.titleBase; }
function renderUsers(){
  const list=document.getElementById('userList');
  const q=(document.getElementById('searchUser')?.value||'').toLowerCase();
  list.innerHTML='';
  for(const u of state.users){
    if(u.username===state.me.username) continue;
    if(q && !u.display_name.toLowerCase().includes(q) && !u.username.toLowerCase().includes(q)) continue;
    const div=document.createElement('div');
    const badgeCount = state.unread[u.username]||0;
    div.className='user'; div.dataset.user=u.username;
    div.innerHTML=`<div class="name"><div class="dot ${u.online?'online':''}"></div><div>${escapeHtml(u.display_name)}</div></div>
                   <div>${badgeCount?`<span class="badge">${badgeCount}</span>`:''}</div>`;
    div.onclick=()=>switchThread(u.username, u.display_name);
    list.appendChild(div);
    state.displayMap[u.username]=u.display_name;
  }
}
function setThreadHeader(name, count){
  document.getElementById('threadName').textContent = name;
  const b=document.getElementById('threadBadge');
  if(count>0){ b.style.display='inline-block'; b.textContent=count; } else { b.style.display='none'; }
}

function renderMessages(msgs){
  const box=document.getElementById('messages');
  box.innerHTML='';
  for(const m of msgs){
    const div=document.createElement('div');
    const mine = m.sender===state.me.username;
    div.className='msg'+(mine?' mine':'');
    div.innerHTML = `<div class="meta">${escapeHtml(m.sender)} • ${formatTs(m.created_at)}</div>${escapeHtml(m.content)}`;
    box.appendChild(div);
  }
  box.scrollTop = box.scrollHeight;
}

async function loadMe(){ const me=await api('/api/me'); state.me=me; document.getElementById('meBox').textContent = `${me.display_name} (@${me.username})`; }
async function loadUsers(){ const data=await api('/api/users'); state.users=data.users; renderUsers(); }
async function loadUnread(){ const data=await api('/api/unread_counts'); state.unread=data.counts||{};
  const total = Object.values(state.unread).reduce((a,b)=>a+(typeof b==='number'?b:0),0);
  setTitleBadge(total);
  const globalCount = state.unread['global']||0;
  const g=document.getElementById('globalBadge');
  if(globalCount>0){ g.style.display='inline-block'; g.textContent=globalCount; } else { g.style.display='none'; }
  renderUsers();
}
async function loadThread(){
  let data;
  if(state.thread==='global'){ data = await api('/api/messages/global'); }
  else{ data = await api('/api/messages/thread?with_user='+encodeURIComponent(state.thread)); }
  renderMessages(data.messages);
  await loadUnread();
}
async function sendMsg(){
  const input=document.getElementById('msgInput');
  const txt=input.value.trim(); if(!txt) return;
  const receiver = state.thread==='global' ? 'global' : state.thread;
  await api('/api/messages', {method:'POST', body: JSON.stringify({receiver, content: txt})});
  input.value='';
}

function switchThread(thread, displayName){
  state.thread = thread;
  setThreadHeader(thread==='global' ? 'Global' : displayName || thread, state.unread[thread]||0);
  loadThread().catch(console.error);
}

function setupWS(){
  if(state.ws){ try{ state.ws.close(); }catch(e){} }
  const proto = location.protocol==='https:'?'wss':'ws';
  const ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(token())}`);
  state.ws = ws;
  ws.onopen = ()=>{ /* connected */ };
  ws.onclose = ()=>{ setTimeout(setupWS, 1500); };
  ws.onmessage = async (ev)=>{
    try{
      const msg = JSON.parse(ev.data);
      if(msg.type==='message'){
        // play sound when receiving message not sent by me
        if(msg.payload.sender!==state.me.username){ beep(); }
        if((state.thread==='global' && msg.payload.receiver==='global') ||
           (state.thread!=='global' && ((msg.payload.sender===state.thread && msg.payload.receiver===state.me.username) || (msg.payload.sender===state.me.username && msg.payload.receiver===state.thread)))){
          await loadThread();
        }else{
          await loadUnread();
        }
        if("Notification" in window && Notification.permission==="granted"){
          new Notification('Mesazh i ri nga '+msg.payload.sender, { body: msg.payload.content });
        }
      }else if(msg.type==='presence'){ await loadUsers(); }
      else if(msg.type==='admin'){ await loadThread(); await loadUnread(); }
    }catch(e){ console.error(e); }
  };
}

function setupAdmin(){
  // role flags
  api('/api/admin/roles/me').then(d=>{
    state.isAdmin = !!d.is_admin;
    state.isSuper = !!d.is_super;
    if(state.isAdmin || state.isSuper){ document.getElementById('adminBar').style.display='flex'; }
  }).catch(()=>{});

  const modal=document.getElementById('adminModal');
  document.getElementById('btnAdminPanel').onclick=async ()=>{
    modal.style.display='flex';
    await refreshOverview();
  };
  document.getElementById('closeAdmin').onclick=()=> modal.style.display='none';

  document.getElementById('createUser').onclick=async ()=>{
    const u=document.getElementById('newUser').value.trim();
    const p=document.getElementById('newPass').value.trim();
    try{ await api('/api/admin/create_user',{method:'POST', body: JSON.stringify({username:u,password:p})}); alert('Krijuar'); await refreshOverview(); }catch(e){ alert(e.message); }
  };
  document.getElementById('blockUser').onclick=async ()=>{
    const u=document.getElementById('blockUserName').value.trim();
    try{ await api('/api/admin/block_user',{method:'POST', body: JSON.stringify({username:u, block:true})}); alert('Bllokuar'); await refreshOverview(); }catch(e){ alert(e.message); }
  };
  document.getElementById('unblockUser').onclick=async ()=>{
    const u=document.getElementById('blockUserName').value.trim();
    try{ await api('/api/admin/block_user',{method:'POST', body: JSON.stringify({username:u, block:false})}); alert('Zhbllokuar'); await refreshOverview(); }catch(e){ alert(e.message); }
  };
  document.getElementById('setRole').onclick=async ()=>{
    const u=document.getElementById('roleUser').value.trim();
    const role=document.getElementById('roleType').value;
    try{ await api('/api/admin/set_role',{method:'POST', body: JSON.stringify({username:u, role})}); alert('Roli u vendos'); await refreshOverview(); }catch(e){ alert(e.message); }
  };
  document.getElementById('filterBtn').onclick=async ()=>{ await loadMsgTable(); };
  document.getElementById('exportMsgs').onclick=()=>{
    const s=document.getElementById('fSender').value.trim();
    const r=document.getElementById('fReceiver').value.trim();
    const f=document.getElementById('fFrom').value; const t=document.getElementById('fTo').value;
    const q=new URLSearchParams(); if(s) q.set('sender',s); if(r) q.set('receiver',r); if(f) q.set('date_from',f); if(t) q.set('date_to',t);
    window.open('/api/admin/export/messages?'+q.toString(), '_blank');
  };
  document.getElementById('exportUsers').onclick=()=> window.open('/api/admin/export/users', '_blank');
}
async function refreshOverview(){
  try{ const data=await api('/api/admin/overview'); document.getElementById('adminOverview').textContent = JSON.stringify(data,null,2); await loadMsgTable(); }catch(e){ alert(e.message); }
}
async function loadMsgTable(){
  const s=document.getElementById('fSender').value.trim();
  const r=document.getElementById('fReceiver').value.trim();
  const f=document.getElementById('fFrom').value; const t=document.getElementById('fTo').value;
  const q=new URLSearchParams(); if(s) q.set('sender',s); if(r) q.set('receiver',r); if(f) q.set('date_from',f); if(t) q.set('date_to',t);
  const data=await api('/api/admin/messages?'+q.toString());
  const tbody=document.querySelector('#msgTable tbody'); tbody.innerHTML='';
  for(const m of data.messages){
    const tr=document.createElement('tr');
    tr.innerHTML=`<td>${m.id}</td><td>${escapeHtml(m.sender)}</td><td>${escapeHtml(m.receiver)}</td><td>${escapeHtml(m.content)}</td><td>${formatTs(m.created_at)}</td>`;
    tbody.appendChild(tr);
  }
}

function setupChatPage(){
  document.getElementById('logoutBtn').onclick = ()=>{ clearToken(); location.href='/'; };
  document.getElementById('sendBtn').onclick = sendMsg;
  document.getElementById('searchUser').oninput = renderUsers;
  document.getElementById('btnGlobal').onclick = ()=>switchThread('global');
  document.getElementById('btnRefresh').onclick = ()=>loadThread();
  document.getElementById('soundToggle').onclick = (e)=>toggleSound(e.target);
  if("Notification" in window && Notification.permission==="default"){ Notification.requestPermission(); }
  loadMe().then(()=>Promise.all([loadUsers(), loadUnread(), loadThread()])).then(()=>{ setupWS(); setupAdmin(); });
}

document.addEventListener('DOMContentLoaded', ()=>{
  if(location.pathname.includes('chat')){ setupChatPage(); }
  else {
    document.getElementById('btnLogin')?.addEventListener('click', tryLogin);
    document.getElementById('btnRegister')?.addEventListener('click', trySignup);
  }
});
