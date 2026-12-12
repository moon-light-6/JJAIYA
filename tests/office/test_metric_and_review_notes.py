"""실행에서 발견된 ROE 오판정·검토 메모 재추출을 유료 호출 없이 재현한다."""
from decimal import Decimal
import pytest
from fin_research.tools.metric_identity import metric_key
from fin_research.tools.financial_expression import requirement_key, resolve_expression
from fin_research.verify.accounts import AccountStore
from fin_research.verify.nodes.verify_claim import judge
from fin_research.verify.state import Claim
from sai_research_office.models import OfficeRun, OfficeRequest
from sai_research_office.report_parts import verification_report
from sai_research_office.verification_notes import render_notes, TITLE
import asyncio
from types import SimpleNamespace


def store():
    """동일 접수번호의 전체 순이익과 당기·전기 자본만 제공한다."""
    def row(name, account, current, prior, statement):
        return dict(account_nm=name, account_id=account, thstrm_amount=Decimal(current),
                    frmtrm_amount=Decimal(prior), sj_div=statement, fs_div='CFS',
                    rcept_no='20260323001543', account_detail='-', ord=1)
    rows = [row('당기순이익', 'ifrs-full_ProfitLoss', '-102420702080', '1', 'CIS'),
            row('자본총계', 'ifrs-full_Equity', '737770483785', '875584263726', 'BS')]
    return AccountStore(fetch=lambda *args: rows)


@pytest.mark.parametrize('name', ['ROE', '자기자본이익률', '자기자본이익률(ROE)',
                                  'ROE ( 자기자본이익률 )', '자기자본수익률（roe）'])
def test_same_metric_uses_average_equity_even_with_extracted_base_item(name):
    claim = Claim(id='C1', text=name, item=name, base_item='자기자본이익률',
        value=-12.696612724264064, value_text='-12.696612724264064', unit='%',
        year=2025, scope='consolidated')
    result = judge(claim, store(), '00838005', 2025, '20260323001543')
    assert result.label == 'match'
    assert result.account_id == 'ratio:roe'
    assert result.db_value_won == pytest.approx(-12.696612724264064)
    assert requirement_key(name) == requirement_key('ROE')
    wrong = claim.model_copy(update={'value': -13.882461325173765, 'value_text': '-13.882461325173765'})
    assert judge(wrong, store(), '00838005', 2025, '20260323001543').label == 'mismatch'


@pytest.mark.parametrize('name', ['지배주주 ROE', 'ROE(기말)', 'ROE(ROA)', '자기자본이익률(TTM)'])
def test_different_basis_is_not_collapsed_by_parenthesis_or_base_item(name):
    assert metric_key(name) is None
    expression = resolve_expression(name, base_item='ROE')
    assert expression.item == name


def test_cashflow_account_and_period_operations_remain_distinct():
    assert resolve_expression('재고자산의 증가', statement_type='CF').operation == 'level'
    assert requirement_key('매출액 증감액') != requirement_key('매출액')


def note_run():
    """검토 메모와 실제 서술을 구분할 최소 실행 상태를 만든다."""
    run = OfficeRun(request=OfficeRequest(request='검사', targets=[dict(company='가상기업',
        corp_code='00838005', fiscal_year=2025, rcept_no='20260323001543')]))
    target = run.request.targets[0]
    run.report_verification_notes[target.key] = ['판관비 증감액 4,585백만원은 단위 확인이 필요합니다.']
    run.drafts[target.key] = '## 수익성\n\n매출액은 999원 [S1]입니다.\n\n' + render_notes(run.report_verification_notes[target.key])
    return run, target


def test_registered_notes_survive_resume_and_stay_visible_but_are_not_claims():
    run, target = note_run()
    resumed = OfficeRun.model_validate_json(run.model_dump_json())
    text, checked = verification_report(resumed, target)
    assert '999원' in text and '4,585' not in text
    assert '4,585' in resumed.drafts[target.key]
    assert checked == [dict(title=TITLE, method='separate_review_metadata_exact_render_match')]
    assert resumed.request.max_total_tokens == 800000


def test_tampered_or_unregistered_note_heading_does_not_hide_numbers():
    run, target = note_run()
    run.drafts[target.key] += '\n\n매출액은 123원으로 확정했습니다.'
    assert '123원' in verification_report(run, target)[0]
    run, target = note_run()
    run.report_verification_notes.clear()
    assert '4,585' in verification_report(run, target)[0]


def test_copied_note_in_financial_body_remains_subject_to_verification():
    run, target = note_run()
    run.drafts[target.key] = '## 수익성\n판관비 증감액은 4,585백만원입니다.\n\n' + render_notes(run.report_verification_notes[target.key])
    assert '4,585백만원' in verification_report(run, target)[0]


def test_writer_receives_corrections_separately_without_changing_findings(monkeypatch):
    """실제 작성 연결부를 모의 호출해 보완 지시와 조사 한계가 섞이지 않음을 검사한다."""
    from contextlib import nullcontext
    from sai_research_office import backends
    from sai_research_office.models import Verification, Issue
    from fin_research.research.nodes import writer
    from fin_research import companies
    run, target = note_run()
    run.plans[target.key] = dict(company=target.company, corp_code=target.corp_code, years=[2025],
        scope='consolidated', objective='조사', subtopics=[dict(id='profitability', title='수익성', questions=['원인은?'])])
    run.findings[target.key] = [dict(subtopic_id='profitability', status='partial',
        summary='원문 설명 [S1]', limitations=['원인 일부 미확인'], evidence_ids=['S1'], round=1)]
    detail = '판관비 증감액 4,585백만원은 재검토가 필요합니다.'
    run.verification = Verification(issues=[Issue(code='verdict_mismatch', detail=detail,
        target_key=target.key, subtopic_ids=['profitability'])])
    captured = []
    async def fake_writer(state, config):
        captured.append((state, config))
        return SimpleNamespace(update={'report': '## 수익성\n원문 설명 [S1]\n'})
    monkeypatch.setattr(writer, 'writer_node', fake_writer)
    monkeypatch.setattr(companies, 'use_run_companies', lambda *args: nullcontext())
    monkeypatch.setattr(backends, 'resolved', lambda *args: SimpleNamespace(company_config={}))
    backend = backends.LiveBackend()
    monkeypatch.setattr(backend, 'config', lambda *args: {'configurable': {}})
    reports = asyncio.run(backend._write_tools(run))
    state, config = captured[0]
    assert state['findings'][0].limitations == ['원인 일부 미확인']
    assert detail in config['configurable']['writer_review_corrections']['profitability'][0]
    assert detail in reports[target.key]  # 사람과 E에게 표시되는 의견은 보존한다.
    run.drafts = reports
    assert detail not in verification_report(run, target)[0]
    assert run.verification.issues[0].detail == detail  # 원래 오류·차단 판정은 지우지 않는다.


def test_e_final_review_keeps_notes_as_metadata_and_still_checks_actual_body():
    """E를 생략하지 않고 최종 검토 입력에서도 메모와 확정 주장을 분리한다."""
    from sai_research_office.verification_efficiency import review_in_units
    run, target = note_run()
    packets = []
    class Team:
        context_coverage = {}
        async def review(self, agent, phase, material):
            assert agent == 'E' and phase == 'guard_report'
            packets.append(material['review_packet'])
            return dict(speech='독립 검토', questions=[], evidence_ids=[], issues=[])
    data = dict(numeric_verification={'issues': [], 'details': {}}, review_rule='독립 검증')
    asyncio.run(review_in_units(Team(), run, 'guard_report', data, SimpleNamespace(emit=lambda *a, **kw: None)))
    assert len(packets) == 1
    assert '999원' in packets[0]['drafts'][target.key]
    assert '4,585' not in packets[0]['drafts'][target.key]
    assert '4,585' in packets[0]['verification_notes'][target.key][0]


def test_e_cannot_promote_note_to_error_but_same_actual_claim_is_checked(monkeypatch):
    """메모에만 있는 수치와 실제 본문에도 있는 수치를 구분해 독립 검증을 유지한다."""
    from sai_research_office import numeric_review
    from sai_research_office.models import Issue
    run, target = note_run()
    quote = '매출액 999원입니다.'
    run.report_verification_notes[target.key] = [quote]
    run.drafts[target.key] = '## 수익성\n추가 확인이 필요합니다.\n\n' + render_notes([quote])
    run.evidences[target.key] = [dict(evidence_id='S1', text='원문 매출액 1000원')]
    issue = Issue(code='verdict_mismatch', detail='E 수치 지적', target_key=target.key, check_kind='numeric',
        numeric_check=dict(text=quote, item='매출액', value_text='999', unit='원',
            year=2025, scope='consolidated', evidence_ids=['S1']))
    calls = []
    def fake_judge(*args, **kwargs):
        calls.append(1)
        return SimpleNamespace(label='mismatch', explanation='실제 본문 오류', model_dump=lambda **kw: {'label': 'mismatch'})
    monkeypatch.setattr(numeric_review, 'judge', fake_judge)
    result = numeric_review.adjudicate(run, {'issues': [issue.model_dump()]}, {target.key: object()})
    assert not calls and result['issues'][0]['severity'] == 'warning'
    assert '확정된 재무 주장' in result['numeric_adjudications'][0]['detail']
    run.drafts[target.key] = '## 수익성\n' + quote + '\n\n' + render_notes([quote])
    result = numeric_review.adjudicate(run, {'issues': [issue.model_dump()]}, {target.key: object()})
    assert len(calls) == 1 and result['issues'][0]['severity'] == 'blocking'


@pytest.mark.parametrize('name', ['ROE', '자기자본이익률', '자기자본이익률(ROE)'])
def test_e_numeric_recheck_uses_same_metric_identity_as_python_verification(name):
    """E의 재검증 요청에서도 한영 표시 이름으로 계산 기준이 바뀌지 않는다."""
    from sai_research_office.numeric_review import adjudicate
    from sai_research_office.models import Issue
    run, target = note_run()
    quote = name + '는 -12.6966%입니다.'
    run.drafts[target.key] = '## 수익성\n' + quote
    run.evidences[target.key] = [dict(evidence_id='S1', text='공식 재무제표 근거')]
    issue = Issue(code='verdict_mismatch', detail='E가 계산값 재확인 요청', target_key=target.key,
        check_kind='numeric', numeric_check=dict(text=quote, item=name, value_text='-12.6966',
            base_item='자기자본이익률', unit='%', year=2025, scope='consolidated', evidence_ids=['S1']))
    result = adjudicate(run, {'issues': [issue.model_dump()]}, {target.key: store()})
    assert result['numeric_adjudications'][0]['verdict']['label'] == 'match'
    assert result['issues'][0]['code'] == 'llm_numeric_objection_rejected'
