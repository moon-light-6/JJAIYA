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


def _verify_with(run, *, final):
    """가짜 준비 자료로 실제 어댑터의 숫자 검증만 실행한다. 모델·DB 호출 없음."""
    async def check():
        backend = LiveBackend()
        async with backend.session(run, lambda *a, **k: None):
            async def prepare(t):
                return SimpleNamespace(account_store=object())
            backend.prepare = prepare
            return await backend._verify_numbers(run, final=final)
    return asyncio.run(check())


def _run_with_finding(summary):
    run = state()
    key = run.request.targets[0].key
    run.findings[key] = [{'subtopic_id': 'stability', 'summary': summary, 'question_results': []}]
    run.evidences[key] = [{'evidence_id': 'S64', 'source_file': 'note.xml', 'text': '차감잔액 | 503,125 | 515,600'},
                          {'evidence_id': 'S1', 'source_file': 'fin.dart_financial_accounts',
                           'text': '2025년 매출액: 17099213000000원'}]
    return run, key


def test_real_verifier_checks_numbers_against_sources_without_claim_extraction(monkeypatch):
    from fin_research.verify import graph
    monkeypatch.setattr(graph, 'build_graph', lambda: pytest.fail('Office는 LLM 주장 추출 그래프를 부르지 않는다'))
    run, key = _run_with_finding('장기차입금 차감잔액은 503,125백만원입니다.[S64] 매출액은 17조 992억원입니다.')
    result = _verify_with(run, final=False)
    codes = [i.code for i in result.issues]
    assert 'number_not_in_source' not in codes
    assert codes.count('number_citation_missing') == 1 and codes[-1] == 'semantic_review_required'
    detail = result.details[key]
    assert detail['method'] == 'provenance' and detail['counts'] == {'cited': 1, 'other_source': 1}


def test_real_verifier_blocks_number_missing_from_sources_and_targets_its_topic():
    run, key = _run_with_finding('장기차입금 차감잔액은 6,000억원입니다.[S64]')
    [issue] = [i for i in _verify_with(run, final=False).issues if i.code == 'number_not_in_source']
    assert (issue.severity, issue.retryable, issue.subtopic_ids) == ('blocking', True, ['stability'])
    assert issue.location == '장기차입금 차감잔액은 6,000억원입니다.[S64]' and 'S64' in issue.detail


def test_real_verifier_checks_draft_in_report_stage():
    run, key = _run_with_finding('차감잔액 503,125백만원[S64]')
    run.drafts[key] = '# 보고서\n\n차입금은 9,999억원입니다.[S64]'
    [issue] = [i for i in _verify_with(run, final=True).issues if i.code == 'number_not_in_source']
    assert issue.subject == '9,999억원' and issue.subtopic_ids == []


def _write_with(monkeypatch, verification, report, limitations=()):
    """가짜 작성 노드로 실제 어댑터의 작성 입력·후처리만 확인한다. 모델 호출 없음."""
    from langgraph.types import Command
    from fin_research.research.nodes import writer
    received = []
    async def fake(inp, config):
        assert inp['request'] == '매출 변화 원인을 확인해줘.'
        received.append(inp)
        return Command(update={'report': report}, goto='__end__')
    monkeypatch.setattr(writer, 'writer_node', fake)
    async def check():
        backend, run = LiveBackend(), state()
        mock = MockBackend()
        run.plans = await mock.plan(run)
        await mock.collect(run, {run.request.targets[0].key: ['profitability']})
        key = run.request.targets[0].key
        # 실제 어댑터에 전달할 합성 근거에도 원문 위치 계약을 적용한다.
        for item in run.evidences[key]:
            item.update(source_format='xml', source_xpath='/SYNTHETIC[1]/P[1]')
        run.findings[key][0]['limitations'] = list(limitations)
        run.verification = verification(key)
        async with backend.session(run, lambda *a, **k: None):
            reports = await backend._write_tools(run)
        return reports[key], received[0]
    return asyncio.run(check())


def test_writer_does_not_copy_verification_text_into_report_limitations(monkeypatch):
    """803e4344: E의 경고 속 계산 숫자(178백만원)와 Guard 오류 문장이 '한계'로 복사돼 Guard ③이 다시 막혔다."""
    warning = lambda key: Verification(issues=[Issue(code='cash_balance_basis_conflict', target_key=key,
        detail='계정값과 주석값 사이에 각각 174백만원, 178백만원 차이가 있습니다.')])
    report, inp = _write_with(monkeypatch, warning, '# 합성 보고서', limitations=[
        '조사 종료 이유: max_rounds',
        '미해결 질문: 사업부문별 매출 구성은 무엇인가? 추가 검토: 계획 승인, 진행',
        '사업부문 주석을 찾지 못했습니다.'])
    assert report == '# 합성 보고서' and inp['corrections'] == []
    assert inp['findings'][0].limitations == ['공시에서 확인하지 못함: 사업부문별 매출 구성', '사업부문 주석을 찾지 못했습니다.']


def test_report_retry_passes_flagged_sentence_and_removes_it_if_rewritten(monkeypatch):
    sentence = '현금 잔액 차이는 178백만원입니다.'
    blocked = lambda key: Verification(issues=[Issue(code='number_not_in_source', target_key=key, severity='blocking',
        retryable=True, subject='178백만원', location=sentence, detail='출처에 없음')])
    report, inp = _write_with(monkeypatch, blocked, f'## 현금\n\n현금은 1조 4,900억원입니다.[S1] {sentence}\n\n다음 문단입니다.')
    assert inp['corrections'] == [{'number': '178백만원', 'sentence': sentence}]
    assert '178' not in report and '현금은 1조 4,900억원입니다.[S1]' in report and '다음 문단입니다.' in report


def test_report_retry_passes_review_notes_to_writer_input_only(monkeypatch):
    """83dc8310: E가 막은 차입처 혼동·인용 오류가 F에게 전달되지 않았다."""
    blocked = lambda key: Verification(issues=[Issue(code='claim_misattribution', target_key=key, severity='blocking',
        subtopic_ids=['profitability'], subject='차입금 상환조건 귀속', location='수익성 / 차입금 설명',
        detail='분할상환 조건은 산업은행 장기차입금에 해당합니다.')])
    report, inp = _write_with(monkeypatch, blocked, '# 합성 보고서')
    assert inp['review_notes'] == [{'subtopic_ids': ['profitability'], 'subject': '차입금 상환조건 귀속',
                                    'location': '수익성 / 차입금 설명', 'detail': '분할상환 조건은 산업은행 장기차입금에 해당합니다.'}]
    assert all('산업은행' not in n for f in inp['findings'] for n in f.limitations) and report == '# 합성 보고서'


def test_writer_puts_review_notes_only_into_matching_section_input(monkeypatch):
    from fin_research.research.nodes import writer
    from fin_research.research.nodes.outline import build_outline
    from fin_research.research.state import Brief, EvidenceRef, Finding, SubTopic
    seen = {}
    async def fake_write(llm, system, title, source, *a, **k):
        seen[title] = source
        return '본문입니다. [S1]', None
    monkeypatch.setattr(writer, 'write_checked', fake_write)
    monkeypatch.setattr(writer, 'get_llm_for_role', lambda *a, **k: object())
    monkeypatch.setattr(writer, 'load_prompt', lambda *a, **k: 'SYSTEM')
    topics = [SubTopic(id=i, title=t, questions=['q']) for i, t in (('profitability', '수익성'), ('stability', '재무 안정성'))]
    brief = Brief(company='합성', years=[2025], objective='목적', subtopics=topics)
    findings = [Finding(subtopic_id=t, status='draft', summary=f'{t} 요약 [{e}]', evidence_ids=[e],
                        sources=[EvidenceRef(id=e, quote='q')]) for t, e in (('profitability', 'S1'), ('stability', 'S2'))]
    state = {'brief': brief, 'findings': findings, 'outline': build_outline({'brief': brief, 'findings': findings}),
             'review_notes': [{'subtopic_ids': ['stability'], 'subject': '차입처', 'location': '안정성', 'detail': '산업은행 조건입니다.'}]}
    report = asyncio.run(writer.writer_node(state, {})).update['report']
    assert '[검증 지적' in seen['재무 안정성'] and '산업은행 조건입니다.' in seen['재무 안정성']
    assert '검증 지적' not in seen['수익성'] and '산업은행' not in report
