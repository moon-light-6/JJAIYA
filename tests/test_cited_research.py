"""조사 답변도 문장마다 근거 줄을 확인한다 (모델 호출 없음)."""
import asyncio
from types import SimpleNamespace

from fin_research.research.cited_writing import cited_findings
from fin_research.research.loop.findings import generate_findings
from sai_research_office.report_checks import cited_detail, cited_issues, research_checks

EVIDENCE = {'evidence_id': 'S1', 'source_file': 'a.xml', 'metadata': {'fiscal_year': 2025},
            'text': '[요약표 | 단위: 백만원]\n매출액 | 28,970,388\n영업이익 | 322,541'}
GOOD = {'text': '2025년 매출액은 28,970,388백만원입니다.', 'lines': ['L2']}
BAD = {'text': '영업이익은 322,541원입니다.', 'lines': ['L3']}
FIXED = {'text': '영업이익은 322,541백만원입니다.', 'lines': ['L3']}


class Model:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def with_structured_output(self, schema, **kwargs):
        def invoke(messages):
            self.requests.append(messages)
            return self.replies.pop(0)

        return SimpleNamespace(invoke=invoke)


def answer(*sentences, status='draft'):
    return {'status': status, 'sentences': list(sentences), 'limitations': []}


def research(*replies):
    model = Model(*replies)
    with cited_findings():
        return generate_findings('매출액과 영업이익은?', [EVIDENCE], model), model


def test_a_wrong_sentence_is_rewritten_once_and_sources_are_attached():
    result, model = research(answer(GOOD, BAD), {'fixes': [{**FIXED, 'number': 2}]})
    assert result.answer == '2025년 매출액은 28,970,388백만원입니다 [S1]. 영업이익은 322,541백만원입니다 [S1].'
    assert result.evidence_ids == ['S1']
    assert len(model.requests) == 2
    assert '단위는 원이 아니라 백만원' in model.requests[1][-1].content


def test_a_sentence_that_stays_wrong_is_left_out_and_reported_without_blocking():
    result, _ = research(answer(GOOD, BAD), {'fixes': []})
    assert '322,541' not in result.answer
    findings = [{'question_results': [{'sentence_checks': result.sentence_checks}]}]
    issues = cited_issues(cited_detail(research_checks(findings)), [], [], 'T', final=False)
    assert [(i.code, i.severity) for i in issues] == [('sentences_removed', 'warning')]
    assert '조사 결과에서 뺐습니다' in issues[0].detail


def test_a_sentence_without_a_source_line_is_not_accepted():
    result, _ = research(answer({'text': '재무 상태가 좋습니다.', 'lines': []}), {'fixes': []})
    assert result.status == 'insufficient_evidence'
    assert result.evidence_ids == []


def test_research_with_numbers_only_is_not_blocked_for_having_no_sentences():
    assert cited_issues(cited_detail([]), [], [], 'T', final=False) == []


def test_collection_verification_uses_the_checks_without_calling_a_model(monkeypatch):
    import fin_research.verify.graph as verify_graph
    import sai_research_office.backends as backends
    import sai_research_office.fact_ledger as fact_ledger
    from fin_research.verify import note_facts

    def no_model():
        raise AssertionError('주장 추출 모델을 부르면 안 됩니다')

    monkeypatch.setattr(verify_graph, 'build_graph', no_model)
    monkeypatch.setattr(fact_ledger, 'build_fact_ledger', lambda *args: ([], []))
    monkeypatch.setattr(note_facts, 'extract_note_facts', lambda *args: [])
    monkeypatch.setattr(backends, 'filing_access', lambda *args: (None, None))
    result, _ = research(answer(GOOD))
    run = SimpleNamespace(
        request=SimpleNamespace(targets=[SimpleNamespace(key='T')], required_verification_items=[]),
        cited_research=True, report_checks={}, fact_ledger={}, note_facts={}, evidences={},
        findings={'T': [{'question_results': [{'sentence_checks': result.sentence_checks}]}]})
    backend = backends.LiveBackend()
    backend.data = {'T': None}

    verification = asyncio.run(backend._verify_numbers(run, final=False))

    assert [i.code for i in verification.issues] == ['semantic_review_required']  # 항상 붙는 사람 검토 안내
    assert verification.details['T']['summary']['match'] == 1
