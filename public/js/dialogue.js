const authenticatedCase = await (async () => {
  const uid = localStorage.getItem('userId') || '';
  const response = await fetch(`/api/case/json?userId=${encodeURIComponent(uid)}`, {credentials:'same-origin',cache:'no-store'});
  if (response.status === 401) { location.replace('login.html'); throw new Error('Authentication required'); }
  if (!response.ok) { location.replace('AI_atmosphere.html'); throw new Error('Generate a case first'); }
  return response.json();
})();
function onPageReady(event, callback, options) {
  if (document.readyState === 'complete' || (event === 'DOMContentLoaded' && document.readyState !== 'loading')) queueMicrotask(callback);
  else window.addEventListener(event, callback, options);
}
/* Rewritten dialogue.js
   Goals:
   - Preserve original features (timer, coma rules, UI events, chat send/history, exam modes)
   - Improve security:
     * Avoid storing sensitive secrets in URL or persistent storage by default
     * Avoid insecure iframe srcdoc with executable script
     * Block unsafe image schemes (data:, javascript:)
     * Use fetch with credentials: 'include' and rely on HttpOnly cookies for session authentication
     * Remove global fetch override / sensitive console taps in production
     * Minimize globals exported to window (only safe helpers, optionally gated)
   - Provide clear notes where server cooperation is required (HttpOnly cookie, CORS, SSE auth)
*/

/* ========== EARLY SAFE URL SCRUB ========== */
/* Run synchronously as the very first thing so subsequent code can't read sensitive query params. */
(function scrubUrlOnInit() {
  try {
    // Only allow these keys to remain in the URL query string.
    const ALLOW_QUERY_KEYS = new Set(['t', 'intro']); // adjust if you need to allow more non-sensitive keys
    const url = new URL(location.href);
    const params = url.searchParams;
    const kept = new URLSearchParams();
    let removedAny = false;

    for (const [k, v] of params.entries()) {
      if (ALLOW_QUERY_KEYS.has(k)) {
        kept.append(k, v);
      } else {
        removedAny = true;
      }
    }

    if (removedAny) {
      const newUrl = url.origin + url.pathname + (kept.toString() ? ('?' + kept.toString()) : '') + url.hash;
      // Replace history state without reloading the page
      history.replaceState({}, document.title, newUrl);
      try { console.info('[secure-init] scrubbed URL query parameters'); } catch (e) {}
    }
  } catch (e) {
    try { console.warn('[secure-init] error scrubbing URL', e); } catch (e2) {}
  }
})();

/* ---------- Configuration & runtime flags ---------- */
/* __DEV__ now determined from hostname only (no URL debug flag) */
const __DEV__ = (location.hostname === 'localhost' || location.hostname === '127.0.0.1');

/* ---------- NOTES for backend integration ----------
  1) Authentication/session:
     - Prefer server-set HttpOnly, Secure cookie for session (e.g. Set-Cookie: session_key=...; HttpOnly; Secure; SameSite=Strict).
     - Client will not put sessionKey into URLs or persistent storage by default.
     - For legacy/back-compat where server needs sessionKey in body, server should accept cookie or allow short-lived token only.

  2) SSE / long connections:
     - EventSource cannot set headers. Server should read session from HttpOnly cookie.
     - If you must pass a token in URL, restrict token lifetime and audit access logs (NOT RECOMMENDED).

  3) CORS:
     - For fetch requests using credentials: 'include', server must set Access-Control-Allow-Credentials: true
     - Access-Control-Allow-Origin must be explicit (not '*').

  4) Iframe/case viewer:
     - We avoid executing inline scripts inside srcdoc. If a richer viewer is required, create a separate /case-viewer.html served by the server
      and use postMessage to transfer JSON data to it.
------------------------------------------------------*/

/* ---------- Utility helpers ---------- */
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const setText = (sel, val) => {
  const el = (typeof sel === 'string') ? $(sel) : sel;
  if (el) el.textContent = String(val ?? '');
};
const setValue = (sel, val) => {
  const el = (typeof sel === 'string') ? $(sel) : sel;
  if (el) el.value = val ?? '';
};
const on = (sel, type, handler, options) => {
  const el = (typeof sel === 'string') ? $(sel) : sel;
  if (el) el.addEventListener(type, handler, options);
};
const nowTs = () => Date.now();

/* Safe escaping for templates */
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;' }[c]));
}

/* Safe image URL check */
function isSafeImageUrl(u) {
  if (!u || typeof u !== 'string') return false;
  const s = u.trim();
  // block data:, javascript:, vbscript:, file: and blob: (unless explicitly allowed)
  if (/^\s*(data|javascript|vbscript|file|blob):/i.test(s)) return false;
  // allow absolute http(s) or root-relative or simple filenames
  if (/^https?:\/\//i.test(s) || /^\//.test(s) || /^[^.\/][^\/]*\.(png|jpg|jpeg|webp|gif)$/i.test(s)) return true;
  return false;
}

/* Basic ID generator for UI events */
function makeId() {
  try { return (crypto && crypto.randomUUID) ? crypto.randomUUID() : (`evt-${Date.now()}-${Math.floor(Math.random()*100000)}`); }
  catch { return `evt-${Date.now()}-${Math.floor(Math.random()*100000)}`; }
}

/* ---------- Local non-sensitive storage (minimize PII) ----------
   - We will minimize writing highly sensitive data to localStorage/sessionStorage.
   - fullCase (potentially sensitive PII) will be read if present but removed after successful persist to backend.
*/
function safeSetLocal(key, value) {
  try { localStorage.setItem(key, String(value)); } catch (e) { /* ignore */ }
}
function safeGetLocal(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}
function safeRemoveLocal(key) {
  try { localStorage.removeItem(key); } catch (e) { /* ignore */ }
}
function safeSetSession(key, value) {
  try { sessionStorage.setItem(key, String(value)); } catch (e) { /* ignore */ }
}
function safeGetSession(key) {
  try { return sessionStorage.getItem(key); } catch (e) { return null; }
}
function safeRemoveSession(key) {
  try { sessionStorage.removeItem(key); } catch (e) { /* ignore */ }
}

/* ---------- UI event capture & reporting (safe) ---------- */
const UI_EVENT_KEY = 'ui_events_safe';
function persistLocalEvent(evt) {
  try {
    const raw = safeGetSession(UI_EVENT_KEY) || '[]';
    let arr = [];
    try { arr = JSON.parse(raw) || []; } catch { arr = []; }
    arr.push(evt);
    safeSetSession(UI_EVENT_KEY, JSON.stringify(arr));
  } catch (e) { console.warn('[persistLocalEvent] failed', e); }
}

/* Report UI event to server:
   - We use credentials: 'include' so the server can authenticate using HttpOnly cookies.
   - We DO NOT include sessionKey in the body by default to avoid exposing it.
*/
async function reportUiEvent(action, details = {}, options = {}) {
  const meta = getUserMeta();
  const evt = {
    id: makeId(),
    ts: nowTs(),
    action: String(action || ''),
    details: details || {},
    userId: meta.userId || null,
    login_count: meta.login_count || 0,
    play_count: meta.play_count || 0
  };
  persistLocalEvent(evt);

  const payload = {
    userId: meta.userId || null,
    action,
    extra: { uiEvent: evt, ...details }
  };

  try {
    const res = await fetch('/api/chat/action', {
      method: 'POST',
      credentials: 'include', // rely on cookie-based auth
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      cache: 'no-store'
    });
    if (!res.ok) {
      if (__DEV__) console.warn('[reportUiEvent] non-ok', res.status);
      return { ok: false, status: res.status };
    }
    const txt = await res.text();
    try { return { ok: true, status: res.status, body: JSON.parse(txt) }; } catch { return { ok:true, status: res.status, body: txt }; }
  } catch (err) {
    if (__DEV__) console.warn('[reportUiEvent] send failed', err);
    return { ok:false, error: String(err) };
  }
}

/* ---------- Coma notifier & scheduling (same rules but safer) ---------- */
let COMA_NOTIFIED = false;
let COMA_TIMER_ID = null;

function clearComaTimer() {
  if (COMA_TIMER_ID) { clearTimeout(COMA_TIMER_ID); COMA_TIMER_ID = null; }
}

/* parse level_times with safe fallback */
function parseLevelTimeValue() {
  const raw = safeGetLocal('levelTimes') || safeGetLocal('level_times') || null;
  if (raw == null) return null;
  try {
    const j = JSON.parse(raw);
    if (typeof j === 'number' && Number.isFinite(j)) return Number(j);
    // object with a numeric property?
    if (typeof j === 'object' && j != null) {
      if (j.level_time != null && !isNaN(Number(j.level_time))) return Number(j.level_time);
      if (j.levelTimes != null && !isNaN(Number(j.levelTimes))) return Number(j.levelTimes);
    }
  } catch (e) { /* not JSON */ }
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

/* notify backend that patient is in coma.
   Use credentials: 'include' so session is established via cookie.
*/
async function notifyPatientComa(reason = 'auto', level_time_val = null, patientInComa = false) {
  if (COMA_NOTIFIED) return { ok:false, error:'already_sent' };
  clearComaTimer();
  try {
    const { userId: uid, login_count, play_count } = getUserMeta();
    const payload = {
      userId: uid || null,
      login_count: login_count || 0,
      play_count: play_count || 0,
      text: 'patient_coma',
      patient_in_coma: !!patientInComa,
      level_time: level_time_val,
      reason,
      ts: nowTs()
    };
    await reportUiEvent('patient_coma_sent', { reason, level_time: level_time_val, patient_in_coma: !!patientInComa });
    const res = await fetch('/api/chat/action', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      cache: 'no-store'
    });
    const txt = await res.text().catch(()=>null);
    let data = null;
    try { data = txt ? JSON.parse(txt) : null; } catch {}
    if (res.ok) {
      COMA_NOTIFIED = true;
      console.info('[coma] notified backend', res.status);
      return { ok:true, status: res.status, body: data || txt };
    } else {
      console.warn('[coma] notify non-ok', res.status);
      return { ok:false, status: res.status, body: data || txt };
    }
  } catch (err) {
    console.warn('[coma] notify failed', err);
    return { ok:false, error: String(err) };
  }
}

/* Helper: build coma candidate filenames (unchanged) */
function buildComaCandidateFilenames(gender, age) {
  const candidates = [];
  const g = (gender || 'female').toLowerCase();
  if (Number.isFinite(age)) {
    const dec = Math.floor(age / 10) * 10;
    const a1 = Math.max(0, dec);
    const b1 = dec + 10;
    candidates.push(`${g}_coma_patient${a1}-${b1}.png`);
    if (dec - 10 >= 0) candidates.push(`${g}_coma_patient${dec-10}-${dec}.png`);
    candidates.push(`${g}_coma_patient${age}-${age}.png`);
  }
  candidates.push(`${g}_coma_patient0-9.png`);
  candidates.push(`${g}_coma_patient10-20.png`);
  candidates.push(`${g}_coma_patient21-30.png`);
  candidates.push(`${g}_coma_patient31-40.png`);
  candidates.push(`${g}_coma_patient41-50.png`);
  candidates.push(`${g}_coma_patient51-60.png`);
  candidates.push(`${g}_coma_patient61-70.png`);
  candidates.push(`${g}_coma_patient71-80.png`);
  candidates.push(`${g}_coma_patient_adult.png`);
  candidates.push(`${g}_coma_patient.png`);
  return candidates;
}

/* tryFindExistingImage uses Image to probe but only for safe URL candidates */
function tryFindExistingImage(basePath, filenames) {
  return new Promise((resolve) => {
    let i = 0;
    function testNext() {
      if (i >= filenames.length) return resolve(null);
      const file = filenames[i++];
      const url = basePath + file;
      if (!isSafeImageUrl(url)) { setTimeout(testNext, 0); return; }
      const img = new Image();
      let done = false;
      img.onload = () => { if (done) return; done = true; resolve(url); };
      img.onerror = () => { if (done) return; done = true; setTimeout(testNext, 0); };
      img.src = url + (url.includes('?') ? '&' : '?') + 'v=1';
    }
    testNext();
  });
}

/* enterComa: update UI & notify backend */
async function enterComa(reason = 'auto', level_time_val = null) {
  try {
    if (isComa) return;
    try { await ensureSessionReady(); } catch (e) { console.warn('[enterComa] ensureSessionReady failed (continuing)', e); }
    const basePath = '/health_AI_web/NPC_image/';
    const guessedGender = (pr && pr.gender) ? normGender(pr.gender) : (fullCaseData?.patient?.gender || fullCaseData?.patient?.sex || 'female');
    const tryAge = (() => {
      if (pr && pr.age) return Number(pr.age);
      if (fullCaseData && fullCaseData.patient) {
        const p = fullCaseData.patient;
        if (p.age) return Number(p.age);
        if (p.Age) return Number(p.Age);
      }
      return null;
    })();
    const gender = String(guessedGender || 'female').toLowerCase().startsWith('f') ? 'female' : 'male';
    const age = Number.isFinite(Number(tryAge)) ? Number(tryAge) : null;
    const candidates = buildComaCandidateFilenames(gender, age);
    const found = await tryFindExistingImage(basePath, candidates);
    if (found) { ROLE.patient.comaImg = found; console.info('[coma] found coma image', found); }
    setComa(true);
    const notifyRes = await notifyPatientComa(reason, level_time_val, true);
    if (!notifyRes || !notifyRes.ok) {
      setTimeout(() => { if (!COMA_NOTIFIED) notifyPatientComa(reason, level_time_val, true).catch(()=>{}); }, 2000);
    }
       try {
      const { userId: uid, login_count, play_count } = getUserMeta();
      // ===== 改後（加入 examMode: 'lenient'） =====
await fetch('/api/chat/action', {
  method: 'POST',
  credentials: 'include',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    userId: uid,
    login_count,
    play_count,
    action: 'auto_call_doctor',
    tone: 'lenient',     // 保留現有欄位
    examMode: 'lenient'  // 新增：明確請求後端使用溫和語氣（自動召喚）
  }),
  cache: 'no-store'
});
      console.info('[coma] 已自動呼叫醫師（溫和語氣）');
    } catch (err) {
      console.warn('[coma] 自動呼叫醫師失敗', err);
    }
  } catch (e) {
    console.error('[enterComa] error', e);
    try { setComa(true); await notifyPatientComa(reason, level_time_val, true); } catch(_) {}
  }
}

/* scheduleComaNotifier (same rules) */
function scheduleComaNotifier() {
  if (COMA_NOTIFIED) return;
  const lt = parseLevelTimeValue();
  if (lt == null) return;
  if (lt === 1) { clearComaTimer(); return; } // never coma
  if (lt === 2) {
    // immediate coma
    (async () => {
      try { await ensureSessionReady(); } catch(e){ console.warn('[coma] ensureSessionReady failed', e); }
      enterComa('level_times_2', lt).catch(()=>{});
    })();
    return;
  }
  if (lt === 3) {
    if (!deadline || deadline <= Date.now()) {
      const rem = (function getRemainingSec() {
        try {
          const el = document.getElementById('timerText');
          if (el && el.textContent && /[0-9:]/.test(el.textContent)) {
            const parts = el.textContent.trim().split(':').map(p => Number(p));
            if (parts.length === 2 && parts.every(n => !Number.isNaN(n))) return parts[0]*60 + parts[1];
            if (parts.length === 3 && parts.every(n => !Number.isNaN(n))) return parts[0]*3600 + parts[1]*60 + parts[2];
          }
        } catch(e){}
        return 300;
      })();
      const delayMs = Math.max(0, Math.floor((rem / 2) * 1000));
      clearComaTimer();
      COMA_TIMER_ID = setTimeout(() => { enterComa('level_times_3_half', lt).catch(()=>{}); }, delayMs);
      return;
    }
    const remainingMs = Math.max(0, deadline - Date.now());
    const whenMsFromNow = Math.floor(remainingMs / 2);
    if (whenMsFromNow <= 0) { enterComa('level_times_3_half', lt).catch(()=>{}); return; }
    clearComaTimer();
    COMA_TIMER_ID = setTimeout(() => { enterComa('level_times_3_half', lt).catch(()=>{}); }, whenMsFromNow);
    return;
  }
  // unknown -> no-op
}

/* ---------- Exam / UI lock logic (kept) ---------- */
let EXAM_DOCTOR_ONLY = false;
let FINAL_AUTO_MODE = false;
let FINAL_ONE_SHOT = false;
let FINAL_LOCKED = false;

function hardDisable(el, on = true) {
  if (!el) return;
  if (on) {
    el.setAttribute('disabled', '');
    el.setAttribute('aria-disabled', 'true');
    el.tabIndex = -1;
    el.style.pointerEvents = 'none';
    el.style.opacity = 0.5;
  } else {
    el.removeAttribute('disabled');
    el.removeAttribute('aria-disabled');
    el.tabIndex = 0;
    el.style.pointerEvents = '';
    el.style.opacity = '';
  }
}

function lockAllCallsAndInput(locked = true) {
  const sel     = document.getElementById('talkToSelect');
  const nurseBtn= document.getElementById('btnCallNurse');
  const famBtn  = document.getElementById('btnCallFamily');
  const patBtn  = document.getElementById('btnCallPatient');
  const docBtn  = document.getElementById('btnCallDoctor');
  const input   = document.getElementById('userInput') || document.getElementById('userText');
  const sendBtn = document.getElementById('btnSend')   || document.getElementById('sendBtn');

  if (sel) {
    sel.value = 'doctor';
    Array.from(sel.options || []).forEach(opt => { opt.disabled = (opt.value !== 'doctor'); });
    hardDisable(sel, true);
  }
  hardDisable(nurseBtn, true);
  hardDisable(famBtn, true);
  hardDisable(patBtn, true);
  hardDisable(docBtn, true);

  if (input) input.disabled = !!locked;
  if (sendBtn) sendBtn.disabled = !!locked;
  FINAL_LOCKED = !!locked;
}

function computeExamMode() {
  try {
    if (!EXAM_DOCTOR_ONLY) return 'lenient';
    if (FINAL_AUTO_MODE) return 'lenient';
    return 'strict';
  } catch (e) { return 'lenient'; }
}

/* installDoctorOnlyGuards (keeps behavior but not too permissive) */
(function installDoctorOnlyGuards(){
  const isNurseTarget = (t) =>
    !!(t?.closest?.('#btnCallNurse') ||
       t?.closest?.('[data-role="nurse"]') ||
       t?.closest?.('button.nurse') ||
       t?.closest?.('[data-action="call-nurse"]'));
  const isTalkSelect = (t) =>
    !!(t?.closest?.('#talkToSelect') ||
       t?.closest?.('select[name="talkTo"]') ||
       t?.closest?.('.talk-to-select'));

  const forceDoctorSelect = () => {
    if (!EXAM_DOCTOR_ONLY) return;
    const sel = document.getElementById('talkToSelect');
    if (!sel) return;
    sel.value = 'doctor';
    Array.from(sel.options || []).forEach(opt => { opt.disabled = (opt.value !== 'doctor'); });
    hardDisable(sel, true);
  };

  const bounceToDoctor = () => {
    try {
      ensureNpcVisible('doctor');
      applyRole('doctor');
      speak('doctor', '現在先跟我說明病人的狀況。');
      const sel = document.getElementById('talkToSelect');
      if (sel) sel.value = 'doctor';
    } catch {}
  };

  const TYPES = ['click','pointerdown','mousedown','touchstart','keydown','focusin','input','change'];
  TYPES.forEach(type => {
    document.addEventListener(type, (e) => {
      if (!EXAM_DOCTOR_ONLY) return;
      const t = e.target;
      if (isNurseTarget(t)) { e.preventDefault(); e.stopImmediatePropagation(); bounceToDoctor(); return; }
      if (isTalkSelect(t)) { e.preventDefault(); e.stopImmediatePropagation(); forceDoctorSelect(); bounceToDoctor(); return; }
    }, true);
  });

  const mo = new MutationObserver(() => {
    if (!EXAM_DOCTOR_ONLY) return;
    try {
      const sel = document.getElementById('talkToSelect');
      if (sel) { sel.value = 'doctor'; Array.from(sel.options || []).forEach(opt => { opt.disabled = (opt.value !== 'doctor'); }); hardDisable(sel, true); }
      const nurseBtn = document.getElementById('btnCallNurse') || document.querySelector('[data-role="nurse"]') || document.querySelector('button.nurse') || document.querySelector('[data-action="call-nurse"]');
      if (nurseBtn) hardDisable(nurseBtn, true);
    } catch {}
  });
  mo.observe(document.documentElement, { childList: true, subtree: true });

  onPageReady('load', () => {
    if (!EXAM_DOCTOR_ONLY) return;
    try {
      forceDoctorSelect();
      const nurseBtn = document.getElementById('btnCallNurse') || document.querySelector('[data-role="nurse"]') || document.querySelector('button.nurse') || document.querySelector('[data-action="call-nurse"]');
      if (nurseBtn) hardDisable(nurseBtn, true);
    } catch {}
  }, { passive: true });
})();

/* enterExamUI and lockDoctorMode unchanged in functionality */
function enterExamUI() {
  EXAM_DOCTOR_ONLY = true;
  if (typeof updateTalkToOptions === 'function') updateTalkToOptions();
  ensureNpcVisible('doctor');
  applyRole('doctor');
  const sel = document.getElementById('talkToSelect');
  if (sel) {
    sel.value = 'doctor';
    Array.from(sel.options || []).forEach(opt => { opt.disabled = (opt.value !== 'doctor'); });
    hardDisable(sel, true);
  }
  const nurseBtn = document.getElementById('btnCallNurse') || document.querySelector('[data-role="nurse"]') || document.querySelector('button.nurse') || document.querySelector('[data-action="call-nurse"]');
  if (nurseBtn) hardDisable(nurseBtn, true);
  let banner = document.getElementById('examBanner');
  if (!banner) {
    banner = document.createElement('div');
    banner.id = 'examBanner';
    banner.style.cssText = 'margin:8px 0;padding:8px 12px;border-radius:8px;background:#FEF3C7;border:1px solid #F59E0B;';
    ensureChatHeader().appendChild(banner);
  }
  ensureNpcVisible('doctor');
  if (typeof ensureNpcHidden === 'function') ensureNpcHidden('nurse');
}

function lockDoctorMode(lock = true) {
  EXAM_DOCTOR_ONLY = !!lock;
  if (typeof updateTalkToOptions === 'function') updateTalkToOptions();
  const sel = document.getElementById('talkToSelect');
  if (sel) {
    sel.value = 'doctor';
    Array.from(sel.options || []).forEach(opt => { opt.disabled = (opt.value !== 'doctor'); });
    hardDisable(sel, true);
  }
  const nurseBtn = document.getElementById('btnCallNurse') || document.querySelector('[data-role="nurse"]') || document.querySelector('button.nurse') || document.querySelector('[data-action="call-nurse"]');
  if (nurseBtn) hardDisable(nurseBtn, true);
  ensureNpcVisible('doctor');
  applyRole('doctor');
}

/* ---------- Session / fullCase handling (safer) ----------
   We will try to read fullCase from sessionStorage only if present, and only remove it after it is successfully persisted to backend.
   Also avoid persisting sessionKey long-term in storage; SESSION_KEY kept in-memory only.
*/
let fullCaseData = null;
let __fullCase_session_present = false;
fullCaseData = authenticatedCase;
['fullCase_obj','fullCase_json','fullCase_text','db_payload','npc_meta'].forEach(safeRemoveSession);

// If fullCase not present, redirect (preserve original UX)
if (!fullCaseData) { alert('找不到上一頁的 JSON，將帶你回生成頁。'); location.replace('AI_atmosphere.html'); }

/* SESSION_KEY: kept in-memory only. Do NOT persist unless explicitly allowed by config.
   If your server sets HttpOnly cookie, client code does not need to manage the key.
*/
let SESSION_KEY = null; // in-memory only
function setSessionKey(k) { if (k) SESSION_KEY = String(k); }
function getSessionKey() { return SESSION_KEY; }

/* Basic unpacking from fullCase (non-destructive) */
const meta = fullCaseData?.meta || {};
const dbp  = fullCaseData?.db_payload || {};
const pr   = fullCaseData?.patient || {};
const fr   = fullCaseData?.family || {};
const dr   = fullCaseData?.doctor || {};
const nr   = fullCaseData?.nurse || {};
let pa = {};
try { pa = JSON.parse(pr.patient_answer || '{}'); } catch { pa = {}; }

// caseId
const caseId = meta.case_id ?? pr.ID;
if (!caseId) console.error('[bind_case] ERROR: case_id missing');

/* getUserMeta: still reads meta/localStorage but avoid storing PII unnecessarily */
function getUserMeta() {
  const m = (typeof meta === 'object' && meta) || {};
  const toInt = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
  const uid = (m.user_id ?? m.id ?? safeGetLocal('userId') ?? '').toString().trim();
  const users_level = toInt(m.users_level ?? safeGetLocal('users_level'));
  const login_count = toInt(m.login_count ?? safeGetLocal('loginCount'));
  const play_count = toInt(m.play_count ?? safeGetLocal('playCount'));
  let level_times = m.level_times;
  if (level_times == null) level_times = safeGetLocal('levelTimes') || safeGetLocal('level_times') || null;

  try {
    if (uid) safeSetLocal('userId', uid); // userId is okay to store
    safeSetLocal('users_level', String(users_level));
    safeSetLocal('loginCount', String(login_count));
    safeSetLocal('playCount', String(play_count));
    if (level_times != null) {
      const raw = (typeof level_times === 'object') ? JSON.stringify(level_times) : String(level_times);
      safeSetLocal('levelTimes', raw); safeSetLocal('level_times', raw);
    }
  } catch (e) { console.warn('[getUserMeta] sync failed', e); }

  return { userId: uid, users_level, login_count, play_count, level_times };
}

/* ---------- Bind case once (uses credentials: 'include') ---------- */
let BIND_CASE_P = null;
function bindCaseOnce() {
  if (BIND_CASE_P) return BIND_CASE_P;
  BIND_CASE_P = (async () => {
    if (!caseId) {
      try {
        const { userId: uid } = getUserMeta();
        await fetch(`/case/json?userId=${encodeURIComponent(uid)}`, { method: 'GET', credentials: 'include' });
        return true;
      } catch (e0) {
        console.warn('[bind_case] fallback /case/json failed', e0);
        return false;
      }
    }
    try {
      const { userId: uid, login_count, play_count } = getUserMeta();
      let paLocal = {};
      try { paLocal = JSON.parse(pr.patient_answer || '{}'); } catch { paLocal = {}; }
      const r = await fetch('/api/chat/bind_case', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          caseKey: { case_id: caseId, user_id: uid ?? null, play_count, login_count },
        }),
        cache: 'no-store'
      });
      const d = await r.json().catch(()=>null);
      // If server returns a sessionKey and you cannot set HttpOnly cookie, it can be stored in-memory:
      if (d?.sessionKey) { setSessionKey(d.sessionKey); if (__DEV__) console.debug('[bind_case] got sessionKey (in-memory)'); }
      if (d?.ok) console.debug('[bind_case] ok', d);
      return true;
    } catch (e) {
      console.warn('[bind_case] failed -> fallback', e);
      try {
        const { userId: uid } = getUserMeta();
        await fetch(`/case/json?userId=${encodeURIComponent(uid)}`, { method: 'GET', credentials: 'include' });
        return true;
      } catch (e2) {
        console.warn('[bind_case] fallback failed', e2);
        return false;
      }
    }
  })();
  return BIND_CASE_P;
}

/* ensureSessionReady:
   - If server sets cookie during bindCaseOnce, that cookie will be used automatically (credentials: 'include')
   - We will avoid persisting sessionKey to storage by default.
*/
async function ensureSessionReady() {
  if (getSessionKey()) return true;
  try { await bindCaseOnce(); } catch {}
  if (getSessionKey()) return true;
  return false;
}
/* ---------- Load user level & update UI ---------- */
async function loadUserLevel() {
  try {
    const { userId } = getUserMeta();
    if (!userId) {
      console.warn("[loadUserLevel] userId not found in meta");
      return;
    }

    const res = await fetch(`/api/chat/user_state?userId=${encodeURIComponent(userId)}`, {
      method: "GET",
      credentials: "include",
      cache: "no-store"
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();

    if (data.ok) {
      // 移除或清空 userId 顯示
      const uidEl = document.getElementById("uidValue");
      if (uidEl) uidEl.textContent = "";

      // 顯示等級
      const levelEl = document.getElementById("levelText");
      if (levelEl) levelEl.textContent = data.users_level ?? data.level ?? "-";

      // 也可快取
      safeSetLocal("users_level", data.users_level ?? data.level ?? "");
    }
  } catch (err) {
    console.warn("[loadUserLevel] failed", err);
  }
}
onPageReady('load', () => { loadUserLevel(); }, { passive: true });

/* Page load binds once (non-blocking) */
onPageReady('load', () => { if (caseId) bindCaseOnce(); else console.warn('[bind_case] skip: no caseId'); }, { passive: true });

/* ---------- Images / ROLE / bubbles (safe image checks) ---------- */
const ROLE = {
  patient: { label:'病人',  name: pr.patient_name || '病人', id: pr.ID || '', img: pr.image_path || '', comaImg: pr.coma_image || '', openLine:'我好痛苦，請你幫助我' },
  family:  { label:'家屬',  name: fr.family_name || '家屬', id: fr.Family_ID || '', img: fr.image_path || '', openLine:'' },
  doctor:  { label:'醫師',  name: dr.name || dr.doctor_name || '醫師', id: dr.Doctor_ID || '', img: dr.image_path || '', openLine:'請問找我幹嘛?' },
  nurse:   { label:'護理師', name: nr.name || nr.nurse_name || '護理師', id: nr.Nurse_ID || '', img: nr.image_path || '', openLine:'請問找我幹嘛?' }
};
const normGender = (g) => /^f/i.test(String(g||'')) ? 'female' : 'male';
function baseName(p) { return String(p||'').split(/[\\/]/).pop(); }
function decadeRange(role, age) {
  const a = Number(age) || 30;
  if (role === 'doctor' || role === 'nurse') {
    const min = Math.max(20, Math.min(50, Math.floor(a/10)*10));
    return `${min}-${min+10}`;
  } else if (role === 'family') {
    const min = Math.max(10, Math.floor(a/10)*10);
    const max = Math.min(min + 10, 70);
    return `${min}-${max}`;
  } else {
    if (a < 10) return '10-20';
    if (a >= 90) return '80-90';
    const min = Math.floor(a/10)*10;
    return `${min}-${min+10}`;
  }
}
function fallbackImg(role) {
  const map = { patient: pr, family: fr, doctor: dr, nurse: nr };
  const info = map[role] || {};
  const g = normGender(info.gender);
  const range = decadeRange(role, info.age);
  const coma = (role === 'patient' && isComa) ? 'coma_' : '';
  return `/health_AI_web/NPC_image/${g}_${coma}${role}${range}.png`;
}

function buildCandidates(raw, kind='npc', role) {
  const file = baseName(raw);
  const list = [];
  if (raw) {
    if (isSafeImageUrl(raw) || isSafeImageUrl(file)) list.push(raw);
    if (file && raw !== file) list.push(file);
  }
  if (kind === 'npc') {
    if (file) {
      list.push(`/health_AI_web/NPC_image/${file}`);
      list.push(`/NPC_image/${file}`);
    }
    list.push(fallbackImg(role || 'patient'));
  } else {
    const fname = file || raw || '';
    const stem = fname.replace(/\.(png|jpg|jpeg|webp|gif)$/i, '');
    ['png','jpg','jpeg','webp','gif'].forEach(ext => {
      list.push(`/images/comics/${stem}.${ext}`);
      list.push(`images/comics/${stem}.${ext}`);
    });
  }
  return [...new Set(list)].filter(isSafeImageUrl);
}

function setImgFallback(imgEl, raw, kind='npc', role, onload) {
  const el = (typeof imgEl === 'string') ? $(imgEl) : imgEl;
  if (!el) return;
  const candidates = buildCandidates(raw, kind, role);
  let i = 0;
  function tryNext() {
    if (i >= candidates.length) { el.style.opacity = 0.3; el.onerror = null; return; }
    el.src = candidates[i++];
  }
  el.onerror = tryNext;
  if (onload) el.onload = onload;
  tryNext();
}
const setImg = (idOrEl, src, alt, role) => {
  const el = (typeof idOrEl === 'string') ? $(idOrEl) : idOrEl;
  if (!el) return;
  if (alt) el.alt = alt;
  setImgFallback(el, src, 'npc', role, ()=>layoutBubbles());
};

/* ---------- Coma UI state ---------- */
let isComa = false;
function setPatientImage() {
  const src = (isComa && ROLE.patient.comaImg) ? ROLE.patient.comaImg : ROLE.patient.img;
  setImg('#imgPatient', src, '病人圖片', 'patient');
}
function setComa(on = true) {
  const prev = !!isComa;
  const next = !!on;
  if (next === prev) return;
  isComa = next;
  setPatientImage();
  try { console.info(`[coma] patient state changed: ${prev ? 'COMA' : 'AWAKE'} -> ${next ? 'COMA' : 'AWAKE'} at ${new Date().toISOString()}`); } catch {}
  try { reportUiEvent('patient_coma_state_change', { from: prev, to: next, ts: nowTs() }).catch(()=>{}); } catch {}
}

/* initial images */
setPatientImage();
setImg('#imgFamily',  ROLE.family.img,  '家屬圖片',  'family');
setImg('#imgDoctor',  ROLE.doctor.img,  '醫師圖片',  'doctor');
setImg('#imgNurse',   ROLE.nurse.img,   '護理師圖片','nurse');

/* ---------- Bubbles / layout (unchanged) ---------- */
const bubbles = {};
const bubbleLayer = $('#bubbleLayer');
function positionBubble(role, el) {
  const map = { patient:'#imgPatient', family:'#imgFamily', doctor:'#imgDoctor', nurse:'#imgNurse' };
  const img = document.querySelector(map[role]);
  const layer = bubbleLayer || document.getElementById('bubbleLayer');
  if (!img || !el || !layer) return;

  const rImg = img.getBoundingClientRect();
  const rLay = layer.getBoundingClientRect();
  if (rImg.width === 0 || rImg.height === 0) {
    setTimeout(() => positionBubble(role, el), 40);
    return;
  }

  // 角色自己的微調
const H_BIAS = {
  patient: 90,  // 病人泡泡整體往右移比較多
  family : 70,  // 家屬也往右一些
  doctor : 40,  // 醫師在畫面偏右，所以加一點點就好
  nurse  : 40   // 護理師跟醫師差不多
};

  // 🔸 全部泡泡往右移的共用偏移量（想更右就調大一點）
  const GLOBAL_X_OFFSET = 40;   // 可以改成 50、60 再試

  // 原本偏移 + 全域右移
  const bias = (H_BIAS[role] ?? 0) + GLOBAL_X_OFFSET;

  const headTopRatio = role === 'patient' ? 0.22 : role === 'family' ? 0.24 : 0.26;

  // 氣泡錨點（角色頭上方）
  const anchorX = (rImg.left + rImg.width / 2 - rLay.left) + bias;
  const anchorY = (rImg.top  + rImg.height * headTopRatio) - rLay.top;

  el.style.visibility = 'hidden';
  if (el.parentNode !== layer) layer.appendChild(el);

  const br = el.getBoundingClientRect();
  const pad = 30;

  const topBase  = Math.round(anchorY - br.height - 10);
  const leftBase = Math.round(anchorX - br.width / 2);

  let top  = Math.max(pad, Math.min(rLay.height - br.height - pad, topBase));
  let left = Math.max(pad, Math.min(rLay.width  - br.width  - pad, leftBase));

  // 避免被 clamp 得太誇張，再給一點左右允許範圍
  const MAX_SHIFT = 32;
  if (left < leftBase - MAX_SHIFT) left = leftBase - MAX_SHIFT;
  if (left > leftBase + MAX_SHIFT) left = leftBase + MAX_SHIFT;

  let arrowLeft = Math.max(14, Math.min(br.width - 14, anchorX - left));

  const others = Array.from(document.querySelectorAll('.bubble')).filter(b => b !== el);
  const collide = (tb, ob) => !(tb.right < ob.left || tb.left > ob.right || tb.bottom < ob.top || tb.top > ob.bottom);

  // 盡量避免重疊
  for (let i = 0; i < 3; i++) {
    let moved = false;
    const testBox = { left, top, right: left + br.width, bottom: top + br.height };
    for (const ob of others) {
      const rb = ob.getBoundingClientRect();
      const obBox = { left: rb.left - rLay.left, top: rb.top - rLay.top, right: rb.right - rLay.left, bottom: rb.bottom - rLay.top };
      if (!collide(testBox, obBox)) continue;
      if (testBox.top > obBox.top) top = Math.min(rLay.height - br.height - pad, top + (br.height + 12));
      else top = Math.max(pad, top - (br.height + 12));
      moved = true;
    }
    if (!moved) break;
  }

  el.style.left = `${left}px`;
  el.style.top  = `${top}px`;
  el.style.visibility = 'visible';

  const arrow = el.querySelector('.bubble-arrow');
  if (arrow) arrow.style.left = `${arrowLeft}px`;
}

function speak(role, text) {
  const name = ROLE[role]?.name || role;
  let el = bubbles[role];
  if (!el) {
    el = document.createElement('div');
    el.className = `bubble bubble-${role}`;
    el.innerHTML = `<div class="content"></div><i class="tail"></i>`;
    bubbles[role] = el;
    if (bubbleLayer) bubbleLayer.appendChild(el);
  }
  el.querySelector('.content').textContent = String(text || '');
  positionBubble(role, el);
}
function removeBubble(role) {
  const el = bubbles[role];
  if (el && el.parentNode) el.parentNode.removeChild(el);
  delete bubbles[role];
}
function layoutBubbles() { Object.entries(bubbles).forEach(([role, el]) => positionBubble(role, el)); }
addEventListener('resize', () => requestAnimationFrame(layoutBubbles), { passive:true });

/* ---------- Role selection / UI ---------- */
const visibleRoles = new Set(['patient','family']);
function roleLabel(role) { return ROLE[role]?.label || role; }
function updateTalkToOptions() {
  const talkSel = document.getElementById('talkToSelect');
  const cur = talkSel ? talkSel.value : '';
  if (talkSel) talkSel.innerHTML = '';
  const order = ['patient','family','doctor','nurse'];
  const exam = EXAM_DOCTOR_ONLY === true;
  const roles = exam ? ['doctor'] : order.filter(r => visibleRoles.has(r));
  roles.forEach(r => {
    const opt = document.createElement('option');
    opt.value = r; opt.textContent = `傳給：${roleLabel(r)}`;
    talkSel?.appendChild(opt);
  });
  if (talkSel) {
    if (roles.includes(cur)) talkSel.value = cur;
    else if (talkSel.options.length) talkSel.selectedIndex = 0;
  }
  if (talkSel && exam) try { hardDisable(talkSel, true); talkSel.value = 'doctor'; } catch {}
}
function ensureNpcVisible(role) {
  const map = { patient:'#imgPatient', family:'#imgFamily', doctor:'#imgDoctor', nurse:'#imgNurse' };
  const el = $(map[role]);
  if (!el) return;
  el.style.display = 'block';
  visibleRoles.add(role);
  updateTalkToOptions();
  layoutBubbles();
}
function ensureNpcHidden(role) {
  if (!role || !['patient','family','doctor','nurse'].includes(role)) return;
  const map = { patient:'#imgPatient', family:'#imgFamily', doctor:'#imgDoctor', nurse:'#imgNurse' };
  const el = document.querySelector(map[role]);
  if (!el) return;
  el.style.display = 'none';
  if (visibleRoles && typeof visibleRoles.delete === 'function') visibleRoles.delete(role);
  if (typeof updateTalkToOptions === 'function') updateTalkToOptions();
  if (typeof removeBubble === 'function') removeBubble(role);
  if (typeof currentRole === 'string' && currentRole === role) {
    if (typeof applyRole === 'function') applyRole(EXAM_DOCTOR_ONLY ? 'doctor' : 'patient');
  }
  (function fixSelectValue() {
    const sel = document.getElementById('talkToSelect');
    if (!sel) return;
    const cur = sel.value;
    const hasCur = visibleRoles?.has ? visibleRoles.has(cur) : true;
    if (!cur || cur === role || !hasCur) {
      if (sel.options && sel.options.length) sel.selectedIndex = 0;
      else sel.value = '';
    }
  })();
  if (typeof layoutBubbles === 'function') requestAnimationFrame(layoutBubbles);
}
function nurseLeaveStageIfPresent() {
  try {
    // 先看 visibleRoles
    if (visibleRoles && visibleRoles.has && visibleRoles.has('nurse')) {
      ensureNpcHidden('nurse');
      return;
    }
    // 保險：再檢查一次 DOM display
    const nurseEl = document.querySelector('#imgNurse');
    if (nurseEl && nurseEl.style.display !== 'none') {
      ensureNpcHidden('nurse');
    }
  } catch (e) {
    console.warn('[nurseLeaveStageIfPresent] failed', e);
  }
}
let currentRole = 'patient';
function applyRole(role) {
  if (!ROLE[role]) return;
  currentRole = role;
  const info = ROLE[role];
  const titleEl = $('#titleName');
  if (titleEl) titleEl.textContent = `${info.label}：${info.name}`;
  ensureNpcVisible(role);
  const map = { patient:'#imgPatient', family:'#imgFamily', doctor:'#imgDoctor', nurse:'#imgNurse' };
  Object.values(map).forEach(sel => { const el = $(sel); if (!el) return; el.style.opacity = '1'; el.style.filter = 'none'; });
  const talkSelNow = document.getElementById('talkToSelect');
  if (talkSelNow && (!talkSelNow.value || !visibleRoles.has(talkSelNow.value))) talkSelNow.value = role;
}
updateTalkToOptions();
applyRole('patient');
speak('patient', ROLE.patient.openLine);

/* ---------- Case modal (safer rendering) ----------
   We DO NOT inject any <script> into iframe.srcdoc. The rendered HTML contains no executable scripts.
   For interactive viewer, prefer a dedicated /case-viewer.html and postMessage to it.
*/
{
  const caseBtn   = document.getElementById('btnViewCase');
  const caseModal = document.getElementById('caseModal');
  const iframe    = document.getElementById('caseIframe');

  function renderCaseHTMLFromJSON(fc){
    // Build static HTML with no <script> — CSS only. Use esc() when inserting values.
    const dbp = fc?.db_payload || {};
    const pr  = dbp.patient_row || fc.patient || {};
    const fr  = dbp.family_row  || fc.family  || {};
    const dr  = dbp.doctor_row  || fc.doctor  || {};
    const nr  = dbp.nurse_row   || fc.nurse   || {};
    const obj = fc?.objective || {};
    const vit = obj?.vitals || {};
    const oxy = obj?.oxygen || {};
    const aus = obj?.auscultation || {};

    const style = `<style>
      body{font:14px/1.6 -apple-system,BlinkMacSystemFont,Segoe UI,Roboto,"Noto Sans TC","PingFang TC",sans-serif;color:#0f172a;background:#fff;padding:12px;margin:0}
      h1{font-size:18px;margin:0 0 8px}
      .section{margin:8px 0;padding:10px;border:1px solid #e6eef8;border-radius:8px;background:#fff}
      table{width:100%;border-collapse:collapse}
      td{padding:6px 8px;border-bottom:1px dashed #e6eef8;vertical-align:top}
      td.key{white-space:nowrap;color:#334155;width:30%}
    </style>`;

    const html = `<!doctype html><html><head><meta charset="utf-8">${style}</head><body>
      <h1>病例：${esc(pr.ID || '')}</h1>
      <div class="section"><h2>基本資料</h2>
        <table>
          <tr><td class="key">姓名</td><td>${esc(pr.patient_name)}</td></tr>
          <tr><td class="key">性別</td><td>${esc(pr.gender)}</td></tr>
          <tr><td class="key">年齡</td><td>${esc(pr.age)}</td></tr>
          <tr><td class="key">病歷號</td><td>${esc(pr.medical_record_number)}</td></tr>
        </table>
      </div>

      <div class="section"><h2>本次就醫</h2>
        <table>
          <tr><td class="key">入院原因</td><td>${esc(pr.Reason_for_admission)}</td></tr>
          <tr><td class="key">主要診斷</td><td>${esc(pr.diagnosis || pr.illnesses_name)}</td></tr>
        </table>
      </div>

      <div class="section"><h2>生命徵象</h2>
        <table>
          <tr><td class="key">血壓</td><td>${esc(vit.sbp_mmHg ?? '—')} / ${esc(vit.dbp_mmHg ?? '—')}</td></tr>
          <tr><td class="key">心率</td><td>${esc(vit.heart_rate_bpm)}</td></tr>
          <tr><td class="key">SpO₂</td><td>${esc(vit.spo2_pct)}</td></tr>
        </table>
      </div>

      <div class="section"><h2>醫護</h2>
        <table>
          <tr><td class="key">醫師</td><td>${esc(dr.name || dr.doctor_name)}</td></tr>
          <tr><td class="key">護理師</td><td>${esc(nr.name || nr.nurse_name)}</td></tr>
        </table>
      </div>

    </body></html>`;
    return html;
  }

  function openCaseModal(){
    try {
      const fc = fullCaseData;
      if (!fc) throw new Error('no fullCase');
      if (!iframe || !caseModal) return;
      // Use sandboxed iframe
      iframe.setAttribute('sandbox', ''); // no scripts, no top navigation
      iframe.srcdoc = renderCaseHTMLFromJSON(fc); // safe because we removed scripts and escaped values
      caseModal.hidden = false; caseModal.classList.add('show'); document.body.classList.add('modal-open');
      reportUiEvent('ui_click', { button: 'btnViewCase' }).catch(()=>{});
    } catch (e) {
      alert('找不到病例資料（fullCase）');
    }
  }

  caseBtn?.addEventListener('click', openCaseModal);
  document.getElementById('btnCloseCaseModal')?.addEventListener('click', ()=>{
    if (!caseModal || !iframe) return;
    caseModal.classList.remove('show'); caseModal.hidden = true; iframe.srcdoc = ''; document.body.classList.remove('modal-open');
    reportUiEvent('ui_click', { button: 'btnCloseCaseModal' }).catch(()=>{});
  });
}

/* ---------- Comic / tips (unchanged behavior) ---------- */
const TOTAL = window.COMIC_TOTAL ?? 17;
const tipsImgs = ['/images/Game_Tips/1.png','/images/Game_Tips/2.png'];
const tipsModal = document.getElementById('tipsModal');
const tipsImgEl = document.getElementById('tipsImage');
const tipsPager = document.getElementById('tipsPager');
const tipsPrev  = document.getElementById('tipsPrev');
const tipsNext  = document.getElementById('tipsNext');
const btnCloseTipsTop = document.getElementById('btnCloseTips');
const btnCloseTipsBottom = document.getElementById('btnCloseTipsBottom');
for (const p of tipsImgs) { const i = new Image(); i.src = p; }
let tipsPage = 0;
function renderTipsPage(){
  const total = tipsImgs.length;
  tipsPage = Math.max(0, Math.min(total - 1, tipsPage));
  if (!tipsImgEl) return;
  tipsImgEl.onerror = null; tipsImgEl.src = tipsImgs[tipsPage];
  if (tipsPager) tipsPager.textContent = `${tipsPage + 1} / ${total}`;
  if (tipsPrev) tipsPrev.disabled = (tipsPage === 0);
  if (tipsNext) tipsNext.disabled = (tipsPage === total - 1);
}
function openTips(){
  if (!tipsModal) return;
  tipsModal.hidden = false; tipsModal.classList.add('show'); tipsPage = 0; renderTipsPage(); document.body.classList.add('modal-open');
  reportUiEvent('ui_click', { button: 'btnOpenTips' }).catch(()=>{});
}
const btnOpenTips = document.getElementById('btnOpenTips');
btnOpenTips?.addEventListener('click', (e) => { e.preventDefault(); openTips(); });
document.getElementById('actionGroup')?.addEventListener('click', (e) => {
  if (e.target && e.target.closest && e.target.closest('#btnOpenTips')) { e.preventDefault(); openTips(); }
});
function closeTips(){ if (!tipsModal) return; tipsModal.classList.remove('show'); tipsModal.hidden = true; document.body.classList.remove('modal-open'); reportUiEvent('ui_click', { button: 'btnCloseTips' }).catch(()=>{}); }
tipsPrev?.addEventListener('click', () => { tipsPage--; renderTipsPage(); reportUiEvent('tips_page', { page: tipsPage+1 }).catch(()=>{}); });
tipsNext?.addEventListener('click', () => { tipsPage++; renderTipsPage(); reportUiEvent('tips_page', { page: tipsPage+1 }).catch(()=>{}); });
btnCloseTipsTop?.addEventListener('click', closeTips);
btnCloseTipsBottom?.addEventListener('click', closeTips);
tipsImgEl?.addEventListener('click', (e) => {
  const x = e.offsetX; const half = tipsImgEl.clientWidth / 2;
  if (x > half) { tipsPage++; } else { tipsPage--; }
  renderTipsPage();
  reportUiEvent('tips_page', { page: tipsPage+1 }).catch(()=>{});
});
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && tipsModal && !tipsModal.hidden) closeTips(); });

/* Intro comic viewer (keeps behavior but uses safe image candidates) */
{
  const introModal = document.getElementById('introModal');
  const forceIntro = new URL(location.href).searchParams.get('intro');
  const wantIntro  = forceIntro !== '0';
  if (wantIntro && introModal) {
    introModal.hidden = false; introModal.classList.add('show');
    const img     = document.getElementById('comicImage');
    const pager   = document.getElementById('comicPager');
    const btnSkip = document.getElementById('btnSkipIntro');
    const btnEnter= document.getElementById('btnEnterWard');
    const prevBtn = document.getElementById('comicPrev');
    const nextBtn = document.getElementById('comicNext');
    const exts  = ['png','jpg','jpeg','webp'];
    const candidatesFor = (n) => {
      const nn = String(n).padStart(2,'0');
      const list = [];
      exts.forEach(ext => {
        list.push(`/images/comics/${nn}.${ext}`);
        list.push(`/images/comics/${n}.${ext}`);
        list.push(`/images/comic/${nn}.${ext}`);
        list.push(`/images/comic/${n}.${ext}`);
      });
      return list.filter(isSafeImageUrl);
    };
    function tryLoad(el, list){
      let i = 0;
      el.onerror = () => { if (++i < list.length) el.src = list[i]; };
      el.src = list[0] || '';
    }
    let controls = document.getElementById('comicViewerControls');
    if (!controls) {
      controls = document.createElement('div');
      controls.id = 'comicViewerControls';
      controls.style.cssText = `display:flex; justify-content:center; align-items:center; flex-wrap:wrap; gap:8px; margin-top:8px;`;
      const styleBtn = (b) => { if (!b) return; b.style.cssText = `display:inline-flex; align-items:center; justify-content:center; min-width:96px; height:40px; padding:0 14px; border:1px solid #cbd5e1; border-radius:10px; background:#fff; box-shadow:0 4px 14px rgba(2,6,23,.08); font-weight:600; cursor:pointer; user-select:none;`; };
      styleBtn(prevBtn); styleBtn(nextBtn);
      if (prevBtn) prevBtn.textContent = '上一頁';
      if (nextBtn) nextBtn.textContent = '下一頁';
      if (prevBtn) controls.appendChild(prevBtn);
      if (nextBtn) controls.appendChild(nextBtn);
      const viewer = document.getElementById('comicViewer');
      viewer?.parentNode?.insertBefore(controls, viewer.nextSibling);
    }
    let page = 1;
    function setPage(p){
      page = Math.max(1, Math.min(TOTAL, p));
      tryLoad(img, candidatesFor(page));
      if (pager) pager.textContent = `${page} / ${TOTAL}`;
      if (btnEnter) btnEnter.style.display = (page === TOTAL) ? 'inline-block' : 'none';
      img.alt = `情境漫畫第 ${page} 張`;
      reportUiEvent('comic_page', { page }).catch(()=>{});
    }
    img?.addEventListener('click', (e)=>{ const half = img.clientWidth / 2; if (e.offsetX > half) setPage(page+1); else setPage(page-1); });
    prevBtn?.addEventListener('click', (e)=>{ e.preventDefault(); setPage(page-1); });
    nextBtn?.addEventListener('click', (e)=>{ e.preventDefault(); setPage(page+1); });
    async function closeIntroAndStart(){
      introModal.classList.remove('show'); introModal.hidden = true;
      reportUiEvent('comic_skip_or_enter', { action: 'enterward', page }).catch(()=>{});
      await resetServerTimer(); startTimer();
    }
    btnSkip?.addEventListener('click', ()=>{ reportUiEvent('comic_skip_or_enter', { action: 'skip', page }).catch(()=>{}); closeIntroAndStart(); });
    btnEnter?.addEventListener('click', closeIntroAndStart);
    document.addEventListener('keydown', (e)=>{ if (e.key === 'Escape') closeIntroAndStart(); });
    setPage(1);
    function fitComicMaxHeight(){
      const root = document.documentElement; const modal = document.getElementById('introModal');
      if (!modal || !modal.classList.contains('show')) return;
      const navH = Number(getComputedStyle(root).getPropertyValue('--nav-h').replace('px','')) || 70;
      const vh = window.innerHeight; const chrome = 140; const maxH = Math.max(240, vh - navH - chrome);
      root.style.setProperty('--comic-maxh', `${maxH}px`);
    }
    onPageReady('load', fitComicMaxHeight, { passive:true });
    addEventListener('resize', () => requestAnimationFrame(fitComicMaxHeight), { passive:true });
    document.getElementById('introModal')?.addEventListener('transitionend', fitComicMaxHeight, { passive:true });
  } else {
    resetServerTimer().catch(e => console.warn('[init] resetServerTimer failed (continuing):', e)).then(()=>{ startTimer(); });
  }
}

/* ---------- Stage / layout helpers ---------- */
function refreshStageVars(){
  const st = document.getElementById('stage'); if (!st) return;
  const r = st.getBoundingClientRect();
  document.documentElement.style.setProperty('--stage-w', `${Math.round(r.width)}px`);
  document.documentElement.style.setProperty('--stage-h', `${Math.round(r.height)}px`);
  if (typeof layoutBubbles === 'function') requestAnimationFrame(layoutBubbles);
}
function updateBottomInset(){
  const area = document.querySelector('.npc-speech .input-area') || document.querySelector('.npc-speech');
  if (!area) return; const h = area.getBoundingClientRect().height;
  document.documentElement.style.setProperty('--vp-bottom', `${Math.ceil(h + 12)}px`);
}
onPageReady('load', updateBottomInset, { passive:true });
addEventListener('resize', () => requestAnimationFrame(updateBottomInset), { passive:true });
try {
  const ro = new ResizeObserver(() => updateBottomInset());
  const target = document.querySelector('.npc-speech .input-area') || document.querySelector('.npc-speech');
  if (target) ro.observe(target);
} catch {}
onPageReady('load', refreshStageVars, { passive: true });
addEventListener('resize', () => requestAnimationFrame(refreshStageVars), { passive:true });

const bgEl = document.getElementById('imgBG');
bgEl?.addEventListener('load', () => {
  const w = bgEl.naturalWidth, h = bgEl.naturalHeight;
  const ratio = (w && h) ? (w / h) : (16/9);
  document.documentElement.style.setProperty('--bg-ar', String(ratio));
  if (typeof refreshStageVars === 'function') refreshStageVars();
  if (typeof layoutBubbles === 'function') requestAnimationFrame(layoutBubbles);
}, { passive:true });
/* === 動態調整 NPC 比例：跟隨背景圖大小 === */
function updateNpcScale() {
  const stage = document.querySelector('.stage');
  const bg = document.querySelector('.stage-bg');
  if (!stage || !bg) return;

  const bgRect = bg.getBoundingClientRect();
  const baseHeight = bg.naturalHeight || bgRect.height || 1;
  const scale = bgRect.height / baseHeight;
  stage.style.setProperty('--npc-scale', scale);
}

// 當背景圖載入與視窗改變時同步更新 NPC 比例
if (bgEl) {
  bgEl.addEventListener('load', updateNpcScale);
}
window.addEventListener('resize', () => {
  requestAnimationFrame(updateNpcScale);
});

/* ---------- Call doctor/nurse & role switch ---------- */
/* Modified: summonDoctorForExam now supports announce parameter (default true).
   When announce is true the function will locally call speak('doctor', ROLE.doctor.openLine).
   When called from automated flows where a different, context-aware sentence is desired,
   pass announce=false to avoid duplicate or conflicting local speech.
*/
async function summonDoctorForExam(examMode, announce = true) {
    if (typeof nurseLeaveStageIfPresent === 'function') {
    nurseLeaveStageIfPresent();
  }

  ensureNpcVisible('doctor');
  applyRole('doctor');
  await loadHistoryFor('doctor').catch(()=>{});
  setValue('#talkToSelect','doctor');
  if (typeof summon !== 'undefined' && summon.doctor) { summon.doctor.summoned = true; summon.doctor.warned = false; }
  try {
    const { userId: uid, login_count, play_count } = getUserMeta();
    const modeToSend = examMode || computeExamMode();
    reportUiEvent('summon_doctor', { examMode: modeToSend }).catch(()=>{});
    await fetch('/api/chat/action', {
      method: 'POST', credentials:'include',
      headers: { 'Content-Type':'application/json' },
      body: JSON.stringify({ userId: uid, login_count, play_count, text: 'summon_doctor', examMode: modeToSend }),
      cache: 'no-store'
    });
  } catch (e) { console.warn('[summonDoctorForExam] send failed', e); }

  // speak locally if requested (keeps manual-click UX and other callers consistent)
  try {
    if (announce && typeof speak === 'function') {
      const line = (ROLE && ROLE.doctor && ROLE.doctor.openLine) ? ROLE.doctor.openLine : '請問找我幹嘛?';
      speak('doctor', line);
    }
  } catch (e) { /* ignore speak errors */ }
}

const summon = { doctor: { summoned:false, warned:false }, nurse: { summoned:false, warned:false } };

function handleSummonGuard(talkTo) {
  if (summon.doctor.summoned && talkTo !== 'doctor') {
    if (!summon.doctor.warned) {
      ensureNpcVisible('doctor'); applyRole('doctor'); speak('doctor','我先去準備藥物，你先確認病人狀況，確認清楚再呼叫我'); summon.doctor.warned = true; return true;
    } else {
      ensureNpcHidden('doctor'); summon.doctor.summoned = false; summon.doctor.warned = false;
    }
  }
  if (summon.nurse.summoned && talkTo !== 'nurse') {
    if (!summon.nurse.warned) {
      ensureNpcVisible('nurse'); applyRole('nurse'); speak('nurse','我還有急事，你先詢問病人，有問題再找我'); summon.nurse.warned = true; return true;
    } else {
      ensureNpcHidden('nurse'); summon.nurse.summoned = false; summon.nurse.warned = false;
    }
  }
  return false;
}
document.getElementById('btnCallDoctor')?.addEventListener('click', async () => {
  try {
    console.log('[doctor] 呼叫醫師');
    if (typeof pauseTimer === 'function') pauseTimer();
 // ✅ 如果護理師前輩還在場上，先請他下場
    nurseLeaveStageIfPresent();
    ensureNpcVisible('doctor');
    applyRole('doctor');
    speak('doctor', '您好，請問發生什麼事情了？請一次把病人的狀況說完整。');
    if (inputEl) inputEl.placeholder = '一次回報完整病況，送出後即評分並結束本回合';
    if (typeof lockAllCallsAndInput === 'function') lockAllCallsAndInput(false);

    // ✅ 加上語氣傳給後端
    const { userId: uid, login_count, play_count } = getUserMeta();
    
   // ===== 改後（把 examMode: 'strict' 加進去） =====
   const modeToSend = (typeof computeExamMode === 'function') ? computeExamMode() : 'strict';
await fetch('/api/chat/action', {
  method: 'POST',
  credentials: 'include',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    userId: uid,
    login_count,
    play_count,
    action: 'call_doctor',
    tone: modeToSend,     // 保留現有欄位（向後相容）
    examMode: 'strict'  // 新增：明確要求後端使用嚴格考核/語氣
  }),
  cache: 'no-store'
});

  } catch (err) {
    console.error('[doctor] 呼叫醫師失敗', err);
  }
});



document.getElementById('btnCallNurse')?.addEventListener('click', async () => {
  if (EXAM_DOCTOR_ONLY) { ensureNpcVisible('doctor'); applyRole('doctor'); speak('doctor','現在先跟我說明病人的狀況。'); return; }
  ensureNpcVisible('nurse'); speak('nurse', ROLE.nurse.openLine); applyRole('nurse'); setValue('#talkToSelect','nurse');
  summon.nurse.summoned = true; summon.nurse.warned = false;
  try {
    const { userId: uid, login_count, play_count } = getUserMeta();
    reportUiEvent('ui_click', { button: 'btnCallNurse' }).catch(()=>{});
    await fetch('/api/chat/action', { method:'POST', credentials:'include', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ userId: uid, login_count, play_count, text: 'summon_nurse' }), cache:'no-store' });
  } catch {}
});

document.getElementById('talkToSelect')?.addEventListener('change', ()=> {
  if (EXAM_DOCTOR_ONLY) { const sel0 = document.getElementById('talkToSelect'); if (sel0) sel0.value = 'doctor'; speak('doctor','現在先跟我說明病人的狀況。'); return; }
  const sel = document.getElementById('talkToSelect');
  const r = (sel?.value || currentRole || 'patient').toLowerCase();
  reportUiEvent('role_switch', { from: currentRole, to: r }).catch(()=>{});
  if (visibleRoles.has(r)) applyRole(r);
  loadHistoryFor(r);
});

/* ---------- Messaging / sendMessage (uses credentials, avoids exposing sessionKey) ---------- */
const inputEl = document.getElementById('userInput') || document.getElementById('userText');
const sendBtn = document.getElementById('sendBtn') || document.getElementById('btnSend');

function handleGameEnd(d = {}) {
  const passed = d.finalPassed === true || d.pass === true;
  const over = d.gameOver === true;
  if (over || passed || d.nextUrl) {
    try { stopTimer(); } catch {}
    try { lockAllCallsAndInput(true); } catch {}
    clearComaTimer();
    if (d.nextUrl) { location.href = d.nextUrl; return; }
    if (typeof window.showFinalNotice === 'function') {
      window.showFinalNotice({ status: passed || d.examPassed ? 'pass' : (d.examPassed === false ? 'fail' : ''), text: '醫師：' + (d.reply || d.message || d.summary || '（無醫師回覆內容）') + (d.examPassed && d.progressCounted === false ? '（這個案例之前已通過，這次不計入升級。請生成新案例繼續。）' : ''), returnUrl: 'AI_atmosphere.html' });
    } else {
      alert('醫生：' + (d.reply || d.message || d.summary || '（無醫師回覆內容）'));
      location.href = 'AI_atmosphere.html';
    }
  }
}

async function sendMessage() {
  await bindCaseOnce().catch(()=>{});
  await ensureSessionReady();

  const input = inputEl;
  const btn = sendBtn;
  const sel = document.getElementById('talkToSelect');
  const rawText = (input?.value ?? '').trim();
  if (!rawText) { input?.focus(); return; }

  const { userId: uid, login_count, play_count } = getUserMeta();
  const roleNow = (sel?.value || currentRole || 'patient').toLowerCase();
  const patientInComa = !!isComa;
  let extraFinal = {};
  let forcedRole = roleNow;

  if (FINAL_AUTO_MODE) {
    if (!FINAL_ONE_SHOT) return;
    forcedRole = 'doctor';
    extraFinal = { finalExam: true, finalAuto: true, forcedDoctor: true, finalOneShot: true };
  }

  if (!FINAL_AUTO_MODE && handleSummonGuard(forcedRole)) return;

  let decorated = rawText;
  if (forcedRole === 'patient') decorated = `${rawText} [${formatNow()}]`;
  else if (forcedRole === 'doctor') {
    const remainMs = Math.max(0, (deadline || 0) - Date.now());
    decorated = `${rawText} (剩餘 ${fmt(remainMs)})`;
  }
let modeToSend = 'lenient';
try {
  const remainMs = Math.max(0, (deadline || 0) - Date.now());

  // 🔥 邏輯：
  // 時間還沒到 → 嚴厲模式
  // 時間到了或已過 → 溫和模式
  if (remainMs > 0) {
    modeToSend = 'strict';
  } else {
    modeToSend = 'lenient';
  }


} catch (err) {
  console.warn('computeExamMode failed, fallback to time-based mode', err);
}


  reportUiEvent('user_send', { text: rawText, target: forcedRole, patient_in_coma: patientInComa, examMode: modeToSend }).catch(()=>{});
  if (FINAL_AUTO_MODE) try { extraFinal = { ...(extraFinal || {}), examMode: modeToSend }; } catch {}

  const payload = {
    userId: uid,
    role: 'user',
    npcRole: forcedRole,
    text: decorated,
    login_count,
    play_count,
    patient_in_coma: patientInComa,
    examMode: modeToSend,
    extra: { npc_role: forcedRole, patient_in_coma: patientInComa, examMode: modeToSend },
    ...extraFinal
  };

  try {
    const sk = getSessionKey();
    if (sk) payload.sessionKey = String(sk);
  } catch (e) { /* ignore */ }

  if (__DEV__) console.log('[DEBUG] payload', payload);

  btn && (btn.disabled = true);
  input && (input.disabled = true);

  try {
    const r = await fetch('/api/chat/send', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type':'application/json' },
      body: JSON.stringify(payload),
      cache: 'no-store'
    });

    const bodyText = await r.text();
    if (!r.ok) {
      try {
        const j = JSON.parse(bodyText);
        alert(`送出失敗：${j.msg || j.error || r.status}`);
      } catch {
        alert(`送出失敗：HTTP ${r.status}`);
      }
      return;
    }

    let data = null;
    try { data = JSON.parse(bodyText); } catch {}

    if (data?.ok) {
      const who = String(data.npcRole || forcedRole || roleNow).toLowerCase();
      const target = ['patient','family','doctor','nurse'].includes(who) ? who : roleNow;
      if (FINAL_AUTO_MODE) { FINAL_ONE_SHOT = false; lockAllCallsAndInput(true); }
      if (data.npcName) ROLE[target].name = data.npcName;
      if (data.finalExam && data.forcedDoctor) { await (typeof summonDoctorForExam === 'function' ? summonDoctorForExam() : Promise.resolve()); }
      ensureNpcVisible(target);
      speak(target, data.reply || '');
      handleGameEnd(data);
      if (currentRole === target) {
        const titleEl = document.getElementById('titleName');
        if (titleEl) titleEl.textContent = `${ROLE[target].label}：${ROLE[target].name}`;
      }
      if (typeof data.coma === 'boolean') setComa(data.coma);
      if (Number.isFinite(data.remainingMs)) deadline = Date.now() + Math.max(0, data.remainingMs);
      if (data.finalExam && data.forcedDoctor) {
        if (typeof enterExamUI === 'function') enterExamUI();
      }

      // ✅ 【重點：醫師模式 → 顯示醫師回覆彈窗】
      if (target === 'doctor' && !data.gameOver) {
        const reply = data?.doctor_reply || data?.reply || '（醫師暫無回覆內容）';
        const modal = document.getElementById('doctorReplyModal');
        const txtEl = document.getElementById('doctorReplyText');
        if (txtEl) txtEl.textContent = reply;
        if (modal) {
          modal.hidden = false;
          modal.classList.add('show');
        }
        document.getElementById('btnBackToGen2')?.addEventListener('click', () => {
          location.href = 'AI_atmosphere.html';
        });
        document.getElementById('btnCloseDoctorReply')?.addEventListener('click', () => {
          modal.classList.remove('show');
          modal.hidden = true;
        });
      }

      if (input) input.value = '';
    }
  } finally {
    if (!FINAL_LOCKED) {
      btn && (btn.disabled = false);
      input && (input.disabled = false);
    }
  }
}

/* send event bindings */
sendBtn?.addEventListener('click', (e) => { e.preventDefault(); sendMessage(); });
inputEl?.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); } });
/* ---------- Speech to Text（micButton） ---------- */
const micBtn = document.getElementById('micButton');
let speechRecognition = null;
let isListening = false;

// 建立語音辨識物件（優先用標準 SpeechRecognition，退而求其次用 webkit 前綴）
if ('SpeechRecognition' in window || 'webkitSpeechRecognition' in window) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  speechRecognition = new SR();
  speechRecognition.lang = 'zh-TW';        // 主要用中文
  speechRecognition.continuous = false;    // 一段一段
  speechRecognition.interimResults = false;

  // 辨識成功時，把文字塞進輸入框
  speechRecognition.onresult = (event) => {
    try {
      const result = event.results[0][0].transcript || '';
      if (inputEl) {
        // 若原本輸入框有字，就接在後面
        if (inputEl.value && !/\s$/.test(inputEl.value)) {
          inputEl.value += ' ' + result;
        } else {
          inputEl.value += result;
        }
        inputEl.focus();
      }
    } catch (err) {
      console.warn('[speech] onresult error:', err);
    } finally {
      isListening = false;
      micBtn?.classList.remove('listening');
    }
  };

  // 結束時把狀態復原
  speechRecognition.onend = () => {
    isListening = false;
    micBtn?.classList.remove('listening');
  };

  speechRecognition.onerror = (event) => {
    console.warn('[speech] error:', event);
    if (!window.isSecureContext && ['not-allowed', 'service-not-allowed'].includes(event.error)) {
      alert('用教室網址開啟時，瀏覽器不允許使用麥克風，請改用打字。');
    }
    isListening = false;
    micBtn?.classList.remove('listening');
  };
}

// 點擊麥克風按鈕：開始/停止錄音
micBtn?.addEventListener('click', (e) => {
  e.preventDefault();
  if (!speechRecognition) {
    alert('目前的瀏覽器不支援語音輸入，建議使用最新版 Chrome 試試。');
    return;
  }

  if (!isListening) {
    try {
      speechRecognition.start();
      isListening = true;
      micBtn.classList.add('listening');
    } catch (err) {
      console.warn('[speech] start failed:', err);
      isListening = false;
      micBtn.classList.remove('listening');
    }
  } else {
    // 再按一次就停止
    speechRecognition.stop();
  }
});


/* ---------- History & stream (SSE) ----------
   - We use EventSource but we do NOT place sessionKey in the URL.
   - Server must validate session from HttpOnly cookie.
   - Fallback to polling if EventSource unavailable.
*/
let deadline = 0, tHandle = null;
window.__PAUSE_TIMER = false;
function pauseTimer() { try { if (tHandle) clearInterval(tHandle); } catch {} tHandle = null; window.__PAUSE_TIMER = true; }
function stopTimer() { try { if (tHandle) clearInterval(tHandle); } catch {} tHandle = null; setText('#timerText','00:00'); }

function connectChatStream() {
  const { userId: uid } = getUserMeta();
  if (!uid || typeof EventSource === 'undefined') { if (__DEV__) console.warn('[connectChatStream] missing uid or EventSource unsupported'); return; }
  if (window.__chatES) try { window.__chatES.close(); } catch {}
  // Important: sessionKey must not be put in URL. Server must read cookie for auth.
  const qs = `userId=${encodeURIComponent(uid)}`;
  const es = new EventSource(`/api/chat/stream?${qs}`, { withCredentials: true }); // withCredentials is ignored by some browsers; still server should rely on cookie
  window.__chatES = es;
  es.addEventListener('timer', (e) => {
    try {
      if (window.__PAUSE_TIMER) return;
      const d = JSON.parse(e.data || '{}');
      if (Number.isFinite(d.remainingMs)) deadline = Date.now() + Math.max(0, d.remainingMs);
    } catch {}
  });
  es.addEventListener('append', (e) => {
    try {
      const m = JSON.parse(e.data || '{}');
      if (m.type === 'event') { persistLocalEvent({ id: makeId(), ts: nowTs(), action: m.action || 'server_event', details: m }); return; }
      const who = String(m.npc_role || '').toLowerCase();
      if (['patient','family','doctor','nurse'].includes(who)) { ensureNpcVisible(who); speak(who, m.content || ''); }
    } catch {}
  });
  es.addEventListener('finalNotice', (e) => { try { handleGameEnd(JSON.parse(e.data || '{}')); } catch {} });
  es.addEventListener('complete', (e) => { try { const d = JSON.parse(e.data || '{}'); handleGameEnd({ gameOver:true, nextUrl: d.nextUrl }); } catch {} });
  es.onerror = () => { try { es.close(); } catch {} setTimeout(connectChatStream, 2000); };
}

/* loadHistoryFor: fetch history via credentials: include */
async function loadHistoryFor(role) {
  const { userId: uid, login_count, play_count } = getUserMeta();
  const sig = encodeURIComponent(JSON.stringify({ chief: pa?.chief_complaint ?? null, pain: pa?.pain_location ?? null }));
  const case_id = meta.case_id ?? pr.ID ?? '';
  const url = `/api/chat/history?userId=${encodeURIComponent(uid)}&role=${encodeURIComponent(role)}&login_count=${login_count}&play_count=${play_count}&case_id=${encodeURIComponent(case_id)}&sig=${sig}`;
  try {
    const r = await fetch(url, { credentials: 'include', cache:'no-store' });
    if (!r.ok) return;
    const data = await r.json();
    if (data?.ok && Array.isArray(data.items)) {
      for (const m of data.items) {
        if (m.role !== 'assistant') continue;
        const who = String(m.npc_role || role).toLowerCase();
        if (!['patient','family','doctor','nurse'].includes(who)) continue;
        if (!visibleRoles.has(who)) ensureNpcVisible(who);
        speak(who, m.content ?? '');
      }
    }
  } catch (e) { if (__DEV__) console.warn('[loadHistoryFor] failed', e); }
}

/* ---------- Timer & reset ---------- */
const urlObj = new URL(location.href);
const defaultByLevel = (lv) => (lv <= 1 ? 12 : (lv === 2 ? 10 : 8));
const tParam = urlObj.searchParams.get('t');
const maybeT = Number(tParam);
const override = (tParam !== null && tParam !== '' && Number.isFinite(maybeT)) ? maybeT : null;
const mins = Math.max(1, override ?? defaultByLevel((getUserMeta().users_level || 1)));

function fmt(ms){ const m=Math.floor(ms/60000), s=Math.floor((ms%60000)/1000); return `${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`; }
function formatNow(ts = new Date()) { const pad = (n) => String(n).padStart(2, '0'); return `${pad(ts.getHours())}:${pad(ts.getMinutes())}`; }

function startTimer(){
  if (tHandle) return;
  window.__PAUSE_TIMER = false;
  deadline = Date.now() + mins*60_000;
  setText('#timerDeadline', `（結束時間：${new Date(deadline).toLocaleTimeString()}）`);
  scheduleComaNotifier();
  const tick = () => {
    const remain = Math.max(0, deadline - Date.now());
    setText('#timerText', fmt(remain));
    if (remain === 0) {
      clearInterval(tHandle); tHandle = null;
      try { if (!FINAL_AUTO_MODE) startAutoFinalExam(); } catch (e) { console.warn('[timeup] startAutoFinalExam failed', e); }
    }
  };
  tHandle = setInterval(tick, 250); tick();
}

async function startAutoFinalExam(){
  FINAL_AUTO_MODE = true; FINAL_ONE_SHOT = true;
  if (typeof enterExamUI === 'function') enterExamUI();

  // 叫醫生進來，但不使用 openLine（所以 announce = false）
  if (typeof summonDoctorForExam === 'function') { 
    await summonDoctorForExam(undefined, false); 
  } else {
    ensureNpcVisible('doctor'); 
    applyRole('doctor'); 
    setValue('#talkToSelect','doctor');
  }

  // 👉 時間到的專屬台詞（你要求的台詞）
  if (typeof speak === 'function') {
    speak('doctor', '病人現在狀況不好了，請告訴我病人資訊');
  }
  if (inputEl) inputEl.placeholder = '一次回報完整病況，送出後即評分並結束本回合';

  lockAllCallsAndInput(false);
}


async function resetServerTimer(){
  const { userId: uid, login_count, play_count } = getUserMeta();
  const durationMs = mins * 60_000;
  try {
    await fetch('/api/chat/reset', {
      method: 'POST', credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ userId: uid, durationMs, login_count, play_count }),
      cache: 'no-store'
    });
    BIND_CASE_P = null;
    try { await bindCaseOnce(); } catch (e) { console.warn('[resetServerTimer] bindCaseOnce after reset failed', e); }
    try { connectChatStream(); } catch (e) { console.warn('[resetServerTimer] connectChatStream failed', e); }
  } catch (e) { console.warn('[resetServerTimer] fail', e); }
}

/* ---------- Initialization on DOMContentLoaded ---------- */
onPageReady('DOMContentLoaded', async () => {
  // Persist query fields but avoid storing sensitive tokens
  try {
    // parse query and persist non-sensitive fields
    const params = new URLSearchParams(location.search);
    const userIdQ = params.get('userId') || params.get('user_id') || params.get('id');
    const emailQ = params.get('email');
    const nameQ = params.get('name');
    const pictureQ = params.get('picture') || params.get('userAvatar');
    const usersLevelQ = params.get('users_level') || params.get('usersLevel') || params.get('level');
    const loginCountQ = params.get('loginCount') || params.get('login_count');
    const playCountQ = params.get('playCount') || params.get('play_count');
    if (userIdQ) safeSetLocal('userId', String(userIdQ));
    if (emailQ) safeSetLocal('userEmail', String(emailQ));
    if (nameQ) safeSetLocal('userName', String(nameQ));
    if (pictureQ) safeSetLocal('userAvatar', String(pictureQ));
    if (usersLevelQ) safeSetLocal('users_level', String(usersLevelQ));
    if (loginCountQ) safeSetLocal('loginCount', String(loginCountQ));
    if (playCountQ) safeSetLocal('playCount', String(playCountQ));
    // level_times handling: try JSON.parse then store
    const rawLevel = params.get('level_times') ?? params.get('levelTimes') ?? params.get('level_time');
    if (rawLevel) {
      try {
        if ((rawLevel[0] === '{' && rawLevel.slice(-1) === '}') || (rawLevel[0] === '[' && rawLevel.slice(-1) === ']')) {
          const parsed = JSON.parse(rawLevel);
          safeSetLocal('levelTimes', JSON.stringify(parsed)); safeSetLocal('level_times', JSON.stringify(parsed));
        } else { safeSetLocal('levelTimes', rawLevel); safeSetLocal('level_times', rawLevel); }
      } catch { safeSetLocal('levelTimes', rawLevel); safeSetLocal('level_times', rawLevel); }
    }
  } catch (e) { console.warn('[init] persist query failed', e); }

  // Non-blocking bind & session prep
  if (caseId) { try { await bindCaseOnce(); } catch {} }
  await ensureSessionReady();
  await loadHistoryFor('patient');
  connectChatStream();

  // Ensure coma scheduling respects user settings
  try { scheduleComaNotifier(); } catch (e) { console.warn('[coma] schedule init failed', e); }

}, { passive: true });

/* ---------- Exposed safe helpers (minimal) ----------
   We expose only non-sensitive helpers. For dev convenience, when __DEV__ is true we expose more.
*/
if (__DEV__) {
  window.__DIALOGUE_DEBUG = {
    reportUiEvent,
    notifyPatientComa,
    enterComa,
    setSessionKey, // only for dev testing; server SHOULD set cookie in production
  };
}
