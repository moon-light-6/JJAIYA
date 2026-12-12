"""보고서 수정 후 전체 재검증·수정 전후 오류 비교·최종 승인 차단을 실제 API 없이 검증한다."""
import asyncio
import json
from copy import deepcopy
from hashlib import sha256

import pytest
from sai_research_office.backends import MockBackend
from sai_research_office.models import Decision, Issue, OfficeRequest, Verification
from sai_research_office.revision_check import compare
from sai_research_office.service import OfficeService
from sai_research_office.store import Conflict, RunStore

TARGET = dict(company='평가용가상기업', corp_code='99999999', fiscal_year=2025, rcept_no='20260101000000')
KEY = '99999999_2025_consolidated_20260101000000'


def request(**options):
    """재무 정보가 없는 합성 요청을 만든다."""
    return OfficeRequest(request='합성 기업 재무 조사', targets=[TARGET], **options)


def digest(drafts):
    """guard.record와 같은 방식의 보고서 산출물 해시."""
    return sha256(json.dumps(drafts, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


class Revising(MockBackend):
    """보고서 검증의 Python 결과를 회차별로 지정하고, F의 수정이 초안을 바꾸는지 고른다."""
    def __init__(self, initial=(), revised=(), change=True):
        super().__init__()
        self.initial, self.revised, self.change = list(initial), list(revised), change
        self.final_checks = 0
        self.snapshot = None

    async def _verify_numbers(self, run, *, final):
        if not final:
            return Verification()
        self.final_checks += 1
        issues = self.initial if self.final_checks == 1 else self.revised
        return Verification(issues=[i.model_copy() for i in issues])

    async def revise(self, run, verification):
        # 수정 직전 상태를 저장해 최초 기록이 덮어쓰이지 않았는지 확인한다.
        self.snapshot = {'drafts': deepcopy(run.drafts), 'guard_history': deepcopy(run.guard_history),
                         'verification_history': deepcopy(run.verification_history)}
        if self.change:
            run.drafts = {k: v + '\n\n검증 지적을 반영한 합성 문장입니다.' for k, v in run.drafts.items()}


def e_review(flag_first_report=None, flag_every_report=None):
    """E의 의미 검토를 고정한다. 지정한 보고서 검토 회차에서만 지적을 낸다."""
    calls = {'guard_report': 0}
    async def review(self, aid, phase, material):
        issues = []
        if phase == 'guard_report':
            calls['guard_report'] += 1
            if flag_every_report:
                issues = [flag_every_report]
            elif flag_first_report and calls['guard_report'] == 1:
                issues = [flag_first_report]
        return {'speech': '합성 의미 검토', 'issues': issues, 'questions': [], 'evidence_ids': []}
    return review, calls


def run_to_final(tmp_path, backend):
    service = OfficeService(RunStore(tmp_path), lambda mode: backend)
    async def check():
        state = await service.create(request())
        service.decide(state.run_id, 'plan', Decision(actor='사람', approve=True))
        return await service.advance(state.run_id)
    return service, asyncio.run(check())


def stage_entries(state, stage):
    return [g for g in state.guard_history if g['stage'] == stage]


def final_requested(service, state):
    return any(e['kind'] == 'approval_requested' and e.get('stage') == 'final' for e in service.store.events(state.run_id))


def test_fixed_issue_is_resolved_and_final_approval_is_possible(tmp_path):
    unclear = Issue(code='fact_unclear_basis', target_key=KEY, subject='매출액', location='수익성',
                    detail='매출액 문장의 기준이 불명확합니다.')
    backend = Revising(initial=[unclear], revised=[])
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'awaiting_final_approval', state.error
    revision = stage_entries(state, 'report_revision')[-1]
    counts = revision['comparison']['counts']
    assert (counts['resolved'], counts['remaining'], counts['new']) == (1, 0, 0)
    assert revision['comparison']['resolved'][0]['code'] == 'fact_unclear_basis'
    assert revision['passed'] and revision['python']['passed']
    assert backend.final_checks == 2
    assert final_requested(service, state)
    done = service.decide(state.run_id, 'final', Decision(actor='사람', approve=True))
    assert done.status == 'completed'


def test_issue_flagged_by_e_that_python_confirms_as_remaining_blocks_approval(tmp_path, monkeypatch):
    """E가 지적한 수치 오류를 F가 고치지 못하고 Python 재검증이 차단 오류로 확인하면 중단한다."""
    from sai_research_office.agents import AgentRuntime
    flagged = {'code': 'fact_mismatch', 'target_key': KEY, 'subject': '매출액', 'detail': '매출액이 원문과 다릅니다.',
               'severity': 'blocking'}
    review, _ = e_review(flag_first_report=flagged)
    monkeypatch.setattr(AgentRuntime, 'review', review)
    still = Issue(code='fact_mismatch', target_key=KEY, subject='매출액', severity='blocking',
                  detail='매출액 1,000원은 원문 900원과 다릅니다.')
    backend = Revising(initial=[], revised=[still])
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'guard_failed'
    assert state.error['code'] == 'GuardRejected'
    revision = stage_entries(state, 'report_revision')[-1]
    counts = revision['comparison']['counts']
    assert (counts['resolved'], counts['remaining'], counts['new']) == (0, 1, 0)
    assert counts['remaining_blocking'] == 1
    remaining = revision['comparison']['remaining'][0]
    assert remaining['origin'] == 'python' and remaining['match'] == 'identity' and remaining['blocking']
    assert not revision['passed']
    # 수정된 초안은 남고 최종 승인 요청·승인은 없다.
    assert state.drafts == revision['artifact'] != backend.snapshot['drafts']
    assert not final_requested(service, state)
    assert not (service.store.root / state.run_id / 'report.md').exists()
    with pytest.raises(Conflict):
        service.decide(state.run_id, 'final', Decision(actor='사람', approve=True, acknowledge_partial=True))
    events = [e for e in service.store.events(state.run_id) if e['kind'] == 'guard_exhausted']
    assert events and events[-1]['stage'] == 'report_revision'


def test_new_blocking_issue_from_revision_blocks_approval(tmp_path):
    new = Issue(code='fact_mismatch', target_key=KEY, subject='영업이익', severity='blocking',
                detail='수정 문장의 영업이익이 원문과 다릅니다.')
    backend = Revising(initial=[], revised=[new])
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'guard_failed'
    counts = stage_entries(state, 'report_revision')[-1]['comparison']['counts']
    assert (counts['resolved'], counts['remaining'], counts['new'], counts['new_blocking']) == (0, 0, 1, 1)
    assert not final_requested(service, state)
    # 두 번째 자동 수정이나 재시도는 하지 않는다.
    assert backend.final_checks == 2
    assert len(stage_entries(state, 'report_revision')) == 1


def test_clean_revision_is_recorded_and_waits_for_final_approval(tmp_path):
    backend = Revising(initial=[], revised=[])
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'awaiting_final_approval', state.error
    revision = stage_entries(state, 'report_revision')[-1]
    assert revision['changed'] and not revision.get('skipped') and revision['passed']
    assert revision['comparison']['counts'] == {'resolved': 0, 'remaining': 0, 'new': 0,
                                                 'remaining_blocking': 0, 'new_blocking': 0, 'ambiguous': 0}
    history = [h for h in state.verification_history if h['stage'] == 'report_revision']
    assert len(history) == 1 and history[0]['passed'] and history[0]['checked_at']
    assert final_requested(service, state)
    assert '검증 지적을 반영한 합성 문장입니다.' in state.report
    restored = RunStore(tmp_path).get(state.run_id)
    assert restored.guard_history == state.guard_history


def test_unchanged_report_skips_full_recheck(tmp_path):
    backend = Revising(initial=[], revised=[], change=False)
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'awaiting_final_approval', state.error
    assert backend.final_checks == 1  # 최초 보고서 검증 한 번뿐
    skipped = stage_entries(state, 'report_revision')
    assert len(skipped) == 1 and skipped[0]['skipped'] and not skipped[0]['changed']
    assert skipped[0]['reason']
    assert not skipped[0]['llm']['executed']
    assert skipped[0]['artifact_sha256'] == stage_entries(state, 'report')[-1]['artifact_sha256']
    # 생략은 검증 결과가 아니므로 검증 이력에는 최초 보고서 검증이 마지막으로 남는다.
    assert state.verification_history[-1]['stage'] == 'report'
    kinds = [e['kind'] for e in service.store.events(state.run_id)]
    assert 'guard_revision_skipped' in kinds and 'guard_revision_compared' not in kinds
    tasks = [e.get('work') for e in service.store.events(state.run_id) if e['kind'] == 'task_started']
    assert 'Agent Guard: report_revision' not in tasks


def test_recheck_keeps_initial_records_and_hashes(tmp_path):
    unclear = Issue(code='fact_unclear_basis', target_key=KEY, subject='매출액', detail='기준이 불명확합니다.')
    backend = Revising(initial=[unclear], revised=[unclear])
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'awaiting_final_approval', state.error
    before = backend.snapshot
    n = len(before['guard_history'])
    # 최초 검증 기록은 재검증 후에도 그대로다.
    assert state.guard_history[:n] == before['guard_history']
    assert state.verification_history[:len(before['verification_history'])] == before['verification_history']
    initial, revision = state.guard_history[n - 1], state.guard_history[n]
    assert initial['stage'] == 'report' and revision['stage'] == 'report_revision'
    assert initial['artifact'] == before['drafts']
    assert initial['artifact_sha256'] == digest(before['drafts'])
    assert revision['artifact_sha256'] == digest(state.drafts) == digest(revision['artifact'])
    assert revision['artifact_sha256'] != initial['artifact_sha256']
    assert revision['baseline_artifact_sha256'] == initial['artifact_sha256']
    assert revision['baseline_passed'] is True and revision['checked_at'] >= initial['checked_at']
    history = [h for h in state.verification_history if h['stage'] == 'report_revision'][-1]
    assert history['artifact_sha256'] == revision['artifact_sha256']
    counts = revision['comparison']['counts']
    assert (counts['resolved'], counts['remaining'], counts['new']) == (0, 1, 0)
    assert revision['comparison']['remaining'][0]['match'] == 'exact'


def test_llm_warning_alone_does_not_block_after_revision(tmp_path, monkeypatch):
    from sai_research_office.agents import AgentRuntime
    objection = {'code': 'fact_mismatch', 'target_key': KEY, 'subject': '부채비율',
                 'detail': '부채비율 해석이 의심됩니다.', 'severity': 'blocking'}
    review, calls = e_review(flag_every_report=objection)
    monkeypatch.setattr(AgentRuntime, 'review', review)
    backend = Revising(initial=[], revised=[])
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'awaiting_final_approval', state.error
    assert calls['guard_report'] == 2  # 최초 검증과 수정 후 재검증에서 E가 각각 검토했다
    revision = stage_entries(state, 'report_revision')[-1]
    assert revision['passed'] and revision['python']['passed'] and revision['llm']['passed']
    # 통합 브랜치의 numeric_review는 코드로 확인되지 않은 E의 수치 지적을 경고 코드로 바꾼다.
    assert [(i['code'], i['severity']) for i in revision['llm']['review']['issues']] == [
        ('llm_numeric_review_required', 'warning')]
    remaining = revision['comparison']['remaining']
    assert len(remaining) == 1 and remaining[0]['origin'] == 'llm' and not remaining[0]['blocking']
    assert final_requested(service, state)


def entry(python=(), llm=(), stage='report', passed=True):
    return {'stage': stage, 'passed': passed, 'python': {'issues': [Issue(**i).model_dump() for i in python]},
            'llm': {'review': {'issues': [Issue(**i).model_dump() for i in llm]}}}


def test_compare_uses_identity_not_only_text():
    sales = dict(code='fact_mismatch', target_key=KEY, subject='매출액', severity='blocking', detail='매출액 100 불일치')
    profit = dict(sales, subject='영업이익', detail='영업이익 불일치')
    result = compare(entry([sales]), entry([dict(sales, detail='매출액 120 불일치'), profit], stage='report_revision'))
    assert [i['match'] for i in result['remaining']] == ['identity']
    assert result['remaining'][0]['before_detail'] == '매출액 100 불일치'
    assert [i['subject'] for i in result['new']] == ['영업이익']
    assert result['counts']['remaining_blocking'] == result['counts']['new_blocking'] == 1


def test_compare_does_not_resolve_issue_it_cannot_identify():
    """대상·주제·항목·위치가 없는 오류는 같은 코드가 남아 있으면 해결로 보지 않는다."""
    vague = dict(code='verification_scope_partial', detail='일부만 검증했습니다.')
    result = compare(entry([vague]), entry([dict(vague, detail='검증 범위가 일부입니다.')]))
    assert result['counts']['resolved'] == 0 and result['counts']['ambiguous'] == 1
    # 같은 코드가 사라졌으면 해결로 본다.
    assert compare(entry([vague]), entry([]))['counts']['resolved'] == 1


def test_compare_keeps_distinct_subjects_apart_and_counts_duplicates():
    a = dict(code='fact_unclear_basis', target_key=KEY, subject='매출액', detail='기준 불명확')
    b = dict(a, subject='매출원가')
    result = compare(entry([a, b]), entry([a]))
    assert result['counts'] == {'resolved': 1, 'remaining': 1, 'new': 0, 'remaining_blocking': 0,
                                'new_blocking': 0, 'ambiguous': 0}
    assert result['resolved'][0]['subject'] == '매출원가'


class RewriteAfterGuard(MockBackend):
    """최초 보고서 Guard만 차단 오류를 내고, F 재작성 후의 재검사는 통과한다(통합 브랜치의 실제 수정 경로)."""
    def __init__(self, first):
        super().__init__()
        self.first, self.final_checks, self.writes = first, 0, 0

    async def _verify_numbers(self, run, *, final):
        if not final:
            return Verification()
        self.final_checks += 1
        return Verification(issues=[self.first.model_copy()] if self.final_checks == 1 else [])

    async def write(self, run):
        self.writes += 1
        drafts = await super().write(run)
        return {k: v + f'\n\n재작성 {self.writes}회차' for k, v in drafts.items()}


def test_guard_rewrite_of_report_records_before_after_comparison(tmp_path):
    wrong = Issue(code='fact_mismatch', target_key=KEY, subject='매출액', severity='blocking',
                  detail='매출액이 원문과 다릅니다.')
    backend = RewriteAfterGuard(wrong)
    service, state = run_to_final(tmp_path, backend)
    assert state.status == 'awaiting_final_approval', state.error
    reports = stage_entries(state, 'report')
    assert [r['passed'] for r in reports] == [False, True] and backend.writes == 2
    first, retry = reports
    assert 'comparison' not in first
    counts = retry['comparison']['counts']
    assert (counts['resolved'], counts['remaining'], counts['new']) == (1, 0, 0)
    assert retry['changed'] and retry['baseline_artifact_sha256'] == first['artifact_sha256'] != retry['artifact_sha256']
    history = [h for h in state.verification_history if h['stage'] == 'report']
    assert 'comparison' not in history[0] and history[1]['comparison']['counts'] == counts
    compared = [e for e in service.store.events(state.run_id) if e['kind'] == 'guard_revision_compared']
    assert [e['stage'] for e in compared] == ['report']
    # 기본 사후 수정 지점은 초안을 바꾸지 않으므로 report_revision 재검증은 생략 기록만 남는다.
    assert [g.get('skipped') for g in stage_entries(state, 'report_revision')] == [True]
