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
                        'source_text': '1,121,395', 'unit': '백만원', 'direction': 'none'}],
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
    assert options == {'format': 'cards', 'notes': ["q1 '1,121': 원문에 없습니다"], 'human_feedback': '만기를 더 보세요',
                       'reanswer': True}
    assert out['findings'][0].question_results[0].card_answer['quotes'][0]['source_text'] == '1,121,395'


def fake_run(question_results, evidences):
    return SimpleNamespace(facts={}, statements={}, quote_issues={}, answer_gaps={},
                           evidences={KEY: evidences},
                           findings={KEY: [{'subtopic_id': 'stability', 'question_results': question_results}]})


def test_register_cards_builds_statements_issues_and_gaps():
    good = card(statements=[{'text': '원화변동차입금은 {q1}이다.', 'evidence_ids': ['S84']}],
                quotes=[{'key': 'q1', 'label': '원화변동차입금', 'period': 'current', 'evidence_id': 'S84',
                         'source_text': '1,121,395', 'unit': '백만원', 'direction': 'none'}], status='partial', missing=['만기 구조']).model_dump()
    bad = card(quotes=[{'key': 'q1', 'label': '현금 감소', 'period': 'change', 'evidence_id': 'S84',
                        'source_text': '6,086억 원', 'unit': '억 원', 'direction': 'decrease'}],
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
        ('차입금 구성은?', 'partial'), ('현금 변동은?', 'answered'), ('아직 안 한 질문', 'not_researched')]
    assert questions[1]['status'] == 'partial' and questions[1]['summary'] == '원화변동차입금은 1조 1,213억 원[S84]이다.'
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


def test_card_prompt_reaches_model_with_braces_intact():
    """실제 카드 프롬프트 파일을 거쳐 모델까지 간다. {q1}은 변수가 아니라 글자로 남는다 (실행 #1 결함)."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from fin_research.research.loop import findings
    seen = []

    class Fake(FakeMessagesListChatModel):
        def with_structured_output(self, schema, **kwargs):
            from langchain_core.runnables import RunnableLambda
            return RunnableLambda(lambda value: seen.append(value.to_messages()) or card().model_dump())

    answer = findings.generate_card_findings('차입금 구성은?', [{'evidence_id': 'S1', 'text': TABLE}],
                                             Fake(responses=[AIMessage(content='')]))
    assert answer.quotes[0].source_text == '1,121,395'
    system = seen[0][0].content
    assert '{q1}' in system and '{q1|abs}' in system and '차입금 구성은?' in seen[0][1].content


@pytest.mark.parametrize('name, expected', [
    ('loop_findings.md', {'question', 'evidences'}),
    ('loop_evaluator.md', {'question', 'queries', 'evidences'}),
    ('loop_planner.md', {'capabilities', 'context', 'question'}),
])
def test_legacy_prompt_files_have_no_stray_template_variables(name, expected):
    from langchain_core.prompts import ChatPromptTemplate
    from fin_research.research.loop.findings import PROMPT_PATH
    text = (PROMPT_PATH.parent / name).read_text(encoding='utf-8')
    human = ' '.join('{' + v + '}' for v in expected)
    assert set(ChatPromptTemplate.from_messages([('system', text), ('human', human)]).input_variables) == expected



def test_register_cards_leaves_no_card_notation_for_e():
    """실행 fb0443d5: E가 {q1}·{F#}를 '치환되지 않은 자리표시자'로 막았다. 요약에는 값이 채워진 문장만 남는다."""
    good = card(statements=[{'text': '원화변동차입금은 {q1}이다.', 'evidence_ids': ['S84']}],
                quotes=[{'key': 'q1', 'label': '원화변동차입금', 'period': 'current', 'evidence_id': 'S84',
                         'source_text': '1,121,395', 'unit': '백만원', 'direction': 'none'}]).model_dump()
    questions = [{'question': '숫자', 'task_kind': 'numeric', 'summary': '부채총계: 19조 [S15]', 'card_answer': None},
                 {'question': '차입금은?', 'status': 'draft', 'summary': '원화변동차입금은 {q1}이다. [S84]', 'card_answer': good}]
    run = fake_run(questions, [{'evidence_id': 'S84', 'text': TABLE, 'chunk_id': 'c'}])
    run.findings[KEY][0]['summary'] = '부채총계: 19조 [S15]\n원화변동차입금은 {q1}이다. [S84]'
    register_cards(run, KEY)
    finding = run.findings[KEY][0]
    texts = [finding['summary']] + [q['summary'] for q in finding['question_results']]
    assert not any('{q' in t or '{F' in t for t in texts)
    assert finding['summary'] == '부채총계: 19조 [S15]\n원화변동차입금은 1조 1,213억 원[S84]이다.'
    assert '{F1}' in run.statements[KEY][0]['text']        # Python 검사용은 카드 번호 그대로


def test_topic_with_card_issue_is_recollected_even_when_answer_is_complete():
    """실행 b56dd40f: 완료 상태 질문에 카드 지적이 있어도 그 주제를 다시 조사한다."""
    from sai_research_office.models import Verification
    from sai_research_office.retry_policy import selected_for_kind
    finding = {'subtopic_id': 'stability', 'question_results': [
        {'question': '차입금은?', 'status': 'draft', 'retryable': True, 'task_kind': 'question'},
        {'question': '만기는?', 'status': 'insufficient_evidence', 'retryable': True, 'stop_reason': 'max_rounds'}]}
    run = SimpleNamespace(findings={KEY: [finding]}, verification=Verification(issues=[]))
    assert selected_for_kind(run, {KEY: ['stability']}, 'document') == {}
    run.verification.issues.append(Issue(code='unit_mismatch', detail='x', target_key=KEY,
                                         location='stability.q1 q4 · S38', subtopic_ids=['stability']))
    assert selected_for_kind(run, {KEY: ['stability']}, 'document') == {KEY: ['stability']}


def test_unregistered_quote_is_described_not_shown_to_e():
    bad = card(quotes=[{'key': 'q1', 'label': '현금', 'period': 'current', 'evidence_id': 'S84',
                        'source_text': '9,999', 'unit': '백만원', 'direction': 'none'}]).model_dump()
    questions = [{'question': '현금은?', 'status': 'draft', 'card_answer': bad}]
    run = fake_run(questions, [{'evidence_id': 'S84', 'text': TABLE, 'chunk_id': 'c'}])
    register_cards(run, KEY)
    assert questions[0]['summary'] == '원화변동차입금은 (검증되지 않은 값)이다.[S1]'
    assert '{q1}' in run.statements[KEY][0]['text']


def test_repair_round_does_not_open_unresearched_questions():
    """Guard ② 재시도 회차는 지적받은 질문만 고친다. 아직 조사하지 않은 질문은 고칠 기회가 없어 열지 않는다 (실행 1540927d)."""
    from fin_research.research.multi_tool_adapter import make_tool_researcher
    from fin_research.research.state import Brief, Finding, QuestionFinding, SubTopic
    context = FinancialContext(company='이마트', corp_code='00872984', year=2025, scope='consolidated',
                               rcept_no='20260318001024')
    names = ['자본 변동은?', '유동성 관리는?', '차입 만기는?']
    topic = SubTopic(id='stability', title='안정성', questions=names, fixed_questions=True)
    brief = Brief(company='이마트', corp_code='00872984', years=[2025], scope='consolidated', objective='검수', subtopics=[topic])

    class Search:
        persist_directory = Path('unused')

        def session(self, *args, **kwargs):
            return lambda *args: []

    def loop(question, *args, **kwargs):
        seen.append(question)
        found = card_as_findings(card())
        return dict(context=context.model_dump(), stop_reason='completed', numbers=[], calculations=[],
                    evidences=[dict(evidence_id='S1', source_file='20260318001024_n.xml', chunk_id='c1', text=TABLE, metadata={})],
                    component_status={'explanation': 'complete'}, findings=found, card_answer=found['card_answer'])

    def previous():
        return Finding(subtopic_id='stability', status='partial', summary='x [S9]', context=context, question_results=[
            QuestionFinding(question=names[0], status='draft', retryable=False, attempts=[{'round': 1}]),
            QuestionFinding(question=names[1], status='insufficient_evidence', retryable=True),
            QuestionFinding(question=names[2], status='insufficient_evidence', retryable=True)])

    for repair, expected in ((True, ['자본 변동은?']), (False, ['자본 변동은?', '유동성 관리는?'])):
        seen = []
        node = make_tool_researcher(search_tools=Search(), loop_fn=loop, questions_per_subtopic=2)
        asyncio.run(node(dict(subtopic=topic, brief=brief, round=2, previous_finding=previous(), task_kind='document',
                              answer_format='cards', question_notes={0: ["q5 '37억': 원문에 없습니다"]}, repair_only=repair),
                         {'configurable': {'research_rcept_no': '20260318001024'}}))
        assert seen == expected


def test_unresearched_question_is_named_in_limitations():
    from sai_research_office.card_report import limitations_section
    gaps = [{'subtopic_id': 'stability', 'question': '차입 만기는?', 'status': 'not_researched', 'missing': []},
            {'subtopic_id': 'stability', 'question': '자본 변동은?', 'status': 'answered', 'missing': []}]
    text = limitations_section(gaps, [{'id': 'stability', 'title': '재무 안정성'}], [], KEY)
    assert '질문 2개 중 1개만' in text and '조사 횟수 한도로 조사하지 못함: 차입 만기는?' in text


def _card_model(seen):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    class Fake(FakeMessagesListChatModel):
        def with_structured_output(self, schema, **kwargs):
            return RunnableLambda(lambda value: seen.append(value.to_messages()) or card().model_dump())
    return Fake(responses=[AIMessage(content='')])


@pytest.mark.parametrize('sufficient, searched', [(True, False), (False, True)])
def test_card_correction_reanswers_from_previous_evidence(sufficient, searched):
    """카드 지적 재시도는 이전 평가가 근거 충분이면 검색 없이 지적을 넣어 답만 다시 만든다.
    같은 검색어로 바로 멈춰 답을 못 고치던 결함 (실행 31430714)."""
    from unittest.mock import Mock
    from fin_research.research.loop.graph import run_research_loop
    old = {'source_file': '20260318001024_01.xml', 'chunk_id': 'c1', 'evidence_id': 'S1', 'text': TABLE}
    memory = {'queries': ['차입금 구성은?'], 'history': [], 'evidences': [old],
              'evaluation': {'sufficient': sufficient, 'evidence_ids': ['S1'], 'missing_items': [], 'reason': '', 'next_query': ''}}
    search, seen = Mock(return_value=[]), []
    result = run_research_loop('차입금 구성은?', Path('unused'), model=_card_model(seen), search_function=search,
                               previous_result=memory,
                               answer_options={'format': 'cards', 'notes': ["q1 '24': 카드 밖 숫자"], 'reanswer': True})
    if searched:                                   # 근거 부족이던 질문은 지금처럼 검색부터(여기선 같은 검색어라 멈춤)
        assert result['stop_reason'] == 'repeated_query' and seen == []
        return
    search.assert_not_called()
    assert result['stop_reason'] == 'sufficient_evidence' and result['findings']['card_answer']
    assert "q1 '24': 카드 밖 숫자" in seen[0][1].content


def test_failed_card_retry_keeps_previous_answer():
    """재시도가 카드 답을 만들지 못하면 이전 답·상태·요약을 지킨다 (실행 31430714: 답이 지워지고 {q#}가 남음)."""
    from fin_research.research.multi_tool_adapter import merge_question
    from fin_research.research.state import QuestionFinding
    previous = QuestionFinding(question='q', status='draft', summary='이전 요약', card_answer=card().model_dump(),
                               attempts=[{'round': 1}])
    current = QuestionFinding(question='q', status='insufficient_evidence', summary='', attempts=[{'round': 2}])
    merged = merge_question(previous, current)
    assert merged.card_answer == previous.card_answer and merged.status == 'draft' and merged.summary == '이전 요약'
    assert [a['round'] for a in merged.attempts] == [1, 2]
