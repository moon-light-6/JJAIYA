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
let planActionBusy = false;
let planDecisionUncertain = false;
const planDecisionIds = new Map();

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
    renderRuns(Array.isArray(runs) ? runs : []);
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
  $('page-eyebrow').textContent = '실행 진행';
  $('page-title').textContent = '멀티에이전트 실행 진행';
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

function renderRun(run) {
  currentRun = run;
  const target = run.request?.targets?.[0] || {};
  $('run-company').textContent = target.company || '기업 정보 없음';
  $('run-target').textContent = [target.fiscal_year && target.fiscal_year + '년', target.scope === 'separate' ? '별도 재무제표' : target.scope === 'consolidated' ? '연결 재무제표' : '', target.rcept_no && '접수번호 ' + target.rcept_no].filter(Boolean).join(' · ');
  $('run-id').textContent = '실행 ID · ' + run.run_id;
  $('run-status').textContent = runStatusLabels[run.status] || run.status || '상태 정보 없음';
  const mock = run.request?.mode === 'mock';
  $('run-mode-note').hidden = !mock;
  $('run-mode-note').textContent = mock ? '모의 실행입니다. 에이전트 발화와 보고는 MockBackend가 만든 데이터이며 실제 외부 자료 조사나 모델 응답이 아닙니다.' : '';
  renderAgentStructure(run);
  renderEvents();
  renderPlanReview(run, target);
  $('topbar-title').textContent = compactRequest(run.request?.request || '실행 진행');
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
  planDecisionUncertain = false;
  return data;
}

async function recheckPlanStatus() {
  if (!currentRun || planActionBusy) return;
  planActionBusy = true;
  renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
  setPlanFeedback('서버의 최신 승인 상태를 확인 중…');
  try {
    const snapshot = await loadRunSnapshot(currentRun.run_id);
    renderRun(snapshot);
    setPlanFeedback(snapshot.status === 'ready'
      ? '계획 승인이 저장되어 있습니다. 승인 요청은 다시 보내지 않습니다.'
      : snapshot.status === 'awaiting_plan_approval'
        ? '아직 승인 대기 상태입니다. 계획을 확인한 뒤 다시 결정할 수 있습니다.'
        : '최신 실행 상태를 불러왔습니다.', true);
  } catch (error) {
    planDecisionUncertain = true;
    setPlanFeedback(error.message || '승인 상태를 확인하지 못했습니다.');
  } finally {
    planActionBusy = false;
    if (currentRun) renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
  }
}

async function resumeApprovedPlan() {
  if (!currentRun || currentRun.status !== 'ready' || planActionBusy) return;
  planActionBusy = true;
  renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
  setPlanFeedback('승인은 저장되어 있습니다. 승인 요청을 다시 보내지 않고 실행 재개를 요청합니다.', true);
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(currentRun.run_id) + '/advance', {
      method: 'POST', headers: {Accept: 'application/json'}
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok || result.accepted !== true) throw new Error(apiErrorMessage(result, '실행 재개를 요청하지 못했습니다.'));
    setPlanFeedback('실행 재개가 접수되었습니다. 실제 이벤트를 확인하고 있습니다.', true);
    await refreshRun(currentRun.run_id);
  } catch (error) {
    try {
      const snapshot = await loadRunSnapshot(currentRun.run_id);
      if (activeRunId === snapshot.run_id) renderRun(snapshot);
    } catch {}
    setPlanFeedback((error.message || '실행 재개 요청에 실패했습니다.') + ' 승인 상태는 유지됩니다. 실행 재개만 다시 시도할 수 있습니다.');
  } finally {
    planActionBusy = false;
    if (currentRun) renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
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
  planActionBusy = true;
  renderPlanReview(currentRun, target);
  setPlanFeedback(approve ? '계획 승인 요청 중…' : '보완 사유와 함께 반려 요청 중…');
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/decisions/plan', {
      method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'},
      body: JSON.stringify({decision_id: planDecisionId(currentRun, approve), actor: 'A', approve, comment, acknowledge_partial: false})
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(result, approve ? '계획 승인에 실패했습니다.' : '계획 반려에 실패했습니다.'));
    const snapshot = result.status ? result : await loadRunSnapshot(runId);
    if (activeRunId === runId) renderRun(snapshot);
    if (approve) {
      if (snapshot.status !== 'ready') throw new Error('승인 API 응답에서 승인 상태를 확인하지 못했습니다. 현재 상태를 조회한 뒤 실행 재개를 시도하세요.');
      setPlanFeedback('계획이 승인되었습니다. 실행을 재개합니다.', true);
      planActionBusy = false;
      await resumeApprovedPlan();
      return;
    }
    setRunError('계획 반려가 저장되었습니다. 실행 상태가 ' + (runStatusLabels[snapshot.status] || snapshot.status) + '로 변경되었습니다.');
  } catch (error) {
    if (approve) {
      try {
        const snapshot = await loadRunSnapshot(runId);
        if (activeRunId === runId) renderRun(snapshot);
        if (snapshot.status === 'ready') {
          setPlanFeedback('승인 상태를 서버에서 확인했습니다. 승인 요청은 다시 보내지 않고 실행 재개만 할 수 있습니다.', true);
        } else setPlanFeedback(error.message || '계획 승인에 실패했습니다.');
      } catch {
        planDecisionUncertain = true;
        setPlanFeedback((error.message || '계획 승인에 실패했습니다.') + ' 서버 상태를 확인할 수 없습니다. 아래에서 상태를 다시 확인해 주세요.');
      }
    } else setPlanFeedback(error.message || '계획 반려에 실패했습니다.');
  } finally {
    planActionBusy = false;
    if (currentRun) renderPlanReview(currentRun, currentRun.request?.targets?.[0] || {});
  }
}

$('approve-plan').addEventListener('click', () => submitPlanDecision(true));
$('reject-plan').addEventListener('click', () => submitPlanDecision(false));
$('resume-run').addEventListener('click', resumeApprovedPlan);
$('recheck-plan-status').addEventListener('click', recheckPlanStatus);

function setRunError(message = '') {
  $('run-error').textContent = message;
  $('run-error').hidden = !message;
}

async function showRun(runId) {
  if (!runId) return;
  activeRunId = runId;
  planDecisionUncertain = false;
  runEvents = [];
  eventCursor = 0;
  if (pollTimer) clearTimeout(pollTimer);
  try { window.history?.replaceState({}, '', '?run_id=' + encodeURIComponent(runId)); } catch {}
  setRunError('');
  setScreen('progress');
  $('run-company').textContent = '실행 정보를 불러오는 중';
  $('run-id').textContent = '실행 ID · ' + runId;
  $('run-status').textContent = '불러오는 중';
  $('event-list').replaceChildren(createText('p', 'event-empty', '저장된 이벤트를 불러오는 중입니다.'));
  await refreshRun(runId);
}

async function refreshRun(runId) {
  if (activeRunId !== runId) return;
  try {
    const path = '/api/office/runs/' + encodeURIComponent(runId);
    const [runResponse, eventsResponse] = await Promise.all([
      fetch(path, {headers: {Accept: 'application/json'}}),
      fetch(path + '/events?after=' + eventCursor, {headers: {Accept: 'application/json'}})
    ]);
    const runData = await runResponse.json().catch(() => ({}));
    if (!runResponse.ok) throw new Error(apiErrorMessage(runData, '실행 정보를 불러오지 못했습니다.'));
    const eventData = await eventsResponse.json().catch(() => ({}));
    if (!eventsResponse.ok) throw new Error(apiErrorMessage(eventData, '실행 이벤트를 불러오지 못했습니다.'));
    if (Array.isArray(eventData)) {
      runEvents.push(...eventData);
      if (eventData.length) eventCursor = Math.max(eventCursor, ...eventData.map(event => Number(event.seq) || 0));
    }
    setRunError('');
    renderRun(runData);
    if (!terminalStatuses.has(runData.status)) pollTimer = setTimeout(() => refreshRun(runId), 2500);
  } catch (error) {
    setRunError((error.message || '실행 정보를 불러오지 못했습니다.') + ' · 잠시 후 다시 확인합니다.');
    pollTimer = setTimeout(() => refreshRun(runId), 5000);
  }
}

const initialRunId = new URLSearchParams(window.location.search || '').get('run_id');
if (initialRunId) showRun(initialRunId);
