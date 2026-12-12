"""기획 승인부터 최종 승인까지 부서 업무를 이벤트 기반으로 연결한다."""
from __future__ import annotations
from .feedback import record_feedback

import asyncio
import random
import re
import time
from collections.abc import Callable

from .backends import make_backend
from .models import Decision, HumanContribution, Issue, OfficeRequest, OfficeRun, Verification, now
from .organization import AGENT_IDS, DEPARTMENTS, organization
from .guard import GuardRejected
from .retry_policy import pending_finding, normalize_issue
from .store import Conflict, RunStore


class OfficeLimit(RuntimeError):
    """고정 턴 대신 실행별 작업·시간·모델 예산 한도에서 중단한다."""


def audit_links(run: OfficeRun) -> list[Issue]:
    """부서 간 전달에서 기업·기간·공시와 근거 ID가 섞였는지 검사한다."""
    issues = []
    for target in run.request.targets:
        known = {e['evidence_id'] for e in run.evidences.get(target.key, [])}
        planned = {s['id'] for s in run.plans[target.key]['subtopics']}
        actual = {f['subtopic_id'] for f in run.findings.get(target.key, [])}
        if actual - planned:
            issues.append(Issue(code='unplanned_result', severity='blocking', target_key=target.key,
                                detail='승인 계획에 없는 조사 결과가 전달되었습니다.'))
        for missing in planned - actual:
            issues.append(Issue(code='missing_result', target_key=target.key, subtopic_ids=[missing],
                                detail=f'{missing} 조사 결과가 없습니다.', retryable=True))
        for f in run.findings.get(target.key, []):
            if f['status'] != 'draft':
                issues.append(Issue(code='research_incomplete', target_key=target.key,
                                    subtopic_ids=[f['subtopic_id']], detail=f"{f['subtopic_id']}: {f['status']}",
                                    retryable=pending_finding(f)))
            cited = set(f.get('evidence_ids', [])) | set(re.findall(r'\bS[1-9]\d*\b', f.get('summary', '')))
            if cited - known:
                issues.append(Issue(code='unknown_evidence', severity='blocking', target_key=target.key,
                                    subtopic_ids=[f['subtopic_id']], detail='근거 장부에 없는 출처를 인용했습니다.', retryable=True))
            contexts = [f.get('context')]
            contexts += [n.get('context') for q in f.get('question_results', []) for n in q.get('numbers', [])]
            for ctx in filter(None, contexts):
                if (ctx['corp_code'], ctx['year'], ctx['scope'], ctx['rcept_no']) != (
                        target.corp_code, target.fiscal_year, target.scope, target.rcept_no):
                    issues.append(Issue(code='context_mismatch', severity='blocking', target_key=target.key,
                                        detail='기업·연도·재무제표 기준·접수번호가 승인 내용과 다릅니다.'))
    return issues


def assemble(run: OfficeRun) -> str:
    """기업별 근거 ID에 조사 대상 키를 붙여 여러 기업의 출처 충돌을 막는다."""
    lines = ['# SAI Research Office 보고서', '', f"요청: {run.request.request}", '',
             '> 모의 실행: 실제 기업 분석 결과가 아닙니다.' if run.request.mode == 'mock'
             else '> 검증 범위: 수치·출처 연결 검사. 해석과 미검증 항목은 사람의 검토 대상입니다.']
    for target in run.request.targets:
        text = run.drafts.get(target.key, '')
        qualified = re.sub(r'\bS[1-9]\d*\b', lambda m: f'{target.key}.{m[0]}', text)
        lines += ['', f'## {target.company} / {target.fiscal_year} / {target.scope}', '', qualified, '', '### 원문 근거']
        used = {eid for f in run.findings.get(target.key, []) for eid in f.get('evidence_ids', [])}
        for item in run.evidences.get(target.key, []):
            location = item.get('source_xpath') or (f"PDF {item['pdf_page']}쪽" if item.get('pdf_page') else item.get('chunk_id', ''))
            lines.append(f"- [{target.key}.{item['evidence_id']}] {item['source_file']} / {location}")
            if item['evidence_id'] in used and item.get('text'):
                lines.extend('> ' + line for line in item['text'].splitlines())
    if run.verification and run.verification.issues:
        lines += ['', '## 검증 결과와 한계', '']
        lines += [f'- {i.code}: {i.detail}' for i in run.verification.issues]
    return '\n'.join(lines) + '\n'


def output_failure(exc) -> Verification:
    """형식·권한·예산 배분 오류는 보완 대상인 차단 오류로 바꾼다. 네트워크·DB 장애는 일반 실패로 구분한다."""
    from ai_world.aiworld24.organization_engine import OrganizationPermissionError
    from .token_budget import BudgetPlanError
    if isinstance(exc, OrganizationPermissionError):
        from .agents import AgentReferenceError
        return Verification(issues=[Issue(
            code='invalid_evidence_reference' if isinstance(exc, AgentReferenceError) else 'invalid_permission',
            severity='blocking', detail=str(exc))])
    detail = ('예산 배분 보완 필요: ' + str(exc) if isinstance(exc, BudgetPlanError)
              else '업무 산출물의 형식·권한·출처 식별자 검증에 실패했습니다.')
    return Verification(issues=[Issue(code='invalid_stage_output', severity='blocking', detail=detail)])


class OfficeService:
    """승인과 실행을 분리하고 모든 부서가 같은 저장된 상태를 사용하게 한다."""
    def __init__(self, store: RunStore, backend_factory: Callable = make_backend, *, allow_live: bool = False):
        """실제 API 사용은 서버·CLI 실행 시 별도로 켠 경우에만 허용한다."""
        self.store, self.backend_factory, self.allow_live = store, backend_factory, allow_live
        self._execution_clocks: dict[str, tuple[float, float]] = {}

    def require_current_organization(self, run):
        """기존 12명 실행은 보존·조회하고 새 다섯 역할로 재해석하여 실행하지 않는다."""
        if run.organization.get('version') != 'five_ai_v5':
            raise Conflict('기존 12명 조직 실행은 조회만 가능합니다. 다섯 AI로 새 실행을 생성하세요.')

    def emit(self, run: OfficeRun, kind: str, **payload):
        """각 이벤트에 수정 회차를 연결해 승인 후 재작업을 구분한다."""
        if run.run_id in self._execution_clocks:
            started, elapsed_before = self._execution_clocks[run.run_id]
            run.usage['execution_seconds'] = round(elapsed_before + time.monotonic() - started, 3)
        if payload.get('usage_snapshot'):
            for key in ('calls', 'input_tokens', 'output_tokens', 'total_tokens', 'by_role',
                        'by_agent', 'budget_state', 'final_verification_reserved_remaining',
                        'final_review_reserved_remaining','contingency_tokens','contingency_initial_tokens','contingency_allocated_tokens'):
                if key in payload['usage_snapshot']:
                    run.usage[key] = payload['usage_snapshot'][key]
        self.store.checkpoint(run, kind, revision=run.revision, **payload)

    def meeting(self, run: OfficeRun, stage: str, detail: str):
        """회의 안건·산출물 공유를 기록한다. 생성되지 않은 LLM 대화를 발화로 꾸미지 않는다."""
        self.emit(run, 'meeting', meeting_id=f'{run.run_id}:r{run.revision}:{stage}:{run.research_round}',
                  stage=stage, participants=['A', 'B', 'C', 'D', 'E'],
                  record_type='system_agenda', detail=detail)

    async def action(self, run: OfficeRun, department: str, work: str, function):
        """부서장·구성원·업무 ID와 결과 상태를 기록하고 누적 작업 한도를 적용한다."""
        if run.usage['department_actions'] >= run.limit('max_department_actions'):
            raise OfficeLimit('부서 작업 횟수 한도에 도달했습니다.')
        if (run.usage['calls'] >= run.limit('max_llm_calls') or run.usage['total_tokens'] >= run.limit('max_total_tokens')
                or run.usage['execution_seconds'] >= run.limit('max_execution_seconds')):
            raise OfficeLimit('모델 호출·토큰·실행 시간 한도에 도달했습니다.')
        run.usage['department_actions'] += 1
        task_id = f"{run.run_id}:r{run.revision}:a{run.usage['department_actions']}"
        leader, members, _ = DEPARTMENTS[department]
        run.current_task = {'task_id': task_id, 'department': department, 'actor': leader,
                             'assignees': members, 'work': work}
        self.store.save(run)
        self.emit(run, 'task_started', task_id=task_id, department=department, actor=leader,
                  assignees=members, work=work, execution_type='department_model_and_tools')
        self.store.save(run)
        retry_key = f"r{run.revision}:{department}:{work}"
        attempt = run.retry_counts.get(retry_key, 0)
        while True:
            try:
                result = await function()
                if attempt:
                    self.emit(run, 'retry_succeeded', task_id=task_id, attempts=attempt)
                break
            except Exception as exc:
                if not self.is_transient(exc) or attempt >= 2:
                    if self.is_transient(exc) and attempt >= 2:
                        self.emit(run, 'retry_exhausted', task_id=task_id, attempts=attempt)
                    self.emit(run, 'task_failed', task_id=task_id, error_type=type(exc).__name__,
                              error_message=self.safe_error(str(exc)))
                    raise
                attempt += 1
                run.retry_counts[retry_key] = attempt
                delay = min(8.0, 0.5 * (2 ** (attempt - 1))) * random.uniform(0.8, 1.2)
                retry_after = getattr(exc, 'retry_after', None)
                if retry_after is not None:
                    try:
                        delay = max(delay, min(float(retry_after), 30.0))
                    except (TypeError, ValueError):
                        pass
                self.emit(run, 'retry_scheduled', task_id=task_id, attempt=attempt, delay_seconds=round(delay, 2))
                await asyncio.sleep(delay)
                self.emit(run, 'retry_started', task_id=task_id, attempt=attempt)
        run.completed_tasks.append(task_id)
        run.current_task = None
        self.emit(run, 'task_completed', task_id=task_id, department=department, work=work)
        self.emit(run, 'checkpoint_saved', task_id=task_id, unit='department_action')
        return result

    @staticmethod
    def is_transient(exc: Exception) -> bool:
        """네트워크·타임아웃·일시 제한만 자동 재시도 대상으로 본다."""
        name = type(exc).__name__.lower()
        text = str(exc).lower()
        return isinstance(exc, (TimeoutError, ConnectionError, asyncio.TimeoutError)) or any(
            token in name or token in text for token in
            ('timeout', 'connection', 'ratelimit', 'rate_limit', 'serviceunavailable', 'temporarily unavailable',
             'connection reset', 'network', 'http 502', 'http 503', 'http 504', 'http 429',
             'database is locked', 'sqlite_busy', 'server disconnected'))

    @staticmethod
    def safe_error(message: str) -> str:
        """로그·화면에 키와 토큰 형태의 민감 문자열이 남지 않게 한다."""
        message = re.sub(r'([a-z][a-z0-9+.-]*://)[^\s/@]+:[^\s/@]+@', r'\1[REDACTED]@', message, flags=re.I)
        message = re.sub(r'''(?i)((?:["']?)(?:api[_ -]?key|token|authorization|password)(?:["']?)\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)''', r'\1[REDACTED]', message)
        message = re.sub(r'(?i)(api[_ -]?key|token|authorization|password)(\s*[:=]\s*|\s+)[^\s,;]+', r'\1\2[REDACTED]', message)
        message = re.sub(r'\b(sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{20,})\b', '[REDACTED]', message)
        return message[:1000]

    async def execute(self, run: OfficeRun, operation):
        """단계 실패에도 사용량을 저장하고 실행 종료 사유를 정규화한다."""
        from fin_research.llm.budget import BudgetExceeded, ProviderLimitViolation
        from .token_budget import AgentBudgetExceeded
        backend = self.backend_factory(run.request.mode)
        started = time.monotonic()
        elapsed_before = run.usage['execution_seconds']
        self._execution_clocks[run.run_id] = (started, elapsed_before)
        try:
            remaining = max(0.01, run.limit('max_execution_seconds') - elapsed_before)
            async with asyncio.timeout(remaining):
                async with backend.session(run, lambda kind, **data: self.emit(run, kind, **data)):
                    await operation(backend)
        except Exception as exc:
            global_timeout = isinstance(exc, TimeoutError) and time.monotonic() - started >= remaining - 0.05
            exhausted = (isinstance(exc, (OfficeLimit, BudgetExceeded)) and not isinstance(exc,ProviderLimitViolation)) or global_timeout
            actionable = isinstance(exc,ProviderLimitViolation) or type(exc).__name__ in {'GenerationOutputError','GenerationConfigurationError','ModuleNotFoundError', 'ImportError', 'AuthenticationError',
                'PermissionDeniedError', 'NotFoundError', 'ConfigurationError'} or any(
                    token in str(exc).lower() for token in ('api key', 'unauthorized', 'billing', 'payment', 'module not found'))
            run.resume_status = run.status
            run.status = ('guard_failed' if isinstance(exc, GuardRejected) else 'budget_exhausted' if exhausted else
                          'action_required' if actionable else 'interrupted' if self.is_transient(exc) else 'failed')
            message = ('Agent Guard 검증에 재실패했습니다. 검증 기록을 확인하고 요청이나 자료를 보완하세요.' if isinstance(exc, GuardRejected)
                       else '설정된 실행 예산에 도달했습니다.' if exhausted else self.safe_error(str(exc)) or '부서 업무 실행에 실패했습니다.')
            run.error = {'code': type(exc).__name__, 'category': 'guard' if isinstance(exc, GuardRejected) else
                         'budget' if exhausted else 'action_required' if actionable else
                         'transient' if self.is_transient(exc) else 'runtime',
                         'stage': run.current_stage, 'task': run.current_task, 'message': message}
            if isinstance(exc, AgentBudgetExceeded):
                run.error.update(budget_agent=exc.agent_id,
                    message=f'{exc.agent_id}의 배분 예산으로 필수 업무를 완료하지 못했습니다. 배분·사용량을 확인하세요.')
            self.emit(run, 'execution_stopped', status=run.status, error=run.error)
        finally:
            for key in ('calls', 'input_tokens', 'output_tokens', 'total_tokens', 'by_role',
                        'by_agent', 'budget_state', 'final_verification_reserved_remaining',
                        'final_review_reserved_remaining','contingency_tokens','contingency_initial_tokens','contingency_allocated_tokens'):
                if key in backend.usage:
                    run.usage[key] = backend.usage[key]
            run.usage['execution_seconds'] = round(elapsed_before + time.monotonic() - started, 3)
            self._execution_clocks.pop(run.run_id, None)
            self.store.save(run)

    def register_request(self, request: OfficeRequest) -> OfficeRun:
        """먼저 실행 ID를 발급해 첫 회의가 진행되는 동안에도 화면이 기록을 읽게 한다."""
        from .token_budget import NEW_RUN_TOKEN_LIMIT, workload_plan
        if request.max_total_tokens > NEW_RUN_TOKEN_LIMIT:
            raise Conflict(f'새 실행의 총 토큰 한도는 최대 {NEW_RUN_TOKEN_LIMIT:,}입니다.')
        if set(request.agent_models) - set(AGENT_IDS):
            raise Conflict('새 실행의 모델은 B~F 다섯 AI에게만 배정할 수 있습니다.')
        if request.mode == 'live' and not self.allow_live:
            raise Conflict('실제 실행은 서버의 --allow-live 또는 CLI의 --allow-api-calls 설정이 필요합니다.')
        if request.mode == 'live':
            from fin_research.llm.client import load_model_config
            available = set(load_model_config()['models']) - {'embedding'}
            if set(request.agent_models.values()) - available:
                raise Conflict('AI별 모델은 configs/models.yaml에 정의된 채팅 모델 키로 지정하세요.')
        run = OfficeRun(request=request, organization=organization(),
                        token_budget=workload_plan(request.max_total_tokens, bootstrap=True))
        self.store.create(run)
        self.emit(run, 'request_received', mode=request.mode, target_keys=[t.key for t in request.targets])
        return run

    async def prepare_plan(self, run_id: str) -> OfficeRun:
        """등록된 실행의 계획 회의를 수행하고 사람 승인 앞에서 멈춘다."""
        with self.store.operation(run_id) as run:
            self.require_current_organization(run)
            if run.status != 'planning':
                raise Conflict('계획 생성 단계가 아닙니다.')
            await self.make_plan(run)
        return self.store.get(run_id)

    async def create(self, request: OfficeRequest) -> OfficeRun:
        """CLI·직접 호출은 계획까지 기다리고 API는 ID 발급과 실행을 분리할 수 있다."""
        registered = self.register_request(request)
        return await self.prepare_plan(registered.run_id)

    async def make_plan(self, run: OfficeRun):
        """전체 회의에서 제시할 계획 산출물을 생성한다."""
        run.current_stage = 'planning'
        self.store.save(run)
        async def operation(backend):
            self.meeting(run, 'planning', '요청·기업·기간·기준과 부서별 업무를 확인합니다.')
            async def build():
                if (run.resume_status == 'planning' and
                        set(run.plans) == {t.key for t in run.request.targets} and
                        (run.token_budget is None or run.token_budget.proposed_by=='B') and
                        not run.guard_retries.get(f'r{run.revision}:plan')):
                    self.emit(run, 'completed_task_skipped', task='plan', reason='저장된 계획의 Guard 검사부터 재개합니다.')
                else:
                    run.plans = await self.action(run, 'planning', '조사 범위·질문·업무 계획', lambda: backend.plan(run))
            await self.guarded(run, backend, 'plan', build)
            run.status = 'awaiting_plan_approval'
            run.current_stage = 'awaiting_plan_approval'
            run.resume_status = None
            self.emit(run, 'approval_requested', stage='plan', actor='A', plans=run.plans)
        await self.execute(run, operation)

    def decide(self, run_id: str, stage: str, decision: Decision) -> OfficeRun:
        """같은 승인 ID는 중복 처리하지 않고 계획과 최종 승인을 명확히 구분한다."""
        if stage not in ('plan', 'final'):
            raise Conflict('승인 단계는 plan 또는 final이어야 합니다.')
        with self.store.operation(run_id) as run:
            self.require_current_organization(run)
            payload = {'stage': stage, **decision.model_dump()}
            if decision.decision_id in run.decisions:
                if run.decisions[decision.decision_id] != payload:
                    raise Conflict('같은 승인 ID를 다른 내용으로 재사용할 수 없습니다.')
                return run
            expected = 'awaiting_plan_approval' if stage == 'plan' else 'awaiting_final_approval'
            if run.status != expected:
                raise Conflict(f'현재 상태({run.status})에서는 {stage} 승인을 할 수 없습니다.')
            if not decision.approve and not decision.comment.strip():
                raise Conflict('반려 시 보완할 내용을 입력하세요.')
            if decision.approve and stage == 'final':
                if run.verification is None or any(i.severity == 'blocking' for i in run.verification.issues):
                    raise Conflict('검증이 없거나 차단 오류가 남아 있어 최종 승인할 수 없습니다.')
                if run.verification.issues and not decision.acknowledge_partial:
                    raise Conflict('미검증·부분 결과의 한계를 확인한 뒤 승인해야 합니다.')
                self.store.write_report(run, final=True)
            run.decisions[decision.decision_id] = payload
            if decision.approve and decision.comment.strip():
                record_feedback(run, decision.comment, 'human', stage=stage)
            self.emit(run, 'human_decision', **payload)
            if decision.approve:
                run.status = 'ready' if stage == 'plan' else 'completed'
                if stage == 'plan' and run.token_budget:
                    self.emit(run, 'token_budget_approved', plan=run.token_budget.model_dump(mode='json'))
            else:
                record_feedback(run, decision.comment, 'human', stage=stage)
                if stage == 'final':
                    # 사람 반려 뒤에는 첫 실행의 잔여 한도 때문에 보완이 막히지 않게 새 회차 몫을 더한다.
                    for limit, used in {'max_llm_calls': 'calls', 'max_total_tokens': 'total_tokens',
                                        'max_department_actions': 'department_actions',
                                        'max_execution_seconds': 'execution_seconds'}.items():
                        run.budget_offset[used] = run.budget_offset.get(used, 0) + getattr(run.request, limit)
                run.revision += 1
                run.status = 'planning' if stage == 'plan' else 'needs_revision'
                run.drafts, run.report, run.verification = {}, '', None
            self.store.save(run)
        return self.store.get(run_id)

    async def human_message(self, run_id: str, message: HumanContribution) -> OfficeRun:
        """사람 A의 실제 발언만 기록하고 지정된 AI의 답변을 개별 모델로 받는다."""
        with self.store.operation(run_id) as run:
            self.require_current_organization(run)
            if run.status not in ('awaiting_plan_approval', 'awaiting_final_approval', 'ready', 'needs_revision'):
                raise Conflict('실행 중이거나 종료된 상태에서는 별도 질의를 보낼 수 없습니다.')
            if run.request.mode == 'live' and not self.allow_live:
                raise Conflict('실제 AI 응답을 허용한 서버에서 질의하세요.')
            data = message.model_dump(mode='json')
            if message.message_id in run.human_messages:
                if run.human_messages[message.message_id] != data:
                    raise Conflict('동일 메시지 ID의 내용이 다릅니다.')
                return run
            run.human_messages[message.message_id] = data
            record_feedback(run, f"사람 총괄 의견: {message.text}", "human", message_id=message.message_id)
            self.emit(run, 'human_message', agent_id='A', **data)
            async def operation(backend):
                from .departments import runtime_for, material
                runtime = runtime_for(backend, run)
                await runtime.note(message.recipient, 'human_question_reply',
                                   {**material(run), 'human_question': data})
            await self.execute(run, operation)
        return self.store.get(run_id)

    async def guarded(self, run, backend, stage, operation):
        """검증 실패 시 직전 업무만 한 번 다시 수행하고 같은 지점의 재실패는 중단한다."""
        from .guard import inspect, record
        from pydantic import ValidationError
        from .token_budget import BudgetPlanError
        from ai_world.aiworld24.organization_engine import OrganizationPermissionError
        key = f'r{run.revision}:{stage}'
        while True:
            try:
                await operation()
                result = await self.action(run, 'verification', f'Agent Guard: {stage}',
                                           lambda: inspect(backend, run, stage))
            except (OrganizationPermissionError, ValidationError, BudgetPlanError) as exc:
                result = output_failure(exc)
            run.verification = result
            errors = record(run, stage, result, lambda kind, **data: self.emit(run, kind, **data))
            from .corrections import record_recheck
            record_recheck(run, stage, errors)
            comparison = self.compare_retry(run, stage, key)
            run.verification_history.append({'stage': stage,
                'round': run.research_round, **result.model_dump(mode='json'),
                **({'comparison': comparison} if comparison else {})})
            self.store.save(run)
            if not errors:
                return result
            if run.guard_retries.get(key, 0) >= 1:
                self.emit(run, 'guard_exhausted', stage=stage, attempt=2)
                raise GuardRejected(stage)
            from .corrections import dispatch
            dispatch(run, stage, errors, lambda kind, **data: self.emit(run, kind, **data))
            run.guard_retries[key] = 1
            feedback = 'Agent Guard 보완 요청 (' + stage + '): ' + ' / '.join(i.detail for i in errors)
            record_feedback(run, feedback, 'agent_guard', stage=stage, revision=run.revision)
            self.emit(run, 'guard_rollback', stage=stage, attempt=1, feedback=feedback)
            self.store.save(run)

    def compare_retry(self, run, stage, key):
        """보고서 Guard 실패 후 F가 다시 쓴 보고서의 재검사라면 직전 검사와 오류를 비교해 기록한다.

        통합 브랜치에서 보고서가 실제로 고쳐지는 경로는 Guard 실패 → F 재작성 → 같은 Guard 재검사다.
        두 검사 기록은 각각 guard_history에 남고, 재검사 기록에만 비교 결과와 이전 해시를 덧붙인다.
        """
        if stage != 'report' or not run.guard_retries.get(key):
            return None
        reports = [g for g in run.guard_history
                   if g.get('stage') == 'report' and g.get('revision') == run.revision]
        if len(reports) < 2:
            return None
        from .revision_check import compare
        baseline, entry = reports[-2], reports[-1]
        comparison = compare(baseline, entry, 'report')
        entry.update(changed=entry['artifact_sha256'] != baseline['artifact_sha256'], comparison=comparison,
                     baseline_passed=baseline['passed'], baseline_checked_at=baseline['checked_at'],
                     baseline_artifact_sha256=baseline['artifact_sha256'])
        self.emit(run, 'guard_revision_compared', stage=stage, passed=entry['passed'], counts=comparison['counts'],
                  artifact_sha256=entry['artifact_sha256'], baseline_artifact_sha256=baseline['artifact_sha256'])
        return comparison

    async def recheck(self, run, backend, final, baseline, before):
        """F가 고친 보고서 전체를 최초 보고서 검증과 같은 경로로 다시 검사하고 수정 전후 오류를 비교한다.

        보고서가 실제로 바뀌지 않았으면 재검증을 생략하고 그 사실을 기록한다.
        Python이 판정한 차단 오류가 남거나 새로 생기면 최종 승인 요청 전에 중단한다.
        두 번째 자동 수정은 하지 않는다.
        """
        from .guard import inspect, record
        from .revision_check import compare, revision_digest
        from pydantic import ValidationError
        from .token_budget import BudgetPlanError
        from ai_world.aiworld24.organization_engine import OrganizationPermissionError
        stage = 'report_revision'
        after = revision_digest(run)
        if after == before:
            # 최초 검증 기록은 그대로 두고, 생략 사실만 별도 기록으로 남긴다.
            entry = {'stage': stage, 'revision': run.revision, 'round': run.research_round, 'attempt': 0,
                     'checked_at': now(), 'mode': run.request.mode, 'skipped': True, 'changed': False,
                     'reason': '작성 담당의 수정 후에도 보고서 초안과 문장별 근거 확인 결과가 바뀌지 않아 전체 재검증을 생략했습니다.',
                     'python': {'passed': None, 'issues': []},
                     'llm': {'enabled': run.request.agent_guard_enabled, 'executed': False, 'passed': None,
                             'reviewer': 'E', 'origin': 'mock' if run.request.mode == 'mock' else 'llm', 'review': None},
                     'passed': baseline['passed'], 'baseline_passed': baseline['passed'],
                     'baseline_checked_at': baseline['checked_at'],
                     'baseline_artifact_sha256': baseline['artifact_sha256'],
                     'artifact_sha256': baseline['artifact_sha256']}
            run.guard_history.append(entry)
            self.emit(run, 'guard_revision_skipped', stage=stage, reason=entry['reason'],
                      artifact_sha256=entry['artifact_sha256'])
            self.store.save(run)
            return final
        try:
            result = await self.action(run, 'verification', f'Agent Guard: {stage}',
                                       lambda: inspect(backend, run, stage))
        except (OrganizationPermissionError, ValidationError, BudgetPlanError) as exc:
            result = output_failure(exc)
        run.verification = result
        errors = record(run, stage, result, lambda kind, **data: self.emit(run, kind, **data))
        entry = run.guard_history[-1]
        comparison = compare(baseline, entry, stage)
        entry.update(changed=True, comparison=comparison, baseline_passed=baseline['passed'],
                     baseline_checked_at=baseline['checked_at'],
                     baseline_artifact_sha256=baseline['artifact_sha256'])
        run.verification_history.append({'stage': stage, 'round': run.research_round, **result.model_dump(mode='json'),
            'checked_at': entry['checked_at'], 'passed': entry['passed'],
            'artifact_sha256': entry['artifact_sha256'], 'baseline_artifact_sha256': baseline['artifact_sha256'],
            'comparison': comparison})
        self.emit(run, 'guard_revision_compared', stage=stage, passed=entry['passed'], counts=comparison['counts'],
                  artifact_sha256=entry['artifact_sha256'], baseline_artifact_sha256=baseline['artifact_sha256'])
        self.store.save(run)
        if errors:
            # 고친 초안은 run.drafts와 이번 Guard 기록에 남기고, 사람 최종 승인 요청은 하지 않는다.
            self.emit(run, 'guard_exhausted', stage=stage, attempt=1, counts=comparison['counts'])
            raise GuardRejected(stage)
        return result

    async def advance(self, run_id: str) -> OfficeRun:
        """사람이 승인한 범위에서 업무를 수행하고 각 Guard를 통과한 뒤에만 다음 단계로 이동한다."""
        with self.store.operation(run_id) as run:
            self.require_current_organization(run)
            if run.request.mode == 'live' and not self.allow_live:
                raise Conflict('실제 업무 실행을 허용한 서버 또는 CLI에서 진행하세요.')
            resumed_from = None
            if run.status in ('interrupted', 'action_required'):
                resumed_from = run.resume_status or run.current_stage
                self.emit(run, 'resume_started', stage=resumed_from, task=run.current_task,
                          completed_tasks=len(run.completed_tasks))
                # 승인 대기 중 사람의 질의 응답만 실패했다면 승인 대기로 되돌린다.
                # 이를 ready로 바꿔 승인 없이 조사를 시작해서는 안 된다.
                if resumed_from in ('awaiting_plan_approval', 'awaiting_final_approval'):
                    run.status = run.current_stage = resumed_from
                    run.resume_status, run.error = None, None
                    self.emit(run, 'resume_completed', stage=resumed_from,
                              reason='승인 대기로 복구했습니다. 실패한 질의는 다시 제출할 수 있습니다.')
                    return self.store.get(run_id)
                if resumed_from not in ('planning', 'researching', 'verifying', 'writing', 'ready', 'needs_revision'):
                    raise Conflict('저장된 재개 단계를 확인할 수 없어 자동으로 조사를 시작하지 않습니다.')
                run.status = resumed_from
                run.error = None
            if run.status == 'planning':
                await self.make_plan(run)
                return self.store.get(run_id)
            if run.status not in ('ready', 'needs_revision') and not (
                    resumed_from and run.status in ('researching', 'verifying', 'writing')):
                raise Conflict(f'현재 상태({run.status})에서는 조사를 진행할 수 없습니다.')
            run.current_stage = run.status if run.status in ('researching', 'verifying', 'writing') else 'researching'
            run.status = 'ready'
            self.store.save(run)
            async def operation(backend):
                selected = {key: [s['id'] for s in plan['subtopics']] for key, plan in run.plans.items()}
                resume_cycle = resumed_from in ('researching', 'verifying', 'writing') and run.research_round > 0
                # 이전 조사 라운드의 통과 기록으로 미완료 추가 조사를 건너뛰지 않는다.
                collection_checks = [item for item in run.guard_history
                    if item.get('stage') == 'collection' and item.get('revision') == run.revision]
                last_collection = collection_checks[-1] if collection_checks else {}
                already_verified = (resume_cycle and bool(last_collection.get('passed'))
                    and last_collection.get('round') == run.research_round)
                resume_collect_pending = resume_cycle and not already_verified
                async def collect():
                    nonlocal resume_collect_pending
                    run.current_stage = 'researching'
                    if not resume_collect_pending:
                        run.research_round += 1
                    resume_collect_pending = False
                    run.status = 'researching'
                    chosen = selected
                    if run.guard_retries.get(f'r{run.revision}:collection') and run.verification:
                        repair = {}
                        for issue in run.verification.issues:
                            if issue.retryable and issue.target_key in selected and issue.subtopic_ids:
                                ids = [topic for topic in issue.subtopic_ids if topic in selected[issue.target_key]]
                                if ids:
                                    repair.setdefault(issue.target_key, []).extend(ids)
                        from .corrections import requested_topic
                        for target_key, topics in selected.items():
                            for topic in topics:
                                if any(requested_topic(run, aid, target_key, topic) for aid in ('C','D')):
                                    repair.setdefault(target_key, []).append(topic)
                        if repair:
                            chosen = {key: list(dict.fromkeys(ids)) for key, ids in repair.items()}
                    await self.action(run, 'research', '재무 수치·설명 문서와 근거 수집', lambda: backend.collect(run, chosen))
                    run.status = 'verifying'
                    self.store.save(run)
                verification = (run.verification or Verification()) if already_verified else await self.guarded(run, backend, 'collection', collect)
                # Guard② 통과 후 회의한다. 회의 제안 자체는 Guard 판정과 별도로 기록한다.
                recommendations = [normalize_issue(run, i) for i in await backend.meeting(run, 'intermediate')]
                verification.issues.extend(recommendations)
                run.verification = verification
                pending = {}
                for issue in recommendations:
                    if issue.retryable and issue.target_key:
                        pending.setdefault(issue.target_key, []).extend(issue.subtopic_ids)
                # 질문 수 한도 때문에 아직 실행하지 않은 설명은 남은 상위 라운드에서 처리한다.
                # 검색 한도를 이미 소진한 질문은 경고로 남기고 같은 검색을 다시 시작하지 않는다.
                from .retry_policy import selected_for_kind
                unfinished=selected_for_kind(run,{key:[f['subtopic_id'] for f in values] for key,values in run.findings.items()},'document')
                for key,topics in unfinished.items():pending.setdefault(key,[]).extend(topics)
                if pending and run.research_round < run.request.max_research_rounds:
                    selected = {key: list(dict.fromkeys(ids)) for key, ids in pending.items() if ids}
                    from .research_budget import admit_additional_research
                    decision = admit_additional_research(run,getattr(backend,'budget',None),selected)
                    for entry in decision['deferred']:
                        run.research_deferrals.append({**entry,'revision':run.revision,'round':run.research_round,'at':now()})
                        self.emit(run,'additional_research_deferred',**entry,
                            estimate=decision['estimates'].get(entry['target_key']+':'+entry['subtopic_id']))
                    self.store.save(run)
                    mandatory = next((e for e in decision['deferred'] if e['required']),None)
                    if mandatory:
                        from .token_budget import AgentBudgetExceeded
                        raise AgentBudgetExceeded(mandatory['budget_agent'],
                            '필수 보완 조사의 검색·독립 검토 비용을 확보하지 못했습니다. '+mandatory['reason'])
                    selected = decision['admitted']
                    if selected:
                        self.emit(run, 'research_requested', targets=selected,forecast=decision.get('estimates'))
                        await self.guarded(run, backend, 'collection', collect)
                        await backend.meeting(run, 'intermediate_followup')
                    else:
                        # 선택 설명의 한계는 최종 검증과 보고서에 남기고 작성·최종 검토로 진행한다.
                        pending = {}
                async def write():
                    run.current_stage = 'writing'
                    run.status = 'writing'
                    from .report_format import repair_format_only
                    repaired = bool(run.guard_retries.get(f'r{run.revision}:report',0)) and repair_format_only(
                        run,lambda kind,**data:self.emit(run,kind,**data))
                    if repaired:
                        self.emit(run,'completed_task_skipped',task='report_body_regeneration',
                                  reason='JSON 포장 형식만 코드로 정리하고 기존 본문을 E에게 재검토합니다.')
                    elif (not resumed_from or not run.drafts or
                            run.guard_retries.get(f'r{run.revision}:report', 0)):
                        run.drafts = await self.action(run, 'writing', '검증된 자료로 보고서 작성·편집', lambda: backend.write(run))
                    else:
                        self.emit(run, 'completed_task_skipped', task='report_draft', reason='저장된 보고서 초안을 재사용합니다.')
                    run.status = 'verifying'
                    run.current_stage = 'verifying'
                    self.store.save(run)
                final = await self.guarded(run, backend, 'report', write)
                from .revision_check import revision_digest
                baseline, before = run.guard_history[-1], revision_digest(run)
                # 검증 AI가 보고서에서 찾은 문제는 한 번 고친다. 코드의 근거 확인을 통과한 문장만 바뀐다.
                await backend.revise(run, final)
                # 고친 보고서는 같은 보고서 검증 경로로 다시 검사한다. 차단 오류가 남으면 승인 요청 전에 중단한다.
                final = await self.recheck(run, backend, final, baseline, before)
                # 해결되지 않은 회의 권고는 최종 결과에서 사라지지 않게 남긴다.
                if not pending:
                    final.issues.extend(recommendations)
                final.issues = list({i.model_dump_json(): i for i in final.issues}.values())
                run.verification = final
                run.report = assemble(run)
                self.store.write_report(run)
                run.status = 'awaiting_final_approval'
                run.current_stage = 'awaiting_final_approval'
                run.resume_status = None
                self.emit(run, 'verification_result', stage='report', result=final.model_dump(mode='json'))
                self.emit(run, 'approval_requested', stage='final', actor='A',
                          blocking=any(i.severity == 'blocking' for i in final.issues))
                self.emit(run, 'resume_completed', stage='report') if resumed_from else None
            await self.execute(run, operation)
        return self.store.get(run_id)
