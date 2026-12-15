// 첫 채팅 화면은 기존 실행을 조회하고 요청 입력만 처리한다.
const $ = id => document.getElementById(id);
// 채팅 열의 상태 안내 말풍선 이름. 모델 발화가 아니라 실행 상태로 만든 안내이며, 시안의 "AI 리더" 대신 팀이 정할 때까지 이 값 하나로 바꾼다.
const AGENT_VOICE_NAME = 'JJAIYA';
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

// 아이콘: Lucide 선 아이콘(ISC 라이선스)의 도형을 그대로 옮겼다. 외부 CDN 없이 createElementNS로 그리고 색은 currentColor를 따른다.
const SVG_NS = 'http://www.w3.org/2000/svg';
const lucideIcons = {
  'panel-left-close': [['rect', {width: 18, height: 18, x: 3, y: 3, rx: 2}], ['path', {d: 'M9 3v18'}], ['path', {d: 'm16 15-3-3 3-3'}]],
  'panel-left-open': [['rect', {width: 18, height: 18, x: 3, y: 3, rx: 2}], ['path', {d: 'M9 3v18'}], ['path', {d: 'm14 9 3 3-3 3'}]],
  'panel-right': [['rect', {width: 18, height: 18, x: 3, y: 3, rx: 2}], ['path', {d: 'M15 3v18'}]],
  plus: [['path', {d: 'M5 12h14'}], ['path', {d: 'M12 5v14'}]],
  search: [['circle', {cx: 11, cy: 11, r: 8}], ['path', {d: 'm21 21-4.3-4.3'}]],
  folder: [['path', {d: 'M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z'}]],
  settings: [['path', {d: 'M20 7h-9'}], ['path', {d: 'M14 17H5'}], ['circle', {cx: 17, cy: 17, r: 3}], ['circle', {cx: 7, cy: 7, r: 3}]],
  message: [['path', {d: 'M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z'}]],
  'arrow-up': [['path', {d: 'm5 12 7-7 7 7'}], ['path', {d: 'M12 19V5'}]],
  'arrow-right': [['path', {d: 'M5 12h14'}], ['path', {d: 'm12 5 7 7-7 7'}]],
  paperclip: [['path', {d: 'm21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48'}]],
  'shield-check': [['path', {d: 'M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z'}], ['path', {d: 'm9 12 2 2 4-4'}]],
  more: [['circle', {cx: 12, cy: 12, r: 1}], ['circle', {cx: 19, cy: 12, r: 1}], ['circle', {cx: 5, cy: 12, r: 1}]],
  check: [['path', {d: 'M20 6 9 17l-5-5'}]],
  'chevron-right': [['path', {d: 'm9 18 6-6-6-6'}]],
  'chevron-left': [['path', {d: 'm15 18-6-6 6-6'}]],
  'chevron-up': [['path', {d: 'm18 15-6-6-6 6'}]],
  'chevron-down': [['path', {d: 'm6 9 6 6 6-6'}]],
  'file-text': [['path', {d: 'M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z'}], ['path', {d: 'M14 2v4a2 2 0 0 0 2 2h4'}], ['path', {d: 'M10 9H8'}], ['path', {d: 'M16 13H8'}], ['path', {d: 'M16 17H8'}]],
  'rotate-ccw': [['path', {d: 'M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8'}], ['path', {d: 'M3 3v5h5'}]],
  x: [['path', {d: 'M18 6 6 18'}], ['path', {d: 'm6 6 12 12'}]],
  sparkles: [['path', {d: 'M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z'}], ['path', {d: 'M20 3v4'}], ['path', {d: 'M22 5h-4'}], ['path', {d: 'M4 17v2'}], ['path', {d: 'M5 18H3'}]],
  alert: [['path', {d: 'm21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3'}], ['path', {d: 'M12 9v4'}], ['path', {d: 'M12 17h.01'}]],
  'circle-check': [['circle', {cx: 12, cy: 12, r: 10}], ['path', {d: 'm9 12 2 2 4-4'}]],
  clock: [['circle', {cx: 12, cy: 12, r: 10}], ['path', {d: 'M12 6v6l4 2'}]],
  download: [['path', {d: 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4'}], ['path', {d: 'm7 10 5 5 5-5'}], ['path', {d: 'M12 15V3'}]],
  users: [['path', {d: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2'}], ['circle', {cx: 9, cy: 7, r: 4}], ['path', {d: 'M22 21v-2a4 4 0 0 0-3-3.87'}], ['path', {d: 'M16 3.13a4 4 0 0 1 0 7.75'}]],
  play: [['path', {d: 'M6 3 20 12 6 21Z'}]],
  list: [['path', {d: 'M3 12h.01'}], ['path', {d: 'M3 18h.01'}], ['path', {d: 'M3 6h.01'}], ['path', {d: 'M8 12h13'}], ['path', {d: 'M8 18h13'}], ['path', {d: 'M8 6h13'}]]
};

function iconNode(name) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  const attrs = {viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true', focusable: 'false'};
  for (const [key, value] of Object.entries(attrs)) svg.setAttribute(key, value);
  for (const [tag, shapeAttrs] of lucideIcons[name] || []) {
    const shape = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(shapeAttrs)) shape.setAttribute(key, String(value));
    svg.append(shape);
  }
  return svg;
}

function iconSlot(name, className = '') {
  const slot = document.createElement('span');
  slot.className = ('icon ' + className).trim();
  slot.dataset.icon = name;
  slot.append(iconNode(name));
  return slot;
}

function setIcon(slot, name) {
  if (!slot) return;
  slot.dataset.icon = name;
  slot.replaceChildren(iconNode(name));
}

document.querySelectorAll('[data-icon]').forEach(slot => setIcon(slot, slot.dataset.icon));

// 설정(00-C)은 서버 API가 없어 이 브라우저에만 저장한다. runMode는 새 분석 조건 화면의 실행 방식 기본값이다.
// 실제 실행은 서버가 --allow-live로 켜졌을 때만 고를 수 있고, 실행마다 조건 화면에서 사람이 확인한다.
const SETTINGS_STORAGE_KEY = 'jjaiya.settings';
// 반장별 모델의 처음 기본값: 계획 DeepSeek, 재무 조사 Claude, 문서 조사 Claude, 독립 검증 DeepSeek, 보고서 작성 Claude.
const defaultSettings = Object.freeze({scope: 'consolidated', runMode: 'mock', notifyApproval: true, notifyEmail: false,
  agentModels: Object.freeze({B: 'deepseek', C: 'claude', D: 'claude', E: 'deepseek', F: 'claude'})});

function readSettings() {
  try {
    const raw = window.localStorage ? window.localStorage.getItem(SETTINGS_STORAGE_KEY) : null;
    const saved = raw ? JSON.parse(raw) : {};
    return {
      scope: saved.scope === 'separate' ? 'separate' : 'consolidated',
      runMode: saved.runMode === 'live' ? 'live' : 'mock',
      agentModels: {...defaultSettings.agentModels, ...Object.fromEntries(Object.entries(saved.agentModels || {}).filter(([id, key]) => 'BCDEF'.includes(id) && id.length === 1 && typeof key === 'string'))},
      notifyApproval: typeof saved.notifyApproval === 'boolean' ? saved.notifyApproval : defaultSettings.notifyApproval,
      notifyEmail: typeof saved.notifyEmail === 'boolean' ? saved.notifyEmail : defaultSettings.notifyEmail
    };
  } catch { return {...defaultSettings, agentModels: {...defaultSettings.agentModels}}; }
}

function writeSettings(settings) {
  try { if (window.localStorage) window.localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(settings)); } catch {}
}

let appSettings = readSettings();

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
  failed: '중단',
  interrupted: '이어하기 가능',
  action_required: '조치 필요'
};

function showMessage(message, tone = '') {
  feedback.textContent = message;
  feedback.classList.toggle('is-error', tone === 'error');
  $('composer').classList.toggle('is-error', tone === 'error');
}

// 한글 받침에 맞춰 주격 조사(이/가)를 붙인다. 라틴 문자로 끝나면 모음으로 끝나는지만 본다.
function withSubjectParticle(name) {
  const last = String(name).trim().slice(-1);
  const code = last.charCodeAt(0);
  if (code >= 0xac00 && code <= 0xd7a3) return name + ((code - 0xac00) % 28 ? '이' : '가');
  return name + (/[aeiouy]$/i.test(last) ? '가' : '이');
}

function applyAgentVoiceName() {
  const subject = withSubjectParticle(AGENT_VOICE_NAME);
  const intro = $('welcome-intro');
  intro.textContent = '';
  intro.append('요청하면 ' + subject + ' 계획을 세우고 에이전트 팀이 실행해요.', document.createElement('br'), '계획과 결과는 사람이 승인해야 완료돼요.');
  const planStep = $('how-step-plan');
  planStep.textContent = '';
  planStep.append(subject + ' 세운 계획을', document.createElement('br'), '보고 승인해요');
  document.querySelectorAll('.agent-voice-name').forEach(node => { node.textContent = AGENT_VOICE_NAME; });
}

// "서진시스템 2025 연결 재무 분석"처럼 분석 대상으로 짧은 제목을 만든다. 회사가 없으면 빈 문자열.
function targetTitle(target) {
  if (!target?.company) return '';
  const scope = target.scope === 'consolidated' ? '연결' : target.scope === 'separate' ? '별도' : '';
  return [target.company, target.fiscal_year || '', scope, '재무 분석'].filter(Boolean).join(' ');
}

function formatClockTime(value = new Date()) {
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString('ko-KR', {hour: 'numeric', minute: '2-digit'});
}

function setScreen(screen) {
  const conditionsVisible = screen === 'conditions';
  $('screen-new-chat').hidden = conditionsVisible;
  $('screen-conditions').hidden = !conditionsVisible;
  $('back-to-chat').hidden = !conditionsVisible;
  $('page-eyebrow').textContent = conditionsVisible ? '13  CHAT · ANALYSIS SCOPE' : '01  CHAT HOME';
  $('page-title').textContent = conditionsVisible ? '채팅방 · 분석 조건 확인' : '채팅 · 새 작업';
  $('topbar-title').textContent = conditionsVisible ? compactRequest(requestInput.value) : '새 채팅';
  $('topbar-title').hidden = !conditionsVisible;
  window.scrollTo(0, 0);
}

function openConditions() {
  const request = requestInput.value.trim();
  feedback.textContent = '';
  if (!request) {
    showMessage('분석할 내용을 먼저 입력해 주세요', 'error');
    requestInput.focus();
    return;
  }
  $('prompt-summary').value = request;
  setConditionNotice('');
  clearConditionErrors();
  // 조건 칸은 지금 요청 문장에서 나와야 한다. 요청이 바뀌었으면(예: 서진시스템 예시 뒤에 주성엔지니어링 입력)
  // 이전 조건을 지우고 새 요청으로 다시 찾는다. 요청이 같으면 사람이 고친 값을 그대로 둔다.
  const requestChanged = request !== conditionsRequest;
  if (requestChanged) {
    applyConditionPreset(null);
    conditionsRequest = request;
    selectedRunMode = appSettings.runMode;
  }
  renderRunMode();
  void refreshServerMode();
  $('conditions-time').textContent = formatClockTime();
  $('conditions-title').textContent = $('company').value.trim()
    ? '분석을 시작하기 전에 기준과 공시 정보를 확인할게요.\n요청에서 찾은 값을 먼저 채워 두었어요.'
    : '분석을 시작하기 전에 기준과 공시 정보를 확인할게요.\n아래 항목을 채워 주세요.';
  setScreen('conditions');
  // 같은 요청으로 돌아왔어도 아직 아무 값도 없고 사람이 손대지 않았으면(찾는 도중 뒤로 갔다 온 경우) 다시 찾는다.
  if (requestChanged || (!$('company').value.trim() && !conditionsTouched)) void resolveConditionTargets(request);
  else targetResolveVersion += 1;
  const presetTitle = targetTitle({company: $('company').value.trim(), fiscal_year: $('fiscal-year').value.trim(), scope: selectedScope});
  if (presetTitle) $('topbar-title').textContent = presetTitle;
  $('company').focus();
}

// 조사 목적을 서버의 등록된 공시 설정과 대조해 조건을 미리 채운다(POST /targets/resolve: 실행이나 외부 API 호출 없음).
// 늦게 도착한 이전 요청의 응답, 그리고 사람이 이미 고치기 시작한 조건은 덮어쓰지 않는다.
let targetResolveVersion = 0;
let conditionsTouched = false;
// 지금 조건 칸이 어떤 요청 문장에서 나왔는지(예시 카드·자동 찾기·다시 시작). 요청이 바뀌면 다시 찾는다.
let conditionsRequest = '';

async function resolveConditionTargets(prompt) {
  const version = ++targetResolveVersion;
  conditionsTouched = false;
  setConditionNotice('요청에서 분석 대상을 찾고 있어요.', 'info');
  let result;
  try {
    const response = await fetch('/api/office/targets/resolve', {
      method: 'POST', headers: {'Content-Type': 'application/json', Accept: 'application/json'}, body: JSON.stringify({request: prompt})
    });
    result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(result, '분석 대상을 찾지 못했어요.'));
  } catch {
    if (version === targetResolveVersion && !conditionsTouched) setConditionNotice('분석 대상을 자동으로 찾지 못했어요. 직접 입력해 주세요.');
    return null;
  }
  if (version !== targetResolveVersion || conditionsTouched || $('prompt-summary').value.trim() !== prompt) return null;
  const targets = Array.isArray(result?.targets) ? result.targets : [];
  if (result?.status === 'ready' && targets.length) {
    applyConditionPreset(targets[0]);
    $('conditions-title').textContent = '분석을 시작하기 전에 기준과 공시 정보를 확인할게요.\n요청에서 찾은 값을 먼저 채워 두었어요.';
    setConditionNotice(targets.length > 1
      ? '요청에서 기업 ' + targets.length + '곳을 찾았어요. 이 화면은 한 번에 한 곳만 분석해서 첫 번째 기업을 채워 두었어요.'
      : '등록된 공시 설정에서 찾은 값이에요. 확인한 뒤 시작해 주세요.', 'info');
  } else if (result?.status === 'needs_input' && Array.isArray(result.suggestions) && result.suggestions.length) {
    // 확정은 못 했지만 등록된 기업을 찾았다. 요청에 없던 연도·기준은 가정해서 채우고, 사람이 확인하게 알린다.
    const suggestion = result.suggestions[0];
    applyConditionPreset(suggestion);
    const assumed = Array.isArray(result.assumed) ? result.assumed : [];
    const scopeLabel = selectedScope === 'separate' ? '별도' : '연결';
    const filled = assumed.includes('fiscal_year') && assumed.includes('scope') ? '요청에 연도와 기준이 없어 ' + suggestion.fiscal_year + '년 · ' + scopeLabel + ' 기준으로 채웠어요.'
      : assumed.includes('fiscal_year') ? '요청에 연도가 없어 ' + suggestion.fiscal_year + '년으로 채웠어요.'
      : assumed.includes('scope') ? '요청에 기준이 없어 ' + scopeLabel + ' 기준으로 채웠어요.' : result.message || '';
    const others = result.suggestions.length > 1 ? ' 기업 ' + result.suggestions.length + '곳 중 첫 번째 기업을 채웠어요.' : '';
    $('conditions-title').textContent = '분석을 시작하기 전에 기준과 공시 정보를 확인할게요.\n요청에서 찾은 값을 먼저 채워 두었어요.';
    setConditionNotice(filled + others + (suggestion.rcept_no ? ' 맞는지 확인해 주세요.' : ' 공시 접수번호는 직접 입력해 주세요.'), 'info');
  } else {
    setConditionNotice(result?.status === 'needs_input' && result.message ? result.message : '');
  }
  return result;
}

// 조건 화면 안내. 'info'는 요청에서 찾아 채운 값 안내(파란색), 없으면 확인 요청(빨간색)으로 보인다.
function setConditionNotice(text, tone = '') {
  conditionFeedback.classList.remove('is-success', 'is-info');
  if (tone === 'info' && text) conditionFeedback.classList.add('is-info');
  conditionFeedback.textContent = text;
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
  if (!target.company) return ['회사명을 입력해 주세요.', $('company'), '회사명을 입력해 주세요'];
  if (!/^\d{8}$/.test(target.corp_code)) return ['기업 고유번호(corp_code)는 숫자 8자리여야 해요. 지금은 ' + target.corp_code.length + '자리예요.', $('corp-code'), '숫자 8자리를 입력해 주세요'];
  if (!Number.isInteger(target.fiscal_year) || target.fiscal_year < 1900 || target.fiscal_year > 2100) {
    return ['사업연도를 골라 주세요. 직접 입력할 때는 1900년부터 2100년 사이의 정수예요.', $('fiscal-year'), '1900~2100년 사이 연도를 골라 주세요'];
  }
  if (!/^\d{14}$/.test(target.rcept_no)) return ['공시 접수번호(rcept_no)는 숫자 14자리여야 해요. 지금은 ' + target.rcept_no.length + '자리예요.', $('rcept-no'), '접수번호 14자리를 입력해 주세요'];
  return null;
}

const conditionFieldIds = ['company', 'corp-code', 'fiscal-year', 'rcept-no'];

function setFieldError(id, message = '') {
  const input = $(id);
  const help = $(id + '-help');
  if (message) input.setAttribute('aria-invalid', 'true');
  else if (input.removeAttribute) input.removeAttribute('aria-invalid');
  else input.setAttribute('aria-invalid', 'false');
  const defaultHelp = help.dataset?.defaultHelp || '';
  help.textContent = message || defaultHelp;
  help.hidden = !(message || defaultHelp);
  help.classList.toggle('is-error', Boolean(message));
  const field = help.closest ? help.closest('.field') : null;
  if (field) field.classList.toggle('is-error', Boolean(message));
}

function clearConditionErrors() {
  conditionFieldIds.forEach(id => setFieldError(id));
}

conditionFieldIds.forEach(id => $(id).addEventListener('input', () => { conditionsTouched = true; setFieldError(id); }));

function apiErrorMessage(value, fallback) {
  if (Array.isArray(value?.detail)) return value.detail.map(item => item.msg).filter(Boolean).join(' · ') || fallback;
  if (typeof value?.detail === 'string') return value.detail;
  return fallback;
}

async function createAnalysis(event) {
  event.preventDefault();
  if (creatingRun) return;
  conditionFeedback.classList.remove('is-success', 'is-info');
  const target = conditionValues();
  const invalid = validateConditions(target);
  clearConditionErrors();
  if (invalid) {
    conditionFeedback.textContent = invalid[0];
    setFieldError(invalid[1].id, invalid[2]);
    invalid[1].focus();
    return;
  }

  // 실제 실행을 골랐으면 서버가 지금도 허용하는지 다시 확인한다. 화면에 보이던 방식과 달라지면 만들지 않고 다시 누르게 한다.
  if (selectedRunMode === 'live') {
    const shownMode = effectiveRunMode();
    const allowed = await refreshServerMode();
    if (!allowed) {
      selectedRunMode = 'mock';
      renderRunMode();
      conditionFeedback.textContent = '이 서버는 실제 실행이 꺼져 있어 모의 실행으로 바꿨어요. 확인한 뒤 다시 눌러 주세요.';
      return;
    }
    if (shownMode !== 'live') {
      conditionFeedback.textContent = '서버에서 실제 실행을 쓸 수 있어 기본 설정대로 실제 실행을 골랐어요. 확인한 뒤 다시 눌러 주세요.';
      return;
    }
  }
  const mode = effectiveRunMode();
  if (mode === 'live') {
    await loadModelOptions();
    const missing = agentModelsMissingKey();
    if (missing.length) {
      conditionFeedback.textContent = missingKeyMessage(missing);
      return;
    }
  }
  const payload = {request: $('prompt-summary').value.trim(), targets: [target], mode};
  if (mode === 'live') payload.agent_models = chosenAgentModels();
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
    renderRunMode();
  }
}

// ===== 실행 방식 (모의 / 실제) =====
// 서버가 --allow-live로 켜졌는지는 GET /api/office/health로 확인한다. 확인 전이나 실패하면 모의 실행만 고를 수 있다.
let serverAllowsLive = false;
let selectedRunMode = appSettings.runMode;

async function refreshServerMode() {
  let allowed = false;
  try {
    const response = await fetch('/api/office/health', {headers: {Accept: 'application/json'}});
    const health = await response.json().catch(() => ({}));
    allowed = Boolean(response.ok && health?.allow_live === true);
  } catch { allowed = false; }
  serverAllowsLive = allowed;
  renderRunMode();
  if (!$('settings-modal').hidden) renderSettingsDraft();
  return allowed;
}

function effectiveRunMode() {
  return selectedRunMode === 'live' && serverAllowsLive ? 'live' : 'mock';
}

function renderRunMode() {
  const live = effectiveRunMode() === 'live';
  $('run-mode-mock').setAttribute('aria-pressed', String(!live));
  $('run-mode-live').setAttribute('aria-pressed', String(live));
  $('run-mode-live').disabled = !serverAllowsLive;
  const help = $('run-mode-help');
  help.classList.toggle('is-warning', live);
  help.textContent = live ? '모델과 데이터 API를 불러서 비용이 발생해요. 원문 수집은 계획을 승인한 뒤에 시작해요. 반장별 모델은 설정에서 바꿔요.'
    : serverAllowsLive ? '실제 자료 조사나 모델 호출 없이 예시 데이터로 진행해요.'
    : '이 서버는 모의 실행 전용이에요. 실제 실행은 서버를 --allow-live로 켜면 고를 수 있어요.';
  if (!creatingRun) $('start-analysis').textContent = live ? '조건 확정하고 실제 실행 시작' : '조건 확정하고 분석 시작';
}

// ===== AI별 모델 (설정) =====
// 실제 실행에서 각 반장이 쓰는 모델. 설정 창에서 고르고 이 브라우저에 저장한다(settings.agentModels).
// 선택지는 서버의 configs/models.yaml에서 온다(GET /api/office/models). API 키는 값 없이 준비 여부만 받는다.
const MODEL_AGENTS = ['B', 'C', 'D', 'E', 'F'];
const MODEL_AGENT_NAMES = {B: '계획 반장', C: '재무 조사 반장', D: '문서 조사 반장', E: '독립 검증 반장', F: '보고서 작성 반장'};
const FALLBACK_AGENT_MODEL = 'gpt6';
// 서버에 목록 조회가 없거나 실패하면 이전 화면과 같은 네 공급자를 보여 준다(키 준비 여부는 모름).
const fallbackModelOptions = [
  {key: 'gpt6', label: 'GPT', model: 'gpt-6-luna', key_ready: null},
  {key: 'claude', label: 'Claude', model: '', key_ready: null},
  {key: 'gemini', label: 'Gemini', model: '', key_ready: null},
  {key: 'deepseek', label: 'DeepSeek', model: '', key_ready: null}
];
let modelOptions = fallbackModelOptions;
let modelOptionsLoaded = false;
let agentModelRowsBuilt = false;
const agentModelSelects = {};

async function loadModelOptions() {
  if (!modelOptionsLoaded) {
    try {
      const response = await fetch('/api/office/models', {headers: {Accept: 'application/json'}});
      const result = await response.json().catch(() => ({}));
      const options = Array.isArray(result?.options) ? result.options.filter(option => option && typeof option.key === 'string') : [];
      if (response.ok && options.length) {
        modelOptions = options;
        modelOptionsLoaded = true;
        agentModelRowsBuilt = false;
      }
    } catch {}
  }
  buildAgentModelRows();
  return modelOptions;
}

function modelOption(key) {
  return modelOptions.find(option => option.key === key) || null;
}

// 고른 모델이 서버 목록에 없으면 처음 기본값, 그것도 없으면 GPT(또는 첫 선택지)로 쓴다.
function agentModelFor(id, models = appSettings.agentModels) {
  for (const key of [models?.[id], defaultSettings.agentModels[id], FALLBACK_AGENT_MODEL]) if (modelOption(key)) return key;
  return modelOptions[0]?.key || FALLBACK_AGENT_MODEL;
}

function modelOptionLabel(option) {
  return [option.label, option.model].filter(Boolean).join(' · ') + (option.key_ready === false ? ' (API 키 없음)' : '');
}

function buildAgentModelRows() {
  if (agentModelRowsBuilt) { syncAgentModels(); return; }
  const rows = MODEL_AGENTS.map(id => {
    const row = createText('div', 'agent-model-row', '');
    const select = createText('select', 'field-control agent-model-select', '');
    select.id = 'agent-model-' + id;
    const label = createText('label', 'agent-model-name', MODEL_AGENT_NAMES[id]);
    label.htmlFor = select.id;
    for (const option of modelOptions) {
      const node = createText('option', '', modelOptionLabel(option));
      node.value = option.key;
      select.append(node);
    }
    agentModelSelects[id] = select;
    select.addEventListener('change', () => {
      settingsDraft.agentModels = {...settingsDraft.agentModels, [id]: select.value};
      syncAgentModels();
    });
    row.append(label, select);
    return row;
  });
  $('agent-model-list').replaceChildren(...rows);
  agentModelRowsBuilt = true;
  syncAgentModels();
}

// 고른 모델 중 서버에 API 키가 없는 것. 실제 실행이면 이대로 시작하지 않는다.
function agentModelsMissingKey(models = appSettings.agentModels) {
  return MODEL_AGENTS.map(id => ({id, option: modelOption(agentModelFor(id, models))})).filter(item => item.option?.key_ready === false);
}

function missingKeyMessage(missing) {
  const first = missing[0];
  const who = missing.map(item => MODEL_AGENT_NAMES[item.id]).join(', ');
  return who + '의 ' + first.option.label + ' 모델은 서버에 API 키가 없어요. .env에 ' + (first.option.key_env || 'API 키') + '를 넣고 서버를 다시 켜거나, 설정에서 모델을 바꿔 주세요.';
}

// 설정 창의 선택 상태를 그린다(저장 전 값은 settingsDraft에 있다).
function syncAgentModels() {
  if (!agentModelRowsBuilt) return;
  const models = settingsDraft.agentModels;
  const missing = agentModelsMissingKey(models);
  for (const id of MODEL_AGENTS) {
    const select = agentModelSelects[id];
    select.value = agentModelFor(id, models);
    select.classList.toggle('is-missing-key', missing.some(item => item.id === id));
  }
  const help = $('agent-model-help');
  help.classList.toggle('is-warning', missing.length > 0);
  help.textContent = missing.length ? missingKeyMessage(missing).replace(' 서버를 다시 켜거나, 설정에서 모델을 바꿔 주세요.', ' 서버를 다시 켜 주세요. 이대로는 실제 실행을 시작할 수 없어요.')
    : '실제 실행에서 각 반장이 쓰는 모델이에요. 모의 실행에서는 모델을 부르지 않아요';
}

function chosenAgentModels() {
  return chosenAgentModelsFrom(appSettings.agentModels);
}

function chosenAgentModelsFrom(models) {
  return Object.fromEntries(MODEL_AGENTS.map(id => [id, agentModelFor(id, models)]));
}

for (const mode of ['mock', 'live']) {
  $('run-mode-' + mode).addEventListener('click', () => {
    if (mode === 'live' && !serverAllowsLive) return;
    selectedRunMode = mode;
    renderRunMode();
  });
}

function startNewChat() {
  activeRunId = '';
  updateHistorySelection();
  selectedAgentId = '';
  activityFilter = 'all';
  if (pollTimer) clearTimeout(pollTimer);
  try { window.history?.replaceState({}, '', window.location.pathname || '/'); } catch {}
  conditionsRequest = '';
  requestInput.value = '';
  $('prompt-summary').value = '';
  $('condition-form').reset();
  $('fiscal-year').value = '';
  $('year-input-wrap').classList.remove('is-visible');
  document.querySelectorAll('.year-option').forEach(option => option.setAttribute('aria-pressed', 'false'));
  selectedScope = appSettings.scope;
  document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option.dataset.scope === selectedScope)));
  selectedRunMode = appSettings.runMode;
  renderRunMode();
  conditionFeedback.textContent = '';
  conditionFeedback.classList.remove('is-success', 'is-info');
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
    list.append(historyNotice('아직 채팅 기록이 없어요', '첫 요청을 보내면 여기에 쌓여요'));
    return;
  }

  for (const run of runs.slice(0, 8)) {
    const item = document.createElement('article');
    item.className = 'history-item t-body-14-regular';
    item.tabIndex = 0;
    item.dataset.runId = run.run_id || '';
    item.setAttribute('role', 'button');
    item.addEventListener('click', () => showRun(run.run_id));
    item.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') showRun(run.run_id); });
    const title = document.createElement('p');
    title.className = 'history-title';
    title.textContent = compactRequest(run.request) || '새 재무 분석';
    const meta = document.createElement('p');
    meta.className = 'history-meta';
    meta.textContent = (statusLabels[run.status] || '저장된 실행') + ' · ' + formatUpdatedAt(run.updated_at);
    item.title = meta.textContent;
    item.append(title, meta);
    const dot = historyDot(run.status);
    if (dot) item.append(dot);
    list.append(item);
  }
  updateHistorySelection();
}

// 사이드바 점: 진행 중이면 노랑, 실행이 멈췄으면 빨강, 완료면 없음
function historyDot(status) {
  const stopped = ['failed', 'guard_failed', 'budget_exhausted'].includes(status);
  const resumable = ['interrupted', 'action_required'].includes(status);
  if (!historyInProgressStatuses.has(status) && !stopped && !resumable) return null;
  const dot = document.createElement('span');
  dot.className = 'history-dot' + (stopped ? ' is-danger' : resumable ? ' is-warning' : '');
  dot.setAttribute('aria-label', stopped ? '중단됨' : resumable ? '이어하기 대기' : '진행 중');
  return dot;
}

// 사이드바 최근 채팅에서 진행 중으로 표시할 상태(사람 승인 대기 포함, 종료 상태 제외)
const historyInProgressStatuses = new Set(['planning', 'awaiting_plan_approval', 'ready', 'researching', 'verifying', 'writing', 'awaiting_final_approval', 'needs_revision']);

// 실행 상태가 바뀌면 사이드바 최근 채팅의 진행 중 점과 상태 설명을 맞춘다.
function syncHistoryItem(run) {
  const item = Array.from($('history-list').children || []).find(node => node.dataset?.runId === run.run_id);
  if (!item) return;
  const children = Array.from(item.children || []);
  const dot = children.find(node => String(node.className || '').includes('history-dot'));
  const next = historyDot(run.status);
  if (dot && (!next || dot.className !== next.className)) {
    if (dot.remove) dot.remove();
    else item.children = children.filter(node => node !== dot);
  }
  if (next && (!dot || dot.className !== next.className)) item.append(next);
  const meta = children.find(node => String(node.className || '').includes('history-meta'));
  if (meta) meta.textContent = (statusLabels[run.status] || '저장된 실행') + ' · ' + formatUpdatedAt(run.updated_at);
}

function updateHistorySelection() {
  for (const item of $('history-list').children || []) {
    if (item.classList) item.classList.toggle('is-selected', Boolean(activeRunId) && item.dataset?.runId === activeRunId);
  }
}

function historyNotice(title, detail, isError = false) {
  const notice = document.createElement('div');
  notice.className = 'history-empty' + (isError ? ' is-error' : '');
  notice.setAttribute('role', isError ? 'alert' : 'status');
  notice.append(createText('p', 'history-empty-title t-body-14-regular', title), createText('small', 't-caption-12-regular', detail));
  return notice;
}

// 주소에 ?run_id=를 붙이지 않는다. 링크로 ?run_id=를 받아 열었으면 연 뒤에 주소에서 지운다.
function clearRunFromAddress() {
  try { if (window.location.search) window.history?.replaceState({}, '', window.location.pathname || '/'); } catch {}
}

async function loadRecentRuns() {
  const list = $('history-list');
  try {
    const response = await fetch('/api/office/runs', {method: 'GET', headers: {Accept: 'application/json'}});
    if (!response.ok) throw new Error('최근 채팅을 불러오지 못했습니다.');
    const runs = await response.json();
    const savedRuns = Array.isArray(runs) ? runs : [];
    renderRuns(savedRuns);
    // http://127.0.0.1:8030/ 로 들어오면 항상 새 대화(00)로 시작한다. 저장된 실행은 사이드바 목록에서 연다.
  } catch {
    list.replaceChildren(historyNotice('기록을 불러오지 못했어요', '잠시 후 다시 시도해 주세요', true));
  }
}

$('new-chat').addEventListener('click', () => {
  startNewChat();
});

$('home-logo').addEventListener('click', startNewChat);

document.querySelectorAll('.quick-card').forEach(card => {
  card.addEventListener('click', () => {
    const preset = quickRequestPresets[card.dataset.requestId] || null;
    requestInput.value = preset ? preset.request : card.dataset.request || '';
    applyConditionPreset(preset);
    conditionsRequest = preset ? requestInput.value.trim() : '';
    requestInput.focus();
    showMessage('요청 문구를 입력창에 채웠습니다.');
  });
});

requestInput.addEventListener('input', () => { if (feedback.textContent) showMessage(''); });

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
  selectedScope = preset?.scope || appSettings.scope;
  document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option.dataset.scope === selectedScope)));
}

document.querySelectorAll('.year-option[data-year]').forEach(button => {
  button.addEventListener('click', () => { conditionsTouched = true; selectYearOption(button, button.dataset.year); });
});
$('custom-year').addEventListener('click', () => { conditionsTouched = true; selectYearOption($('custom-year')); });

document.querySelectorAll('.scope-option').forEach(button => {
  button.addEventListener('click', () => {
    conditionsTouched = true;
    selectedScope = button.dataset.scope;
    document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option === button)));
  });
});

$('condition-form').addEventListener('submit', createAnalysis);

$('attach-pdf').addEventListener('click', () => {
  showMessage('PDF 추가는 다음 화면에서 연결할 수 있습니다.');
});



applyAgentVoiceName();
loadRecentRuns();

const runStatusLabels = {
  planning: '계획 수립 중', awaiting_plan_approval: '계획 승인 대기', ready: '조사 시작 대기',
  researching: '자료 조사 중', verifying: '검증 중', writing: '보고서 작성 중',
  awaiting_final_approval: '최종 승인 대기', needs_revision: '보완 대기', completed: '완료',
  budget_exhausted: '실행 한도 도달', guard_failed: '검증 실패로 중단', failed: '실행 실패',
  interrupted: '실행 멈춤 · 이어하기 가능', action_required: '조치 필요 · 이어하기 대기'
};
const terminalStatuses = new Set(['completed', 'budget_exhausted', 'guard_failed', 'failed']);
// E1·E2: 실행이 멈춘 상태(검증 실패·실행 실패·실행 한도)
// 이어하기: 같은 실행에서 마지막 저장 지점부터 다시 진행할 수 있는 멈춤 상태(서버 POST /resume 대상)
const resumableStatuses = new Set(['interrupted', 'action_required']);
const stoppedStatuses = new Set(['failed', 'guard_failed', 'budget_exhausted', ...resumableStatuses]);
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
  human_question: '사람에게 질문', question_deferred: '질문 후속 처리 보류',
  token_budget_proposed: '토큰 배분안 제안', token_budget_approved: '토큰 배분안 승인', token_budget_updated: '토큰 사용량 갱신',
  contingency_allocated: '공통 예비분 보충', contingency_returned: '공통 예비분 반환', verification_reused: '독립 검토 재사용',
  additional_research_deferred: '추가 조사 보류', agent_budget_limited: '담당자 예산 부족', agent_budget_notice: '담당자 예산 알림',
  agent_context_prepared: '업무 자료 전달', retry_scheduled: '자동 재시도 예약', retry_started: '자동 재시도 시작',
  retry_succeeded: '자동 재시도 성공', retry_exhausted: '자동 재시도 한도', resume_requested: '이어하기 요청',
  resume_started: '이어하기 시작', resume_completed: '이어하기 완료', completed_task_skipped: '완료된 작업 건너뜀',
  checkpoint_saved: '실행 체크포인트 저장'
};

function createText(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.textContent = value || '';
  return element;
}

// JJAIYA 심볼(구체 + 궤도 링 + 점 4개). 모양과 움직임은 index.html의 .jj-orb 스타일이 정한다.
const ORB_PARTS = ['jj-orb-core', 'jj-orb-ring', 'jj-orb-orbit is-a', 'jj-orb-orbit is-b', 'jj-orb-dot', 'jj-orb-dot', 'jj-orb-dot', 'jj-orb-dot'];
function createOrb(className) {
  const orb = createText('span', 'jj-orb ' + className, '');
  orb.setAttribute('aria-hidden', 'true');
  orb.append(...ORB_PARTS.map(part => createText('i', part, '')));
  return orb;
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
  $('back-to-chat').hidden = true;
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
  if (event.kind === 'token_budget_proposed') return '총 ' + formatTokens(event.plan?.total_tokens) + ' 배분안';
  if (event.kind === 'token_budget_approved') return '조사 계획과 함께 승인';
  if (event.kind === 'contingency_allocated' || event.kind === 'contingency_returned') return [agentNames[event.agent_id] || event.agent_id, formatTokens(event.amount), '예비분 잔여 ' + formatTokens(event.pool_remaining)].filter(Boolean).join(' · ');
  if (event.kind === 'additional_research_deferred') return event.reason || '후속 검토 예산 부족';
  if (event.kind === 'agent_budget_limited' || event.kind === 'agent_budget_notice' || event.kind === 'agent_context_prepared') return agentNames[event.agent_id] || event.agent_id || '';
  if (event.kind === 'retry_scheduled') return '재시도 ' + (event.attempt || 1) + '회차';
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
    return run.status === 'planning' ? '전체 회의 시작' : AGENT_VOICE_NAME + ' 계획 수립';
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

// 조직도 카드 변형(시안 Agent Card): done 완료·통과, active 작업 중, approval 승인 대기, waiting 대기, blocked 차단·실패
function agentTileVariant(run, state, isHuman, active) {
  if (isHuman) return ['awaiting_plan_approval', 'awaiting_final_approval'].includes(run.status) ? 'approval' : 'waiting';
  if (/실패|failed|error/i.test(state)) return 'blocked';
  if (active || /작업 중|복구|진행|working|running/i.test(state)) return 'active';
  if (/완료|통과|보고 기록|completed|done/i.test(state)) return 'done';
  return 'waiting';
}

function agentTileLabel(variant, state, isHuman) {
  if (isHuman) return variant === 'approval' ? '승인 대기' : '사람';
  return {done: '완료', active: '작업 중', blocked: '차단'}[variant] || (state && state !== '대기' && state !== '이전 활동 없음' ? state : '대기');
}

// 검증 실패로 멈춘 단계의 담당 부서 에이전트(계획 B, 수집 C·D, 보고서 F)를 찾는다.
function stoppedAgentIds(run, events) {
  const ids = new Set();
  if (run.status !== 'guard_failed') return ids;
  const guardEvent = [...events].reverse().find(event => ['guard_exhausted', 'guard_rollback', 'guard_checked'].includes(event.kind) && event.stage);
  const departmentKey = {plan: 'planning', collection: 'research', report: 'writing'}[guardEvent?.stage];
  const department = run.organization?.departments?.[departmentKey];
  if (department) [department.leader, ...(department.members || [])].filter(Boolean).forEach(id => ids.add(id));
  return ids;
}

function shortAgentName(id) {
  return String(agentNames[id] || id).replace(/^[A-Z] · /, '');
}

function appendActivityAgent(parent, id, department, isLeader, isHuman, events, run, currentEvent) {
  if (!id) return;
  const state = statusFromEvents(id, events, run);
  const latest = [...events].reverse().find(event => eventAgentIds(event).includes(id));
  const active = Boolean(currentEvent && eventAgentIds(currentEvent).includes(id));
  const verifying = id === 'E' && currentEvent && /guard|verif|review/i.test(currentEvent.kind || '');
  const statusClass = /실패|failed|error/i.test(state) ? ' is-failed' : /완료|통과|completed|done/i.test(state) ? ' is-completed' : /작업 중|진행|working|running/i.test(state) ? ' is-working' : '';
  const stopped = !replayMode && stoppedStatuses.has(run.status);
  let variant = stopped && stoppedAgentIds(run, events).has(id) ? 'blocked' : agentTileVariant(run, state, isHuman, active && !stopped);
  // 실행이 멈춘 뒤에는 하던 업무를 "작업 중"으로 보이지 않게 "멈춤"(대기 톤)으로 바꾼다.
  const stateLabel = stopped && variant === 'active' ? '멈춤' : state;
  if (stopped && variant === 'active') variant = 'waiting';
  const card = createText('article', 'activity-agent' + (isHuman ? ' is-human' : '') + statusClass + (verifying ? ' is-verifying' : '') + (active ? ' is-active' : '') + (selectedAgentId === id ? ' is-selected' : ''), '');
  card.dataset.tile = variant;
  card.dataset.agentId = id;
  card.setAttribute('role', 'button');
  card.setAttribute('tabindex', '0');
  card.setAttribute('aria-pressed', String(selectedAgentId === id));
  card.addEventListener('click', () => selectActivityAgent(id));
  card.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); selectActivityAgent(id); }
  });
  const head = createText('div', 'activity-agent-head', '');
  const circle = createText('span', 'agent-node-circle', id);
  circle.dataset.agentId = id;
  circle.setAttribute('aria-hidden', 'true');
  head.append(createText('strong', '', shortAgentName(id)));
  const status = createText('span', 'activity-agent-status', agentTileLabel(variant, stateLabel, isHuman));
  head.replaceChildren(circle, head.children[0], status);
  card.setAttribute('aria-label', [agentNames[id] || id, department, agentTileLabel(variant, stateLabel, isHuman)].filter(Boolean).join(' · '));
  card.append(head, createText('p', 'activity-agent-role', agentRoles[id] || (isLeader ? '부서 반장' : '구성원 역할 정보 없음')));
  const taskEvent = [...events].reverse().find(event => (event.agent_id === id || event.assignees?.includes(id)) && (event.work || event.task_id));
  if (taskEvent) card.append(createText('p', 'activity-agent-task', taskEvent.work || reportTaskLabel(taskEvent.task_id)));
  if (latest?.kind === 'agent_message' && latest.message?.speech) card.append(createText('p', 'activity-agent-quote', '“' + latest.message.speech + '”'));
  else if (latest && ['human_message', 'human_question', 'question_deferred'].includes(latest.kind) && latest.text) card.append(createText('p', 'activity-agent-quote', '전달 · ' + latest.text));
  parent.append(card);
}

// 현재 차단 이슈: 저장된 현재 검증 결과(없으면 최신 Guard 기록)에서 같은 이슈(guardIssueSignature)는 한 번만 센다.
// 활동 KPI와 E1 배너가 이 함수 하나로 세므로 두 숫자는 항상 같다. records는 같은 이슈가 기록된 횟수다.
function blockingIssueSummary(run, events, live = false) {
  const useCurrent = (live || !replayMode) && run.verification?.issues?.length;
  const issues = useCurrent ? run.verification.issues
    : (() => { const latest = guardChecksForView(run, events).at(-1); return latest ? guardIssueRows(latest).map(row => row.issue) : []; })();
  const summary = new Map();
  for (const issue of issues.filter(item => item.severity === 'blocking')) {
    const signature = guardIssueSignature(issue);
    if (summary.has(signature)) summary.get(signature).records += 1;
    else summary.set(signature, {issue, records: 1});
  }
  return [...summary.values()];
}

function activeGuardBlockingCount(run, events) {
  return blockingIssueSummary(run, events).length;
}

function renderActivityKpis(run, events, currentGroup) {
  const blocking = activeGuardBlockingCount(run, events);
  if (!replayMode && stoppedStatuses.has(run.status)) {
    const retries = events.filter(event => event.kind === 'guard_rollback').length;
    $('kpi-stage-label').textContent = '완료한 단계';
    $('kpi-stage').textContent = Math.max((currentGroup || 1) - 1, 0) + '/' + runStageGroups.length;
    $('kpi-agents-label').textContent = '차단 이슈';
    $('kpi-agents').textContent = String(blocking);
    $('kpi-agents').className = 't-number-24-bold' + (blocking ? ' is-danger' : '');
    $('kpi-agents-unit').textContent = '건';
    $('kpi-guard-label').textContent = '재시도';
    $('kpi-guard').textContent = String(retries);
    $('kpi-guard').className = 't-number-24-bold' + (retries ? ' is-warning' : '');
    $('kpi-guard-unit').textContent = '회';
    return;
  }
  $('kpi-stage-label').textContent = '진행 단계';
  $('kpi-stage').textContent = (currentGroup || 0) + '/' + runStageGroups.length;
  const tiles = collectActivityTiles();
  $('kpi-agents-label').textContent = '완료한 에이전트';
  $('kpi-agents').textContent = tiles.filter(tile => tile.dataset?.tile === 'done').length + '/' + tiles.length;
  $('kpi-agents').className = 't-number-24-bold';
  $('kpi-agents-unit').textContent = '명';
  $('kpi-guard-label').textContent = 'Guard 차단 이슈';
  $('kpi-guard').textContent = String(blocking);
  $('kpi-guard').className = 't-number-24-bold ' + (blocking ? 'is-danger' : 'is-success');
  $('kpi-guard-unit').textContent = '건';
}

function collectActivityTiles(node = $('agent-canvas'), result = []) {
  for (const child of node.children || []) {
    if (String(child.className || '').split(/\s+/).includes('activity-agent')) result.push(child);
    collectActivityTiles(child, result);
  }
  return result;
}

const tileLegend = [
  ['done', '완료 · 통과', 'var(--color-status-success)'],
  ['active', '작업 중', 'var(--color-accent-yellow)'],
  ['approval', '승인 대기', 'var(--color-status-warning)'],
  ['blocked', '차단 · 실패', 'var(--color-status-danger)'],
  ['waiting', '대기', 'var(--color-border-strong)']
];

// 다음에 일어날 일을 상태로만 안내한다(모델 발화가 아님).
function nextStepHint(run) {
  return {
    researching: 'C·D 조사가 끝나면 E가 독립 검증해요',
    verifying: 'E 검증이 끝나면 F가 보고서를 써요',
    writing: 'F가 보고서를 마치면 A에게 승인 요청이 가요',
    awaiting_final_approval: 'A가 최종 보고서를 승인하면 완료돼요',
    needs_revision: 'F가 새 초안을 쓰면 다시 검증하고 승인을 요청해요'
  }[run.status] || '';
}

function renderOrgSummary(run, structure, canvas) {
  const tiles = collectActivityTiles(canvas);
  const legend = $('org-legend');
  legend.replaceChildren();
  if (tiles.length) {
    legend.append(createText('span', '', '상태 요약'));
    for (const [variant, label, color] of tileLegend) {
      const count = tiles.filter(tile => tile.dataset?.tile === variant).length;
      if (!count || (variant === 'waiting' && tiles.length === count)) continue;
      const row = createText('span', 'legend-row', label + ' ');
      row.setAttribute('style', '--legend-color:' + color);
      row.append(createText('b', '', String(count)));
      legend.append(row);
    }
    const hint = nextStepHint(run);
    if (hint) legend.append(createText('span', 'legend-note', hint));
  }
  // 시안 배치: 부서 4개 중 두 번째에만 구성원이 있으면 범례를 오른쪽 아래 빈 칸에 둔다.
  const sideLegend = structure.departments.length === 4 && structure.departments.every((department, index) => (department.members.length > 0) === (index === 1));
  $('org-card').classList.toggle('has-side-legend', sideLegend);
  const active = tiles.filter(tile => tile.dataset?.tile === 'active').map(tile => tile.dataset.agentId);
  const badge = $('org-active-badge');
  if (!replayMode && stoppedStatuses.has(run.status)) {
    if (resumableStatuses.has(run.status)) setBadge(badge, '멈춤', 'warning');
    else setBadge(badge, run.status === 'budget_exhausted' ? '한도 도달' : '중단됨', run.status === 'budget_exhausted' ? 'warning' : 'danger');
    badge.hidden = false;
    return;
  }
  badge.className = 'badge';
  badge.hidden = !active.length;
  badge.textContent = active.length ? active.join('·') + ' 작업 중' : '';
}

function elapsedLabel(from, to) {
  const start = Date.parse(from || '');
  const end = Date.parse(to || '');
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '';
  const seconds = Math.round((end - start) / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  return (hours ? hours + ':' + String(minutes).padStart(2, '0') : String(minutes).padStart(2, '0')) + ':' + String(rest).padStart(2, '0');
}

function renderTimelineLabels(events, currentEvent) {
  const first = runEvents[0]?.created_at;
  $('timeline-start').textContent = first ? '00:00' : '';
  $('timeline-end').textContent = elapsedLabel(first, runEvents.at(-1)?.created_at);
  $('timeline-current').textContent = currentEvent
    ? (replayMode ? '재생 · ' : '지금 · ') + '#' + (currentEvent.seq || events.length) + ' ' + (eventLabels[currentEvent.kind] || currentEvent.kind || '실행 이벤트')
    : '';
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

// 서랍 뒤 막의 위치를 워크스페이스 칸에 맞춘다. 사이드바 접기·창 크기 변경으로 칸이 움직이면 다시 잰다.
function placeAgentScrim() {
  const scrim = $('agent-detail-scrim');
  if (!scrim || scrim.hidden || !scrim.style) return;
  const rect = $('workspace').getBoundingClientRect?.();
  if (!rect) return;
  Object.assign(scrim.style, {left: rect.left + 'px', top: rect.top + 'px', width: rect.width + 'px', height: rect.height + 'px', right: 'auto', bottom: 'auto'});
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
  // 서랍이 열리면 워크스페이스 칸만 반투명 막과 블러로 덮어 서랍을 앞으로 띄운다. 사이드바와 채팅은 그대로 둔다.
  $('agent-detail-scrim').hidden = !selectedAgentId;
  placeAgentScrim();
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
  $('agent-detail-title').textContent = shortAgentName(id);
  $('agent-detail-avatar').textContent = id;
  $('agent-detail-role').textContent = role;
  $('agent-detail-status').textContent = state || '기록 없음';
  const tile = collectActivityTiles().find(node => node.dataset?.agentId === id);
  const tone = {done: 'badge-success', approval: 'badge-warning', blocked: 'badge-danger', waiting: 'badge-neutral'}[tile?.dataset?.tile] || '';
  $('agent-detail-status').className = ('badge ' + tone).trim();
  const lastEvent = recentEvents.at(-1);
  $('agent-detail-last').textContent = lastEvent ? '마지막 활동 ' + eventTime(lastEvent) : '';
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
  renderOrgSummary(run, structure, canvas);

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
  document.querySelectorAll('[data-event-filter]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.eventFilter === activityFilter));
    const scoped = events.filter(event => !selectedAgentId || eventAgentIds(event).includes(selectedAgentId));
    button.dataset.count = String(button.dataset.eventFilter === 'all' ? scoped.length : scoped.filter(event => eventCategory(event) === button.dataset.eventFilter).length);
  });

  const timeline = $('event-timeline');
  timeline.replaceChildren();
  runEvents.forEach((event, index) => {
    const category = eventCategory(event);
    const guard = category === 'verification' && /guard/.test(String(event.kind || '').toLowerCase());
    const current = replayMode ? index === replayIndex : index === runEvents.length - 1;
    const currentIndex = replayMode ? replayIndex : runEvents.length - 1;
    const marker = createText('button', 'timeline-event' + (current ? ' is-current' : index < currentIndex ? ' is-past' : '') + (guard ? ' is-guard' : '') + (category === 'approval' ? ' is-approval' : ''), '');
    marker.type = 'button';
    const markerLabel = '#' + (event.seq || index + 1) + ' ' + (eventLabels[event.kind] || event.kind) + ' · ' + eventTime(event);
    marker.setAttribute('aria-label', markerLabel);
    marker.setAttribute('aria-current', current ? 'step' : 'false');
    marker.title = markerLabel;
    marker.addEventListener('click', () => setReplayEvent(index));
    timeline.append(marker);
  });
  // 라이브에서는 가장 최근 이벤트가 보이도록 기록의 끝을 표시한다.
  if (!replayMode) timeline.scrollLeft = timeline.scrollWidth;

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
  $('activity-caption').textContent = replayMode ? '저장된 이벤트를 순서대로 재생하고 있어요. 실제 실행은 다시 호출하지 않아요.'
    : currentGroup ? runStageGroups.length + '단계 중 ' + currentGroup + '단계 · ' + runStageGroups[currentGroup - 1].name + ' · 서버에 저장된 이벤트 기준' : '서버에 저장된 이벤트를 기준으로 보여 줘요';
  if (!replayMode && stoppedStatuses.has(run.status)) {
    $('current-stage-title').textContent = run.status === 'budget_exhausted' ? '실행 한도에 도달했어요' : run.status === 'interrupted' ? '실행이 멈췄어요' : run.status === 'action_required' ? '조치가 필요해요' : '실행이 중단됐어요';
    const elapsed = elapsedLabel(runEvents[0]?.created_at, runEvents.at(-1)?.created_at);
    $('activity-caption').textContent = (currentGroup ? String(currentGroup).padStart(2, '0') + ' ' + runStageGroups[currentGroup - 1].name + ' 단계에서 멈췄어요' : '실행이 멈췄어요') + (elapsed ? ' · ' + elapsed : '');
  }
  renderActivityKpis(run, events, currentGroup);
  renderTimelineLabels(events, currentEvent);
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
    $('playback-toggle').title = replayPlaying ? '일시정지' : '재생';
    $('playback-toggle').classList.toggle('is-playing', replayPlaying);
    $('playback-replay').setAttribute('aria-pressed', String(replayMode));
    $('playback-live').setAttribute('aria-pressed', String(!replayMode));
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

// 워크스페이스 상단 탭: 활동 · 가드 검증(검증 섹션) · 보고서(최종 승인 섹션) · 로그(하위 탭 7개)
let workspaceTab = 'activity';
let lastLogTab = 'events';

function workspaceModeForDetail(tab) {
  return tab === 'verification' ? 'guard' : tab === 'final-report' ? 'report' : 'log';
}

function showRunDetails(tab = activeDetailTab, mode = workspaceModeForDetail(tab)) {
  if (!currentRun) return;
  detailViewOpen = true;
  workspaceTab = mode;
  if (mode === 'log') lastLogTab = tab;
  $('activity-main').hidden = true;
  $('plan-skeleton').hidden = true;
  $('run-detail-view').hidden = false;
  selectDetailTab(tab);
  syncWorkspaceTabs();
  window.scrollTo(0, 0);
}

function reportTabAvailable(run = currentRun) {
  return Boolean(run && ['awaiting_final_approval', 'completed'].includes(run.status));
}

function syncWorkspaceTabs() {
  const current = detailViewOpen ? workspaceTab : 'activity';
  for (const tab of ['activity', 'guard', 'report', 'log']) $('ws-tab-' + tab).setAttribute('aria-selected', String(tab === current));
  $('ws-tab-report').disabled = !reportTabAvailable();
  $('run-detail-view').dataset.mode = current;
  const titles = {
    log: ['실행 기록', '저장된 이벤트 ' + runEvents.length + '건 · 시간순'],
    guard: ['Guard 검증', 'Python 규칙 검사와 E 독립 검토 결과를 함께 보여 줘요'],
    report: ['보고서', currentRun?.status === 'completed' ? '최종 승인된 보고서예요' : '최종 승인 전 초안이에요']
  };
  const [title, subtitle] = titles[current] || titles.log;
  $('run-detail-title').textContent = title;
  $('run-detail-subtitle').textContent = subtitle;
  syncDownloadButton();
  if (currentRun && ['awaiting_final_approval', 'completed'].includes(currentRun.status)) updateFinalDecisionUI(currentRun);
}

function openWorkspaceTab(tab) {
  if (!currentRun) return;
  if (tab === 'activity') returnToActivity();
  else if (tab === 'guard') showRunDetails('verification', 'guard');
  else if (tab === 'report') { if (reportTabAvailable()) openFinalReport(currentRun.status === 'completed'); }
  else showRunDetails(lastLogTab, 'log');
}

function returnToActivity() {
  detailViewOpen = false;
  workspaceTab = 'activity';
  $('run-detail-view').hidden = true;
  $('activity-main').hidden = Boolean(currentRun && ['awaiting_plan_approval', 'ready', 'planning'].includes(currentRun.status));
  $('plan-skeleton').hidden = currentRun?.status !== 'planning';
  syncWorkspaceTabs();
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
  $('approve-final').hidden = final || run.status !== 'awaiting_final_approval' || finalDecisionUncertain;
  $('reject-final').hidden = final || run.status !== 'awaiting_final_approval' || finalDecisionUncertain;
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
  const draftReviewed = finalDraftReviewed(run);
  const issueList = $('final-issues');
  issueList.replaceChildren();
  for (const issue of issues) issueList.append(finalIssueRow(issue));
  // 05-D: 최종 승인 결과를 모르면 승인·보완 요청·확인 체크를 숨기고 "서버에서 다시 확인"만 보인다.
  $('final-ack-wrap').hidden = run.status !== 'awaiting_final_approval' || !acknowledge || finalDecisionUncertain;
  $('approve-final').hidden = run.status !== 'awaiting_final_approval' || finalDecisionUncertain;
  $('approve-final').disabled = finalActionBusy || finalDecisionUncertain || blocking || !draftReviewed || (acknowledge && !$('final-acknowledge').checked);
  $('reject-final').hidden = run.status !== 'awaiting_final_approval' || finalDecisionUncertain;
  $('reject-final').disabled = finalActionBusy || finalDecisionUncertain || !draftReviewed;
  $('submit-final-reject').disabled = finalActionBusy || finalDecisionUncertain || !draftReviewed;
  if (run.status !== 'awaiting_final_approval' || finalDecisionUncertain) $('final-reject-wrap').hidden = true;
  $('recheck-final').hidden = !finalDecisionUncertain;
  $('final-review-state').textContent = run.status === 'completed' ? '완료 상태 · 최종 보고서' : run.status === 'needs_revision' ? '보완 대기 · 새 초안 작성 필요' : run.status === 'awaiting_final_approval' ? blocking ? '차단 수준 검증 이슈 · 승인 불가' : acknowledge ? '검증 이슈 확인 및 인지가 필요합니다.' : '최종 승인 대기' : runStatusLabels[run.status] || run.status || '상태 정보 없음';
  renderFinalCard(run);
  syncDownloadButton();
}

function syncDownloadButton() {
  const current = detailViewOpen ? workspaceTab : 'activity';
  $('workspace-download').hidden = !(current === 'report' && finalReportText.trim() && finalReportLoadedFor && finalReportRenderedFor === finalReportLoadedFor);
}

function finalDraftReviewed(run) {
  const draftKey = run.run_id + ':draft';
  return detailViewOpen && activeDetailTab === 'final-report' &&
    finalReportLoadedFor === draftKey && finalReportRenderedFor === draftKey &&
    finalReportLoadingFor !== draftKey && Boolean(finalReportText.trim());
}

function finalIssueRow(issue) {
  const blocking = issue.severity === 'blocking';
  const row = createText('div', 'list-row ' + (blocking ? 'is-danger' : 'is-warning'), '');
  const lead = createText('span', 'list-row-lead', '');
  lead.append(iconSlot(blocking ? 'x' : 'alert'));
  const text = createText('div', 'list-row-text', '');
  text.append(createText('p', 'list-row-title', issue.code || issue.category || (blocking ? '차단 이슈' : '비차단 경고')),
    createText('p', 'list-row-meta', [issue.detail || issue.message, blocking ? '차단' : '경고'].filter(Boolean).join(' · ')));
  row.append(lead, text);
  return row;
}

// 채팅 최종 승인 카드(03·05·05-B·05-D)와 완료 카드(06). 상태·검증 결과·사람 입력으로만 문구를 정한다.
function renderFinalCard(run) {
  const awaiting = run.status === 'awaiting_final_approval';
  $('chat-final-card').hidden = !awaiting;
  $('chat-done-card').hidden = run.status !== 'completed';
  $('done-card-time').textContent = formatClockTime(latestEventTime(['human_decision']) || run.updated_at);
  if (!awaiting) return;
  const issues = run.verification?.issues || [];
  const blockingCount = issues.filter(issue => issue.severity === 'blocking').length;
  const reviewed = finalDraftReviewed(run);
  const rejecting = !$('final-reject-wrap').hidden && !finalDecisionUncertain;
  let badge = ['승인 요청', ''];
  let title = '최종 보고서를 승인할까요?';
  let body = 'Guard 검증 결과와 함께 초안이 준비됐어요.\n보고서를 확인한 뒤 승인해 주세요.';
  if (finalDecisionUncertain) {
    badge = ['확인 필요', 'warning'];
    title = '최종 승인 결과를 확인하지 못했어요';
    body = '응답이 늦어 승인이 저장됐는지 알 수 없어요.\n다시 확인해도 중복으로 승인되지 않아요.';
  } else if (rejecting) {
    badge = ['보완 요청 작성', 'danger'];
    title = '어떤 부분을 보완할까요?';
    body = 'F가 요청을 반영해 새 초안을 써요.\n그동안 실행 상태는 보완 대기로 바뀌어요.';
  } else if (blockingCount) {
    badge = ['승인 불가', 'danger'];
    title = '차단 이슈가 남아 있어요';
    body = '차단 이슈 ' + blockingCount + '건을 해결해야 승인할 수 있어요.\n보완을 요청해 주세요.';
  } else if (issues.length) {
    badge = ['확인 필요', 'warning'];
    title = '남은 경고를 확인해 주세요';
    body = '차단 이슈는 없어요.\n비차단 경고 ' + issues.length + '건은 보고서에 표시돼요.';
  }
  setBadge($('final-card-badge'), badge[0], badge[1]);
  $('final-card-title').textContent = title;
  $('final-card-body').textContent = body;
  $('final-card-time').textContent = formatClockTime(latestEventTime(['approval_requested']) || run.updated_at);
  $('final-issues').hidden = finalDecisionUncertain || rejecting || !issues.length;
  $('final-card-hint').hidden = reviewed || finalDecisionUncertain || rejecting;
  $('final-open-row').hidden = reviewed || finalDecisionUncertain || rejecting;
  $('chat-final-card').classList.toggle('is-rejecting', rejecting);
  $('final-reject-count').textContent = String($('final-reject-comment').value || '').length + ' / 4000';
}

// 보고서는 PDF로 받는다. 서버가 저장된 Markdown을 PDF로 바꿔 주고, Markdown 원본은 실행 폴더에 저장만 한다.
let pdfDownloadBusy = false;

function pdfFeedback(message) {
  if (currentRun?.status === 'completed') $('done-feedback').textContent = message;
  else setRunError(message);
}

async function downloadReportPdf(final = currentRun?.status === 'completed') {
  const run = currentRun;
  if (!run || pdfDownloadBusy) return false;
  pdfDownloadBusy = true;
  $('download-report-pdf').disabled = true;
  $('workspace-download').disabled = true;
  pdfFeedback('PDF를 만들고 있어요.');
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(run.run_id) + '/report.pdf?final=' + (final ? 'true' : 'false'), {headers: {Accept: 'application/pdf'}});
    if (!response.ok) throw new Error(apiErrorMessage(await response.json().catch(() => ({})), 'PDF를 만들지 못했어요.'));
    const blob = await response.blob();
    if (typeof URL === 'undefined' || !URL.createObjectURL || !document.body) throw new Error('이 브라우저에서는 파일을 내려받을 수 없어요.');
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = runChatTitle(run).replace(/[\\/:*?"<>|]/g, '_') + (final ? '' : ' (초안)') + '.pdf';
    document.body.append(link);
    link.click();
    link.remove?.();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    pdfFeedback('');
    return true;
  } catch (error) {
    pdfFeedback(error.message || 'PDF를 만들지 못했어요.');
    return false;
  } finally {
    pdfDownloadBusy = false;
    $('download-report-pdf').disabled = false;
    $('workspace-download').disabled = false;
  }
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
    if (currentRun?.status === 'needs_revision' && !finalDecisionUncertain) await requestRewrite(runId, generation);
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
  $('run-mode-banner').hidden = !mock;
  $('run-mode-note').hidden = !mock;
  $('run-mode-note').textContent = mock ? '저장된 발화와 보고는 모의 데이터예요. 실제 자료 조사나 모델 응답이 아니에요.' : '';
  renderChatHeader(run);
  renderChat(run);
  renderRewriteCard(run);
  renderRecoveryCard(run);
  syncHistoryItem(run);
  updateSampleBadge(run);
  renderAgentStructure(run);
  renderEvents();
  renderReports(run);
  renderPlanReview(run, target);
  const planVisible = ['awaiting_plan_approval', 'ready'].includes(run.status);
  const planningVisible = run.status === 'planning' && !detailViewOpen;
  $('plan-skeleton').hidden = !planningVisible;
  $('activity-main').hidden = planVisible || planningVisible || detailViewOpen;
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
      $('activity-main').hidden = ['awaiting_plan_approval', 'ready', 'planning'].includes(run.status);
      $('plan-skeleton').hidden = run.status !== 'planning';
    } else {
      const reportKey = run.run_id + ':' + (final ? 'final' : 'draft');
      if (finalReportLoadedFor !== reportKey && finalReportLoadingFor !== reportKey) void openFinalReport(final);
    }
  }
  syncWorkspaceTabs();
}

function formatRunDuration(run) {
  const start = Date.parse(run.started_at || run.created_at || '');
  if (!Number.isFinite(start)) return '정보 없음';
  const terminal = terminalStatuses.has(run.status) || stoppedStatuses.has(run.status) || run.status === 'awaiting_final_approval';
  const storedEnd = Date.parse(run.updated_at || '');
  const end = terminal && Number.isFinite(storedEnd) ? storedEnd : Date.now();
  const totalSeconds = Math.max(0, Math.floor((end - start) / 1000));
  const hours = String(Math.floor(totalSeconds / 3600)).padStart(2, '0');
  const minutes = String(Math.floor(totalSeconds % 3600 / 60)).padStart(2, '0');
  const seconds = String(totalSeconds % 60).padStart(2, '0');
  return hours + ':' + minutes + ':' + seconds;
}

function appendPlanList(list, values, className = 'badge badge-neutral no-dot') {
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
  // 결정 버튼은 채팅 승인 카드로 옮겼다. 카드는 옛 부모(#plan-review)와 같은 조건에서만 보인다.
  $('chat-plan-card').hidden = !visible;
  $('run-layout').hidden = visible;
  $('plan-review-state').textContent = isAwaiting ? '계획 승인 대기' : '승인 완료 · 실행 재개 대기';
  // 02-D: 승인 결과를 모르면 결정 버튼을 숨기고 "서버에서 다시 확인"만 보인다. 다시 확인해 결과를 알면 원래 조건으로 돌아간다.
  $('plan-decision-actions').hidden = !isAwaiting || planDecisionUncertain;
  $('plan-resume-actions').hidden = !isApprovedReady;
  $('plan-recheck-actions').hidden = !planDecisionUncertain;
  $('approve-plan').disabled = planActionBusy;
  $('reject-plan').disabled = planActionBusy || planDecisionUncertain;
  $('resume-run').disabled = planActionBusy;
  if (!isAwaiting) planRejectOpen = false;
  renderPlanCard(run);
  if (!visible) return;

  const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  const plan = run.plans?.[key] || null;
  $('plan-review-title').textContent = isAwaiting ? '계획을 검토해 주세요' : '승인한 계획이에요';
  $('plan-review-subtitle').textContent = isAwaiting ? 'B · 계획 반장이 세운 계획이에요. 승인하기 전에는 실행되지 않아요.' : 'B · 계획 반장이 세운 계획이에요. 실행을 재개하면 이 계획대로 진행해요.';
  $('plan-ready-banner').hidden = !isApprovedReady;
  $('plan-unavailable').hidden = Boolean(plan);
  $('plan-objective').textContent = plan?.objective || '';
  const focus = [...(plan?.years || []).map(year => '분석 연도 ' + year), ...(plan?.scope ? [plan.scope === 'consolidated' ? '연결 기준' : '별도 기준'] : []), ...(plan?.focus || [])];
  $('plan-focus-section').hidden = focus.length === 0;
  appendPlanList($('plan-focus'), focus);

  const topics = $('plan-topics');
  topics.replaceChildren();
  (plan?.subtopics || []).forEach((topic, index) => {
    const row = createText('article', 'topic-row', '');
    const text = createText('div', 'topic-text', '');
    text.append(createText('p', 'topic-title', [topic.title, topic.id && '(' + topic.id + ')'].filter(Boolean).join(' ')));
    for (const question of topic.questions || []) text.append(createText('p', 'topic-question', question));
    const metrics = createText('div', 'metric-list', '');
    for (const metric of [...(topic.metrics || []), ...(topic.db_items || []), ...(topic.db_ratios || []), ...(topic.account_items || [])]) {
      metrics.append(createText('span', 'metric-chip', metric));
    }
    row.append(createText('span', 'topic-number', String(index + 1).padStart(2, '0')), text);
    if (metrics.children.length) row.append(metrics);
    topics.append(row);
  });
  $('plan-topics-count').textContent = topics.children.length ? topics.children.length + '개' : '';

  const departments = $('plan-departments');
  departments.replaceChildren();
  const departmentData = run.organization?.departments || {};
  for (const [keyName, department] of Object.entries(departmentData)) {
    const card = createText('article', 'dept-card', '');
    const members = (department.members || []).filter(Boolean);
    card.append(createText('strong', '', department.name || keyName));
    card.append(createText('p', 'dept-lead', [department.leader ? '책임 ' + department.leader : '', members.length ? '구성원 ' + members.join(', ') : ''].filter(Boolean).join(' · ')));
    card.append(createText('p', 'dept-desc', agentRoles[department.leader] || '조직 역할 정보 없음'));
    card.title = [department.leader, ...members].map(id => (agentNames[id] || id) + ' · ' + (agentRoles[id] || '조직 역할 정보 없음')).join('\n');
    departments.append(card);
  }
  if (!departments.children.length) departments.append(createText('p', 'empty-state', '저장된 조직 배정 정보가 없어요'));

  renderPlanBudget(run);

  const notes = [...(plan?.notes || [])];
  $('plan-notes-section').hidden = notes.length === 0;
  appendPlanList($('plan-notes'), notes);
  const canApprove = isAwaiting && Boolean(plan) && !planActionBusy && !planDecisionUncertain;
  $('approve-plan').disabled = !canApprove;
  $('reject-plan').disabled = !isAwaiting || planActionBusy || planDecisionUncertain;
  $('plan-reject-open').disabled = !isAwaiting || planActionBusy || planDecisionUncertain;
  $('plan-feedback').classList.remove('is-success');
}

function formatTokens(value) {
  return Number(value || 0).toLocaleString('ko-KR') + '토큰';
}

// B의 토큰 배분안. 계획을 승인하면 이 배분안도 함께 승인되므로, 승인 전에 계획 검토 화면에서 보여 준다.
function renderPlanBudget(run) {
  const budget = run.token_budget;
  $('plan-budget-section').hidden = !budget;
  if (!budget) return;
  const usage = run.usage || {};
  $('plan-budget-source').textContent = budget.proposed_by === 'B' ? 'B · 계획 반장 제안' : '임시 배분 · B의 제안 준비 중';
  const contingencyLeft = usage.contingency_tokens ?? budget.contingency_tokens;
  $('plan-budget-summary').textContent = '총 ' + formatTokens(budget.total_tokens) + ' · 공통 예비분 ' + formatTokens(budget.contingency_tokens) +
    (Number(contingencyLeft) !== Number(budget.contingency_tokens) ? ' (현재 잔여 ' + formatTokens(contingencyLeft) + ')' : '');
  const list = $('plan-budget-list');
  list.replaceChildren();
  for (const [id, allocation] of Object.entries(budget.allocations || {})) {
    const row = createText('div', 'budget-row', '');
    const who = createText('div', 'budget-who', '');
    who.append(createText('span', 'budget-agent', agentNames[id] || id));
    if (allocation?.reason) who.append(createText('span', 'budget-reason', allocation.reason));
    row.append(who, createText('span', 'budget-amount', formatTokens(allocation?.tokens)));
    list.append(row);
  }
  $('plan-budget-reserve').textContent = 'E 최종 검증 보호분 ' + formatTokens(budget.final_verification_tokens) + ' (E 배정액에 포함)' +
    (budget.final_review_tokens ? ' · 그중 마지막 의미 검토 Guard 보호분 ' + formatTokens(budget.final_review_tokens) : '');
  $('plan-budget-rationale').textContent = budget.rationale || '';
  $('plan-budget-rationale').hidden = !budget.rationale;
}

// 채팅 승인 카드(02 · 02-B · 02-C · 02-D)의 배지·제목·본문. 상태와 사람의 반려 입력 여부로만 정한다.
let planRejectOpen = false;

function setBadge(element, label, tone = '') {
  element.textContent = label;
  element.className = ('badge ' + (tone ? 'badge-' + tone : '')).trim();
}

function renderPlanCard(run) {
  const isApprovedReady = run.status === 'ready';
  let badge = ['승인 필요', ''];
  let title = '이 계획으로 진행할까요?';
  let body = run.token_budget ? '승인하면 이 계획과 토큰 배분안(총 ' + formatTokens(run.token_budget.total_tokens) + ')을 함께 승인해요.\n승인하기 전에는 어떤 에이전트도 실행하지 않아요.'
    : '승인하기 전에는 어떤 에이전트도 실행하지 않아요.';
  if (planDecisionUncertain) {
    badge = ['확인 필요', 'warning'];
    title = '승인 결과를 확인하지 못했어요';
    body = '응답이 늦어 승인이 저장됐는지 알 수 없어요.\n다시 확인해도 중복으로 승인되지 않아요.';
  } else if (isApprovedReady) {
    badge = ['계획 승인 완료', 'success'];
    title = '승인한 계획으로 시작할까요?';
    body = '승인은 저장됐어요.\n실행을 재개하면 C·D·E·F가 바로 시작해요.';
  } else if (planRejectOpen) {
    badge = ['반려 사유 작성', 'danger'];
    title = '어떤 점을 고칠까요?';
    body = '반려 사유를 남기면 B가 계획을 다시 세워요.';
  }
  setBadge($('plan-card-badge'), badge[0], badge[1]);
  $('plan-card-title').textContent = title;
  $('plan-card-body').textContent = body;
  $('plan-card-time').textContent = formatClockTime(latestEventTime(['approval_requested', 'human_decision']) || run.updated_at || run.created_at);
  $('plan-decision-actions').classList.toggle('is-rejecting', planRejectOpen && run.status === 'awaiting_plan_approval');
  updateRejectCounter();
  renderChatHeader(run);
}

function updateRejectCounter() {
  $('plan-reject-count').textContent = String($('plan-reject-reason').value || '').length + ' / 4000';
}

function setPlanRejectOpen(open) {
  planRejectOpen = Boolean(open);
  if (currentRun) {
    renderPlanCard(currentRun);
    renderChat(currentRun);
  }
  if (planRejectOpen) {
    $('plan-reject-reason').focus();
    $('chat-plan-card').scrollIntoView?.({block: 'nearest'});
  }
}

function latestEventTime(kinds) {
  for (const event of [...runEvents].reverse()) if (kinds.includes(event.kind) && event.created_at) return event.created_at;
  return '';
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

// ===== 반려·보완 요청 뒤 다시 작성 시작 =====
// 계획 승인 뒤 resumeApprovedPlan()처럼, 반려(planning)·보완 요청(needs_revision)이 저장된 것을 확인한 뒤에만 /advance를 부른다.
// 결정은 다시 보내지 않으며, 결과를 모르는 상태에서는 부르지 않는다.
let rewriteBusy = false;
let rewriteFailedFor = '';
const rewriteAcceptedFor = new Set();

function rewriteKey(run) {
  return run.run_id + ':' + (run.revision || 0);
}

function rewriteNeeded(run) {
  if (!run || !['planning', 'needs_revision'].includes(run.status) || planDecisionUncertain || finalDecisionUncertain || rewriteBusy) return false;
  const key = rewriteKey(run);
  if (rewriteFailedFor === key) return true;
  // 새로고침: 마지막 기록이 사람의 반려 결정이고 그 뒤 진행 기록이 없으면 다시 작성이 시작되지 않은 것이다.
  const last = runEvents.at(-1);
  return last?.kind === 'human_decision' && last.approve === false && !rewriteAcceptedFor.has(key);
}

function renderRewriteCard(run) {
  const show = rewriteNeeded(run);
  $('chat-rewrite-card').hidden = !show;
  $('rewrite-run').disabled = rewriteBusy;
  if (!show) return;
  const plan = run.status === 'planning';
  const failed = rewriteFailedFor === rewriteKey(run);
  $('rewrite-card-title').textContent = failed ? (plan ? '계획 다시 작성을 시작하지 못했어요' : '새 초안 작성을 시작하지 못했어요') : (plan ? '계획 다시 작성을 기다리고 있어요' : '새 초안 작성을 기다리고 있어요');
  $('rewrite-card-body').textContent = (plan ? '반려 사유는 저장됐어요. 시작하면 B가 계획을 다시 세워요.' : '보완 요청은 저장됐어요. 시작하면 F가 새 초안을 써요.') + '\n결정은 다시 보내지 않아요.';
}

async function requestRewrite(runId = currentRun?.run_id, generation = runLoadSequence) {
  const run = currentRun;
  if (!run || run.run_id !== runId || rewriteBusy) return;
  if (!['planning', 'needs_revision'].includes(run.status) || planDecisionUncertain || finalDecisionUncertain) return;
  const key = rewriteKey(run);
  rewriteBusy = true;
  rewriteFailedFor = '';
  $('rewrite-feedback').textContent = '';
  renderRewriteCard(run);
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/advance', {method: 'POST', headers: {Accept: 'application/json'}});
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRunLoad(runId, generation)) return;
    if (!response.ok || result.accepted !== true) throw new Error(apiErrorMessage(result, '다시 작성을 시작하지 못했어요.'));
    rewriteAcceptedFor.add(key);
    rewriteBusy = false;
    await refreshRun(runId, generation);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    rewriteFailedFor = key;
    $('rewrite-feedback').textContent = (error.message || '다시 작성을 시작하지 못했어요.') + ' 다시 작성만 다시 요청할 수 있어요.';
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      rewriteBusy = false;
      if (currentRun) { renderRewriteCard(currentRun); renderChat(currentRun); }
    }
  }
}

// E1·E2와 이어하기 카드. 이어하기 상태에서는 "다시 시작" 대신 같은 실행의 "이어하기"를 둔다.
let resumeBusy = false;
let resumeAcceptedKey = '';

function resumeKey(run) {
  return run.run_id + ':' + (run.updated_at || '');
}

function renderRecoveryCard(run) {
  const show = stoppedStatuses.has(run.status);
  $('chat-recovery-card').hidden = !show;
  if (!show) return;
  const resumable = resumableStatuses.has(run.status);
  $('recovery-resume').hidden = !resumable;
  // 이어하기가 접수된 뒤 서버 상태가 바뀌기 전까지는 같은 요청을 다시 보내지 않는다.
  $('recovery-resume').disabled = resumeBusy || resumeAcceptedKey === resumeKey(run);
  $('recovery-restart').hidden = resumable;
  $('recovery-card-body').textContent = !resumable ? '실행 기록에서 멈춘 원인을 보거나,\n조건을 바꿔 새로 시작할 수 있어요.'
    : run.status === 'action_required' ? '원인을 해결한 뒤 같은 실행에서 이어할 수 있어요.\n이미 끝난 작업은 다시 하지 않아요.'
    : '마지막 저장 지점부터 이어할 수 있어요.\n이미 끝난 작업은 다시 하지 않아요.';
  if (!resumable) $('recovery-feedback').textContent = '';
}

async function resumeInterruptedRun() {
  const run = currentRun;
  if (!run || !resumableStatuses.has(run.status) || resumeBusy || resumeAcceptedKey === resumeKey(run)) return;
  const runId = run.run_id;
  const generation = runLoadSequence;
  resumeBusy = true;
  $('recovery-feedback').textContent = '이어하기를 요청하고 있어요.';
  renderRecoveryCard(run);
  try {
    const response = await fetch('/api/office/runs/' + encodeURIComponent(runId) + '/resume', {method: 'POST', headers: {Accept: 'application/json'}});
    const result = await response.json().catch(() => ({}));
    if (!isCurrentRunLoad(runId, generation)) return;
    if (!response.ok || result.accepted !== true) throw new Error(apiErrorMessage(result, '이어하기를 요청하지 못했어요.'));
    resumeAcceptedKey = resumeKey(run);
    $('recovery-feedback').textContent = '이어하기가 접수됐어요. 저장된 지점부터 다시 진행해요.';
    resumeBusy = false;
    await refreshRun(runId, generation);
  } catch (error) {
    if (!isCurrentRunLoad(runId, generation)) return;
    $('recovery-feedback').textContent = (error.message || '이어하기를 요청하지 못했어요.') + ' 다시 누를 수 있어요.';
  } finally {
    if (isCurrentRunLoad(runId, generation)) {
      resumeBusy = false;
      if (currentRun) renderRecoveryCard(currentRun);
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
  if (planDecisionUncertain) return;
  const target = currentRun.request?.targets?.[0] || {};
  const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  if (!currentRun.plans?.[key]) {
    setPlanFeedback('승인할 계획 데이터가 서버 응답에 없습니다. 계획을 확인할 수 없어 요청을 보내지 않았습니다.');
    return;
  }
  const comment = $('plan-reject-reason').value.trim();
  if (!approve && !comment) {
    setPlanFeedback('반려 사유를 입력해 주세요.');
    setPlanRejectOpen(true);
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
    planRejectOpen = false;
    $('plan-reject-reason').value = '';
    if (snapshot.status === 'planning' && !planDecisionUncertain) {
      planActionBusy = false;
      await requestRewrite(runId, generation);
    }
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
$('rewrite-run').addEventListener('click', () => requestRewrite());
$('recovery-open-logs').addEventListener('click', () => showRunDetails('events', 'log'));
$('recovery-resume').addEventListener('click', () => resumeInterruptedRun());
$('recovery-restart').addEventListener('click', () => {
  // 같은 요청과 조건을 채운 01 화면을 연다. 새 실행은 사람이 "조건 확정하고 분석 시작"을 눌러야 만들어진다.
  const run = currentRun;
  if (!run) return;
  const target = run.request?.targets?.[0] || {};
  startNewChat();
  requestInput.value = run.request?.request || '';
  applyConditionPreset({company: target.company, corp_code: target.corp_code, fiscal_year: target.fiscal_year, scope: target.scope, rcept_no: target.rcept_no});
  conditionsRequest = requestInput.value.trim();
  selectedRunMode = run.request?.mode === 'live' ? 'live' : 'mock';
  openConditions();
});
$('plan-reject-open').addEventListener('click', () => setPlanRejectOpen(true));
$('plan-reject-cancel').addEventListener('click', () => { setPlanRejectOpen(false); setPlanFeedback(''); });
$('plan-reject-reason').addEventListener('input', updateRejectCounter);
$('chat-composer').addEventListener('submit', event => event.preventDefault());
$('chat-history-toggle').addEventListener('click', () => { chatHistoryExpanded = !chatHistoryExpanded; if (currentRun) renderChat(currentRun); });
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
  if (currentRun) renderFinalCard(currentRun);
  $('final-reject-comment').focus();
});
$('final-reject-cancel').addEventListener('click', () => {
  $('final-reject-wrap').hidden = true;
  $('final-feedback').textContent = '';
  if (currentRun) renderFinalCard(currentRun);
});
$('final-reject-comment').addEventListener('input', () => { if (currentRun) renderFinalCard(currentRun); });
$('final-open-report').addEventListener('click', () => { if (currentRun) openFinalReport(false); });
$('done-open-report').addEventListener('click', () => { if (currentRun) openFinalReport(true); });
$('download-report-pdf').addEventListener('click', () => downloadReportPdf(true));
$('workspace-download').addEventListener('click', () => downloadReportPdf(finalReportLoadedFor === (currentRun?.run_id + ':final')));
$('submit-final-reject').addEventListener('click', submitFinalRejection);
$('final-report-guard-link').addEventListener('click', () => showRunDetails('verification'));
$('recheck-final').addEventListener('click', recheckFinalStatus);
$('final-acknowledge').addEventListener('change', () => { if (currentRun) updateFinalDecisionUI(currentRun); });
document.querySelectorAll('[data-detail-tab]').forEach(button => button.addEventListener('click', () => {
  selectDetailTab(button.dataset.detailTab);
  if (button.dataset.detailTab === 'final-report' && currentRun) openFinalReport(currentRun.status === 'completed');
  // 로그 탭 안의 하위 탭은 로그 탭에 머문다.
  workspaceTab = 'log';
  lastLogTab = button.dataset.detailTab;
  syncWorkspaceTabs();
}));
for (const tab of ['activity', 'guard', 'report', 'log']) $('ws-tab-' + tab).addEventListener('click', () => openWorkspaceTab(tab));
$('workspace-refresh').addEventListener('click', () => (activeRunId ? refreshRun(activeRunId, runLoadSequence) : undefined));
document.querySelectorAll('[data-event-filter]').forEach(button => button.addEventListener('click', () => {
  activityFilter = button.dataset.eventFilter || 'all';
  if (currentRun) renderActivity(currentRun);
}));
$('clear-agent-selection').addEventListener('click', () => selectActivityAgent(''));
$('agent-detail-scrim').addEventListener('click', () => selectActivityAgent(''));
if (typeof ResizeObserver === 'function') new ResizeObserver(() => placeAgentScrim()).observe($('workspace'));
if (typeof window.addEventListener === 'function') window.addEventListener('resize', () => placeAgentScrim());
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
$('playback-replay').addEventListener('click', () => { if (!replayMode) startReplay(0); });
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
  $('chat-plan-card').hidden = true;
  $('plan-skeleton').hidden = true;
  planRejectOpen = false;
  chatHistoryExpanded = false;
  rewriteBusy = false;
  rewriteFailedFor = '';
  $('chat-rewrite-card').hidden = true;
  $('chat-recovery-card').hidden = true;
  resumeBusy = false;
  resumeAcceptedKey = '';
  $('recovery-feedback').textContent = '';
  $('rewrite-feedback').textContent = '';
  $('chat-final-card').hidden = true;
  $('chat-done-card').hidden = true;
  $('plan-decision-actions').classList.remove('is-rejecting');
  $('chat-messages').replaceChildren();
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
  // 주소창은 http://127.0.0.1:8030/ 그대로 둔다(?run_id=를 붙이지 않는다).
  clearRunFromAddress();
  setScreen('progress');
  updateHistorySelection();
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

// ===== 채팅 열 헤더 · 예시 데이터 배지 =====
function runChatTitle(run) {
  return targetTitle(run.request?.targets?.[0] || {}) || compactRequest(run.request?.request) || '재무 분석';
}

function runStatusTone(status) {
  if (status === 'completed') return 'is-success';
  if (status === 'failed' || status === 'guard_failed') return 'is-danger';
  if (['awaiting_plan_approval', 'awaiting_final_approval', 'budget_exhausted', 'needs_revision', 'interrupted', 'action_required'].includes(status)) return 'is-warning';
  return '';
}

function runAgentCount(run) {
  const ids = new Set(['A']);
  for (const department of Object.values(run.organization?.departments || {})) {
    if (department?.leader) ids.add(department.leader);
    for (const member of department?.members || []) ids.add(member);
  }
  return ids.size;
}

function renderChatHeader(run) {
  $('chat-title').textContent = runChatTitle(run);
  let text = [runStatusLabels[run.status] || run.status || '상태 확인 중', '에이전트 ' + runAgentCount(run) + '명'].join(' · ');
  let tone = runStatusTone(run.status);
  if (run.status === 'awaiting_plan_approval' && planDecisionUncertain) [text, tone] = ['승인 상태 확인 필요', 'is-warning'];
  else if (run.status === 'ready') [text, tone] = ['계획 승인 완료 · 실행 재개 대기', 'is-success'];
  $('chat-status-text').textContent = text;
  $('chat-status-dot').className = ('status-dot ' + tone).trim();
}

// ===== 채팅 열 (renderChat) =====
// 채팅 열은 run 데이터로만 만든다. 상태 안내 말풍선은 실행 상태로 만든 안내 문구이며 모델이 한 말이 아니다.
// 사용자 입력과 모델이 쓴 글이 들어갈 수 있으므로 innerHTML을 쓰지 않고 createElement·textContent로만 그린다.
const chatStageSteps = [
  {title: '전체 회의', meta: 'B가 업무 범위를 정리해요', doneMeta: 'B가 업무 범위를 정리했어요'},
  {title: '부서별 실행', meta: 'C·D가 조사하고 E가 독립 검증해요', doneMeta: 'C·D가 조사하고 E가 독립 검증했어요'},
  {title: '중간 회의', meta: 'Guard가 결과를 비교하고 검증해요', doneMeta: 'Guard가 결과를 비교하고 검증했어요'},
  {title: '결과 생성 및 승인', meta: 'F가 보고서를 쓰고 A가 승인해요', doneMeta: 'F가 보고서를 쓰고 A가 승인했어요'}
];

function chatUserMessage(text) {
  const row = createText('div', 'msg-user', '');
  row.append(createText('p', 'msg-user-bubble', text));
  return row;
}

function chatAgentMessage(time, text, extras = []) {
  const message = createText('div', 'msg-agent', '');
  const header = createText('div', 'msg-agent-header', '');
  // 대화 기록에는 여러 개가 보이므로 멈춘 심볼을 쓴다.
  const avatar = createOrb('msg-agent-avatar is-compact is-still');
  header.append(avatar, createText('span', 'msg-agent-name', AGENT_VOICE_NAME), createText('span', 'msg-agent-time', formatClockTime(time)));
  message.append(header, createText('p', 'msg-agent-text', text), ...extras);
  return message;
}

function chatTypingPanel(label) {
  const panel = createText('div', 'typing-panel', '');
  panel.setAttribute('role', 'status');
  panel.append(createOrb('is-compact is-busy'), createText('span', '', label));
  return panel;
}

function chatPlanStep(index, step, state) {
  const row = createText('div', 'plan-step is-' + state, '');
  const marker = createText('span', 'plan-step-index', state === 'done' ? '' : String(index + 1));
  if (state === 'done') marker.append(iconSlot('check'));
  const text = createText('div', 'plan-step-text', '');
  text.append(createText('p', 'plan-step-title', step.title), createText('p', 'plan-step-meta', state === 'done' ? step.doneMeta : step.meta));
  row.append(marker, text);
  return row;
}

// doneCount개 단계는 완료, currentIndex 단계는 진행 중(-1이면 없음), 나머지는 대기로 그린다.
function chatPlanPanel(run, doneCount, currentIndex = doneCount) {
  const panel = createText('section', 'chat-panel', '');
  const header = createText('div', 'chat-panel-header', '');
  header.append(createText('strong', '', '실행 계획'), createText('span', '', chatStageSteps.length + '단계 · 에이전트 ' + Math.max(runAgentCount(run) - 1, 0) + '명'));
  panel.append(header);
  chatStageSteps.forEach((step, index) => panel.append(chatPlanStep(index, step, index < doneCount ? 'done' : index === currentIndex ? 'current' : 'waiting')));
  return panel;
}

function chatProgressPanel(currentGroup, doneGroups) {
  const panel = createText('section', 'chat-panel chat-progress', '');
  panel.setAttribute('aria-label', '진행 단계');
  const header = createText('div', 'chat-panel-header', '');
  const label = currentGroup ? runStageGroups[currentGroup - 1].name : '진행 단계';
  header.append(createText('strong', '', label), createText('span', '', Math.max(currentGroup, doneGroups) + ' / ' + runStageGroups.length + ' 단계'));
  const bars = createText('div', 'progress-bars', '');
  runStageGroups.forEach((group, index) => {
    const state = index < doneGroups ? 'is-done' : index === currentGroup - 1 ? 'is-current' : '';
    bars.append(createText('span', ('progress-segment ' + state).trim(), ''));
  });
  panel.append(header, bars);
  return panel;
}

function eventRouteLabel(event) {
  const route = eventRoute(event);
  if (route) {
    const to = Array.isArray(route.to) ? route.to.map(id => shortAgentName(id)).join(', ') : shortAgentName(route.to);
    return shortAgentName(route.from) + ' → ' + to;
  }
  const actor = event.agent_id || event.actor || event.from;
  return actor ? shortAgentName(actor) : '';
}

const chatLogIcons = {task: 'users', report: 'file-text', verification: 'shield-check', approval: 'circle-check'};

function chatLogRow(event) {
  const failed = /failed|exhausted|stopped/.test(String(event.kind || '')) || (event.kind === 'guard_checked' && event.passed === false);
  const row = createText('div', 'list-row' + (failed ? ' is-danger' : ''), '');
  const lead = createText('span', 'list-row-lead', '');
  lead.append(iconSlot(failed ? 'x' : chatLogIcons[eventCategory(event)] || 'list'));
  const text = createText('div', 'list-row-text', '');
  const meta = [eventRouteLabel(event), eventSpeech(event) || eventDescription(event)].filter(Boolean).join(' · ');
  text.append(createText('p', 'list-row-title', eventLabels[event.kind] || event.kind || '실행 이벤트'), createText('p', 'list-row-meta', meta || '표시할 내용이 없는 이벤트예요'));
  row.append(lead, text, createText('span', 'list-row-trail', elapsedLabel(runEvents[0]?.created_at, event.created_at) || eventTime(event)));
  return row;
}

function chatLogPanel() {
  const panel = createText('section', 'chat-panel chat-log', '');
  const header = createText('div', 'chat-panel-header', '');
  const all = createText('button', 'chat-log-all', '전체 ' + runEvents.length + '건');
  all.type = 'button';
  all.append(iconSlot('chevron-right', 'icon-14'));
  all.addEventListener('click', () => showRunDetails('events'));
  header.append(createText('strong', '', '실행 로그'), all);
  panel.append(header);
  const recent = runEvents.slice(-3);
  if (!recent.length) panel.append(createText('p', 'empty-state', '아직 저장된 이벤트가 없어요'));
  for (const event of recent) panel.append(chatLogRow(event));
  return panel;
}

function chatStatusText(run) {
  switch (run.status) {
    case 'planning': return rewriteNeeded(run) ? '반려 사유를 받았어요. 다시 작성을 시작하면 B가 계획을 다시 세워요.' : (run.revision || 1) > 1 ? '반려 사유를 반영해 B가 계획을 다시 세우고 있어요.\n끝나면 여기서 검토를 요청할게요.' : '조건을 확인했어요. B가 계획을 세우고 있어요.\n끝나면 여기서 검토를 요청할게요.';
    case 'awaiting_plan_approval':
    case 'ready': return '요청을 확인했어요. 아래 계획으로 진행할게요.\n승인하면 에이전트 팀이 바로 시작해요.';
    case 'researching': return '계획 승인 후 부서별 실행을 시작했어요. 지금은 C·D가 재무 수치와 문서 근거를 조사하고 있어요.';
    case 'verifying': return '조사 결과가 모였어요. 지금은 E가 Python 규칙 검사와 독립 검토로 결과를 검증하고 있어요.';
    case 'writing': return '계획 승인 후 부서별 실행을 마쳤어요. 지금은 F가 검증된 근거로 최종 보고서를 쓰고 있어요.';
    default: return '지금 상태는 ' + (runStatusLabels[run.status] || run.status || '확인 중') + '이에요.';
  }
}

let chatHistoryExpanded = false;

function latestFinalRejection(run) {
  return Object.values(run.decisions || {}).filter(decision => decision?.stage === 'final' && decision.approve === false && decision.comment).at(-1) || null;
}

function chatRevisionPanel(run) {
  const panel = createText('section', 'chat-panel', '');
  const header = createText('div', 'chat-panel-header', '');
  header.append(createText('strong', '', '보완 진행'));
  panel.append(header);
  const received = latestEventTime(['human_decision']);
  const steps = [
    {title: '보완 요청 접수', meta: '', doneMeta: [formatClockTime(received), '사유 1건'].filter(Boolean).join(' · ')},
    {title: '새 초안 작성', meta: 'F가 보완 내용을 반영하고 있어요', doneMeta: ''},
    {title: '다시 검증하고 승인 요청', meta: 'Guard 재검증 후 알려 드릴게요', doneMeta: ''}
  ];
  steps.forEach((step, index) => panel.append(chatPlanStep(index, step, index === 0 ? 'done' : index === 1 ? 'current' : 'waiting')));
  return panel;
}

function chatEvidencePanel(run) {
  const rows = reportEvidenceRows(run).slice(0, 4);
  if (!rows.length) return null;
  const panel = createText('section', 'chat-panel chat-evidence', '');
  const header = createText('div', 'chat-panel-header', '');
  header.append(createText('strong', '', '근거 자료'));
  panel.append(header);
  rows.forEach((row, index) => {
    const button = createText('button', 'evidence-row', '');
    button.type = 'button';
    button.title = row.id;
    const text = createText('span', 'list-row-text', '');
    text.append(createText('span', 'list-row-title', row.source || row.id), createText('span', 'list-row-meta', row.location || row.text || ''));
    button.append(createText('span', 'evidence-chip', 'S' + (index + 1)), text, iconSlot('chevron-right'));
    button.addEventListener('click', () => openFinalReport(run.status === 'completed'));
    panel.append(button);
  });
  return panel;
}

function chatStoppedText(run) {
  if (run.status === 'interrupted') return '실행이 중간에 멈췄어요.\n마지막 저장 지점부터 이어할 수 있어요.';
  if (run.status === 'action_required') return '실행을 이어가려면 조치가 필요해요.\n원인을 해결한 뒤 이어하기를 눌러 주세요.';
  if (run.status === 'budget_exhausted') return '정해 둔 실행 한도에 도달해 실행을 멈췄어요.\n여기까지의 결과는 저장돼 있어요.';
  if (run.status === 'guard_failed') {
    const retries = runEvents.filter(event => event.kind === 'guard_rollback').length;
    return '결과가 Guard 검증을 통과하지 못해 실행을 멈췄어요.' + (retries ? '\n재시도 ' + retries + '회를 모두 썼어요.' : '');
  }
  return '부서 업무를 실행하다 멈췄어요.\n여기까지의 기록은 저장돼 있어요.';
}

// 이어하기 배너에 붙이는 저장 지점 정보. 서버가 저장한 단계·작업·재시도 기록만 쓴다.
function resumeDetails(run) {
  const task = run.error?.task || run.current_task || {};
  const retries = Object.values(run.retry_counts || {}).reduce((sum, count) => sum + Number(count || 0), 0);
  const lastDone = (run.completed_tasks || []).at(-1);
  return [
    (run.error?.stage || run.current_stage) && '멈춘 단계 ' + (run.error?.stage || run.current_stage),
    (task.actor || task.department) && '담당 ' + (agentNames[task.actor] || task.actor || task.department),
    lastDone && '마지막 완료 작업 ' + lastDone,
    retries ? '자동 재시도 ' + retries + '회' : ''
  ].filter(Boolean);
}

// 중단 배너: 서버가 저장한 오류 메시지와 남은 차단 이슈만 보여 준다.
function chatStoppedBanner(run) {
  const budget = run.status === 'budget_exhausted';
  const resumable = resumableStatuses.has(run.status);
  const banner = createText('div', 'banner ' + (budget || resumable ? 'banner-warning' : 'banner-danger'), '');
  banner.setAttribute('role', 'alert');
  const copy = createText('div', 'banner-copy', '');
  const byCode = new Map();
  for (const {issue, records} of blockingIssueSummary(run, runEvents, true)) {
    const code = issue.code || issue.category || '차단 이슈';
    const entry = byCode.get(code) || {count: 0, records: 0};
    entry.count += 1;
    entry.records += records;
    byCode.set(code, entry);
  }
  const codes = [...byCode.entries()].map(([code, {count, records}]) => code + ' ' + count + '건' + (records > count ? ' (' + records + '회 기록)' : '')).join(' · ');
  const title = budget ? '실행 한도에 도달했어요' : run.status === 'guard_failed' ? '검증 실패로 중단됐어요' : run.status === 'interrupted' ? '실행이 멈췄어요' : run.status === 'action_required' ? '조치가 필요해요' : '실행이 중단됐어요';
  copy.append(createText('p', 'banner-title', title), createText('p', 'banner-body', [codes, run.error?.message, ...(resumable ? resumeDetails(run) : [])].filter(Boolean).join(' · ') || '자세한 원인은 실행 기록에서 확인할 수 있어요.'));
  banner.append(iconSlot('alert'), copy);
  return banner;
}

function renderChat(run) {
  const nodes = [];
  const requestText = run.request?.request || '';
  if (requestText) nodes.push(chatUserMessage(requestText));
  const extras = [];
  let time = latestEventTime(['request_received']) || run.created_at;
  const waitingRewrite = run.status === 'planning' && rewriteNeeded(run);
  if (run.status === 'planning' && !waitingRewrite) extras.push(chatTypingPanel('계획 수립 중이에요'));
  if (run.status === 'awaiting_plan_approval' || run.status === 'ready') {
    // 전체 회의(1단계)에서 B가 계획을 세웠으므로 1단계만 완료로 표시하고 나머지는 대기다.
    time = latestEventTime(['approval_requested']) || run.updated_at || time;
    // 02-B: 반려 사유를 쓰는 동안에는 시안처럼 계획 단계 패널을 접어 승인 카드에 자리를 준다.
    if (!(planRejectOpen && run.status === 'awaiting_plan_approval')) extras.push(chatPlanPanel(run, 1, -1));
  }
  const finalStage = ['awaiting_final_approval', 'needs_revision', 'completed'].includes(run.status) || stoppedStatuses.has(run.status);
  if (finalStage) {
    // 04·05·06·E1·E2: 앞선 대화(요청과 실행 진행)는 "이전 대화" 알약 뒤로 접는다.
    const stopped = stoppedStatuses.has(run.status);
    // 계획 승인 기록이 있을 때만 "부서별 실행을 진행했어요" 요약을 둔다(계획 단계에서 멈춘 실행은 요약 없음).
    const planApproved = runEvents.some(event => event.kind === 'human_decision' && event.stage === 'plan' && event.approve === true) || ['ready', 'researching', 'verifying', 'writing', 'awaiting_final_approval', 'needs_revision', 'completed'].includes(run.status);
    const earlier = stopped && !planApproved ? [] : stopped ? [chatAgentMessage(runEvents.find(event => event.kind === 'task_started')?.created_at || time, '계획 승인 후 부서별 실행을 진행했어요.', [chatProgressPanel(stageGroupFromStatus(run.status) || runStageGroup(run, runEvents), Math.max((runStageGroup(run, runEvents) || 1) - 1, 0))])] : [...nodes, chatAgentMessage(runEvents.find(event => event.kind === 'task_started')?.created_at || time, '계획 승인 후 부서별 실행을 진행했어요.', [chatProgressPanel(4, run.status === 'completed' ? 4 : 3)])];
    const toggle = $('chat-history-toggle');
    toggle.hidden = !earlier.length;
    toggle.setAttribute('aria-expanded', String(chatHistoryExpanded));
    $('chat-history-label').textContent = chatHistoryExpanded ? '이전 대화 접기' : '이전 대화 ' + earlier.length + '건';
    nodes.length = 0;
    if (chatHistoryExpanded) nodes.push(...earlier);
    if (stoppedStatuses.has(run.status)) {
      if (requestText) nodes.push(chatUserMessage(requestText));
      nodes.push(chatAgentMessage(latestEventTime(['execution_stopped']) || run.updated_at, chatStoppedText(run)), chatStoppedBanner(run));
    } else if (run.status === 'needs_revision') {
      const rejection = latestFinalRejection(run);
      if (rejection) nodes.push(chatUserMessage(rejection.comment));
      nodes.push(chatAgentMessage(latestEventTime(['human_decision']) || run.updated_at, '보완 요청을 받았어요. F가 새 초안을 쓰고 있어요.\n끝나면 다시 승인을 요청할게요.', [chatRevisionPanel(run)]));
    } else if (run.status === 'completed') {
      const evidence = chatEvidencePanel(run);
      const count = reportEvidenceRows(run).length;
      nodes.push(chatAgentMessage(latestEventTime(['human_decision']) || run.updated_at,
        count ? '최종 보고서가 승인됐어요.\n각 주장에 연결된 원문 근거는 ' + count + '건이에요.' : '최종 보고서가 승인됐어요.', evidence ? [evidence] : []));
    } else {
      nodes.push(chatAgentMessage(latestEventTime(['approval_requested']) || run.updated_at, '최종 보고서 초안이 준비됐어요.\n오른쪽에서 끝까지 읽고 승인해 주세요.'));
    }
    $('chat-messages').replaceChildren(...nodes);
    return;
  }
  $('chat-history-toggle').hidden = true;
  if (['researching', 'verifying', 'writing'].includes(run.status)) {
    // 진행 막대는 저장된 상태·이벤트의 단계 묶음으로만 계산한다(재생 위치와 무관하게 실제 최신 상태).
    const currentGroup = stageGroupFromStatus(run.status) || runStageGroup(run, runEvents);
    time = runEvents.at(-1)?.created_at || run.updated_at || time;
    extras.push(chatProgressPanel(currentGroup, Math.max(currentGroup - 1, 0)));
    nodes.push(chatAgentMessage(time, chatStatusText(run), extras), chatLogPanel());
  } else nodes.push(chatAgentMessage(time, chatStatusText(run), extras));
  $('chat-messages').replaceChildren(...nodes);
}

// 시안 9장: 모의 실행이나 기록 재생 데이터일 때만 "예시 데이터" 배지를 보인다.
function updateSampleBadge(run = currentRun) {
  $('sample-data-badge').hidden = !(replayMode || run?.request?.mode === 'mock');
}

// ===== 설정 창 (00-C) =====
let settingsDraft = {...appSettings, agentModels: {...appSettings.agentModels}};
let settingsReturnFocus = null;

function renderSettingsDraft() {
  for (const scope of ['consolidated', 'separate']) $('settings-scope-' + scope).setAttribute('aria-pressed', String(settingsDraft.scope === scope));
  const live = settingsDraft.runMode === 'live' && serverAllowsLive;
  $('settings-mode-mock').setAttribute('aria-pressed', String(!live));
  $('settings-mode-live').setAttribute('aria-pressed', String(live));
  $('settings-mode-live').disabled = !serverAllowsLive;
  $('settings-mode-help').textContent = serverAllowsLive
    ? '새 분석 조건 화면에 미리 골라져요. 실제 실행은 모델과 데이터 API를 불러서 비용이 발생해요'
    : '이 서버는 모의 실행 전용이에요. 실제 실행은 서버를 --allow-live로 켜면 고를 수 있어요';
  $('settings-notify-approval').checked = settingsDraft.notifyApproval;
  $('settings-notify-email').checked = settingsDraft.notifyEmail;
  syncAgentModels();
}

function openSettings() {
  settingsDraft = {...appSettings, agentModels: {...appSettings.agentModels}};
  renderSettingsDraft();
  settingsReturnFocus = $('settings');
  $('settings-modal').hidden = false;
  void refreshServerMode();
  void loadModelOptions();
  $('settings-close').focus();
}

function closeSettings() {
  if ($('settings-modal').hidden) return;
  $('settings-modal').hidden = true;
  settingsReturnFocus?.focus?.();
}

function saveSettings() {
  settingsDraft.notifyApproval = Boolean($('settings-notify-approval').checked);
  settingsDraft.notifyEmail = Boolean($('settings-notify-email').checked);
  // 실제 실행을 고를 수 없는 서버에서 저장하면 화면에 보이는 대로 모의 실행을 저장한다.
  settingsDraft.runMode = settingsDraft.runMode === 'live' && serverAllowsLive ? 'live' : 'mock';
  settingsDraft.agentModels = chosenAgentModelsFrom(settingsDraft.agentModels);
  appSettings = {...settingsDraft, agentModels: {...settingsDraft.agentModels}};
  writeSettings(appSettings);
  // 아직 아무 조건도 고르지 않은 새 요청 화면이면 기본 기준을 바로 반영한다.
  if (!$('screen-new-chat').hidden && !requestInput.value.trim()) {
    selectedScope = appSettings.scope;
    document.querySelectorAll('.scope-option').forEach(option => option.setAttribute('aria-pressed', String(option.dataset.scope === selectedScope)));
  }
  closeSettings();
}

$('settings-modal').hidden = true;
$('settings').addEventListener('click', openSettings);
$('settings-close').addEventListener('click', closeSettings);
$('settings-cancel').addEventListener('click', closeSettings);
$('settings-save').addEventListener('click', saveSettings);
$('settings-modal').addEventListener('click', event => { if (event.target === $('settings-modal')) closeSettings(); });
for (const scope of ['consolidated', 'separate']) {
  $('settings-scope-' + scope).addEventListener('click', () => { settingsDraft.scope = scope; renderSettingsDraft(); });
}
for (const mode of ['mock', 'live']) {
  $('settings-mode-' + mode).addEventListener('click', () => {
    if (mode === 'live' && !serverAllowsLive) return;
    settingsDraft.runMode = mode;
    renderSettingsDraft();
  });
}

// ===== 사이드바 접기 · 워크스페이스 토글 =====
const SIDEBAR_STORAGE_KEY = 'jjaiya.sidebarCollapsed';
const SIDEBAR_AUTO_COLLAPSE_WIDTH = 1280;
const WORKSPACE_OVERLAY_WIDTH = 1024;

function readStoredFlag(key) {
  try {
    const value = window.localStorage ? window.localStorage.getItem(key) : null;
    return value === '1' ? true : value === '0' ? false : null;
  } catch { return null; }
}

function writeStoredFlag(key, value) {
  try { if (window.localStorage) window.localStorage.setItem(key, value ? '1' : '0'); } catch {}
}

function viewportWidth() {
  const width = Number(window.innerWidth);
  return Number.isFinite(width) && width > 0 ? width : 1440;
}

let sidebarCollapsed = readStoredFlag(SIDEBAR_STORAGE_KEY) ?? viewportWidth() < SIDEBAR_AUTO_COLLAPSE_WIDTH;
let workspaceClosed = viewportWidth() < WORKSPACE_OVERLAY_WIDTH;
let lastViewportWidth = viewportWidth();

function applySidebarState() {
  $('app-shell').classList.toggle('is-sidebar-collapsed', sidebarCollapsed);
  const toggle = $('sidebar-toggle');
  toggle.setAttribute('aria-expanded', String(!sidebarCollapsed));
  toggle.setAttribute('aria-label', sidebarCollapsed ? '사이드바 펼치기' : '사이드바 접기');
  toggle.title = sidebarCollapsed ? '사이드바 펼치기 (Ctrl+\\)' : '사이드바 접기 (Ctrl+\\)';
  setIcon(toggle.querySelector('.icon'), sidebarCollapsed ? 'panel-left-open' : 'panel-left-close');
}

function setSidebarCollapsed(collapsed, persist = true) {
  sidebarCollapsed = Boolean(collapsed);
  if (persist) writeStoredFlag(SIDEBAR_STORAGE_KEY, sidebarCollapsed);
  applySidebarState();
}

function applyWorkspaceState() {
  $('app-shell').classList.toggle('is-workspace-closed', workspaceClosed);
  const toggle = $('workspace-toggle');
  toggle.setAttribute('aria-pressed', String(!workspaceClosed));
  toggle.setAttribute('aria-label', workspaceClosed ? '워크스페이스 열기' : '워크스페이스 닫기');
}

function setWorkspaceClosed(closed) {
  workspaceClosed = Boolean(closed);
  applyWorkspaceState();
}

function isMacPlatform() {
  return /Mac|iPhone|iPad/.test(String(window.navigator?.platform || window.navigator?.userAgent || ''));
}

$('sidebar-toggle').addEventListener('click', () => setSidebarCollapsed(!sidebarCollapsed));
$('sidebar-history').addEventListener('click', () => setSidebarCollapsed(false));
$('workspace-toggle').addEventListener('click', () => setWorkspaceClosed(!workspaceClosed));
$('workspace-close').addEventListener('click', () => setWorkspaceClosed(true));
$('new-chat-shortcut').textContent = isMacPlatform() ? '⌘K' : 'Ctrl K';

function handleShellShortcut(event) {
  const modifier = event.ctrlKey || event.metaKey;
  if (event.key === 'Escape' && !$('settings-modal').hidden) {
    closeSettings();
  } else if (event.key === 'Escape' && selectedAgentId) {
    selectActivityAgent('');
  } else if (modifier && event.key === '\\') {
    event.preventDefault?.();
    setSidebarCollapsed(!sidebarCollapsed);
  } else if (modifier && String(event.key).toLowerCase() === 'k') {
    event.preventDefault?.();
    startNewChat();
  }
}

if (typeof document.addEventListener === 'function') document.addEventListener('keydown', handleShellShortcut);
if (typeof window.addEventListener === 'function') window.addEventListener('resize', () => {
  const width = viewportWidth();
  // 넓은 화면에서 좁은 화면으로 넘어갈 때만 자동으로 접는다(저장하지 않음).
  if (width < SIDEBAR_AUTO_COLLAPSE_WIDTH && lastViewportWidth >= SIDEBAR_AUTO_COLLAPSE_WIDTH) setSidebarCollapsed(true, false);
  if (width < WORKSPACE_OVERLAY_WIDTH && lastViewportWidth >= WORKSPACE_OVERLAY_WIDTH) setWorkspaceClosed(true);
  lastViewportWidth = width;
});
applySidebarState();
applyWorkspaceState();

const initialRunId = new URLSearchParams(window.location.search || '').get('run_id');
if (initialRunId) showRun(initialRunId);
