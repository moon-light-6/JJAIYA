"""사실 카드: C 장부 변환, D 인용의 원문 일치·단위 결정·번호 치환 (모의 데이터)."""
from decimal import Decimal
import json

import pytest

from sai_research_office.facts import (DocAnswer, FactBook, UnitProblem, chunk_loader, facts_from_ledger,
                                       locate_quote, quote_value, register_answer)

KEY = '00872984_2025_consolidated_20260318001024'

# 이마트 90589fd2·b38c5a74에서 문제가 된 원문 모양을 줄인 것
TABLE = ('(단위: 백만원)\n구분 | 당기말 | 전기말\n원화변동차입금 | 1,121,395 | 1,004,220\n'
         '원화고정차입금 | 2,310,004 | 2,551,870')
CASH = '현금및현금성자산의 순증가(감소) (608,654,034,785) 원'
MDNA = '연결 영업이익은 전년 대비 2,754억 원 증가하였으며 영업이익률은 1.1%입니다. 피고 소송 12건이 계류 중입니다.'


def ledger_entry(metric, label, value, ids):
    return {'metric': metric, 'label': label, 'value': value, 'unit': '원', 'source_ids': ids,
            'verification': 'verified'}


def test_ledger_becomes_db_and_calc_cards():
    book = FactBook(KEY)
    facts = facts_from_ledger([
        ledger_entry('operating_margin', '영업이익률', '1.1133', ['S3', 'S1']),
        ledger_entry('revenue', '매출액', '28970388263858', ['S1']),
        ledger_entry('operating_profit', '영업이익', '322541170250', ['S3']),
        ledger_entry('difference:revenue', '매출액 증감액', '-50508596990', ['S1', 'S2']),
        {**ledger_entry('net_income', '당기순이익', '1', ['S5']), 'verification': 'failed'},
    ], book)
    by_label = {f.label: f for f in facts}
    assert [f.fact_id for f in book.facts] == ['F1', 'F2', 'F3', 'F4']
    assert by_label['매출액'].origin == 'db' and by_label['매출액'].kind == 'won'
    margin = by_label['영업이익률']
    assert (margin.origin, margin.kind, margin.period) == ('calc', 'pct', 'current')
    assert margin.inputs == [by_label['영업이익'].fact_id, by_label['매출액'].fact_id]
    change = by_label['매출액 증감액']
    assert (change.kind, change.period, change.value) == ('won', 'change', Decimal('-50508596990'))
    assert '당기순이익' not in by_label


def test_same_fact_keeps_number():
    book = FactBook(KEY)
    first = book.add(label='매출액', period='current', kind='won', value=Decimal('100'), origin='db', evidence_ids=['S1'])
    again = book.add(label='매출액', period='current', kind='won', value=Decimal('100.0'), origin='db', evidence_ids=['S1'])
    assert first.fact_id == again.fact_id == 'F1' and len(book.facts) == 1


@pytest.mark.parametrize('quote, text, found', [
    ('1,121,395', TABLE, True),
    ('2,754억 원', MDNA, True),
    ('2,754억원', MDNA, True),          # 공백 차이만 무시
    ('2,755억 원', MDNA, False),         # 글자가 다르면 없음
    ('1,121', TABLE, False),             # 더 긴 숫자의 일부
    ('121,395', TABLE, False),
    ('억 원', MDNA, False),              # 숫자가 없는 인용
])
def test_locate_quote(quote, text, found):
    assert (locate_quote(quote, text) is not None) is found


BONDS = ('구 분 | 구 분 | 발행일 | 만기일 | 이자율(%) | 금액\n2025.12.31 | 2024.12.31\n'
         '주식회사 이마트 | 21-2회 무보증사채 | 2021.04.15 | 2026.04.15 | 1.88 | 230,000 | 230,000')


def value_of(quote, unit, text, earlier=()):
    return quote_value(quote, unit, text, locate_quote(quote, text), earlier)


@pytest.mark.parametrize('quote, unit, text, expected', [
    ('1,121,395', '백만원', TABLE, ('won', Decimal('1121395000000'), '표 머리글: 단위 백만원', '')),
    ('2,754억 원', '억 원', MDNA, ('won', Decimal('275400000000'), '인용 표기', '')),
    ('1.1%', '%', MDNA, ('pct', Decimal('1.1'), '인용 표기', '')),
    ('12건', '건', MDNA, ('count', Decimal('12'), '인용 표기', '건')),
    ('(608,654,034,785) 원', '원', CASH, ('won', Decimal('-608654034785'), '인용 표기', '')),
    ('1.88', '%', BONDS, ('pct', Decimal('1.88'), '표 머리 행: %', '')),
])
def test_quote_value(quote, unit, text, expected):
    assert value_of(quote, unit, text) == expected


@pytest.mark.parametrize('quote, unit, text, code', [
    ('1,121,395', '백만원', '원화변동차입금 1,121,395, 원화고정차입금 2,310,004', 'unit_unknown'),  # 머리글 없음
    ('1,121,395', '백만원', '1,121,395 이후 표 (단위: 백만원)', 'unit_unknown'),                  # 뒤의 머리글은 쓰지 않음
    ('1,121,395', '원', TABLE, 'unit_mismatch'),                                                  # 머리글은 백만원
    ('4.89', '%', '(단위: 백만원)\n차입처 | 이자율 | 금액\n국민은행 | 4.89 | 120,000', 'unit_unknown'),  # % 칸 없음
    ('1.88', '백만원', BONDS, 'unit_unknown'),                                                    # 소수는 금액이 아님
    ('2,754억 원', '%', MDNA, 'unit_mismatch'),
    ('12건', '명', MDNA, 'unit_mismatch'),
])
def test_quote_value_problems(quote, unit, text, code):
    with pytest.raises(UnitProblem) as problem:
        value_of(quote, unit, text)
    assert problem.value.code == code


def test_mismatch_names_the_header():
    with pytest.raises(UnitProblem) as problem:
        value_of('1,121,395', '원', TABLE)
    assert "'단위: 백만원'" in problem.value.detail


def test_header_from_earlier_chunk_nearest_first():
    chunk = '신세계푸드 | 813,544 | 455,626'
    earlier = ['종속기업명 | 자산 | 부채', '(단위: 백만원)\n(당기)', '(단위: 원)']
    assert value_of('813,544', '백만원', chunk, earlier)[1] == Decimal('813544000000')


def test_chunk_loader_reads_earlier_siblings(tmp_path):
    folder = tmp_path / '00872984' / '2025' / 'consolidated'
    folder.mkdir(parents=True)
    rows = [{'chunk_id': f'P1_{i:02d}', 'parent_id': 'P1', 'text': f't{i}'} for i in (2, 0, 1)]
    rows.append({'chunk_id': 'P2_00', 'parent_id': 'P2', 'text': 'other'})
    (folder / '20260318001024_xml_chunks_v2.json').write_text(json.dumps(rows), encoding='utf-8')
    earlier = chunk_loader(KEY, tmp_path)
    assert earlier('P1_02') == ['t1', 't0']
    assert earlier('P1_00') == [] and earlier('missing') == []
    assert chunk_loader('00000000_2025_consolidated_1', tmp_path)('P1_02') == []


def answer(**fields):
    return DocAnswer.model_validate({'status': 'answered', **fields})


def quote(key, label, period, evidence_id, source_text, unit):
    return {'key': key, 'label': label, 'period': period, 'evidence_id': evidence_id,
            'source_text': source_text, 'unit': unit}


def test_register_answer_turns_quotes_into_cards():
    book = FactBook(KEY)
    statements, issues = register_answer(answer(
        quotes=[quote('q1', '연결 영업이익 증가액', 'change', 'S4', '2,754억 원', '억 원'),
                quote('q2', '원화변동차입금', 'current', 'S84', '1,121,395', '백만원'),
                quote('q3', '종속기업 자산', 'current', 'S45', '813,544', '백만원')],
        statements=[{'text': '영업이익은 {q1|abs} 늘었고 원화변동차입금은 {q2}, 자산은 {q3}이다.',
                     'evidence_ids': ['S4', 'S84', 'S45']}],
    ), {'S4': {'text': MDNA}, 'S84': {'text': TABLE}, 'S45': {'text': '신세계푸드 | 813,544', 'chunk_id': 'P_01'}},
        book, 'profitability', earlier_chunks=lambda cid: ['(단위: 백만원)'] if cid == 'P_01' else [])
    assert issues == []
    assert statements[0].text == '영업이익은 {F1|abs} 늘었고 원화변동차입금은 {F2}, 자산은 {F3}이다.'
    debt = book.get('F2')
    assert (debt.origin, debt.value, debt.source_text, debt.evidence_ids) == (
        'source', Decimal('1121395000000'), '1,121,395', ['S84'])


def test_register_answer_reports_bad_quotes_without_cards():
    book = FactBook(KEY)
    statements, issues = register_answer(answer(
        quotes=[quote('q1', '현금 순감소액', 'change', 'S98', '6,086억 원', '억 원'),
                quote('q2', '차입금', 'current', 'S1', '1,121,395', '백만원'),
                quote('q3', '차입금', 'current', 'S99', '1,121,395', '백만원'),
                quote('q5', '차입금', 'current', 'S84', '1,121,395', '원')],
        statements=[{'text': '현금은 {q1} 줄었다. {q4}도 있다.', 'evidence_ids': ['S98']}],
    ), {'S98': {'text': CASH}, 'S1': {'text': '원화변동차입금 1,121,395, 원화고정'}, 'S84': {'text': TABLE}}, book)
    assert book.facts == []
    assert [i.code for i in issues] == ['quote_not_in_source', 'unit_unknown', 'quote_evidence_missing',
                                        'unit_mismatch', 'quote_undeclared']
    assert all(i.severity == 'blocking' and i.artifact == 'findings' and i.retryable for i in issues)
    assert statements[0].text == '현금은 {q1} 줄었다. {q4}도 있다.'
    # 재시도 지시는 문제가 된 인용과 이유만 담는다. 틀린 문장 전체를 다시 보여 주지 않는다.
    assert '현금은' not in issues[0].detail and issues[0].location == 'q1 · S98'
    assert issues[3].detail == "q5 '1,121,395': 원문 머리글은 '단위: 백만원'입니다."
