"use strict";
function finishLogin(user) {
  sessionStorage.clear();
  ['userEmail','userAvatar','userId','userName','users_level','loginCount','playCount','levelTimes','level_times','API_BASE'].forEach(k=>localStorage.removeItem(k));
  localStorage.setItem('userId',String(user.userId));
  localStorage.setItem('userName',user.name || '');
  localStorage.setItem('users_level',String(user.users_level));
  localStorage.setItem('loginCount',String(user.login_count));
  localStorage.setItem('playCount',String(user.play_count));
  localStorage.setItem('levelTimes',String(user.level_times || 0));
  location.replace(user.isTeacher ? 'teacher.html' : 'AI_atmosphere.html');
}
async function postLogin(url, body) {
  const msg = document.getElementById('loginMsg');
  msg.textContent = '驗證登入中…';
  try {
    const r = await fetch(url, {method:'POST', credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const user = await r.json();
    if (!r.ok) throw new Error(user.error || '登入失敗');
    finishLogin(user);
  } catch(e) { msg.textContent=e.message; }
}
function handleCredentialResponse(response) {
  return postLogin('/api3001/auth/google', {credential:response.credential});
}
/* 體驗模式：不用 Google 帳號，直接選身分 */
function showDemoLogin() {
  const box = document.createElement('div');
  box.className = 'demo-login';
  [['student','以學員身分體驗'],['teacher','以教師身分體驗']].forEach(([role,label])=>{
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'login-btn demo-btn'; b.textContent = label;
    b.addEventListener('click',()=>postLogin('/api3001/auth/demo',{role}));
    box.append(b);
  });
  document.getElementById('customGoogleBtn').replaceWith(box);
  document.querySelector('.login-desc').textContent = '體驗模式：免登入，AI 為預寫回應，資料關閉網站後即消失';
}
/* 教室登入：班級代碼＋學號 */
function setupClassLogin() {
  const form = document.getElementById('classForm');
  const nameRow = document.getElementById('classNameRow');
  const submit = document.getElementById('classSubmit');
  const fields = form.elements;
  let register = false;
  form.querySelectorAll('[data-mode]').forEach(b=>b.addEventListener('click',()=>{
    register = b.dataset.mode === 'register';
    form.querySelectorAll('[data-mode]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));
    nameRow.hidden = !register;
    fields.name.required = register;
    fields.password.autocomplete = register ? 'new-password' : 'current-password';
    submit.textContent = register ? '建立帳號並登入' : '登入';
    document.getElementById('loginMsg').textContent = '';
  }));
  form.addEventListener('submit',async e=>{
    e.preventDefault();
    submit.disabled = true;
    await postLogin('/api3001/auth/class',{code:fields.code.value,studentNo:fields.studentNo.value,password:fields.password.value,register,name:fields.name.value});
    submit.disabled = false;
  });
  form.hidden = false;
  document.querySelector('.login-desc').textContent = '輸入老師給的班級代碼和你的學號';
}
const onThisComputer = ['localhost','127.0.0.1'].includes(location.hostname) || location.protocol === 'https:';
const loaded = new Promise(done=>window.addEventListener('load',done));
window.addEventListener('DOMContentLoaded',async()=>{
  try {
    const r=await fetch('/api3001/auth/config',{cache:'no-store'});const config=await r.json();
    if (!r.ok) throw new Error(config.error || '無法連線');
    if (config.demo) return showDemoLogin();
    if (config.classLogin) setupClassLogin();
    // Google 不接受用 IP 開啟的網址，教室裡的裝置只顯示班級代碼登入
    if (!onThisComputer) { document.getElementById('customGoogleBtn').remove(); return; }
    await loaded;
    if (!config.clientId || !window.google?.accounts?.id) throw new Error('登入服務尚未設定完成');
    google.accounts.id.initialize({client_id:config.clientId,callback:handleCredentialResponse,auto_select:false});
    const old=document.getElementById('customGoogleBtn');const button=document.createElement('div');old.replaceWith(button);
    google.accounts.id.renderButton(button,{type:'standard',theme:'filled_blue',size:'large',text:'signin_with'});
  } catch(e) { document.getElementById('loginMsg').textContent=e.message; }
});
