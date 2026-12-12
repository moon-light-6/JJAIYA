"""금액 계약·단위 오류·E의 오판·담당자 보완 전달을 실제 모델 없이 검사한다."""
from decimal import Decimal
import asyncio

import pytest

from fin_research.tools.money import (CStructuredAmount, DDocumentAmount, AmountBasis,
    AmountOrigin, compare_amounts)
from fin_research.verify.accounts import AccountStore
from fin_research.verify.nodes.verify_claim import judge
from fin_research.verify.state import Claim
from sai_research_office.models import OfficeRun, OfficeRequest, Issue, Decision, Verification
from sai_research_office.corrections import dispatch, pending_for, record_recheck
from sai_research_office.retry_policy import selected_for_kind, normalize_issue
from sai_research_office.numeric_review import adjudicate

CORP = '12345678'
RECEIPT = '20260301000001'


def make_run(**extra):
    """외부 DB와 무관한 합성 기업의 실행을 만든다."""
    return OfficeRun(request=OfficeRequest(request='합성 검증', targets=[dict(
        company='합성기업', corp_code=CORP, fiscal_year=2025, rcept_no=RECEIPT)], **extra))


def test_db_and_label_units_are_separate_and_rounding_is_explicit():
    reference = CStructuredAmount(stored_value='1066330738953').normalize()
    label = CStructuredAmount.from_label(dict(annotation_status='verified',
        expected_value='1,066,330,739', unit='천원'))
    assert compare_amounts(reference, label.normalize()).kind == 'unclear_basis'
    label = label.model_copy(update={'rounding': 'nearest'})
    result = compare_amounts(reference, label.normalize())
    assert result.kind == 'precision_compatible'
    assert result.difference_won == Decimal(47)
    assert result.tolerance_won == Decimal(500)
    assert label.stored_value == '1,066,330,739' and label.stored_unit == '천원'
    with pytest.raises(ValueError):
        CStructuredAmount(stored_value='1066330738953', stored_unit='천원').normalize()


def test_decimal_does_not_lose_one_won_on_large_values():
    reference = CStructuredAmount(stored_value='10000000000000001').normalize()
    document = DDocumentAmount(raw_value='10000000000000000', raw_unit='원').normalize()
    assert compare_amounts(reference, document).kind == 'mismatch'
    assert compare_amounts(reference, document).difference_won == -1


def test_unit_error_is_not_accepted_as_rounding():
    reference = CStructuredAmount(stored_value='-11486140801').normalize()
    wrong = DDocumentAmount(raw_value='-11.49', raw_unit='조원').normalize()
    correct = DDocumentAmount(raw_value='-114.86', raw_unit='억원').normalize()
    assert compare_amounts(reference, wrong).kind == 'mismatch'
    assert compare_amounts(reference, correct).kind == 'precision_compatible'


@pytest.mark.parametrize('unit', ['%', '건', 'USD', ''])
def test_non_money_units_are_not_scaled(unit):
    with pytest.raises(ValueError):
        DDocumentAmount(raw_value='10', raw_unit=unit).normalize()


def test_same_source_is_not_independent_evidence_and_context_mismatch_is_deferred():
    basis = AmountBasis(corp_code=CORP, year=2025, scope='consolidated',
                        rcept_no=RECEIPT, metric='revenue')
    origin = AmountOrigin(source_file='same.xml')
    reference = CStructuredAmount(stored_value='1000', basis=basis, origin=origin).normalize()
    document = DDocumentAmount(raw_value='1', raw_unit='천원', basis=basis, origin=origin).normalize()
    result = compare_amounts(reference, document)
    assert result.kind == 'exact' and result.source_relation == 'same_origin'
    document = document.model_copy(update={'basis': basis.model_copy(update={'year': 2024})})
    assert compare_amounts(reference, document).kind == 'unclear_basis'


def test_label_comparison_year_is_explicit_and_draft_is_rejected():
    row = dict(annotation_status='verified', expected_value={'2025': '(100)', '2024': '80'}, unit='백만원')
    assert CStructuredAmount.from_label(row, year=2025).normalize().value_won == -100000000
    with pytest.raises(ValueError):
        CStructuredAmount.from_label(row)
    with pytest.raises(ValueError):
        CStructuredAmount.from_label({**row, 'annotation_status': 'draft'}, year=2025)


def cash_store():
    """전기 현금을 잘못 읽은 E의 지적을 재현할 고정 원 단위 값이다."""
    return AccountStore(fetch=lambda *args: [dict(account_nm='현금및현금성자산',
        account_id='ifrs-full_CashAndCashEquivalents', sj_div='BS', fs_div='CFS',
        rcept_no=RECEIPT, thstrm_amount=Decimal('32068809373'),
        frmtrm_amount=Decimal('41112736180'), ord=1)])


def numeric_issue(run, value='-9,043,926,807', unit='원'):
    """E가 지적한 문장·숫자·출처와 실행 대상이 연결된 입력을 만든다."""
    target = run.request.targets[0]
    text = f'2025년 연결 현금및현금성자산 증감액은 {value}{unit}입니다.'
    run.findings[target.key] = [dict(subtopic_id='stability', summary=text)]
    run.evidences[target.key] = [dict(evidence_id='S1', text=text)]
    return Issue(code='CASH_EQ_DIFF_ERROR', detail='E가 현금 증감액이 틀렸다고 지적',
        target_key=target.key, subject='현금및현금성자산 증감액', category='actual_error',
        responsible_agents=['C'], check_kind='numeric', numeric_check=dict(
            text=text, item='현금및현금성자산 증감액', base_item='현금및현금성자산',
            operation='difference', year=2025, scope='consolidated', unit=unit,
            value_text=value, evidence_ids=['S1']))


def test_e_wrong_objection_cannot_override_correct_code_calculation():
    run = make_run(required_verification_items=['현금및현금성자산 증감액'])
    issue = numeric_issue(run)
    result = adjudicate(run, {'issues': [issue.model_dump()]}, {run.request.targets[0].key: cash_store()})
    checked = Issue.model_validate(result['issues'][0])
    assert checked.code == 'llm_numeric_objection_rejected'
    assert result['numeric_adjudications'][0]['verdict']['label'] == 'match'
    assert normalize_issue(run, checked).severity == 'warning'


def test_e_real_numeric_error_is_confirmed_and_missing_proof_is_only_a_warning():
    run = make_run()
    issue = numeric_issue(run, '-11.49', '조원')
    result = adjudicate(run, {'issues': [issue.model_dump()]}, {run.request.targets[0].key: cash_store()})
    checked = Issue.model_validate(result['issues'][0])
    assert checked.severity == 'blocking' and checked.category == 'actual_error'
    result = adjudicate(run, {'issues': [issue.model_copy(update={'numeric_check': None}).model_dump()]}, {})
    assert result['issues'][0]['severity'] == 'warning'


def test_e_cannot_substitute_the_quote_unit_or_year():
    run = make_run()
    issue = numeric_issue(run)
    issue.numeric_check.unit = '천원'
    result = adjudicate(run, {'issues': [issue.model_dump()]}, {run.request.targets[0].key: cash_store()})
    assert result['issues'][0]['code'] == 'llm_numeric_review_required'


def test_custom_error_reaches_owner_and_all_other_agents_without_a_code_whitelist():
    run = make_run()
    key = run.request.targets[0].key
    run.findings[key] = [dict(subtopic_id='stability', status='draft', retryable=False,
        question_results=[dict(task_kind='numeric', status='draft', retryable=False)])]
    events = []
    issue = Issue(code='NEW_CUSTOM_ERROR', detail='원문 단위를 다시 확인', target_key=key,
                  subtopic_ids=['stability'], responsible_agents=['C'], severity='blocking')
    dispatch(run, 'collection', [issue], lambda kind, **data: events.append(data))
    assert len(events) == 5
    assert len(pending_for(run, 'C')) == 1 and not pending_for(run, 'D')
    assert selected_for_kind(run, {key: ['stability']}, 'numeric') == {key: ['stability']}
    assert selected_for_kind(run, {key: ['stability']}, 'document') == {}
    record_recheck(run, 'collection', [])
    assert run.correction_requests[0]['status'] == 'not_reported_again'
    assert not pending_for(run, 'C')


def test_guard_repair_reexecutes_c_for_custom_code_without_retryable_flag(tmp_path):
    from sai_research_office.backends import MockBackend
    from sai_research_office.service import OfficeService
    from sai_research_office.store import RunStore
    from fin_research.llm.agent_scope import CURRENT_AGENT

    class Backend(MockBackend):
        """숫자 업무는 완료됐지만 C 발언만 보완해야 하는 상황을 합성한다."""
        def __init__(self):
            super().__init__()
            self.c_rounds = []

        async def _collect_tools(self, run, selected):
            await super()._collect_tools(run, selected)
            if CURRENT_AGENT.get().agent_id == 'C':
                self.c_rounds.append(run.research_round)

        async def _verify_numbers(self, run, *, final):
            result = await super()._verify_numbers(run, final=final)
            if not final and run.research_round == 1:
                result.issues.append(Issue(code='NEW_CUSTOM_ERROR', detail='C 발언 보완',
                    category='actual_error', responsible_agents=['C']))
            return result

    backend = Backend()
    service = OfficeService(RunStore(tmp_path), lambda mode: backend)

    async def execute():
        run = await service.create(make_run().request)
        service.decide(run.run_id, 'plan', Decision(actor='사람', approve=True))
        run = await service.advance(run.run_id)
        assert run.status == 'awaiting_final_approval', run.error
        assert backend.c_rounds == [1, 2]
        assert any(t['status'] == 'not_reported_again' for t in run.correction_requests)
    asyncio.run(execute())


def test_explicit_document_owner_does_not_rerun_completed_numeric_work():
    """이전 오류 코드의 호환 경로도 명시된 담당자 배정을 존중한다."""
    run = make_run()
    key = run.request.targets[0].key
    run.findings[key] = [dict(subtopic_id='stability', status='draft', retryable=False,
        question_results=[dict(task_kind='numeric', status='draft', retryable=False)])]
    issue = Issue(code='verdict_mismatch', detail='D 설명 수정', target_key=key,
        subtopic_ids=['stability'], location='문서 설명', responsible_agents=['D'])
    run.verification = Verification(issues=[issue])
    assert selected_for_kind(run, {key: ['stability']}, 'numeric') == {}
    assert selected_for_kind(run, {key: ['stability']}, 'document') == {key: ['stability']}
