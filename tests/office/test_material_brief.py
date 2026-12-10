"""AI 발언 입력은 중복·내부 기록을 빼고, 원래 실행 상태는 바꾸지 않는다 (모델 호출 없음)."""
from copy import deepcopy

from sai_research_office.departments import brief_finding, brief_verification, material
from sai_research_office.models import Issue, OfficeRequest, OfficeRun, Verification

KEY = '99999999_2025_consolidated_20260101000000'


def run_with_results():
    request = OfficeRequest(request='합성 기업 재무 조사', targets=[dict(company='평가용가상기업', corp_code='99999999',
                            fiscal_year=2025, rcept_no='20260101000000')])
    run = OfficeRun(request=request)
    source = {'evidence_id': 'S1', 'source_file': 'a.xml', 'chunk_id': 'c1'}
    run.findings = {KEY: [{
        'subtopic_id': 'profitability', 'status': 'draft', 'summary': '영업이익 감소', 'evidence_ids': ['S1'],
        'limitations': ['원인 일부 미확인'], 'sources': [source], 'search_memory': {'q': ['검색어']},
        'question_results': [{'question': '영업이익 변동 원인은?', 'summary': '비용 증가', 'evidence_ids': ['S1'],
                              'numbers': [{'metric': '영업이익', 'value': 10, 'unit': '억원'}],
                              'sources': [source], 'attempts': [{'query': '영업이익'}],
                              'component_status': {'cause': 'ok'}, 'retry_question': '다시 찾기'}]}]}
    run.evidences = {KEY: [{**source, 'text': '영업이익은 비용 증가로 감소했다.'}]}
    run.verification = Verification(issues=[Issue(code='verdict_mismatch', severity='blocking', detail='불일치')],
        details={KEY: {'summary': {'match': 2, 'mismatch': 1}, 'coverage': {'selected': 3},
                       'fact_ledger': [{'label': '매출액'}], 'errors': [], 'warnings': ['일부 범위'],
                       'claims': [{'id': f'C{i}', 'item': item, 'text': f'{item} 문장'}
                                  for i, item in enumerate(['매출액', '영업이익', '부채비율'], 1)],
                       'verdicts': [{'claim_id': 'C1', 'label': 'match', 'explanation': '일치'},
                                    {'claim_id': 'C2', 'label': 'mismatch', 'reason_code': 'numeric_mismatch',
                                     'explanation': 'DB 값과 다름'},
                                    {'claim_id': 'C3', 'label': 'match', 'explanation': '일치'}]},
                 'guard_llm': {'speech': '검토', 'issues': []}})
    return run


def test_finding_drops_duplicates_and_internal_records_only():
    finding = run_with_results().findings[KEY][0]
    brief = brief_finding(finding)
    assert {'sources', 'search_memory'} & set(brief) == set()
    question = brief['question_results'][0]
    assert {'sources', 'attempts', 'component_status', 'retry_question'} & set(question) == set()
    # 판단에 쓰는 내용은 남는다
    assert brief['summary'] == '영업이익 감소' and brief['evidence_ids'] == ['S1'] and brief['limitations']
    assert question['summary'] == '비용 증가' and question['numbers'][0]['metric'] == '영업이익'


def test_verification_keeps_issues_and_unmatched_verdicts():
    brief = brief_verification(run_with_results().verification)
    assert brief['issues'][0]['code'] == 'verdict_mismatch'
    detail = brief['details'][KEY]
    assert detail['matched_count'] == 2
    assert [(v['item'], v['label']) for v in detail['not_matched']] == [('영업이익', 'mismatch')]
    assert detail['warnings'] == ['일부 범위']
    # 일치한 주장 원문·중복 사실 장부·Guard 검토 원문은 입력에서 빠진다
    assert {'claims', 'verdicts', 'fact_ledger'} & set(detail) == set()
    assert 'guard_llm' not in brief['details']
    assert brief_verification(None) is None


def test_material_is_brief_but_run_state_is_unchanged():
    run = run_with_results()
    before = (deepcopy(run.findings), run.verification.model_dump(mode='json'))
    data = material(run)
    assert 'sources' not in data['findings'][KEY][0]
    assert [c['id'] for c in data['source_cards']] == [f'{KEY}.S1']
    assert 'claims' not in data['verification']['details'][KEY]
    assert (run.findings, run.verification.model_dump(mode='json')) == before
