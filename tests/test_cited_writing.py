"""숫자마다 근거 줄을 확인하며 쓰는 방식 (모델 호출 없음)."""
import asyncio
import json

from langchain_core.messages import AIMessage

from fin_research.research.cited_writing import CitedSentence, Line, problems_in, source_lines, write_cited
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
