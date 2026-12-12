"""사실 카드 경로의 문장 검사 (모의 데이터)."""
from decimal import Decimal
from types import SimpleNamespace

import pytest

from sai_research_office.fact_checks import bare_numbers, card_checks, check_texts
from sai_research_office.facts import FactBook
from sai_research_office.guard import python_owned

KEY = '00872984_2025_consolidated_20260318001024'


@pytest.mark.parametrize('text', [
    '2025년 12월 31일 기준 영업이익은 {F3}이다.[S3]',
    '2025.12.31 현재 제15기 주석 41에 따르면 {F1}입니다.',
    '28회 무보증사채는 만기 5년이며 3개월 CD금리(3M)에 연동됩니다.',
    '1분기부터 2027년까지 분할상환하며 (*3) K-IFRS 1116호를 적용했습니다.',
    '1. 수익성',
    '부채 감소는 [00872984_2025_consolidated_20260318001024.S128, S131]에 있다.',
    '영업이익은 {F7|abs} 감소했다.',
])
def test_allowed_numbers(text):
    assert bare_numbers(text) == []


@pytest.mark.parametrize('text, found', [
    ('매출은 28,970,388원이다.', ['28,970,388']),
    ('원화변동차입금 1,121,395, 원화고정 2,310,004', ['1,121,395', '2,310,004']),
    ('영업이익률은 1.1%이다.', ['1.1']),
    ('소송 12건이 계류 중이다.', ['12']),
    ('현금은 6,086억 원 줄었다.', ['6,086']),
    ('1,490,024-1,489,850=174를 계산했다.', ['1,490,024', '1,489,850', '174']),
])
def test_bare_numbers_found(text, found):
    assert bare_numbers(text) == found


def make_book():
    book = FactBook(KEY)
    book.add(label='매출액', period='current', kind='won', value=Decimal('100'), origin='db', evidence_ids=['S1'])   # F1
    book.add(label='영업이익 증감액', period='change', kind='won', value=Decimal('50'), origin='calc')              # F2
    book.add(label='부채총계 증감액', period='change', kind='won', value=Decimal('-30'), origin='calc')             # F3
    return book


def codes(text, **kwargs):
    return [i.code for i in check_texts([('profitability#1', 'profitability', text)], make_book(),
                                        artifact='findings', **kwargs)]


@pytest.mark.parametrize('text, expected', [
    ('매출은 {F1}이다.', []),
    ('영업이익은 {F2} 증가했다.', []),
    ('영업이익은 {F2}만큼 늘었다.', []),
    ('부채는 {F3|abs} 감소했다.', []),
    ('영업이익은 {F2} 감소했다.', ['direction_mismatch']),
    ('부채는 {F3|abs} 늘었다.', ['direction_mismatch']),
    ('부채는 {F3} 감소했다.', ['sign_wording']),
    ('매출은 {F9}이다.', ['unknown_fact']),
    ('매출은 {F1}, 영업이익은 3,225억 원이다.', ['bare_number']),
    ('매출액 {F1}은 감소했다.', []),          # 당기 카드는 방향을 보지 않는다
])
def test_check_texts(text, expected):
    assert codes(text) == expected


def test_unknown_evidence_only_when_known_given():
    assert codes('매출은 {F1}이다.[S1][S99]') == []
    assert codes('매출은 {F1}이다.[S1][S99]', known_evidence={'S1'}) == ['unknown_evidence']


def test_issue_shape_for_retry():
    [issue] = check_texts([('cashflow#4', 'cashflow', '현금은 6,086억 원 줄었다.')], make_book(), artifact='findings')
    assert (issue.severity, issue.retryable, issue.artifact, issue.location, issue.subtopic_ids) == (
        'blocking', True, 'findings', 'cashflow#4', ['cashflow'])
    assert issue.subject == '6,086' and '현금은' not in issue.detail


def test_new_codes_are_python_owned():
    for code in ('bare_number', 'unknown_fact', 'direction_mismatch', 'sign_wording', 'quote_not_in_source',
                 'unit_unknown', 'unit_mismatch', 'quote_evidence_missing', 'quote_undeclared'):
        assert python_owned(code)


def ledger(metric, label, value, ids):
    return {'metric': metric, 'label': label, 'value': value, 'unit': '원', 'source_ids': ids, 'verification': 'verified'}


def fake_run(**fields):
    base = dict(facts={}, statements={}, quote_issues={}, drafts={},
                evidences={KEY: [{'evidence_id': f'S{i}'} for i in range(1, 6)]})
    return SimpleNamespace(**{**base, **fields})


def test_card_checks_collection_keeps_numbers_and_adds_ledger():
    source = {'fact_id': 'F1', 'target_key': KEY, 'label': '원화변동차입금', 'period': 'current', 'kind': 'won',
              'value': '1121395000000', 'origin': 'source', 'evidence_ids': ['S4'], 'source_text': '1,121,395',
              'unit_basis': '표 머리글: 단위 백만원'}
    run = fake_run(facts={KEY: [source]},
                   statements={KEY: [{'location': 'stability#1', 'subtopic_id': 'stability', 'text': '차입금은 {F1}, 매출은 {F2}이다.[S4]'},
                                     {'location': 'stability#2', 'subtopic_id': 'stability', 'text': '부채는 1,039억 원 줄었다.'}]},
                   quote_issues={KEY: [{'code': 'unit_mismatch', 'detail': 'q2', 'severity': 'blocking'}]})
    detail, issues = card_checks(run, KEY, [ledger('revenue', '매출액', '100', ['S1'])], final=False)
    assert [f['fact_id'] for f in run.facts[KEY]] == ['F1', 'F2'] and run.facts[KEY][1]['origin'] == 'db'
    assert [i.code for i in issues] == ['unit_mismatch', 'bare_number']
    assert detail['checked'] == 2 and detail['facts'] == 2
    # 다시 검사해도 번호는 그대로다
    card_checks(run, KEY, [ledger('revenue', '매출액', '100', ['S1'])], final=False)
    assert [f['fact_id'] for f in run.facts[KEY]] == ['F1', 'F2']


def test_card_checks_report_uses_draft_paragraphs():
    run = fake_run(drafts={KEY: '### 수익성\n\n매출은 {F1}이다.[S1]\n\n영업이익은 3,225억 원이다.[S7]'})
    _, issues = card_checks(run, KEY, [ledger('revenue', '매출액', '100', ['S1'])], final=True)
    assert [(i.code, i.location, i.artifact) for i in issues] == [
        ('bare_number', '수익성#2', 'draft'), ('unknown_evidence', '수익성#2', 'draft')]



def test_allowed_ordinal_markers():
    from sai_research_office.fact_checks import bare_numbers
    assert bare_numbers('제1종 수익권과 제2차 사업, 제15기') == []


@pytest.mark.parametrize('text, found', [
    ('신용등급 B0를 받았다', []), ('기업어음 A2+ 등급', []), ('Baa1 등급', []), ('A1 1,000억', ['1,000']),
    ('USD 312', ['312']), ('ROE10%', ['10']), ('B5억원', ['5']),
])
def test_digits_glued_to_latin_letters_are_codes(text, found):
    """신용등급·코드 표기의 숫자는 데이터가 아니다. 단위가 붙거나 띄어 쓴 숫자는 계속 잡는다 (실행 b88eec8c)."""
    assert bare_numbers(text) == found
