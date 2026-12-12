// 로컬 승인 화면은 서버의 상태를 표시하며 승인 여부를 자체적으로 추측하지 않는다.
const $ = id => document.getElementById(id);
let active = '', state = null, polling = false, canRunLive = false, lastEventSeq = 0, eventCache = [];

// 화면의 공급자 이름을 기존 서버 모델 키로 변환한다. 모델 ID와 API 키는 서버 설정에 남긴다.
const agentRoles = {B:'계획',C:'재무 조사',D:'문서 조사',E:'독립 검증',F:'보고서 작성'};
const statusNames = {planning:'조사 계획을 준비하고 있습니다',awaiting_plan_approval:'사람 총괄의 조사 계획 승인을 기다립니다',
  ready:'계획이 승인되어 조사를 시작할 수 있습니다',researching:'자료를 수집하고 조사하고 있습니다',verifying:'수치와 근거를 검증하고 있습니다',
  writing:'보고서 초안을 작성하고 있습니다',awaiting_final_approval:'사람 총괄의 최종 보고서 검토를 기다립니다',
  needs_revision:'보완 요청을 받아 재작업을 기다립니다',completed:'최종 승인이 완료되었습니다',guard_failed:'Agent Guard 보완 후에도 오류가 남아 중단되었습니다',budget_exhausted:'실행 한도에 도달하여 중단되었습니다',failed:'오류로 실행이 중단되었습니다',interrupted:'실행 중단 · 이어하기 가능',action_required:'사용자 조치 필요'};
const phaseNames = {initial:'조사 계획 회의',planning:'조사 계획 회의',intermediate:'조사 결과 중간 회의',intermediate_followup:'추가 조사 공유 회의',human_question_reply:'사람 총괄 질의 응답'};
const number = value => Number(value || 0).toLocaleString('ko-KR');
const issueCategory = issue => ({actual_error:'실제 오류',missing_data:'자료 부족',unsupported:'기능 미지원',
  unclear_basis:'기준 불명확',review_required:'해석 검토 필요'}[issue.category] || (issue.severity === 'blocking' ? '진행 차단' : '주의'));
const modeName = mode => mode === 'live' ? '실제 실행' : '모의 실행';
const scopeName = scope => scope === 'separate' ? '별도재무제표' : '연결재무제표';
const modelName = key => ({large:'GPT · gpt-6-luna',small:'GPT · gpt-6-luna',gpt6:'GPT · gpt-6-luna',
  claude:'Claude',deepseek:'딥시크',gemini:'제미나이'}[key] || key || '서버 기본 모델');

function buildModelSelectors() {
  // 사람 A를 제외한 5명에게 동일한 네 공급자 선택 항목을 제공한다.
  for (const [id, role] of Object.entries(agentRoles)) {
    const box = document.createElement('div'), label = document.createElement('label'), select = document.createElement('select');
    label.htmlFor = select.id = 'model-' + id;
    label.textContent = id + ' · ' + role;
    for (const [key, name] of [['gpt','GPT'],['claude','Claude'],['deepseek','딥시크'],['gemini','제미나이']]) select.add(new Option(name, key));
    box.append(label, select);
    $('agent-models').append(box);
  }
}

function selectedModels() {
  return Object.fromEntries(Object.keys(agentRoles).map(id => {
    const value = $('model-' + id).value;
    return [id, value === 'gpt' ? 'gpt6' : value];
  }));
}

function paragraph(parent, text, tag = 'p') {
  // 저장된 문서와 모델 출력도 HTML로 해석하지 않고 텍스트로만 표시한다.
  const element = document.createElement(tag);
  element.textContent = text;
  parent.append(element);
  return element;
}

function targetName(run, key) {
  return run.request.targets.find(t => [t.corp_code,t.fiscal_year,t.scope,t.rcept_no].join('_') === key)?.company || '조사 대상';
}

function showPlan(run) {
  const box = $('plan');
  box.replaceChildren();
  if (!Object.keys(run.plans || {}).length) {
    paragraph(box, run.status === 'planning' ? 'AI들이 요구사항과 조사 범위를 논의하고 있습니다. 아래에서 회의 진행을 확인하세요.' : '작성된 조사 계획이 없습니다.');
    return;
  }
  if (run.token_budget) {
    const budget = run.token_budget, card = document.createElement('article');
    card.className = 'card';
    paragraph(card, budget.proposed_by === 'B' ? 'B의 업무별 토큰 배분안 · 계획 승인에 포함' : '임시 예산 배분 · B의 제안 준비 중', 'h3');
    paragraph(card, '총 ' + number(budget.total_tokens) + '토큰 · 공통 예비분 초기 ' + number(budget.contingency_tokens) +
      '토큰 · 현재 잔여 ' + number(run.usage?.contingency_tokens ?? budget.contingency_tokens) + '토큰');
    for (const [id, allocation] of Object.entries(budget.allocations)) {
      paragraph(card, id + ' ' + agentRoles[id] + ': ' + number(allocation.tokens) + '토큰 · ' + allocation.reason);
    }
    paragraph(card, 'E의 최종 검증 보호분: ' + number(budget.final_verification_tokens) + '토큰 (E 배정액에 포함)');
    paragraph(card, '그중 마지막 의미 검토 Guard 보호분: ' + number(budget.final_review_tokens) + '토큰');
    paragraph(card, budget.rationale);
    box.append(card);
  }
  for (const [key, plan] of Object.entries(run.plans)) {
    const card = document.createElement('article');
    card.className = 'card';
    paragraph(card, (plan.company || targetName(run,key)) + ' · ' + (plan.years || []).join(', ') + '년 · ' + scopeName(plan.scope), 'h3');
    paragraph(card, '조사 목적: ' + (plan.objective || run.request.request));
    const target = run.request.targets.find(t => [t.corp_code,t.fiscal_year,t.scope,t.rcept_no].join('_') === key);
    if (target) paragraph(card, '기업 고유번호: ' + target.corp_code + ' · 공시 접수번호: ' + target.rcept_no);
    for (const topic of plan.subtopics || []) {
      paragraph(card, topic.title || topic.id, 'h4');
      const questions = document.createElement('ul');
      for (const question of topic.questions || []) paragraph(questions, question, 'li');
      card.append(questions);
      if (topic.metrics?.length) paragraph(card, '확인할 지표: ' + topic.metrics.join(', '));
      if (topic.db_items?.length) paragraph(card, '재무 DB에서 조회할 항목: ' + topic.db_items.join(', '));
      if (topic.db_ratios?.length) paragraph(card, '계산할 재무비율: ' + topic.db_ratios.join(', '));
    }
    if (plan.notes?.length) paragraph(card, '조사 범위와 주의사항: ' + plan.notes.join(' / '));
    box.append(card);
  }
}

function showVerification(run) {
  const issues = run.verification?.issues || [], usage = run.usage || {};
  const lines = [run.verification ? (issues.length ? '검토가 필요한 사항이 ' + number(issues.length) + '건 있습니다.' : '기록된 검증 지적 사항이 없습니다. 전체 정확도를 보장한다는 의미는 아닙니다.') : '아직 검증 결과가 없습니다.'];
  for (const [id, item] of Object.entries(usage.by_agent || {})) {
    lines.push(id + ' 예산: ' + number(item.used) + ' 사용 / ' + number(item.limit) +
      ' 배정 · 진행 중 예약 ' + number(item.reserved) + ' · 남은 몫 ' + number(item.remaining));
  }
  if (run.token_budget) lines.push('E 최종 검증 보호분 잔여: ' + number(usage.final_verification_reserved_remaining ?? run.token_budget.final_verification_tokens));
  if (run.token_budget) lines.push('공통 예비분 잔여: ' + number(usage.contingency_tokens ?? run.token_budget.contingency_tokens) +
    '토큰 · 현재 보충 배정 ' + number(usage.contingency_allocated_tokens || 0) + '토큰');
  if (run.token_budget) lines.push('마지막 의미 검토 Guard 보호분 잔여: ' + number(usage.final_review_reserved_remaining ?? run.token_budget.final_review_tokens));
  const unconfirmed = Object.values(usage.budget_state?.unconfirmed_by_agent || {}).reduce((sum, n) => sum + n, 0);
  if (unconfirmed) lines.push('통신 중단·사용량 미수신으로 보수적으로 보존한 예산: ' + number(unconfirmed) + '토큰 (공급자 확정 사용량과 구분)');
  for (const issue of issues) lines.push('• ' + issueCategory(issue) + (issue.severity === 'blocking' ? ' · 진행 차단' : ' · 경고') +
    (issue.target_key ? ' · ' + targetName(run,issue.target_key) : '') + ': ' + issue.detail + (issue.retryable ? ' (추가 조사 가능)' : ''));
  if (run.verification?.details?.note) lines.push(run.verification.details.note);
  lines.push('', '모델 호출 ' + number(usage.calls) + '회 · 입력 ' + number(usage.input_tokens) + '토큰 · 출력 ' + number(usage.output_tokens) + '토큰',
    '누적 토큰 ' + number(usage.total_tokens) + '개 · 실행 시간 ' + number(Math.round(usage.execution_seconds || 0)) + '초 · 부서 작업 ' + number(usage.department_actions) + '회');
  if (run.request.mode === 'mock') lines.push('모의 실행으로 실제 API 호출과 기업 분석을 수행하지 않았습니다.');
  if (run.error) {
    lines.push('중단 정보: ' + (run.error.message || run.error.detail || run.error.type || '실행 오류가 기록되었습니다. 서버 로그를 확인하세요.'));
    lines.push('오류 단계: ' + (run.error.stage || run.current_stage || '확인 중') +
      ' · 에이전트/부서: ' + (run.error.task?.actor || run.error.task?.department || '확인 중') +
      ' · 수행 작업: ' + (run.error.task?.work || run.error.task?.task_id || '단계 작업'));
    lines.push('마지막 완료 작업: ' + ((run.completed_tasks || []).slice(-1)[0] || '기록된 완료 작업 없음') +
      ' · 자동 재시도: ' + number(Object.values(run.retry_counts || {}).reduce((sum, count) => sum + count, 0)) + '회');
    lines.push('재개 예정: ' + (run.current_task?.work || (run.current_stage === 'writing' ? '보고서 작성 또는 검증' : run.current_stage || '미완료 작업')));
  }
  $('verification').textContent = lines.join('\n');
}

function showStatus(run) {
  $('status').textContent = statusNames[run.status] || '실행 상태를 확인하고 있습니다';
  const next = {awaiting_plan_approval:'기업·기간·기준과 질문을 확인한 뒤 조사 계획을 승인하거나 보완을 요청하세요.',
    ready:'조사를 시작하려면 「승인된 업무 실행 / 보완 진행」을 누르세요.',
    awaiting_final_approval:'보고서와 검증 주의사항을 검토한 뒤 최종 승인하거나 보완을 요청하세요.',
    needs_revision:'보완을 시작하려면 「승인된 업무 실행 / 보완 진행」을 누르세요.',
    interrupted:'오류와 마지막 저장 지점을 확인한 뒤 이어하기를 누르세요.',
    action_required:'오류 원인을 해결한 뒤 같은 실행에서 이어하기를 누르세요.',
    guard_failed:'아래 Guard 기록에서 재실패 원인과 보완 전후 내용을 확인하고, 요청이나 자료를 보완해 새 실행을 생성하세요.',completed:'승인된 최종 보고서를 내려받을 수 있습니다.',failed:'오류 기록을 확인하고 원인을 해결한 후 다시 실행하세요.',
    budget_exhausted:'호출·토큰·시간·작업 한도와 진행 기록을 확인하세요.'};
  $('next-step').textContent = next[run.status] || (run.status === 'planning' && Object.keys(run.plans || {}).length ?
    '계획 보완 요청이 기록되었습니다. 「승인된 업무 실행 / 보완 진행」을 눌러 계획을 다시 작성하세요.' : 'AI들이 작업 중입니다. 아래 회의와 업무 기록이 자동으로 갱신됩니다.');
  $('run-meta').textContent = modeName(run.request.mode) + ' · 조사 ' + number(run.research_round) + '회 · 수정 ' + number(run.revision) + '차 · 실행 번호 ' + run.run_id;
  const final = run.status === 'awaiting_final_approval';
  $('approve').textContent = final ? '최종 보고서 승인' : '조사 계획 승인';
  $('reject').textContent = final ? '보고서 보완 요청' : '계획 보완 요청';
  showPlan(run);
  showVerification(run);
  showGuard(run);
}

function guardArtifactText(stage, artifact) {
  // 각 검사 때 저장한 산출물을 자연어로 펼쳐 수정 전후 내용을 비교한다.
  return Object.entries(artifact || {}).map(([key, value]) => {
    if (stage === 'report') return value;
    if (stage === 'plan') return (value.company || '조사 대상') + ' · ' + (value.years || []).join(', ') + '년 · ' + scopeName(value.scope) +
      '\n기업 고유번호: ' + (value.corp_code || '미기재') + '\n조사 목적: ' + value.objective + '\n' +
      (value.subtopics || []).map(t => (t.title || t.id) + '\n' + (t.questions || []).join('\n')).join('\n\n');
    return (value || []).map(f => f.summary + '\n' + (f.question_results || []).flatMap(q =>
      (q.numbers || []).map(n => n.metric + ': ' + n.value + ' ' + n.unit)).join('\n')).join('\n\n');
  }).join('\n\n');
}

function showGuard(run) {
  const stages = {plan:'① 계획·업무 명령',collection:'② 수집 결과·보고',report:'③ 최종 보고서'};
  const box = $('guard');
  box.replaceChildren();
  for (const g of run.guard_history || []) {
    const card = document.createElement('article');
    card.className = 'card';
    paragraph(card, stages[g.stage] + ' · 수정 ' + g.revision + '차 · 검증 ' + g.attempt + '회 · ' + (g.passed ? '통과' : '보완 필요'), 'h3');
    paragraph(card, (g.stage === 'plan' ? 'Python 계획 형식·대상 검사: ' : 'Python 기반 수치·출처 검사: ') + (g.python.passed ? '통과' : '실패'));
    if (g.stage === 'plan') paragraph(card, '계획 단계에서는 조사 범위와 업무 명령을 검사합니다. 실제 자료 수집과 재무 수치 검증은 사람의 계획 승인 후 진행합니다.');
    paragraph(card, ((g.mode || run.request.mode) === 'mock' ? '모의 의미 검토: ' : 'LLM 검토: ') +
      (g.llm.executed ? (g.llm.passed ? '통과' : '실패') : (g.llm.enabled ? '선행 검사 실패로 실행하지 않음' : '추가 의미 검토 꺼짐')));
    const allIssues = [...(g.python.issues || []),...(g.llm.review?.issues || [])];
    const limitations = allIssues.filter(i => ['missing_data','unsupported','unclear_basis','review_required'].includes(i.category));
    if (g.passed && limitations.length) paragraph(card, '진행 가능한 상태입니다. 검증 불가·한계 항목까지 검증되었다는 의미는 아닙니다.');
    for (const issue of allIssues) paragraph(card, '• [' + issueCategory(issue) + '] ' + issue.detail);
    if (g.llm.review?.speech) paragraph(card, '검토 의견: ' + g.llm.review.speech);
    paragraph(card, '산출물 식별 해시: ' + g.artifact_sha256.slice(0,16));
    const details = document.createElement('details');
    paragraph(details, '이 검사 시점의 산출물 보기 · 보완 전후 비교', 'summary');
    paragraph(details, guardArtifactText(g.stage, g.artifact) || '저장된 산출물이 없습니다.', 'pre');
    card.append(details);
    box.append(card);
  }
  if (!(run.guard_history || []).length) paragraph(box, '아직 Guard 검증 기록이 없습니다.');
}

function eventText(e, run) {
  // 실행 기록의 JSON 원문 대신 사람이 이해할 수 있는 사건과 결과를 보여준다.
  const departmentNames = {planning:'계획 부서',research:'조사 부서',verification:'검증 부서',writing:'작성 부서'};
  const actor = e.agent_id || e.actor || departmentNames[e.department] || '';
  switch (e.kind) {
    case 'token_budget_proposed': return 'B가 총 ' + number(e.plan?.total_tokens) + '토큰의 업무별 배분안을 제안했습니다.';
    case 'token_budget_approved': return '사람 총괄이 조사 계획과 토큰 배분안을 승인했습니다.';
    case 'token_budget_updated': return '담당자별 사용량과 진행 중 호출 예약을 갱신했습니다.';
    case 'contingency_allocated': return (e.agent_id || '담당자') + '에게 공통 예비분 ' + number(e.amount) + '토큰을 자동 보충했습니다. 예비분 잔여 ' + number(e.pool_remaining) + '토큰';
    case 'contingency_returned': return (e.agent_id || '담당자') + '의 미사용 보충액 ' + number(e.amount) + '토큰을 예비분으로 반환했습니다. 예비분 잔여 ' + number(e.pool_remaining) + '토큰';
    case 'verification_reused': return 'E가 같은 원문·기준으로 수행한 독립 검토를 재사용했습니다. 변경된 자료는 다시 검토합니다.';
    case 'additional_research_deferred': return '추가 설명 조사를 보류했습니다: ' + (e.reason || '후속 검토 예산 부족') + '. 기존 근거와 미완료 상태를 유지합니다.';
    case 'agent_budget_limited': case 'agent_budget_notice': return (e.agent_id || '담당자') + '의 추가 모델 업무 예산이 부족합니다. 저장된 결과와 한계는 유지합니다.';
    case 'agent_context_prepared': return (e.agent_id || '담당자') + '에게 현재 업무에 필요한 자료를 전달했습니다.' +
      (e.omitted_source_count ? ' 이번 전달에서 제외된 원문 ' + number(e.omitted_source_count) + '개는 미검토 범위로 기록합니다.' : '');
    case 'guard_checked': return 'Agent Guard ' + ({plan:'계획',collection:'수집',report:'보고서'}[e.stage] || '') + ' 검증 ' + e.attempt + '회: ' + (e.passed ? '통과' : '보완 필요');
    case 'guard_rollback': return 'Agent Guard가 직전 업무로 한 번 복귀시켰습니다. ' + e.feedback;
    case 'guard_exhausted': return 'Agent Guard 재검증에 실패하여 다음 단계 진행을 중단했습니다.';
    case 'request_received': return modeName(e.mode) + ' 요청을 접수했습니다.';
    case 'meeting': return '회의 안건: ' + (e.detail || '부서 산출물을 공유합니다.');
    case 'meeting_started': return (phaseNames[e.phase] || '조직 회의') + '를 시작했습니다.';
    case 'meeting_completed': return (phaseNames[e.phase] || '조직 회의') + '를 마쳤습니다.';
    case 'agent_message': return actor + ' 발언: ' + (e.message?.speech || '발언이 기록되었습니다.');
    case 'agent_turn_started': return actor + '가 응답을 준비하고 있습니다.';
    case 'agent_turn_completed': return actor + '의 응답 처리가 끝났습니다.';
    case 'agent_model_output': return actor + '의 모델 응답을 받았습니다. (' + modelName(e.model_key) + ')';
    case 'agent_response_rejected': return actor + '의 응답 전달 보류: ' + e.reason +
      (e.retry ? ' 해당 AI에게 한 번 교정 요청합니다.' : ' 교정 후에도 문제가 남아 차단합니다.');
    case 'human_message': return '사람 총괄 ' + e.actor + ' → ' + e.recipient + ': ' + e.text;
    case 'human_decision': return '사람 총괄 ' + e.actor + ' · ' + (e.stage === 'plan' ? '조사 계획' : '최종 보고서') +
      (e.approve ? ' 승인' : ' 보완 요청') + (e.comment ? ': ' + e.comment : '');
    case 'approval_requested': return (e.stage === 'plan' ? '조사 계획' : '최종 보고서') + '의 사람 승인을 요청했습니다.';
    case 'verification_result': return (e.stage === 'report' ? '보고서' : '수집 자료') + ' 검증 완료 · 지적 사항 ' + number(e.result?.issues?.length) + '건';
    case 'research_skipped': return (e.agent_id || '조사 담당') + ' 재실행 생략: ' + e.reason;
    case 'research_requested': return '부족한 근거에 대해 추가 조사를 요청했습니다.';
    case 'execution_stopped': return (statusNames[e.status] || '실행이 중단되었습니다.') + (e.error?.message ? ' ' + e.error.message : '');
    case 'execution_recovered': return '서버 재시작 후 저장된 체크포인트를 복구했습니다.';
    case 'retry_scheduled': return '일시 오류 자동 재시도 ' + e.attempt + '회차를 예약했습니다.';
    case 'retry_started': return '일시 오류 재시도를 시작했습니다.';
    case 'retry_succeeded': return '일시 오류 재시도에 성공했습니다.';
    case 'retry_exhausted': return '자동 재시도 한도에 도달했습니다.';
    case 'resume_requested': return '기존 실행 이어하기를 요청했습니다.';
    case 'resume_started': return '저장된 실행 지점에서 이어하기를 시작했습니다.';
    case 'resume_completed': return '중단된 실행을 복구했습니다.';
    case 'completed_task_skipped': return '이미 완료된 작업을 건너뛰었습니다.';
    case 'checkpoint_saved': return '실행 체크포인트를 저장했습니다.';
    case 'agent_task_started': case 'task_started': return actor + ' 업무를 시작했습니다.' + (e.work ? ' ' + e.work : '');
    case 'agent_task_completed': case 'task_completed': return actor + ' 업무를 완료했습니다.';
    case 'agent_task_failed': case 'task_failed': return actor + ' 업무 중 오류가 발생했습니다.' + (e.error_type ? ' (' + e.error_type + ')' : '');
    case 'human_question': return actor + '가 사람 총괄에게 확인을 요청했습니다: ' + (e.text || e.question?.text || '회의 기록을 확인하세요.');
    case 'question_deferred': return e.to + '에게 보낼 후속 질문을 회의 한도에 따라 보류했습니다: ' + (e.text || '회의 기록을 확인하세요.');
    case 'assignment_invalid': return '조사 업무 배정을 다시 확인하고 있습니다: ' + (e.detail || '배정 권한과 누락 여부를 검사합니다.');
    case 'tool_progress': return targetName(run,e.target_key) + ' 조사 진행: ' + (e.message || '도구를 실행하고 있습니다.');
    case 'tool_task_started': case 'tool_task_completed': {
      const topic = run.plans[e.target_key]?.subtopics?.find(t => t.id === e.subtopic_id);
      return targetName(run,e.target_key) + ' · ' + (topic?.title || '배정된 조사') + (e.kind === 'tool_task_started' ? ' 도구 실행을 시작했습니다.' : ' 도구 실행을 마쳤습니다.');
    }
    case 'data_preparation': return targetName(run,e.target_key) + '의 조사 자료를 준비하고 있습니다.';
    default: return actor ? actor + '의 작업 진행이 기록되었습니다.' : '조사 진행 상황이 갱신되었습니다.';
  }
}

async function api(path, body) {
  // 모든 상태 변경은 서버의 승인·동시 실행 검사를 통과한다.
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  };
  const response = await fetch('/api/office' + path, options);
  const value = await response.json();
  if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : JSON.stringify(value.detail));
  return value;
}

function fail(error) { $('error').textContent = error.message; }

function disableActions() {
  // 실행 전과 대상 전환 중에는 이전 실행을 승인할 수 없게 한다.
  for (const id of ['approve', 'reject', 'advance', 'resume', 'send-message']) $(id).disabled = true;
}

async function list() {
  const rows = await api('/runs');
  $('runs').replaceChildren(new Option('실행을 선택하세요', ''), ...rows.map(r =>
    new Option((statusNames[r.status] || '저장된 실행') + ' · ' + r.request + ' · ' + r.run_id.slice(0, 8), r.run_id)));
  $('runs').value = active;
}

async function load() {
  // 조회 도중 대상이 바뀌면 늦게 도착한 이전 실행의 응답을 화면에 적용하지 않는다.
  if (!active || polling) return;
  polling = true;
  const runId = active;
  try {
    const [current, addedEvents] = await Promise.all([
      api('/runs/' + runId), api('/runs/' + runId + '/events?after=' + lastEventSeq)
    ]);
    if (active !== runId) return;
    if (addedEvents.length) {
      eventCache.push(...addedEvents);
      lastEventSeq = addedEvents[addedEvents.length - 1].seq;
    }
    const events = eventCache;
    state = current;
    showStatus(current);
    const retryEvents = events.filter(e => ['retry_scheduled','retry_started','retry_succeeded','retry_exhausted'].includes(e.kind));
    const latestRetry = retryEvents[retryEvents.length - 1];
    if (latestRetry && ['retry_scheduled','retry_started'].includes(latestRetry.kind) &&
        ['planning','researching','verifying','writing'].includes(current.status)) {
      $('status').textContent = '일시 오류 자동 재시도 중';
    }
    $('report').textContent = current.report || '보고서 작성 전';
    $('events').textContent = events.map(e => new Date(e.created_at).toLocaleString('ko-KR') + ' · ' + eventText(e,current)).join('\n');
    $('agents').textContent = Object.entries(current.agent_states || {}).map(([id, agent]) =>
      id + ' · ' + (current.organization?.version === 'five_ai_v5' ? agentRoles[id] || '' : '이전 조직의 AI') + ' · ' + (agent.speaking ? '발언 응답 대기 중' :
      ({standby:'업무 대기',working:'업무 수행 중',failed:'업무 오류'}[agent.status] || '업무 대기')) +
      ' · ' + modelName(current.request.agent_models?.[id] || 'gpt6') +
      ' · 완료 업무 ' + number(agent.completed_tasks) + '개').join('\n');
    const displayedMeetings = new Map((current.meetings || []).map(m => [m.meeting_id, m]));
    // 완료되지 않은 첫 회의도 이벤트에서 현재까지의 실제 발언을 그린다.
    for (const e of events.filter(e => e.kind === 'meeting_started')) {
      if (!displayedMeetings.has(e.meeting_id)) displayedMeetings.set(e.meeting_id, {
        phase:e.phase, origin:current.request.mode, transcript:events.filter(m =>
          m.kind === 'agent_message' && m.meeting_id === e.meeting_id).map(m => ({agent_id:m.agent_id,...m.message}))
      });
    }
    $('meetings').textContent = [...displayedMeetings.values()].map(meeting =>
      '[' + (phaseNames[meeting.phase] || '조직 회의') + ' / ' + (meeting.origin === 'live' ? '실제 모델 발언' : '모의 발언') + ']\n' +
      meeting.transcript.map(m => m.agent_id + (m.reply_to ? ' → ' + m.reply_to : '') + ': ' + m.speech +
        (m.questions.length ? '\n' + m.questions.map(q => '  질문 → ' + q.to + ': ' + q.text).join('\n') : '')).join('\n\n')
    ).join('\n\n────────────────\n\n') || '회의 전';
    $('dialogue').textContent = events.filter(e => e.kind === 'human_message' ||
      (e.kind === 'agent_message' && e.phase === 'human_question_reply')).map(e =>
      e.kind === 'human_message' ? 'A (' + e.actor + ') → ' + e.recipient + ': ' + e.text :
      e.agent_id + ': ' + e.message.speech).join('\n\n');
    $('send-message').disabled = !['awaiting_plan_approval','awaiting_final_approval','ready','needs_revision'].includes(current.status);
    const legacy = current.organization?.version !== 'five_ai_v5';
    if (legacy) {
      $('next-step').textContent = '이전 12명 조직의 저장 기록입니다. 조회만 가능하며, 다섯 AI로 진행하려면 새 계획을 생성하세요.';
      $('send-message').disabled = true;
    }
    $('approve').disabled = legacy || !['awaiting_plan_approval', 'awaiting_final_approval'].includes(current.status);
    $('reject').disabled = $('approve').disabled;
    $('advance').disabled = legacy || !['ready', 'needs_revision', 'planning'].includes(current.status) ||
      (current.status === 'planning' && !Object.keys(current.plans).length);
    $('resume').hidden = legacy || !['interrupted','action_required'].includes(current.status);
    $('resume').disabled = $('resume').hidden;
    $('downloads').replaceChildren();
    if (current.report) {
      const link = document.createElement('a');
      link.href = '/api/office/runs/' + runId + '/report' + (current.status === 'completed' ? '?final=true' : '');
      link.textContent = current.status === 'completed' ? '승인 완료 보고서 다운로드' : '초안 다운로드';
      $('downloads').append(link);
    }
  } catch (error) {
    fail(error);
    $('status').textContent = '서버 연결 끊김 · 연결 복구 중';
    $('next-step').textContent = '브라우저 연결만 끊긴 상태인지 확인하기 위해 서버 상태를 다시 조회하고 있습니다. 진행 중인 서버 작업은 취소하지 않습니다.';
  }
  finally { polling = false; }
}

async function decide(approve) {
  // 사람 입력은 로컬 결정 기록이다. 별도의 인증 기능은 서버 배포 전에 추가해야 한다.
  if (!state || state.run_id !== active) return;
  const runId = active;
  try {
    if (!$('actor').value.trim()) throw Error('사람 총괄 이름을 입력하세요.');
    const stage = state.status === 'awaiting_plan_approval' ? 'plan' : 'final';
    disableActions();
    await api('/runs/' + runId + '/decisions/' + stage, {
      actor: $('actor').value, approve, comment: $('comment').value,
      acknowledge_partial: $('partial').checked
    });
    $('comment').value = '';
    $('partial').checked = false;
    await list();
  } catch (error) { fail(error); }
  finally { await load(); }
}

$('create').onclick = async () => {
  try {
    $('error').textContent = '';
    if ($('mode').value === 'live' && !canRunLive) throw Error('이 서버는 모의 실행 전용입니다.');
    $('create').disabled = true;
    const result = await api('/runs', {request: $('request').value,
      targets: JSON.parse($('targets').value), mode: $('mode').value,
      agent_models: selectedModels(), agent_guard_enabled: $('guard-enabled').checked});
    active = result.run_id;
    state = null;
    lastEventSeq = 0; eventCache = [];
    disableActions();
    await list();
    await load();
  } catch (error) { fail(error); }
  finally { $('create').disabled = false; }
};

$('runs').onchange = () => {
  active = $('runs').value;
  state = null;
  lastEventSeq = 0; eventCache = [];
  disableActions();
  load();
};
$('refresh').onclick = () => list().catch(fail);
$('approve').onclick = () => decide(true);
$('reject').onclick = () => decide(false);
$('advance').onclick = async () => {
  try {
    if (!state || state.run_id !== active) return;
    disableActions();
    await api('/runs/' + active + '/advance', {});
    await load();
  } catch (error) { fail(error); }
};
$('resume').onclick = async () => {
  try {
    if (!state || state.run_id !== active) return;
    $('resume').disabled = true;
    await api('/runs/' + active + '/resume', {});
    await load();
  } catch (error) { fail(error); }
};

$('send-message').onclick = async () => {
  try {
    if (!state || state.run_id !== active) return;
    if (!$('actor').value.trim() || !$('human-message').value.trim()) throw Error('사람 이름과 질문을 입력하세요.');
    $('send-message').disabled = true;
    await api('/runs/' + active + '/messages', {actor:$('actor').value,
      recipient:$('recipient').value,text:$('human-message').value});
    $('human-message').value = '';
  } catch (error) { fail(error); }
  finally { await load(); }
};

buildModelSelectors();
disableActions();
api('/health').then(health => {
  canRunLive = health.allow_live;
  $('health').textContent = health.allow_live ?
    '실제 모드 사용 가능 · 실제 요청에는 API 비용이 발생합니다.' :
    '모의 모드 전용 서버 · 실제 실행은 --allow-live로 서버를 시작해야 합니다.';
}).catch(fail);
list().catch(fail);
setInterval(load, 1500);
