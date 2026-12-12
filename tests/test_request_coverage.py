"""요청 항목의 조사 내용이 보고서에서 빠지면 채워 넣는다 (모델 호출 없음)."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessage

from fin_research.research.nodes import writer
from fin_research.research.nodes.outline import build_outline
from fin_research.research.request_coverage import (add_prior_year, drop_denials, home_topics, missing_requests,
                                                    missing_statements, summary_additions)
from fin_research.research.state import Brief, Finding, QuestionFinding, RequestedItem, SubTopic

DIVIDEND = RequestedItem(name='배당')
CAPEX = RequestedItem(name='설비투자', aliases=['CapEx'])


def note(text, passed=True):
    return ('cashflow', {'text': text, 'passed': passed, 'quotes': []})


PAID = note('배당금의 지급은 628,359백만원입니다 [S4].')


def names(found):
    return [item.name for item, _ in found]


def test_a_figure_found_by_research_but_not_written_is_missing():
    notes = [PAID, note('경영진 분석의 CapEx는 제42기 2.13조원으로 기재되어 있습니다 [S5].')]
    report = '유형자산의 취득은 2,206,567,000,000원입니다 [S6].'
    assert names(missing_requests([DIVIDEND, CAPEX], notes, report)) == ['배당', '설비투자']


def test_the_same_amount_in_another_unit_counts_as_written():
    assert missing_requests([DIVIDEND], [PAID], '배당금 지급액은 628,359,000,000원입니다.') == []
    assert missing_requests([DIVIDEND], [PAID], '배당금으로 6,284억원을 지급했습니다.') == []


def test_naming_the_item_without_its_amount_is_not_enough():
    report = ('금전 이익배당액의 10% 이상을 적립합니다.\n'
              '미처분이익잉여금은 7,919,510백만원입니다. 배당금 지급액은 확인하지 못했습니다.')
    assert names(missing_requests([DIVIDEND], [PAID], report)) == ['배당']


def test_dividend_income_is_not_taken_for_dividends_paid():
    assert missing_requests([DIVIDEND], [note('이자수익 10백만원, 배당금수익 57,060백만원입니다.')], '') == []


def test_unchecked_or_unconfirmed_research_sentences_are_not_used():
    notes = [note('배당금은 999백만원입니다.', passed=False), note('배당금 100원의 지급 여부는 확인하지 못했습니다.')]
    assert missing_requests([DIVIDEND], notes, '') == []


def test_only_the_denial_about_the_restored_item_is_removed():
    text = '부분 확인된 결과입니다.\n\n배당금 지급액은 확인하지 못했습니다. 소송가액은 확인하지 못했습니다.'
    assert drop_denials(text, [DIVIDEND]) == '부분 확인된 결과입니다.\n\n 소송가액은 확인하지 못했습니다.'


# ─────────────────────────── 작성 노드 ───────────────────────────

BRIEF = Brief(company='SK텔레콤', years=[2025], objective='목적', requested_items=[DIVIDEND],
              subtopics=[SubTopic(id='cashflow', title='현금흐름', questions=['q1', 'q2'])])
FINDING = Finding(
    subtopic_id='cashflow', status='draft', summary=PAID[1]['text'], evidence_ids=['S4'],
    question_results=[QuestionFinding(question='q1', status='draft', summary=PAID[1]['text'],
                                      sentence_checks=[PAID[1]])])
CHUNKS = [{'evidence_id': 'S4', 'text': '(단위: 백만원)\n배당금의 지급 | 628,359 | 804,317'}]
DENIAL = {'text': '배당금 지급액은 확인하지 못했습니다.', 'lines': []}
ADDED = {'text': '배당금으로 628,359백만원을 지급했습니다.', 'lines': ['L1']}


def write(body, supplement):
    supplements = []

    class Writer:
        async def ainvoke(self, messages):
            request = messages[1].content
            if '[빠진 조사 내용]' in request:
                supplements.append(request)
                answer = supplement
            elif request.startswith('섹션: 현금흐름'):
                answer = body
            else:
                answer = [{'text': '현금흐름을 확인했습니다.', 'lines': []}]
            return AIMessage(json.dumps({'sentences': answer}, ensure_ascii=False))

    state = {'brief': BRIEF, 'findings': [FINDING], 'reader_report': True, 'source_chunks': CHUNKS,
             'outline': build_outline({'brief': BRIEF, 'findings': [FINDING]})}
    with patch.object(writer, 'get_llm_for_role', return_value=Writer()), \
            patch.object(writer, 'load_prompt', return_value='SYSTEM'):
        update = asyncio.run(writer.writer_node(state, {})).update
    section = update['report'].split('## 현금흐름\n\n')[1].split('\n\n## ')[0]
    return section, supplements, update['sentence_checks']


def test_the_writer_is_asked_to_add_what_it_left_out():
    section, supplements, _ = write([DENIAL], [ADDED])
    assert section == '배당금으로 628,359백만원을 지급했습니다 [S4].'
    assert len(supplements) == 1


def test_the_research_sentence_is_copied_when_the_writer_still_leaves_it_out():
    section, _, checks = write([DENIAL], [])
    assert section.strip() == PAID[1]['text']
    assert any(c['text'] == PAID[1]['text'] and c['section'] == '현금흐름' for c in checks)


def test_nothing_is_added_when_the_report_already_says_it():
    section, supplements, _ = write([ADDED | {'lines': ['L1']}], [])
    assert supplements == []
    assert section.count('628,359') == 1


# ─────────────────────────── 원문에만 있는 금액 ───────────────────────────

CAPEX_TEXT = ('(1) CapEx (단위: 조 원) 구분 제42기 CapEx 2.13 - 당사는 성장사업 투자를 위하여 '
              '전년 대비 소폭 감소한 2.13조원의 CapEx를 집행하였습니다.')
SOURCES = [{'evidence_id': 'S93', 'text': CAPEX_TEXT}]
TOPICS = {'profitability': '수익성 영업이익', 'cashflow': '현금흐름 설비투자 규모는?'}


def test_an_amount_the_filing_states_but_research_never_copied_is_found():
    # 상환액 2,121,501백만원은 2.13조원과 비슷해도 같은 금액이 아니다
    report = '유형자산의 취득은 2,206,567백만원이고 사채의 상환은 2,121,501백만원입니다.'
    [(item, [(topic, found)])] = missing_statements([CAPEX], SOURCES, TOPICS, report)
    assert (item.name, topic) == ('설비투자', 'cashflow')
    assert found['text'] == ('공시 원문에는 "당사는 성장사업 투자를 위하여 전년 대비 소폭 감소한 2.13조원의 CapEx를 '
                             '집행하였습니다"라고 적혀 있습니다 [S93].')


def test_it_is_not_added_when_the_report_already_has_the_amount():
    assert missing_statements([CAPEX], SOURCES, TOPICS, '회사는 2.13조원을 투자했습니다.') == []
    assert missing_statements([CAPEX], SOURCES, TOPICS, 'CapEx는 2조원 수준입니다.') == []


def test_separate_statement_figures_and_merged_footnotes_are_not_copied():
    separate = [{'evidence_id': 'S1', 'text': '별도 기준 CapEx는 1.5조원입니다.'}]
    merged = [{'evidence_id': 'S2', 'text': 'CapEx는 1.5조원 ' + '가' * 250 + '입니다.'}]
    assert missing_statements([CAPEX], separate + merged, TOPICS, '') == []


def test_a_requested_item_absent_from_the_summary_is_brought_from_the_body():
    items = [RequestedItem(name='미청구공사', aliases=['계약자산']), RequestedItem(name='매출채권', aliases=[]),
             RequestedItem(name='영업이익', aliases=[])]
    body = ('미청구공사 대손충당금은 37,760백만원입니다 [S1]. 미청구공사 잔액은 3,975,124백만원입니다 [S2]. '
            '매출채권은 3,221백만원입니다 [S3]. 매출채권 합계(연령분석 기준)는 6,882,042백만원입니다 [S4].')
    assert summary_additions(items, '영업이익은 흑자로 바뀌었습니다.', [body]) == [
        '미청구공사 잔액은 3,975,124백만원입니다 [S2].', '매출채권 합계(연령분석 기준)는 6,882,042백만원입니다 [S4].']
    assert summary_additions(items[:1], '계약자산은 줄었습니다.', [body]) == []
    other = [RequestedItem(name='우발부채', aliases=[])]
    assert summary_additions(other, '', ['받은 보증은 우발부채가 아니며 합계는 25,476,609백만원입니다 [S5].']) == []
    again = '같은 구성내역에서 매출채권 소계는 6,842,276백만원입니다 [S6].'
    assert summary_additions(items[1:2], '', [again]) == ['매출채권 소계는 6,842,276백만원입니다 [S6].']


def test_each_requested_item_belongs_to_the_topic_that_asked_about_it():
    topics = [SimpleNamespace(id='profit', questions=['계약자산 손상이 영업이익에 준 영향은?']),
              SimpleNamespace(id='stability', questions=['미청구공사와 매출채권 잔액은?'])]
    items = [RequestedItem(name='미청구공사', aliases=['계약자산']), RequestedItem(name='배당', aliases=[])]
    assert home_topics(items, topics) == {'미청구공사': 'stability'}


def test_last_years_value_is_put_next_to_this_years():
    now = '주석 33 배당금의 산정내역에서 2025년(당기) 현금배당 합계는 353,551백만원이며, 주당배당액은 1,660원입니다 [S157].'
    before = '주석 33 배당금의 산정내역에서 2024년(전기) 현금배당 합계는 753,613백만원입니다 [S157].'
    other = '전기 사용권자산의 취득은 523,494백만원입니다 [S157].'  # 같은 원문이어도 다른 항목
    elsewhere = '주석 33 배당금의 산정내역에서 2024년(전기) 현금배당 합계는 111,111백만원입니다 [S9].'  # 다른 원문
    written = '현금배당은 353,551백만원입니다 [S157]. 회사는 투자를 늘렸습니다.'
    added = add_prior_year(written, [now, other, elsewhere, before], 2025)
    assert added == f'현금배당은 353,551백만원입니다 [S157]. {before} 회사는 투자를 늘렸습니다.'
    assert add_prior_year(added, [now, before], 2025) == added  # 이미 있으면 또 넣지 않는다
    assert add_prior_year('배당 이야기는 없습니다.', [now, before], 2025) == '배당 이야기는 없습니다.'
