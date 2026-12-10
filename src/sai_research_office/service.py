"""기획 승인부터 최종 승인까지 부서 업무를 이벤트 기반으로 연결한다."""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable

from .backends import make_backend
from .models import Decision, Issue, OfficeRequest, OfficeRun, Verification, now
from .organization import DEPARTMENTS, organization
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
                                    retryable=f.get('retryable', True)))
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


class OfficeService:
    """승인과 실행을 분리하고 모든 부서가 같은 저장된 상태를 사용하게 한다."""
    def __init__(self, store: RunStore, backend_factory: Callable = make_backend, *, allow_live: bool = False):
        """실제 API 사용은 서버·CLI 실행 시 별도로 켠 경우에만 허용한다."""
        self.store, self.backend_factory, self.allow_live = store, backend_factory, allow_live

    def emit(self, run: OfficeRun, kind: str, **payload):
        """각 이벤트에 수정 회차를 연결해 승인 후 재작업을 구분한다."""
        self.store.event(run.run_id, kind, revision=run.revision, **payload)

    def meeting(self, run: OfficeRun, stage: str, detail: str):
        """회의 안건·산출물 공유를 기록한다. 생성되지 않은 LLM 대화를 발화로 꾸미지 않는다."""
        self.emit(run, 'meeting', meeting_id=f'{run.run_id}:r{run.revision}:{stage}:{run.research_round}',
                  stage=stage, participants=['A', 'B', 'C', 'D', 'E'],
                  record_type='system_agenda', detail=detail)

    async def action(self, run: OfficeRun, department: str, work: str, function):
        """부서장·구성원·업무 ID와 결과 상태를 기록하고 누적 작업 한도를 적용한다."""
        req = run.request
        if run.usage['department_actions'] >= req.max_department_actions:
            raise OfficeLimit('부서 작업 횟수 한도에 도달했습니다.')
        if (run.usage['calls'] >= req.max_llm_calls or run.usage['total_tokens'] >= req.max_total_tokens
                or run.usage['execution_seconds'] >= req.max_execution_seconds):
            raise OfficeLimit('모델 호출·토큰·실행 시간 한도에 도달했습니다.')
        run.usage['department_actions'] += 1
        task_id = f"{run.run_id}:r{run.revision}:a{run.usage['department_actions']}"
        leader, members, _ = DEPARTMENTS[department]
        self.emit(run, 'task_started', task_id=task_id, department=department, actor=leader,
                  assignees=members, work=work, execution_type='department_model_and_tools')
        self.store.save(run)
        try:
            result = await function()
        except BaseException as exc:
            self.emit(run, 'task_failed', task_id=task_id, error_type=type(exc).__name__)
            raise
        self.emit(run, 'task_completed', task_id=task_id, department=department, work=work)
        self.store.save(run)
        return result

    async def execute(self, run: OfficeRun, operation):
        """단계 실패에도 사용량을 저장하고 실행 종료 사유를 정규화한다."""
        backend = self.backend_factory(run.request.mode)
        started = time.monotonic()
        try:
            remaining = max(0.01, run.request.max_execution_seconds - run.usage['execution_seconds'])
            async with asyncio.timeout(remaining):
                async with backend.session(run, lambda kind, **data: self.emit(run, kind, **data)):
                    await operation(backend)
        except Exception as exc:
            exhausted = isinstance(exc, (OfficeLimit, TimeoutError)) or type(exc).__name__ == 'BudgetExceeded'
            run.status = 'budget_exhausted' if exhausted else 'failed'
            run.error = {'code': type(exc).__name__, 'message':
                         '설정된 실행 예산에 도달했습니다.' if exhausted else '부서 업무 실행에 실패했습니다. 서버의 설정·자료 상태를 확인하세요.'}
            self.emit(run, 'execution_stopped', status=run.status, error=run.error)
        finally:
            for key in ('calls', 'input_tokens', 'output_tokens', 'total_tokens'):
                if key in backend.usage:
                    run.usage[key] = backend.usage[key]
            run.usage['execution_seconds'] += round(time.monotonic() - started, 3)
            self.store.save(run)

    async def create(self, request: OfficeRequest) -> OfficeRun:
        """요청을 저장하고 계획만 생성한 뒤 사람의 승인을 기다린다."""
        if request.mode == 'live' and not self.allow_live:
            raise Conflict('실제 실행은 서버의 --allow-live 또는 CLI의 --allow-api-calls 설정이 필요합니다.')
        run = OfficeRun(request=request, organization=organization())
        self.store.create(run)
        self.emit(run, 'request_received', mode=request.mode, target_keys=[t.key for t in request.targets])
        with self.store.operation(run.run_id) as run:
            await self.make_plan(run)
        return self.store.get(run.run_id)

    async def make_plan(self, run: OfficeRun):
        """전체 회의에서 제시할 계획 산출물을 생성한다."""
        async def operation(backend):
            self.meeting(run, 'planning', '요청·기업·기간·기준과 부서별 업무를 확인합니다.')
            run.plans = await self.action(run, 'planning', '조사 범위·질문·부서 업무 계획', lambda: backend.plan(run))
            run.status = 'awaiting_plan_approval'
            self.emit(run, 'approval_requested', stage='plan', actor='A', plans=run.plans)
        await self.execute(run, operation)

    def decide(self, run_id: str, stage: str, decision: Decision) -> OfficeRun:
        """같은 승인 ID는 중복 처리하지 않고 계획과 최종 승인을 명확히 구분한다."""
        if stage not in ('plan', 'final'):
            raise Conflict('승인 단계는 plan 또는 final이어야 합니다.')
        with self.store.operation(run_id) as run:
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
            self.emit(run, 'human_decision', **payload)
            if decision.approve:
                run.status = 'ready' if stage == 'plan' else 'completed'
            else:
                run.feedback.append(decision.comment)
                run.revision += 1
                run.status = 'planning' if stage == 'plan' else 'needs_revision'
                run.drafts, run.report, run.verification = {}, '', None
            self.store.save(run)
        return self.store.get(run_id)

    async def advance(self, run_id: str) -> OfficeRun:
        """승인된 작업을 진행하고 최종 승인 지점에서 반드시 멈춘다."""
        with self.store.operation(run_id) as run:
            if run.request.mode == 'live' and not self.allow_live:
                raise Conflict('실제 업무 실행을 허용한 서버 또는 CLI에서 진행하세요.')
            if run.status == 'planning':
                await self.make_plan(run)
                return self.store.get(run_id)
            if run.status not in ('ready', 'needs_revision'):
                raise Conflict(f'현재 상태({run.status})에서는 조사를 진행할 수 없습니다.')
            async def operation(backend):
                selected = {key: [s['id'] for s in plan['subtopics']] for key, plan in run.plans.items()}
                # 회차 한도는 수정마다 적용하고 호출·토큰·작업 한도는 실행 전체에 누적한다.
                for _ in range(run.request.max_research_rounds):
                    run.research_round += 1
                    run.status = 'researching'
                    await self.action(run, 'research', '검색·SQL·계산 및 근거 수집', lambda: backend.collect(run, selected))
                    run.status = 'verifying'
                    verification = await self.action(run, 'verification', '수집 결과의 수치·출처 검사',
                                                     lambda: backend.verify(run, final=False))
                    verification.issues.extend(audit_links(run))
                    run.verification = verification
                    run.verification_history.append({'stage': 'collection', 'round': run.research_round,
                                                      **verification.model_dump(mode='json')})
                    self.meeting(run, 'verification', '검증 결과와 추가 수집 대상을 공유합니다.')
                    self.emit(run, 'verification_result', stage='collection', result=verification.model_dump(mode='json'))
                    selected = {}
                    for issue in verification.issues:
                        if issue.retryable and issue.target_key:
                            selected.setdefault(issue.target_key, []).extend(issue.subtopic_ids)
                    selected = {key: list(dict.fromkeys(ids)) for key, ids in selected.items() if ids}
                    if not selected:
                        break
                    self.emit(run, 'research_requested', targets=selected)
                run.status = 'writing'
                run.drafts = await self.action(run, 'writing', '검증 결과를 반영한 보고서 초안 작성', lambda: backend.write(run))
                if any(not run.drafts.get(t.key, '').strip() for t in run.request.targets):
                    raise ValueError('대상 기업의 보고서가 누락되었습니다.')
                run.status = 'verifying'
                final = await self.action(run, 'verification', '작성 후 보고서 수치 재검증', lambda: backend.verify(run, final=True))
                # 중간 검증의 오류를 최종 수치 검사로 갱신하되 자료 부족·연결 오류는 유지한다.
                final.issues.extend(audit_links(run))
                run.verification = final
                run.verification_history.append({'stage': 'report', 'round': run.research_round,
                                                  **final.model_dump(mode='json')})
                run.report = assemble(run)
                self.store.write_report(run)
                run.status = 'awaiting_final_approval'
                self.emit(run, 'verification_result', stage='report', result=final.model_dump(mode='json'))
                self.emit(run, 'approval_requested', stage='final', actor='A',
                          blocking=any(i.severity == 'blocking' for i in final.issues))
            await self.execute(run, operation)
        return self.store.get(run_id)
