"""사실 카드 경로의 D 답변: 카드 답 검사·근거 번호 변환, 어댑터 칸 전달, Office 등록·지적 (모의 데이터)."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from fin_research.research.loop.findings import (CardAnswer, card_as_findings, card_prompt_input, check_card_answer,
                                                 remap_card)
from fin_research.tools.financial_models import FinancialContext
from sai_research_office.card_collect import human_feedback, question_notes, register_cards
from sai_research_office.models import Issue

KEY = '00872984_2025_consolidated_20260318001024'
TABLE = '(단위: 백만원)\n구분 | 당기말\n원화변동차입금 | 1,121,395'


def card(**fields):
    base = {'status': 'answered', 'missing': [],
            'quotes': [{'key': 'q1', 'label': '원화변동차입금', 'period': 'current', 'evidence_id': 'S1',
                        'source_text': '1,121,395', 'unit': '백만원'}],
            'statements': [{'text': '원화변동차입금은 {q1}이다.', 'evidence_ids': ['S1']}]}
    return CardAnswer.model_validate({**base, **fields})


def test_check_card_answer_rejects_unknown_ids_and_empty_answers():
    assert check_card_answer(card(), {'S1'}).status == 'answered'
    with pytest.raises(ValueError, match='S1'):
        check_card_answer(card(), {'S2'})
    with pytest.raises(ValueError):
        check_card_answer(card(statements=[]), {'S1'})
    with pytest.raises(ValueError):
        check_card_answer(card(statements=[{'text': 'x', 'evidence_ids': []}]), {'S1'})
    assert check_card_answer(card(status='not_found'), {'S1'}).quotes == []


def test_card_as_findings_keeps_legacy_shape():
    found = card_as_findings(card())
    assert found['status'] == 'draft' and found['evidence_ids'] == ['S1']
    assert found['answer'] == '원화변동차입금은 {q1}이다. [S1]' and found['card_answer']['quotes'][0]['key'] == 'q1'
    assert card_as_findings(card(status='not_found', quotes=[], statements=[]))['status'] == 'insufficient_evidence'


def test_remap_card_maps_ids_and_rejects_unknown():
    mapped = remap_card(card().model_dump(), {'S1': 'S84'})
    assert mapped['quotes'][0]['evidence_id'] == 'S84' and mapped['statements'][0]['evidence_ids'] == ['S84']
    with pytest.raises(ValueError):
        remap_card(card().model_dump(), {})
    assert remap_card(None, {}) is None


def test_prompt_input_keeps_channels_apart():
    text = card_prompt_input('차입금 구성은?', [{'evidence_id': 'S1'}], notes=["q1: 원문에 없습니다"],
                             human_feedback='차입금 만기를 더 보세요')
    assert text.startswith('질문\n차입금 구성은?\n\n[사람 총괄 의견]\n차입금 만기를 더 보세요\n\n[이전 답변의 검증 지적]\n- q1')
    assert '추가 검토' not in text


def test_adapter_passes_card_options_without_changing_question():
    from fin_research.research.multi_tool_adapter import make_tool_researcher
    from fin_research.research.state import Brief, Finding, QuestionFinding, SubTopic
    context = FinancialContext(company='이마트', corp_code='00872984', year=2025, scope='consolidated',
                               rcept_no='20260318001024')
    topic = SubTopic(id='stability', title='안정성', questions=['차입금 구성은?'], fixed_questions=True)
    brief = Brief(company='이마트', corp_code='00872984', years=[2025], scope='consolidated', objective='검수', subtopics=[topic])
    previous = Finding(subtopic_id='stability', status='draft', summary='x [S9]', context=context,
                       question_results=[QuestionFinding(question='차입금 구성은?', status='draft', retryable=False,
                                                         evidence_ids=['S9'], attempts=[{'round': 1}])])
    seen = []

    class Search:
        persist_directory = Path('unused')

        def session(self, *args, **kwargs):
            return lambda *args: []

    def loop(question, *args, **kwargs):
        seen.append((question, kwargs.get('answer_options')))
        found = card_as_findings(card())
        return dict(context=context.model_dump(), stop_reason='completed', numbers=[], calculations=[],
                    evidences=[dict(evidence_id='S1', source_file='20260318001024_n.xml', chunk_id='c1', text=TABLE, metadata={})],
                    component_status={'explanation': 'complete'}, findings=found, card_answer=found['card_answer'])
    node = make_tool_researcher(search_tools=Search(), loop_fn=loop, questions_per_subtopic=1)
    out = asyncio.run(node(dict(subtopic=topic, brief=brief, round=2, previous_finding=previous, task_kind='document',
                                answer_format='cards', question_notes={0: ["q1 '1,121': 원문에 없습니다"]},
                                human_feedback='만기를 더 보세요'),
                           {'configurable': {'research_rcept_no': '20260318001024'}}))
    question, options = seen[0]
    assert question == '차입금 구성은?'          # 질문에 지적·의견을 붙이지 않는다
    assert options == {'format': 'cards', 'notes': ["q1 '1,121': 원문에 없습니다"], 'human_feedback': '만기를 더 보세요'}
    assert out['findings'][0].question_results[0].card_answer['quotes'][0]['source_text'] == '1,121,395'


def fake_run(question_results, evidences):
    return SimpleNamespace(facts={}, statements={}, quote_issues={}, answer_gaps={},
                           evidences={KEY: evidences},
                           findings={KEY: [{'subtopic_id': 'stability', 'question_results': question_results}]})


def test_register_cards_builds_statements_issues_and_gaps():
    good = card(statements=[{'text': '원화변동차입금은 {q1}이다.', 'evidence_ids': ['S84']}],
                quotes=[{'key': 'q1', 'label': '원화변동차입금', 'period': 'current', 'evidence_id': 'S84',
                         'source_text': '1,121,395', 'unit': '백만원'}], status='partial', missing=['만기 구조']).model_dump()
    bad = card(quotes=[{'key': 'q1', 'label': '현금 감소', 'period': 'change', 'evidence_id': 'S84',
                        'source_text': '6,086억 원', 'unit': '억 원'}],
               statements=[{'text': '현금은 {q1|abs} 줄었다.', 'evidence_ids': ['S84']}]).model_dump()
    questions = [{'question': '숫자', 'task_kind': 'numeric', 'card_answer': None},
                 {'question': '차입금 구성은?', 'status': 'draft', 'card_answer': good},
                 {'question': '현금 변동은?', 'status': 'draft', 'card_answer': bad},
                 {'question': '아직 안 한 질문', 'status': 'insufficient_evidence', 'card_answer': None}]
    run = fake_run(questions, [{'evidence_id': 'S84', 'text': TABLE, 'chunk_id': 'c'}])
    register_cards(run, KEY)
    assert [f['fact_id'] for f in run.facts[KEY]] == ['F1']
    assert run.statements[KEY] == [
        {'location': 'stability.q2#1', 'subtopic_id': 'stability', 'text': '원화변동차입금은 {F1}이다.[S84]', 'evidence_ids': ['S84']},
        {'location': 'stability.q3#1', 'subtopic_id': 'stability', 'text': '현금은 {q1|abs} 줄었다.[S84]', 'evidence_ids': ['S84']}]
    assert [(i['code'], i['location']) for i in run.quote_issues[KEY]] == [('quote_not_in_source', 'stability.q3 q1 · S84')]
    assert [(g['question'], g['status']) for g in run.answer_gaps[KEY]] == [
        ('차입금 구성은?', 'partial'), ('현금 변동은?', 'answered'), ('아직 안 한 질문', 'not_found')]
    assert questions[1]['status'] == 'partial' and questions[1]['summary'] == '원화변동차입금은 {F1}이다.[S84]'
    register_cards(run, KEY)                      # 다시 등록해도 같은 번호
    assert [f['fact_id'] for f in run.facts[KEY]] == ['F1']


def test_question_notes_pick_the_flagged_question():
    issues = [Issue(code='quote_not_in_source', detail="q1 '6,086억 원': 없음", target_key=KEY, location='stability.q3 q1 · S84'),
              Issue(code='bare_number', detail='stability.q2#1: 숫자', target_key=KEY, location='stability.q2#1'),
              Issue(code='bare_number', detail='다른 주제', target_key=KEY, location='cashflow.q1#1'),
              Issue(code='research_incomplete', detail='x', target_key=KEY, location='stability.q1#1'),
              Issue(code='bare_number', detail='다른 기업', target_key='other', location='stability.q1#1')]
    assert question_notes(issues, KEY, 'stability') == {2: ["q1 '6,086억 원': 없음"], 1: ['stability.q2#1: 숫자']}


def test_human_feedback_skips_guard_requests():
    assert human_feedback(['반려: 차입금 만기를 보세요', 'Agent Guard 보완 요청 (collection): x']) == '반려: 차입금 만기를 보세요'
    assert human_feedback([]) == ''
