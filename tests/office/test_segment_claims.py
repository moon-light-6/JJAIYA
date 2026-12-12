"""사업부문 수치는 회사 전체 DB 값 대신 근거 원문과 대조한다 (모델 호출 없음)."""
import pytest

from sai_research_office.segment_claims import check_segment_claims, names_segment

SOURCE = [{'evidence_id': 'S58', 'text': '건설업 부문 매출은 전년대비 11.8% 증가한 1조 1,304억을 달성하였고 1,602억의 영업손실'}]


def detail_for(text, item='매출액'):
    return {'claims': [{'id': 'C1', 'item': item, 'text': text}],
            'verdicts': [{'claim_id': 'C1', 'label': 'mismatch', 'explanation': 'DB 28.97조원과 다름'}],
            'summary': {'match': 0, 'mismatch': 1, 'unverifiable': 0, 'not_found': 0, 'total': 1}}


def test_segment_figure_found_in_source_does_not_block():
    detail = detail_for('- 건설업 부문: 매출액은 전년 대비 11.8% 증가한 1조 1,304억원입니다 [S58].')
    check_segment_claims(detail, SOURCE, [])
    assert detail['verdicts'][0]['label'] == 'unverifiable'
    assert detail['verdicts'][0]['reason_code'] == 'unclear_basis'
    assert (detail['summary']['mismatch'], detail['summary']['unverifiable']) == (0, 1)


def test_segment_figure_missing_from_source_still_blocks():
    detail = detail_for('- 건설업 부문: 매출액은 전년 대비 11.8% 증가한 7조 9,130억원입니다 [S58].')
    check_segment_claims(detail, SOURCE, [])
    assert detail['verdicts'][0]['label'] == 'mismatch'
    assert '7조 9,130억원' in detail['verdicts'][0]['explanation']


def test_company_wide_figure_is_not_relaxed():
    detail = detail_for('연결 매출액은 1조 1,304억원입니다 [S58].')
    check_segment_claims(detail, SOURCE, [])
    assert detail['verdicts'][0]['label'] == 'mismatch'


@pytest.mark.parametrize('text,expected', [
    ('- 유통업 부문: 매출액은 21조 1,589억원', True),
    ('호텔레저업 부문 매출액이 7,835억원', True),
    ('부동산업 부문은 매출 124억원 증가', True),
    ('해외사업 부문의 영업이익은 574억원', True),
    ('주석 4 영업부문 매출액은 100억원', False),
    ('연결 매출액은 100억원', False),
])
def test_segment_wording(text, expected):
    assert names_segment({'text': text}) is expected


def test_segment_named_in_the_filing_is_recognised_without_the_word_segment():
    detail = detail_for('건설업 매출은 11.8% 증가한 1조 1,304억이나 영업손실 1,602억[S58].')
    check_segment_claims(detail, SOURCE, [])
    assert detail['verdicts'][0]['label'] == 'unverifiable'


def test_ordinary_words_before_segment_are_not_segment_names():
    from sai_research_office.segment_claims import segment_names
    text = '당사의 부문은 6개 부문입니다. 각 사업부문 및 보고부문, 건설업 부문과 해외사업부문'
    assert segment_names([{'text': text}]) == {'건설업', '해외사업'}


def test_receivables_name_used_by_the_filing_supports_the_requested_account():
    from sai_research_office.fact_ledger import source_supports_metric
    evidence = {'source_file': 'fin.dart_financial_accounts', 'text': '2025년 매출채권 및 기타수취채권: 1476072239368원'}
    assert source_supports_metric(evidence, 'account:매출채권및기타채권', 2025)
    assert not source_supports_metric(evidence, 'account:재고자산', 2025)


def test_standard_account_id_supports_an_unaliased_filing_name():
    from sai_research_office.fact_ledger import source_supports_metric
    evidence = {'source_file': 'fin.dart_financial_accounts', 'text': '2025년 매출채권: 14139752947원',
                'account_id': 'ifrs-full_TradeAndOtherCurrentReceivables'}
    assert source_supports_metric(evidence, 'account:매출채권및기타채권', 2025)
    assert not source_supports_metric({**evidence, 'account_id': 'ifrs-full_Inventories'},
                                      'account:매출채권및기타채권', 2025)


SUBSIDIARY_SOURCE = [{'evidence_id': 'S1', 'text': (
    '회사의 종속기업인 주식회사 지마켓을 현물출자 하였습니다. 연결 종속기업(신세계건설㈜, ㈜에스에스지닷컴)의 손실이 확대\n'
    '국내 | 주식회사 에스씨케이컴퍼니 | 67.5 | 비알콜성음료사업\n'
    '국내 등 | 주식회사 신세계프라퍼티와 그 종속기업(*6)(*10) | 100 | 부동산업\n'
    '회사의 종속기업인 주식회사 이마트의 지분\n'
    '신세계건설의 영업손실 1,602억원')}]


def test_subsidiary_names_are_read_from_the_filing_without_the_company_itself():
    from sai_research_office.segment_claims import subsidiary_names
    assert subsidiary_names(SUBSIDIARY_SOURCE, '이마트') == {
        '지마켓', '신세계건설', '에스에스지닷컴', '에스씨케이컴퍼니', '신세계프라퍼티'}


def test_subsidiary_figure_found_in_source_does_not_block():
    detail = detail_for('신세계건설의 영업손실은 1,602억원입니다 [S1].', '영업손실')
    check_segment_claims(detail, SUBSIDIARY_SOURCE, [], '이마트')
    assert detail['verdicts'][0]['label'] == 'unverifiable'


def test_subsidiary_figure_missing_from_source_still_blocks():
    detail = detail_for('신세계건설의 영업손실은 9,870억원입니다 [S1].', '영업손실')
    check_segment_claims(detail, SUBSIDIARY_SOURCE, [], '이마트')
    assert detail['verdicts'][0]['label'] == 'mismatch'


def test_the_company_own_figure_is_not_relaxed():
    detail = detail_for('이마트의 영업이익은 1,602억원입니다 [S1].', '영업이익')
    check_segment_claims(detail, SUBSIDIARY_SOURCE, [], '이마트')
    assert detail['verdicts'][0]['label'] == 'mismatch'


@pytest.mark.parametrize('text,expected', [
    ('건설업(매출 1조 1,304억원)', True),
    ('건설업이 11.8% 증가한 매출 1조원', True),
    ('건설업은 전년 대비 11.8% 증가한 매출', True),
    ('건설업이 부진했지만 연결 매출은 28조원', False),
])
def test_other_segment_wording(text, expected):
    assert names_segment({'text': text}, {'건설업'}) is expected
