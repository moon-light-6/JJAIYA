"""숫자마다 근거 줄을 확인하며 쓰는 방식 (모델 호출 없음)."""
import asyncio
import json

from langchain_core.messages import AIMessage

from fin_research.research.cited_writing import (CitedSentence, Line, numbered_lines, problems_in, render, source_lines,
                                                tidy_figures, unit_of, with_borrowed_sources, write_cited)
from sai_research_office.report_checks import cited_detail, cited_issues

TABLE = {'evidence_id': 'S1', 'text': (
    '[이마트 | 연결 | 요약표 | 단위: 백만원]\n매출액 | 28,970,388 | 29,020,897\n영업이익 | 322,541 | 47,098')}
PARAGRAPH = {'evidence_id': 'S2', 'text': '가' * 400 + ' 신세계건설은 1,602억의 영업손실을 기록했습니다. ' + '나' * 400}
LINES = {'L1': Line('S1', '매출액 | 28,970,388 | 29,020,897', '백만원'),
         'L2': Line('S2', '신세계건설은 1,602억의 영업손실을 기록했습니다.')}
YEARS = {'2025', '2024'}


def sentence(text, *lines):
    return CitedSentence(text=text, lines=list(lines))


def test_lines_holding_the_memo_numbers_are_collected_with_their_unit():
    lines = list(source_lines('매출 28,970,388, 영업손실 1,602억', [TABLE, PARAGRAPH]).values())
    assert [line.source_id for line in lines] == ['S1', 'S2']
    assert lines[0].unit == '백만원'
    assert '1,602억' in lines[1].text and len(lines[1].text) < 300


def test_a_subsidiary_figure_needs_no_name_rules():
    assert problems_in(sentence('신세계건설은 1,602억원의 영업손실을 냈습니다.', 'L2'), LINES, {}, YEARS) == []


def test_a_number_outside_the_chosen_line_is_rejected_with_a_hint():
    problems = problems_in(sentence('2025년 매출액은 28,970,388백만원입니다.', 'L2'), LINES, {}, YEARS)
    assert problems == ['28970388은(는) 고른 근거 줄에 없습니다 (L1에 있음)']


def test_a_wrong_unit_is_rejected():
    assert problems_in(sentence('매출액은 28,970,388원입니다.', 'L1'), LINES, {}, YEARS) == [
        '28,970,388의 단위는 원이 아니라 백만원입니다']
    assert problems_in(sentence('매출액은 28,970,388백만원입니다.', 'L1'), LINES, {}, YEARS) == []


def test_an_unknown_fact_number_is_rejected():
    assert problems_in(sentence('부채비율은 [[FACT:F9]]입니다.'), {}, {}, YEARS) == ['없는 사실 번호 F9']


class Model:
    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    async def ainvoke(self, messages):
        self.requests.append(messages)
        key = 'sentences' if len(self.requests) == 1 else 'fixes'
        return AIMessage(json.dumps({key: self.answers.pop(0)}, ensure_ascii=False))


GOOD = {'text': '매출액은 28,970,388백만원입니다.', 'lines': ['L1']}
BAD = {'text': '영업손실은 9,999억원입니다.', 'lines': ['L2']}
FIXED = {'text': '신세계건설의 영업손실은 1,602억원입니다.', 'lines': ['L2']}


def test_only_the_failed_sentence_is_rewritten():
    model = Model([GOOD, BAD], [{**FIXED, 'number': 2}])
    result = asyncio.run(write_cited(model, 'SYSTEM', '수익성', '조사', LINES, [], YEARS))
    assert result.text == '매출액은 28,970,388백만원입니다 [S1]. 신세계건설의 영업손실은 1,602억원입니다 [S2].'
    assert result.warning is None
    feedback = model.requests[1][-2].content
    assert '2번' in feedback and '9999은(는) 고른 근거 줄에 없습니다' in feedback
    assert '1번' not in feedback


def test_a_sentence_that_passed_cannot_be_changed_by_the_rewrite():
    changed = {'number': 1, 'text': '매출 이야기는 지웠습니다.', 'lines': []}
    model = Model([GOOD, BAD], [changed, {**FIXED, 'number': 2}])
    result = asyncio.run(write_cited(model, 'SYSTEM', '수익성', '조사', LINES, [], YEARS))
    assert result.text.startswith('매출액은 28,970,388백만원입니다 [S1].')
    assert '지웠습니다' not in result.text


def test_a_sentence_that_stays_wrong_is_left_out_of_the_report():
    model = Model([GOOD, BAD], [{**BAD, 'number': 2}])
    result = asyncio.run(write_cited(model, 'SYSTEM', '수익성', '조사', LINES, [], YEARS))
    assert result.text == '매출액은 28,970,388백만원입니다 [S1].'
    assert [r['passed'] for r in result.records] == [True, False]
    detail = cited_detail(result.records)
    assert detail['summary'] == {'match': 1, 'mismatch': 0, 'unverifiable': 0, 'not_found': 0, 'total': 1}
    issues = cited_issues(detail, [], [], 'T')
    assert [(i.code, i.severity) for i in issues] == [('sentences_removed', 'warning')]


def test_a_report_with_no_confirmed_sentence_is_blocked():
    issues = cited_issues(cited_detail([]), [], [], 'T')
    assert [(i.code, i.severity) for i in issues] == [('no_numeric_verdict', 'blocking')]


def test_note_numbers_and_restated_verified_values_are_not_rejected():
    facts = {'F1': {'id': 'F1', 'value': '144.6098', 'unit': '%', 'verification': 'verified', 'source_ids': ['S3']}}
    text = '주석 41에 따르면 제15기 부채비율은 144.61%입니다.'
    assert problems_in(sentence(text), {}, facts, YEARS) == []


def test_dates_are_not_checked_as_figures():
    text = '2025년 12월 31일(2025.12.31) 기준이며 12개월 이내 상환분은 99개월이 아닙니다.'
    assert problems_in(sentence(text), {}, {}, YEARS) == [
        '12은(는) 고른 근거 줄에 없습니다', '99은(는) 고른 근거 줄에 없습니다']


def test_evidence_marks_on_a_conclusion_sentence_are_dropped_not_the_sentence():
    marked = {'text': '상환 부담이 큰 편입니다 [[FACT:F1]][[FACT:F2]].', 'lines': ['S1']}
    model = Model([marked])
    result = asyncio.run(write_cited(model, 'SYSTEM', '결론', '본문', {}, [], YEARS, no_numbers=True))
    assert result.text == '상환 부담이 큰 편입니다.'
    assert len(model.requests) == 1


def test_figures_are_written_readably_without_changing_them():
    assert tidy_figures('전기 영업손실 -1263420000000원에서 흑자 전환했습니다') == '전기 영업손실 1,263,420,000,000원에서 흑자 전환했습니다'
    assert tidy_figures('매출은 전년 대비 -4.92% [S1] [S2] 감소했습니다') == '매출은 전년 대비 4.92% [S1] [S2] 감소했습니다'
    # 말에 방향이 없으면 부호는 값의 일부다.
    kept = '영업활동현금흐름은 -748,259,000,000원이고 당기순이익(손실)은 -100원입니다'
    assert tidy_figures(kept) == kept


def test_an_explanation_without_a_source_takes_the_one_from_the_research_sentence():
    memo = ('연결 매출액은 연결자회사의 북미 그룹사 프로젝트 준공 등에 따라 감소했습니다 [T.S28].\n'
            '감사의견은 적정의견입니다 [T.S30].')
    text = '회사는 매출액 감소 배경으로 연결자회사의 북미 그룹사 프로젝트 준공 등을 들었습니다.'
    assert with_borrowed_sources(text, memo) == '회사는 매출액 감소 배경으로 연결자회사의 북미 그룹사 프로젝트 준공 등을 들었습니다 [T.S28].'


def test_no_source_is_borrowed_for_unrelated_or_unconfirmed_sentences():
    memo = '연결 매출액은 연결자회사의 북미 그룹사 프로젝트 준공 등에 따라 감소했습니다 [T.S28].'
    for text in ('차입금 만기가 한 해에 몰려 있어 부담이 큽니다.',
                 '북미 그룹사 프로젝트 준공에 따른 매출 감소액은 확인하지 못했습니다.'):
        assert with_borrowed_sources(text, memo) == text


TWO_TABLES = {'evidence_id': 'S9', 'text': (
    '33. 배당금\n(단위: 주, 백만원)\n합 계 | 353,551\n(2) 배당수익률\n(단위: 원)\n당 기 | 현금배당 | 1,660')}


def test_each_table_in_one_source_keeps_its_own_unit():
    lines = {line.text: line.unit for line in numbered_lines([TWO_TABLES])[0].values()}
    assert (lines['합 계 | 353,551'], lines['당 기 | 현금배당 | 1,660']) == ('백만원', '원')
    found = {line.text: line.unit for line in source_lines('353,551 1,660', [TWO_TABLES]).values()}
    assert found == {'합 계 | 353,551': '백만원', '당 기 | 현금배당 | 1,660': '원'}
    assert unit_of(TWO_TABLES['text'], '합 계 | 353,551') == '백만원'


def test_a_unit_the_code_does_not_convert_is_left_open():
    trillion = {'evidence_id': 'S9', 'text': '(단위: 조 원)\nCapEx | 2.13'}
    assert [line.unit for line in numbered_lines([trillion])[0].values()] == [None, None]


def test_a_foreign_currency_amount_cannot_be_written_as_won():
    table = {'evidence_id': 'S9', 'text': '(단위: USD)\n하나은행 | 한도액 | 4,000,000'}
    lines = numbered_lines([table])[0]
    assert problems_in(sentence('한도액은 4,000,000천원입니다.', 'L2'), lines, {}, set()) == [
        '4,000,000의 단위는 천원이 아니라 USD입니다']
    assert problems_in(sentence('한도액은 USD 4,000,000입니다.', 'L2'), lines, {}, set()) == []


def test_a_comma_where_a_sentence_ended_becomes_a_period():
    said = CitedSentence(text='영업이익은 흑자입니다, 회사는 공연 확대를 원인으로 들었습니다.', lines=[])
    assert render(said, {}, {}) == '영업이익은 흑자입니다. 회사는 공연 확대를 원인으로 들었습니다.'


def test_an_amount_that_applies_only_if_something_happens_needs_the_condition():
    note = {'evidence_id': 'S9', 'text': '약정에는 시공사의 신용등급이 하락하는 경우 등이 발생시 6,470,439백만원의 기한이익상실 사유가 있습니다.'}
    lines = numbered_lines([note])[0]
    bare = sentence('기한이익상실 사유 해당 금액은 6,470,439백만원입니다.', 'L1')
    assert problems_in(bare, lines, {}, set()) == [
        '6,470,439백만원은 원문에서 어떤 일이 생길 때의 금액입니다. 그 조건을 같은 문장에 쓰세요']
    told = sentence('신용등급이 하락하는 경우 6,470,439백만원이 기한이익상실 대상이 됩니다.', 'L1')
    assert problems_in(told, lines, {}, set()) == []


def test_a_sentence_about_how_the_report_is_written_is_not_accepted():
    memo = sentence('이는 연결 서술 미확보 사항으로 남깁니다.')
    assert problems_in(memo, {}, {}, set()) == ['글을 어떻게 쓰는지에 대한 말은 빼고 사실만 쓰세요']


def test_a_condition_in_a_footnote_does_not_apply_to_the_table_above_it():
    row = {'evidence_id': 'S5', 'text': '영업이익 1,073,215백만원 ※ 승인 안건에 수정이 발생한 경우 정정보고서로 반영합니다.'}
    lines = numbered_lines([row])[0]
    assert problems_in(sentence('영업이익은 1,073,215백만원입니다.', 'L1'), lines, {}, set()) == []


def test_sources_do_not_land_on_a_sentence_saying_something_was_not_found():
    lines = {'L1': Line('S129', '감사의견은 적정의견입니다.')}
    said = CitedSentence(text='감사의견은 적정입니다. 소송가액은 확인하지 못했습니다.', lines=['L1'])
    assert render(said, lines, {}) == '감사의견은 적정입니다 [S129]. 소송가액은 확인하지 못했습니다.'
    only = CitedSentence(text='소송이 있으나 소송가액은 확인하지 못했습니다.', lines=['L1'])
    assert render(only, lines, {}) == '소송이 있으나 소송가액은 확인하지 못했습니다 [S129].'
