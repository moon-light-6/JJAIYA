"""검증 AI의 지적을 보고서에 한 번 반영한다 (모델 호출 없음)."""
import asyncio
import json

from langchain_core.messages import AIMessage

from fin_research.research.nodes.writer import UNWRITTEN
from sai_research_office import departments
from sai_research_office.models import Issue, Verification
from sai_research_office.review_fixes import ReviewEdit, apply_edits, revise_draft

EVIDENCES = [{'evidence_id': 'S1', 'text': '(단위: 백만원)\n사채 장기해당분 | 7,294,445\n총 사채 | 8,236,908'},
             {'evidence_id': 'S2', 'text': '(단위: 백만원)\n배당금의 지급 | 628,359'}]


def record(section, text, source=None, line=None):
    return {'section': section, 'text': text, 'passed': True, 'reason': '',
            'quotes': [{'source_id': source, 'line': line}] if source else []}


BOND = record('재무 안정성', '사채는 7,294,445백만원입니다 [S1].', 'S1', '사채 장기해당분 | 7,294,445')
END = record('결론', '재무 구조는 안정적입니다.')
CHECKS = [BOND, END]
DRAFT = ('# 보고서\n\n## 재무상태표\n\n| 사채 | 7,294,445 |\n\n## 재무 안정성\n\n'
         f"{BOND['text']}\n\n## 결론\n\n{END['text']}\n")
ISSUE = {'code': 'BOND_LABEL', 'detail': '사채는 장기해당분이며 총액은 S1에, 배당 지급은 S2에 있습니다.',
         'location': '재무 안정성', 'found_in': 'artifact', 'target_key': ''}


class Model:
    def __init__(self, make_edits):
        self.make_edits, self.request = make_edits, ''

    async def ainvoke(self, messages):
        self.request = messages[1].content
        numbered = {row.split(' (')[0]: row for row in self.request.split('[근거 줄]\n')[1].splitlines()}

        def line(text):
            return next(key for key, row in numbered.items() if text in row)
        return AIMessage(json.dumps({'edits': self.make_edits(line)}, ensure_ascii=False))


def edit(text, lines, sentence=1, section='재무 안정성', issue=1):
    return {'issue': issue, 'sentence': sentence, 'section': section, 'text': text, 'lines': lines}


def revise(make_edits):
    model = Model(make_edits)
    return asyncio.run(revise_draft(model, DRAFT, CHECKS, [ISSUE], EVIDENCES, [], 2025))


def test_a_checked_correction_replaces_the_sentence():
    draft, checks, applied, rejected = revise(lambda line: [
        edit('사채 장기해당분은 7,294,445백만원이고 총 사채는 8,236,908백만원입니다.', [line('장기해당분'), line('총 사채')])])
    assert '사채 장기해당분은 7,294,445백만원이고 총 사채는 8,236,908백만원입니다 [S1].' in draft
    assert BOND['text'] not in draft and '| 사채 | 7,294,445 |' in draft
    assert [c['text'] for c in checks if c['section'] == '재무 안정성'] == [applied[0]['after']]
    assert rejected == []


def test_a_number_shown_elsewhere_may_be_taken_out_of_a_wrong_sentence():
    mixed = record('재무 안정성', '장기해당분 7,294,445백만원은 총 사채 8,236,908백만원입니다 [S1].')
    draft = DRAFT.replace(BOND['text'], mixed['text'])  # 7,294,445는 표에도 있다
    model = Model(lambda line: [edit('총 사채는 8,236,908백만원입니다.', [line('총 사채')])])
    new, _, applied, rejected = asyncio.run(revise_draft(model, draft, [mixed], [ISSUE], EVIDENCES, [], 2025))
    assert '총 사채는 8,236,908백만원입니다 [S1].' in new and len(applied) == 1 and rejected == []


def test_missing_content_is_added_after_the_sections_last_sentence():
    draft, checks, applied, _ = revise(lambda line: [
        edit('배당금으로 628,359백만원을 지급했습니다.', [line('배당금의 지급')], sentence=0)])
    assert f"{BOND['text']} 배당금으로 628,359백만원을 지급했습니다 [S2].\n\n## 결론" in draft
    assert len(checks) == 3 and applied[0]['before'] == ''


def test_edits_the_code_cannot_confirm_are_dropped():
    draft, checks, applied, rejected = revise(lambda line: [
        edit('사채는 9,999,999백만원입니다.', [line('총 사채')]),            # 근거에 없는 숫자
        edit('사채는 장기해당분입니다.', [line('장기해당분')]),              # 원래 숫자를 지움
        edit('총 사채는 8,236,908백만원입니다.', [], sentence=0),            # 근거 줄 없음
        edit('재무 구조는 8,236,908입니다.', [], sentence=2, section='결론'),  # 결론에 숫자
        edit('배당을 지급했습니다.', [line('배당금의 지급')], issue=7)])      # 없는 지적
    assert draft == DRAFT and checks == CHECKS and applied == []
    assert len(rejected) == 5


FACT = {'id': 'F1', 'label': '부채비율', 'value': '132.40', 'unit': '%', 'source_ids': ['S1'],
        'verification': 'verified'}


def test_the_conclusion_takes_no_numbers_even_as_a_fact_reference():
    model = Model(lambda line: [edit('부채비율은 [[FACT:F1]]입니다.', [], sentence=2, section='결론')])
    draft, _, applied, rejected = asyncio.run(revise_draft(model, DRAFT, CHECKS, [ISSUE], EVIDENCES, [FACT], 2025))
    assert draft == DRAFT and applied == [] and rejected[0]['reason'] == '결론에 숫자 사용'


def test_nothing_new_is_added_to_the_summary():
    top = record('요약', '사채 장기해당분이 있습니다.')
    draft = DRAFT.replace('## 재무상태표', f"## 요약\n\n{top['text']}\n\n## 재무상태표")
    model = Model(lambda line: [edit('배당금으로 628,359백만원을 지급했습니다.', [line('배당금의 지급')],
                                     sentence=0, section='요약')])
    new, _, applied, rejected = asyncio.run(revise_draft(model, draft, [top, BOND], [ISSUE], EVIDENCES, [], 2025))
    assert new == draft and applied == [] and rejected[0]['reason'] == '문장을 더할 수 없는 절'


def test_an_empty_section_can_be_filled():
    empty = DRAFT.replace(BOND['text'], UNWRITTEN)
    model = Model(lambda line: [edit('총 사채는 8,236,908백만원입니다.', [line('총 사채')], sentence=0),
                                edit('배당금으로 628,359백만원을 지급했습니다.', [line('배당금의 지급')], sentence=0)])
    draft, checks, applied, rejected = asyncio.run(revise_draft(model, empty, [END], [ISSUE], EVIDENCES, [], 2025))
    assert '[비어 있는 절]' in model.request
    assert ('## 재무 안정성\n\n총 사채는 8,236,908백만원입니다 [S1]. 배당금으로 628,359백만원을 지급했습니다 [S2].'
            '\n\n## 결론') in draft
    assert len(applied) == 2 and rejected == [] and UNWRITTEN not in draft


def test_the_writer_sees_the_issue_and_the_source_it_names():
    model = Model(lambda line: [])
    asyncio.run(revise_draft(model, DRAFT, CHECKS, [ISSUE], EVIDENCES, [], 2025))
    assert ISSUE['detail'] in model.request and '배당금의 지급 | 628,359' in model.request


def test_issues_are_marked_as_fully_or_partly_applied():
    events = []

    class Team:
        def emit(self, kind, **data):
            events.append(kind)

        async def task(self, aid, phase, function):
            return await function()

    class Backend:
        async def _revise_tools(self, run, target, issues):
            assert [i['code'] for i in issues] == ['BOND_LABEL', 'OTHER']
            applied = {'section': '재무 안정성', 'before': '', 'after': 'x'}
            return [{'issue': 1, **applied}, {'issue': 2, **applied}], [{'issue': 2, 'text': 'y', 'reason': 'z'}]

    class Target:
        key = 'T'

    class Run:
        class request:
            targets = [Target()]
        report_checks = {'T': CHECKS}

    review = [ISSUE, {**ISSUE, 'code': 'OTHER'}, {**ISSUE, 'code': 'SPEECH', 'found_in': 'agent_statement'}]
    verification = Verification(details={'guard_llm': {'issues': review}},
                                issues=[Issue(code=i['code'], detail=i['detail']) for i in review[:2]])
    backend = Backend()
    original, departments.runtime_for = departments.runtime_for, lambda *_: Team()
    try:
        asyncio.run(departments.revising(backend, Run(), verification))
    finally:
        departments.runtime_for = original
    assert verification.issues[0].detail == f"{departments.REVISED_MARK} {ISSUE['detail']}"
    assert verification.issues[1].detail == f"{departments.PARTLY_REVISED_MARK} {ISSUE['detail']}"
    assert events == ['review_applied']


def test_a_date_in_the_conclusion_is_not_a_figure():
    fixed = ReviewEdit(issue=1, sentence=1, section='결론',
                       text='사업보고서에는 2025년 12월 31일 현재 당사의 차입금이 없다고 기재되어 있습니다.', lines=[])
    new, _, applied, rejected = apply_edits(DRAFT, CHECKS, [END], [fixed], {}, {}, {'2025', '2024'}, 1)
    assert rejected == [] and len(applied) == 1 and '12월 31일 현재 당사의 차입금' in new
