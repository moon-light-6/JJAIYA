"""실제 어댑터가 기존 Researcher·검증·작성 인터페이스를 사용하는지 가짜 구성요소로 확인한다."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from sai_research_office.backends import LiveBackend, MockBackend
from sai_research_office.models import Issue, OfficeRequest, OfficeRun, Verification


def state():
    """실제 어댑터 검사에도 합성 기업과 접수번호만 전달한다."""
    req = OfficeRequest(request='매출 변화 원인을 확인해줘.', targets=[{
        'company': '평가용가상기업', 'corp_code': '99999999', 'fiscal_year': 2025,
        'rcept_no': '20260101000000', 'scope': 'consolidated'}])
    return OfficeRun(request=req)


def test_real_planner_only_uses_brief_not_researcher(monkeypatch):
    from langgraph.types import Command
    from fin_research.research.nodes import brief
    calls = []
    async def fake(inp, config):
        calls.append((inp, config))
        plan = brief.build_brief(None, inp['clarify'], brief.load_template())
        return Command(update={'brief': plan}, goto='researcher')
    monkeypatch.setattr(brief, 'brief_node', fake)
    async def check():
        backend, run = LiveBackend(), state()
        async with backend.session(run, lambda *a, **k: None):
            plans = await backend._plan_tools(run)
            assert backend.data == {}  # 계획 생성에는 DART·Chroma 준비가 필요 없다.
            assert len(plans[run.request.targets[0].key]['subtopics']) == 4
        assert calls[0][0]['clarify'].scope == 'consolidated'
    asyncio.run(check())


def test_real_collection_passes_previous_finding_and_same_session(monkeypatch):
    from fin_research.research.nodes import researcher
    from fin_research.research.state import Finding, QuestionFinding
    calls = []
    def factory(**kwargs):
        async def fake(inp, config):
            calls.append((inp, config))
            registry = config['configurable']['evidence_registry']
            sid = registry.register({'source_file': '20260101000000.xml', 'chunk_id': inp['subtopic'].id,
                                     'source_xpath': '/DOCUMENT/P[1]', 'text': '합성 원문 근거', 'source_format': 'xml'})
            return {'findings': [Finding(subtopic_id=inp['subtopic'].id, status='partial', summary=f'근거 [{sid}]',
                evidence_ids=[sid], round=inp['round'], question_results=[QuestionFinding(
                    question='이전 질문', status='partial', retry_question='변경된 검색 질문',
                    search_memory={'queries': ['이전 검색어']})])]}
        return fake
    monkeypatch.setattr(researcher, 'make_loop_researcher', factory)
    async def check():
        backend, run = LiveBackend(), state()
        run.plans = await MockBackend().plan(run)
        target = run.request.targets[0]
        async def prepare(t):
            return SimpleNamespace(search_tools=object(), account_tool=object(), xml_version=2)
        backend.prepare = prepare
        async with backend.session(run, lambda *a, **k: None):
            run.research_round = 1
            await backend._collect_tools(run, {target.key: ['profitability']})
            run.research_round = 2
            await backend._collect_tools(run, {target.key: ['profitability']})
        assert calls[1][0]['previous_finding'].question_results[0].search_memory['queries'] == ['이전 검색어']
        assert calls[1][0]['subtopic'].questions == ['변경된 검색 질문']
        assert calls[0][1]['configurable']['research_session_id'] == calls[1][1]['configurable']['research_session_id']
        assert len(run.evidences[target.key]) == 1
    asyncio.run(check())


@pytest.mark.parametrize('wrong_receipt', [False, True])
def test_real_verifier_uses_existing_graph_and_checks_target(monkeypatch, wrong_receipt):
    from fin_research.verify import graph
    calls = []
    class FakeGraph:
        async def ainvoke(self, inp, config):
            calls.append((inp, config))
            return {'corp_code': '99999999', 'fiscal_year': 2025,
                    'rcept_no': '00000000000000' if wrong_receipt else '20260101000000',
                    'claims': [], 'verdicts': [{'claim_id': 'C1', 'label': 'match'}], 'errors': []}
    monkeypatch.setattr(graph, 'build_graph', lambda: FakeGraph())
    async def check():
        backend, run = LiveBackend(), state()
        run.plans = await MockBackend().plan(run)
        async with backend.session(run, lambda *a, **k: None):
            async def prepare(t):
                (backend.root / t.key).mkdir(exist_ok=True)
                return SimpleNamespace(account_store=object())
            backend.prepare = prepare
            if wrong_receipt:
                with pytest.raises(ValueError, match='승인 범위'):
                    await backend._verify_numbers(run, final=False)
            else:
                result = await backend._verify_numbers(run, final=False)
                assert result.issues[0].code == 'semantic_review_required'
        assert calls[0][1]['configurable']['claim_model_key'] == 'small'
        assert calls[0][1]['configurable']['budget'] is backend.budget
    asyncio.run(check())


def test_writer_receives_verification_notes_separately(monkeypatch):
    from langgraph.types import Command
    from fin_research.research.nodes import writer
    received = []
    corrections = []
    async def fake(inp, config):
        assert inp['request'] == '매출 변화 원인을 확인해줘.'
        received.extend(inp['findings'])
        corrections.extend(config['configurable']['writer_review_corrections'].values())
        return Command(update={'report': '# 합성 보고서'}, goto='__end__')
    monkeypatch.setattr(writer, 'writer_node', fake)
    async def check():
        backend, run = LiveBackend(), state()
        mock = MockBackend()
        run.plans = await mock.plan(run)
        await mock.collect(run, {run.request.targets[0].key: ['profitability']})
        # 실제 어댑터에 전달할 합성 근거에도 원문 위치 계약을 적용한다.
        for item in run.evidences[run.request.targets[0].key]:
            item.update(source_format='xml', source_xpath='/SYNTHETIC[1]/P[1]')
        run.verification = Verification(issues=[Issue(code='test', detail='원인 해석 미검증')])
        async with backend.session(run, lambda *a, **k: None):
            reports = await backend._write_tools(run)
        text = reports[run.request.targets[0].key]
        assert text.startswith('# 합성 보고서')
        assert '## 검토 메모 (재무 주장 아님)' in text and '원인 해석 미검증' in text
        assert '원인 해석 미검증' not in received[0].limitations
        assert any('원인 해석 미검증' in note for notes in corrections for note in notes)
    asyncio.run(check())
