const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

class Element {
  constructor(id = '', dataset = {}) {
    this.id = id;
    this.dataset = dataset;
    this.value = '';
    this.textContent = '';
    this.innerHTML = '';
    this.hidden = false;
    this.disabled = false;
    this.attributes = {};
    this.children = [];
    this.listeners = {};
    this.classes = new Set();
    this.classList = {
      add: name => this.classes.add(name),
      remove: name => this.classes.delete(name),
      toggle: (name, force) => {
        if (force === undefined ? !this.classes.has(name) : force) this.classes.add(name);
        else this.classes.delete(name);
      }
    };
  }
  addEventListener(type, listener) { this.listeners[type] = listener; }
  setAttribute(name, value) { this.attributes[name] = value; if (name === 'class') this.className = value; }
  getBoundingClientRect() {
    if (this.id === 'agent-canvas') return {left: 0, top: 0, width: 600, height: 400};
    const centers = {A: [300, 48], B: [90, 168], C: [230, 168], D: [230, 300], E: [370, 168], F: [510, 168]};
    const [x, y] = centers[this.dataset.agentId] || [0, 0];
    return {left: x - 32, top: y - 32, width: 64, height: 64};
  }
  querySelectorAll(selector) {
    const className = selector.startsWith('.') ? selector.slice(1) : '';
    const matches = [];
    const visit = node => {
      for (const child of node.children || []) {
        if (className && String(child.className || '').split(/\s+/).includes(className)) matches.push(child);
        visit(child);
      }
    };
    visit(this);
    return matches;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  focus() { this.focused = true; }
  reset() {}
}

function loadOfficeApp(options = {}) {
  const config = options;
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, new Element(id));
    return elements.get(id);
  };
  const years = [new Element('year-2025', {year: '2025'}), new Element('year-2024', {year: '2024'}), new Element('custom-year')];
  const scopes = [new Element('scope-consolidated', {scope: 'consolidated'}), new Element('scope-separate', {scope: 'separate'})];
  const quickCards = [
    new Element('quick-seojin', {requestId: 'seojin-2025'}),
    new Element('quick-comparison', {request: '기업별 주요 재무 지표와 재무 건전성을 비교해줘.'}),
    new Element('quick-report', {request: '보고서의 주요 주장과 공시 근거를 대조해 검증해줘.'})
  ];
  const detailTabs = ['organization', 'reports', 'meetings', 'verification', 'errors', 'events', 'final-report'].map(tab => new Element('detail-' + tab, {detailTab: tab}));
  const detailSections = detailTabs.map(tab => new Element('section-' + tab.dataset.detailTab, {detailSection: tab.dataset.detailTab}));
  const eventFilters = ['all', 'task', 'report', 'verification', 'approval'].map(filter => new Element('filter-' + filter, {eventFilter: filter}));
  const calls = [];
  const timers = [];
  let nextTimerId = 0;
  let createdRun = options.run || null;
  const events = config.events || [
    {seq: 1, created_at: '2026-01-02T03:04:05Z', kind: 'request_received', mode: 'mock'},
    {seq: 2, created_at: '2026-01-02T03:04:06Z', kind: 'meeting', stage: 'planning', record_type: 'system_agenda', detail: '요청 범위 검토'},
    {seq: 3, created_at: '2026-01-02T03:04:07Z', kind: 'approval_requested', stage: 'plan'}
  ];
  const makePlan = target => ({
    company: target.company, corp_code: target.corp_code, years: [target.fiscal_year], scope: target.scope,
    objective: '영업이익과 현금흐름 원인을 확인합니다.',
    subtopics: [{id: 'profitability', title: '수익성 분석', questions: ['영업이익 변동 원인은 무엇인가?'], metrics: ['영업이익'], db_items: [], db_ratios: [], account_items: []}],
    focus: ['연결 재무제표 기준'], notes: ['원문 주석을 함께 확인']
  });
  const document = {
    getElementById: element,
    createElement: tag => { const node = new Element(tag); node.tagName = tag.toUpperCase(); return node; },
    createElementNS: (namespace, tag) => { const node = new Element(tag); node.tagName = tag.toUpperCase(); return node; },
    querySelectorAll(selector) {
      if (selector === 'img[data-icon]') return [];
      if (selector === '.quick-card') return quickCards;
      if (selector === '.year-option[data-year]') return years.slice(0, 2);
      if (selector === '.year-option') return years;
      if (selector === '.scope-option') return scopes;
      if (selector === '[data-detail-tab]') return detailTabs;
      if (selector === '[data-detail-section]') return detailSections;
      if (selector === '[data-event-filter]') return eventFilters;
      return [];
    }
  };
  const fetch = async (url, options = {}) => {
    calls.push({url, options});
    if (typeof config.fetch === 'function') return config.fetch(url, options);
    if (options.method === 'POST' && url === '/api/office/runs') {
      const payload = JSON.parse(options.body);
      const target = payload.targets[0];
      const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
      createdRun = {
        run_id: 'mock-run-id', request: payload, status: 'awaiting_plan_approval',
        revision: 1, plans: {[key]: makePlan(target)}, decisions: {},
        organization: {departments: {
          planning: {leader: 'B', members: [], name: '계획 수립'},
          research: {leader: 'C', members: ['D'], name: '재무·문서 조사'},
          verification: {leader: 'E', members: [], name: '독립 검증'},
          writing: {leader: 'F', members: [], name: '보고서 작성'}
        }}, agent_states: {}
      };
      return {ok: true, status: 201, json: async () => createdRun};
    }
    if (url === '/api/office/runs' && options.method !== 'POST') {
      return {ok: true, status: 200, json: async () => config.runs || []};
    }
    if (options.method === 'POST' && url.endsWith('/decisions/plan')) {
      const payload = JSON.parse(options.body);
      if (config.decisionFailure) return {ok: false, status: 409, json: async () => ({detail: 'decision failed'})};
      createdRun.status = payload.approve ? 'ready' : 'planning';
      createdRun.decisions[payload.decision_id] = {stage: 'plan', ...payload};
      return {ok: true, status: 200, json: async () => createdRun};
    }
    if (options.method === 'POST' && url.endsWith('/advance')) {
      if (config.advanceFailure) return {ok: false, status: 409, json: async () => ({detail: 'advance failed'})};
      createdRun.status = 'researching';
      events.push({seq: 4, created_at: '2026-01-02T03:04:08Z', kind: 'task_started', work: '자료 조사'});
      return {ok: true, status: 202, json: async () => ({run_id: createdRun.run_id, accepted: true})};
    }
    if (url.includes('/report?final=')) {
      if (config.reportFailure || createdRun?.status === 'needs_revision') return {ok: false, status: 409, text: async () => 'report unavailable'};
      return {ok: true, status: 200, text: async () => config.reportText || '# Stored report draft'};
    }
    if (options.method === 'POST' && url.endsWith('/decisions/final')) {
      if (config.finalDecisionFailure) return {ok: false, status: 409, json: async () => ({detail: 'final decision failed'})};
      const payload = JSON.parse(options.body);
      createdRun.status = payload.approve ? 'completed' : 'needs_revision';
      if (!payload.approve) { createdRun.report = ''; createdRun.verification = null; }
      createdRun.decisions = {...createdRun.decisions, [payload.decision_id]: {stage: 'final', ...payload}};
      return {ok: true, status: 200, json: async () => createdRun};
    }
    if (url.includes('/events?after=')) return {ok: true, status: 200, json: async () => events.filter(event => event.seq > Number(new URLSearchParams(url.split('?')[1]).get('after') || 0))};
    if (createdRun && url === '/api/office/runs/' + createdRun.run_id) return {ok: true, status: 200, json: async () => createdRun};
    return {ok: true, status: 200, json: async () => []};
  };
  const context = {document, fetch, URLSearchParams, window: {scrollTo() {}, location: {search: options.search || '', pathname: '/'}, history: {replaceState() {}}}, console,
    setTimeout(fn, delay) { const timer = {id: ++nextTimerId, fn, delay, cleared: false}; timers.push(timer); return timer.id; },
    clearTimeout(id) { const timer = timers.find(item => item.id === id); if (timer) timer.cleared = true; }};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../frontend/office/app.js'), 'utf8'), context);
  return {element, years, scopes, quickCards, detailTabs, detailSections, eventFilters, calls, timers, getRun: () => createdRun};
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => { resolve = resolvePromise; reject = rejectPromise; });
  return {promise, resolve, reject};
}

function jsonResponse(value, status = 200) {
  return {ok: status >= 200 && status < 300, status, json: async () => value};
}

function textResponse(value, status = 200) {
  return {ok: status >= 200 && status < 300, status, text: async () => value};
}

function qaRun(runId, status, extra = {}) {
  const target = {company: 'QA 회사 ' + runId, corp_code: '12345678', fiscal_year: 2025,
    scope: 'consolidated', rcept_no: '20260101000000'};
  const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  return {
    run_id: runId, status, revision: 1, request: {mode: 'mock', request: '검수 요청 ' + runId, targets: [target]},
    organization: {departments: {}}, agent_states: {}, department_reports: [], meetings: [],
    guard_history: [], guard_retries: {}, verification_history: [], verification: {issues: []},
    plans: {[key]: {objective: '검수 계획', subtopics: [], focus: [], notes: []}}, decisions: {},
    findings: {}, evidences: {}, drafts: {}, report: '', ...extra,
  };
}

function qaFetch({runs, events, reports, detailHandlers = {}, eventHandlers = {}, reportHandlers = {}}) {
  return async (url, options = {}) => {
    if (url === '/api/office/runs' && options.method !== 'POST') return jsonResponse(runs.map(run => ({run_id: run.run_id, status: run.status, updated_at: run.updated_at || ''})));
    const match = url.match(/^\/api\/office\/runs\/([^/?]+)(?:\/events(?:\?after=(\d+))?|\/report\?final=(true|false))?$/);
    if (!match) return jsonResponse({});
    const [, runId, after, final] = match;
    if (url.includes('/report?final=')) {
      if (reportHandlers[runId]) return reportHandlers[runId](url, options);
      return reports?.[runId] ? textResponse(reports[runId][final === 'true' ? 'final' : 'draft']) : textResponse('report not found', 409);
    }
    if (url.includes('/events?after=')) {
      if (eventHandlers[runId]) return eventHandlers[runId](url, options);
      return jsonResponse((events?.[runId] || []).filter(event => Number(event.seq) > Number(after || 0)));
    }
    if (detailHandlers[runId]) return detailHandlers[runId](url, options);
    const run = runs.find(item => item.run_id === runId);
    return run ? jsonResponse(run) : jsonResponse({detail: 'missing'}, 404);
  };
}

async function settleUi() {
  await new Promise(resolve => setImmediate(resolve));
  await new Promise(resolve => setImmediate(resolve));
}

test('chat request is preserved, invalid conditions do not POST, and valid mock payload follows the API contract', async () => {
  const {element, years, scopes, calls} = loadOfficeApp();
  await new Promise(resolve => setImmediate(resolve));

  const request = '삼성전자의 재무 상태와 수익성을 분석해줘.';
  element('request-input').value = request;
  await element('composer').listeners.submit({preventDefault() {}});
  assert.equal(element('screen-new-chat').hidden, true);
  assert.equal(element('screen-conditions').hidden, false);
  assert.equal(element('prompt-summary').value, request);

  await element('condition-form').listeners.submit({preventDefault() {}});
  assert.equal(calls.filter(call => call.options.method === 'POST').length, 0);
  assert.match(element('condition-feedback').textContent, /회사명을 입력/);

  element('company').value = '삼성전자';
  element('corp-code').value = '123';
  years[0].listeners.click();
  element('rcept-no').value = '20260312000711';
  await element('condition-form').listeners.submit({preventDefault() {}});
  assert.match(element('condition-feedback').textContent, /corp_code.*8자리/);
  assert.equal(calls.filter(call => call.options.method === 'POST').length, 0);

  element('corp-code').value = '00126380';
  element('rcept-no').value = '20260312';
  await element('condition-form').listeners.submit({preventDefault() {}});
  assert.match(element('condition-feedback').textContent, /rcept_no.*14자리/);
  assert.equal(calls.filter(call => call.options.method === 'POST').length, 0);

  element('rcept-no').value = '20260312000711';
  scopes[1].listeners.click();
  await element('condition-form').listeners.submit({preventDefault() {}});

  const postCalls = calls.filter(call => call.options.method === 'POST');
  assert.equal(element('screen-progress').hidden, false);
  assert.equal(element('screen-conditions').hidden, true);
  assert.equal(element('run-company').textContent, element('company').value);
  assert.match(element('run-status').textContent, /계획 승인 대기/);
  assert.match(element('run-mode-note').textContent, /Mock 실행/);
  assert.equal(element('agent-grid').children.length, 5);
  assert.equal(element('agent-grid').children[2].children.length, 3);
  assert.equal(element('event-list').children.length, 3);
  assert.match(element('event-list').children[1].children[0].textContent, /시스템 회의 안건/);
  assert.match(element('event-list').children[1].children[1].textContent, /시스템이 기록한 안건/);
  assert.equal(calls.some(call => call.url === '/api/office/runs/mock-run-id'), true);
  assert.equal(calls.some(call => call.url === '/api/office/runs/mock-run-id/events?after=0'), true);
  assert.equal(postCalls.length, 1);
  assert.equal(postCalls[0].url, '/api/office/runs');
  assert.deepEqual(JSON.parse(postCalls[0].options.body), {
    request,
    targets: [{company: '삼성전자', corp_code: '00126380', fiscal_year: 2025, scope: 'separate', rcept_no: '20260312000711'}],
    mode: 'mock'
  });
  assert.match(element('condition-feedback').textContent, /요청이 등록되었습니다/);

  await element('condition-form').listeners.submit({preventDefault() {}});
  assert.equal(calls.filter(call => call.options.method === 'POST').length, 1);
  await element('back-to-chat').listeners.click();
  assert.equal(element('screen-progress').hidden, true);
  assert.equal(element('screen-new-chat').hidden, false);
  assert.equal(element('request-input').value, '');
});

test('root opens the most recently updated stored run and keeps new chat available', async () => {
  const run = {
    run_id: 'latest-saved-run', status: 'completed',
    request: {mode: 'mock', request: '실제 저장 요청', targets: [{company: '저장 기업'}]},
    organization: {departments: {}}, agent_states: {},
  };
  const {element, calls} = loadOfficeApp({
    run, events: [{seq: 1, kind: 'task_completed', agent_id: 'C'}],
    runs: [{run_id: run.run_id, status: run.status, updated_at: '2026-12-12T07:00:00Z'}],
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('run-company').textContent, '저장 기업');
  assert.equal(element('screen-progress').hidden, false);
  assert.equal(element('activity-main').hidden, false);
  assert.ok(calls.some(call => call.url === '/api/office/runs/' + run.run_id));
  element('new-chat').listeners.click();
  assert.equal(element('screen-new-chat').hidden, false);
  assert.equal(element('screen-progress').hidden, true);
});

test('run id in the URL reopens the stored run and its events without creating another run', async () => {
  const run = {
    run_id: 'reload-run-id', request: {request: '재진입 분석 요청', mode: 'mock', targets: [{company: '테스트 기업', fiscal_year: 2025, scope: 'consolidated', rcept_no: '20260101000001'}]},
    status: 'planning', organization: {departments: {planning: {leader: 'B', members: [], name: '계획 수립'}}}, agent_states: {}
  };
  const {element, calls} = loadOfficeApp({run, search: '?run_id=reload-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('screen-progress').hidden, false);
  assert.equal(element('run-company').textContent, '테스트 기업');
  assert.equal(element('run-status').textContent, '계획 수립 중');
  assert.equal(calls.filter(call => call.options.method === 'POST').length, 0);
  assert.equal(calls.some(call => call.url === '/api/office/runs/reload-run-id/events?after=0'), true);
});

test('Seojin quick request fills editable company and filing fields and submits edited values', async () => {
  const {element, years, scopes, quickCards, calls} = loadOfficeApp();
  quickCards[0].listeners.click();

  assert.match(element('request-input').value, /서진시스템의 2025년 연결 기준 수익성과 재무 상태/);
  assert.match(element('request-input').value, /우발채무 및 약정사항에 공시된 소송사건의 건수와 소송가액/);
  assert.equal(element('company').value, '서진시스템');
  assert.equal(element('corp-code').value, '00838005');
  assert.equal(element('fiscal-year').value, '2025');
  assert.equal(years[0].attributes['aria-pressed'], 'true');
  assert.equal(scopes[0].attributes['aria-pressed'], 'true');
  assert.equal(element('rcept-no').value, '20260323001543');

  await element('composer').listeners.submit({preventDefault() {}});
  assert.equal(element('prompt-summary').value, element('request-input').value);
  element('prompt-summary').value = '수정한 분석 요청';
  element('company').value = '수정 기업';
  element('corp-code').value = '12345678';
  years[1].listeners.click();
  element('rcept-no').value = '20251231000001';
  scopes[1].listeners.click();
  await element('condition-form').listeners.submit({preventDefault() {}});

  const payload = JSON.parse(calls.find(call => call.options.method === 'POST').options.body);
  assert.equal(payload.request, '수정한 분석 요청');
  assert.deepEqual(payload.targets[0], {
    company: '수정 기업', corp_code: '12345678', fiscal_year: 2024,
    scope: 'separate', rcept_no: '20251231000001'
  });
});

test('choosing another quick request clears the Seojin preset and new chat clears all inputs', () => {
  const {element, quickCards, scopes} = loadOfficeApp();
  quickCards[0].listeners.click();
  quickCards[1].listeners.click();
  assert.equal(element('request-input').value, quickCards[1].dataset.request);
  assert.equal(element('company').value, '');
  assert.equal(element('corp-code').value, '');
  assert.equal(element('fiscal-year').value, '');
  assert.equal(element('rcept-no').value, '');
  assert.equal(scopes[0].attributes['aria-pressed'], 'true');
  element('new-chat').listeners.click();
  assert.equal(element('request-input').value, '');
  assert.equal(element('company').value, '');
  assert.equal(element('corp-code').value, '');
  assert.equal(element('fiscal-year').value, '');
  assert.equal(element('rcept-no').value, '');
});

function approvalRun(status = 'awaiting_plan_approval') {
  const target = {company: '테스트 기업', corp_code: '12345678', fiscal_year: 2025, scope: 'consolidated', rcept_no: '20260101000001'};
  const key = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  return {
    run_id: 'approval-run-id', status, revision: 1,
    request: {request: '계획 확인', mode: 'mock', targets: [target]},
    plans: {[key]: {objective: '실제 계획 목적', years: [2025], scope: 'consolidated', focus: ['영업이익'], notes: ['공시 주석 확인'], subtopics: [{id: 'profitability', title: '수익성', questions: ['변동 원인은?'], metrics: ['영업이익']}]}},
    organization: {departments: {planning: {leader: 'B', members: [], name: '계획 수립'}}},
    agent_states: {}, decisions: {}
  };
}

function reportFixture() {
  const run = approvalRun('researching');
  run.organization.human_manager = 'A';
  run.organization.departments.research = {leader: 'C', members: ['D'], name: '재무·문서 조사'};
  run.organization.departments.writing = {leader: 'F', members: [], name: '보고서 작성'};
  run.agent_states = {C: {status: 'standby', completed_tasks: 2}, D: {status: 'standby', completed_tasks: 2}, F: {status: 'working', completed_tasks: 0}};
  const cSpeech = 'C 구성원 보고: 매출과 영업이익 변동 수치를 대조했습니다.';
  const dSpeech = 'D 구성원 보고: 주석에서 소송 및 담보 설명을 확인했습니다.';
  const fSpeech = 'F 작성 보고: 확인된 자료와 한계를 초안에 반영합니다.';
  const bSpeech = 'B 검토: 자료 보고의 연결성과 추가 조사가 필요한 항목을 검토했습니다.';
  run.department_reports = [
    {agent_id: 'C', revision: 1, round: 1, worker_reports: [
      {agent_id: 'C', task_kind: 'numeric', speech: cSpeech, questions: [], evidence_ids: ['S1']},
      {agent_id: 'D', task_kind: 'document', speech: dSpeech, questions: [], evidence_ids: ['S2']}
    ]},
    {agent_id: 'F', revision: 1, round: 1, speech: fSpeech, questions: [], evidence_ids: ['S1', 'S2']}
  ];
  run.agent_reviews = [{agent_id: 'B', phase: 'meeting_research_recommendations', revision: 1, research_round: 1,
    speech: bSpeech, questions: [], evidence_ids: [], issues: [{detail: '소송 관련 후속 근거를 확인해야 합니다.'}]}];
  run.meetings = [{phase: 'intermediate', completed_at: '2026-05-01T10:05:00Z', transcript: [
    {agent_id: 'C', speech: '중간 회의에서 C가 수치 조사 내용을 공유했습니다.'},
    {agent_id: 'B', speech: '중간 회의에서 B가 공유 내용을 검토했습니다.'}
  ]}];
  const events = [
    {seq: 10, created_at: '2026-05-01T10:00:00Z', kind: 'agent_message', agent_id: 'C', department: 'research', phase: 'research_report', revision: 1, origin: 'mock', message: {speech: cSpeech, evidence_ids: ['S1']}},
    {seq: 11, created_at: '2026-05-01T10:01:00Z', kind: 'agent_message', agent_id: 'D', department: 'research', phase: 'research_report', revision: 1, origin: 'mock', message: {speech: dSpeech, evidence_ids: ['S2']}},
    {seq: 12, created_at: '2026-05-01T10:02:00Z', kind: 'agent_message', agent_id: 'F', department: 'writing', phase: 'writing_report', revision: 1, origin: 'mock', message: {speech: fSpeech, evidence_ids: ['S1', 'S2']}},
    {seq: 13, created_at: '2026-05-01T10:04:00Z', kind: 'agent_message', agent_id: 'B', department: 'planning', phase: 'meeting_research_recommendations', revision: 1, origin: 'mock', message: {speech: bSpeech}},
    {seq: 14, created_at: '2026-05-01T10:05:00Z', kind: 'meeting_completed', phase: 'intermediate', speakers: ['C', 'B']},
    {seq: 15, created_at: '2026-05-01T09:00:00Z', kind: 'task_started', department: 'research', actor: 'C', assignees: ['D'], work: '재무 수치·설명 문서와 근거 수집'},
    {seq: 16, created_at: '2026-05-01T09:01:00Z', kind: 'agent_task_completed', agent_id: 'D', task_id: 'approval-run-id:r1:document_research_round_1:D:1', department: 'research'},
    {seq: 17, created_at: '2026-05-01T10:06:00Z', kind: 'research_requested', targets: {reportFixture: ['litigation']}}
  ];
  return {run, events, cSpeech, dSpeech, fSpeech, bSpeech};
}

function collectNodes(root, predicate, results = []) {
  if (predicate(root)) results.push(root);
  for (const child of root.children || []) collectNodes(child, predicate, results);
  return results;
}

function treeText(root) {
  return [root.textContent || '', ...(root.children || []).map(treeText)].join(' ');
}

test('plan approval screen renders stored brief and organization assignments from the run', async () => {
  const {element} = loadOfficeApp({run: approvalRun(), search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('plan-review').hidden, false);
  assert.equal(element('run-layout').hidden, true);
  assert.equal(element('plan-objective').textContent, '실제 계획 목적');
  assert.equal(element('plan-topics').children.length, 1);
  assert.match(element('plan-topics').children[0].children[1].textContent, /변동 원인은\?/);
  assert.match(element('plan-departments').children[0].children[0].textContent, /계획 수립/);
  assert.equal(element('approve-plan').disabled, false);
});

test('approval posts plan decision before advance and resumes the existing progress view', async () => {
  const {element, calls, getRun} = loadOfficeApp({run: approvalRun(), search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  await element('approve-plan').listeners.click();
  const decisionIndex = calls.findIndex(call => call.url.endsWith('/decisions/plan'));
  const advanceIndex = calls.findIndex(call => call.url.endsWith('/advance'));
  assert.ok(decisionIndex >= 0);
  assert.ok(advanceIndex > decisionIndex);
  const decision = JSON.parse(calls[decisionIndex].options.body);
  assert.equal(decision.actor, 'A');
  assert.equal(decision.approve, true);
  assert.equal(getRun().status, 'researching');
  assert.equal(element('plan-review').hidden, true);
  assert.equal(element('run-layout').hidden, false);
  assert.equal(element('event-list').children.length, 4);
});

test('approval failure does not call advance', async () => {
  const {element, calls} = loadOfficeApp({run: approvalRun(), search: '?run_id=approval-run-id', decisionFailure: true});
  await new Promise(resolve => setImmediate(resolve));
  await element('approve-plan').listeners.click();
  assert.equal(calls.filter(call => call.url.endsWith('/decisions/plan')).length, 1);
  assert.equal(calls.filter(call => call.url.endsWith('/advance')).length, 0);
  assert.equal(element('plan-review').hidden, false);
});

test('rapid duplicate approval clicks are serialized into one decision request', async () => {
  const {element, calls} = loadOfficeApp({run: approvalRun(), search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  await Promise.all([element('approve-plan').listeners.click(), element('approve-plan').listeners.click()]);
  assert.equal(calls.filter(call => call.url.endsWith('/decisions/plan')).length, 1);
  assert.equal(calls.filter(call => call.url.endsWith('/advance')).length, 1);
});

test('advance failure keeps approved status and retry only calls advance', async () => {
  const config = {run: approvalRun(), search: '?run_id=approval-run-id', advanceFailure: true};
  const {element, calls, getRun} = loadOfficeApp(config);
  await new Promise(resolve => setImmediate(resolve));
  await element('approve-plan').listeners.click();
  assert.equal(getRun().status, 'ready');
  assert.match(element('plan-feedback').textContent, /승인 상태는 유지됩니다/);
  config.advanceFailure = false;
  await element('resume-run').listeners.click();
  assert.equal(calls.filter(call => call.url.endsWith('/decisions/plan')).length, 1);
  assert.equal(calls.filter(call => call.url.endsWith('/advance')).length, 2);
  assert.equal(getRun().status, 'researching');
});

test('already approved run is restored without resending decision and offers resume', async () => {
  const {element, calls} = loadOfficeApp({run: approvalRun('ready'), search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('plan-resume-actions').hidden, false);
  assert.equal(calls.filter(call => call.url.endsWith('/decisions/plan')).length, 0);
});

test('plan rejection requires a reason and uses the supported decisions endpoint', async () => {
  const {element, calls, getRun} = loadOfficeApp({run: approvalRun(), search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  await element('reject-plan').listeners.click();
  assert.equal(calls.filter(call => call.url.endsWith('/decisions/plan')).length, 0);
  element('plan-reject-reason').value = '조사 범위를 보완해 주세요.';
  await element('reject-plan').listeners.click();
  const decisionCall = calls.find(call => call.url.endsWith('/decisions/plan'));
  assert.equal(JSON.parse(decisionCall.options.body).approve, false);
  assert.equal(JSON.parse(decisionCall.options.body).comment, '조사 범위를 보완해 주세요.');
  assert.equal(getRun().status, 'planning');
  assert.equal(calls.filter(call => call.url.endsWith('/advance')).length, 0);
});

test('actual worker reports are selectable and preserve the stored speech and event timestamp', async () => {
  const fixture = reportFixture();
  const {element} = loadOfficeApp({run: fixture.run, events: fixture.events, search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  const memberButtons = collectNodes(element('report-directory'), node => node.className === 'report-member-button');
  const dButton = memberButtons.find(button => button.children[0]?.textContent.startsWith('D ·'));
  assert.ok(dButton);
  dButton.listeners.click();
  assert.equal(element('report-detail-title').textContent, 'D · 문서 조사 일꾼');
  assert.equal(element('report-detail-body').textContent, fixture.dSpeech);
  assert.match(element('report-detail-meta').textContent, /문서 조사 개별 보고/);
  assert.doesNotMatch(element('report-detail-meta').textContent, /시각 데이터 없음/);
  assert.match(treeText(element('report-detail-meta-list')), /S2/);
});

test('department worker_reports remain distinct from separate department summary and are rendered only when present', async () => {
  const fixture = reportFixture();
  const {element} = loadOfficeApp({run: fixture.run, events: fixture.events, search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  const text = treeText(element('compiled-report-list'));
  assert.match(text, /C · 재무 조사 반장 취합 기록/);
  assert.match(text, /저장된 구성원 보고 2건/);
  assert.match(text, /별도 반장 요약문 필드가 없습니다/);
  assert.ok(text.includes(fixture.cSpeech));
  assert.ok(text.includes(fixture.dSpeech));
  assert.doesNotMatch(text, /취합 완료/);
});

test('leader panel shows actual B review, meeting transcript, and delivery or follow-up events', async () => {
  const fixture = reportFixture();
  const {element} = loadOfficeApp({run: fixture.run, events: fixture.events, search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  const reviewText = treeText(element('leader-review-list'));
  const flowText = treeText(element('leader-flow'));
  assert.ok(reviewText.includes(fixture.bSpeech));
  assert.match(reviewText, /소송 관련 후속 근거/);
  assert.match(reviewText, /회의 transcript/);
  assert.match(reviewText, /중간 회의에서 B가 공유 내용을 검토했습니다/);
  assert.match(flowText, /담당 · D · 문서 조사 일꾼/);
  assert.match(flowText, /문서 조사 · 1회차/);
  assert.match(flowText, /추가 조사 대상/);
});

test('no stored reports shows explicit empty states and does not call report or human-message APIs', async () => {
  const run = approvalRun('researching');
  run.department_reports = [];
  run.agent_reviews = [];
  run.meetings = [];
  const {element, calls} = loadOfficeApp({run, search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  assert.match(element('report-detail-body').textContent, /실제 구성원 보고가 저장되면/);
  assert.match(treeText(element('compiled-report-list')), /저장된 부서 취합 기록이 없습니다/);
  assert.match(treeText(element('leader-review-list')), /저장된 B 반장의 검토 산출물이 없습니다/);
  assert.equal(calls.some(call => /\/report(?:\?|$)/.test(call.url)), false);
  assert.equal(calls.some(call => /\/messages$/.test(call.url)), false);
});

test('new report event appears during polling and report data restores from the run snapshot after reload', async () => {
  const fixture = reportFixture();
  const first = loadOfficeApp({run: fixture.run, events: fixture.events, search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  const newSpeech = 'D 추가 보고: 보완 요청에 따른 원문을 추가 확인했습니다.';
  fixture.events.push({seq: 18, created_at: '2026-05-01T10:07:00Z', kind: 'agent_message', agent_id: 'D',
    department: 'research', phase: 'research_report', revision: 1, origin: 'mock',
    message: {speech: newSpeech, questions: [], evidence_ids: ['S3']}});
  const poll = first.timers.find(timer => timer.delay === 2500);
  assert.ok(poll);
  await poll.fn();
  assert.match(treeText(first.element('report-directory')), /보고 2건/);

  const second = loadOfficeApp({run: fixture.run, events: fixture.events, search: '?run_id=approval-run-id'});
  await new Promise(resolve => setImmediate(resolve));
  const dButton = collectNodes(second.element('report-directory'), node => node.className === 'report-member-button')
    .find(button => button.children[0]?.textContent.startsWith('D ·'));
  dButton.listeners.click();
  assert.equal(second.element('report-detail-body').textContent, newSpeech);
  assert.equal(second.calls.filter(call => call.options.method === 'POST').length, 0);
});

test('activity canvas uses organization and latest stored event, and does not invent directed transfers', async () => {
  const run = {
    run_id: 'activity-run', status: 'researching', request: {mode: 'live', targets: [{company: '기업', fiscal_year: 2025}]},
    organization: {human_manager: 'A', departments: {research: {name: '재무 조사', leader: 'C', members: ['D']}}}, agent_states: {},
  };
  const events = [
    {seq: 1, kind: 'agent_task_started', agent_id: 'D', department: 'research', task_id: 'doc_task'},
    {seq: 2, kind: 'agent_message', agent_id: 'D', department: 'research', phase: 'research_report', message: {speech: '저장된 조사 발언'}, origin: 'live'},
  ];
  const {element} = loadOfficeApp({run, events, search: '?run_id=activity-run'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('activity-main').hidden, false);
  assert.equal(element('agent-canvas').children.length, 2);
  assert.equal(collectNodes(element('agent-canvas'), node => node.dataset.agentId === 'D' && /is-active/.test(node.className)).length, 1);
  assert.equal(collectNodes(element('agent-canvas'), node => node.className === 'agent-node-circle').length, 3);
  const departments = element('agent-canvas').children[1];
  assert.equal(departments.children[0].className, 'org-department');
  assert.equal(departments.children[0].children[1].children[0].className, 'activity-agent');
  assert.equal(departments.children[0].children[1].children[1].className, 'org-member-list');
  assert.equal(element('activity-stages').children.length, 4);
  assert.match(element('activity-stages').children[1].className, /is-current/);
  assert.equal(element('current-stage-title').textContent, '수집 결과 취합·보고');
  assert.match(treeText(element('activity-feed')), /저장된 조사 발언/);
  assert.equal(element('activity-transfer').hidden, true);
  assert.equal(element('playback-panel').hidden, false);
  assert.equal(element('event-timeline').children.length, 2);
  assert.deepEqual(element('activity-history').children.map(item => item.children[1].textContent), [
    '#01 · 일꾼 작업 시작', '#02 · 에이전트 보고',
  ]);
  const {element: filteredElement, eventFilters} = loadOfficeApp({run, events, search: '?run_id=activity-run'});
  await new Promise(resolve => setImmediate(resolve));
  eventFilters.find(button => button.dataset.eventFilter === 'report').listeners.click();
  assert.equal(filteredElement('activity-history').children.length, 1);
  assert.match(filteredElement('activity-history').children[0].children[1].textContent, /에이전트 보고/);
});

test('agent selection shows stored details and filters the log to that agent', async () => {
  const run = {
    run_id: 'agent-detail-run', status: 'verifying', request: {mode: 'mock', targets: []},
    organization: {human_manager: 'A', departments: {
      planning: {name: '계획 수립', leader: 'B', members: []},
      research: {name: '재무·문서 조사', leader: 'C', members: ['D']},
      verification: {name: '독립 검증', leader: 'E', members: []},
      writing: {name: '보고서 작성', leader: 'F', members: []},
    }},
    agent_states: {B: {status: 'working'}, F: {status: 'standby'}},
    department_reports: [
      {agent_id: 'C', report: '저장된 C 취합 보고'},
      {agent_id: 'C', worker_reports: [{agent_id: 'D', task_kind: 'document', speech: '저장된 D 보고'}]},
    ],
    agent_reviews: [{agent_id: 'E', phase: 'guard_collection', passed: false, review: 'E 검토에서 확인 필요'}],
  };
  const events = [
    {seq: 1, created_at: '2026-02-01T00:00:01Z', kind: 'task_started', actor: 'B', assignees: ['D'], work: '주석 원문 조사'},
    {seq: 2, created_at: '2026-02-01T00:00:02Z', kind: 'human_message', actor: 'A', recipient: 'D', text: '우발채무 주석을 우선 확인'},
    {seq: 3, created_at: '2026-02-01T00:00:03Z', kind: 'agent_message', agent_id: 'D', recipient: 'C', message: {speech: '소송 주석을 확인했습니다.'}},
    {seq: 4, created_at: '2026-02-01T00:00:04Z', kind: 'guard_checked', agent_id: 'E', stage: 'collection', passed: false, detail: '확인 필요'},
  ];
  const {element, eventFilters} = loadOfficeApp({run, events, search: '?run_id=agent-detail-run'});
  await new Promise(resolve => setImmediate(resolve));
  const nodes = collectNodes(element('agent-canvas'), node => node.dataset.agentId);
  assert.deepEqual(['A', 'B', 'C', 'D', 'E', 'F'].map(id => nodes.some(node => node.dataset.agentId === id)), [true, true, true, true, true, true]);
  for (const id of ['A', 'B', 'C', 'D', 'E', 'F']) {
    nodes.find(node => node.dataset.agentId === id).listeners.click();
    assert.equal(element('agent-detail-panel').hidden, false);
    assert.equal(element('agent-detail-id').textContent, 'ID · ' + id);
  }

  nodes.find(node => node.dataset.agentId === 'D').listeners.click();
  assert.match(element('agent-detail-department').textContent, /재무·문서 조사 · 구성원/);
  assert.equal(element('agent-detail-task').textContent, '주석 원문 조사');
  assert.equal(element('agent-detail-instruction').textContent, '우발채무 주석을 우선 확인');
  assert.equal(element('agent-detail-report').textContent, '소송 주석을 확인했습니다.');
  assert.equal(element('activity-history').children.length, 3);
  eventFilters.find(button => button.dataset.eventFilter === 'report').listeners.click();
  assert.equal(element('activity-history').children.length, 2);
  assert.equal(element('activity-log-scope').textContent, 'D · 문서 조사 일꾼 관련');

  nodes.find(node => node.dataset.agentId === 'E').listeners.click();
  assert.equal(element('agent-detail-verification').children.length, 2);
  assert.match(element('agent-detail-verification').children[0].textContent, /검증 결과 기록.*이슈/);
  assert.match(element('agent-detail-verification').children[1].textContent, /E 검토에서 확인 필요/);
  nodes.find(node => node.dataset.agentId === 'C').listeners.click();
  assert.match(element('agent-detail-report').textContent, /저장된 C 취합 보고/);
  nodes.find(node => node.dataset.agentId === 'F').listeners.click();
  assert.equal(element('agent-detail-report').textContent, '기록 없음');
  assert.equal(element('agent-detail-verification').children[0].textContent, '기록 없음');
  element('clear-agent-selection').listeners.click();
  assert.equal(element('agent-detail-panel').hidden, true);
  assert.equal(element('activity-log-scope').textContent, '전체 에이전트');
});

test('terminal stored events can be replayed and replay state is distinct from the run status', async () => {
  const run = {
    run_id: 'replay-run', status: 'completed', request: {mode: 'mock', targets: [{company: '기업'}]},
    organization: {human_manager: 'A', departments: {research: {name: '조사', leader: 'C', members: ['D']}}}, agent_states: {},
  };
  const events = [
    {seq: 1, created_at: '2026-01-01T00:00:00Z', kind: 'task_started', actor: 'C', assignees: ['D'], work: '원문 자료 확인'},
    {seq: 2, created_at: '2026-01-01T00:00:01Z', kind: 'agent_message', agent_id: 'D', recipient: 'C', message: {speech: '근거를 보고합니다.'}},
  ];
  const {element, timers} = loadOfficeApp({run, events, search: '?run_id=replay-run'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('playback-panel').hidden, false);
  element('playback-first').listeners.click();
  assert.equal(element('activity-mode').textContent, '기록 재생 · 실제 실행 아님');
  assert.equal(element('playback-position').textContent, '1 / 2');
  assert.equal(element('agent-detail-id').textContent, 'ID · C');
  assert.equal(collectNodes(element('agent-canvas'), node => node.dataset.agentId && /is-active/.test(node.className)).length, 2);
  assert.equal(collectNodes(element('agent-canvas'), node => node.className === 'agent-route-line').length, 1);
  element('playback-speed').value = '500';
  element('playback-speed').listeners.change();
  assert.equal(element('playback-mode-label').textContent, '기록 재생 · 실제 실행 아님');
  assert.equal(timers.at(-1).delay, 500);
  assert.match(element('activity-transfer').children[0].textContent, /C.*D/);
  element('playback-toggle').listeners.click();
  assert.equal(element('playback-toggle').textContent, '재생');
  assert.equal(element('playback-position').textContent, '1 / 2');
  element('playback-toggle').listeners.click();
  assert.equal(element('playback-toggle').textContent, '일시정지');
  element('playback-next').listeners.click();
  assert.equal(element('playback-position').textContent, '2 / 2');
  assert.equal(element('agent-detail-id').textContent, 'ID · D');
  assert.equal(collectNodes(element('agent-canvas'), node => node.className === 'agent-route-line').length, 1);
  element('playback-live').listeners.click();
  assert.match(element('activity-mode').textContent, /Mock 실행/);
  assert.equal(element('playback-position').textContent, '2 / 2');
  assert.equal(element('agent-detail-report').textContent, '근거를 보고합니다.');
});

test('detail tabs render saved meetings, Python and E checks, errors, and the ordered event payloads', async () => {
  const run = {
    run_id: 'detail-run', status: 'guard_failed', request: {mode: 'mock', targets: []},
    organization: {departments: {verification: {leader: 'E', members: []}}}, agent_states: {},
    meetings: [{phase: 'intermediate_review', completed_at: '2026-01-01T00:00:00Z', transcript: [{agent_id: 'B', speech: '회의 발언'}]}],
    guard_history: [{stage: 'report', attempt: 1, passed: false, checked_at: '2026-01-01T00:00:01Z', mode: 'mock',
      python: {passed: true, issues: []},
      llm: {enabled: true, executed: true, passed: false, reviewer: 'E', origin: 'mock', review: {speech: '검토 메모', issues: [{code: 'E-CHECK', severity: 'blocking', detail: '근거 불일치'}]}}}],
    verification: {issues: [{code: 'CHECK', severity: 'warning', detail: '확인 항목'}]},
  };
  const events = [{seq: 3, created_at: '2026-01-01T00:00:02Z', kind: 'guard_rollback', agent_id: 'E', feedback: '수정 요청', payload_value: 'preserved'}];
  const {element, detailTabs, detailSections} = loadOfficeApp({run, events, search: '?run_id=detail-run'});
  await new Promise(resolve => setImmediate(resolve));
  element('view-run-details').listeners.click();
  assert.equal(element('run-detail-view').hidden, false);
  assert.equal(element('activity-main').hidden, true);
  detailTabs.find(tab => tab.dataset.detailTab === 'meetings').listeners.click();
  assert.match(element('meeting-records').children[1].children[2].textContent, /회의 발언/);
  detailTabs.find(tab => tab.dataset.detailTab === 'verification').listeners.click();
  const guardText = treeText(element('verification-records'));
  assert.match(guardText, /전체 검증 현황/);
  assert.match(guardText, /Python 검증/);
  assert.match(guardText, /E 독립 LLM 검토/);
  assert.match(guardText, /검토 메모/);
  assert.match(guardText, /근거 불일치/);
  assert.match(guardText, /상태 불일치/);
  assert.match(guardText, /수정 요청/);
  assert.match(guardText, /오류 처리 및 재검증 이력/);
  detailTabs.find(tab => tab.dataset.detailTab === 'events').listeners.click();
  assert.match(element('all-event-records').children[1].children[0].textContent, /#3/);
  assert.match(element('all-event-records').children[1].children[3].textContent, /preserved/);
  assert.equal(detailSections.find(section => section.dataset.detailSection === 'events').hidden, false);
});

test('Guard summary exposes nested E warnings separately from passed verdicts and final report', async () => {
  const warning = {code: 'number_not_in_source', severity: 'warning', detail: '원문 수치 근거를 추가 확인해야 합니다.'};
  const check = {
    stage: 'report', attempt: 2, passed: true, mode: 'live',
    python: {passed: true, issues: []},
    llm: {enabled: true, executed: true, passed: true, reviewer: 'E', origin: 'live',
      review: {speech: '검토문에서 일부 수치 확인이 필요하다고 언급했습니다.', issues: [warning]}},
  };
  const run = {
    run_id: 'guard-nested-warning', status: 'awaiting_final_approval', request: {mode: 'live', targets: []},
    organization: {departments: {}}, agent_states: {}, guard_history: [check],
    verification: {issues: [warning]},
  };
  const {element, detailTabs} = loadOfficeApp({run, events: [], search: '?run_id=guard-nested-warning'});
  await new Promise(resolve => setImmediate(resolve));
  element('view-run-details').listeners.click();
  detailTabs.find(tab => tab.dataset.detailTab === 'verification').listeners.click();
  const guardText = treeText(element('verification-records'));
  assert.match(guardText, /통과 · 잔여 경고 있음/);
  assert.match(guardText, /현재 잔여 경고/);
  assert.match(guardText, /number_not_in_source/);
  assert.match(guardText, /검토문에서 일부 수치 확인이 필요/);
  assert.doesNotMatch(guardText, /저장된 E 이슈 없음/);
  await element('review-final-button').listeners.click();
  const finalGuard = treeText(element('final-report-guard'));
  assert.match(finalGuard, /전체 Guard · 통과 · 잔여 경고 있음/);
  assert.match(finalGuard, /비차단 경고 · 1건/);
  assert.match(finalGuard, /차단 이슈 · 없음/);
  assert.match(finalGuard, /number_not_in_source/);
  assert.match(treeText(element('final-report-meta')), /Live 실행/);
});

test('Guard keeps Python failure, E pass, blocking issues, and missing E execution distinct', async () => {
  const run = {
    run_id: 'guard-independent-verdicts', status: 'guard_failed', request: {mode: 'mock', targets: []},
    organization: {departments: {}}, agent_states: {}, guard_history: [{
      stage: 'collection', attempt: 2, passed: false, mode: 'mock',
      python: {passed: false, issues: [{code: 'PY-NUMBER', severity: 'blocking', detail: '수치가 원문과 다릅니다.'}]},
      llm: {enabled: true, executed: true, passed: true, review: {speech: '텍스트 검토 의견', issues: [{code: 'E-NUMBER', severity: 'warning', detail: '수치 확인 권고'}]}},
    }, {
      stage: 'plan', attempt: 1, passed: null, mode: 'mock',
      python: {passed: null, issues: []}, llm: {enabled: true, executed: false},
    }],
    verification: {issues: [{code: 'PY-NUMBER', severity: 'blocking', detail: '수치가 원문과 다릅니다.'}]},
  };
  const {element, detailTabs} = loadOfficeApp({run, events: [], search: '?run_id=guard-independent-verdicts'});
  await new Promise(resolve => setImmediate(resolve));
  element('view-run-details').listeners.click();
  detailTabs.find(tab => tab.dataset.detailTab === 'verification').listeners.click();
  const guardText = treeText(element('verification-records'));
  assert.match(guardText, /실패/);
  assert.match(guardText, /통과 · 잔여 경고 있음/);
  assert.match(guardText, /차단 이슈/);
  assert.match(guardText, /수치가 원문과 다릅니다/);
  assert.match(guardText, /미실행/);
  assert.match(guardText, /Mock/);
});

test('Guard summary opens the verification tab and missing checks stay an explicit empty state', async () => {
  const run = {run_id: 'guard-empty', status: 'completed', request: {mode: 'mock', targets: []}, organization: {departments: {}}, agent_states: {}};
  const {element, detailTabs, detailSections} = loadOfficeApp({run, events: [], search: '?run_id=guard-empty'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('activity-guard-summary').attributes.role, 'button');
  element('activity-guard-summary').listeners.click();
  assert.equal(element('run-detail-view').hidden, false);
  assert.equal(detailTabs.find(tab => tab.dataset.detailTab === 'verification').attributes['aria-selected'], 'true');
  assert.equal(detailSections.find(section => section.dataset.detailSection === 'verification').hidden, false);
  const guardText = treeText(element('verification-records'));
  assert.match(guardText, /검증 기록 없음/);
  assert.doesNotMatch(guardText, /통과 항목.*0/);
});

test('Guard details follow the replay event position and restore live saved checks', async () => {
  const run = {
    run_id: 'guard-replay', status: 'completed', request: {mode: 'mock', targets: []}, organization: {departments: {}}, agent_states: {},
    guard_history: [{stage: 'report', attempt: 2, passed: true, python: {passed: true, issues: []}, llm: {executed: true, passed: true, reviewer: 'E', review: {speech: '최종 검토 통과'}}}],
  };
  const events = [
    {seq: 1, kind: 'guard_checked', stage: 'report', attempt: 1, passed: false, python: {passed: false, issues: [{code: 'P1', detail: '첫 검증 실패'}]}, llm: {executed: false}},
    {seq: 2, kind: 'guard_checked', stage: 'report', attempt: 2, passed: true, python: {passed: true, issues: []}, llm: {executed: true, passed: true, reviewer: 'E', review: {speech: '최종 검토 통과'}}},
  ];
  const {element} = loadOfficeApp({run, events, search: '?run_id=guard-replay'});
  await new Promise(resolve => setImmediate(resolve));
  element('playback-first').listeners.click();
  let guardText = treeText(element('verification-records'));
  assert.match(guardText, /첫 검증 실패/);
  assert.doesNotMatch(guardText, /최종 검토 통과/);
  element('playback-live').listeners.click();
  guardText = treeText(element('verification-records'));
  assert.match(guardText, /최종 검토 통과/);
});

test('final approval uses the stored draft and actual final decision contract with issue acknowledgement', async () => {
  const run = {
    run_id: 'final-run', status: 'awaiting_final_approval', revision: 2,
    request: {mode: 'mock', targets: [{company: '기업', fiscal_year: 2025}]},
    organization: {departments: {}}, agent_states: {}, verification: {issues: [{code: 'WARN', severity: 'warning', detail: '확인 필요'}]},
  };
  const {element, calls, getRun} = loadOfficeApp({run, events: [{seq: 1, kind: 'guard_checked', passed: true}], search: '?run_id=final-run'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('review-final-button').hidden, false);
  element('review-final-button').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.some(call => call.url.endsWith('/report?final=false')), true);
  assert.equal(treeText(element('final-report-content')).trim(), 'Stored report draft');
  assert.equal(element('final-review-state').textContent, '검증 이슈 확인 및 인지가 필요합니다.');
  assert.equal(element('approve-final').disabled, true);
  element('final-acknowledge').checked = true;
  element('final-acknowledge').listeners.change();
  assert.equal(element('approve-final').disabled, false);
  element('approve-final').listeners.click();
  element('approve-final').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  const approval = calls.find(call => call.options.method === 'POST' && call.url.endsWith('/decisions/final'));
  assert.ok(approval);
  assert.equal(calls.filter(call => call.options.method === 'POST' && call.url.endsWith('/decisions/final')).length, 1);
  const payload = JSON.parse(approval.options.body);
  assert.deepEqual({...payload, decision_id: 'stable-id-omitted'}, {
    decision_id: 'stable-id-omitted', actor: 'A', approve: true, comment: '', acknowledge_partial: true,
  });
  assert.equal(typeof payload.decision_id, 'string');
  assert.equal(getRun().status, 'completed');
  assert.equal(calls.some(call => call.url.endsWith('/report?final=true')), true);
  assert.match(treeText(element('final-report-approval')), /최종 승인 완료/);
  assert.equal(element('final-review-state').textContent, '완료 상태 · 최종 보고서');
});

test('final Markdown renders safe document blocks, source anchors, outline, and linked Guard summary', async () => {
  const target = {company: '한빛전자', corp_code: '00123456', fiscal_year: 2025, scope: 'consolidated', rcept_no: '20260312000711'};
  const targetKey = [target.corp_code, target.fiscal_year, target.scope, target.rcept_no].join('_');
  const run = {
    run_id: 'markdown-report', status: 'awaiting_final_approval', request: {mode: 'mock', targets: [target]},
    organization: {departments: {}}, agent_states: {}, guard_history: [{stage: 'report', passed: true, python: {passed: true, issues: []}, llm: {executed: true, passed: true}}],
    verification: {issues: [{code: 'WARN', severity: 'warning', detail: '설명 보완 필요'}]}, guard_retries: {'r1:report': 1},
    evidences: {[targetKey]: [{evidence_id: 'S1', source_file: '사업보고서.pdf', pdf_page: 32, text: '영업이익 관련 주석 원문'}]},
  };
  const reportText = [
    '# 한빛전자 재무 분석', '', '2025년 연결 기준 **영업이익**은 `120억원`입니다.', '',
    '## 핵심 지표', '', '| 항목 | 금액 |', '| --- | ---: |', '| 매출 | 1,000억원 |', '',
    '1. 전년 대비 변동 원인', '2. 현금흐름', '', '- 위험 요인', '- 개선 사항', '',
    '> 원문 주석 기준으로 확인했습니다.', '', '### 근거', '', `- [${targetKey}.S1] 사업보고서.pdf / PDF 32쪽`, '',
    '```html', '<script>alert(1)</script>', '```'
  ].join('\n');
  const {element, calls, detailTabs} = loadOfficeApp({run, reportText, events: [{seq: 4, kind: 'approval_requested', stage: 'final'}], search: '?run_id=markdown-report'});
  const meta = element('final-report-meta');
  const replaceMeta = meta.replaceChildren.bind(meta);
  meta.replaceChildren = (...children) => {
    replaceMeta(...children);
    Object.defineProperty(meta.children, 'find', {value: undefined, configurable: true});
  };
  await new Promise(resolve => setImmediate(resolve));
  await element('review-final-button').listeners.click();
  assert.ok(calls.some(call => call.url.endsWith('/report?final=false')));
  const doc = element('final-report-content');
  assert.equal(doc.children[0].tagName, 'H1');
  assert.equal(collectNodes(doc, node => node.tagName === 'TABLE').length, 1);
  assert.equal(collectNodes(doc, node => node.tagName === 'OL').length, 1);
  assert.equal(collectNodes(doc, node => node.tagName === 'UL').length, 2);
  assert.equal(collectNodes(doc, node => node.tagName === 'BLOCKQUOTE').length, 1);
  assert.equal(collectNodes(doc, node => node.tagName === 'PRE').length, 1);
  assert.equal(collectNodes(doc, node => node.tagName === 'SCRIPT').length, 0);
  assert.match(treeText(doc), /<script>alert\(1\)<\/script>/);
  assert.match(treeText(element('final-report-meta')), /한빛전자.*2025년.*연결.*실행 ID/);
  assert.match(treeText(element('final-report-guard')), /통과.*설명 보완 필요.*보완 횟수/);
  assert.match(treeText(element('final-report-sources')), /사업보고서\.pdf.*PDF 32쪽/);
  assert.equal(collectNodes(element('final-report-toc'), node => node.className === 'report-toc-button').length, 3);
  assert.equal(collectNodes(doc, node => node.className === 'report-evidence-link').length, 1);
  element('final-report-guard-link').listeners.click();
  assert.equal(detailTabs.find(tab => tab.dataset.detailTab === 'verification').attributes['aria-selected'], 'true');
});

test('final report rejection requires a reason and uses the supported final decision contract', async () => {
  const run = {
    run_id: 'reject-final-run', status: 'awaiting_final_approval', revision: 3,
    request: {mode: 'mock', targets: [{company: '기업', fiscal_year: 2025}]}, organization: {departments: {}}, agent_states: {},
  };
  const {element, calls, getRun} = loadOfficeApp({run, reportText: '# 검토할 초안', search: '?run_id=reject-final-run'});
  await new Promise(resolve => setImmediate(resolve));
  element('review-final-button').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  element('reject-final').listeners.click();
  assert.equal(element('final-reject-wrap').hidden, false);
  element('submit-final-reject').listeners.click();
  assert.equal(calls.some(call => call.options.method === 'POST' && call.url.endsWith('/decisions/final')), false);
  element('final-reject-comment').value = '영업이익 산식의 원문 근거를 보완해 주세요.';
  element('submit-final-reject').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  const rejection = calls.find(call => call.options.method === 'POST' && call.url.endsWith('/decisions/final'));
  assert.ok(rejection);
  assert.deepEqual(JSON.parse(rejection.options.body), {
    decision_id: JSON.parse(rejection.options.body).decision_id,
    actor: 'A', approve: false, comment: '영업이익 산식의 원문 근거를 보완해 주세요.', acknowledge_partial: false,
  });
  assert.equal(getRun().status, 'needs_revision');
  assert.equal(element('approve-final').hidden, true);
  assert.match(element('final-review-state').textContent, /보완 대기/);
  assert.match(element('final-feedback').textContent, /보완 요청이 저장/);
});

test('missing draft and unsupported PDF output are reported without creating a fake document', async () => {
  const run = {run_id: 'missing-report', status: 'awaiting_final_approval', request: {mode: 'mock', targets: []}, organization: {departments: {}}, agent_states: {}};
  const {element, calls} = loadOfficeApp({run, reportFailure: true, search: '?run_id=missing-report'});
  await new Promise(resolve => setImmediate(resolve));
  element('review-final-button').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(element('final-review-state').textContent, '보고서 조회 실패');
  assert.equal(element('approve-final').disabled, true);
  assert.equal(collectNodes(element('final-report-section'), node => node.id === 'download-report-pdf').length, 0);
  assert.ok(calls.some(call => call.url.endsWith('/report?final=false')));
});

test('blocking verification issues prevent a final decision request and failed approval remains pending', async () => {
  const blockedRun = {
    run_id: 'blocked-final-run', status: 'awaiting_final_approval', request: {targets: []}, organization: {departments: {}},
    verification: {issues: [{code: 'BLOCK', severity: 'blocking', detail: '차단 이슈'}]},
  };
  const blocked = loadOfficeApp({run: blockedRun, events: [], search: '?run_id=blocked-final-run'});
  await new Promise(resolve => setImmediate(resolve));
  blocked.element('review-final-button').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(blocked.element('approve-final').disabled, true);
  blocked.element('approve-final').listeners.click();
  assert.equal(blocked.calls.some(call => call.options.method === 'POST' && call.url.endsWith('/decisions/final')), false);

  const failedRun = {...blockedRun, run_id: 'failed-final-run', verification: {issues: []}};
  const failed = loadOfficeApp({run: failedRun, events: [], finalDecisionFailure: true, search: '?run_id=failed-final-run'});
  await new Promise(resolve => setImmediate(resolve));
  failed.element('review-final-button').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  failed.element('approve-final').listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(failed.element('final-feedback').textContent, /final decision failed/);
  assert.equal(failed.getRun().status, 'awaiting_final_approval');
});

test('switching between completed runs replaces the report and returning restores the matching report', async () => {
  const runA = qaRun('completed-A', 'completed');
  const runB = qaRun('completed-B', 'completed');
  const runs = [runA, runB];
  const reports = {[runA.run_id]: {final: '# final-report-A'}, [runB.run_id]: {final: '# final-report-B'}};
  const {element} = loadOfficeApp({runs, reports, fetch: qaFetch({runs, events: {}, reports})});
  await settleUi();
  await element('history-list').children[0].listeners.click();
  await settleUi();
  await element('view-final-report').listeners.click();
  assert.match(treeText(element('final-report-content')), /final-report-A/);
  assert.match(treeText(element('final-report-meta')), /completed-A/);

  await element('history-list').children[1].listeners.click();
  await settleUi();
  assert.match(treeText(element('final-report-content')), /final-report-B/);
  assert.doesNotMatch(treeText(element('final-report-content')), /final-report-A/);
  assert.match(treeText(element('final-report-meta')), /completed-B/);

  await element('history-list').children[0].listeners.click();
  await settleUi();
  assert.match(treeText(element('final-report-content')), /final-report-A/);
  assert.doesNotMatch(treeText(element('final-report-content')), /final-report-B/);
  assert.match(treeText(element('final-report-meta')), /completed-A/);
});

test('an open report panel follows the new run status and loads its draft instead of the previous final report', async () => {
  const completed = qaRun('completed-run', 'completed');
  const awaiting = qaRun('awaiting-run', 'awaiting_final_approval');
  const runs = [completed, awaiting];
  const reports = {[completed.run_id]: {final: '# completed-final'}, [awaiting.run_id]: {draft: '# awaiting-draft'}};
  const {element, calls} = loadOfficeApp({runs, reports, fetch: qaFetch({runs, events: {}, reports})});
  await settleUi();
  await element('history-list').children[0].listeners.click();
  await settleUi();
  await element('view-final-report').listeners.click();
  assert.match(treeText(element('final-report-content')), /completed-final/);

  await element('history-list').children[1].listeners.click();
  await settleUi();
  assert.match(treeText(element('final-report-content')), /awaiting-draft/);
  assert.doesNotMatch(treeText(element('final-report-content')), /completed-final/);
  assert.ok(calls.some(call => call.url.endsWith('/report?final=false')));
  assert.equal(element('approve-final').hidden, false);
  assert.equal(element('approve-final').disabled, false);
});

test('switching from a report to a run without a report clears it and closes the report panel', async () => {
  const completed = qaRun('completed-with-report', 'completed');
  const noReport = qaRun('failed-without-report', 'failed');
  const runs = [completed, noReport];
  const reports = {[completed.run_id]: {final: '# private-report-A'}};
  const {element} = loadOfficeApp({runs, reports, fetch: qaFetch({runs, events: {}, reports})});
  await settleUi();
  await element('history-list').children[0].listeners.click();
  await settleUi();
  await element('view-final-report').listeners.click();
  assert.match(treeText(element('final-report-content')), /private-report-A/);

  await element('history-list').children[1].listeners.click();
  await settleUi();
  assert.equal(element('run-detail-view').hidden, true);
  assert.doesNotMatch(treeText(element('final-report-content')), /private-report-A/);
  assert.match(treeText(element('final-report-content')), /새 실행의 보고서를 확인/);
});

test('a late report response from the previous run cannot replace current report text or metadata', async () => {
  const runA = qaRun('late-report-A', 'completed');
  const runB = qaRun('current-report-B', 'completed');
  const runs = [runA, runB];
  const pendingA = deferred();
  const reports = {[runB.run_id]: {final: '# report-B'}};
  const reportHandlers = {[runA.run_id]: () => pendingA.promise};
  const {element} = loadOfficeApp({runs, fetch: qaFetch({runs, events: {}, reports, reportHandlers})});
  await settleUi();
  await element('history-list').children[0].listeners.click();
  await settleUi();
  const oldReportRequest = element('view-final-report').listeners.click();
  await settleUi();

  await element('history-list').children[1].listeners.click();
  await settleUi();
  assert.match(treeText(element('final-report-content')), /report-B/);
  pendingA.resolve(textResponse('# late-report-A'));
  await oldReportRequest;
  await settleUi();
  assert.match(treeText(element('final-report-content')), /report-B/);
  assert.doesNotMatch(treeText(element('final-report-content')), /late-report-A/);
  assert.match(treeText(element('final-report-meta')), /current-report-B/);
});

test('late run-detail and event responses from another run are ignored', async () => {
  const runA = qaRun('late-detail-A', 'completed');
  const runB = qaRun('detail-B', 'completed');
  const runs = [runA, runB];
  const pendingA = deferred();
  const pendingEventsA = deferred();
  const {element} = loadOfficeApp({runs, fetch: qaFetch({runs, events: {[runB.run_id]: [{seq: 1, kind: 'agent_message', message: {speech: 'only-B-event'}}]}, reports: {},
    detailHandlers: {[runA.run_id]: () => pendingA.promise}, eventHandlers: {[runA.run_id]: () => pendingEventsA.promise}})});
  await settleUi();
  const oldLoad = element('history-list').children[0].listeners.click();
  await settleUi();
  await element('history-list').children[1].listeners.click();
  await settleUi();
  pendingA.resolve(jsonResponse(runA));
  pendingEventsA.resolve(jsonResponse([{seq: 9, kind: 'agent_message', message: {speech: 'stale-A-event'}}]));
  await oldLoad;
  await settleUi();
  assert.equal(element('run-id').textContent.includes(runB.run_id), true);
  assert.match(element('run-company').textContent, new RegExp(runB.request.targets[0].company));
  assert.match(treeText(element('event-list')), /only-B-event/);
  assert.doesNotMatch(treeText(element('event-list')), /stale-A-event/);
});

test('a late failure from the previous run cannot change current error state or schedule another retry', async () => {
  const runA = qaRun('late-error-A', 'completed');
  const runB = qaRun('error-B', 'completed');
  const runs = [runA, runB];
  const pendingA = deferred();
  const {element, timers} = loadOfficeApp({runs, fetch: qaFetch({runs, events: {}, reports: {}, detailHandlers: {[runA.run_id]: () => pendingA.promise}})});
  await settleUi();
  const oldLoad = element('history-list').children[0].listeners.click();
  await settleUi();
  await element('history-list').children[1].listeners.click();
  await settleUi();
  const retriesBefore = timers.filter(timer => timer.delay === 5000 && !timer.cleared).length;
  pendingA.reject(new Error('stale run A failure'));
  await oldLoad;
  assert.equal(element('run-error').hidden, true);
  assert.doesNotMatch(element('run-error').textContent, /stale run A/);
  assert.equal(timers.filter(timer => timer.delay === 5000 && !timer.cleared).length, retriesBefore);
});

test('fast run switches discard earlier polls and do not append old run events', async () => {
  const runA = qaRun('rapid-A', 'researching');
  const runB = qaRun('rapid-B', 'researching');
  const runC = qaRun('rapid-C', 'completed');
  runA.updated_at = '2026-01-01T00:00:00Z';
  runB.updated_at = '2026-01-02T00:00:00Z';
  runC.updated_at = '2026-01-03T00:00:00Z';
  const runs = [runA, runB, runC];
  const lateA = deferred();
  const lateB = deferred();
  let aLoads = 0;
  let bLoads = 0;
  const detailHandlers = {
    [runA.run_id]: () => ++aLoads === 1 ? jsonResponse(runA) : lateA.promise,
    [runB.run_id]: () => ++bLoads === 1 ? lateB.promise : jsonResponse(runB),
  };
  const eventHandlers = {[runA.run_id]: () => jsonResponse([{seq: 1, kind: 'agent_message', speech: 'A-event'}])};
  const reports = {[runC.run_id]: {final: '# report-C'}};
  const {element, timers} = loadOfficeApp({runs, fetch: qaFetch({runs, events: {[runB.run_id]: [{seq: 1, kind: 'agent_message', speech: 'B-event'}]}, reports, detailHandlers, eventHandlers})});
  await settleUi();
  await element('history-list').children[0].listeners.click();
  const pollA = timers.find(timer => timer.delay === 2500 && !timer.cleared);
  assert.ok(pollA);
  pollA.cleared = true;
  const pollPromise = pollA.fn();
  await settleUi();

  const loadB = element('history-list').children[1].listeners.click();
  await settleUi();
  await element('history-list').children[2].listeners.click();
  await settleUi();
  lateB.resolve(jsonResponse(runB));
  lateA.resolve(jsonResponse(runA));
  await Promise.all([loadB, pollPromise]);
  await settleUi();
  assert.equal(element('run-id').textContent.includes(runC.run_id), true);
  assert.doesNotMatch(treeText(element('event-list')), /A-event|B-event/);
  assert.equal(timers.filter(timer => timer.delay === 2500 && !timer.cleared).length, 0);
});

test('ordinary polling preserves selected agent and log filter for the same run', async () => {
  const run = qaRun('stable-poll-run', 'researching', {organization: {departments: {
    research: {leader: 'C', members: ['D'], name: '조사'},
  }}});
  let detailCalls = 0;
  let eventCalls = 0;
  const nextEvents = deferred();
  const {element, timers, eventFilters} = loadOfficeApp({runs: [run], search: '?run_id=stable-poll-run', fetch: qaFetch({runs: [run], events: {}, reports: {},
    detailHandlers: {[run.run_id]: () => { detailCalls += 1; return jsonResponse(run); }},
    eventHandlers: {[run.run_id]: () => { eventCalls += 1; return eventCalls === 1 ? jsonResponse([{seq: 1, kind: 'agent_message', agent_id: 'C', speech: 'initial'}]) : nextEvents.promise; }},
  })});
  await settleUi();
  const node = collectNodes(element('agent-canvas'), item => item.dataset.agentId === 'C')[0];
  assert.ok(node);
  node.listeners.click();
  eventFilters.find(filter => filter.dataset.eventFilter === 'report').listeners.click();
  const poll = timers.find(timer => timer.delay === 2500 && !timer.cleared);
  assert.ok(poll);
  poll.cleared = true;
  const refresh = poll.fn();
  await settleUi();
  nextEvents.resolve(jsonResponse([{seq: 2, kind: 'agent_message', agent_id: 'C', speech: 'next'}]));
  await refresh;
  assert.equal(eventFilters.find(filter => filter.dataset.eventFilter === 'report').attributes['aria-pressed'], 'true');
  assert.equal(collectNodes(element('agent-canvas'), item => item.dataset.agentId === 'C' && /is-selected/.test(item.className)).length, 1);
  assert.match(element('activity-log-scope').textContent, /C/);
});

test('final approval stays disabled until the current run draft is rendered and cannot target the prior report', async () => {
  const runA = qaRun('approval-report-A', 'awaiting_final_approval');
  const runB = qaRun('approval-report-B', 'awaiting_final_approval');
  const runs = [runA, runB];
  const pendingB = deferred();
  const reports = {[runA.run_id]: {draft: '# draft-A'}};
  const {element, calls} = loadOfficeApp({runs, fetch: qaFetch({runs, events: {}, reports, reportHandlers: {[runB.run_id]: () => pendingB.promise}})});
  await settleUi();
  await element('history-list').children[0].listeners.click();
  await settleUi();
  await element('review-final-button').listeners.click();
  assert.match(treeText(element('final-report-content')), /draft-A/);
  assert.equal(element('approve-final').disabled, false);

  await element('history-list').children[1].listeners.click();
  await settleUi();
  assert.match(treeText(element('final-report-meta')), /approval-report-B/);
  assert.equal(element('approve-final').disabled, true);
  await element('approve-final').listeners.click();
  assert.equal(calls.some(call => call.options.method === 'POST' && call.url.endsWith('/decisions/final')), false);

  pendingB.resolve(textResponse('# draft-B'));
  await settleUi();
  assert.match(treeText(element('final-report-content')), /draft-B/);
  assert.doesNotMatch(treeText(element('final-report-content')), /draft-A/);
  assert.equal(element('approve-final').disabled, false);
});


test('execution recovery is included after the failed task in the error and recovery tab', async () => {
  const run = {
    run_id: 'recovery-detail-run', status: 'interrupted', request: {mode: 'mock', targets: []},
    organization: {departments: {writing: {leader: 'F', members: [], name: 'writing'}}}, agent_states: {F: {status: 'failed'}},
  };
  const events = [
    {seq: 675, created_at: '2026-12-10T14:46:31.394927Z', kind: 'agent_task_failed', agent_id: 'F', task_id: 'writing:F:2', error_type: 'CancelledError'},
    {seq: 676, created_at: '2026-12-10T14:47:32.653938Z', kind: 'execution_recovered', task: {task_id: 'writing:F:2', department: 'writing', actor: 'F', work: 'writing_report'}},
  ];
  const {element, detailTabs} = loadOfficeApp({run, events, search: '?run_id=recovery-detail-run'});
  await new Promise(resolve => setImmediate(resolve));
  element('view-run-details').listeners.click();
  detailTabs.find(tab => tab.dataset.detailTab === 'errors').listeners.click();
  const text = treeText(element('error-records'));
  assert.ok(text.indexOf('#675') >= 0);
  assert.ok(text.indexOf('#676') > text.indexOf('#675'));
  assert.match(text, /CancelledError/);
  assert.ok(text.includes('\uC2E4\uD589 \uBCF5\uAD6C\u00B7\uC7AC\uAC1C'));
  assert.match(text, /writing_report/);
});

test('Guard rollback and exhausted events remain visible in the error and recovery tab', async () => {
  const run = {run_id: 'guard-recovery-detail', status: 'guard_failed', request: {mode: 'mock', targets: []}, organization: {departments: {}}, agent_states: {}};
  const events = [
    {seq: 20, created_at: '2026-12-10T14:00:00Z', kind: 'guard_rollback', stage: 'collection', attempt: 1, feedback: 'repair requested'},
    {seq: 21, created_at: '2026-12-10T14:01:00Z', kind: 'guard_exhausted', stage: 'collection', attempt: 2},
  ];
  const {element, detailTabs} = loadOfficeApp({run, events, search: '?run_id=guard-recovery-detail'});
  await new Promise(resolve => setImmediate(resolve));
  element('view-run-details').listeners.click();
  detailTabs.find(tab => tab.dataset.detailTab === 'errors').listeners.click();
  const text = treeText(element('error-records'));
  assert.ok(text.indexOf('#20') >= 0);
  assert.ok(text.indexOf('#21') > text.indexOf('#20'));
  assert.match(text, /guard_rollback/);
  assert.match(text, /guard_exhausted/);
});

test('normal execution shows no fabricated recovery record', async () => {
  const run = {run_id: 'no-recovery-detail', status: 'completed', request: {mode: 'mock', targets: []}, organization: {departments: {}}, agent_states: {}};
  const events = [{seq: 1, created_at: '2026-01-01T00:00:00Z', kind: 'task_completed', work: 'normal task'}];
  const {element, detailTabs} = loadOfficeApp({run, events, search: '?run_id=no-recovery-detail'});
  await new Promise(resolve => setImmediate(resolve));
  element('view-run-details').listeners.click();
  detailTabs.find(tab => tab.dataset.detailTab === 'errors').listeners.click();
  const text = treeText(element('error-records'));
  assert.equal(element('error-records').children.length, 2);
  assert.ok(!text.includes('\uC2E4\uD589 \uBCF5\uAD6C\u00B7\uC7AC\uAC1C'));
});

test('error and recovery events in the detail tab follow the replay cursor and latest position', async () => {
  const run = {run_id: 'recovery-replay-detail', status: 'interrupted', request: {mode: 'mock', targets: []}, organization: {departments: {}}, agent_states: {}};
  const events = [
    {seq: 675, kind: 'agent_task_failed', agent_id: 'F', error_type: 'CancelledError'},
    {seq: 676, kind: 'execution_recovered', task: {actor: 'F', department: 'writing', work: 'writing_report'}},
  ];
  const {element, detailTabs} = loadOfficeApp({run, events, search: '?run_id=recovery-replay-detail'});
  await new Promise(resolve => setImmediate(resolve));
  element('playback-first').listeners.click();
  element('view-run-details').listeners.click();
  detailTabs.find(tab => tab.dataset.detailTab === 'errors').listeners.click();
  let text = treeText(element('error-records'));
  assert.match(text, /#675/);
  assert.doesNotMatch(text, /#676/);
  element('playback-next').listeners.click();
  text = treeText(element('error-records'));
  assert.ok(text.indexOf('#676') > text.indexOf('#675'));
  element('playback-live').listeners.click();
  text = treeText(element('error-records'));
  assert.ok(text.indexOf('#676') > text.indexOf('#675'));
});
