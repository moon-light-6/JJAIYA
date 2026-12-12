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
  setAttribute(name, value) { this.attributes[name] = value; }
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
  const calls = [];
  const timers = [];
  let createdRun = options.run || null;
  const events = [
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
    createElement: tag => new Element(tag),
    querySelectorAll(selector) {
      if (selector === 'img[data-icon]') return [];
      if (selector === '.quick-card') return quickCards;
      if (selector === '.year-option[data-year]') return years.slice(0, 2);
      if (selector === '.year-option') return years;
      if (selector === '.scope-option') return scopes;
      return [];
    }
  };
  const fetch = async (url, options = {}) => {
    calls.push({url, options});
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
    if (url.includes('/events?after=')) return {ok: true, status: 200, json: async () => events.filter(event => event.seq > Number(new URLSearchParams(url.split('?')[1]).get('after') || 0))};
    if (createdRun && url === '/api/office/runs/' + createdRun.run_id) return {ok: true, status: 200, json: async () => createdRun};
    return {ok: true, status: 200, json: async () => []};
  };
  const context = {document, fetch, URLSearchParams, window: {scrollTo() {}, location: {search: options.search || '', pathname: '/'}, history: {replaceState() {}}}, console,
    setTimeout(fn, delay) { timers.push({fn, delay}); return timers.length; }, clearTimeout() {}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../frontend/office/app.js'), 'utf8'), context);
  return {element, years, scopes, quickCards, calls, timers, getRun: () => createdRun};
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
  assert.match(element('run-mode-note').textContent, /모의 실행/);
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
