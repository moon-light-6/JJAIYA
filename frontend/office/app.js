// 첫 채팅 화면은 기존 실행을 조회하고 요청 입력만 처리한다.
const $ = id => document.getElementById(id);
const requestInput = $('request-input');
const feedback = $('feedback');
const conditionFeedback = $('condition-feedback');
let selectedScope = 'consolidated';
let submittedPayload = '';
let createdRunId = '';
let creatingRun = false;
let activeRunId = '';
let runEvents = [];
let eventCursor = 0;
let pollTimer = null;
let currentRun = null;
let runLoadSequence = 0;
let runRefreshSequence = 0;
let reportRequestSequence = 0;
let planActionBusy = false;
let planDecisionUncertain = false;
let selectedReportKey = '';
let selectedReportAgentId = '';
let detailViewOpen = false;
let activeDetailTab = 'organization';
let replayMode = false;
let replayPlaying = false;
let replayIndex = -1;
let replayTimer = null;
let replayIntervalMs = 1000;
let activityFilter = 'all';
let selectedAgentId = '';
let lastTransferSeq = null;
let finalActionBusy = false;
let finalDecisionUncertain = false;
let finalReportText = '';
let finalReportLoadedFor = '';
let finalReportLoadingFor = '';
let finalReportRenderedFor = '';
const planDecisionIds = new Map();
const finalDecisionIds = new Map();

// Office 화면은 서버에서 단일 HTML·JS 경로로 제공되므로 Figma 원본 SVG를 데이터 URL로 연결한다.
const icons = {
  'arrow-up': 'PHN2ZyBwcmVzZXJ2ZUFzcGVjdFJhdGlvPSJub25lIiBvdmVyZmxvdz0idmlzaWJsZSIgc3R5bGU9ImRpc3BsYXk6IGJsb2NrOyIgd2lkdGg9IjIwIiBoZWlnaHQ9IjIwIiB2aWV3Qm94PSIwIDAgMjAgMjAiIGZpbGw9Im5vbmUiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+CjxnIGlkPSJhcnJvdyB1cCI+CjxwYXRoIGlkPSJWZWN0b3IiIGQ9Ik0xMCAxNS44MzMzVjQuMTY2NjdNMTUuODMzMyAxMEwxMCA0LjE2NjY3TDQuMTY2NjcgMTAiIHN0cm9rZS13aWR0aD0iMS40MTY2NyIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIiBzdHJva2U9IndoaXRlIi8+CjwvZz4KPC9zdmc+Cg==',
  chat: 'PHN2ZyBwcmVzZXJ2ZUFzcGVjdFJhdGlvPSJub25lIiBvdmVyZmxvdz0idmlzaWJsZSIgc3R5bGU9ImRpc3BsYXk6IGJsb2NrOyIgd2lkdGg9IjE4IiBoZWlnaHQ9IjE4IiB2aWV3Qm94PSIwIDAgMTggMTgiIGZpbGw9Im5vbmUiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+CjxnIGlkPSJKSkVZQSAvIENoYXQgaWNvbiI+CjxwYXRoIGlkPSJWZWN0b3IiIGQ9Ik0xNS43NSA4LjYyNUMxNS43NSA5LjQ2MjE4IDE1LjU4NTEgMTAuMjkxMiAxNS4yNjQ3IDExLjA2NDZDMTQuOTQ0NCAxMS44MzgxIDE0LjQ3NDggMTIuNTQwOCAxMy44ODI4IDEzLjEzMjhDMTMuMjkwOCAxMy43MjQ4IDEyLjU4ODEgMTQuMTk0NCAxMS44MTQ2IDE0LjUxNDdDMTEuMDQxMiAxNC44MzUxIDEwLjIxMjIgMTUgOS4zNzUgMTVIM0w0LjUgMTJDMy44Mjk0IDExLjE4OTMgMy4zNjk4OSAxMC4yMjUyIDMuMTYyNDMgOS4xOTM3NUMyLjk1NDk3IDguMTYyMjkgMy4wMDYwMiA3LjA5NTUyIDMuMzExMDMgNi4wODg1OUMzLjYxNjA0IDUuMDgxNjYgNC4xNjU1MyA0LjE2NTg3IDQuOTEwNDggMy40MjI5QzUuNjU1NDMgMi42Nzk5NCA2LjU3MjY4IDIuMTMyOSA3LjU4MDQyIDEuODMwNTdDOC41ODgxNyAxLjUyODI1IDkuNjU1MDcgMS40ODAwNCAxMC42ODYgMS42OTAyNUMxMS43MTY5IDEuOTAwNDYgMTIuNjc5NyAyLjM2MjU1IDEzLjQ4ODYgMy4wMzUzMUMxNC4yOTc2IDMuNzA4MDYgMTQuOTI3NCA0LjU3MDU3IDE1LjMyMiA1LjU0NTg5QzE1LjcxNjUgNi41MjEyMSAxNS44NjM2IDcuNTc5MDMgMTUuNzUgOC42MjVaIiBzdHJva2Utd2lkdGg9IjEuMjc1IiBzdHJva2UtbGluZWNhcD0icm91bmQiIHN0cm9rZS1saW5lam9pbj0icm91bmQiIHN0cm9rZT0iI0FFQjhDOCIvPgo8L2c+Cjwvc3ZnPgo=',
  paperclip: 'PHN2ZyBwcmVzZXJ2ZUFzcGVjdFJhdGlvPSJub25lIiBvdmVyZmxvdz0idmlzaWJsZSIgc3R5bGU9ImRpc3BsYXk6IGJsb2NrOyIgd2lkdGg9IjE5IiBoZWlnaHQ9IjE5IiB2aWV3Qm94PSIwIDAgMTkgMTkiIGZpbGw9Im5vbmUiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+CjxnIGlkPSJwYXBlcmNsaXAiPgo8cGF0aCBpZD0iVmVjdG9yIiBkPSJNMTYuNjI1IDguNzA4MzNMOS4xMDQxNyAxNi4yMjkyQzguMzQxOSAxNi44MDA5IDcuMzk5IDE3LjA3ODQgNi40NDg1NiAxNy4wMTA5QzUuNDk4MTMgMTYuOTQzMyA0LjYwMzk2IDE2LjUzNTIgMy45MzAyIDE1Ljg2MTVDMy4yNTY0NSAxNS4xODc3IDIuODQ4MzQgMTQuMjkzNSAyLjc4MDc5IDEzLjM0MzFDMi43MTMyNSAxMi4zOTI3IDIuOTkwOCAxMS40NDk4IDMuNTYyNSAxMC42ODc1TDExLjA4MzMgMy4xNjY2N0MxMS42MDgyIDIuNjQxNzYgMTIuMzIwMiAyLjM0Njg3IDEzLjA2MjUgMi4zNDY4N0MxMy44MDQ4IDIuMzQ2ODcgMTQuNTE2OCAyLjY0MTc2IDE1LjA0MTcgMy4xNjY2N0MxNS41NjY2IDMuNjkxNTcgMTUuODYxNSA0LjQwMzUgMTUuODYxNSA1LjE0NTgzQzE1Ljg2MTUgNS44ODgxNiAxNS41NjY2IDYuNjAwMDkgMTUuMDQxNyA3LjEyNUw3LjUyMDgzIDE0LjY0NThDNy4yMDU4OSAxNC45NjA4IDYuNzc4NzMgMTUuMTM3NyA2LjMzMzMzIDE1LjEzNzdDNS44ODc5MyAxNS4xMzc3IDUuNDYwNzggMTQuOTYwOCA1LjE0NTgzIDE0LjY0NThDNC44MzA4OSAxNC4zMzA5IDQuNjUzOTUgMTMuOTAzNyA0LjY1Mzk1IDEzLjQ1ODNDNC42NTM5NSAxMy4wMTI5IDQuODMwODkgMTIuNTg1OCA1LjE0NTgzIDEyLjI3MDhMMTEuODc1IDUuNTQxNjciIHN0cm9rZS13aWR0aD0iMS4zNDU4MyIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIiBzdHJva2U9IiM3Nzc5ODIiLz4KPC9nPgo8L3N2Zz4K',
  plus: 'PHN2ZyBwcmVzZXJ2ZUFzcGVjdFJhdGlvPSJub25lIiBvdmVyZmxvdz0idmlzaWJsZSIgc3R5bGU9ImRpc3BsYXk6IGJsb2NrOyIgd2lkdGg9IjE4IiBoZWlnaHQ9IjE4IiB2aWV3Qm94PSIwIDAgMTggMTgiIGZpbGw9Im5vbmUiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+CjxnIGlkPSJwbHVzIj4KPHBhdGggaWQ9IlZlY3RvciIgZD0iTTkgMy43NVYxNC4yNU0zLjc1IDlIMTQuMjUiIHN0cm9rZS13aWR0aD0iMS4yNzUiIHN0cm9rZS1saW5lY2FwPSJyb3VuZCIgc3Ryb2tlLWxpbmVqb2luPSJyb3VuZCIgc3Ryb2tlPSJ3aGl0ZSIvPgo8L2c+Cjwvc3ZnPgo=',
  settings: 'PHN2ZyBwcmVzZXJ2ZUFzcGVjdFJhdGlvPSJub25lIiBvdmVyZmxvdz0idmlzaWJsZSIgc3R5bGU9ImRpc3BsYXk6IGJsb2NrOyIgd2lkdGg9IjE4IiBoZWlnaHQ9IjE4IiB2aWV3Qm94PSIwIDAgMTggMTgiIGZpbGw9Im5vbmUiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+CjxnIGlkPSJzZXR0aW5ncyIgY2xpcC1wYXRoPSJ1cmwoI2NsaXAwXzBfMzgpIj4KPHBhdGggaWQ9IlZlY3RvciIgZD0iTTExLjI1IDlDMTEuMjUgMTAuMjQyNiAxMC4yNDI2IDExLjI1IDkgMTEuMjVDNy43NTczNiAxMS4yNSA2Ljc1IDEwLjI0MjYgNi43NSA5QzYuNzUgNy43NTczNiA3Ljc1NzM2IDYuNzUgOSA2Ljc1QzEwLjI0MjYgNi43NSAxMS4yNSA3Ljc1NzM2IDExLjI1IDlaIiBzdHJva2Utd2lkdGg9IjEuMjc1IiBzdHJva2UtbGluZWNhcD0icm91bmQiIHN0cm9rZS1saW5lam9pbj0icm91bmQiIHN0cm9rZT0iI0FFQjhDOCIvPgo8cGF0aCBpZD0iVmVjdG9yXzIiIGQ9Ik05IDEuNVYzLjc1TTkgMTQuMjVWMTYuNU0xLjUgOUgzLjc1TTE0LjI1IDlIMTYuNU0zLjc1IDMuNzVMNS4yNSA1LjI1TTEyLjc1IDEyLjc1TDE0LjI1IDE0LjI1TTE0LjI1IDMuNzVMMTIuNzUgNS4yNU01LjI1IDEyLjc1TDMuNzUgMTQuMjUiIHN0cm9rZS13aWR0aD0iMS4yNzUiIHN0cm9rZS1saW5lY2FwPSJyb3VuZCIgc3Ryb2tlLWxpbmVqb2luPSJyb3VuZCIgc3Ryb2tlPSIjQUVCOEM4Ii8+CjwvZz4KPGRlZnM+CjxjbGlwUGF0aCBpZD0iY2xpcDBfMF8zOCI+CjxyZWN0IHdpZHRoPSIxOCIgaGVpZ2h0PSIxOCIgZmlsbD0id2hpdGUiLz4KPC9jbGlwUGF0aD4KPC9kZWZzPgo8L3N2Zz4K',
  shield: 'PHN2ZyBwcmVzZXJ2ZUFzcGVjdFJhdGlvPSJub25lIiBvdmVyZmxvdz0idmlzaWJsZSIgc3R5bGU9ImRpc3BsYXk6IGJsb2NrOyIgd2lkdGg9IjIwIiBoZWlnaHQ9IjIwIiB2aWV3Qm94PSIwIDAgMjAgMjAiIGZpbGw9Im5vbmUiIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyI+CjxnIGlkPSJzaGllbGQiPgo8cGF0aCBpZD0iVmVjdG9yIiBkPSJNMTAgMTguMzMzM0MxMCAxOC4zMzMzIDE2LjY2NjcgMTUgMTYuNjY2NyA5LjE2NjY3VjQuMTY2NjdMMTAgMS42NjY2N0wzLjMzMzMzIDQuMTY2NjdWOS4xNjY2N0MzLjMzMzMzIDE1IDEwIDE4LjMzMzMgMTAgMTguMzMzM1oiIHN0cm9rZS13aWR0aD0iMS40MTY2NyIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIiBzdHJva2U9IiMxNDI2NEEiLz4KPHBhdGggaWQ9IlZlY3Rvcl8yIiBkPSJNNy41IDEwTDkuMTY2NjcgMTEuNjY2N0wxMi41IDguMzMzMzMiIHN0cm9rZS13aWR0aD0iMS40MTY2NyIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIiBzdHJva2U9IiMxNDI2NEEiLz4KPC9nPgo8L3N2Zz4K'
};

document.querySelectorAll('img[data-icon]').forEach(image => {
  const source = icons[image.dataset.icon];
  if (source) image.src = 'data:image/svg+xml;base64,' + source;
});

const statusLabels = {
  planning: '계획 준비 중',
  awaiting_plan_approval: '계획 승인 대기',
  ready: '조사 시작 대기',
  researching: '조사 중',
  verifying: '검증 중',
  writing: '보고서 작성 중',
  awaiting_final_approval: '최종 승인 대기',
  needs_revision: '보완 대기',
  completed: '완료',
  guard_failed: '검증 중단',
  budget_exhausted: '한도 도달',
  failed: '중단'
};

function showMessage(message) {
  feedback.textContent = message;
}

function setScreen(screen) {
  const conditionsVisible = screen === 'conditions';
  $('screen-new-chat').hidden = conditionsVisible;
  $('screen-conditions').hidden = !conditionsVisible;
  $('back-to-chat').hidden = !conditionsVisible;
  $('page-eyebrow').textContent = conditionsVisible ? '13  CHAT · ANALYSIS SCOPE' : '01  CHAT HOME';
  $('page-title').textContent = conditionsVisible ? '채팅방 · 분석 조건 확인' : '채팅 · 새 작업';
  $('topbar-title').textContent = conditionsVisible ? compactRequest(requestInput.value) : '새 채팅';
  window.scrollTo(0, 0);
}

function openConditions() {
  const request = requestInput.value.trim();
  feedback.textContent = '';
  if (!request) {
    showMessage('분석할 내용을 먼저 입력하세요.');
    requestInput.focus();
    return;
  }
  $('prompt-summary').value = request;
  $('condition-feedback').textContent = '';
  setScreen('conditions');
  $('company').focus();
}

function selectYearOption(button, year = '') {
  document.querySelectorAll('.year-option').forEach(option => option.setAttribute('aria-pressed', String(option === button)));
  const custom = button.id === 'custom-year';
  $('year-input-wrap').classList.toggle('is-visible', custom);
  $('fiscal-year').value = custom ? '' : year;
  if (custom) $('fiscal-year').focus();
}

function conditionValues() {
  return {
    company: $('company').value.trim(),
    corp_code: $('corp-code').value.trim(),
    fiscal_year: Number($('fiscal-year').value),
    scope: selectedScope,
    rcept_no: $('rcept-no').value.trim()
  };
}

function validateConditions(target) {
  if (!target.company) return ['회사명을 입력하세요.', $('company')];
  if (!/^\d{8}$/.test(target.corp_code)) return ['기업 고유번호(corp_code)는 숫자 8자리로 입력하세요.', $('corp-code')];
  if (!Number.isInteger(target.fiscal_year) || target.fiscal_year < 1900 || target.fiscal_year > 2100) {
    return ['사업연도를 1900년부터 2100년 사이의 정수로 선택하거나 입력하세요.', $('fiscal-year')];
  }
  if (!/^\d{14}$/.test(target.rcept_no)) return ['공시 접수번호(rcept_no)는 숫자 14자리로 입력하세요.', $('rcept-no')];
  return null;
}

function apiErrorMessage(value, fallback) {
  if (Array.isArray(value?.detail)) return value.detail.map(item => item.msg).filter(Boolean).join(' · ') || fallback;
  if (typeof value?.detail === 'string') return value.detail;
  return fallback;
}

async function createAnalysis(event) {
  event.preventDefault();
  if (creatingRun) return;
  conditionFeedback.classList.remove('is-success');
  const target = conditionValues();
  const invalid = validateConditions(target);
  if (invalid) {
    conditionFeedback.textContent = invalid[0];
    invalid[1].focus();
    return;
  }

  const payload = {request: $('prompt-summary').value.trim(), targets: [target], mode: 'mock'};
  const fingerprint = JSON.stringify(payload);
  if (fingerprint === submittedPayload && createdRunId) {
    conditionFeedback.classList.add('is-success');
    conditionFeedback.textContent = '이 입력으로 분석 요청이 이미 등록되었습니다.';
    return;
  }

  const button = $('start-analysis');
  creatingRun = true;
  button.disabled = true;
  button.textContent = '계획을 요청하는 중…';
  conditionFeedback.textContent = '';
  try {
    const response = await fetch('/api/office/runs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify(payload)
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(result, '분석 요청을 등록하지 못했습니다. 입력값을 확인한 뒤 다시 시도하세요.'));
    createdRunId = result.run_id || '';
    if (!createdRunId) throw new Error('서버 응답에 실행 ID가 없습니다. 실행 목록에서 등록 여부를 확인하세요.');
    submittedPayload = fingerprint;
    await showRun(createdRunId);
    conditionFeedback.classList.add('is-success');
    conditionFeedback.textContent = '요청이 등록되었습니다. 진행 화면으로 이동합니다.';
    await loadRecentRuns();
  } catch (error) {
    conditionFeedback.textContent = error.message || '분석 요청 중 오류가 발생했습니다.';
  } finally {
    creatingRun = false;
    button.disabled = false;
    button.innerHTML = '<span aria-hidden="true">✓</span> 조건 확정 및 분석 시작';
  }
}

function startNewChat() {
  activeRunId = '';
  selectedAgentId = '';
  activityFilter = 'all';
  if (pollTimer) clearTimeout(pollTimer);
  try { window.history?.replaceState({}, '', window.location.pathname || '/'); } catch {}
  requestInput.value = '';
  $('prompt-summary').value = '';
  $('condition-form').reset();
  $('fiscal-year').value = '';
  $('year-input-wrap').classList.remove('is-visible');
  document.querySelectorAll('.year-option').forEach(option => option.setAttribute('aria-pressed', 'false'));
  document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option.dataset.scope === 'consolidated')));
  selectedScope = 'consolidated';
  conditionFeedback.textContent = '';
  conditionFeedback.classList.remove('is-success');
  feedback.textContent = '';
  submittedPayload = '';
  createdRunId = '';
  setScreen('new-chat');
}

function compactRequest(value) {
  const normalized = String(value || '').replace(/\s+/g, ' ').trim();
  return normalized.length > 27 ? normalized.slice(0, 27) + '…' : normalized;
}

function formatUpdatedAt(value) {
  if (!value) return '저장된 실행';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '저장된 실행' : date.toLocaleString('ko-KR', {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'
  });
}

function renderRuns(runs) {
  const list = $('history-list');
  list.replaceChildren();
  if (!runs.length) {
    const empty = document.createElement('p');
    empty.className = 'history-empty';
    empty.textContent = '아직 채팅 기록이 없습니다.';
    list.append(empty);
    return;
  }

  for (const run of runs.slice(0, 8)) {
    const item = document.createElement('article');
    item.className = 'history-item';
    item.tabIndex = 0;
    item.setAttribute('role', 'button');
    item.addEventListener('click', () => showRun(run.run_id));
    item.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') showRun(run.run_id); });
    const title = document.createElement('p');
    title.className = 'history-title';
    title.textContent = compactRequest(run.request) || '새 재무 분석';
    const meta = document.createElement('p');
    meta.className = 'history-meta';
    meta.textContent = (statusLabels[run.status] || '저장된 실행') + ' · ' + formatUpdatedAt(run.updated_at);
    const icon = document.createElement('img');
    icon.className = 'history-icon';
    icon.alt = '';
    icon.src = 'data:image/svg+xml;base64,' + icons.chat;
    const copy = document.createElement('div');
    copy.className = 'history-copy';
    copy.append(title, meta);
    item.append(icon, copy);
    list.append(item);
  }
}

async function loadRecentRuns() {
  const list = $('history-list');
  try {
    const response = await fetch('/api/office/runs', {method: 'GET', headers: {Accept: 'application/json'}});
    if (!response.ok) throw new Error('최근 채팅을 불러오지 못했습니다.');
    const runs = await response.json();
    const savedRuns = Array.isArray(runs) ? runs : [];
    renderRuns(savedRuns);
    const requestedRunId = new URLSearchParams(window.location.search || '').get('run_id');
    if (!requestedRunId) {
      const latestRun = savedRuns
        .filter(run => run && run.run_id)
        .sort((left, right) => Date.parse(right.updated_at || right.created_at || '') - Date.parse(left.updated_at || left.created_at || ''))[0];
      if (latestRun) showRun(latestRun.run_id);
    }
  } catch {
    const error = document.createElement('p');
    error.className = 'history-empty';
    error.textContent = '최근 기록을 불러올 수 없습니다.';
    list.replaceChildren(error);
  }
}

$('new-chat').addEventListener('click', () => {
  startNewChat();
});

document.querySelectorAll('.quick-card').forEach(card => {
  card.addEventListener('click', () => {
    const preset = quickRequestPresets[card.dataset.requestId] || null;
    requestInput.value = preset ? preset.request : card.dataset.request || '';
    applyConditionPreset(preset);
    requestInput.focus();
    showMessage('요청 문구를 입력창에 채웠습니다.');
  });
});

$('composer').addEventListener('submit', event => {
  event.preventDefault();
  openConditions();
});

$('back-to-chat').addEventListener('click', () => {
  if (!$('screen-progress').hidden) startNewChat();
  else { requestInput.value = $('prompt-summary').value; setScreen('new-chat'); requestInput.focus(); }
});

const quickRequestPresets = {
  'seojin-2025': {
    request: `서진시스템의 2025년 연결 기준 수익성과 재무 상태를 분석해줘.\n\n다음 항목을 중점적으로 조사해줘.\n1. 영업이익 변동의 주요 원인\n2. 영업활동현금흐름 변동의 주요 원인\n3. 우발채무 및 약정사항에 공시된 소송사건의 건수와 소송가액\n4. 지급보증 및 담보로 제공한 자산의 내용\n\n분석 시 다음 원칙을 지켜줘.\n- 재무제표의 수치는 원문 표와 주석을 기준으로 확인할 것.\n- 본문과 주석의 내용을 대조할 것.\n- 숫자는 유지하고 설명과 원인을 중심으로 조사할 것.\n- 원문에 없는 수치는 임의로 추정하지 말 것.\n- 계산한 값은 원수치, 산식, 계산값을 구분할 것.\n- 모든 주요 주장에 대해 확인 가능한 원문 근거를 제시할 것.`,
    company: '서진시스템', corp_code: '00838005', fiscal_year: 2025,
    scope: 'consolidated', rcept_no: '20260323001543'
  }
};

function applyConditionPreset(preset) {
  $('company').value = preset?.company || '';
  $('corp-code').value = preset?.corp_code || '';
  $('rcept-no').value = preset?.rcept_no || '';
  const fiscalYear = preset?.fiscal_year ? String(preset.fiscal_year) : '';
  const yearOptions = Array.from(document.querySelectorAll('.year-option'));
  const yearOption = yearOptions.find(option => option.dataset.year === fiscalYear);
  if (yearOption) selectYearOption(yearOption, fiscalYear);
  else if (fiscalYear) {
    selectYearOption($('custom-year'));
    $('fiscal-year').value = fiscalYear;
  } else {
    yearOptions.forEach(option => option.setAttribute('aria-pressed', 'false'));
    $('year-input-wrap').classList.remove('is-visible');
    $('fiscal-year').value = '';
  }
  selectedScope = preset?.scope || 'consolidated';
  document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option.dataset.scope === selectedScope)));
}

document.querySelectorAll('.year-option[data-year]').forEach(button => {
  button.addEventListener('click', () => selectYearOption(button, button.dataset.year));
});
$('custom-year').addEventListener('click', () => selectYearOption($('custom-year')));

document.querySelectorAll('.scope-option').forEach(button => {
  button.addEventListener('click', () => {
    selectedScope = button.dataset.scope;
    document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option === button)));
  });
});

$('condition-form').addEventListener('submit', createAnalysis);

$('attach-pdf').addEventListener('click', () => {
  showMessage('PDF 추가는 다음 화면에서 연결할 수 있습니다.');
});

$('settings').addEventListener('click', () => {
  showMessage('설정은 다음 화면에서 연결할 수 있습니다.');
});

loadRecentRuns();

const runStatusLabels = {
  planning: '계획 수립 중', awaiting_plan_approval: '계획 승인 대기', ready: '조사 시작 대기',
  researching: '자료 조사 중', verifying: '검증 중', writing: '보고서 작성 중',
  awaiting_final_approval: '최종 승인 대기', needs_revision: '보완 대기', completed: '완료',
  budget_exhausted: '실행 한도 도달', guard_failed: '검증 실패로 중단', failed: '실행 실패'
};
const terminalStatuses = new Set(['completed', 'budget_exhausted', 'guard_failed', 'failed']);
const agentNames = {A: '사람 총괄', B: 'B · 계획 반장', C: 'C · 재무 조사 반장', D: 'D · 문서 조사 일꾼', E: 'E · 독립 검증 반장', F: 'F · 보고서 작성 반장'};
const agentRoles = {
  A: '계획 및 최종 결과의 승인 주체', B: '요청을 조사 계획과 업무 범위로 정리',
  C: '재무 수치와 계산 근거 조사', D: '주석·감사 의견 등 문서 근거 조사',
  E: 'Python 규칙 검사와 독립 검토', F: '검증된 근거를 보고서로 취합'
};
const eventLabels = {
  request_received: '분석 요청 등록', meeting: '시스템 회의 안건', meeting_started: '에이전트 회의 시작',
  meeting_completed: '에이전트 회의 보고 완료', task_started: '반장 업무 시작', task_completed: '반장 업무 완료',
  task_failed: '반장 업무 실패', agent_task_started: '일꾼 작업 시작', agent_task_completed: '일꾼 작업 완료',
  agent_task_failed: '일꾼 작업 실패', agent_turn_started: '에이전트 발언 시작', agent_turn_completed: '에이전트 발언 완료',
  agent_message: '에이전트 보고', agent_model_output: '모델 응답 기록', tool_task_started: '자료 처리 시작',
  tool_task_completed: '자료 처리 완료', tool_progress: '자료 처리 진행', approval_requested: '사람 승인 요청',
  human_decision: '사람 승인 결정', human_message: '사람 지시 전달', guard_checked: '검증 결과 기록',
  guard_rollback: '수정 요청', guard_exhausted: '검증 재시도 한도', research_requested: '추가 조사 요청',
  execution_recovered: '실행 복구·재개',
  verification_result: '검증 결과 취합', execution_stopped: '실행 중단', agent_response_rejected: '응답 검증 및 재시도',
  human_question: '사람에게 질문', question_deferred: '질문 후속 처리 보류'
};

function createText(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = value || '';
  return element;
}

const setLegacyScreen = setScreen;
setScreen = function(screen) {
  $('app-shell').classList.toggle('is-running', screen === 'progress');
  $('workspace').classList.toggle('is-running', screen === 'progress');
  if (screen !== 'progress') {
    $('screen-progress').hidden = true;
    setLegacyScreen(screen);
    return;
  }
  $('screen-new-chat').hidden = true;
  $('screen-conditions').hidden = true;
  $('screen-progress').hidden = false;
  $('back-to-chat').hidden = false;
  $('back-to-chat').textContent = '← 새 채팅';
  $('page-eyebrow').textContent = 'SAI RESEARCH OFFICE / DEMO';
  $('page-title').textContent = '연구 워크스페이스';
  $('topbar-title').textContent = '실행 진행';
  window.scrollTo(0, 0);
};

function eventDescription(event) {
  if (event.kind === 'agent_message') return event.message?.speech || '';
  if (event.kind === 'meeting') return '시스템이 기록한 안건: ' + (event.detail || event.stage || '');
  if (event.kind === 'task_started' || event.kind === 'task_completed') return [event.actor, event.work].filter(Boolean).join(' · ');
  if (event.kind.startsWith('agent_task_')) return agentNames[event.agent_id] || event.agent_id || '';
  if (event.kind === 'tool_progress') return event.message || '';
  if (event.kind === 'approval_requested') return event.stage === 'plan' ? '계획 승인 대기 상태로 전환되었습니다.' : '최종 보고서 승인 대기 상태로 전환되었습니다.';
  if (event.kind === 'guard_checked') return (event.stage || '') + ' · Python 검사 ' + (event.python?.passed ? '통과' : '확인 필요') + (event.llm?.executed ? ' · E 독립 검토 포함' : '');
  if (event.kind === 'guard_rollback') return event.feedback || '';
  if (event.kind === 'execution_stopped') return event.error?.message || event.status || '';
  if (event.kind === 'human_decision') return event.approve ? '승인' : '보완 요청';
  if (event.kind === 'verification_result') return '검증 이슈 ' + (event.result?.issues?.length ?? 0) + '건';
  return [event.department, event.phase, event.stage, event.subtopic_id, event.error_type].filter(Boolean).join(' · ');
}

function renderAgentStructure(run) {
  const grid = $('agent-grid');
  grid.replaceChildren();
  const departments = run.organization?.departments || {};
  const phaseAgent = {planning: ['B'], researching: ['C', 'D'], verifying: ['E'], writing: ['F']}[run.status] || [];
  const addAgent = (id, department, isLeader) => {
    const state = run.agent_states?.[id] || {};
    const active = state.status === 'working' || state.speaking || phaseAgent.includes(id);
    const label = id === 'A' ? (['awaiting_plan_approval', 'awaiting_final_approval'].includes(run.status) ? '승인 대기' : '사람 총괄')
      : state.status === 'failed' ? '실패' : state.speaking ? '보고 중' : active ? (id === 'E' ? '검토 중' : id === 'F' ? '작성 중' : '작업 중')
      : state.status === 'standby' && state.completed_tasks ? '대기 · 완료 ' + state.completed_tasks + '건' : '대기';
    const card = document.createElement('article');
    card.className = 'agent-card' + (isLeader ? ' is-leader' : ' is-worker');
    const head = document.createElement('div');
    head.className = 'agent-card-head';
    head.append(createText('strong', '', agentNames[id] || id));
    head.append(createText('span', 'agent-state' + (active ? ' is-working' : state.status === 'failed' ? ' is-failed' : ''), label));
    card.append(head, createText('p', 'agent-role', department + ' · ' + agentRoles[id]));
    return card;
  };
  grid.append(addAgent('A', '사람 총괄', true));
  for (const [key, department] of Object.entries(departments)) {
    const group = document.createElement('section');
    group.className = 'department-card';
    group.append(createText('h4', 'department-title', department.name || key));
    if (department.leader) group.append(addAgent(department.leader, department.name || key, true));
    for (const member of department.members || []) group.append(addAgent(member, department.name || key, false));
    grid.append(group);
  }
  const checks = runEvents.filter(event => event.kind === 'guard_checked');
  const last = checks[checks.length - 1];
  const python = last ? (last.python?.passed ? '통과' : '이슈 있음') : '실행 기록 없음';
  const independent = last?.llm?.executed ? (last.llm.passed ? '검토 통과' : '검토 이슈 있음') : last ? '검토 미실행' : '실행 기록 없음';
  $('guard-row').replaceChildren(createText('span', 'guard-chip', 'Python 검증 · ' + python), createText('span', 'guard-chip', 'E 독립 검토 · ' + independent));
}

function renderEvents() {
  const list = $('event-list');
  list.replaceChildren();
  if (!runEvents.length) {
    list.append(createText('p', 'event-empty', '서버에 저장된 실행 이벤트가 아직 없습니다.'));
    return;
  }
  for (const event of runEvents) {
    const item = document.createElement('article');
    item.className = 'event-item';
    item.append(createText('strong', '', eventLabels[event.kind] || event.kind || '실행 이벤트'));
    const description = eventDescription(event);
    if (description) item.append(createText('p', '', description));
    item.append(createText('time', 'event-time', formatUpdatedAt(event.created_at)));
    list.append(item);
  }
}

function reportPhaseLabel(phase, taskKind) {
  if (taskKind === 'numeric') return '재무 수치 개별 보고';
  if (taskKind === 'document') return '문서 조사 개별 보고';
  return ({research_report: '조사 보고', writing_report: '작성 업무 보고'}[phase] || phase || '업무 보고');
}

function reportEntryKey(entry) {
  return [entry.agent_id, entry.phase, entry.revision || '', entry.round || '', entry.speech || ''].join('|');
}

function matchingReportEvent(agentId, phase, revision, speech) {
  return runEvents.find(event => event.kind === 'agent_message' && event.agent_id === agentId &&
    event.phase === phase && (!revision || !event.revision || event.revision === revision) &&
    (speech === undefined || event.message?.speech === speech));
}

function buildReportEntries(run) {
  const entries = [];
  for (const record of run.department_reports || []) {
    for (const report of record.worker_reports || []) {
      const entry = {
        ...report, agent_id: report.agent_id, phase: 'research_report',
        revision: record.revision, round: record.round, report_kind: 'individual'
      };
      const event = matchingReportEvent(entry.agent_id, entry.phase, entry.revision, entry.speech);
      entries.push({...entry, event, created_at: event?.created_at || '', seq: Number(event?.seq) || 0});
    }
    if (record.speech && record.agent_id) {
      const phase = record.agent_id === 'F' ? 'writing_report' : (record.phase || 'department_report');
      const entry = {...record, phase, report_kind: 'individual'};
      const event = matchingReportEvent(entry.agent_id, phase, entry.revision, entry.speech);
      entries.push({...entry, event, created_at: event?.created_at || '', seq: Number(event?.seq) || 0});
    }
  }
  for (const event of runEvents) {
    if (event.kind !== 'agent_message' || !['research_report', 'writing_report'].includes(event.phase)) continue;
    const speech = event.message?.speech;
    if (!speech) continue;
    const exists = entries.some(entry => entry.agent_id === event.agent_id && entry.phase === event.phase &&
      entry.speech === speech && (!entry.revision || !event.revision || entry.revision === event.revision));
    if (!exists) entries.push({
      agent_id: event.agent_id, department: event.department, phase: event.phase,
      revision: event.revision, speech, questions: event.message?.questions || [],
      evidence_ids: event.message?.evidence_ids || [], report_kind: 'individual',
      event, created_at: event.created_at || '', seq: Number(event.seq) || 0, origin: event.origin
    });
  }
  return entries.sort((a, b) => (Number(a.revision) || 0) - (Number(b.revision) || 0) ||
    (a.seq && b.seq ? a.seq - b.seq : (Number(a.round) || 0) - (Number(b.round) || 0)));
}

function reportTaskLabel(taskId) {
  const match = String(taskId || '').match(/:r\d+:(.+):([BCDEF]):\d+$/);
  const phase = match?.[1] || '';
  const round = phase.match(/^(numeric|document)_research_round_(\d+)$/);
  if (round) return (round[1] === 'numeric' ? '재무 수치 조사' : '문서 조사') + ' · ' + round[2] + '회차';
  return ({research_report: '조사 내용 보고', writing_report: '작성 업무 보고',
    select_scope: '조사 범위 선정', build_plan: '계획 수립', verify_findings: '조사 결과 검증',
    verify_report: '보고서 검증', write_report: '보고서 작성'}[phase] || phase || '업무 ID 기록');
}

function agentStatusLabel(run, agentId) {
  const state = run.agent_states?.[agentId] || {};
  if (state.status === 'working') return '작업 중';
  if (state.status === 'failed') return '실패';
  const tasks = runEvents.filter(event => event.agent_id === agentId && event.kind.startsWith('agent_task_'));
  const latestTask = tasks[tasks.length - 1];
  if (latestTask?.kind === 'agent_task_failed') return '실패';
  if (latestTask?.kind === 'agent_task_started') return '작업 중';
  if (state.status === 'standby') return state.completed_tasks ? '대기 · 완료 ' + state.completed_tasks + '건' : '대기';
  if (state.status) return String(state.status);
  if (latestTask?.kind === 'agent_task_completed') return '작업 완료';
  return '상태 기록 없음';
}

function appendReportMeta(container, label) {
  container.append(createText('span', 'report-meta-chip', label));
}

function renderReports(run) {
  const entries = buildReportEntries(run);
  const departments = run.organization?.departments || {};
  const departmentForAgent = {};
  for (const [key, department] of Object.entries(departments)) {
    for (const id of [department.leader, ...(department.members || [])].filter(Boolean)) departmentForAgent[id] = department.name || key;
  }
  for (const entry of entries) entry.department = entry.department || departmentForAgent[entry.agent_id] || '소속 정보 없음';

  if (!selectedReportKey && !selectedReportAgentId && entries.length) {
    selectedReportKey = reportEntryKey(entries[entries.length - 1]);
    selectedReportAgentId = entries[entries.length - 1].agent_id;
  }
  let selected = entries.find(entry => reportEntryKey(entry) === selectedReportKey) || null;
  if (!selected && selectedReportAgentId) {
    selected = entries.filter(entry => entry.agent_id === selectedReportAgentId).at(-1) || null;
    if (selected) selectedReportKey = reportEntryKey(selected);
  }

  const directory = $('report-directory');
  directory.replaceChildren();
  const renderMember = (agentId, departmentName, isLeader) => {
    const group = createText('section', 'report-department-group', '');
    if (isLeader) group.append(createText('h5', 'report-department-label', departmentName));
    const agentEntries = entries.filter(entry => entry.agent_id === agentId);
    const row = createText('div', 'report-member-row', '');
    const button = createText('button', 'report-member-button', '');
    button.type = 'button';
    button.setAttribute('aria-pressed', String(selectedReportAgentId === agentId));
    button.append(createText('span', '', agentNames[agentId] || agentId));
    button.append(createText('span', 'report-member-state', (agentEntries.length ? '보고 ' + agentEntries.length + '건' : '보고 없음') + ' · ' + agentStatusLabel(run, agentId)));
    button.addEventListener('click', () => {
      selectedReportAgentId = agentId;
      const latest = agentEntries[agentEntries.length - 1];
      selectedReportKey = latest ? reportEntryKey(latest) : '';
      renderReports(run);
    });
    row.append(button);
    const memberTasks = runEvents.filter(event => event.agent_id === agentId && event.kind.startsWith('agent_task_'));
    const latestMemberTask = memberTasks[memberTasks.length - 1];
    if (latestMemberTask) row.append(createText('p', 'report-detail-meta', '최근 업무 · ' + reportTaskLabel(latestMemberTask.task_id)));
    else row.append(createText('p', 'report-detail-meta', '업무 배정 이벤트 없음'));
    if (agentEntries.length > 1) {
      const choices = createText('div', 'report-entry-list', '');
      for (const entry of agentEntries) {
        const choice = createText('button', 'report-entry-button', reportPhaseLabel(entry.phase, entry.task_kind) +
          ' · r' + (entry.revision || '?') + (entry.round ? ' / ' + entry.round + '회차' : ''));
        choice.type = 'button';
        choice.setAttribute('aria-pressed', String(reportEntryKey(entry) === selectedReportKey));
        choice.addEventListener('click', () => {
          selectedReportAgentId = agentId;
          selectedReportKey = reportEntryKey(entry);
          renderReports(run);
        });
        choices.append(choice);
      }
      row.append(choices);
    }
    group.append(row);
    return group;
  };

  const managerId = run.organization?.human_manager || 'A';
  directory.append(renderMember(managerId, '사람 총괄', true));
  for (const [key, department] of Object.entries(departments)) {
    const group = createText('section', 'report-department-group', '');
    group.append(createText('h5', 'report-department-label', department.name || key));
    for (const id of [department.leader, ...(department.members || [])].filter(Boolean)) group.append(renderMember(id, department.name || key, false));
    directory.append(group);
  }

  const detailTitle = $('report-detail-title');
  const detailMeta = $('report-detail-meta');
  const detailBody = $('report-detail-body');
  const metaList = $('report-detail-meta-list');
  metaList.replaceChildren();
  if (selected) {
    detailTitle.textContent = agentNames[selected.agent_id] || selected.agent_id;
    const taskLabel = reportPhaseLabel(selected.phase, selected.task_kind);
    detailMeta.textContent = [selected.department, taskLabel, selected.revision && '수정 회차 ' + selected.revision,
      selected.round && '조사 ' + selected.round + '회차', selected.created_at ? formatUpdatedAt(selected.created_at) : '보고 시각 데이터 없음'].filter(Boolean).join(' · ');
    detailBody.textContent = selected.speech || '';
    appendReportMeta(metaList, selected.event?.origin === 'mock' || run.request?.mode === 'mock' ? 'Mock 실행' : '실제 실행');
    for (const evidenceId of selected.evidence_ids || []) appendReportMeta(metaList, '근거 ID · ' + evidenceId);
    for (const question of selected.questions || []) appendReportMeta(metaList, '질문 · ' + (question.text || question));
    if (!selected.speech) detailBody.textContent = '저장된 보고 내용이 없습니다.';
  } else {
    detailTitle.textContent = selectedReportAgentId ? (agentNames[selectedReportAgentId] || selectedReportAgentId) + ' · 보고 없음' : '구성원 보고 대기';
    detailMeta.textContent = selectedReportAgentId ? '서버에 저장된 해당 구성원의 보고 데이터가 없습니다.' : '';
    detailBody.textContent = selectedReportAgentId ? '보고가 등록되면 이 영역에서 원문과 실제 보고 시각을 확인할 수 있습니다.' : '실제 구성원 보고가 저장되면 여기에 표시됩니다.';
  }

  const compiled = $('compiled-report-list');
  compiled.replaceChildren();
  const compiledRecords = (run.department_reports || []).filter(record => Array.isArray(record.worker_reports));
  if (!compiledRecords.length) compiled.append(createText('p', 'report-empty', '저장된 부서 취합 기록이 없습니다.'));
  for (const record of compiledRecords) {
    const leader = agentNames[record.agent_id] || record.agent_id || '반장 정보 없음';
    const card = createText('article', 'compiled-report-card', '');
    card.append(createText('h4', 'report-subheading', (departmentForAgent[record.agent_id] || '부서') + ' · ' + leader + ' 취합 기록'));
    const workers = record.worker_reports || [];
    card.append(createText('p', 'report-detail-meta', '저장된 구성원 보고 ' + workers.length + '건 · 수정 회차 ' + (record.revision || '기록 없음') +
      (record.round ? ' · 조사 ' + record.round + '회차' : '')));
    card.append(createText('p', 'report-panel-intro', '백엔드 저장 구조에는 별도 반장 요약문 필드가 없습니다. worker_reports에 기록된 개별 응답을 취합 묶음으로 표시합니다.'));
    for (const worker of workers) {
      const item = createText('div', 'leader-review-card', '');
      item.append(createText('strong', '', (agentNames[worker.agent_id] || worker.agent_id) + ' · ' + reportPhaseLabel('', worker.task_kind)));
      item.append(createText('p', 'report-body', worker.speech || '저장된 원문 응답이 없습니다.'));
      const reportEvent = matchingReportEvent(worker.agent_id, 'research_report', record.revision, worker.speech);
      item.append(createText('p', 'report-detail-meta', reportEvent?.created_at ? formatUpdatedAt(reportEvent.created_at) : '보고 시각 데이터 없음'));
      card.append(item);
    }
    compiled.append(card);
  }

  const leaderReviews = $('leader-review-list');
  leaderReviews.replaceChildren();
  const reviews = (run.agent_reviews || []).filter(review => review.agent_id === 'B');
  if (!reviews.length) leaderReviews.append(createText('p', 'report-empty', '저장된 B 반장의 검토 산출물이 없습니다.'));
  for (const review of reviews) {
    const card = createText('article', 'leader-review-card', '');
    card.append(createText('h4', 'report-subheading', 'B · 계획 반장 검토 · ' + (review.phase || '단계 정보 없음')));
    const reviewEvent = matchingReportEvent(review.agent_id, review.phase, review.revision, review.speech);
    card.append(createText('p', 'report-detail-meta', ['수정 회차 ' + (review.revision || '기록 없음'), review.research_round && '조사 ' + review.research_round + '회차', reviewEvent?.created_at ? formatUpdatedAt(reviewEvent.created_at) : '검토 시각 데이터 없음'].filter(Boolean).join(' · ')));
    card.append(createText('p', 'report-body', review.speech || '저장된 검토 발언이 없습니다.'));
    for (const issue of review.issues || []) card.append(createText('p', 'report-body', '검토 이슈 · ' + (issue.detail || JSON.stringify(issue))));
    leaderReviews.append(card);
  }
  for (const meeting of run.meetings || []) {
    if (!String(meeting.phase || '').startsWith('intermediate')) continue;
    const card = createText('article', 'leader-review-card', '');
    card.append(createText('h4', 'report-subheading', '회의 transcript · ' + meeting.phase));
    card.append(createText('p', 'report-detail-meta', meeting.completed_at ? formatUpdatedAt(meeting.completed_at) : '회의 시각 데이터 없음'));
    for (const utterance of meeting.transcript || []) {
      if (!utterance.speech) continue;
      card.append(createText('p', 'report-body', (agentNames[utterance.agent_id] || utterance.agent_id || '구성원') + ' · ' + utterance.speech));
    }
    leaderReviews.append(card);
  }

  const flow = $('leader-flow');
  flow.replaceChildren();
  const relevantKinds = new Set(['task_started', 'task_completed', 'agent_task_started', 'agent_task_completed', 'agent_task_failed',
    'agent_message', 'meeting_completed', 'research_requested', 'guard_rollback', 'human_message', 'human_question', 'question_deferred']);
  const flowEvents = runEvents.filter(event => relevantKinds.has(event.kind) &&
    (event.kind !== 'agent_message' || ['research_report', 'writing_report', 'meeting_research_recommendations'].includes(event.phase)) &&
    (event.kind !== 'meeting_completed' || String(event.phase || '').startsWith('intermediate')));
  if (!flowEvents.length) flow.append(createText('p', 'report-empty', '관련 전달 및 검토 이벤트가 없습니다.'));
  for (const event of flowEvents) {
    const item = createText('article', 'leader-flow-item', '');
    const title = eventLabels[event.kind] || event.kind;
    item.append(createText('strong', '', title + (event.created_at ? ' · ' + formatUpdatedAt(event.created_at) : '')));
    let description = '';
    if (event.kind === 'task_started' || event.kind === 'task_completed') {
      const actor = event.actor ? (agentNames[event.actor] || event.actor) : (departments[event.department]?.name || event.department || '부서');
      const assignees = (event.assignees || []).map(id => agentNames[id] || id);
      description = [actor, assignees.length && '담당 · ' + assignees.join(', '), event.work].filter(Boolean).join(' · ');
    } else if (event.kind.startsWith('agent_task_')) {
      description = [agentNames[event.agent_id] || event.agent_id, reportTaskLabel(event.task_id), event.task_id].filter(Boolean).join(' · ');
    } else if (event.kind === 'agent_message') {
      description = [agentNames[event.agent_id] || event.agent_id, event.message?.speech].filter(Boolean).join(' · ');
    } else if (event.kind === 'meeting_completed') {
      description = '실제 회의 기록 · 참여 발화 ' + ((event.speakers || []).length || '정보 없음') + '명';
    } else if (event.kind === 'research_requested') {
      description = '추가 조사 대상 · ' + JSON.stringify(event.targets || {});
    } else if (event.kind === 'guard_rollback') description = event.feedback || '';
    else if (event.kind === 'human_message') description = [agentNames[event.recipient] || event.recipient, event.text].filter(Boolean).join(' · ');
    else if (event.kind === 'human_question' || event.kind === 'question_deferred') description = [event.from, '→', event.to, event.text].filter(Boolean).join(' ');
    item.append(createText('p', '', description));
    flow.append(item);
  }
}

function actualOrgStructure(run) {
  const org = run.organization || {};
  const departments = Object.entries(org.departments || {}).map(([key, department]) => ({
    key, name: department.name || key, leader: department.leader || '', members: department.members || []
  }));
  return {managerId: org.human_manager || '', departments};
}

function replayEvents() {
  return replayMode ? runEvents.slice(0, Math.max(0, replayIndex) + 1) : runEvents;
}

function eventAgentIds(event) {
  return [event.agent_id, event.actor, event.from, event.to, event.recipient, ...(event.assignees || []),
    event.task?.actor, ...(event.task?.assignees || [])].filter(Boolean);
}

function eventSpeech(event) {
  return event.message?.speech || event.text || event.feedback || event.work || event.detail || '';
}

function eventRoute(event) {
  if (event.kind === 'human_message' && (event.actor || event.from) && event.recipient) return {from: event.actor || event.from, to: event.recipient, text: event.text || ''};
  if (['human_question', 'question_deferred'].includes(event.kind) && event.from && event.to) return {from: event.from, to: event.to, text: event.text || ''};
  if (event.kind === 'agent_message' && event.agent_id && (event.recipient || event.to)) return {from: event.agent_id, to: event.recipient || event.to, text: event.message?.speech || ''};
  if (event.kind === 'task_started' && event.actor && event.assignees?.length) return {from: event.actor, to: event.assignees, text: event.work || ''};
  return null;
}

function displayAgentState(value) {
  return ({working: '작업 중', standby: '대기', failed: '실패', completed: '작업 완료'})[value] || value || '';
}

function statusFromEvents(id, events, run) {
  const related = events.filter(event => eventAgentIds(event).includes(id));
  const latest = related.at(-1);
  if (!latest) return replayMode ? '이전 활동 없음' : displayAgentState(run.agent_states?.[id]?.status) || '대기';
  if (latest.kind === 'execution_recovered') return '실행 복구·재개';
  if (latest.kind === 'agent_task_failed' || latest.kind === 'task_failed' || latest.kind === 'agent_turn_failed') return '실패';
  if (latest.kind === 'agent_task_started' || latest.kind === 'task_started' || latest.kind === 'agent_turn_started') return '작업 중';
  if (latest.kind === 'agent_task_completed' || latest.kind === 'task_completed' || latest.kind === 'agent_turn_completed') return '작업 완료';
  if (latest.kind === 'agent_message') return '보고 기록';
  return displayAgentState(run.agent_states?.[id]?.status) || '이벤트 기록';
}

function stageTitle(group, run, currentEvent) {
  if (group === 1) {
    if (replayMode && currentEvent && ['meeting_started', 'meeting_completed', 'meeting'].includes(currentEvent.kind) && (currentEvent.phase === 'planning' || currentEvent.stage === 'planning')) return '전체 회의 시작';
    return run.status === 'planning' ? '전체 회의 시작' : 'AI 리더 계획 수립';
  }
  if (group === 2) return !replayMode && run.status === 'verifying' ? '수집 결과 검증' : '수집 결과 취합·보고';
  if (group === 3) return '중간 회의·보완 결정';
  if (group === 4) {
    if (replayMode && currentEvent?.stage === 'final' && currentEvent.kind === 'human_decision') return '보고서 승인 완료';
    if (replayMode && currentEvent?.kind === 'approval_requested' && currentEvent.stage === 'final') return '최종 보고서 승인 대기';
    return run.status === 'awaiting_final_approval' ? '최종 보고서 승인 대기' : run.status === 'completed' ? '보고서 승인 완료' : '보고서 작성·검증';
  }
  return '실행 활동';
}

function appendActivityAgent(parent, id, department, isLeader, isHuman, events, run, currentEvent) {
  if (!id) return;
  const state = statusFromEvents(id, events, run);
  const latest = [...events].reverse().find(event => eventAgentIds(event).includes(id));
  const active = Boolean(currentEvent && eventAgentIds(currentEvent).includes(id));
  const verifying = id === 'E' && currentEvent && /guard|verif|review/i.test(currentEvent.kind || '');
  const statusClass = /실패|failed|error/i.test(state) ? ' is-failed' : /완료|통과|completed|done/i.test(state) ? ' is-completed' : /작업 중|진행|working|running/i.test(state) ? ' is-working' : '';
  const card = createText('article', 'activity-agent' + (isHuman ? ' is-human' : '') + statusClass + (verifying ? ' is-verifying' : '') + (active ? ' is-active' : '') + (selectedAgentId === id ? ' is-selected' : ''), '');
  card.dataset.agentId = id;
  card.setAttribute('role', 'button');
  card.setAttribute('tabindex', '0');
  card.setAttribute('aria-pressed', String(selectedAgentId === id));
  card.addEventListener('click', () => selectActivityAgent(id));
  card.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); selectActivityAgent(id); }
  });
  const head = createText('div', 'activity-agent-head', '');
  const glyphs = {A: '♙', B: '✦', C: '⌕', D: '▤', E: '✓', F: '✎'};
  const circle = createText('span', 'agent-node-circle', '');
  circle.dataset.agentId = id;
  circle.setAttribute('aria-hidden', 'true');
  circle.append(createText('span', 'agent-node-glyph', glyphs[id] || '•'));
  head.append(createText('strong', '', agentNames[id] || id));
  const status = createText('span', 'activity-agent-status', isHuman ? '사용자' : state);
  head.replaceChildren(circle, head.children[0], status);
  card.append(head, createText('p', 'activity-agent-role', (department ? department + ' · ' : '') + (agentRoles[id] || (isLeader ? '부서 반장' : '구성원 역할 정보 없음'))));
  const taskEvent = [...events].reverse().find(event => (event.agent_id === id || event.assignees?.includes(id)) && (event.work || event.task_id));
  if (taskEvent) card.append(createText('p', 'activity-agent-task', taskEvent.work || reportTaskLabel(taskEvent.task_id)));
  if (latest?.kind === 'agent_message' && latest.message?.speech) card.append(createText('p', 'activity-agent-quote', '“' + latest.message.speech + '”'));
  else if (latest && ['human_message', 'human_question', 'question_deferred'].includes(latest.kind) && latest.text) card.append(createText('p', 'activity-agent-quote', '전달 · ' + latest.text));
  parent.append(card);
}

function renderGuardSummary(run, events) {
  const container = $('activity-guard-summary');
  container.setAttribute('role', 'button');
  container.setAttribute('tabindex', '0');
  container.setAttribute('aria-label', 'Hybrid Agent Guard 상세 검증 열기');
  container.setAttribute('title', '상세 검증 보기');
  container.replaceChildren();
  const records = guardRecordsForView(run, events);
  const latest = records.at(-1);
  container.append(createText('span', 'guard-node-circle', '◇'));
  container.append(createText('strong', '', 'Hybrid Agent Guard'));
  const pythonPassed = latest?.python?.passed;
  const llmPassed = latest?.llm?.passed;
  container.append(createText('span', pythonPassed === true ? 'is-passed' : pythonPassed === false ? 'is-error' : '', 'Python 검증 · ' + (latest?.python ? (pythonPassed ? '통과' : '오류 발견') : '대기')));
  container.append(createText('span', llmPassed === true ? 'is-passed' : llmPassed === false ? 'is-error' : '', 'E 독립 LLM · ' + (latest?.llm?.executed ? (llmPassed ? '통과' : '오류 발견') : latest ? '미실행' : '대기')));
}

function renderVerificationPoints(run, events, currentGroup) {
  const list = $('verification-points-list');
  list.replaceChildren();
  const records = guardRecordsForView(run, events);
  const points = [
    {stage: 'plan', title: '① 계획·명령'},
    {stage: 'collection', title: '② 수집·보고'},
    {stage: 'report', title: '③ 최종 산출물'}
  ];
  for (const point of points) {
    const status = guardPointStatus(records, point.stage, currentGroup);
    const row = createText('div', 'verification-point', '');
    row.append(createText('strong', '', point.title));
    row.append(createText('span', status === '통과' ? 'is-passed' : status === '오류 발견' ? 'is-error' : status === '진행' ? 'is-active' : '', status));
    list.append(row);
  }
}

const runStageGroups = [
  {name: '전체 회의', title: '전체 회의'},
  {name: '부서별 실행', title: '부서별 실행'},
  {name: '중간 회의', title: '중간 회의'},
  {name: '결과 생성 및 승인', title: '결과 생성 및 승인'}
];

function stageGroupFromEvent(event) {
  if (!event) return 0;
  const stage = String(event.stage || '').toLowerCase();
  const phase = String(event.phase || '').toLowerCase();
  const task = String(event.task_id || event.work || '').toLowerCase();
  if (stage === 'plan' || stage === 'planning' || ['planning', 'build_plan', 'select_scope'].includes(phase) || /planning|build_plan/.test(task)) return 1;
  if (stage === 'collection' || stage === 'research' || phase === 'collection' || /numeric_research|document_research|research_report|researching/.test(phase + ' ' + task)) return 2;
  if (phase.startsWith('intermediate') || stage === 'intermediate' || ['guard_rollback', 'research_requested'].includes(event.kind)) return 3;
  if (stage === 'report' || ['writing', 'writing_report', 'write_report', 'verify_report'].includes(phase) || /write_report|verify_report/.test(task) || event.kind === 'verification_result' || event.stage === 'final') return 4;
  if (event.kind === 'meeting_started' || event.kind === 'meeting_completed' || event.kind === 'meeting') {
    if (phase === 'planning' || stage === 'planning') return 1;
    if (phase.startsWith('intermediate') || stage.startsWith('intermediate')) return 3;
  }
  if (event.kind === 'approval_requested') return event.stage === 'plan' ? 1 : event.stage === 'final' ? 4 : 0;
  if (event.kind === 'human_decision') return event.stage === 'plan' ? 1 : event.stage === 'final' ? 4 : 0;
  if (event.kind === 'guard_checked') return event.stage === 'plan' ? 1 : event.stage === 'collection' ? 2 : event.stage === 'report' ? 4 : 0;
  const department = String(event.department || '').toLowerCase();
  if (department === 'planning') return 1;
  if (department === 'research') return 2;
  if (department === 'verification') return 3;
  if (department === 'writing') return 4;
  return 0;
}

function stageGroupFromStatus(status) {
  return ({planning: 1, awaiting_plan_approval: 1, ready: 2, researching: 2, verifying: 2,
    needs_revision: 3, writing: 4, awaiting_final_approval: 4, completed: 4})[status] || 0;
}

function runStageGroup(run, events) {
  if (replayMode) {
    for (const event of [...events].reverse()) {
      const group = stageGroupFromEvent(event);
      if (group) return group;
    }
    return 0;
  }
  const statusGroup = stageGroupFromStatus(run.status);
  if (statusGroup) return statusGroup;
  for (const event of [...events].reverse()) {
    const group = stageGroupFromEvent(event);
    if (group) return group;
  }
  return 0;
}

function guardRecordsForView(run, events) {
  if (replayMode) return events.filter(event => event.kind === 'guard_checked');
  return run.guard_history?.length ? run.guard_history : events.filter(event => event.kind === 'guard_checked');
}

function guardPointStatus(records, stage, currentGroup) {
  const check = [...records].reverse().find(record => record.stage === stage);
  if (check) return check.passed === true ? '통과' : check.passed === false ? '오류 발견' : '진행';
  const targetGroup = stage === 'plan' ? 1 : stage === 'collection' ? 2 : 4;
  return currentGroup === targetGroup ? '진행' : '대기';
}

function eventCategory(event) {
  const kind = String(event.kind || '').toLowerCase();
  if (/approval|human_decision/.test(kind)) return 'approval';
  if (/guard|verif|review|rollback|exhausted/.test(kind)) return 'verification';
  if (/agent_message|human_message|report|meeting_completed/.test(kind)) return 'report';
  if (/task|research_requested|assignment/.test(kind)) return 'task';
  return 'other';
}

function eventTime(event) {
  if (!event.created_at) return '시간 정보 없음';
  const date = new Date(event.created_at);
  return Number.isNaN(date.getTime()) ? '시간 정보 없음' : date.toLocaleTimeString('ko-KR', {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

function setReplayEvent(index) {
  if (!runEvents.length) return;
  if (replayTimer) clearTimeout(replayTimer);
  replayTimer = null;
  replayMode = true;
  replayPlaying = false;
  replayIndex = Math.max(0, Math.min(index, runEvents.length - 1));
  selectedAgentId = eventAgentIds(runEvents[replayIndex])[0] || '';
  lastTransferSeq = null;
  renderActivity(currentRun);
}

function selectActivityAgent(id) {
  selectedAgentId = id || '';
  if (currentRun) renderActivity(currentRun);
}

function agentDepartment(run, id) {
  const structure = actualOrgStructure(run);
  if (structure.managerId === id) return '조직 최상위 · 사람 총괄';
  for (const department of structure.departments) {
    if (department.leader === id) return department.name + ' · 부서장';
    if (department.members.includes(id)) return department.name + ' · 구성원';
  }
  return '소속 정보 없음';
}

function isInstructionForAgent(event, id) {
  if (event.kind === 'task_started' && (event.assignees || []).includes(id)) return true;
  if (event.kind === 'agent_task_started' && event.agent_id === id) return true;
  if (['human_message', 'human_question', 'question_deferred'].includes(event.kind) && (event.recipient === id || event.to === id)) return true;
  const route = eventRoute(event);
  const recipients = route ? Array.isArray(route.to) ? route.to : [route.to] : [];
  return recipients.includes(id) && (route?.from || '') !== id;
}

function verificationAgentMatches(record, id) {
  const candidates = [record.agent_id, record.reviewer, record.reviewer_id, record.target_agent,
    record.llm?.agent_id, record.llm?.reviewer, record.python?.agent_id];
  return candidates.includes(id);
}

function reportRecordsForAgent(run, id) {
  if (replayMode) return [];
  const records = [];
  for (const report of run.department_reports || []) {
    if (report.agent_id === id) records.push(report);
    const workerReports = Array.isArray(report.worker_reports) ? report.worker_reports : Object.values(report.worker_reports || {});
    for (const worker of workerReports) if (worker?.agent_id === id) records.push(worker);
  }
  return records;
}

function reportRecordText(record) {
  return record.speech || record.message?.speech || record.report?.speech || record.report || record.content || JSON.stringify(record);
}

function renderAgentDetails(run, events) {
  const panel = $('agent-detail-panel');
  panel.hidden = !selectedAgentId;
  if (!selectedAgentId) return;
  const id = selectedAgentId;
  const recentEvents = events.filter(event => eventAgentIds(event).includes(id));
  const state = statusFromEvents(id, events, run);
  const stateData = replayMode ? {} : run.agent_states?.[id] || {};
  const taskEvent = [...recentEvents].reverse().find(event =>
    (event.kind === 'task_started' && (event.assignees || []).includes(id)) ||
    (event.kind === 'agent_task_started' && event.agent_id === id));
  const instructionEvent = [...events].reverse().find(event => isInstructionForAgent(event, id));
  const reportEvent = [...recentEvents].reverse().find(event => event.kind === 'agent_message' && event.agent_id === id && event.message?.speech);
  const storedReports = reportRecordsForAgent(run, id);
  const task = taskEvent?.work || (taskEvent?.task_id ? reportTaskLabel(taskEvent.task_id) : '') ||
    stateData.current_task?.work || stateData.task || (stateData.task_id ? reportTaskLabel(stateData.task_id) : '');
  const role = agentRoles[id] || (id === 'A' ? '사람 승인 및 총괄' : '역할 기록 없음');
  $('agent-detail-title').textContent = agentNames[id] || id;
  $('agent-detail-role').textContent = role;
  $('agent-detail-status').textContent = state || '기록 없음';
  $('agent-detail-id').textContent = 'ID · ' + id;
  $('agent-detail-department').textContent = agentDepartment(run, id);
  $('agent-detail-task').textContent = task || '기록 없음';
  $('agent-detail-instruction').textContent = instructionEvent ? eventSpeech(instructionEvent) || eventDescription(instructionEvent) || '기록 없음' : '기록 없음';
  $('agent-detail-report').textContent = reportEvent ? eventSpeech(reportEvent) : storedReports.length ? storedReports.slice(-3).reverse().map(reportRecordText).join('\n\n') : '기록 없음';

  const verification = $('agent-detail-verification');
  verification.replaceChildren();
  const verificationEvents = recentEvents.filter(event => eventCategory(event) === 'verification');
  const verificationRecords = replayMode ? [] : [
    ...(run.guard_history || []).filter(record => verificationAgentMatches(record, id)).map(record => ({record, source: '검증 상태'})),
    ...(run.agent_reviews || []).filter(record => verificationAgentMatches(record, id)).map(record => ({record, source: '독립 검토'})),
  ];
  for (const event of verificationEvents.slice(-4).reverse()) {
    const passed = event.passed ?? event.python?.passed ?? event.llm?.passed;
    const stateLabel = passed === true ? '통과' : passed === false ? '이슈' : '기록';
    const row = createText('p', 'agent-verification-record' + (passed === true ? ' is-passed' : passed === false ? ' is-error' : ''),
      [eventLabels[event.kind] || event.kind, event.stage, stateLabel, eventSpeech(event)].filter(Boolean).join(' · '));
    verification.append(row);
  }
  for (const {record, source} of verificationRecords.slice(-4).reverse()) {
    const passed = record.passed ?? record.llm?.passed ?? record.python?.passed;
    const row = createText('p', 'agent-verification-record' + (passed === true ? ' is-passed' : passed === false ? ' is-error' : ''),
      [source, record.stage || record.phase, passed === true ? '통과' : passed === false ? '이슈' : '', record.feedback || record.review || record.speech || record.llm?.review].filter(Boolean).join(' · '));
    verification.append(row);
  }
  if (!verification.children.length) verification.append(createText('p', 'agent-verification-record', '기록 없음'));

  const recent = $('agent-recent-activity');
  recent.replaceChildren();
  for (const event of recentEvents.slice(-5).reverse()) {
    const row = createText('div', 'agent-recent-item', '');
    row.append(createText('time', '', eventTime(event)));
    row.append(createText('span', '', [(event.seq ? '#' + event.seq : ''), eventLabels[event.kind] || event.kind, eventSpeech(event)].filter(Boolean).join(' · ') || '기록 없음'));
    recent.append(row);
  }
  if (!recentEvents.length) recent.append(createText('p', 'agent-verification-record', '기록 없음'));
}

function renderAgentRoute(canvas, currentEvent) {
  const route = currentEvent && eventRoute(currentEvent);
  if (!route || typeof canvas.getBoundingClientRect !== 'function' || typeof canvas.querySelectorAll !== 'function' || typeof document.createElementNS !== 'function') return;
  const bounds = canvas.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'agent-route-overlay');
  svg.setAttribute('viewBox', '0 0 ' + bounds.width + ' ' + bounds.height);
  svg.setAttribute('aria-hidden', 'true');
  const nodes = [...canvas.querySelectorAll('.activity-agent')];
  const toIds = Array.isArray(route.to) ? route.to : [route.to];
  for (const toId of toIds) {
    if (!route.from || !toId || route.from === toId) continue;
    const fromCard = nodes.find(node => node.dataset.agentId === route.from);
    const toCard = nodes.find(node => node.dataset.agentId === toId);
    const fromCircle = fromCard?.querySelector('.agent-node-circle');
    const toCircle = toCard?.querySelector('.agent-node-circle');
    if (!fromCircle || !toCircle) continue;
    const fromBounds = fromCircle.getBoundingClientRect();
    const toBounds = toCircle.getBoundingClientRect();
    const ax = fromBounds.left + fromBounds.width / 2 - bounds.left;
    const ay = fromBounds.top + fromBounds.height / 2 - bounds.top;
    const bx = toBounds.left + toBounds.width / 2 - bounds.left;
    const by = toBounds.top + toBounds.height / 2 - bounds.top;
    const distance = Math.hypot(bx - ax, by - ay) || 1;
    const radius = Math.min(fromBounds.width, toBounds.width) * .38;
    const unitX = (bx - ax) / distance;
    const unitY = (by - ay) / distance;
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    line.setAttribute('class', 'agent-route-line');
    line.setAttribute('x1', String(ax + unitX * radius));
    line.setAttribute('y1', String(ay + unitY * radius));
    line.setAttribute('x2', String(bx - unitX * radius));
    line.setAttribute('y2', String(by - unitY * radius));
    svg.append(line);
    const point = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    point.setAttribute('class', 'agent-route-point');
    point.setAttribute('cx', String(bx - unitX * radius));
    point.setAttribute('cy', String(by - unitY * radius));
    point.setAttribute('r', '3');
    svg.append(point);
  }
  if (svg.children.length) canvas.append(svg);
}

function renderActivity(run) {
  const events = replayEvents();
  const canvas = $('agent-canvas');
  canvas.replaceChildren();
  const currentEvent = replayMode ? events.at(-1) : runEvents.at(-1);
  const currentRoute = currentEvent && eventRoute(currentEvent);
  const structure = actualOrgStructure(run);
  if (!structure.managerId && !structure.departments.length) canvas.append(createText('p', 'event-empty', '서버 응답에 조직 데이터가 없습니다.'));
  else {
    const manager = createText('div', 'org-manager-wrap', '');
    if (structure.managerId) appendActivityAgent(manager, structure.managerId, '사람 총괄', true, true, events, run, currentEvent);
    canvas.append(manager);
    const departmentGrid = createText('div', 'org-department-grid', '');
    departmentGrid.setAttribute('style', '--department-count:' + Math.max(1, structure.departments.length));
    if (!structure.departments.length) departmentGrid.append(createText('p', 'event-empty', '서버에 등록된 부서가 없습니다.'));
    for (const department of structure.departments) {
      const group = createText('section', 'org-department', '');
      group.dataset.departmentKey = department.key;
      group.dataset.leaderId = department.leader;
      if (currentRoute && department.leader && (
        currentRoute.from === structure.managerId && (Array.isArray(currentRoute.to) ? currentRoute.to : [currentRoute.to]).includes(department.leader) ||
        currentRoute.to === structure.managerId && currentRoute.from === department.leader
      )) group.classList.add('is-transfer');
      group.append(createText('h4', '', department.name));
      const people = createText('div', 'org-department-people', '');
      if (department.leader) appendActivityAgent(people, department.leader, department.name, true, false, events, run, currentEvent);
      if (department.leader && department.members.length) {
        const members = createText('div', 'org-member-list', '');
        if (currentRoute && department.members.some(id =>
          currentRoute.from === department.leader && (Array.isArray(currentRoute.to) ? currentRoute.to : [currentRoute.to]).includes(id) ||
          (Array.isArray(currentRoute.to) ? currentRoute.to : [currentRoute.to]).includes(department.leader) && currentRoute.from === id
        )) members.classList.add('is-transfer');
        for (const id of department.members) appendActivityAgent(members, id, department.name, false, false, events, run, currentEvent);
        people.append(members);
      } else {
        for (const id of department.members) appendActivityAgent(people, id, department.name, false, false, events, run, currentEvent);
      }
      if (!department.leader && !department.members.length) people.append(createText('p', 'event-empty', '조직 구성원 정보가 없습니다.'));
      group.append(people);
      departmentGrid.append(group);
    }
    canvas.append(departmentGrid);
  }
  renderAgentRoute(canvas, currentEvent);
  renderAgentDetails(run, events);

  const transfer = $('activity-transfer');
  const route = currentRoute;
  transfer.replaceChildren();
  transfer.hidden = !route;
  if (route) {
    transfer.className = 'activity-transfer';
    if (currentEvent.seq !== undefined && lastTransferSeq !== currentEvent.seq) {
      transfer.classList.add('is-animated');
      lastTransferSeq = currentEvent.seq;
    }
    const receiver = Array.isArray(route.to) ? route.to.map(id => agentNames[id] || id).join(', ') : agentNames[route.to] || route.to;
    transfer.append(createText('span', 'transfer-route', (agentNames[route.from] || route.from) + ' → ' + receiver));
    transfer.append(createText('span', 'transfer-line', ''));
    transfer.append(createText('span', 'transfer-copy', route.text || '저장된 업무 전달 이벤트'));
  }

  const feed = $('activity-feed');
  feed.replaceChildren();
  const currentGroup = runStageGroup(run, events);
  const stageEntries = events.filter(event => stageGroupFromEvent(event) === currentGroup).slice(-4);
  if (!currentGroup || !stageEntries.length) feed.append(createText('p', 'event-empty', currentGroup ? '현재 단계에 연결된 실제 발언과 이벤트가 없습니다.' : '기록에서 현재 단계에 해당하는 이벤트를 확인할 수 없습니다.'));
  for (const event of stageEntries) {
    const actor = event.agent_id || event.actor || event.from || '';
    const item = createText('div', 'stage-detail-item', '');
    item.append(createText('strong', '', [actor && (agentNames[actor] || actor), eventLabels[event.kind] || event.kind].filter(Boolean).join(' · ')));
    item.append(createText('p', '', eventSpeech(event) || eventDescription(event) || '이 이벤트에는 별도 메시지 payload가 없습니다.'));
    feed.append(item);
  }

  const history = $('activity-history');
  history.replaceChildren();
  const shownHistory = events.map((event, index) => ({event, index})).filter(({event}) =>
    (activityFilter === 'all' || eventCategory(event) === activityFilter) && (!selectedAgentId || eventAgentIds(event).includes(selectedAgentId)));
  $('activity-log-scope').textContent = selectedAgentId ? (agentNames[selectedAgentId] || selectedAgentId) + ' 관련' : '전체 에이전트';
  $('activity-log-scope').className = selectedAgentId ? 'activity-log-scope-agent' : '';
  if (!shownHistory.length) history.append(createText('p', 'event-empty', events.length ? '선택한 에이전트 및 유형의 이벤트가 없습니다.' : '저장된 실행 이벤트가 없습니다.'));
  for (const {event, index} of shownHistory) {
    const category = eventCategory(event);
    const isGuard = category === 'verification' && /guard/.test(String(event.kind || '').toLowerCase());
    const isCurrent = replayMode ? index === replayIndex : index === runEvents.length - 1;
    const item = createText('article', 'activity-history-item' + (isCurrent ? ' is-current' : '') + (isGuard ? ' is-guard' : '') + (category === 'approval' ? ' is-approval' : ''), '');
    item.setAttribute('role', 'button');
    item.setAttribute('tabindex', '0');
    item.setAttribute('aria-label', '이벤트 위치로 이동 · ' + (eventLabels[event.kind] || event.kind));
    item.addEventListener('click', () => setReplayEvent(index));
    item.addEventListener('keydown', keyEvent => {
      if (keyEvent.key === 'Enter' || keyEvent.key === ' ') { keyEvent.preventDefault(); setReplayEvent(index); }
    });
    const ordinal = event.seq || index + 1;
    item.append(createText('time', 'activity-history-time', eventTime(event)));
    item.append(createText('strong', '', '#' + String(ordinal).padStart(2, '0') + ' · ' + (eventLabels[event.kind] || event.kind || '실행 이벤트')));
    const routeValue = eventRoute(event);
    let routeLabel = '';
    if (routeValue) {
      const to = Array.isArray(routeValue.to) ? routeValue.to.map(id => agentNames[id] || id).join(', ') : agentNames[routeValue.to] || routeValue.to;
      routeLabel = (agentNames[routeValue.from] || routeValue.from) + ' → ' + to;
    } else {
      const actor = event.agent_id || event.actor || event.from;
      routeLabel = actor ? agentNames[actor] || actor : '';
      if (event.to || event.recipient) {
        const recipient = event.to || event.recipient;
        routeLabel = [routeLabel, '→', agentNames[recipient] || recipient].filter(Boolean).join(' ');
      }
    }
    const content = [routeLabel, eventSpeech(event) || eventDescription(event)].filter(Boolean).join(' · ');
    item.append(createText('p', '', content || '이벤트 payload에 표시 문구가 없습니다.'));
    history.append(item);
  }
  document.querySelectorAll('[data-event-filter]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.eventFilter === activityFilter)));

  const timeline = $('event-timeline');
  timeline.replaceChildren();
  runEvents.forEach((event, index) => {
    const category = eventCategory(event);
    const guard = category === 'verification' && /guard/.test(String(event.kind || '').toLowerCase());
    const current = replayMode ? index === replayIndex : index === runEvents.length - 1;
    const marker = createText('button', 'timeline-event' + (current ? ' is-current' : '') + (guard ? ' is-guard' : '') + (category === 'approval' ? ' is-approval' : ''), '');
    marker.type = 'button';
    const markerLabel = '#' + (event.seq || index + 1) + ' ' + (eventLabels[event.kind] || event.kind) + ' · ' + eventTime(event);
    marker.setAttribute('aria-label', markerLabel);
    marker.setAttribute('aria-current', current ? 'step' : 'false');
    marker.title = markerLabel;
    marker.addEventListener('click', () => setReplayEvent(index));
    timeline.append(marker);
  });

  const currentEventTitle = $('current-event-title');
  const currentEventBody = $('current-event-body');
  if (currentEvent) {
    const actor = currentEvent.agent_id || currentEvent.actor || currentEvent.from || '';
    const ordinal = currentEvent.seq || events.length;
    currentEventTitle.textContent = '#' + String(ordinal).padStart(2, '0') + ' · ' + [actor && (agentNames[actor] || actor), eventLabels[currentEvent.kind] || currentEvent.kind].filter(Boolean).join(' · ');
    currentEventBody.textContent = eventSpeech(currentEvent) || eventDescription(currentEvent) || '이 이벤트에는 별도 메시지 payload가 없습니다.';
    $('activity-event-origin').textContent = [currentEvent.origin === 'mock' || run.request?.mode === 'mock' ? 'Mock 기록' : '저장 기록', formatUpdatedAt(currentEvent.created_at)].filter(Boolean).join(' · ');
  } else {
    currentEventTitle.textContent = '저장된 이벤트 대기';
    currentEventBody.textContent = '저장된 이벤트가 없습니다.';
    $('activity-event-origin').textContent = '';
  }

  const stageNames = runStageGroups.map(item => item.name);
  $('activity-stages').replaceChildren(...stageNames.map((name, index) => {
    const stageIndex = currentGroup - 1;
    return createText('div', 'stage-step' + (index === stageIndex ? ' is-current' : stageIndex > index ? ' is-past' : ''), name);
  }));
  $('current-stage-title').textContent = stageTitle(currentGroup, run, currentEvent);
  $('activity-mode').textContent = replayMode ? '기록 재생 · 실제 실행 아님' : run.request?.mode === 'mock' ? 'Mock 실행' : run.status === 'awaiting_final_approval' ? '저장된 실행 기록' : terminalStatuses.has(run.status) ? '저장된 실행 기록' : '실시간 실행';
  $('activity-caption').textContent = replayMode ? '저장된 이벤트를 순서대로 재생하고 있습니다. 실제 실행은 다시 호출되지 않습니다.' : '활성화와 메시지는 서버에 저장된 이벤트를 기준으로 표시합니다.';
  renderGuardSummary(run, events);
  renderGuardDetails(run, events);
  renderErrorRecovery(run, events);
  renderVerificationPoints(run, events, currentGroup);
  const activeNames = currentEvent ? [...new Set(eventAgentIds(currentEvent))].map(id => agentNames[id] || id) : [];
  const footer = $('activity-footer');
  footer.replaceChildren(
    createText('span', '', '실행 상태 · ' + (runStatusLabels[run.status] || run.status || '상태 정보 없음')),
    createText('span', '', '현재 이벤트 참여자 · ' + (activeNames.length ? activeNames.join(', ') : '기록 없음')),
    createText('span', '', '최근 이벤트 · ' + (currentEvent ? (eventLabels[currentEvent.kind] || currentEvent.kind) : '없음')),
    createText('span', '', '단계 · ' + (currentGroup ? runStageGroups[currentGroup - 1].name : '기록 없음'))
  );

  const canReplay = runEvents.length > 0;
  $('playback-panel').hidden = !canReplay;
  if (canReplay) {
    $('playback-mode-label').textContent = replayMode ? '기록 재생 · 실제 실행 아님' : terminalStatuses.has(run.status) || run.status === 'awaiting_final_approval' ? '저장된 기록 · 최신 상태' : '실시간 실행 · 저장 이벤트';
    $('playback-position').textContent = (replayMode ? Math.max(0, replayIndex + 1) : runEvents.length) + ' / ' + runEvents.length;
    $('playback-toggle').textContent = replayPlaying ? '일시정지' : '재생';
    $('playback-prev').disabled = replayMode && replayIndex <= 0;
    $('playback-next').disabled = replayMode && replayIndex >= runEvents.length - 1;
  }
  const awaitingFinal = run.status === 'awaiting_final_approval';
  $('review-final-button').hidden = !awaitingFinal;
  $('view-final-report').hidden = run.status !== 'completed';
}

function detailRecord(title, meta, body, payload) {
  const card = createText('article', 'detail-record', '');
  card.append(createText('strong', '', title));
  if (meta) card.append(createText('p', '', meta));
  if (body) card.append(createText('p', '', body));
  if (payload !== undefined) card.append(createText('pre', 'event-payload', JSON.stringify(payload, null, 2)));
  return card;
}

function guardChecksForView(run, events) {
  if (replayMode) return events.filter(event => event.kind === 'guard_checked');
  return run.guard_history?.length ? run.guard_history : events.filter(event => event.kind === 'guard_checked');
}

function guardStatusLabel(passed, exists = true) {
  if (!exists) return '기록 없음';
  if (passed === true) return '통과';
  if (passed === false) return '실패';
  return '판정 미기록';
}

function guardIssues(result) {
  const issues = [...(Array.isArray(result?.issues) ? result.issues : []),
    ...(Array.isArray(result?.review?.issues) ? result.review.issues : [])];
  return issues.filter((issue, index) => issues.findIndex(candidate => guardIssueSignature(candidate) === guardIssueSignature(issue)) === index);
}

function guardResultLabel(result, exists = true) {
  if (!exists || !result) return '기록 없음';
  if (result.passed === false) return '실패';
  if (result.passed === true && guardIssues(result).some(issue => issue.severity === 'blocking')) return '통과 · 차단 이슈 기록';
  if (result.passed === true && guardIssues(result).some(issue => issue.severity === 'warning')) return '통과 · 잔여 경고 있음';
  return guardStatusLabel(result.passed);
}

function guardLlmStatus(llm) {
  if (!llm) return '기록 없음';
  if (llm.enabled === false) return '비활성화';
  if (llm.executed !== true) return '미실행';
  return guardResultLabel(llm);
}

function guardStageLabel(stage) {
  return ({plan: '계획', collection: '자료 수집', report: '보고서'})[stage] || stage || '단계 기록 없음';
}

function guardIssueRows(check) {
  return [
    ...(check.python?.issues || []).map(issue => ({issue, source: 'Python', check})),
    ...guardIssues(check.llm).map(issue => ({issue, source: 'E 독립 LLM', check})),
  ];
}

function guardIssueSignature(issue) {
  return [issue.code, issue.severity, issue.category, issue.target_key, issue.location, issue.detail].join('|');
}

function appendGuardDisclosure(parent, title, value) {
  if (value === undefined || value === null || value === '') return;
  const disclosure = document.createElement('details');
  disclosure.className = 'guard-disclosure';
  disclosure.append(createText('summary', '', title));
  disclosure.append(createText('pre', 'guard-raw-payload', typeof value === 'string' ? value : JSON.stringify(value, null, 2)));
  parent.append(disclosure);
}

function appendGuardIssue(parent, issue, source, check) {
  const severity = issue.severity || '';
  const card = createText('article', 'guard-issue-card' + (severity === 'blocking' ? ' is-failed' : severity === 'warning' ? ' is-warning' : ''), '');
  card.append(createText('strong', '', [issue.id || issue.code || '검증 이슈', source, guardStageLabel(check?.stage)].filter(Boolean).join(' · ')));
  const relatedAgents = [...new Set([...(issue.agent_ids || []), issue.agent_id].filter(Boolean))].map(id => agentNames[id] || id);
  const meta = [severity === 'blocking' ? '차단' : severity === 'warning' ? '경고' : severity, issue.category, issue.subject, issue.target_key, relatedAgents.length && '관련 에이전트 ' + relatedAgents.join(', '),
    issue.location, issue.subtopic_ids?.length && '주제 ' + issue.subtopic_ids.join(', ')].filter(Boolean).join(' · ');
  if (meta) card.append(createText('p', 'guard-issue-meta', meta));
  card.append(createText('p', 'guard-issue-detail', issue.detail || '상세 설명이 저장되지 않았습니다.'));
  const evidence = [issue.evidence_ids, issue.related_evidence_ids].flatMap(value => Array.isArray(value) ? value : []).filter(Boolean);
  if (evidence.length) card.append(createText('p', 'guard-issue-meta', '근거 ID · ' + [...new Set(evidence)].join(', ')));
  appendGuardDisclosure(card, '저장된 이슈 데이터 보기', issue);
  parent.append(card);
}

function guardComparison(check) {
  const python = check.python;
  const llm = check.llm;
  const available = typeof python?.passed === 'boolean' && llm?.executed === true && typeof llm.passed === 'boolean';
  const pythonRows = Array.isArray(python?.issues) ? python.issues : null;
  const llmRows = Array.isArray(llm?.issues) || Array.isArray(llm?.review?.issues) ? guardIssues(llm) : null;
  const pythonIssues = (pythonRows || []).map(issue => [issue.severity, issue.code, issue.detail].filter(Boolean).join(': '));
  const llmIssues = (llmRows || []).map(issue => [issue.severity, issue.code, issue.detail].filter(Boolean).join(': '));
  return {
    available,
    verdict: available ? python.passed === llm.passed ? (guardIssues(python).length || guardIssues(llm).length ? '판정 상태 일치 · 이슈 확인 필요' : '상태 일치') : '상태 불일치' : '비교 불가 · 결과 부족',
    pythonState: python ? guardResultLabel(python) : '기록 없음',
    llmState: guardLlmStatus(llm),
    pythonIssues: pythonRows ? pythonIssues.join('\n') || '저장된 Python 이슈 없음' : 'Python 이슈 정보 없음',
    llmIssues: llmRows ? llmIssues.join('\n') || '저장된 E 이슈 없음' : 'E 이슈 정보 없음',
    opinion: llm?.review?.speech || llm?.review?.review || llm?.review?.summary || '검토 의견이 저장되지 않았습니다.',
    target: [guardStageLabel(check.stage), check.artifact ? Object.keys(check.artifact).join(', ') : ''].filter(Boolean).join(' · '),
  };
}

function appendGuardComparison(parent, check) {
  const comparison = guardComparison(check);
  const section = createText('section', 'guard-comparison', '');
  section.append(createText('h5', '', 'Python · E 결과 비교'));
  section.append(createText('p', 'guard-comparison-verdict' + (comparison.available ? comparison.verdict === '상태 일치' ? ' is-passed' : ' is-warning' : ''), comparison.verdict));
  const table = document.createElement('table');
  table.className = 'guard-comparison-table';
  const head = document.createElement('thead');
  const header = document.createElement('tr');
  for (const label of ['비교 항목', 'Python', 'E 독립 LLM']) header.append(createText('th', '', label));
  head.append(header);
  const body = document.createElement('tbody');
  for (const values of [
    ['검증 상태', comparison.pythonState, comparison.llmState],
    ['검증 대상', comparison.target || '기록 없음', comparison.target || '기록 없음'],
    ['발견한 문제', comparison.pythonIssues, comparison.llmIssues],
    ['검토 의견', 'Python 규칙 판정', comparison.opinion],
  ]) {
    const row = document.createElement('tr');
    row.append(createText('th', '', values[0]));
    row.append(createText('td', '', values[1]));
    row.append(createText('td', '', values[2]));
    body.append(row);
  }
  table.append(head, body);
  section.append(table);
  parent.append(section);
}

function appendGuardCheck(parent, check, index) {
  const card = createText('article', 'guard-check-card', '');
  const title = createText('div', 'guard-check-heading', '');
  const headingCopy = createText('div', '', '');
  const attempt = check.attempt || index + 1;
  const metadata = [check.checked_at || check.created_at ? formatUpdatedAt(check.checked_at || check.created_at) : '검증 시각 기록 없음',
    check.revision && '수정 회차 ' + check.revision, check.round !== undefined && '조사 라운드 ' + check.round,
    check.mode && (check.mode === 'mock' ? 'Mock' : 'Live')].filter(Boolean).join(' · ');
  headingCopy.append(createText('h4', '', '검증 회차 ' + attempt + ' · ' + guardStageLabel(check.stage)), createText('p', '', metadata));
  const checkIssues = [...(check.python?.issues || []), ...guardIssues(check.llm)];
  const checkLabel = guardResultLabel({passed: check.passed, issues: checkIssues}, check.passed !== undefined);
  title.append(headingCopy, createText('span', 'guard-state-chip' + (check.passed === true ? checkIssues.some(issue => issue.severity === 'warning') ? ' is-warning' : ' is-passed' : check.passed === false ? ' is-failed' : ''), checkLabel));
  card.append(title);

  const columns = createText('div', 'guard-check-columns', '');
  const pythonPanel = createText('section', 'guard-result-panel guard-python', '');
  const python = check.python;
  pythonPanel.append(createText('h5', '', 'Python 검증'), createText('span', 'guard-state-chip' + (python?.passed === false ? ' is-failed' : python?.passed === true ? python.issues?.some(issue => issue.severity === 'warning') ? ' is-warning' : ' is-passed' : ''), guardResultLabel(python, Boolean(python))));
  pythonPanel.append(createText('p', 'guard-result-meta', '검사 대상 · ' + (check.artifact ? Object.keys(check.artifact).join(', ') : guardStageLabel(check.stage))));
  const rules = python?.rules || python?.rule_names || python?.checks;
  pythonPanel.append(createText('p', 'guard-result-meta', '검증 규칙 · ' + (rules ? Array.isArray(rules) ? rules.join(', ') : String(rules) : '세부 규칙 목록 미저장')));
  if (python?.issues?.length) {
    pythonPanel.append(createText('h6', '', 'Python 발견 항목'));
    for (const issue of python.issues) appendGuardIssue(pythonPanel, issue, 'Python', check);
  } else if (python?.passed === true) pythonPanel.append(createText('p', 'guard-empty-inline', '저장된 Python 이슈가 없습니다.'));
  else pythonPanel.append(createText('p', 'guard-empty-inline', python ? '실패 사유 정보가 저장되지 않았습니다.' : 'Python 결과 기록 없음'));
  if (check.artifact_sha256) pythonPanel.append(createText('p', 'guard-result-meta', '산출물 SHA-256 · ' + check.artifact_sha256));
  if (check.artifact) appendGuardDisclosure(pythonPanel, '검사에 사용된 저장 산출물 보기', check.artifact);

  const llmPanel = createText('section', 'guard-result-panel guard-llm', '');
  const llm = check.llm;
  llmPanel.append(createText('h5', '', 'E 독립 LLM 검토'), createText('span', 'guard-state-chip' + (llm?.executed && llm.passed === false ? ' is-failed' : llm?.executed && llm.passed === true ? (llm.issues || llm.review?.issues || []).some(issue => issue.severity === 'warning') ? ' is-warning' : ' is-passed' : ''), guardLlmStatus(llm)));
  llmPanel.append(createText('p', 'guard-result-meta', '검토자 · ' + (llm?.reviewer ? agentNames[llm.reviewer] || llm.reviewer : '기록 없음')));
  llmPanel.append(createText('p', 'guard-result-meta', '검토 대상 · ' + (llm?.review_scope || guardStageLabel(check.stage))));
  if (llm?.origin) llmPanel.append(createText('p', 'guard-result-meta', '검토 출처 · ' + llm.origin));
  const review = llm?.review;
  if (typeof review === 'string' && review) llmPanel.append(createText('p', 'guard-review-opinion', review));
  else if (review?.speech || review?.review || review?.summary) llmPanel.append(createText('p', 'guard-review-opinion', review.speech || review.review || review.summary));
  else if (llm?.executed) llmPanel.append(createText('p', 'guard-empty-inline', '검토 의견이 별도 문장으로 저장되지 않았습니다.'));
  const llmIssues = llm?.issues || review?.issues || [];
  if (llmIssues.length) {
    llmPanel.append(createText('h6', '', 'E 발견 항목'));
    for (const issue of llmIssues) appendGuardIssue(llmPanel, issue, 'E 독립 LLM', check);
  } else if (llm?.executed) llmPanel.append(createText('p', 'guard-empty-inline', '저장된 E 검토 이슈가 없습니다.'));
  if (review?.questions?.length) llmPanel.append(createText('p', 'guard-result-meta', '검토 질문 · ' + review.questions.map(question => question.text || JSON.stringify(question)).join(' / ')));
  if (review?.evidence_ids?.length) llmPanel.append(createText('p', 'guard-result-meta', '검토 근거 ID · ' + review.evidence_ids.join(', ')));
  if (review) appendGuardDisclosure(llmPanel, 'E 검토 원문 데이터 보기', review);
  if (llm?.enabled === false) llmPanel.append(createText('p', 'guard-empty-inline', '요청 설정에서 E LLM 검토가 비활성화되어 있습니다.'));
  else if (!llm) llmPanel.append(createText('p', 'guard-empty-inline', 'E 독립 검토 결과 기록 없음'));
  columns.append(pythonPanel, llmPanel);
  card.append(columns);
  appendGuardComparison(card, check);
  parent.append(card);
}

function guardRecoveryEvents(events) {
  const timeline = [];
  const recoveryKinds = /^(task_started|task_completed|agent_task_started|agent_task_completed|agent_turn_started|agent_turn_completed|agent_message|research_requested|meeting_started|meeting_completed)$/;
  let recoveryStage = '';
  for (const event of events) {
    if (event.kind === 'guard_checked') timeline.push(event);
    if (event.kind === 'execution_recovered') { timeline.push(event); recoveryStage = ''; continue; }
    if (event.kind === 'guard_rollback') { timeline.push(event); recoveryStage = event.stage || ''; continue; }
    if (event.kind === 'guard_exhausted') { timeline.push(event); recoveryStage = ''; continue; }
    if (recoveryStage && event.kind === 'guard_checked' && event.stage === recoveryStage) { recoveryStage = ''; continue; }
    if (recoveryStage && recoveryKinds.test(event.kind || '')) timeline.push(event);
  }
  return timeline;
}

function renderGuardDetails(run, events) {
  const container = $('verification-records');
  container.replaceChildren(createText('h3', 'guard-screen-title', 'Hybrid Agent Guard · 상세 검증'));
  const checks = guardChecksForView(run, events);
  const recovery = guardRecoveryEvents(events);
  const hasCurrentIssues = !replayMode && Boolean(run.verification?.issues?.length);
  const legacyHistory = replayMode ? [] : run.verification_history || [];
  if (!checks.length && !legacyHistory.length && !hasCurrentIssues) {
    container.append(createText('p', 'report-empty', '검증 기록 없음 · guard_history, guard_checked 또는 현재 검증 결과가 아직 저장되지 않았습니다.'));
    return;
  }

  const units = checks.flatMap(check => [
    ...(check.python ? [{passed: check.python.passed}] : []),
    ...(check.llm?.executed === true ? [{passed: check.llm.passed}] : []),
  ]);
  const issueRows = checks.flatMap(guardIssueRows);
  const hasIssueLists = checks.some(check => Array.isArray(check.python?.issues) || Array.isArray(check.llm?.issues) || Array.isArray(check.llm?.review?.issues));
  const failCount = units.filter(unit => unit.passed === false).length;
  const passCount = units.filter(unit => unit.passed === true).length;
  const currentIssueCount = hasCurrentIssues ? run.verification.issues.length : 0;
  const latestCheck = checks.at(-1);
  const allIssues = [...issueRows];
  if (hasCurrentIssues) for (const issue of run.verification.issues) {
    if (!allIssues.some(row => guardIssueSignature(row.issue) === guardIssueSignature(issue))) allIssues.push({issue, source: '현재 검증 상태', check: latestCheck});
  }
  const uniqueIssueRows = allIssues.filter((row, index, rows) => rows.findIndex(candidate => guardIssueSignature(candidate.issue) === guardIssueSignature(row.issue)) === index);
  const warningCount = uniqueIssueRows.filter(row => row.issue.severity === 'warning').length;
  const blockingCount = uniqueIssueRows.filter(row => row.issue.severity === 'blocking').length;
  const activeIssues = hasCurrentIssues ? run.verification.issues : latestCheck ? [
    ...guardIssueRows(latestCheck).map(row => row.issue),
  ].filter((issue, index, issues) => issues.findIndex(candidate => guardIssueSignature(candidate) === guardIssueSignature(issue)) === index) : [];
  const activeWarningCount = activeIssues.filter(issue => issue.severity === 'warning').length;
  const activeBlockingCount = activeIssues.filter(issue => issue.severity === 'blocking').length;
  const latestGuardEvent = [...events].reverse().find(event => ['guard_checked', 'guard_rollback', 'guard_exhausted'].includes(event.kind));
  let currentStatus = latestGuardEvent?.kind === 'guard_rollback' ? '보완 요청' : latestGuardEvent?.kind === 'guard_exhausted' ? '재시도 한도 초과' :
    latestGuardEvent?.kind === 'guard_checked' ? latestGuardEvent.passed === true ? '통과' : latestGuardEvent.passed === false ? '실패' : '판정 미기록' :
    latestCheck ? latestCheck.passed === true ? '통과' : latestCheck.passed === false ? '실패' : '판정 미기록' : '검증 기록 없음';

  if (latestGuardEvent?.kind === 'guard_checked') currentStatus = guardResultLabel({passed: latestGuardEvent.passed, issues: guardIssues(latestGuardEvent)});
  else if (!replayMode && latestCheck) currentStatus = guardResultLabel({passed: latestCheck.passed, issues: activeIssues});

  const overview = createText('section', 'guard-overview', '');
  overview.append(createText('h4', '', '전체 검증 현황'));
  const metrics = createText('div', 'guard-metrics', '');
  const addMetric = (label, value, tone = '') => {
    const item = createText('article', 'guard-metric' + (tone ? ' ' + tone : ''), '');
    item.append(createText('span', '', label), createText('strong', '', value));
    metrics.append(item);
  };
  addMetric('현재 상태', currentStatus, currentStatus === '통과' ? 'is-passed' : currentStatus === '실패' || currentStatus === '재시도 한도 초과' ? 'is-failed' : 'is-warning');
  addMetric('Python 검증', latestCheck?.python ? guardResultLabel(latestCheck.python) : '기록 없음', latestCheck?.python?.passed === false ? 'is-failed' : latestCheck?.python?.passed === true ? latestCheck.python.issues?.some(issue => issue.severity === 'warning') ? 'is-warning' : 'is-passed' : '');
  addMetric('E 독립 LLM', latestCheck?.llm ? guardLlmStatus(latestCheck.llm) : '기록 없음', latestCheck?.llm?.executed && latestCheck.llm.passed === false ? 'is-failed' : latestCheck?.llm?.executed && latestCheck.llm.passed === true ? (latestCheck.llm.issues || latestCheck.llm.review?.issues || []).some(issue => issue.severity === 'warning') ? 'is-warning' : 'is-passed' : '');
  addMetric('검증 기록', String(checks.length));
  if (units.length) {
    addMetric('검증 실행', String(units.length));
    addMetric('통과', String(passCount), 'is-passed');
    addMetric('실패', String(failCount), failCount ? 'is-failed' : '');
  }
  if (hasIssueLists || hasCurrentIssues) {
    addMetric('전체 기록 비차단 경고', String(warningCount), warningCount ? 'is-warning' : '');
    addMetric('전체 기록 차단 이슈', String(blockingCount), blockingCount ? 'is-failed' : '');
    addMetric('현재 잔여 경고', String(activeWarningCount), activeWarningCount ? 'is-warning' : '');
    addMetric('현재 차단 이슈', String(activeBlockingCount), activeBlockingCount ? 'is-failed' : '');
    if (hasCurrentIssues) addMetric('현재 검증 이슈', String(currentIssueCount), currentIssueCount ? 'is-warning' : '');
  }
  overview.append(metrics);
  container.append(overview);

  if (checks.length) {
    const section = createText('section', 'guard-checks-section', '');
    section.append(createText('h4', '', 'Python 및 E 검증 상세'));
    checks.forEach((check, index) => appendGuardCheck(section, check, index));
    container.append(section);
  } else if (legacyHistory.length) {
    const legacy = createText('section', 'guard-checks-section', '');
    legacy.append(createText('h4', '', '기존 검증 이력'));
    for (const record of legacyHistory) {
      const card = createText('article', 'guard-check-card', '');
      card.append(createText('h4', '', guardStageLabel(record.stage) + ' · 검증 주체별 결과 기록 없음'));
      if (record.details?.guard_llm?.speech) card.append(createText('p', 'guard-review-opinion', record.details.guard_llm.speech));
      if (record.issues?.length) for (const issue of record.issues) appendGuardIssue(card, issue, '담당 미분류 검증 이력', record);
      appendGuardDisclosure(card, '저장된 검증 이력 데이터 보기', record);
      legacy.append(card);
    }
    container.append(legacy);
  }

  const issueSection = createText('section', 'guard-issues-section', '');
  const issueCountKnown = hasIssueLists || hasCurrentIssues;
  issueSection.append(createText('h4', '', '오류 및 보완 항목' + (issueCountKnown ? ' · ' + uniqueIssueRows.length + '건' : ' · 항목 수 기록 없음')));
  if (!allIssues.length) issueSection.append(createText('p', 'report-empty', issueCountKnown ? '저장된 검증 이슈가 없습니다.' : '검증 이슈의 항목별 데이터가 저장되지 않았습니다.'));
  for (const row of allIssues) appendGuardIssue(issueSection, row.issue, row.source, row.check);
  container.append(issueSection);

  const recoverySection = createText('section', 'guard-recovery-section', '');
  recoverySection.append(createText('h4', '', '오류 처리 및 재검증 이력'));
  const retryCount = replayMode ? events.filter(event => event.kind === 'guard_rollback').length : Object.values(run.guard_retries || {}).reduce((sum, count) => sum + (Number(count) || 0), 0);
  recoverySection.append(createText('p', 'guard-retry-summary', replayMode ? '기록 재생 · 현재 위치까지 보완 요청 ' + retryCount + '건' : Object.keys(run.guard_retries || {}).length ? '저장된 재시도 횟수 · ' + retryCount : '저장된 Guard 재시도 정보 없음'));
  if (!recovery.length) recoverySection.append(createText('p', 'report-empty', '저장된 실패·보완·재검증 이벤트가 없습니다.'));
  else {
    const timeline = createText('ol', 'guard-recovery-timeline', '');
    for (const event of recovery) {
      const failed = event.kind === 'guard_checked' && event.passed === false || event.kind === 'guard_exhausted';
      const item = createText('li', 'guard-recovery-item' + (failed ? ' is-failed' : event.kind === 'guard_rollback' ? ' is-warning' : event.kind === 'guard_checked' && event.passed === true ? ' is-passed' : ''), '');
      const participants = eventAgentIds(event).map(id => agentNames[id] || id);
      item.append(createText('time', '', eventTime(event)));
      item.append(createText('strong', '', [event.seq && '#' + event.seq, eventLabels[event.kind] || event.kind, guardStageLabel(event.stage), event.attempt && '시도 ' + event.attempt].filter(Boolean).join(' · ')));
      item.append(createText('p', '', [participants.length && participants.join(' → '), eventSpeech(event)].filter(Boolean).join(' · ') || '이벤트 설명 정보 없음'));
      timeline.append(item);
    }
    recoverySection.append(timeline);
  }
  container.append(recoverySection);
}

function renderDetailedData(run) {
  const meetings = $('meeting-records');
  meetings.replaceChildren(createText('h4', '', '저장된 회의 transcript'));
  const meetingRows = run.meetings || [];
  if (!meetingRows.length) meetings.append(createText('p', 'report-empty', '저장된 회의 transcript가 없습니다.'));
  for (const meeting of meetingRows) {
    const card = createText('article', 'detail-record', '');
    card.append(createText('strong', '', (meeting.phase || '회의') + (meeting.origin ? ' · ' + meeting.origin : '')));
    card.append(createText('p', '', meeting.completed_at ? formatUpdatedAt(meeting.completed_at) : '완료 시각 데이터 없음'));
    const transcript = meeting.transcript || [];
    if (!transcript.length) card.append(createText('p', '', '저장된 발언이 없습니다.'));
    for (const [index, utterance] of transcript.entries()) {
      if (utterance.speech) card.append(createText('p', '', (index + 1) + '. ' + (agentNames[utterance.agent_id] || utterance.agent_id || utterance.speaker || '발언자 정보 없음') + ' · ' + utterance.speech));
    }
    meetings.append(card);
  }

  renderGuardDetails(run, replayEvents());

  renderErrorRecovery(run, replayEvents());

  const allEvents = $('all-event-records');
  allEvents.replaceChildren(createText('h4', '', '전체 저장 이벤트 · ' + runEvents.length + '건'));
  if (!runEvents.length) allEvents.append(createText('p', 'report-empty', '저장된 이벤트가 없습니다.'));
  for (const event of runEvents) {
    const related = eventAgentIds(event).map(id => agentNames[id] || id);
    allEvents.append(detailRecord((event.seq ? '#' + event.seq + ' · ' : '') + (eventLabels[event.kind] || event.kind || '이벤트'), [event.created_at && formatUpdatedAt(event.created_at), related.length && related.join(' → ')].filter(Boolean).join(' · '), eventSpeech(event), event));
  }
}

function renderErrorRecovery(run, events) {
  const errors = $('error-records');
  errors.replaceChildren(createText('h4', '', '오류 및 복구 기록'));
  const errorEvents = events.filter(event => /failed|rollback|retry|revision|error|rejected|stopped|exhausted/i.test(event.kind || '') ||
    event.kind === 'guard_checked' && event.passed === false || event.kind === 'execution_recovered');
  const issues = replayMode ? [] : run.verification?.issues || [];
  if (!errorEvents.length && !issues.length) errors.append(createText('p', 'report-empty', '저장된 오류, 복구 이벤트 또는 검증 이슈가 없습니다.'));
  for (const event of errorEvents) {
    const task = event.task || {};
    const agentId = event.agent_id || event.actor || task.actor;
    const meta = [event.created_at && formatUpdatedAt(event.created_at), agentId && (agentNames[agentId] || agentId),
      event.stage || task.department].filter(Boolean).join(' · ');
    const body = event.kind === 'execution_recovered' ? [task.work, task.task_id].filter(Boolean).join(' · ') : eventSpeech(event);
    errors.append(detailRecord([event.seq && '#' + event.seq, eventLabels[event.kind] || event.kind].filter(Boolean).join(' · '), meta, body, event));
  }
  for (const issue of issues) errors.append(detailRecord('검증 이슈 · ' + (issue.code || '코드 정보 없음'),
    [issue.severity, issue.target_key, issue.location].filter(Boolean).join(' · '), issue.detail || '', issue));
}

function selectDetailTab(tab) {
  activeDetailTab = tab;
  if (tab === 'errors' && currentRun) renderErrorRecovery(currentRun, replayEvents());
  document.querySelectorAll('[data-detail-tab]').forEach(button => button.setAttribute('aria-selected', String(button.dataset.detailTab === tab)));
  document.querySelectorAll('[data-detail-section]').forEach(section => { section.hidden = section.dataset.detailSection !== tab; });
}

function showRunDetails(tab = activeDetailTab) {
  if (!currentRun) return;
  detailViewOpen = true;
  $('activity-main').hidden = true;
  $('run-detail-view').hidden = false;
  selectDetailTab(tab);
  window.scrollTo(0, 0);
}

function returnToActivity() {
  detailViewOpen = false;
  $('run-detail-view').hidden = true;
  $('activity-main').hidden = Boolean(currentRun && ['awaiting_plan_approval', 'ready'].includes(currentRun.status));
  window.scrollTo(0, 0);
}

function startReplay(index = 0) {
  if (!runEvents.length) return;
  if (replayTimer) clearTimeout(replayTimer);
  lastTransferSeq = null;
  replayMode = true;
  replayIndex = Math.max(0, Math.min(index, runEvents.length - 1));
  selectedAgentId = eventAgentIds(runEvents[replayIndex])[0] || '';
  replayPlaying = true;
  renderActivity(currentRun);
  replayTimer = setTimeout(advanceReplay, replayIntervalMs);
}

function advanceReplay() {
  if (!replayPlaying || !replayMode || !currentRun) return;
  if (replayIndex >= runEvents.length - 1) {
    replayPlaying = false;
    renderActivity(currentRun);
    return;
  }
  replayIndex += 1;
  selectedAgentId = eventAgentIds(runEvents[replayIndex])[0] || '';
  renderActivity(currentRun);
  replayTimer = setTimeout(advanceReplay, replayIntervalMs);
}

function stopReplay() {
  replayPlaying = false;
  if (replayTimer) clearTimeout(replayTimer);
  replayTimer = null;
  renderActivity(currentRun);
}

async function openFinalReport(final = false) {
  const run = currentRun;
  if (!run || activeRunId !== run.run_id) return;
  const runId = run.run_id;
  const generation = runLoadSequence;
  showRunDetails('final-report');
  const kind = final ? 'final' : 'draft';
  const key = runId + ':' + kind;
  const requestSequence = ++reportRequestSequence;
  finalReportRenderedFor = '';
  $('final-review-title').textContent = final ? '최종 승인 보고서' : '최종 보고서 검토';
  $('final-review-intro').textContent = final ? '서버가 최종 승인 상태로 반환한 보고서입니다.' : '최종 승인 전에 서버에 저장된 보고서 초안을 확인합니다.';
  $('final-review-state').className = 'final-review-state';
  $('final-review-state').textContent = final ? '완료 상태 · 최종 보고서' : run.status === 'awaiting_final_approval' ? '초안 · 최종 승인 대기' : '초안 조회 중';
  $('final-report-content').textContent = '';
  $('final-report-content').replaceChildren(createText('p', 'report-empty', '저장된 보고서 본문을 조회하고 있습니다.'));
  $('final-feedback').textContent = '';
  $('final-feedback').classList.remove('is-success');
  $('approve-final').hidden = final || run.status !== 'awaiting_final_approval';
  $('reject-final').hidden = final || run.status !== 'awaiting_final_approval';
  $('approve-final').disabled = true;
  $('reject-final').disabled = true;
  $('submit-final-reject').disabled = true;
  $('final-reject-wrap').hidden = true;
  $('recheck-final').hidden = !finalDecisionUncertain;
  $('final-ack-wrap').hidden = true;
  $('final-acknowledge').checked = false;
  $('final-reject-comment').value = '';
  renderFinalReportContext(run, final, '');
  finalReportLoadingFor = key;
  updateFinalDecisionUI(run);
  if (finalReportLoadedFor === key && finalReportText) {
    finalReportLoadingFor = '';
    renderFinalReportContext(run, final, finalReportText);
    renderFinalMarkdown(finalReportText, run);
    finalReportRenderedFor = key;
    updateFinalDecisionUI(run);
    return;
  }
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/report?final=' + String(final), {headers: {Accept: 'text/markdown'}});
    const body = typeof response.text === 'function' ? await response.text() : (await response.json().catch(() => ({}))).detail || '';
    if (!isCurrentRunLoad(runId, generation) || requestSequence !== reportRequestSequence || currentRun?.run_id !== runId) return;
    if (!response.ok) throw new Error(body || '보고서 조회에 실패했습니다.');
    finalReportText = body;
    finalReportLoadedFor = key;
    finalReportLoadingFor = '';
    renderFinalReportContext(run, final, body);
    renderFinalMarkdown(body, run);
    finalReportRenderedFor = key;
    $('final-review-state').textContent = final ? '완료 상태 · 최종 보고서' : run.status === 'awaiting_final_approval' ? '서버 저장 초안 · 최종 승인 대기' : '서버 저장 초안';
    $('final-review-state').className = 'final-review-state' + (final ? ' is-final' : '');
    updateFinalDecisionUI(run);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation) || requestSequence !== reportRequestSequence || currentRun?.run_id !== runId) return;
    finalReportLoadingFor = '';
    finalReportText = '';
    finalReportLoadedFor = '';
    finalReportRenderedFor = '';
    $('final-report-content').textContent = '';
    $('final-report-content').replaceChildren(createText('p', 'report-empty', '보고서를 불러오지 못했습니다.'));
    renderFinalReportContext(run, final, '');
    updateFinalDecisionUI(run);
    $('final-review-state').textContent = run.status === 'needs_revision' ? '보완 대기 · 새 초안 작성 필요' : '보고서 조회 실패';
    $('final-review-state').className = 'final-review-state is-error';
    $('final-feedback').textContent = error.message || '보고서 조회에 실패했습니다.';
  }
}

function reportSlug(value) {
  return String(value || '').toLowerCase().trim().replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '') || 'section';
}

function reportEvidenceRows(run) {
  return Object.entries(run.evidences || {}).flatMap(([targetKey, entries]) => (entries || []).map(item => ({
    id: targetKey + '.' + item.evidence_id,
    source: item.source_file || '',
    location: item.source_xpath || (item.pdf_page ? 'PDF ' + item.pdf_page + '쪽' : item.chunk_id || ''),
    text: item.text || '',
  })));
}

function appendReportInline(parent, value, evidenceTargets) {
  const pattern = /(\*\*.+?\*\*|__.+?__|`[^`]+`|\*[^*]+\*|_[^_]+_|\[[^\]]+\])/g;
  let offset = 0;
  for (const match of String(value).matchAll(pattern)) {
    if (match.index > offset) parent.append(createText('span', '', value.slice(offset, match.index)));
    const token = match[0];
    if (token.startsWith('**') || token.startsWith('__')) parent.append(createText('strong', '', token.slice(2, -2)));
    else if (token.startsWith('`')) parent.append(createText('code', '', token.slice(1, -1)));
    else if (token.startsWith('*') || token.startsWith('_')) parent.append(createText('em', '', token.slice(1, -1)));
    else {
      const evidenceId = token.slice(1, -1);
      if (evidenceTargets.has(evidenceId)) {
        const link = createText('button', 'report-evidence-link', evidenceId);
        link.type = 'button';
        link.addEventListener('click', () => evidenceTargets.get(evidenceId)?.scrollIntoView?.({behavior: 'smooth', block: 'center'}));
        parent.append(link);
      } else parent.append(createText('span', '', token));
    }
    offset = match.index + token.length;
  }
  if (offset < value.length) parent.append(createText('span', '', value.slice(offset)));
}

function markdownCells(line) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim());
}

function renderFinalMarkdown(markdown, run) {
  const documentRoot = $('final-report-content');
  const toc = $('final-report-toc');
  documentRoot.textContent = '';
  documentRoot.replaceChildren();
  toc.textContent = '';
  toc.replaceChildren();
  const headings = new Map();
  const evidenceTargets = new Map();
  for (const button of collectReportEvidenceButtons()) evidenceTargets.set(button.dataset.evidenceId, button);
  const sourceRows = reportEvidenceRows(run);
  const sourceById = new Map(sourceRows.map(row => [row.id, row]));
  let slugCounts = new Map();
  const lines = String(markdown || '').replace(/\r\n?/g, '\n').split('\n');
  let index = 0;
  const appendParagraph = (tag, text, className = '') => {
    const paragraph = createText(tag, className, '');
    appendReportInline(paragraph, text, evidenceTargets);
    documentRoot.append(paragraph);
    return paragraph;
  };
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }
    if (/^```/.test(line.trim())) {
      const codeLines = [];
      index += 1;
      while (index < lines.length && !/^```/.test(lines[index].trim())) codeLines.push(lines[index++]);
      if (index < lines.length) index += 1;
      const pre = document.createElement('pre');
      pre.append(createText('code', '', codeLines.join('\n')));
      documentRoot.append(pre);
      continue;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const level = Math.min(6, heading[1].length);
      let slug = reportSlug(heading[2]);
      const seen = slugCounts.get(slug) || 0;
      slugCounts.set(slug, seen + 1);
      if (seen) slug += '-' + (seen + 1);
      const element = createText('h' + level, '', '');
      element.id = 'report-heading-' + slug;
      appendReportInline(element, heading[2], evidenceTargets);
      documentRoot.append(element);
      if (level <= 3) headings.set(element.id, {element, title: heading[2], level});
      index += 1;
      continue;
    }
    if (/^\s*([-*_]\s*){3,}$/.test(line)) { documentRoot.append(document.createElement('hr')); index += 1; continue; }
    if (/^\s*>/.test(line)) {
      const blockquote = document.createElement('blockquote');
      while (index < lines.length && /^\s*>/.test(lines[index])) {
        const paragraph = createText('p', '', '');
        appendReportInline(paragraph, lines[index++].replace(/^\s*>\s?/, ''), evidenceTargets);
        blockquote.append(paragraph);
      }
      documentRoot.append(blockquote);
      continue;
    }
    if (index + 1 < lines.length && line.includes('|') && /^\s*\|?\s*:?-{3,}/.test(lines[index + 1])) {
      const headers = markdownCells(line);
      index += 2;
      const rows = [];
      while (index < lines.length && lines[index].includes('|') && lines[index].trim()) rows.push(markdownCells(lines[index++]));
      const wrap = createText('div', 'final-report-table-wrap', '');
      const table = document.createElement('table');
      const thead = document.createElement('thead');
      const headerRow = document.createElement('tr');
      for (const value of headers) { const cell = createText('th', '', ''); appendReportInline(cell, value, evidenceTargets); headerRow.append(cell); }
      thead.append(headerRow);
      const tbody = document.createElement('tbody');
      for (const values of rows) {
        const row = document.createElement('tr');
        for (let column = 0; column < headers.length; column += 1) { const cell = createText('td', '', ''); appendReportInline(cell, values[column] || '', evidenceTargets); row.append(cell); }
        tbody.append(row);
      }
      table.append(thead, tbody); wrap.append(table); documentRoot.append(wrap);
      continue;
    }
    const listItem = line.match(/^\s*(?:([-*+])\s+|(\d+)[.)]\s+)(.+)$/);
    if (listItem) {
      const ordered = Boolean(listItem[2]);
      const list = document.createElement(ordered ? 'ol' : 'ul');
      while (index < lines.length) {
        const item = lines[index].match(/^\s*(?:([-*+])\s+|(\d+)[.)]\s+)(.+)$/);
        if (!item || Boolean(item[2]) !== ordered) break;
        const entry = createText('li', '', ''); appendReportInline(entry, item[3], evidenceTargets); list.append(entry); index += 1;
      }
      documentRoot.append(list);
      continue;
    }
    const paragraphLines = [];
    while (index < lines.length && lines[index].trim() &&
      !/^```|^#{1,6}\s|^\s*>|^\s*(?:[-*+]\s+|\d+[.)]\s+)/.test(lines[index]) &&
      !(index + 1 < lines.length && lines[index].includes('|') && /^\s*\|?\s*:?-{3,}/.test(lines[index + 1]))) paragraphLines.push(lines[index++].trim());
    if (paragraphLines.length) appendParagraph('p', paragraphLines.join(' '));
    else index += 1;
  }
  if (!documentRoot.children.length) documentRoot.append(createText('p', 'report-empty', '서버가 빈 보고서 본문을 반환했습니다.'));
  if (!headings.size) toc.append(createText('p', 'report-empty', '보고서 목차가 없습니다.'));
  for (const [id, heading] of headings) {
    const button = createText('button', 'report-toc-button', heading.title);
    button.type = 'button';
    button.dataset.level = String(heading.level);
    button.addEventListener('click', () => heading.element.scrollIntoView?.({behavior: 'smooth', block: 'start'}));
    toc.append(button);
  }
  function collectReportEvidenceButtons() {
    return collectReportNodes($('final-report-sources'), node => node.dataset?.evidenceId);
  }
}

function collectReportNodes(root, predicate, result = []) {
  if (predicate(root)) result.push(root);
  for (const child of root.children || []) collectReportNodes(child, predicate, result);
  return result;
}

function renderFinalReportContext(run, final, markdown) {
  const target = run.request?.targets?.[0] || {};
  const meta = $('final-report-meta');
  meta.replaceChildren();
  for (const value of [target.company, target.corp_code && '기업코드 · ' + target.corp_code, target.fiscal_year && target.fiscal_year + '년', target.scope === 'consolidated' ? '연결 재무제표' : target.scope === 'separate' ? '별도 재무제표' : '', target.rcept_no && '접수번호 · ' + target.rcept_no, run.request?.mode === 'mock' ? 'Mock 실행' : run.request?.mode === 'live' ? 'Live 실행' : '', '실행 ID · ' + run.run_id]) {
    if (value) meta.append(createText('span', '', value));
  }
  const evidenceRows = reportEvidenceRows(run);
  const sources = $('final-report-sources');
  sources.replaceChildren();
  const citedIds = [...new Set((String(markdown || '').match(/\[[^\]]+\]/g) || []).map(value => value.slice(1, -1)))];
  const sourceList = citedIds.length ? evidenceRows.filter(row => citedIds.includes(row.id)) : evidenceRows;
  if (!sourceList.length) sources.append(createText('p', 'report-empty', evidenceRows.length ? '보고서에서 확인된 근거 연결이 없습니다.' : '저장된 출처 및 근거가 없습니다.'));
  for (const item of sourceList) {
    const card = createText('article', 'report-source-card', '');
    const button = createText('button', 'report-source-button', '');
    button.type = 'button'; button.dataset.evidenceId = item.id;
    button.append(createText('strong', '', item.id), createText('span', '', [item.source, item.location].filter(Boolean).join(' · ') || '출처 위치 정보 없음'));
    card.append(button);
    if (item.text) {
      const details = document.createElement('details');
      details.append(createText('summary', '', '저장된 근거 원문'));
      details.append(createText('p', '', item.text));
      button.addEventListener('click', () => { details.open = !details.open; });
      card.append(details);
    }
    sources.append(card);
  }
  const latest = (run.guard_history || []).at(-1);
  const finalGuardIssues = [
    ...(latest?.python?.issues || []), ...guardIssues(latest?.llm), ...(run.verification?.issues || []),
  ].filter((issue, index, issues) => issues.findIndex(candidate => guardIssueSignature(candidate) === guardIssueSignature(issue)) === index);
  const guard = $('final-report-guard');
  guard.replaceChildren();
  const guardState = latest ? guardResultLabel({passed: latest.passed, issues: finalGuardIssues}) : run.verification ? '검증 결과만 저장됨' : '검증 기록 없음';
  guard.append(createText('strong', '', '전체 Guard · ' + guardState));
  guard.append(createText('span', '', 'Python · ' + (latest?.python ? guardResultLabel(latest.python) : '기록 없음')));
  guard.append(createText('span', '', 'E 독립 검토 · ' + (latest?.llm ? guardLlmStatus(latest.llm) : '기록 없음')));
  const warningCount = finalGuardIssues.filter(issue => issue.severity === 'warning').length;
  const blockingCount = finalGuardIssues.filter(issue => issue.severity === 'blocking').length;
  const otherIssueCount = finalGuardIssues.filter(issue => issue.severity !== 'warning' && issue.severity !== 'blocking').length;
  guard.append(createText('span', '', '비차단 경고 · ' + (warningCount ? warningCount + '건' : '없음')));
  guard.append(createText('span', '', '차단 이슈 · ' + (blockingCount ? blockingCount + '건' : '없음')));
  if (otherIssueCount) guard.append(createText('span', '', '분류되지 않은 이슈 · ' + otherIssueCount + '건'));
  if (!finalGuardIssues.length) guard.append(createText('span', '', run.verification?.issues ? '저장된 검증 이슈 없음' : '상세 이슈 목록 없음'));
  for (const issue of finalGuardIssues) guard.append(createText('span', '', [issue.severity, issue.code, issue.detail].filter(Boolean).join(' · ')));
  const retries = Object.values(run.guard_retries || {}).reduce((sum, count) => sum + (Number(count) || 0), 0);
  if (Object.keys(run.guard_retries || {}).length) guard.append(createText('span', '', '저장된 보완 횟수 · ' + retries));
  const recoveryCount = runEvents.filter(event => ['guard_rollback', 'guard_checked', 'guard_exhausted'].includes(event.kind)).length;
  if (recoveryCount) guard.append(createText('span', '', 'Guard 복구·검증 이벤트 · ' + recoveryCount + '건'));
  const guardLink = $('final-report-guard-link');
  guardLink.hidden = !latest && !run.verification && !(run.guard_history || []).length;
  const approval = $('final-report-approval');
  approval.replaceChildren();
  const decisions = Object.values(run.decisions || {}).filter(item => item.stage === 'final');
  const decision = decisions.at(-1);
  const decisionEvent = [...runEvents].reverse().find(event => event.kind === 'human_decision' && event.stage === 'final' && (!decision || event.decision_id === decision.decision_id));
  approval.append(createText('strong', '', final && run.status === 'completed' ? '최종 승인 완료' : run.status === 'awaiting_final_approval' ? '최종 승인 대기' : run.status === 'needs_revision' ? '보완 요청됨' : '승인 상태 · ' + (runStatusLabels[run.status] || run.status || '기록 없음')));
  if (decision) approval.append(createText('span', '', '승인자 · ' + (decision.actor || '정보 없음') + (decision.approve ? ' · 승인' : ' · 반려')));
  if (decisionEvent?.created_at) approval.append(createText('span', '', '처리 시각 · ' + formatUpdatedAt(decisionEvent.created_at)));
  if (decision?.comment) approval.append(createText('span', '', '의견 · ' + decision.comment));
  const createdAt = run.report_created_at || run.report_generated_at;
  if (createdAt) meta.append(createText('span', '', '생성 시각 · ' + formatUpdatedAt(createdAt)));
}

function updateFinalDecisionUI(run) {
  if (!run || activeRunId !== run.run_id || currentRun?.run_id !== run.run_id) return;
  const issues = run.verification?.issues || [];
  const blocking = issues.some(issue => issue.severity === 'blocking');
  const acknowledge = issues.length > 0;
  const draftKey = run.run_id + ':draft';
  const draftReviewed = detailViewOpen && activeDetailTab === 'final-report' &&
    finalReportLoadedFor === draftKey && finalReportRenderedFor === draftKey &&
    finalReportLoadingFor !== draftKey && Boolean(finalReportText.trim());
  const issueList = $('final-issues');
  issueList.replaceChildren();
  for (const issue of issues) issueList.append(createText('p', 'report-empty', [issue.severity, issue.code, issue.detail].filter(Boolean).join(' · ')));
  $('final-ack-wrap').hidden = run.status !== 'awaiting_final_approval' || !acknowledge;
  $('approve-final').hidden = run.status !== 'awaiting_final_approval';
  $('approve-final').disabled = finalActionBusy || finalDecisionUncertain || blocking || !draftReviewed || (acknowledge && !$('final-acknowledge').checked);
  $('reject-final').hidden = run.status !== 'awaiting_final_approval';
  $('reject-final').disabled = finalActionBusy || finalDecisionUncertain || !draftReviewed;
  $('submit-final-reject').disabled = finalActionBusy || finalDecisionUncertain || !draftReviewed;
  if (run.status !== 'awaiting_final_approval') $('final-reject-wrap').hidden = true;
  $('recheck-final').hidden = !finalDecisionUncertain;
  $('final-review-state').textContent = run.status === 'completed' ? '완료 상태 · 최종 보고서' : run.status === 'needs_revision' ? '보완 대기 · 새 초안 작성 필요' : run.status === 'awaiting_final_approval' ? blocking ? '차단 수준 검증 이슈 · 승인 불가' : acknowledge ? '검증 이슈 확인 및 인지가 필요합니다.' : '최종 승인 대기' : runStatusLabels[run.status] || run.status || '상태 정보 없음';
}

function finalDecisionId(run, action = 'approve') {
  const key = run.run_id + ':' + (run.revision || 0) + ':' + action;
  if (!finalDecisionIds.has(key)) finalDecisionIds.set(key, (globalThis.crypto?.randomUUID?.() || 'final-' + Date.now() + '-' + Math.random().toString(16).slice(2)));
  return finalDecisionIds.get(key);
}

async function submitFinalRejection() {
  if (!currentRun || currentRun.status !== 'awaiting_final_approval' || finalActionBusy || finalDecisionUncertain) return;
  const runId = currentRun.run_id;
  const generation = runLoadSequence;
  if (finalReportRenderedFor !== runId + ':draft' || currentRun.run_id !== activeRunId) return;
  const comment = $('final-reject-comment').value.trim();
  if (!comment) { $('final-feedback').textContent = '보완이 필요한 내용을 입력해 주세요.'; return; }
  finalActionBusy = true;
  updateFinalDecisionUI(currentRun);
  $('final-feedback').textContent = '보완 요청을 제출하고 있습니다.';
  const payload = {decision_id: finalDecisionId(currentRun, 'reject'), actor: 'A', approve: false, comment, acknowledge_partial: false};
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/decisions/final', {
      method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'}, body: JSON.stringify(payload)
    });
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRunLoad(runId, generation)) return;
    if (!response.ok) throw new Error(apiErrorMessage(result, '보완 요청에 실패했습니다.'));
    const snapshot = await loadRunSnapshot(runId);
    if (!isCurrentRunLoad(runId, generation)) return;
    if (snapshot.status !== 'needs_revision') throw new Error('서버에서 보완 대기 상태를 확인하지 못했습니다.');
    finalDecisionUncertain = false;
    finalReportText = '';
    finalReportLoadedFor = '';
    renderRun(snapshot);
    await openFinalReport(false);
    $('final-feedback').textContent = '보완 요청이 저장되었습니다. 기존 초안은 반려되었으며, 새 보고서가 생성되어야 합니다.';
    $('final-feedback').classList.add('is-success');
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    try {
      const snapshot = await loadRunSnapshot(runId);
      if (!isCurrentRunLoad(runId, generation)) return;
      renderRun(snapshot);
      if (snapshot.status === 'needs_revision') {
        finalDecisionUncertain = false;
        finalReportText = '';
        finalReportLoadedFor = '';
        await openFinalReport(false);
        $('final-feedback').textContent = '서버에서 보완 요청 저장을 확인했습니다. 새 보고서가 생성되어야 합니다.';
        $('final-feedback').classList.add('is-success');
      } else $('final-feedback').textContent = error.message || '보완 요청에 실패했습니다.';
    } catch {
      if (!isCurrentRunLoad(runId, generation)) return;
      finalDecisionUncertain = true;
      updateFinalDecisionUI(currentRun);
      $('final-feedback').textContent = (error.message || '보완 요청에 실패했습니다.') + ' 서버 상태를 확인할 수 없어 중복 요청을 막았습니다.';
    }
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      finalActionBusy = false;
      if (currentRun) updateFinalDecisionUI(currentRun);
    }
  }
}

async function recheckFinalStatus() {
  if (!currentRun) return;
  const runId = currentRun.run_id;
  const generation = runLoadSequence;
  try {
    const snapshot = await loadRunSnapshot(runId);
    if (!isCurrentRunLoad(runId, generation)) return;
    finalDecisionUncertain = false;
    renderRun(snapshot);
    await openFinalReport(snapshot.status === 'completed');
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    $('final-feedback').textContent = error.message || '현재 승인 상태를 조회하지 못했습니다.';
  }
}

async function approveFinalReport() {
  if (!currentRun || currentRun.status !== 'awaiting_final_approval' || finalActionBusy || finalDecisionUncertain) return;
  const runId = currentRun.run_id;
  const generation = runLoadSequence;
  if (finalReportRenderedFor !== runId + ':draft' || currentRun.run_id !== activeRunId) return;
  const issues = currentRun.verification?.issues || [];
  if (issues.some(issue => issue.severity === 'blocking')) {
    $('final-feedback').textContent = '차단 수준 검증 이슈가 있어 최종 승인을 요청하지 않았습니다.';
    return;
  }
  if (issues.length && !$('final-acknowledge').checked) {
    $('final-feedback').textContent = '남은 검증 이슈를 확인하고 인지 표시를 해 주세요.';
    return;
  }
  finalActionBusy = true;
  updateFinalDecisionUI(currentRun);
  $('final-feedback').textContent = '최종 승인 요청 중';
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/decisions/final', {
      method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({decision_id: finalDecisionId(currentRun), actor: 'A', approve: true, comment: '', acknowledge_partial: issues.length > 0 && $('final-acknowledge').checked})
    });
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRunLoad(runId, generation)) return;
    if (!response.ok) throw new Error(apiErrorMessage(result, '최종 승인에 실패했습니다.'));
    const snapshot = await loadRunSnapshot(runId);
    if (!isCurrentRunLoad(runId, generation)) return;
    if (snapshot.status !== 'completed') throw new Error('승인 응답에서 완료 상태를 확인하지 못했습니다. 서버 상태를 다시 조회해 주세요.');
    finalDecisionUncertain = false;
    renderRun(snapshot);
    $('final-feedback').textContent = '최종 승인이 완료되었습니다.';
    $('final-feedback').classList.add('is-success');
    await openFinalReport(true);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    try {
      const snapshot = await loadRunSnapshot(runId);
      if (!isCurrentRunLoad(runId, generation)) return;
      renderRun(snapshot);
      if (snapshot.status === 'completed') {
        finalDecisionUncertain = false;
        $('final-feedback').textContent = '서버에서 최종 승인 완료를 확인했습니다.';
        $('final-feedback').classList.add('is-success');
        await openFinalReport(true);
      } else {
        $('final-feedback').textContent = error.message || '최종 승인에 실패했습니다.';
      }
    } catch {
      if (!isCurrentRunLoad(runId, generation)) return;
      finalDecisionUncertain = true;
      updateFinalDecisionUI(currentRun);
      $('final-feedback').textContent = (error.message || '최종 승인에 실패했습니다.') + ' 서버 상태를 확인할 수 없어 재승인을 막았습니다. 상태를 다시 확인해 주세요.';
    }
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      finalActionBusy = false;
      if (currentRun) updateFinalDecisionUI(currentRun);
    }
  }
}

function renderRun(run) {
  if (!run || activeRunId !== run.run_id) return;
  currentRun = run;
  const target = run.request?.targets?.[0] || {};
  $('run-company').textContent = target.company || '기업 정보 없음';
  $('run-analysis-title').textContent = run.request?.request ? '· ' + compactRequest(run.request.request) : '';
  $('run-target').textContent = [target.fiscal_year && target.fiscal_year + '년', target.scope === 'separate' ? '별도 재무제표' : target.scope === 'consolidated' ? '연결 재무제표' : '', target.rcept_no && '접수번호 ' + target.rcept_no].filter(Boolean).join(' · ');
  $('run-id').textContent = '실행 ID · ' + run.run_id;
  $('run-status').textContent = runStatusLabels[run.status] || run.status || '상태 정보 없음';
  $('run-duration').textContent = '실행 시간 · ' + formatRunDuration(run);
  const mock = run.request?.mode === 'mock';
  $('run-mode-note').hidden = !mock;
  $('run-mode-note').textContent = mock ? 'Mock 실행 · 저장된 에이전트 발화와 보고는 모의 데이터이며 실제 외부 자료 조사나 모델 응답이 아닙니다.' : '';
  renderAgentStructure(run);
  renderEvents();
  renderReports(run);
  renderPlanReview(run, target);
  const planVisible = ['awaiting_plan_approval', 'ready'].includes(run.status);
  $('activity-main').hidden = planVisible || detailViewOpen;
  $('run-detail-view').hidden = planVisible || !detailViewOpen;
  renderActivity(run);
  renderDetailedData(run);
  if (run.status === 'awaiting_final_approval' || run.status === 'completed') updateFinalDecisionUI(run);
  $('topbar-title').textContent = compactRequest(run.request?.request || '실행 진행');
  if (detailViewOpen && activeDetailTab === 'final-report') {
    const final = run.status === 'completed';
    const draft = run.status === 'awaiting_final_approval';
    if (!final && !draft) {
      detailViewOpen = false;
      activeDetailTab = 'organization';
      $('run-detail-view').hidden = true;
      $('activity-main').hidden = ['awaiting_plan_approval', 'ready'].includes(run.status);
    } else {
      const reportKey = run.run_id + ':' + (final ? 'final' : 'draft');
      if (finalReportLoadedFor !== reportKey && finalReportLoadingFor !== reportKey) void openFinalReport(final);
    }
  }
}

function formatRunDuration(run) {
  const start = Date.parse(run.started_at || run.created_at || '');
  if (!Number.isFinite(start)) return '정보 없음';
  const terminal = terminalStatuses.has(run.status) || run.status === 'awaiting_final_approval';
  const storedEnd = Date.parse(run.updated_at || '');
  const end = terminal && Number.isFinite(storedEnd) ? storedEnd : Date.now();
  const totalSeconds = Math.max(0, Math.floor((end - start) / 1000));
  const hours = String(Math.floor(totalSeconds / 3600)).padStart(2, '0');
  const minutes = String(Math.floor(totalSeconds % 3600 / 60)).padStart(2, '0');
  const seconds = String(totalSeconds % 60).padStart(2, '0');
  return hours + ':' + minutes + ':' + seconds;
}

function appendPlanList(list, values, className = 'plan-chip') {
  list.replaceChildren();
  for (const value of values || []) {
    const item = document.createElement('li');
    item.className = className;
    item.textContent = String(value);
    list.append(item);
  }
}

function renderPlanReview(run, target) {
  const isAwaiting = run.status === 'awaiting_plan_approval';
  const isApprovedReady = run.status === 'ready';
  const visible = isAwaiting || isApprovedReady;
  $('plan-review').hidden = !visible;
  $('run-layout').hidden = visible;
  $('plan-review-state').textContent = isAwaiting ? '계획 승인 대기' : '승인 완료 · 실행 재개 대기';
  $('plan-decision-actions').hidden = !isAwaiting;
  $('plan-resume-actions').hidden = !isApprovedReady;
  $('plan-recheck-actions').hidden = !planDecisionUncertain;
  $('approve-plan').disabled = planActionBusy;
  $('reject-plan').disabled = planActionBusy;
  $('resume-run').disabled = planActionBusy;
  if (!visible) return;

  const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  const plan = run.plans?.[key] || null;
  const isMock = run.request?.mode === 'mock';
  $('plan-review-title').textContent = isMock ? '리더 계획 검토 · 모의 실행' : '리더 계획 검토';
  $('plan-unavailable').hidden = Boolean(plan);
  $('plan-objective').textContent = plan?.objective || '';
  const focus = [...(plan?.years || []).map(year => '분석 연도 ' + year), ...(plan?.scope ? [plan.scope === 'consolidated' ? '연결 기준' : '별도 기준'] : []), ...(plan?.focus || [])];
  $('plan-focus-section').hidden = focus.length === 0;
  appendPlanList($('plan-focus'), focus);

  const topics = $('plan-topics');
  topics.replaceChildren();
  for (const topic of plan?.subtopics || []) {
    const card = createText('article', 'plan-topic', '');
    card.append(createText('strong', '', [topic.title, topic.id && '(' + topic.id + ')'].filter(Boolean).join(' ')));
    for (const question of topic.questions || []) card.append(createText('p', '', '• ' + question));
    for (const metric of [...(topic.metrics || []), ...(topic.db_items || []), ...(topic.db_ratios || []), ...(topic.account_items || [])]) {
      card.append(createText('p', '', '목표 지표 · ' + metric));
    }
    topics.append(card);
  }

  const departments = $('plan-departments');
  departments.replaceChildren();
  const departmentData = run.organization?.departments || {};
  for (const [keyName, department] of Object.entries(departmentData)) {
    const card = createText('article', 'plan-department', '');
    const lead = department.leader ? (agentNames[department.leader] || department.leader) : '';
    const members = (department.members || []).map(id => agentNames[id] || id);
    card.append(createText('strong', '', department.name || keyName));
    card.append(createText('p', '', ['책임자 · ' + lead, members.length ? '구성원 · ' + members.join(', ') : ''].filter(Boolean).join(' / ')));
    for (const id of [department.leader, ...(department.members || [])].filter(Boolean)) {
      card.append(createText('p', '', (agentNames[id] || id) + ' · ' + (agentRoles[id] || '조직 역할 정보 없음')));
    }
    departments.append(card);
  }
  if (!departments.children.length) departments.append(createText('p', 'event-empty', '저장된 조직 배정 정보가 없습니다.'));

  const notes = [...(plan?.notes || [])];
  $('plan-notes-section').hidden = notes.length === 0;
  appendPlanList($('plan-notes'), notes);
  const canApprove = isAwaiting && Boolean(plan) && !planActionBusy && !planDecisionUncertain;
  $('approve-plan').disabled = !canApprove;
  $('reject-plan').disabled = !isAwaiting || planActionBusy;
  $('plan-feedback').classList.remove('is-success');
}

function setPlanFeedback(message, isSuccess = false) {
  const feedback = $('plan-feedback');
  feedback.textContent = message;
  feedback.classList.toggle('is-success', isSuccess);
}

function planDecisionId(run, approve) {
  const key = [run.run_id, run.revision || 1, approve ? 'approve' : 'reject'].join(':');
  if (!planDecisionIds.has(key)) planDecisionIds.set(key, key + ':' + Date.now().toString(36));
  return planDecisionIds.get(key);
}

async function loadRunSnapshot(runId) {
  const response = await fetch('/api/office/runs/' + encodeURIComponent(runId), {headers: {Accept: 'application/json'}});
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(apiErrorMessage(data, '실행 상태를 확인하지 못했습니다.'));
  return data;
}

async function recheckPlanStatus() {
  if (!currentRun || planActionBusy) return;
  const runId = currentRun.run_id;
  const generation = runLoadSequence;
  planActionBusy = true;
  renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
  setPlanFeedback('서버의 최신 승인 상태를 확인 중…');
  try {
    const snapshot = await loadRunSnapshot(runId);
    if (!isCurrentRunLoad(runId, generation)) return;
    planDecisionUncertain = false;
    renderRun(snapshot);
    setPlanFeedback(snapshot.status === 'ready'
      ? '계획 승인이 저장되어 있습니다. 승인 요청은 다시 보내지 않습니다.'
      : snapshot.status === 'awaiting_plan_approval'
        ? '아직 승인 대기 상태입니다. 계획을 확인한 뒤 다시 결정할 수 있습니다.'
        : '최신 실행 상태를 불러왔습니다.', true);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    planDecisionUncertain = true;
    setPlanFeedback(error.message || '승인 상태를 확인하지 못했습니다.');
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      planActionBusy = false;
      if (currentRun) renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
    }
  }
}

async function resumeApprovedPlan() {
  if (!currentRun || currentRun.status !== 'ready' || planActionBusy) return;
  const runId = currentRun.run_id;
  const generation = runLoadSequence;
  planActionBusy = true;
  renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
  setPlanFeedback('승인은 저장되어 있습니다. 승인 요청을 다시 보내지 않고 실행 재개를 요청합니다.', true);
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/advance', {
      method: 'POST', headers: {Accept: 'application/json'}
    });
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRunLoad(runId, generation)) return;
    if (!response.ok || result.accepted !== true) throw new Error(apiErrorMessage(result, '실행 재개를 요청하지 못했습니다.'));
    setPlanFeedback('실행 재개가 접수되었습니다. 실제 이벤트를 확인하고 있습니다.', true);
    await refreshRun(runId, generation);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    try {
      const snapshot = await loadRunSnapshot(runId);
      if (!isCurrentRunLoad(runId, generation)) return;
      renderRun(snapshot);
    } catch {}
    if (!isCurrentRunLoad(runId, generation)) return;
    setPlanFeedback((error.message || '실행 재개 요청에 실패했습니다.') + ' 승인 상태는 유지됩니다. 실행 재개만 다시 시도할 수 있습니다.');
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      planActionBusy = false;
      if (currentRun) renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
    }
  }
}

async function submitPlanDecision(approve) {
  if (!currentRun || planActionBusy) return;
  if (currentRun.status === 'ready') {
    await resumeApprovedPlan();
    return;
  }
  if (currentRun.status !== 'awaiting_plan_approval') return;
  const target = currentRun.request?.targets?.[0] || {};
  const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  if (!currentRun.plans?.[key]) {
    setPlanFeedback('승인할 계획 데이터가 서버 응답에 없습니다. 계획을 확인할 수 없어 요청을 보내지 않았습니다.');
    return;
  }
  const comment = $('plan-reject-reason').value.trim();
  if (!approve && !comment) {
    setPlanFeedback('반려 사유를 입력해 주세요.');
    $('plan-reject-reason').focus();
    return;
  }

  const runId = currentRun.run_id;
  const generation = runLoadSequence;
  planActionBusy = true;
  renderPlanReview(currentRun, target);
  setPlanFeedback(approve ? '계획 승인 요청 중…' : '보완 사유와 함께 반려 요청 중…');
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/decisions/plan', {
      method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({decision_id: planDecisionId(currentRun, approve), actor: 'A', approve, comment, acknowledge_partial: false})
    });
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRunLoad(runId, generation)) return;
    if (!response.ok) throw new Error(apiErrorMessage(result, approve ? '계획 승인에 실패했습니다.' : '계획 반려에 실패했습니다.'));
    const snapshot = result.status ? result : await loadRunSnapshot(runId);
    if (!isCurrentRunLoad(runId, generation)) return;
    renderRun(snapshot);
    if (approve) {
      if (snapshot.status !== 'ready') throw new Error('승인 API 응답에서 승인 상태를 확인하지 못했습니다. 현재 상태를 조회한 뒤 실행 재개를 시도하세요.');
      setPlanFeedback('계획이 승인되었습니다. 실행을 재개합니다.', true);
      planActionBusy = false;
      await resumeApprovedPlan();
      return;
    }
    setRunError('계획 반려가 저장되었습니다. 실행 상태가 ' + (runStatusLabels[snapshot.status] || snapshot.status) + '로 변경되었습니다.');
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    if (approve) {
      try {
        const snapshot = await loadRunSnapshot(runId);
        if (!isCurrentRunLoad(runId, generation)) return;
        renderRun(snapshot);
        if (snapshot.status === 'ready') {
          setPlanFeedback('승인 상태를 서버에서 확인했습니다. 승인 요청은 다시 보내지 않고 실행 재개만 할 수 있습니다.', true);
        } else setPlanFeedback(error.message || '계획 승인에 실패했습니다.');
      } catch {
        if (!isCurrentRunLoad(runId, generation)) return;
        planDecisionUncertain = true;
        setPlanFeedback((error.message || '계획 승인에 실패했습니다.') + ' 서버 상태를 확인할 수 없습니다. 아래에서 상태를 다시 확인해 주세요.');
      }
    } else setPlanFeedback(error.message || '계획 반려에 실패했습니다.');
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      planActionBusy = false;
      if (currentRun) renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
    }
  }
}

$('approve-plan').addEventListener('click', () => submitPlanDecision(true));
$('reject-plan').addEventListener('click', () => submitPlanDecision(false));
$('resume-run').addEventListener('click', resumeApprovedPlan);
$('recheck-plan-status').addEventListener('click', recheckPlanStatus);
$('view-run-details').addEventListener('click', () => showRunDetails('organization'));
$('activity-guard-summary').addEventListener('click', () => showRunDetails('verification'));
$('activity-guard-summary').addEventListener('keydown', event => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    showRunDetails('verification');
  }
});
$('return-to-activity').addEventListener('click', returnToActivity);
$('review-final-button').addEventListener('click', () => openFinalReport(false));
$('view-final-report').addEventListener('click', () => openFinalReport(true));
$('approve-final').addEventListener('click', approveFinalReport);
$('reject-final').addEventListener('click', () => {
  $('final-reject-wrap').hidden = false;
  $('final-reject-comment').focus();
});
$('submit-final-reject').addEventListener('click', submitFinalRejection);
$('final-report-guard-link').addEventListener('click', () => showRunDetails('verification'));
$('recheck-final').addEventListener('click', recheckFinalStatus);
$('final-acknowledge').addEventListener('change', () => { if (currentRun) updateFinalDecisionUI(currentRun); });
document.querySelectorAll('[data-detail-tab]').forEach(button => button.addEventListener('click', () => {
  selectDetailTab(button.dataset.detailTab);
  if (button.dataset.detailTab === 'final-report' && currentRun) openFinalReport(currentRun.status === 'completed');
}));
document.querySelectorAll('[data-event-filter]').forEach(button => button.addEventListener('click', () => {
  activityFilter = button.dataset.eventFilter || 'all';
  if (currentRun) renderActivity(currentRun);
}));
$('clear-agent-selection').addEventListener('click', () => selectActivityAgent(''));
if (typeof window !== 'undefined' && window.addEventListener) window.addEventListener('resize', () => {
  if (currentRun) renderActivity(currentRun);
});
$('playback-speed').addEventListener('change', () => {
  replayIntervalMs = Math.max(250, Number($('playback-speed').value) || 1000);
  if (replayPlaying) {
    if (replayTimer) clearTimeout(replayTimer);
    replayTimer = setTimeout(advanceReplay, replayIntervalMs);
  }
});
$('playback-toggle').addEventListener('click', () => {
  if (replayPlaying) stopReplay();
  else if (replayMode) { replayPlaying = true; renderActivity(currentRun); replayTimer = setTimeout(advanceReplay, replayIntervalMs); }
  else startReplay(0);
});
$('playback-first').addEventListener('click', () => startReplay(0));
$('playback-prev').addEventListener('click', () => setReplayEvent(replayMode ? replayIndex - 1 : runEvents.length - 2));
$('playback-next').addEventListener('click', () => setReplayEvent(replayMode ? replayIndex + 1 : 0));
$('playback-live').addEventListener('click', () => { stopReplay(); replayMode = false; replayIndex = -1; lastTransferSeq = null; renderActivity(currentRun); });

function setRunError(message = '') {
  $('run-error').textContent = message;
  $('run-error').hidden = !message;
}

function isCurrentRunLoad(runId, generation) {
  return activeRunId === runId && runLoadSequence === generation;
}

function clearFinalReportPresentation(message = '보고서가 선택되면 이곳에서 확인할 수 있습니다.') {
  finalReportText = '';
  finalReportLoadedFor = '';
  finalReportLoadingFor = '';
  finalReportRenderedFor = '';
  $('final-report-content').textContent = '';
  $('final-report-content').replaceChildren(createText('p', 'report-empty', message));
  $('final-report-meta').replaceChildren();
  $('final-report-toc').replaceChildren(createText('p', 'report-empty', '목차가 만들어지면 이곳에 표시됩니다.'));
  $('final-report-sources').replaceChildren(createText('p', 'report-empty', '보고서 및 실행에 저장된 근거를 확인합니다.'));
  $('final-report-guard').replaceChildren();
  $('final-report-approval').replaceChildren();
  $('final-issues').replaceChildren();
  $('final-report-guard-link').hidden = true;
  $('final-review-state').textContent = message;
  $('final-review-state').className = 'final-review-state';
  $('final-feedback').textContent = '';
  $('final-feedback').classList.remove('is-success');
  $('approve-final').hidden = true;
  $('reject-final').hidden = true;
  $('approve-final').disabled = true;
  $('reject-final').disabled = true;
  $('submit-final-reject').disabled = true;
  $('recheck-final').hidden = true;
  $('final-reject-wrap').hidden = true;
  $('final-ack-wrap').hidden = true;
  $('final-acknowledge').checked = false;
  $('final-reject-comment').value = '';
}

function resetRunScopedState(reportWasOpen) {
  if (replayTimer) clearTimeout(replayTimer);
  replayTimer = null;
  replayMode = false;
  replayPlaying = false;
  replayIndex = -1;
  selectedAgentId = '';
  selectedReportKey = '';
  selectedReportAgentId = '';
  activityFilter = 'all';
  lastTransferSeq = null;
  runEvents = [];
  eventCursor = 0;
  currentRun = null;
  planActionBusy = false;
  planDecisionUncertain = false;
  finalActionBusy = false;
  finalDecisionUncertain = false;
  if (reportWasOpen) activeDetailTab = 'final-report';
  else if (!detailViewOpen) activeDetailTab = 'organization';
  clearFinalReportPresentation('새 실행의 보고서를 확인하고 있습니다.');
  $('plan-reject-reason').value = '';
  $('plan-feedback').textContent = '';
  $('plan-feedback').classList.remove('is-success');
  $('run-layout').hidden = true;
  $('plan-review').hidden = true;
  $('activity-main').hidden = true;
  $('run-detail-view').hidden = true;
  $('event-list').replaceChildren(createText('p', 'event-empty', '저장된 이벤트를 불러오는 중입니다.'));
  $('run-company').textContent = '실행 정보를 불러오는 중';
  $('run-id').textContent = '실행 ID';
  $('run-status').textContent = '불러오는 중';
  $('run-duration').textContent = '실행 시간 · 불러오는 중';
  setRunError('');
}

function scheduleRunPoll(runId, generation, delay) {
  if (!isCurrentRunLoad(runId, generation)) return;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = setTimeout(() => {
    if (!isCurrentRunLoad(runId, generation)) return;
    pollTimer = null;
    return refreshRun(runId, generation);
  }, delay);
}

async function showRun(runId) {
  if (!runId) return;
  if (activeRunId === runId) return refreshRun(runId, runLoadSequence);
  const reportWasOpen = detailViewOpen && activeDetailTab === 'final-report';
  activeRunId = runId;
  const generation = ++runLoadSequence;
  runRefreshSequence += 1;
  reportRequestSequence += 1;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
  resetRunScopedState(reportWasOpen);
  try { window.history?.replaceState({}, '', '?run_id=' + encodeURIComponent(runId)); } catch {}
  setScreen('progress');
  $('run-id').textContent = '실행 ID · ' + runId;
  await refreshRun(runId, generation);
}

async function refreshRun(runId, generation = runLoadSequence) {
  if (!isCurrentRunLoad(runId, generation)) return;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
  const refreshSequence = ++runRefreshSequence;
  const after = eventCursor;
  try {
    const path = '/api/office/runs/' + encodeURIComponent(runId);
    const [runResponse, eventsResponse] = await Promise.all([
      fetch(path, {headers: {Accept: 'application/json'}}),
      fetch(path + '/events?after=' + after, {headers: {Accept: 'application/json'}})
    ]);
    if (!isCurrentRunLoad(runId, generation) || refreshSequence !== runRefreshSequence) return;
    const [runData, eventData] = await Promise.all([
      runResponse.json().catch(() => ({})),
      eventsResponse.json().catch(() => ({})),
    ]);
    if (!isCurrentRunLoad(runId, generation) || refreshSequence !== runRefreshSequence) return;
    if (!runResponse.ok) throw new Error(apiErrorMessage(runData, '실행 정보를 불러오지 못했습니다.'));
    if (!eventsResponse.ok) throw new Error(apiErrorMessage(eventData, '실행 이벤트를 불러오지 못했습니다.'));
    if (runData.run_id && runData.run_id !== runId) throw new Error('요청한 실행과 다른 실행 정보가 반환되었습니다.');
    if (Array.isArray(eventData)) {
      runEvents.push(...eventData);
      if (eventData.length) eventCursor = Math.max(eventCursor, ...eventData.map(event => Number(event.seq) || 0));
    }
    setRunError('');
    renderRun(runData);
    if (!terminalStatuses.has(runData.status)) scheduleRunPoll(runId, generation, 2500);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation) || refreshSequence !== runRefreshSequence) return;
    setRunError((error.message || '실행 정보를 불러오지 못했습니다.') + ' · 잠시 후 다시 확인합니다.');
    scheduleRunPoll(runId, generation, 5000);
  }
}

const initialRunId = new URLSearchParams(window.location.search || '').get('run_id');
if (initialRunId) showRun(initialRunId);
