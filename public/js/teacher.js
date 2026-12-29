"use strict";
// 教師端。所有文字都用 textContent 放進畫面，學生打的字不會被當成 HTML 執行。

const ROLE = { learner: "學員", patient: "病人", family: "家屬", nurse: "護理師", doctor: "醫師" };
const EVENTS = {
  summon_doctor: "呼叫醫師", call_doctor: "呼叫醫師", auto_call_doctor: "時間到，自動呼叫醫師",
  patient_coma: "病人進入半昏迷",
};
const STATUS = { correct: "正確", missing: "沒提到", incorrect: "不正確" };

const state = { tab: "live", live: [], liveAt: 0, durations: {}, student: null, round: null, filter: "all", topics: [] };

// ---------- 小工具 ----------

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function say(text, bad = false) {
  const msg = document.getElementById("msg");
  msg.textContent = text || "";
  msg.classList.toggle("bad", bad);
}

async function api(path, body) {
  const options = { credentials: "same-origin", cache: "no-store" };
  if (body !== undefined) {
    Object.assign(options, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }
  const response = await fetch(path, options);
  if (response.status === 401) { location.replace("login.html"); throw new Error("請先登入"); }
  const data = await response.json().catch(() => ({}));
  if (response.status === 403 && path === "/api/teacher/me") { location.replace("AI_atmosphere.html"); throw new Error(""); }
  if (!response.ok || data.ok === false) throw new Error(data.error || `發生錯誤（${response.status}）`);
  return data;
}

function clock(ms) {
  const total = Math.max(0, Math.round(ms / 1000));
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  const time = d.toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
  return today ? `今天 ${time}` : `${d.getMonth() + 1}/${d.getDate()} ${time}`;
}

function ago(seconds) {
  if (seconds == null) return "今天還沒上線";
  if (seconds < 60) return "剛剛有操作";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分鐘前有操作`;
  return `${Math.floor(seconds / 3600)} 小時前有操作`;
}

function avatar(student) {
  return el("span", { class: "t-avatar", "aria-hidden": "true", text: (student.name || "?").slice(0, 1) });
}

// ---------- 分頁 ----------

function showTab(tab) {
  state.tab = tab;
  for (const button of document.querySelectorAll("[data-tab]")) button.setAttribute("aria-selected", String(button.dataset.tab === tab));
  for (const panel of document.querySelectorAll(".t-panel")) panel.hidden = panel.id !== `tab-${tab}`;
  if (tab === "live") loadLive();
  if (tab === "roster") { loadClass(); loadRoster(); search(); }
  if (tab === "records") loadRecords();
}

// ---------- 即時狀況 ----------

async function loadLive() {
  try {
    const data = await api("/api/teacher/live");
    state.live = data.items;
    state.durations = data.durations;
    state.liveAt = Date.now();
    renderLive();
    document.getElementById("liveUpdated").textContent = "每 5 秒自動更新";
  } catch (error) { say(error.message, true); }
}

function renderLive() {
  const grid = document.getElementById("liveGrid");
  const items = state.live;
  const count = (fn) => items.filter(fn).length;
  document.getElementById("liveCounts").replaceChildren(
    el("span", { class: "t-chip" }, `共 ${items.length} 位`),
    el("span", { class: "t-chip practicing" }, `練習中 ${count((s) => s.state === "practicing")}`),
    el("span", { class: "t-chip online" }, `在線上 ${count((s) => s.online)}`),
  );
  if (!items.length) {
    grid.replaceChildren(el("p", { class: "t-empty" }, "名下還沒有學生。到「學生名單」加入學生。"));
    return;
  }
  // 練習中的排前面，再來是在線上的
  const order = { practicing: 0, timeup: 1, generating: 2, passed: 3, failed: 3, idle: 4 };
  const sorted = [...items].sort((a, b) => (order[a.state] - order[b.state]) || (b.online - a.online) || a.name.localeCompare(b.name));
  grid.replaceChildren(...sorted.map(liveCard));
}

function liveCard(s) {
  const elapsed = Date.now() - state.liveAt;
  const remaining = s.remainingMs == null ? null : Math.max(0, s.remainingMs - elapsed);
  const total = state.durations[s.level] || 1;
  const card = el("button", { class: `t-card ${s.state}`, type: "button", onclick: () => openStudent(s.id) },
    el("div", { class: "t-card-top" },
      avatar(s),
      el("div", { class: "t-card-name" },
        el("strong", { text: s.name }),
        el("small", {}, `第 ${s.level} 級 · ${s.online ? (s.inWard ? "在病房頁面" : "在線上") : ago(s.lastSeenSec)}`)),
      el("span", { class: `t-dot ${s.online ? "on" : ""}`, title: s.online ? "在線上" : "離線" })),
    el("div", { class: "t-card-status" },
      el("span", { class: `t-badge ${s.state}` }, s.label),
      remaining != null && s.state === "practicing" ? el("span", { class: "t-timer", "data-deadline": Date.now() + remaining }, `剩 ${clock(remaining)}`) : null),
    remaining != null && s.state === "practicing"
      ? el("div", { class: "t-progress" }, el("i", { style: `width:${Math.min(100, 100 * remaining / total)}%` })) : null,
    s.round ? el("p", { class: "t-card-case" }, [s.round.topic, s.round.diagnosis].filter(Boolean).join(" · ") || "案例") : null,
    s.round ? el("p", { class: "t-card-meta" }, `已問 ${s.turns} 句`) : null,
    s.recent.length ? el("ul", { class: "t-recent" }, s.recent.map((line) => el("li", { class: line.speaker },
      el("b", {}, line.speaker === "learner" ? `學員→${ROLE[line.to] || ""}` : ROLE[line.speaker] || ""), " ", line.text))) : null,
  );
  return card;
}

// 每秒更新倒數，不用每秒問伺服器
setInterval(() => {
  if (state.tab !== "live") return;
  for (const timer of document.querySelectorAll(".t-timer")) {
    timer.textContent = `剩 ${clock(Number(timer.dataset.deadline) - Date.now())}`;
  }
}, 1000);
setInterval(() => { if (state.tab === "live" && !document.hidden) loadLive(); }, 5000);

// ---------- 本堂課程 ----------

async function loadCourse() {
  const data = await api("/api/teacher/me");
  document.getElementById("teacherName").textContent = `登入身分：${data.name || "教師"}`;
  state.topics = data.topics;
  renderCourse(data.course);
}

function renderCourse(selected) {
  const box = document.getElementById("topics");
  box.replaceChildren(...state.topics.map((topic) => el("label", { class: "t-topic" },
    el("input", { type: "checkbox", value: topic.code, checked: selected.includes(topic.code) }),
    el("span", { text: topic.label }))));
  const names = state.topics.filter((t) => selected.includes(t.code)).map((t) => t.label);
  document.getElementById("courseNow").textContent = `目前：${names.length ? names.join("、") : "不限主題"}`;
}

async function saveCourse() {
  const codes = [...document.querySelectorAll("#topics input:checked")].map((input) => input.value);
  try {
    const data = await api("/api/teacher/course", { codes });
    renderCourse(data.course);
    say("已儲存本堂課程。");
  } catch (error) { say(error.message, true); }
}

// ---------- 學生名單 ----------

async function loadRoster() {
  try {
    const data = await api("/api/teacher/live");
    state.live = data.items;
    const list = document.getElementById("rosterList");
    document.getElementById("rosterCount").textContent = `${data.items.length} 位`;
    list.replaceChildren(...(data.items.length ? data.items.map((s) => el("li", {},
      avatar(s),
      el("div", { class: "t-who" }, el("strong", { text: s.name }), el("small", { text: `${s.account} · 第 ${s.level} 級` })),
      s.classAccount ? el("button", { class: "t-btn small", type: "button", onclick: () => resetPassword(s) }, "重設密碼") : null,
      el("button", { class: "t-btn small", type: "button", onclick: () => removeStudent(s) }, "移除"))) :
      [el("li", { class: "t-empty" }, "還沒有學生。")]));
  } catch (error) { say(error.message, true); }
}

// 教室登入：只有 .env 設定 LAN_ACCESS=on 時才顯示
async function loadClass(action) {
  try {
    renderClass(await api("/api/teacher/class", action && { action }));
  } catch (error) { say(error.message, true); }
}

function renderClass(data) {
  const box = document.getElementById("classBox");
  box.hidden = !data.enabled;
  if (!data.enabled) return;
  const change = () => { if (!data.code || confirm("換新代碼後，舊代碼就不能登入了。已經登入的學生不受影響。")) loadClass("new"); };
  box.replaceChildren(
    el("div", {}, el("h2", {}, "教室登入"),
      data.urls.length
        ? el("p", { class: "t-hint" }, "學生連上同一個網路後開啟：", data.urls.map((url) => el("code", { class: "t-url" }, `${url}/login.html`)))
        : el("p", { class: "t-hint" }, "找不到教室網路的位址，請確認這台電腦已連上網路。")),
    el("div", { class: "t-code" }, el("small", {}, "班級代碼"), el("strong", {}, data.code || "已關閉")),
    el("div", { class: "t-actions" },
      el("button", { class: "t-btn primary", type: "button", onclick: change }, data.code ? "換新代碼" : "開放登入"),
      data.code ? el("button", { class: "t-btn", type: "button", onclick: () => loadClass("close") }, "關閉登入") : null));
}

async function resetPassword(s) {
  if (!confirm(`要重設 ${s.name} 的密碼嗎？他會被登出，下次要選「第一次使用」設定新密碼。練習紀錄不變。`)) return;
  try {
    await api("/api/teacher/students/reset-password", { studentId: s.id });
    say(`已重設 ${s.name} 的密碼。`);
  } catch (error) { say(error.message, true); }
}

let searchTimer = 0;
function search() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const q = document.getElementById("search").value.trim();
    try {
      const data = await api(`/api/teacher/users?q=${encodeURIComponent(q)}`);
      const list = document.getElementById("searchList");
      list.replaceChildren(...(data.items.length ? data.items.map((u) => el("li", {},
        avatar(u),
        el("div", { class: "t-who" }, el("strong", { text: u.name }), el("small", { text: `${u.account} · 第 ${u.level} 級` })),
        u.mine ? el("span", { class: "t-tag" }, "已在名下")
          : u.teacherName ? el("span", { class: "t-tag muted" }, `${u.teacherName} 老師的學生`)
          : el("button", { class: "t-btn small primary", type: "button", onclick: () => addStudent(u) }, "加入"))) :
        [el("li", { class: "t-empty" }, "找不到符合的帳號。")]));
    } catch (error) { say(error.message, true); }
  }, 250);
}

async function addStudent(u) {
  try {
    await api("/api/teacher/students/add", { studentId: u.id });
    say(`已把 ${u.name} 加入名下。`);
    loadRoster(); search();
  } catch (error) { say(error.message, true); }
}

async function removeStudent(s) {
  if (!confirm(`要把 ${s.name} 從名下移除嗎？練習紀錄不會刪除，重新加入後還看得到。`)) return;
  try {
    await api("/api/teacher/students/remove", { studentId: s.id });
    say(`已移除 ${s.name}。`);
    if (state.student === s.id) state.student = null;
    loadRoster(); search();
  } catch (error) { say(error.message, true); }
}

// ---------- 練習紀錄 ----------

function openStudent(id) {
  state.student = id;
  state.round = null;
  showTab("records");
}

async function loadRecords() {
  try {
    if (!state.live.length) state.live = (await api("/api/teacher/live")).items;
    const list = document.getElementById("pickStudent");
    list.replaceChildren(...(state.live.length ? [...state.live].sort((a, b) => a.name.localeCompare(b.name)).map((s) =>
      el("li", {}, el("button", { type: "button", class: s.id === state.student ? "on" : "", onclick: () => { state.student = s.id; state.round = null; loadRecords(); } },
        avatar(s), el("span", { text: s.name })))) :
      [el("li", { class: "t-empty" }, "名下還沒有學生。")]));
    if (state.student) await loadRounds(); else {
      document.getElementById("pickRound").replaceChildren();
      document.getElementById("detail").replaceChildren(el("p", { class: "t-empty" }, "先選一位學生，再選一次練習。"));
    }
  } catch (error) { say(error.message, true); }
}

async function loadRounds() {
  const student = state.live.find((s) => s.id === state.student);
  document.getElementById("roundsTitle").textContent = student ? `${student.name} 的練習` : "練習";
  const data = await api(`/api/teacher/rounds?student=${state.student}`);
  const list = document.getElementById("pickRound");
  list.replaceChildren(...(data.items.length ? data.items.map((r) => el("li", {},
    el("button", { type: "button", "data-id": r.round_id, class: r.round_id === state.round ? "on" : "", onclick: () => openRound(r.round_id) },
      el("span", { class: "t-round-top" }, el("strong", { text: when(r.started_at) }), resultBadge(r)),
      el("small", { text: [r.topic, r.diagnosis].filter(Boolean).join(" · ") || "案例" }),
      el("small", { text: `問了 ${r.turns} 句` }))))
    : [el("li", { class: "t-empty" }, "還沒有練習紀錄。")]));
  if (!state.round && data.items.length) openRound(data.items[0].round_id);
  if (!data.items.length) document.getElementById("detail").replaceChildren(el("p", { class: "t-empty" }, "這位學生還沒有練習紀錄。"));
}

function resultBadge(r) {
  if (r.status === "finished") return el("span", { class: `t-badge ${r.passed ? "passed" : "failed"}` }, r.passed ? "通過" : "未通過");
  const live = state.live.find((s) => s.round && s.round.round_id === r.round_id);
  if (live && (live.state === "practicing" || live.state === "timeup")) return el("span", { class: "t-badge practicing" }, "練習中");
  return el("span", { class: "t-badge idle" }, "未回報");
}

async function openRound(roundId) {
  state.round = roundId;
  try {
    const data = await api(`/api/teacher/round?student=${state.student}&round=${roundId}`);
    renderRound(data.round, data.lines);
  } catch (error) { say(error.message, true); }
}

function renderRound(r, lines) {
  const student = state.live.find((s) => s.id === state.student);
  const start = new Date(r.started_at).getTime();
  const end = r.ended_at ? new Date(r.ended_at).getTime() : (lines.length ? new Date(lines.at(-1).ts).getTime() : start);
  const detail = document.getElementById("detail");

  const head = el("header", { class: "t-detail-head" },
    el("div", {},
      el("h2", {}, `${student ? student.name : ""}｜${when(r.started_at)}`),
      el("p", { class: "t-hint" }, [r.topic && `主題：${r.topic}`, r.diagnosis && `診斷：${r.diagnosis}`, r.patient_name && `病人：${r.patient_name}`,
        r.level && `第 ${r.level} 級`, `用時 ${clock(end - start)}`].filter(Boolean).join("　"))),
    el("div", { class: "t-detail-tools" }, resultBadge(r), el("button", { class: "t-btn small", type: "button", onclick: () => window.print() }, "列印")));

  const exam = r.items && r.items.length ? el("section", { class: "t-exam" },
    el("h3", {}, "向醫師的回報"),
    el("blockquote", { text: r.report || "" }),
    el("div", { class: "t-items" }, r.items.map((item) => el("div", { class: `t-item ${item.status}` },
      el("span", { class: "t-item-label" }, item.label),
      el("span", { class: "t-item-status" }, STATUS[item.status] || "—"),
      item.evidence.length ? el("small", {}, `「${item.evidence.join("」「")}」`) : null))),
    r.feedback ? el("p", { class: "t-feedback" }, el("b", {}, "醫師回饋："), r.feedback) : null)
    : el("p", { class: "t-note" }, "這次練習還沒有向醫師回報。");

  const roles = ["all", "patient", "family", "nurse", "doctor"];
  const chats = lines.filter((line) => line.kind === "chat");
  const filters = el("div", { class: "t-filters" }, roles.map((role) => {
    const n = role === "all" ? chats.length : chats.filter((l) => (l.speaker === "learner" ? l.to : l.speaker) === role).length;
    return el("button", { type: "button", class: state.filter === role ? "on" : "", onclick: () => { state.filter = role; renderRound(r, lines); } },
      `${role === "all" ? "全部" : ROLE[role]} ${n}`);
  }));

  const shown = lines.filter((line) => {
    if (line.kind === "event") return state.filter === "all" && EVENTS[line.type];
    return state.filter === "all" || (line.speaker === "learner" ? line.to : line.speaker) === state.filter;
  });
  const talk = el("ol", { class: "t-talk" }, shown.map((line) => {
    const at = clock(new Date(line.ts).getTime() - start);
    if (line.kind === "event") return el("li", { class: "t-event" }, `${at}　${EVENTS[line.type]}`);
    const learner = line.speaker === "learner";
    const who = learner ? `學員 → ${ROLE[line.to] || line.to}` : ROLE[line.speaker] || line.speaker;
    return el("li", { class: `t-line ${learner ? "learner" : line.speaker}` },
      el("div", { class: "t-bubble" }, el("span", { class: "t-who-line" }, who, el("time", {}, at)), el("p", { text: line.text })));
  }));

  detail.replaceChildren(head, exam, el("h3", {}, "完整對話"), filters,
    shown.length ? talk : el("p", { class: "t-empty" }, "沒有對話。"));
  for (const button of document.querySelectorAll("#pickRound button")) {
    button.classList.toggle("on", button.dataset.id === state.round);
  }
}

// ---------- 開始 ----------

async function logout() {
  try { await api("/api3001/auth/logout", {}); } catch (_) { /* 已登出也沒關係 */ }
  localStorage.clear(); sessionStorage.clear();
  location.replace("login.html");
}

window.addEventListener("DOMContentLoaded", async () => {
  for (const button of document.querySelectorAll("[data-tab]")) button.addEventListener("click", () => showTab(button.dataset.tab));
  document.getElementById("saveCourse").addEventListener("click", saveCourse);
  document.getElementById("clearCourse").addEventListener("click", () => {
    for (const input of document.querySelectorAll("#topics input")) input.checked = false;
  });
  document.getElementById("search").addEventListener("input", search);
  document.getElementById("logoutBtn").addEventListener("click", logout);
  try {
    await loadCourse();
    showTab("live");
  } catch (error) { if (error.message) say(error.message, true); }
});
