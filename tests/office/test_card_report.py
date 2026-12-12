"""사실 카드 보고서: 절사 표시, 렌더링, F 작성 검사·대체, 코드가 만드는 절 (모의 데이터)."""
import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest

from sai_research_office.card_report import (assemble_cards, draft_items, format_value, limitations_section,
                                             render_text, retry_notes, statements_table, write_draft)
from sai_research_office.facts import Fact, FactBook
from sai_research_office.models import Issue

KEY = '00872984_2025_consolidated_20260318001024'


def fact(kind, value, **fields):
    return Fact(fact_id='F1', target_key=KEY, label='x', period=fields.pop('period', 'current'), kind=kind,
                value=Decimal(value), origin=fields.pop('origin', 'db'), **fields)


@pytest.mark.parametrize('kind, value, fields, shown', [
    ('won', '28970388263858', {}, '28조 9,703억 원'),
    ('won', '322541170250', {}, '3,225억 원'),
    ('won', '2000000000000', {}, '2조 원'),
    ('won', '-608654034785', {}, '-6,086억 원'),         # 0 쪽으로 버림
    ('won', '35000000', {}, '3,500만 원'),
    ('won', '3000', {}, '3,000원'),
    ('pct', '1.1133477650086', {}, '1.11%'),
    ('pct', '-72.959', {}, '-72.95%'),
    ('ratio', '1.239', {}, '1.23배'),
    ('count', '12', {'unit': '건'}, '12건'),
])
def test_format_value_truncates(kind, value, fields, shown):
    assert format_value(fact(kind, value, **fields)) == shown


def test_format_value_abs_and_signed():
    change = fact('won', '-103918732923', period='change', origin='calc')
    assert format_value(change, absolute=True) == '1,039억 원'
    assert format_value(fact('won', '612163805119', period='change', origin='calc'), signed=True) == '+6,121억 원'


def make_book():
    book = FactBook(KEY)
    book.add(label='매출액', period='current', kind='won', value=Decimal('28970388263858'), origin='db', evidence_ids=['S1'])
    book.add(label='영업이익', period='current', kind='won', value=Decimal('322541170250'), origin='db', evidence_ids=['S3'])
    book.add(label='영업이익률', period='current', kind='pct', value=Decimal('1.1133'), origin='calc',
             formula='영업이익 / 매출액 × 100', inputs=['F2', 'F1'], evidence_ids=['S3', 'S1'])
    book.add(label='부채총계 증감액', period='change', kind='won', value=Decimal('-103918732923'), origin='calc',
             formula='부채총계 당기 - 전기', evidence_ids=['S15'])
    book.add(label='원화변동차입금', period='current', kind='won', value=Decimal('1121395000000'), origin='source',
             evidence_ids=['S84'], source_text='1,121,395', unit_basis='표 머리글: 단위 백만원')
    return book


def test_render_text_values_and_short_refs():
    text = ('매출액은 {F1}, 영업이익률은 {F3}이다.[S1] 부채는 {F4|abs} 감소했다. '
            '자산 변동은 [00872984_2025_consolidated_20260318001024.S128, 00872984_2025_consolidated_20260318001024.S131]에 있다. '
            '{F9}는 없다.')
    assert render_text(text, make_book()) == (
        '매출액은 28조 9,703억 원[S1], 영업이익률은 1.11%[계산 F3]이다. 부채는 1,039억 원[계산 F4] 감소했다. '
        '자산 변동은 [S128][S131]에 있다. {F9}는 없다.')


def test_statements_table_rows():
    book = make_book()
    book.add(label='매출액 증감액', period='change', kind='won', value=Decimal('-50508596990'), origin='calc')
    table = statements_table(book)
    assert '| 매출액 | 28조 9,703억 원 | -505억 원 | [S1] |' in table
    assert '| 영업이익 | 3,225억 원 | - | [S3] |' in table
    assert '원화변동차입금' not in table   # D 인용 카드는 재무제표 표에 넣지 않는다


class FakeWriter:
    """답을 차례로 돌려준다. 호출 기록을 남긴다."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    async def __call__(self, system, user):
        self.calls.append(user)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


TOPICS = [{'id': 'profitability', 'title': '수익성'}, {'id': 'risk', 'title': '리스크'}]
STATEMENTS = [{'location': 'profitability#1', 'subtopic_id': 'profitability',
               'text': '영업이익은 {F2}이며 비용 효율화가 요인이다.[S9]'}]


def draft(writer, notes=None):
    return asyncio.run(write_draft(writer, company='이마트', year=2025, topics=TOPICS, statements=STATEMENTS,
                                   book=make_book(), known={'S1', 'S3', 'S9', 'S15', 'S84'}, notes=notes))


def test_write_draft_passes_and_skips_topics_without_statements():
    writer = FakeWriter('영업이익은 {F2}로, 비용 효율화가 요인이다.[S9]', '영업이익은 {F2}이다.')
    text, warnings = draft(writer)
    assert warnings == [] and len(writer.calls) == 2   # 수익성 + 결론, 리스크는 쓰지 않는다
    assert '### 수익성\n\n영업이익은 {F2}로' in text
    assert '### 리스크\n\n확보한 공시 근거로 이 주제를 확인하지 못했습니다.' in text
    assert text.rstrip().endswith('### 결론\n\n영업이익은 {F2}이다.')
    assert '[카드]\nF1 | 매출액 | 당기 | 28조 9,703억 원' in writer.calls[0]


def test_write_draft_retries_once_then_falls_back_to_d_statements():
    writer = FakeWriter('영업이익은 3,225억 원이다.', '영업이익은 3,225억 원이다.', '결론이다.')
    text, warnings = draft(writer)
    assert '### 수익성\n\n영업이익은 {F2}이며 비용 효율화가 요인이다.[S9]' in text
    assert '[검사 지적: 고쳐서 다시 쓰세요]' in writer.calls[1] and '3,225' in writer.calls[1]
    assert warnings[0].startswith('수익성#: 검사 미통과로 D 문장 사용')


def test_write_draft_model_error_uses_d_statements():
    text, warnings = draft(FakeWriter(RuntimeError('budget'), '결론이다.'))
    assert '영업이익은 {F2}이며 비용 효율화가 요인이다.[S9]' in text and 'RuntimeError' in warnings[0]


def test_retry_notes_reach_section_prompt():
    issues = [Issue(code='bare_number', detail='수익성#1: 카드 번호 밖에 숫자', severity='blocking',
                    target_key=KEY, artifact='draft', location='수익성#1')]
    notes = retry_notes(issues, KEY)
    writer = FakeWriter('영업이익은 {F2}이다.[S9]', '결론이다.')
    draft(writer, notes)
    assert '[이전 초안의 검증 지적]\n- 수익성#1: 카드 번호 밖에 숫자' in writer.calls[0]


def test_draft_items_locations():
    items = draft_items('### 수익성\n\n첫 문단.\n\n둘째 문단.\n\n### 결론\n\n결론 문단.')
    assert [i[0] for i in items] == ['수익성#1', '수익성#2', '결론#1']


def test_limitations_section_readable():
    gaps = [{'subtopic_id': 'profitability', 'question': '이마트의 영업이익 변동의 주요 원인은 무엇인가?',
             'status': 'not_found', 'missing': []},
            {'subtopic_id': 'profitability', 'question': 'q2', 'status': 'partial',
             'missing': ['건설업 부문 영업손익 변동 설명', '건설업 부문 영업손익 변동 설명']},
            {'subtopic_id': 'risk', 'question': 'q3', 'status': 'answered', 'missing': []}]
    issues = [Issue(code='semantic_review_required', detail='x'), Issue(code='DRAFT_OMITS_X', detail='y', target_key=KEY),
              Issue(code='research_incomplete', detail='z', target_key=KEY)]
    text = limitations_section(gaps, TOPICS, issues, KEY)
    assert text.splitlines() == [
        '- 수익성: 질문 2개 중 0개만 답을 모두 찾았습니다.',
        '  - 건설업 부문 영업손익 변동 설명',
        '  - 공시에서 확인하지 못함: 이마트의 영업이익 변동의 주요 원인은 무엇인가?',   # 질문 전문 (실행 70b1a535)
        '- 숫자의 출처는 확인했지만, 원인 해석이 근거로 충분히 뒷받침되는지는 사람의 검토가 필요합니다.']
    assert 'research_incomplete' not in text and 'DRAFT_OMITS' not in text


def test_assemble_cards_has_five_sections_and_no_raw_numbers():
    book = make_book()
    target = SimpleNamespace(key=KEY, company='이마트', fiscal_year=2025, scope='consolidated', rcept_no='20260318001024')
    run = SimpleNamespace(
        request=SimpleNamespace(request='이마트 재무 분석', targets=[target], mode='live'),
        plans={KEY: {'subtopics': TOPICS}},
        facts={KEY: [f.model_dump(mode='json') for f in book.facts]},
        drafts={KEY: '### 수익성\n\n영업이익은 {F2}이며 영업이익률은 {F3}이다.[S9]\n\n### 리스크\n\n없음.\n\n### 결론\n\n매출은 {F1}이다.\n'},
        answer_gaps={KEY: []}, verification=None,
        evidences={KEY: [{'evidence_id': 'S9', 'title': '경영진 분석', 'source_file': 'a.xml', 'source_xpath': '/P[1]'},
                         {'evidence_id': 'S84', 'title': '18. 차입금', 'source_file': 'a.xml', 'chunk_id': 'c84'},
                         {'evidence_id': 'S77', 'title': '안 쓴 근거', 'source_file': 'a.xml'}]})
    report = assemble_cards(run)
    for heading in ('### 1. 분석 범위', '### 2. 재무제표 원문', '### 3. 분석 및 해석', '### 4. 결론 및 한계',
                    '### 5. 출처 및 계산 근거', '#### 수익성', '#### 결론', '#### 한계'):
        assert heading in report
    assert '영업이익은 3,225억 원[S3]이며 영업이익률은 1.11%[계산 F3]이다.[S9]' in report
    assert '{F' not in report and '28,970,388,263,858' not in report
    assert "| F5 | 원화변동차입금 (당기) | 1조 1,213억 원 | S84 원문 '1,121,395', 표 머리글: 단위 백만원 |" in report
    assert '| F3 | 영업이익률 (당기) | 1.11% | 계산: 영업이익 / 매출액 × 100 · 입력 영업이익(F2), 매출액(F1) |' in report
    assert '- [S9] 경영진 분석 / /P[1]' in report and '[S77]' not in report


def _ledger(metric, label, value, ids, topic):
    return {'metric': metric, 'label': label, 'value': value, 'unit': '원', 'source_ids': ids,
            'subtopic_id': topic, 'verification': 'verified'}


LEDGER = [_ledger('revenue', '매출액', '28970388263858', ['S1'], 'profitability'),
          _ledger('operating_profit', '영업이익', '322541170250', ['S3'], 'profitability'),
          _ledger('operating_margin', '영업이익률', '1.1133', ['S3', 'S1', 'S9'], 'profitability'),
          _ledger('difference:operating_profit', '영업이익 증감액', '275400000000', ['S3', 'S4', 'S12'], 'profitability'),
          _ledger('investing_cash_flow', '투자활동현금흐름', '-1069566064189', ['S23'], 'cashflow'),
          _ledger('difference:investing_cash_flow', '투자활동현금흐름 증감액', '-50000000000', ['S23', 'S24', 'S30'], 'cashflow')]


def test_ledger_statements_are_written_by_code_per_topic():
    from sai_research_office.card_report import ledger_statements
    from sai_research_office.fact_checks import check_texts
    book = FactBook('k')
    rows = ledger_statements(LEDGER, book)
    assert [(r['location'], r['text']) for r in rows] == [
        ('profitability.c#1', '매출액은 {F1}이다.'), ('profitability.c#2', '영업이익은 {F2}이다.'),
        ('cashflow.c#1', '투자활동현금흐름은 {F3}이다.'), ('profitability.c#3', '영업이익률은 {F4}이다.'),
        ('profitability.c#4', '영업이익은 전기보다 {F5|abs} 증가했다.'),
        ('cashflow.c#2', '투자활동현금흐름은 전기보다 {F6|abs} 감소했다.')]
    assert ledger_statements(LEDGER, book) == rows          # 다시 만들어도 같은 번호
    issues = check_texts([(r['location'], '', r['text']) for r in rows], book, artifact='draft', known_evidence=set())
    assert [i for i in issues if i.severity == 'blocking'] == []


def test_draft_uses_c_cards_when_d_has_nothing():
    """실행 #1: D 문장이 없어도 C 카드로 절을 쓴다. 재료가 둘 다 없는 절만 '확인하지 못했습니다'."""
    from sai_research_office.card_report import ledger_statements, write_draft
    book = FactBook('k')
    c_rows = ledger_statements(LEDGER, book)
    seen = []

    async def ask(system, user):
        seen.append(user)
        return '영업이익은 {F2}로 전기보다 {F5|abs} 증가했다.' if '수익성' in user else '투자활동현금흐름은 {F3}이다.'
    topics = [{'id': 'profitability', 'title': '수익성'}, {'id': 'cashflow', 'title': '현금흐름'},
              {'id': 'risk', 'title': '리스크'}]
    draft, warnings = asyncio.run(write_draft(ask, company='이마트', year=2025, topics=topics, statements=[],
                                              book=book, known=set(), c_statements=c_rows))
    assert '[C 문장]\n- 매출액은 {F1}이다.' in seen[0] and '[D 문장]\n- 없음' in seen[0]
    assert '### 수익성\n\n영업이익은 {F2}로' in draft and '### 리스크\n\n확보한 공시 근거로' in draft
    assert '확보한 공시 근거가 없어' not in draft and warnings == []      # 결론도 쓴다
    assert len(seen) == 3


@pytest.mark.parametrize('label, particle', [('매출액', '은'), ('부채비율', '은'), ('자산총계', '는'),
                                             ('ROE', '는'), ('ROA', '는'), ('EBITDA', '는'), ('NIM', '은')])
def test_topic_particle(label, particle):
    from sai_research_office.card_report import _topic_particle
    assert _topic_particle(label) == particle


def test_review_material_gives_e_the_report_body_not_card_numbers():
    """E는 카드 번호 표기를 모른다. 값이 채워진 본문(한계 절 포함, 출처 절 제외)과 원값이 있는 카드 표,
    표시 규칙을 받는다. 장부에 없는 번호는 사실대로 적힌다 (실행 b88eec8c, 8c96bc7d)."""
    from sai_research_office.card_report import DISPLAY_RULES, review_material
    book = make_book()
    target = SimpleNamespace(key=KEY, company='이마트', fiscal_year=2025, scope='consolidated', rcept_no='20260318001024')
    run = SimpleNamespace(
        request=SimpleNamespace(request='이마트 재무 분석', targets=[target], mode='live'),
        plans={KEY: {'subtopics': TOPICS}}, verification=None, evidences={KEY: []},
        answer_gaps={KEY: [{'subtopic_id': TOPICS[0]['id'], 'question': '부문별 실적은?', 'status': 'not_found', 'missing': ['부문별 실적']}]},
        drafts={KEY: f'### {TOPICS[0]["title"]}\n\n매출액은 {{F1}}, 부채는 {{F4|abs}} 감소했다. {{F99}}와 {{q2}}는 없다.'},
        facts={KEY: [f.model_dump(mode='json') for f in book.facts]})
    out = review_material(run)
    body = out['drafts'][KEY]
    assert '매출액은 28조 9,703억 원[S1], 부채는 1,039억 원[계산 F4] 감소했다. (확인되지 않은 값)와 (확인되지 않은 값)는 없다.' in body
    assert '#### 한계' in body and '부문별 실적' in body          # 코드가 쓰는 한계 절을 E도 본다
    assert '### 5. 출처 및 계산 근거' not in body and '{' not in body
    assert out['fact_cards'][KEY][0] == {'id': 'F1', 'item': '매출액 (당기)', 'value': '28조 9,703억 원',
                                         'raw': '28970388263858원', 'source': 'DB 계정 S1'}
    assert out['fact_cards'][KEY][2]['raw'] == '1.1133%'
    assert out['display_rules'] == DISPLAY_RULES and '버린다' in DISPLAY_RULES and '[계산 F#]' in DISPLAY_RULES
    assert run.drafts[KEY].count('{F') == 3          # Python 검사가 보는 원래 초안은 그대로


def test_review_findings_use_cards_not_loop_records():
    """E·회의가 보는 조사 결과는 루프 내부 한계·원값 요약 대신 카드 기준으로 쓴다 (실행 e4d833ce).
    C가 가진 숫자를 '미확인'이라 적은 루프 기록이 E에게 가지 않는다."""
    from sai_research_office.card_report import review_findings
    from sai_research_office.departments import brief_finding
    book = FactBook(KEY)
    found = {'status': 'partial', 'missing': ['부문별 실적'], 'quotes': [], 'statements': []}
    finding = {'subtopic_id': 'profitability', 'summary': '루프 요약', 'limitations': ['조사 종료 이유: max_rounds'],
               'question_results': [
                   {'question': '숫자', 'task_kind': 'numeric', 'summary': '영업이익: 약 3,225.412억 원', 'limitations': ['x'], 'attempts': [{}]},
                   {'question': '원인은?', 'status': 'partial', 'summary': '원인은 비용 절감이다.[S9]', 'card_answer': found,
                    'explanation': '원인은 {q1}만큼 비용 절감이다.',
                    'limitations': ['영업활동현금흐름 최종 금액', '조사 종료 이유: max_rounds'], 'attempts': [{}]},
                   {'question': '부문별은?', 'status': 'insufficient_evidence', 'summary': '필요한 자료나 기준을 확인하지 못해 답변을 확정할 수 없습니다.',
                    'limitations': ['비율 계산 입력'], 'attempts': [{}]},
                   {'question': '세금은?', 'status': 'insufficient_evidence', 'summary': '', 'limitations': []}]}
    run = SimpleNamespace(facts={KEY: []}, fact_ledger={KEY: LEDGER},
                          answer_gaps={KEY: [{'subtopic_id': 'profitability', 'question': '부문별은?', 'status': 'not_found'},
                                             {'subtopic_id': 'profitability', 'question': '세금은?', 'status': 'not_researched'}]})
    out = review_findings(run, KEY, [brief_finding(finding)])[0]
    numeric, answered, missing, untried = out['question_results']
    assert numeric['summary'].startswith('매출액은 28조 9,703억 원[S1]이다.') and numeric['limitations'] == []
    assert answered['summary'] == '원인은 비용 절감이다.[S9]' and answered['limitations'] == ['부문별 실적']
    assert answered['explanation'] == answered['summary'] and 'card_answer' not in answered   # {q#} 원문이 E에게 가지 않는다
    assert finding['question_results'][1]['card_answer'] == found                            # 실행 기록은 그대로
    assert missing['summary'] == '공시에서 확인하지 못함: 부문별은?'
    assert untried['limitations'] == ['조사 횟수 한도로 조사하지 못함: 세금은?']
    assert out['limitations'] == ['부문별 실적', '공시에서 확인하지 못함: 부문별은?', '조사 횟수 한도로 조사하지 못함: 세금은?']
    text = str(out)
    assert '조사 종료 이유' not in text and '3,225.412' not in text and '비율 계산 입력' not in text
    assert finding['limitations'] == ['조사 종료 이유: max_rounds']           # 실행 기록은 그대로
    assert finding['question_results'][1]['limitations'][0] == '영업활동현금흐름 최종 금액'


def test_e_notes_reach_named_sections_but_not_code_parts():
    """E 지적은 위치가 자유 문구다. 절 제목이 있으면 그 절에, 없으면 모든 절에 주고, 코드가 쓰는 한계 절만
    가리키면 주지 않는다 (실행 70b1a535: F에게 0건 전달)."""
    def e(code, location, subject=''):
        return Issue(code=code, detail=code, severity='blocking', target_key=KEY, artifact='draft',
                     location=location, subject=subject)
    titles = ['수익성', '재무 안정성', '현금흐름', '결론']
    issues = [e('CITE', '초안 3. 분석 및 해석—재무 안정성 및 수익성', '금액 근거'),
              e('TRUNC', '초안 4. 결론 및 한계—한계', '한계 절의 미완성 문장'),
              e('INTERNAL', '초안 4. 결론 및 한계', '내부 절차 문구'),
              e('TONE', '초안 전체', '어조'),
              Issue(code='bare_number', detail='수익성#1: 숫자', severity='blocking', target_key=KEY, artifact='draft', location='수익성#1'),
              e('OTHER', '초안 3', '').model_copy(update={'target_key': 'other'})]
    notes = retry_notes(issues, KEY, titles)
    assert notes == {'수익성': ['CITE', 'TONE', '수익성#1: 숫자'], '재무 안정성': ['CITE', 'TONE'],
                     '현금흐름': ['TONE'], '결론': ['TONE']}


def test_reader_limitations_do_not_cut_at_ttoneun():
    from sai_research_office.number_provenance import reader_limitations
    out = reader_limitations(['미해결 질문: 이마트의 2025년 연결 기준 당기순이익 변동에는 영업외손익, 법인세 또는 기타 공시 요인이 어떻게 작용했는가?',
                              '미해결 질문: 영업활동현금흐름 변동의 주요 배경은 공시에서 어떻게 설명되어 있는가?'])
    assert not out[0].endswith('또') and out[0].endswith('당기순이익 변동에')   # 마지막 진짜 조사 '에는' 앞까지
    assert out[1] == '공시에서 확인하지 못함: 영업활동현금흐름 변동의 주요 배경'
