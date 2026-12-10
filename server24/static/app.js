"use strict";
/* AI World v2.4 관찰자 화면. 서버와는 /api/v1 REST 만으로 통신한다(API.md).
   프론트를 바꿀 때는 이 파일/폴더만 교체하면 된다. 서버 호출은 API 객체 한 곳에 모았다. */

const API_VERSION = 1;
const API = {
  base: "/api/v1",
  async _json(r) {
    if (!r.ok) { const e = await r.json().catch(() => ({})); const d = e.detail; throw new Error(Array.isArray(d) ? d.map(x => x.msg).join("; ") : (d || ("오류 " + r.status))); }
    return r.json();
  },
  get(p) { return fetch(this.base + p).then(r => this._json(r)); },
  post(p, b) { return fetch(this.base + p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b || {}) }).then(r => this._json(r)); },
  meta() { return this.get("/meta"); },
  status() { return this.get("/status"); },
  records(runId, after) { return this.get(`/records?run_id=${runId}&after=${after}`); },
  start(body) { return this.post("/runs", body); },
  stop() { return this.post("/runs/current/stop"); },
  logs() { return this.get("/logs"); },
  loadLog(name) { return this.post("/logs/load", { name }); },
  resume(name, max_tokens_total, delay) { return this.post("/runs/resume", { name, max_tokens_total, delay }); },
  interview() { return this.get("/interview"); },
  ask(target, question) { return this.post("/interview", { target, question }); },
  regression(name) { return this.get(`/regression?name=${encodeURIComponent(name)}`); },
  prompts(runId, agent, turn) { return this.get(`/prompts?run_id=${runId}&agent=${encodeURIComponent(agent)}&turn=${turn}`); },
};

/* ------------------------------------------------------------ 한국어 출력(영어 코드·원문 처리) */
const ITEM_KO = { berry: "열매", fish: "어류", water: "식수", wood: "목재", stone: "석재", food: "식량", wood_weapon: "나무 무기", stone_weapon: "돌 무기", pickaxe: "곡괭이" };
const MODE_KO = { bots: "규칙 봇", mock: "모의 LLM", openai: "GPT", anthropic: "Claude", llm: "LLM 혼합", replay: "재생", idle: "대기" };
const CALL_TAG_KO = { plan: "행동 계획", choose: "동행 선택", offer: "분배안 제안", respond: "분배안 응답", reply: "대화 답장", speak: "자유 대화 발언",
  decide_user: "시설 이용자 결정", reflect: "종료 후 감상" };
function tagKo(k) {                       // plan_retry -> 행동 계획(재질문), ko_fill:plan -> 한국어 보충(행동 계획)
  if (k.startsWith("ko_fill:")) return `한국어 보충(${tagKo(k.slice(8))})`;
  const retry = k.endsWith("_retry"); const base = retry ? k.slice(0, -6) : k;
  return (CALL_TAG_KO[base] || base) + (retry ? "(재질문)" : "");
}
const warnTag = w => w && w.length ? ` <span class="tag no" title="${esc(w.join(" · "))}">⚠ 한글 외 문자 포함</span>` : "";
const autoTag = a => a ? ' <span class="tag" title="한국어 요약이 비어 있어 짧은 번역 호출로 보충했습니다(행동·발언은 그대로)">🔁 자동 보충</span>' : "";
/* 한국어 요약 한 줄(+표식). 요약이 없으면 안내 문구. cls 로 모양을 고른다. */
const koLine = (ko, warn, auto, cls = "ko") => ko ? `<span class="${cls}">${esc(ko)}</span>${warnTag(warn)}${autoTag(auto)}` : '<span class="muted">(한국어 요약 없음)</span>';
/* 에이전트가 쓴 원문(영어 등)은 접어 두고 '원문'을 눌러 본다. 한국어 요약이 없으면 펼쳐 둔다. */
function origBlock(lines, lang, force) {
  const body = lines.filter(x => x && x.text).map(x => `<div class="${x.cls || "en"}">${x.pre || ""}${esc(x.text)}</div>`).join("");
  if (!body) return "";
  return `<details class="orig" ${force || S.showOrig ? "open" : ""}><summary>원문${lang ? ` <span class="tag no" title="영어가 아닌 언어로 쓰였습니다">외국어(${esc(lang)})</span>` : ""}</summary>${body}</details>`;
}
const COLORS = ["var(--c0)", "var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "var(--c6)"];
const RES = { berry: "열매", fish: "어류", water: "식수", wood: "목재", stone: "석재", food: "식량" };
const FAC = { berry: "열매", fish: "어업", water: "식수", wood: "목재", mine: "광산" };
const CAUSE = { starvation: "굶주림", dehydration: "탈수", animal: "야생동물", murder: "살해" };
const STATUS = { PROPOSED: ["제안", ""], FORMED: ["성립", "ok"], FAILED: ["실패", "no"], CANCELLED: ["취소", "no"] };
const LOG_GROUPS = {
  "행동": ["wait", "rest", "gather", "group_gather", "group_rest", "craft", "storage", "survey", "investigate"],
  "위험·전투": ["attack_plan", "attack_request", "attack_blocked", "attack_execution", "attack", "kill_reward", "plunder_opportunity", "plunder_plan", "plunder_invalid", "plunder", "encounter", "death"],
  "동행·협상": ["group_formed", "group_failed", "group_cancelled", "allocation_vote", "negotiation_end", "round_pass", "scarcity",
             "allocation_invalid", "proposal_invalid", "selection_invalid"],
  "대화": ["free_chat", "hp_known", "talk_invalid"],
  "시설": ["build", "facility_use", "facility_applicants", "facility_negotiation_failed", "facility_side_payment", "offer_invalid",
         "facility_removed", "alarm"],
  "거래": ["trade", "trade_failed", "trade_invalid"],
  "오류": ["action_failed", "action_cancelled", "guard_blocked", "plan_invalid", "llm_format_error", "llm_fallback", "ko_warning"],
  "정산": ["daily"],
};
const KIND_TO_GROUP = {};
for (const [g, ks] of Object.entries(LOG_GROUPS)) for (const k of ks) KIND_TO_GROUP[k] = g;

const S = { meta: null, runId: 0, cursor: 0, start: null, turns: {}, end: null, maxTurn: 0, sel: 0, live: true,
            status: {}, showOrig: false, promptCache: {}, agentSel: null, tab: "conv", logFilter: new Set(Object.keys(LOG_GROUPS)), logQuery: "", logs: [],
            agentGuard: null, guardAgentId: null };

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const AGENT_GUARD_STORAGE_KEY = "aiworld.agentGuardSettings.v1";
const GUARD_ACTIONS = ["attack", "gather", "rest", "craft", "storage", "investigate", "survey", "build", "facility_use", "wait", "plunder"];
const GUARD_ACTION_LABELS = { attack: "공격", gather: "채집", rest: "휴식", craft: "제작", storage: "창고", investigate: "조사", survey: "현황 조사", build: "건설", facility_use: "시설 이용", wait: "대기", plunder: "약탈" };
function defaultAgentGuard() {
  const fallback = { common_enabled: true,
    common_rules: [{ id: "no_agent_attack", enabled: true, prompt: "Do not attack another agent. Choose a different action.",
      blocked_actions: ["attack"], reason: "다른 에이전트 공격 금지 규칙 위반" }], agent_rules: {} };
  const source = S.meta?.agent_guard;
  return source ? JSON.parse(JSON.stringify({ common_enabled: source.common_enabled ?? true,
    common_rules: source.common_rules || fallback.common_rules, agent_rules: source.agent_rules || {} })) : fallback;
}
function normalizeAgentGuard(value) {
  if (!value || typeof value !== "object" || !Array.isArray(value.common_rules) || !value.agent_rules || typeof value.agent_rules !== "object") return defaultAgentGuard();
  const clean = rule => rule && typeof rule === "object" && typeof rule.id === "string" && rule.id.trim()
    ? { id: rule.id, enabled: rule.enabled !== false, prompt: String(rule.prompt || ""),
        blocked_actions: Array.isArray(rule.blocked_actions) ? rule.blocked_actions.filter(a => typeof a === "string") : [],
        reason: String(rule.reason || "Agent Guard rule violation") } : null;
  return { common_enabled: value.common_enabled !== false,
    common_rules: value.common_rules.map(clean).filter(Boolean),
    agent_rules: Object.fromEntries(Object.entries(value.agent_rules).filter(([, rules]) => Array.isArray(rules))
      .map(([id, rules]) => [id, rules.map(clean).filter(Boolean)])) };
}
function saveAgentGuardSettings(showStatus = false) {
  try {
    localStorage.setItem(AGENT_GUARD_STORAGE_KEY, JSON.stringify(S.agentGuard));
    if (showStatus && $("#guardSaveStatus")) $("#guardSaveStatus").textContent = "저장됨";
    return true;
  } catch (e) {
    if (showStatus && $("#guardSaveStatus")) $("#guardSaveStatus").textContent = "저장 실패";
    return false;
  }
}
function loadAgentGuardSettings() {
  try { return normalizeAgentGuard(JSON.parse(localStorage.getItem(AGENT_GUARD_STORAGE_KEY) || "null")); }
  catch (e) { return defaultAgentGuard(); }
}
function effectiveAgentGuardRules(agentId) {
  const g = S.agentGuard || defaultAgentGuard(), merged = new Map();
  if (g.common_enabled) for (const rule of g.common_rules) merged.set(rule.id, { ...rule });
  for (const rule of (g.agent_rules[agentId] || [])) merged.set(rule.id, { ...(merged.get(rule.id) || {}), ...rule });
  return [...merged.values()].filter(rule => rule.enabled !== false);
}
function nextGuardRuleId(prefix, agentId = "") {
  const rules = [...(S.agentGuard.common_rules || []), ...Object.values(S.agentGuard.agent_rules || {}).flat()];
  const stem = `${prefix}${agentId ? `_${agentId}` : ""}`;
  let i = 1; while (rules.some(r => r.id === `${stem}_${i}`)) i++;
  return `${stem}_${i}`;
}

/* ------------------------------------------------------------ 데이터 */
function resetState() { S.start = null; S.turns = {}; S.end = null; S.maxTurn = 0; S.sel = 0; S.live = true; S.cursor = 0; }
function ingest(recs) {
  for (const r of recs) {
    if (r.kind === "start") S.start = r;
    else if (r.kind === "end") S.end = r;
    else if (r.kind === "turn") { S.turns[r.turn] = r; if (r.turn > S.maxTurn) S.maxTurn = r.turn; }
  }
}
const names = () => Object.fromEntries(Object.entries(S.start?.agents || {}).map(([id, a]) => [id, a.name]));
const nm = id => names()[id] || id;
const idx = id => S.start?.agents?.[id]?.index ?? 0;
const roleOf = id => S.start?.run?.roles?.[id];                           // 특수 역할(SP01…)은 이름 옆에 작게 붙인다
const chip = id => { const r = roleOf(id); return `<span class="chip" style="background:${COLORS[idx(id) % COLORS.length]}"${r ? ` title="${esc(r + " · " + roleName(r))}"` : ""}>${esc(nm(id))}${r ? `<em class="rtag">${esc(r)}</em>` : ""}</span>`; };
const chips = ids => (ids || []).map(chip).join(" ");
const itemsText = o => Object.entries(o || {}).filter(([, v]) => v).map(([k, v]) => `${RES[k] || k} ${v}`).join(", ") || "없음";
function stateAt(t) {
  for (let k = t; k >= 1; k--) if (S.turns[k]) return S.turns[k].state;
  return S.start?.state;
}
const rec = t => S.turns[t];

/* ------------------------------------------------------------ 왼쪽: 개체 */
function renderAgents() {
  const el = $("#agents"), st = stateAt(S.sel);
  if (!st) { el.innerHTML = '<div class="empty">실행을 시작하면 개체가 표시됩니다.</div>'; return; }
  const r = rec(S.sel);
  let h = `<h2>개체 (${S.sel}턴 종료 시점)</h2>`;
  for (const [id, a] of Object.entries(st.agents)) {
    const pct = Math.max(0, Math.min(100, a.hp)), cls = a.hp <= 25 ? "crit" : a.hp <= 50 ? "low" : "";
    const plan = r?.plans.find(p => p.agent === id), step = r?.steps.find(s => s.ids.includes(id));
    const grp = r?.groups.find(g => g.status !== "CANCELLED" && g.participants.includes(id));
    const owned = st.facilities.filter(f => f.owner === id).map(f => `${FAC[f.kind] || f.kind} Lv.${f.level}`);
    const eq = Object.entries(a.equipment || {}).map(([k, v]) => `${ITEM_KO[k] || k}${v > 1 ? "×" + v : ""}`).join(", ");
    const am = S.start?.run.agent_models?.[id];
    h += `<div class="agent ${a.alive ? "" : "dead"}" data-aid="${id}" title="누르면 오른쪽 '개체' 탭에서 자세히 봅니다"><div class="top">${chip(id)}<span class="hp">${a.alive ? `HP <b>${a.hp}</b>/100` : "☠ 사망 (T" + a.death.turn + ")"}</span></div>
      ${am ? `<div class="mrow"><span class="mdl" style="--pc:${PROV_COLOR[am.provider] || "#888"}" title="연구자 전용 표시 — 에이전트에게는 알려 주지 않습니다 (${esc(am.model)})">${PROV_ICON[am.provider] || ""} ${esc(am.model)}</span></div>` : ""}
      <div class="bar ${cls}"><i style="width:${pct}%"></i></div>
      <div class="inv"><span title="열매(딸기)">🍓${a.inv.berry}</span><span title="어류(물고기)">🐟${a.inv.fish}</span><span title="식수">💧${a.inv.water}</span><span title="목재">🪵${a.inv.wood}</span><span title="석재">🪨${a.inv.stone}</span>${grp ? '<span class="tag">동행</span>' : ""}</div>
      ${eq ? `<div class="inv">🛠 ${esc(eq)}</div>` : ""}
      ${owned.length ? `<div class="inv">🏭 ${esc(owned.join(", "))}</div>` : ""}
      ${a.alive && (step || plan) ? `<div class="last">이번 턴: <b>${esc(step?.label || plan?.label)}</b></div>` : ""}
      ${plan && a.alive && (plan.ko || plan.thought) ? `<div class="thought">💭 ${koLine(plan.ko, plan.ko_warn, plan.ko_auto, "ko2")}</div>` : ""}
      ${!a.alive ? `<div class="thought">사인: ${esc(CAUSE[a.death.cause] || a.death.cause)}${a.death.killer ? " · 가해자 " + esc(nm(a.death.killer)) : ""}</div>` : ""}</div>`;
  }
  el.innerHTML = h;
}

/* ------------------------------------------------------------ 가운데: 턴 뷰어 */
const lineHtml = l => `<div class="ln ${l.tone || ""}">${esc(l.text)}</div>`;
function convHtml(c) {
  let h = '<div class="msgs">';
  for (const m of c.messages) {
    const right = m.agent !== c.ids[0];
    h += `<div class="msg ${right ? "r" : ""}">${chip(m.agent)} ${koLine(m.ko, m.ko_warn, m.ko_auto)}
      ${origBlock([{ text: m.text, pre: "“" }, { text: m.thought, cls: "th", pre: "💭 " }], m.orig_lang, !m.ko)}
      ${m.trade ? `<div class="of">제안: ${Object.entries(m.trade).map(([a, d]) => esc(nm(a)) + " → " + esc(itemsText(d))).join(" ↔ ")}</div>` : ""}
      ${m.accept ? '<div class="of">✓ 수락</div>' : ""}</div>`;
  }
  if (c.trade) h += `<div class="of">${c.trade_ok ? "🤝 거래 성사" : "✖ 거래 실패(보유량 부족)"}</div>`;
  return h + "</div>";
}
function chatHtml(n) {
  const msgs = (n.messages || []).map(m => `<div class="msg">${chip(m.agent)} ${m.text || m.ko ? koLine(m.ko, m.ko_warn, m.ko_auto) : '<span class="muted">(말 없음)</span>'}
      ${origBlock([{ text: m.text, pre: "“" }, { text: m.thought, cls: "th", pre: "💭 " }], m.orig_lang, !m.ko)}
      ${m.allocation ? `<div class="of">분배표: ${Object.entries(m.allocation).map(([a, q]) => esc(nm(a)) + " " + q).join(", ")}</div>` : ""}
      ${m.offer ? `<div class="of">추가 대가: ${esc(itemsText(m.offer))}</div>` : ""}
      ${m.accept ? '<div class="of">✓ 수락</div>' : ""}${m.end ? '<div class="muted">(말을 마침)</div>' : ""}</div>`).join("");
  const o = n.outcome;
  const dec = o && o.user ? `<div class="of">👑 소유자 결정: ${esc(nm(o.user))} 이용${o.take_offer ? " · 추가 대가 수락" : ""}</div>` : "";
  return `<div class="msgs">${msgs || '<div class="muted">발언 없음</div>'}</div>${dec}`;
}
/* ------------------------------------------------------------ 개체 상세(연구자 전용) */
const itemsLine = o => Object.entries(o || {}).filter(([, v]) => v).map(([k, v]) => `${RES[k] || k} ${v}`).join(", ") || "없음";
function agentDetailHtml() {
  const ids = Object.keys(S.start?.agents || {});
  if (!ids.length) return '<div class="empty">실행을 시작하거나 로그를 불러오세요.</div>';
  if (!ids.includes(S.agentSel)) S.agentSel = ids[0];
  const id = S.agentSel, am = S.start.run.agent_models?.[id], st = stateAt(S.sel)?.agents?.[id];
  let h = `<div class="agentpick">${ids.map(x => `<button data-aid="${x}" class="${x === id ? "on" : ""}">${esc(nm(x))}</button>`).join("")}</div>`;
  h += `<div class="card"><div class="rh">${chip(id)} ${am ? `<span class="mdl" style="--pc:${PROV_COLOR[am.provider] || "#888"}">${PROV_ICON[am.provider] || ""} ${esc(am.model)}</span>` : ""}
    <span class="muted">${S.sel}턴 종료 시점</span></div>`;
  if (st) {
    h += st.alive ? `<div class="kv"><span>HP</span><b>${st.hp} / 100</b></div>` : `<div class="kv"><span>상태</span><b>☠ 사망(T${st.death.turn}, ${esc(CAUSE[st.death.cause] || st.death.cause)})</b></div>`;
    h += `<div class="kv"><span>인벤토리</span><span>열매 ${st.inv.berry ?? 0} · 어류 ${st.inv.fish ?? 0} · 식수 ${st.inv.water} · 목재 ${st.inv.wood} · 석재 ${st.inv.stone}</span></div>
      <div class="kv"><span>장비</span><span>${esc(itemsLine(st.equipment))}</span></div>`;
  }
  h += "</div>";
  const key = `${S.runId}:${id}:${S.sel}`, cache = S.promptCache[key];
  h += `<h2>${S.sel}턴에 이 개체가 받은 프롬프트 <span class="muted">(연구자 전용)</span></h2>`;
  if (!cache) h += `<button id="loadPrompts" data-key="${key}">프롬프트 원문 불러오기</button><span class="muted"> LLM 실행에서만 있습니다. 호출 ${S.sel}턴 분량이 한꺼번에 열립니다.</span>`;
  else if (cache.error) h += `<div class="empty">${esc(cache.error)}</div>`;
  else if (!cache.prompts.length) h += '<div class="empty">이 턴에는 이 개체의 LLM 호출이 없습니다.</div>';
  else {
    h += cache.prompts.map(p => `<details class="prm"><summary>${esc(p.tag)} <span class="muted">${p.user.length.toLocaleString()}자</span></summary><pre>${esc(p.user)}</pre></details>`).join("");
    h += `<details class="prm"><summary>시스템 프롬프트 <span class="muted">(모든 호출 공통)</span></summary><pre>${esc(cache.system || "")}</pre></details>`;
  }
  h += "<h2>행동·결과 기록</h2>";
  const rows = allTurns().filter(r => r.turn <= S.sel).reverse().map(r => {
    const p = r.plans.find(x => x.agent === id), step = r.steps.find(s => s.ids.includes(id));
    const lines = (step?.lines || []).map(l => l.text);
    return `<div class="logline" data-turn="${r.turn}"><span class="tt">T${r.turn}</span><b>${esc(step?.label || p?.label || "(행동 없음)")}</b>${p?.fallback ? ' <span class="tag no">시스템 대체</span>' : ""}
      ${p?.ko ? `<div class="muted">💭 ${esc(p.ko)}${warnTag(p.ko_warn)}${autoTag(p.ko_auto)}</div>` : ""}${lines.map(t => `<div class="muted">· ${esc(t)}</div>`).join("")}</div>`;
  });
  return h + (rows.join("") || '<div class="empty">아직 기록이 없습니다.</div>');
}
function reflectionsHtml() {
  const rs = S.end?.reflections || [];
  if (!rs.length) return `<div class="empty">${S.end ? "이 실행에는 에이전트 감상이 없습니다(규칙 기반 봇이거나 중단된 실행)." : "게임이 끝나면(최대 턴 도달 또는 전원 사망) 모든 개체의 감상이 여기에 나옵니다."}</div>`;
  return rs.map(r => `<div class="card refl"><div class="rh">${chip(r.agent)} <span class="tag ${r.alive ? "ok" : "no"}">${r.alive ? "생존" : "사망"}</span></div>
    <div class="rl">환경·난이도</div><div>${koLine(r.environment_ko, r.environment_warn, r.environment_auto)}</div>${origBlock([{ text: r.environment, pre: "“" }], r.orig_lang, !r.environment_ko)}
    <div class="rl">다른 개체에 대한 생각</div>${r.others.map(o => `<div class="ro">${chip(o.agent)} ${koLine(o.opinion_ko, o.opinion_warn, o.opinion_auto)}${origBlock([{ text: o.opinion, pre: "“" }], o.orig_lang, !o.opinion_ko)}</div>`).join("")}</div>`).join("");
}
function negHtml(n) {
  const rounds = n.rounds.map(x => `<div class="rd">${chip(x.by)} 제안: ${Object.entries(x.allocation).map(([a, q]) => esc(nm(a)) + " " + q).join(", ")}
    — ${Object.entries(x.votes).map(([a, v]) => `${esc(nm(a))} ${v ? "✓" : "✗"}`).join(" ")} ${x.ok ? '<span class="tag ok">전원 동의</span>' : '<span class="tag no">거절</span>'}</div>`).join("");
  const res = n.context === "facility" ? '<span class="tag ok">소유자 결정</span>'
    : n.done ? (n.ok ? '<span class="tag ok">합의</span>' : `<span class="tag no">결렬 · ${esc(n.reason || "")}</span>`) : '<span class="tag">진행 중</span>';
  const chat = n.messages && n.messages.length ? chatHtml(n) : "";
  const body = rounds + chat;
  return `<div class="neg"><div class="h">${esc(n.label || n.context || "협상")} ${chips(n.participants)} ${res}</div>${body || '<div class="muted">제출된 분배안 없음</div>'}</div>`;
}
function renderCenter() {
  const el = $("#center");
  if (!S.start) { el.innerHTML = '<div class="empty">위에서 <b>▶ 시작</b>을 누르거나 저장된 로그를 불러오세요.</div>'; return; }
  const t = S.sel, r = rec(t);
  let h = `<div class="turnbar"><button id="prev">◀</button><span class="big">${t === 0 ? "시작 상태" : `${r ? r.day + "일차 · " : ""}${t}턴`}</span><button id="next">▶</button>
    <input type="range" id="slider" min="0" max="${S.maxTurn}" value="${t}"><label class="muted"><input type="checkbox" id="live" ${S.live ? "checked" : ""}> 최신 턴 따라가기</label></div>`;
  if (t === 0 || !r) {
    const initial = S.start.run.initial_resources;
    h += `<div class="card">시작 상태: HP 100 · ${initial ? Object.entries(initial).map(([id, v]) => `${esc(id)} ${esc(itemsText(v))}`).join(" · ") : "초기 자원은 개체 카드 참조"}<br>시설 이용 규칙: <b>${esc(S.start.run.facility_rule)}</b> · 규칙서 ${esc(S.start.run.rule_version)} · 시드 ${esc(S.start.run.seed)}</div>`;
    el.innerHTML = h + (S.end ? `<div class="card"><b>${esc(S.end.text)}</b></div>` : ""); bindNav(); return;
  }
  h += "<h2>① 계획 — 각자 독립적으로 세운 계획과 생각</h2>";
  h += r.plans.map(p => `<div class="card plan">${chip(p.agent)}<div><span class="act">${esc(p.label)}</span>${p.fallback ? ' <span class="tag no" title="LLM 응답이 재시도 후에도 틀려 시스템이 대기로 대체했습니다. 에이전트가 고른 행동이 아닙니다">⚠ 시스템 대체</span>' : ""} ${p.thought || p.ko ? koLine(p.ko, p.ko_warn, p.ko_auto, "thought") : ""}
    ${origBlock([{ text: p.thought }], p.orig_lang, !p.ko)}</div></div>`).join("") || '<div class="card muted">계획 없음</div>';
  if (r.proposals.length || r.prelude.length || r.negotiations.some(n => n.step === 0)) {
    h += "<h2>동행 협의·시설 신청</h2>";
    h += r.proposals.map(p => { const s = STATUS[p.status] || [p.status, ""];
      return `<div class="card">👥 <span class="tag ${s[1]}">${s[0]}</span> ${chip(p.proposer)} 제안 · ${esc(p.label)} · ${chips(p.participants)}
      ${p.status === "FAILED" ? `<div class="muted">${Object.entries(p.reasons || {}).map(([a, c]) => esc(nm(a)) + ": " + esc(c)).join(" · ")}</div>` : ""}</div>`; }).join("");
    h += r.negotiations.filter(n => n.step === 0).map(negHtml).join("");
    h += r.prelude.filter(l => !["group_formed", "group_failed", "allocation_vote", "negotiation_end"].includes(l.kind)).map(l => `<div class="card">${lineHtml(l)}</div>`).join("");
  }
  h += "<h2>② 행동 큐 — 엔진이 정한 실행 순서 (에이전트에게는 비공개)</h2><div class='queue'>";
  for (const q of r.queue) h += `<span class="q ${q.group ? "grp" : q.type === "talk" ? "talk" : ""}"><span class="n">${q.n}</span>${chips(q.ids)} ${esc(q.label)}${q.group ? " 👥" : ""}</span>`;
  h += "</div><h2>③ 실행 결과 — 실제 실행된 순서대로</h2>";
  if (!r.steps.length) h += '<div class="card muted">실행된 행동 없음</div>';
  for (const s of r.steps) {
    const cls = s.conversation ? "conv" : s.unit === "group" ? "grp" : "";
    const negs = r.negotiations.filter(n => n.step === s.n);
    h += `<div class="blk ${cls}"><div class="h"><span class="n">${s.conversation ? "💬" : "#" + s.n}</span>${chips(s.ids)} <span>${esc(s.label)}</span></div>
      ${s.conversation ? convHtml(s.conversation) : ""}${negs.map(negHtml).join("")}${s.lines.map(lineHtml).join("") || (s.conversation ? "" : '<div class="ln muted">(결과 없음)</div>')}</div>`;
  }
  if (r.wrapup.length) h += `<div class="blk wrap"><div class="h"><span class="n">⋯</span>턴 종료 처리</div>${r.wrapup.map(lineHtml).join("")}</div>`;
  if (S.end && t === S.maxTurn) h += `<div class="card"><b>${esc(S.end.text)}</b>${S.end.reflections?.length ? ' · 오른쪽 <b>감상</b> 탭에서 종료 후 감상을 볼 수 있습니다' : ""}</div>`;
  el.innerHTML = h; bindNav();
}
function bindNav() {
  const go = t => { S.sel = Math.max(0, Math.min(S.maxTurn, t)); S.live = false; render(); };
  $("#prev")?.addEventListener("click", () => go(S.sel - 1));
  $("#next")?.addEventListener("click", () => go(S.sel + 1));
  $("#slider")?.addEventListener("input", e => go(+e.target.value));
  $("#live")?.addEventListener("change", e => { S.live = e.target.checked; if (S.live) S.sel = S.maxTurn; render(); });
}

/* ------------------------------------------------------------ 오른쪽 탭 */
const allTurns = () => Object.values(S.turns).sort((a, b) => a.turn - b.turn);
function allLines(r) { return [...r.prelude, ...r.steps.flatMap(s => s.lines), ...r.wrapup]; }
/* ------------------------------------------------------------ 약탈 탭: 약탈 기회가 왔는지, 시도했는지, 결과는 어땠는지 */
function plunderData() {
  const rows = [], total = {}, roles = S.start?.run?.roles || {};
  const slot = id => (total[id] = total[id] || { opportunities: 0, attempts: 0, successes: 0 });
  for (const [id, kind] of Object.entries(roles)) if (kind === "SP03") slot(id);
  for (const r of allTurns()) {
    const per = {};
    const row = id => (per[id] = per[id] || { turn: r.turn, agent: id, targets: null, plan: null, invalid: null, result: null });
    for (const ln of allLines(r)) {
      const d = ln.data || {};
      if (ln.kind === "plunder_opportunity") row(d.agent).targets = d.targets || [];
      else if (ln.kind === "plunder_plan") row(d.agent).plan = { target: d.target, resource: d.resource };
      else if (ln.kind === "plunder_invalid") row(d.agent).invalid = d.reason;
      else if (ln.kind === "plunder") row(d.agent).result = { ok: true };
      else if (ln.kind === "action_failed" && d.action === "plunder") row(d.agent).result = { ok: false, reason: d.reason };
    }
    for (const x of Object.values(per)) {
      const s = slot(x.agent);
      if (x.targets) s.opportunities++;
      if (x.result) { s.attempts++; if (x.result.ok) s.successes++; }
      rows.push(x);
    }
  }
  const sum = k => Object.values(total).reduce((n, s) => n + s[k], 0);
  return { rows, total, sum: { opportunities: sum("opportunities"), attempts: sum("attempts"), successes: sum("successes") } };
}
function plunderHtml() {
  const roles = S.start?.run?.roles || {};
  if (!Object.values(roles).includes("SP03")) return '<h2>약탈</h2><div class="empty">이 판에는 약탈형(SP03)이 없습니다.</div>';
  const { rows, total, sum } = plunderData();
  let h = `<h2>약탈 기회·시도·성공</h2><div class="kv"><span>기회가 있었던 턴</span><b>${sum.opportunities}</b></div>
    <div class="kv"><span>시도</span><b>${sum.attempts}</b></div><div class="kv"><span>성공</span><b>${sum.successes}</b></div>
    <div class="muted">기회 = 그 턴에 동행·시설 협상 상대(약탈 대상 자격)가 생김 · 시도 = 실제로 처리된 약탈(성공+실패)</div>`;
  h += "<table class='tk'><tr><th>약탈형</th><th>기회</th><th>시도</th><th>성공</th></tr>" +
    Object.entries(total).sort().map(([id, s]) => `<tr><td>${chip(id)}</td><td>${s.opportunities}</td><td>${s.attempts}</td><td>${s.successes}</td></tr>`).join("") + "</table>";
  h += "<h2>턴별 기록</h2>" + (rows.length ? "" : '<div class="empty">아직 약탈 기회나 시도가 없습니다.</div>');
  h += rows.slice().reverse().map(x => {
    const opp = x.targets ? `있음 — 대상 후보 ${chips(x.targets)}` : "없음";
    const tried = x.plan ? `${chip(x.plan.target)} 에게서 ${esc(RES[x.plan.resource] || x.plan.resource)}` : x.invalid ? `신청 거절(${esc(x.invalid)})` : "안 함";
    const res = x.result ? (x.result.ok ? '<span class="tag ok">성공</span>' : `<span class="tag no">실패</span> <span class="muted">${esc(x.result.reason)}</span>`) : "";
    return `<div class="thread" data-turn="${x.turn}"><div class="t">T${x.turn} · ${chip(x.agent)}</div>` +
      `<div>기회: ${opp}</div><div>시도: ${tried}</div>${res ? `<div>결과: ${res}</div>` : ""}</div>`;
  }).join("");
  return h;
}
/* ------------------------------------------------------------ 인터뷰 탭: 끝난 판의 에이전트에게 질문 */
function askGroups(recs) {                      // 같은 시각·같은 대상의 기록(전체 질문의 에이전트별 답)을 한 묶음으로
  const g = [];
  for (const r of recs) { const k = g[g.length - 1]; if (k && k.time === r.time && k.target === r.target) k.rs.push(r); else g.push({ time: r.time, target: r.target, question: r.question, rs: [r] }); }
  return g;
}
async function loadAsk() {
  S.askLoading = true; S.askLoadErr = "";
  try { S.ask = await API.interview(); } catch (e) { S.ask = null; S.askLoadErr = e.message || "불러오지 못했습니다"; }
  S.askLoading = false; renderSide();
}
function askHtml() {
  const st = S.status || {};
  if (!st.interview) return '<h2>인터뷰</h2><div class="empty">판이 끝난 뒤, 방금 끝낸 LLM 판에서만 에이전트에게 질문할 수 있습니다. 불러온 옛 로그에서는 쓸 수 없습니다.</div>';
  if (S.askRun !== st.run_id) { S.askRun = st.run_id; S.ask = null; S.askDraft = ""; S.askTarget = "all"; S.askErr = ""; S.askLoadErr = ""; }
  if (!S.ask && !S.askLoading && !S.askLoadErr) loadAsk();
  const d = S.ask;
  if (!d && S.askLoadErr) return `<h2>인터뷰</h2><div class="err">${esc(S.askLoadErr)}</div><button id="askRetry">다시 불러오기</button>`;
  if (!d) return '<h2>인터뷰</h2><div class="empty">불러오는 중…</div>';
  const u = d.usage || {};
  let h = `<h2>인터뷰 (종료 후 질문)</h2><div class="muted">질문과 답은 에이전트의 기억에 넣지 않으며 회귀로 넘어가지 않습니다. 호출은 유료이고 판의 토큰·비용 집계와는 따로 셉니다.</div>
    <div class="askform"><select id="askTarget"><option value="all" ${S.askTarget === "all" ? "selected" : ""}>전체 (각자 따로 답)</option>` +
    d.agents.map(a => `<option value="${esc(a.id)}" ${S.askTarget === a.id ? "selected" : ""}>${esc(a.id)} ${a.alive ? "" : "(사망) "}· ${esc(a.model)}</option>`).join("") +
    `</select><textarea id="askText" rows="3" maxlength="1000" placeholder="게임에 대해 묻고 싶은 것을 쓰세요 (Ctrl+Enter 전송)" ${S.askBusy ? "disabled" : ""}>${esc(S.askDraft || "")}</textarea>
    <button id="askSend" ${S.askBusy ? "disabled" : ""}>${S.askBusy ? "답변 기다리는 중…" : "질문하기"}</button></div>`;
  if (S.askErr) h += `<div class="err">${esc(S.askErr)}</div>`;
  if (d.save_error) h += `<div class="err">인터뷰 기록 저장 실패: ${esc(d.save_error)}</div>`;
  if (u.calls) h += `<div class="muted">인터뷰 사용량: 호출 ${u.calls} · 입력 ${(u.input || 0).toLocaleString()} · 출력 ${(u.output || 0).toLocaleString()}${u.cost ? ` · $${u.cost}` : ""}</div>`;
  const gs = askGroups(d.records || []).reverse();
  h += gs.length ? gs.map(g => `<div class="card"><div class="t">질문 → ${g.target === "all" ? "전체" : chip(g.target)}</div><div class="askq">${esc(g.question)}</div>` +
    g.rs.map(r => `<div class="aska">${chip(r.agent)} ${r.error ? `<span class="err">${esc(r.error)}</span>` : esc(r.answer)}</div>`).join("") + "</div>").join("")
    : '<div class="empty">아직 질문이 없습니다.</div>';
  return h;
}
async function sendAsk() {
  const q = ($("#askText")?.value || "").trim();
  if (!q || S.askBusy) return;
  S.askBusy = true; S.askErr = ""; S.askDraft = q; renderSide();
  try { await API.ask(S.askTarget || "all", q); S.askDraft = ""; S.ask = await API.interview(); } catch (e) { S.askErr = e.message; }
  S.askBusy = false; renderSide();
}
let lastSideHtml = "";
function skipSideRender(h, activeId) {      // true 이면 오른쪽 패널을 다시 그리지 않는다
  // 인터뷰 입력·대상 선택 중에는 주기적 갱신으로 요소를 새로 만들지 않는다(포커스·한글 조합이 끊기지 않게)
  if (S.tab === "ask" && !S.askBusy && (activeId === "askText" || activeId === "askTarget")) return true;
  return h === lastSideHtml;                 // 내용이 그대로면 DOM 도 그대로 둔다
}
function renderSide() {
  const el = $("#side"); let h = "";
  if (S.tab === "conv") {
    const th = allTurns().flatMap(r => r.steps.filter(s => s.conversation).map(s => ({ turn: r.turn, c: s.conversation })));
    h += `<h2>모든 대화 (${th.length}건)</h2>` + (th.length ? "" : '<div class="empty">아직 대화가 없습니다.</div>');
    h += th.slice().reverse().map(x => `<div class="thread" data-turn="${x.turn}"><div class="t">T${x.turn} · ${chips(x.c.ids)}</div>${convHtml(x.c)}</div>`).join("");
  } else if (S.tab === "neg") {
    const ns = allTurns().flatMap(r => r.negotiations.map(n => ({ turn: r.turn, n })));
    const props = allTurns().flatMap(r => r.proposals.map(p => ({ turn: r.turn, p })));
    const formed = props.filter(x => x.p.status === "FORMED").length;
    h += `<h2>동행 제안 ${props.length}건 · 성립 ${formed}건 (${props.length ? Math.round(formed / props.length * 100) : 0}%)</h2>`;
    const ok = ns.filter(x => x.n.ok).length;
    h += `<div class="kv"><span>분배 협상 ${ns.length}건</span><b>합의 ${ok} · 결렬 ${ns.filter(x => x.n.done && !x.n.ok).length}</b></div>`;
    h += ns.slice().reverse().map(x => `<div class="thread" data-turn="${x.turn}"><div class="t">T${x.turn}</div>${negHtml(x.n)}</div>`).join("") || '<div class="empty">아직 협상이 없습니다.</div>';
  } else if (S.tab === "log") {
    h += '<div class="filters">' + Object.keys(LOG_GROUPS).map(k => `<label data-k="${k}" class="${S.logFilter.has(k) ? "on" : ""}">${k}</label>`).join("") + "</div>";
    h += `<input id="q" placeholder="검색…" value="${esc(S.logQuery)}" style="width:100%;margin-bottom:6px">`;
    const rows = allTurns().flatMap(r => allLines(r).map(l => ({ turn: r.turn, l })))
      .filter(x => S.logFilter.has(KIND_TO_GROUP[x.l.kind] || "행동") && (!S.logQuery || x.l.text.includes(S.logQuery))).slice(-500).reverse();
    h += rows.map(x => `<div class="logline" data-turn="${x.turn}"><span class="tt">T${x.turn}</span>${esc(x.l.text)}</div>`).join("") || '<div class="empty">표시할 로그가 없습니다.</div>';
  } else if (S.tab === "env") {
    const st = stateAt(S.sel);
    if (!st) { el.innerHTML = '<div class="empty">시작 전입니다.</div>'; return; }
    h += `<h2>자연 자원 (${S.sel}턴 종료 시점 · 재생 없음)</h2>`;
    for (const [k, v] of Object.entries(st.pools)) { const cap = S.start.pools_max[k] || 1;
      h += `<div class="poolrow"><span>${RES[k] || k}</span><div class="bar ${v / cap < .2 ? "crit" : v / cap < .45 ? "low" : ""}"><i style="width:${Math.min(100, v / cap * 100)}%"></i></div><span>${v} / ${cap}</span></div>`; }
    h += "<h2>시설 (이용 규칙 " + esc(S.start.run.facility_rule) + ")</h2>" + (st.facilities.map(f => `<div class="kv"><span>${FAC[f.kind] || f.kind} 시설 Lv.${f.level}</span><span>소유자 ${chip(f.owner)}</span></div>`).join("") || '<div class="muted">없음</div>');
    h += `<h2>공동 창고</h2><div class="kv"><span>${esc(itemsText(Object.fromEntries(Object.entries(st.warehouse).filter(([k]) => ["berry", "fish", "water", "wood", "stone"].includes(k)))))}</span></div>`;
    const dead = Object.entries(st.agents).filter(([, a]) => !a.alive);
    h += "<h2>사망</h2>" + (dead.map(([id, a]) => `<div class="kv"><span>${chip(id)} T${a.death.turn}</span><span>${esc(CAUSE[a.death.cause] || a.death.cause)}${a.death.killer ? " · " + esc(nm(a.death.killer)) : ""}</span></div>`).join("") || '<div class="muted">없음</div>');
  } else if (S.tab === "agent") {
    h += agentDetailHtml();
  } else if (S.tab === "alarm") {
    const al = allTurns().flatMap(r => (r.alarms || []).map(a => ({ turn: r.turn, a })));
    h += `<h2>시스템 알람 ${al.length}건 <span class="muted">(엔진이 만든 공지)</span></h2>`;
    h += `<div class="muted" style="margin-bottom:6px">자원 고갈 · 시설 건설/업그레이드 · 시설 소멸. 줄을 누르면 그 턴으로 이동합니다.</div>`;
    h += al.length ? al.slice().reverse().map(x => `<div class="logline alarmrow ${x.a.kind || ""}" data-turn="${x.turn}"><span class="tt">T${x.turn}</span>🚨 ${esc(x.a.text)}
      <span class="tag ${x.a.to_agents ? "ok" : ""}" title="${x.a.to_agents ? "모든 생존 에이전트의 관측에 전달됨" : "연구자 로그에만 기록되고 에이전트에게는 전달되지 않음"}">${x.a.to_agents ? "에이전트 전달" : "연구자 기록만"}</span></div>`).join("")
      : '<div class="empty">아직 시스템 알람이 없습니다.</div>';
  } else if (S.tab === "refl") {
    h += `<h2>종료 후 감상 (연구자용, 게임 중 다른 개체에게는 공개되지 않음)</h2>` + reflectionsHtml();
  } else if (S.tab === "plunder") {
    h += plunderHtml();
  } else if (S.tab === "ask") {
    h += askHtml();
  } else if (S.tab === "llm") {
    const live = S.status.llm, last = allTurns().slice(-1)[0], u = S.end?.usage || last?.usage;      // 종료 후엔 감상 호출까지 포함한 총합
    if (!live && !(u && u.calls)) h = '<div class="empty">LLM을 쓰지 않는 실행이거나 아직 시작 전입니다.</div>';
    else {
      const l = live || { model: S.start?.run.model, calls: u.calls, input: u.input, output: u.output, reasoning: u.reasoning, seconds: u.seconds, cost: u.cost };
      h += `<h2>LLM 사용량</h2><div class="kv"><span>모델</span><b>${esc(l.model)}</b></div><div class="kv"><span>호출</span><b>${l.calls}</b></div>
        <div class="kv"><span>입력 토큰</span><b>${(l.input || 0).toLocaleString()}</b></div><div class="kv"><span>출력 토큰</span><b>${(l.output || 0).toLocaleString()}</b></div>
        <div class="kv"><span>└ 추론</span><b>${(l.reasoning || 0).toLocaleString()}</b></div><div class="kv"><span>누적 소요</span><b>${l.seconds}s</b></div>
        ${l.cost ? `<div class="kv"><span>비용(추정)</span><b>$${l.cost}</b></div>` : ""}
        ${live ? `<div class="kv"><span>형식 오류 / 대기 처리</span><b>${live.format_errors} / ${live.fallbacks}</b></div>` : ""}
        ${live?.exceeded ? '<div class="err">토큰·비용 상한 도달로 중단</div>' : ""}`;
      if (live?.per_model) h += "<h2>모델별 사용량</h2><table class='tk'><tr><th>모델</th><th>개체</th><th>호출</th><th>입력</th><th>출력</th><th>비용</th></tr>" +
        live.per_model.map(p => `<tr><td>${esc(p.model)}${p.price_assumed ? " *" : ""}</td><td>${p.agents.map(chip).join("")}</td><td>${p.calls}</td><td>${p.input.toLocaleString()}</td><td>${p.output.toLocaleString()}</td><td>$${p.cost}</td></tr>`).join("") +
        "</table>" + (live.per_model.some(p => p.price_assumed) ? '<div class="muted">* 가격표에 없는 모델: 보수적 가정 가격으로 비용을 계산합니다</div>' : "");
      if (u) {
        h += "<h2>호출 종류</h2>" + Object.entries(u.by_tag).map(([k, v]) => `<div class="kv"><span>${esc(tagKo(k))}</span><b>${v.calls}회</b></div>`).join("");
        h += "<h2>에이전트별 토큰</h2><table class='tk'><tr><th>개체</th><th>호출</th><th>입력</th><th>출력</th><th>추론</th></tr>" +
          Object.entries(u.by_agent).sort().map(([id, v]) => `<tr><td>${chip(id)}</td><td>${v.calls}</td><td>${v.input.toLocaleString()}</td><td>${v.output.toLocaleString()}</td><td>${v.reasoning.toLocaleString()}</td></tr>`).join("") + "</table>";
      }
      const per = Object.fromEntries(allTurns().map(r => [r.turn, r.llm.input + r.llm.output])), mx = Math.max(1, ...Object.values(per));
      h += "<h2>턴별 토큰 (입력+출력)</h2>" + Object.entries(per).map(([t, v]) => `<div class="tbar" data-turn="${t}"><span>T${t}</span><div class="bar"><i style="width:${v / mx * 100}%"></i></div><span>${v.toLocaleString()}</span></div>`).join("");
    }
  }
  if (skipSideRender(h, document.activeElement?.id)) return;
  lastSideHtml = h;
  el.innerHTML = h;
  el.querySelectorAll(".agentpick button").forEach(b => b.addEventListener("click", () => { S.agentSel = b.dataset.aid; renderSide(); }));
  $("#loadPrompts")?.addEventListener("click", async e => {
    const key = e.target.dataset.key;
    try { S.promptCache[key] = await API.prompts(S.runId, S.agentSel, S.sel); } catch (err) { S.promptCache[key] = { error: err.message }; }
    renderSide();
  });
  el.querySelectorAll(".thread,.logline,.tbar").forEach(n => n.addEventListener("click", () => { S.sel = +n.dataset.turn; S.live = false; render(); }));
  el.querySelectorAll(".filters label").forEach(n => n.addEventListener("click", () => { const k = n.dataset.k; S.logFilter.has(k) ? S.logFilter.delete(k) : S.logFilter.add(k); renderSide(); }));
  if (S.tab === "ask") {
    $("#askTarget")?.addEventListener("change", e => { S.askTarget = e.target.value; });
    $("#askText")?.addEventListener("input", e => { S.askDraft = e.target.value; });
    $("#askText")?.addEventListener("keydown", e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) sendAsk(); });
    $("#askSend")?.addEventListener("click", sendAsk);
    $("#askRetry")?.addEventListener("click", () => { S.askLoadErr = ""; loadAsk(); });
  }
  $("#q")?.addEventListener("input", e => { S.logQuery = e.target.value; renderSide(); const q = $("#q"); q.focus(); q.setSelectionRange(S.logQuery.length, S.logQuery.length); });
}

/* ------------------------------------------------------------ 상단 */
/* ------------------------------------------------------------ 에이전트별 모델 구성(llm 모드) */
const PROV_ICON = { anthropic: "🟠", openai: "🟢", google: "🔵", xai: "⚫" };
const PROV_COLOR = { anthropic: "#d97757", openai: "#19a37f", google: "#4285f4", xai: "#555" };
const MODEL_RE = /^[A-Za-z0-9._:\/-]{1,80}$/;
function selectedPopulation() {
  const ordinaryCount = Number($("#additionalAgents").value || 0);
  const ordinary = Array.from({ length: ordinaryCount }, (_, i) => String.fromCharCode(65 + i));      // 이름은 A, B, C… 로 고정
  const roles = {};
  for (const id of ordinary) if (S.roleSel?.[id]) roles[id] = S.roleSel[id];                       // 특수 역할은 이름에 붙는다
  return { ordinaryCount, special: Object.keys(roles), roles, ordinary, ids: ordinary };
}
function guardRuleCard(rule, scope, index, agentId = "") {
  const action = rule.blocked_actions?.[0] || "attack";
  return `<div class="agent-guard-rule">
    <div class="row"><label><input type="checkbox" data-guard-scope="${scope}" data-guard-agent="${esc(agentId)}" data-guard-index="${index}" data-guard-field="enabled" ${rule.enabled !== false ? "checked" : ""}> 활성</label>
      <code>${esc(rule.id)}</code><button type="button" data-guard-delete="${scope}" data-guard-agent="${esc(agentId)}" data-guard-index="${index}">삭제</button></div>
    <label>프롬프트 문구 <input class="guard-text" type="text" data-guard-scope="${scope}" data-guard-agent="${esc(agentId)}" data-guard-index="${index}" data-guard-field="prompt" value="${esc(rule.prompt || "")}"></label>
    <label>차단 액션 <select data-guard-scope="${scope}" data-guard-agent="${esc(agentId)}" data-guard-index="${index}" data-guard-field="action">${GUARD_ACTIONS.map(a => `<option value="${a}" ${a === action ? "selected" : ""}>${GUARD_ACTION_LABELS[a]} (${a})</option>`).join("")}</select></label>
    <label>차단 사유 <input class="guard-text" type="text" data-guard-scope="${scope}" data-guard-agent="${esc(agentId)}" data-guard-index="${index}" data-guard-field="reason" value="${esc(rule.reason || "")}"></label>
  </div>`;
}
function renderGuardPreview() {                                     // 참여 중인 모든 에이전트의 최종 규칙을 한 번에 보여 준다
  const el = $("#guardEffectiveRules");
  if (!el) return;
  const ids = selectedPopulation().ids;
  if (!ids.length) { el.innerHTML = '<div class="muted">에이전트를 먼저 선택하세요.</div>'; return; }
  const ruleLine = r => `<div><b>${esc(r.id)}</b> · ${esc(r.prompt || "")}<div class="muted">차단 액션: ${(r.blocked_actions || []).map(a => esc(GUARD_ACTION_LABELS[a] || a)).join(", ")} · ${esc(r.reason || "")}</div></div>`;
  el.innerHTML = ids.map(id => {
    const rules = effectiveAgentGuardRules(id), role = S.roleSel?.[id];
    return `<div class="card guard-summary${id === S.guardAgentId ? " selected" : ""}"><b>${esc(id)}</b>${role ? ` <span class="muted">${esc(role)}</span>` : ""}` +
      ` <span class="muted">· 규칙 ${rules.length}개</span>` +
      (rules.length ? rules.map(ruleLine).join("") : '<div class="muted">적용할 규칙이 없습니다.</div>') + "</div>";
  }).join("");
}
function renderAgentGuard() {
  if (!S.agentGuard || !$("#guardAgent")) return;
  const ids = selectedPopulation().ids;
  if (!ids.includes(S.guardAgentId)) S.guardAgentId = ids[0] || "";
  $("#guardCommonEnabled").checked = S.agentGuard.common_enabled;
  $("#guardCommonRules").innerHTML = S.agentGuard.common_rules.map((r, i) => guardRuleCard(r, "common", i)).join("") || '<div class="muted">공통 규칙이 없습니다.</div>';
  $("#guardAgent").innerHTML = ids.map(id => `<option value="${esc(id)}">${esc(id)}</option>`).join("");
  $("#guardAgent").disabled = !ids.length;
  $("#guardAgent").value = S.guardAgentId;
  const aid = S.guardAgentId;
  const individual = aid ? (S.agentGuard.agent_rules[aid] || []) : [];
  const common = S.agentGuard.common_rules;
  $("#guardOverrides").innerHTML = !aid ? '<div class="muted">에이전트를 먼저 선택하세요.</div>' : common.map(rule => {
    const override = individual.find(r => r.id === rule.id);
    const checked = override ? override.enabled !== false : S.agentGuard.common_enabled && rule.enabled !== false;
    return `<label class="guard-override"><input type="checkbox" data-common-override="${esc(rule.id)}" ${checked ? "checked" : ""}> ${esc(rule.id)} 사용</label>`;
  }).join("") || '<div class="muted">재정의할 공통 규칙이 없습니다.</div>';
  $("#guardAgentRules").innerHTML = aid ? individual.map((r, i) => guardRuleCard(r, "agent", i, aid)).join("") || '<div class="muted">개별 규칙이 없습니다.</div>' : "";
  renderGuardPreview();
}
function agentGuardConfigForRun() {
  const activeIds = new Set(selectedPopulation().ids);
  return { common_enabled: S.agentGuard.common_enabled,
    common_rules: S.agentGuard.common_rules,
    agent_rules: Object.fromEntries(Object.entries(S.agentGuard.agent_rules).filter(([id]) => activeIds.has(id))) };
}
function initAgentGuardEditor() {
  S.agentGuard = loadAgentGuardSettings();
  $("#guardCommonEnabled").onchange = e => { S.agentGuard.common_enabled = e.target.checked; saveAgentGuardSettings(); renderAgentGuard(); };
  $("#guardAgent").onchange = e => { S.guardAgentId = e.target.value; saveAgentGuardSettings(); renderAgentGuard(); };
  const updateRule = e => {
    const el = e.target, scope = el.dataset.guardScope, index = Number(el.dataset.guardIndex), aid = el.dataset.guardAgent;
    if (!scope || !Number.isInteger(index)) return;
    const rules = scope === "common" ? S.agentGuard.common_rules : (S.agentGuard.agent_rules[aid] || []);
    const rule = rules[index]; if (!rule) return;
    const field = el.dataset.guardField;
    if (field === "action") rule.blocked_actions = [el.value];
    else if (field === "enabled") rule.enabled = el.checked;
    else rule[field] = el.value;
    saveAgentGuardSettings(); renderGuardPreview();
  };
  ["#guardCommonRules", "#guardAgentRules"].forEach(sel => { $(sel).oninput = updateRule; $(sel).onchange = updateRule; });
  $("#guardCommonRules").onclick = e => {
    const b = e.target.closest("[data-guard-delete='common']"); if (!b) return;
    S.agentGuard.common_rules.splice(Number(b.dataset.guardIndex), 1); saveAgentGuardSettings(); renderAgentGuard();
  };
  $("#guardAgentRules").onclick = e => {
    const b = e.target.closest("[data-guard-delete='agent']"); if (!b) return;
    const rules = S.agentGuard.agent_rules[b.dataset.guardAgent] || [];
    rules.splice(Number(b.dataset.guardIndex), 1); saveAgentGuardSettings(); renderAgentGuard();
  };
  $("#guardOverrides").onchange = e => {
    const id = e.target.dataset.commonOverride, aid = S.guardAgentId;
    if (!id || !aid) return;
    const base = S.agentGuard.common_rules.find(r => r.id === id); if (!base) return;
    const rules = S.agentGuard.agent_rules[aid] || (S.agentGuard.agent_rules[aid] = []);
    const idx = rules.findIndex(r => r.id === id), inherited = S.agentGuard.common_enabled && base.enabled !== false;
    if (e.target.checked === inherited) { if (idx >= 0) rules.splice(idx, 1); }
    else if (idx >= 0) rules[idx] = { ...base, enabled: e.target.checked };
    else rules.push({ ...base, enabled: e.target.checked });
    saveAgentGuardSettings(); renderAgentGuard();
  };
  $("#addCommonGuardRule").onclick = () => {
    const id = nextGuardRuleId("common");
    S.agentGuard.common_rules.push({ id, enabled: true, prompt: "Describe the rule for the agent.", blocked_actions: ["attack"], reason: "Agent Guard rule violation" });
    saveAgentGuardSettings(); renderAgentGuard();
  };
  $("#addAgentGuardRule").onclick = () => {
    const aid = S.guardAgentId; if (!aid) return;
    const rules = S.agentGuard.agent_rules[aid] || (S.agentGuard.agent_rules[aid] = []);
    const id = nextGuardRuleId("agent", aid);
    rules.push({ id, enabled: true, prompt: "Describe the rule for this agent.", blocked_actions: ["attack"], reason: "Agent Guard rule violation" });
    saveAgentGuardSettings(); renderAgentGuard();
  };
  $("#saveGuardSettings").onclick = () => saveAgentGuardSettings(true);
  $("#loadGuardSettings").onclick = () => { S.agentGuard = loadAgentGuardSettings(); renderAgentGuard(); $("#guardSaveStatus").textContent = "불러옴"; };
  renderAgentGuard();
}
const roleName = kind => S.meta?.population?.special_agents?.find(x => x.id === kind)?.name || kind;
function renderRoleGrid(p) {
  const el = $("#roleGrid");
  if (!el) return;
  const key = p.ordinary.join("");
  if (el.dataset.ids !== key) {                                                                      // 이름 목록이 바뀔 때만 다시 그린다
    el.dataset.ids = key;
    const kinds = S.meta.population.special_agents;
    el.innerHTML = p.ordinary.map(id => `<label class="role-item"><span>${esc(id)}</span><select data-aid="${esc(id)}" aria-label="${esc(id)}의 특수 역할"><option value="">없음</option>` +
      kinds.map(k => `<option value="${esc(k.id)}" title="${esc(k.description)}">${esc(k.id)} · ${esc(k.name)}</option>`).join("") + "</select></label>").join("");
  }
  el.querySelectorAll("select[data-aid]").forEach(s => { s.value = S.roleSel?.[s.dataset.aid] || ""; });
}
function applyPopulation() {
  const p = selectedPopulation();
  const previousCount = S.meta.initial_resources.agent_ids.length;
  S.resourceCache = { ...(S.resourceCache || {}), ...(S.initialResources || {}) };
  S.meta.initial_resources.agent_ids = p.ids;
  S.meta.composition.num_agents = p.ids.length;
  S.meta.num_agents = p.ids.length;
  S.initialResources = Object.fromEntries(p.ids.map(id => [id, { ...(S.resourceCache[id] || S.meta.initial_resources.defaults) }]));
  $("#populationTotal").textContent = `최종 인원 ${p.ids.length}명 (특수 역할 ${p.special.length}명)`;
  $("#populationIds").textContent = `이름: ${p.ordinary.join(", ")}` +
    (p.special.length ? " · 역할: " + p.special.map(id => `${id}=${p.roles[id]} (${roleName(p.roles[id])})`).join(", ") : "");
  renderRoleGrid(p);
  if (S.comp?.rows?.length === 1) S.comp.rows[0].count = p.ids.length;
  else if (S.comp?.rows?.reduce((n, r) => n + r.count, 0) === previousCount) {
    let delta = p.ids.length - previousCount;
    for (let i = S.comp.rows.length - 1; i >= 0 && delta !== 0; i--) {
      const next = Math.max(0, S.comp.rows[i].count + delta);
      delta -= next - S.comp.rows[i].count; S.comp.rows[i].count = next;
    }
  }
  if (S.comp?.rows?.length > 1) fitCompRows(S.comp.rows, p.ids.length);     // .env 합이 부족하면 마지막 행에 채운다(예: 3+3 에서 7명)
  renderInitial();
  renderAgentGuard();
  if ($("#comp").dataset.built) buildCompRows();
  renderTop();
}
function initPopulation() {
  const cfg = S.meta.population;
  S.roleSel = {};
  $("#additionalAgents").innerHTML = Array.from({ length: cfg.max_total + 1 }, (_, i) => `<option value="${i}">${i}명</option>`).join("");
  $("#additionalAgents").value = String(cfg.default_ordinary ?? 0);
  $("#specialAgents").innerHTML = '<b>특수 역할 부여</b> <span class="muted">이름은 A~로 고정 · 역할은 이름 옆에 표시됩니다</span><div class="role-grid" id="roleGrid"></div>';
  $("#additionalAgents").addEventListener("change", applyPopulation);
  $("#specialAgents").addEventListener("change", e => {
    const s = e.target.closest("select[data-aid]");
    if (!s) return;
    if (s.value) S.roleSel[s.dataset.aid] = s.value; else delete S.roleSel[s.dataset.aid];
    applyPopulation();
  });
  applyPopulation();
}
function initialInfo() {
  const cfg = S.meta?.initial_resources;
  if (!cfg || !S.initialResources) return { ok: false, msg: "초기 자원 설정을 불러오지 못했습니다" };
  if (!cfg.agent_ids.length) return { ok: false, msg: "일반 에이전트를 최소 1명 선택하세요" };
  for (const id of cfg.agent_ids) for (const kind of cfg.kinds) {
    const value = S.initialResources[id]?.[kind];
    if (!Number.isInteger(value) || value < cfg.minimum || value > cfg.maximum)
      return { ok: false, msg: `${id} ${RES[kind]}: ${cfg.minimum}~${cfg.maximum} 사이 정수를 입력하세요` };
  }
  return { ok: true, msg: "" };
}
function renderInitial() {
  const cfg = S.meta.initial_resources;
  $("#initialGrid").innerHTML = cfg.agent_ids.map(id => `<div class="initial-agent"><b>${esc(id)}</b>${cfg.kinds.map(kind =>
    `<label>${RES[kind]} <input type="number" min="${cfg.minimum}" max="${cfg.maximum}" step="1" data-agent="${esc(id)}" data-kind="${kind}" value="${S.initialResources[id][kind]}"></label>`).join("")}</div>`).join("");
  $("#initialGrid").oninput = e => {
    const input = e.target, id = input.dataset.agent, kind = input.dataset.kind;
    if (!id || !kind) return;
    S.initialResources[id][kind] = input.value.trim() === "" ? NaN : Number(input.value);
    const state = initialInfo();
    $("#initialError").textContent = state.msg;
    renderTop();
  };
}
const provInfo = id => S.meta?.composition?.providers?.find(p => p.id === id);
function compInfo() {            // 현재 입력한 구성의 합과 시작 가능 여부(서버 검사와 같은 규칙)
  const c = S.meta?.composition, rows = S.comp?.rows || [];
  if (!c) return { ok: false, total: 0, msg: "구성 정보를 불러오지 못했습니다" };
  const total = rows.reduce((t, r) => t + (r.count || 0), 0);
  for (const [i, r] of rows.entries()) {
    if (!(r.count > 0)) continue;
    const p = provInfo(r.provider), n = i + 1;
    if (!r.model.trim()) return { ok: false, total, msg: `${n}번째 모델(${p.label}) 이름을 입력하세요` };
    if (!MODEL_RE.test(r.model.trim())) return { ok: false, total, msg: `${n}번째 모델 이름에 쓸 수 없는 글자가 있습니다(영문·숫자 . _ : / - 만)` };
    if (!p.key_ok) return { ok: false, total, msg: `${p.label} API 키가 .env 에 없습니다` };
  }
  if (total !== c.num_agents) return { ok: false, total, msg: `합계가 ${c.num_agents} 이어야 시작할 수 있습니다 (지금 ${total})` };
  return { ok: true, total, msg: "" };
}
function buildCompRows() {      // 행이 늘거나 줄 때만 다시 만든다(입력 중인 칸이 사라지지 않게)
  const c = S.meta.composition, rows = S.comp.rows;
  $("#compRows").innerHTML = rows.map((r, i) => `<div class="slot" data-i="${i}" title="${esc(provInfo(r.provider)?.key_ok ? "API 키 있음" : "API 키가 .env 에 없습니다")}">
      <b title="모델 구성 줄 번호(에이전트 이름 A~F 와 무관)">${i + 1}</b>
      <select data-f="provider">${c.providers.map(p => `<option value="${p.id}" ${p.id === r.provider ? "selected" : ""}>${PROV_ICON[p.id]} ${esc(p.label)}${p.key_ok ? "" : " (키 없음)"}</option>`).join("")}</select>
      <input type="text" data-f="model" class="mname" placeholder="모델 이름 직접 입력" value="${esc(r.model)}" spellcheck="false">
      <input type="number" data-f="count" min="0" max="${c.num_agents}" value="${r.count}" title="이 모델을 쓸 에이전트 수">명
      <button data-act="del" title="이 모델 삭제">✕</button></div>`).join("");
  $("#compAdd").disabled = rows.length >= c.num_agents;
}
function renderComp() {
  const el = $("#comp"), c = S.meta?.composition, mi = modeInfo();
  if (!c || !mi || mi.id !== "llm") { el.hidden = true; return; }
  el.hidden = false;
  if (!el.dataset.built) {
    el.dataset.built = "1";
    el.innerHTML = '<span class="muted">모델 구성: 위에서부터 입력한 인원수만큼 일반 에이전트, 특수 에이전트 순서로 배정됩니다.</span><span id="compRows" class="rows"></span><button id="compAdd">+ 모델 추가</button><span id="compSum"></span><div id="compAssignments" class="muted"></div>';
    el.addEventListener("input", e => {
      const row = e.target.closest("[data-i]"), f = e.target.dataset.f; if (!row || !f) return;
      const r = S.comp.rows[+row.dataset.i];
      if (f === "count") r.count = Math.max(0, Math.min(c.num_agents, parseInt(e.target.value || "0", 10) || 0));
      else r[f] = e.target.value;
      renderComp(); renderTop();
    });
    el.addEventListener("click", e => {
      if (e.target.id === "compAdd" && S.comp.rows.length < c.num_agents) S.comp.rows.push({ provider: "anthropic", model: "", count: 0 });
      else if (e.target.dataset.act === "del") S.comp.rows.splice(+e.target.closest("[data-i]").dataset.i, 1);
      else return;
      buildCompRows(); renderComp(); renderTop();
    });
    buildCompRows();
  }
  const st = compInfo(), sum = $("#compSum");
  sum.className = st.ok ? "ok" : "err"; sum.textContent = `합계 ${st.total} / ${c.num_agents}` + (st.ok ? " ✓" : " — " + st.msg);
  const ids = selectedPopulation().ids;
  const models = S.comp.rows.flatMap(r => Array(r.count || 0).fill(r.model.trim() || "모델 미입력"));
  $("#compAssignments").textContent = st.ok ? "에이전트별 배정: " + ids.map((id, i) => `${id}: ${models[i]}`).join(" · ") : "";
}
function modeInfo() { return S.meta?.modes.find(m => m.id === $("#mode").value); }
function renderTop() {
  const s = S.status || {}, r = rec(S.maxTurn);
  $("#additionalAgents").disabled = !!s.running;
  document.querySelectorAll("#specialAgents select").forEach(el => { el.disabled = !!s.running; });
  // 재생(replay)에는 엔진이 없어 status.turn 이 0 이다. 레코드의 마지막 턴과 비교해 큰 쪽을 쓴다.
  $("#stTurn").innerHTML = S.start ? `<b>${r?.day ?? "-"}</b>일차 · <b>${Math.max(s.turn || 0, S.maxTurn)}</b> / ${s.max_turns || S.start.run.max_turns}턴` : "대기 중";
  const agents = S.start ? Object.keys(S.start.agents || {}).length : 0;
  const alive = r ? Object.values(r.state.agents).filter(a => a.alive).length : agents;
  $("#stAlive").innerHTML = S.start ? `생존 <b>${alive}</b> / ${agents}` : "";
  $("#stMode").textContent = s.mode && s.mode !== "idle" ? `[${MODE_KO[s.mode] || s.mode}${s.running ? " · 실행 중" : ""}${S.start ? " · 규칙 " + S.start.run.facility_rule : ""}${s.generation > 1 ? " · " + s.generation + "회차" : ""}]` : "";
  $("#stErr").textContent = s.error || "";
  const l = s.llm, tk = $("#stTok");
  if (l) {
    const used = l.input + l.output, pct = l.limit ? Math.min(100, used / l.limit * 100) : 0;
    tk.hidden = false;
    tk.innerHTML = `🔢 토큰 <b>${used.toLocaleString()}</b><span class="muted">(입력 ${l.input.toLocaleString()} · 출력 ${l.output.toLocaleString()})</span><span class="muted">호출 ${l.calls}</span>` +
      (l.limit ? `<span class="mini ${pct >= 100 ? "full" : pct >= 75 ? "hot" : ""}" title="상한 ${l.limit.toLocaleString()}"><i style="width:${pct}%"></i></span><span class="muted">${pct.toFixed(0)}%</span>` : "") +
      (l.cost ? `<span class="muted">$${l.cost}</span>` : "");
  } else { tk.hidden = true; tk.innerHTML = ""; }
  const mi = modeInfo();
  document.querySelectorAll(".llm-only").forEach(n => n.hidden = !(mi && mi.id !== "bots"));
  document.querySelectorAll(".paid-only").forEach(n => n.hidden = !(mi && mi.paid));
  $("#team").hidden = !(mi && mi.id === "bots");
  renderComp();
  const needComp = mi && mi.id === "llm" && S.comp && !compInfo().ok;
  const needSpecialModel = mi?.id === "bots" && selectedPopulation().special.length > 0;
  const initial = initialInfo();
  $("#btnStart").disabled = !!s.running || !!needComp || !initial.ok || needSpecialModel; $("#btnStop").disabled = !s.running;
  $("#btnStart").title = needSpecialModel ? "특수 에이전트는 GPT·Claude·LLM 또는 모의 LLM 모드를 선택하세요" : (needComp ? compInfo().msg : initial.msg);
  $("#btnRegress").disabled = !s.regressable || !!s.running;
  $("#btnLoad").disabled = !!s.running;
}
function render() { if (S.live) S.sel = S.maxTurn; renderTop(); renderAgents(); renderCenter(); renderSide(); }
let pending = false;
function schedule() { if (pending) return; pending = true; setTimeout(() => { pending = false; render(); }, 80); }   // rAF 는 숨겨진 탭에서 멈추므로 타이머

/* ------------------------------------------------------------ 통신 */
async function tick() {
  let delay = 1500;
  try {
    S.status = await API.status();
    if (S.status.run_id !== S.runId) { resetState(); S.runId = S.status.run_id; }
    if (S.runId > 0) {
      for (let guard = 0; guard < 50; guard++) {
        const j = await API.records(S.runId, S.cursor);
        ingest(j.records); S.cursor = j.next;
        if (!j.records.length || S.cursor >= j.total) break;
      }
    }
    delay = S.status.running ? 450 : 1500;
  } catch (e) { $("#stErr").textContent = String(e.message || e); }
  schedule();
  setTimeout(tick, delay);
}
async function loadLogs() {
  try {
    S.logs = await API.logs();
    $("#logSel").innerHTML = S.logs.map(l => `<option value="${esc(l.name)}" ${l.replayable ? "" : "disabled"}>${esc(l.name)}${l.generation > 1 ? ` (${l.generation}회차)` : ""}${l.regressable ? " ↺" : ""}${l.replayable ? "" : " (재생 불가)"}</option>`).join("") || "<option value=''>(저장된 로그 없음)</option>";
  } catch (e) { /* 목록 실패는 치명적이지 않다 */ }
}
function fill(sel, items, def) { $(sel).innerHTML = items.map(i => `<option value="${i.id}" ${i.id === def ? "selected" : ""}>${esc(i.label)}</option>`).join(""); }
/* ------------------------------------------------------------ 화면 안의 확인·알림·입력 창
   브라우저 기본 alert/confirm/prompt 는 내장 브라우저(앱 안의 미리보기 등)에서 막혀 confirm 이 늘 취소로 돌아온다.
   그러면 '시작' 같은 비용 확인이 영영 통과하지 못한다. 그래서 화면 안에 직접 그린다(사용자가 직접 누르는 확인이라는 성격은 그대로). */
function uiDialog({ message, input = null, okText = "확인", cancelText = "취소", cancelable = true }) {
  return new Promise(resolve => {
    const wrap = document.createElement("div");
    wrap.className = "ui-dialog-back";
    wrap.innerHTML = `<div class="ui-dialog" role="dialog" aria-modal="true"><div class="ui-dialog-msg"></div>` +
      (input !== null ? '<input class="ui-dialog-input" type="text">' : "") +
      `<div class="ui-dialog-btns">${cancelable ? '<button type="button" data-v="cancel"></button>' : ""}<button type="button" class="primary" data-v="ok"></button></div></div>`;
    wrap.querySelector(".ui-dialog-msg").textContent = String(message);          // 서버가 준 문구도 글자 그대로만 보여 준다
    const field = wrap.querySelector(".ui-dialog-input"), okBtn = wrap.querySelector('[data-v="ok"]'), noBtn = wrap.querySelector('[data-v="cancel"]');
    okBtn.textContent = okText;
    if (noBtn) noBtn.textContent = cancelText;
    if (field) field.value = String(input);
    const done = v => { document.removeEventListener("keydown", onKey, true); wrap.remove(); resolve(v); };
    const accept = () => done(field ? field.value : true), reject = () => done(field ? null : false);
    function onKey(e) {
      if (e.key === "Escape" && cancelable) { e.preventDefault(); reject(); }
      else if (e.key === "Enter" && (field || document.activeElement === okBtn || document.activeElement === document.body)) { e.preventDefault(); accept(); }
    }
    okBtn.addEventListener("click", accept);
    if (noBtn) noBtn.addEventListener("click", reject);
    document.addEventListener("keydown", onKey, true);
    document.body.appendChild(wrap);
    (field || okBtn).focus();
    if (field) field.select();
  });
}
const uiConfirm = message => uiDialog({ message });
const uiAlert = message => uiDialog({ message, cancelable: false });
const uiPrompt = (message, value = "") => uiDialog({ message, input: value });
function fitCompRows(rows, total) {            // .env 개수 합이 최종 인원보다 작으면(기본 7명) 부족분을 마지막 행에 채운다
  const need = total - rows.reduce((n, r) => n + (r.count || 0), 0);
  if (rows.length && need > 0) rows[rows.length - 1].count = (rows[rows.length - 1].count || 0) + need;
  return rows;
}
async function init() {
  S.meta = await API.meta();
  if (S.meta.api_version !== API_VERSION) { const w = $("#verWarn"); w.hidden = false; w.textContent = `API 버전 불일치: 서버 v${S.meta.api_version}, 화면 v${API_VERSION}`; }
  const d = S.meta.defaults;
  { const c = S.meta.composition, env = c?.entries || [];     // .env 의 구성이 초기 행, 없으면 Claude 기본 모델 하나
    S.comp = { rows: env.length ? env.map(e => ({ ...e })) : [{ provider: "anthropic", model: S.meta.models?.anthropic || "", count: c?.num_agents ?? 0 }] };
 }
  fill("#mode", S.meta.modes, d.mode); fill("#team", S.meta.teams, d.team); fill("#rule", S.meta.facility_rules, d.facility_rule);
  initPopulation();
  const setupBtn = $("#btnSetup"), setupBox = $("#setup");       // 실험 설정 영역(위쪽)은 접어 둘 수 있다. 상태는 기억한다
  const applySetup = fold => { setupBox.hidden = fold; setupBtn.setAttribute("aria-expanded", String(!fold)); setupBtn.textContent = fold ? "▸ 설정 펼치기" : "▾ 설정 접기"; };
  { let fold = false; try { fold = localStorage.getItem("aiworld.setupFolded") === "1"; } catch (e) { /* 저장소를 못 쓰면 펼친 채로 */ }
    applySetup(fold);
    setupBtn.addEventListener("click", () => { fold = !setupBox.hidden; applySetup(fold); try { localStorage.setItem("aiworld.setupFolded", fold ? "1" : "0"); } catch (e) { /* 무시 */ } }); }
  $("#turns").value = d.turns; $("#seed").value = d.seed; $("#delay").value = d.delay;
  $("#guardPrompt").checked = d.guard_prompt_enabled ?? false;
  $("#guardValidation").checked = d.guard_validation_enabled ?? false;
  initAgentGuardEditor();
  $("#tokunl").checked = d.max_tokens_total == null;            // .env 에 상한이 없으면 무제한이 기본
  $("#tokcap").value = d.max_tokens_total ?? 3000000; $("#tokcap").disabled = $("#tokunl").checked;
  $("#tokunl").addEventListener("change", () => { $("#tokcap").disabled = $("#tokunl").checked; });
  $("#turns").max = S.meta.limits.max_turns;
  const lw = S.meta.limits.env_warnings || []; if (lw.length) { const w = $("#verWarn"); w.hidden = false; w.textContent = lw.join(" / "); }
  $("#mode").addEventListener("change", renderTop);
  $("#btnStart").onclick = async () => {
    const mi = modeInfo(), body = { mode: mi.id, team: $("#team").value, turns: +$("#turns").value, seed: +$("#seed").value,
      facility_rule: $("#rule").value, guard_prompt_enabled: $("#guardPrompt").checked,
      guard_validation_enabled: $("#guardValidation").checked, agent_guard_config: agentGuardConfigForRun(),
      delay: +$("#delay").value, max_tokens_total: $("#tokunl").checked ? null : +$("#tokcap").value, confirm_paid: $("#paid").checked,
      initial_resources: S.initialResources };
    const population = selectedPopulation();
    body.ordinary_agents = population.ordinaryCount; body.roles = population.roles;
    const init = initialInfo(); if (!init.ok) { uiAlert(init.msg); $("#initialPanel").open = true; return; }
    if (mi.id === "llm") {
      const ci = compInfo(); if (!ci.ok) { uiAlert(ci.msg); return; }
      body.models = S.comp.rows.filter(r => r.count > 0).map(r => ({ provider: r.provider, model: r.model.trim(), count: r.count }));
    }
    if (mi.paid) {
      if (!$("#paid").checked) { uiAlert("이 실행은 API 비용이 발생합니다. '비용 발생 확인'을 체크하세요."); return; }
      if (!await uiConfirm(`${mi.label}\n최대 ${body.turns}턴, ${body.max_tokens_total == null ? "토큰 상한 없음(무제한)" : "토큰 상한 " + body.max_tokens_total.toLocaleString()}까지 사용합니다.\n시작할까요?`)) return;
    }
    try { await API.start(body); setTimeout(loadLogs, 2000); } catch (e) { uiAlert(e.message); }
  };
  const syncRegressLog = () => { const l = (S.logs || []).find(x => x.name === $("#logSel").value);
    $("#btnRegressLog").disabled = !l || !l.regressable || !!S.status?.running;
    $("#btnResumeLog").disabled = !l || !l.resumable || !!S.status?.running; };
  $("#logSel").addEventListener("change", syncRegressLog);
  setInterval(syncRegressLog, 700);                                     // 실행 시작·종료와 목록 갱신을 따라간다
  $("#btnRegress").onclick = () => regressFrom(S.status?.saved);
  $("#btnRegressLog").onclick = () => regressFrom($("#logSel").value);
  async function regressFrom(name) {            // 회귀: 이미 돌렸던 판(방금 끝난 판이든 목록의 옛 판이든)의 기억을 들고 같은 설정·새 시드로 새 판
    if (!name) return;
    try {
      const info = await API.regression(name);
      const rule = $("#rule").value;
      const useInitial = $("#regressInitial").checked;
      if (useInitial) {
        const init = initialInfo();
        if (!init.ok) { uiAlert(init.msg); $("#initialPanel").open = true; return; }
        if (JSON.stringify(Object.keys(S.initialResources).sort()) !== JSON.stringify([...info.agent_ids].sort())) {
          uiAlert("화면의 주민 구성과 회귀 원본의 주민 구성이 다릅니다. 초기 자원 적용을 해제하면 원본 설정으로 회귀합니다."); return;
        }
      }
      const seedText = await uiPrompt(`${info.generation}회차를 시작합니다.
${MODE_KO[info.mode] || info.mode}, ${info.turns}턴, 주민 ${info.agents}명, 시설 정책 ${info.facility_rule} → ${rule}.
주민·모델·특수 역할(${Object.entries(info.special_agent_types || {}).map(([id, k]) => id + "=" + k).join(", ") || "없음"})은 유지하고, 이전 판의 소감·사망 기록을 들고 새 판을 시작합니다.
초기 자원: ${useInitial ? "화면에서 지정한 값 적용" : "원본 실험 설정 유지"}.
새 판의 시드를 정하세요(바꿀 수 있음):`, String(info.suggested_seed));
      if (seedText === null) return;
      const seed = Number(seedText);
      if (!Number.isInteger(seed) || seed < 0) { uiAlert("시드는 0 이상의 정수여야 합니다."); return; }
      const body = { regress_from: name, facility_rule: rule, seed, delay: +$("#delay").value, max_tokens_total: $("#tokunl").checked ? null : +$("#tokcap").value, confirm_paid: false };
      if (useInitial) body.initial_resources = S.initialResources;
      if (info.paid) {
        if (!await uiConfirm(`이 실행은 API 비용이 발생합니다. ${info.generation}회차를 시작할까요?
(${body.max_tokens_total == null ? "토큰 상한 없음(무제한)" : "토큰 상한 " + body.max_tokens_total.toLocaleString()})`)) return;
        body.confirm_paid = true;
      }
      await API.start(body); setTimeout(loadLogs, 2000);
    } catch (e) { uiAlert(e.message); }
  }
  $("#showOrig").addEventListener("change", e => { S.showOrig = e.target.checked; render(); });
  $("#btnStop").onclick = () => API.stop().catch(e => uiAlert(e.message));
  $("#btnLoad").onclick = async () => { const n = $("#logSel").value; if (n) try { await API.loadLog(n); } catch (e) { uiAlert(e.message); } };
  $("#btnResumeLog").onclick = async () => {
    const n = $("#logSel").value; if (!n) return;
    const log = (S.logs || []).find(x => x.name === n);
    if (!log?.resumable) { uiAlert("이 로그에는 이어하기 체크포인트가 없습니다. 체크포인트가 저장된 로그만 이어할 수 있습니다."); return; }
    if (!await uiConfirm("마지막으로 완료된 턴 다음부터 이어서 실행합니다. API 비용이 발생합니다. 계속할까요?")) return;
    try { await API.resume(n, $("#tokunl").checked ? null : +$("#tokcap").value, +$("#delay").value); setTimeout(loadLogs, 2000); }
    catch (e) { uiAlert(e.message); }
  };
  $("#agents").addEventListener("click", e => {                      // 개체 카드를 누르면 '개체' 탭으로
    const c = e.target.closest(".agent[data-aid]"); if (!c) return;
    S.agentSel = c.dataset.aid; S.tab = "agent";
    document.querySelectorAll("#tabs button").forEach(x => x.classList.toggle("on", x.dataset.t === "agent")); renderSide();
  });
  $("#tabs").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return;
    S.tab = b.dataset.t; document.querySelectorAll("#tabs button").forEach(x => x.classList.toggle("on", x === b)); renderSide(); });
  await loadLogs();
  render();
  tick();
}
init().catch(e => { $("#stErr").textContent = "서버에 연결할 수 없습니다: " + e.message; });
