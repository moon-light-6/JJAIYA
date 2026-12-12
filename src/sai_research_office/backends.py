"""공통 부서 계약을 실제 DeepResearch와 무과금 모의 실행에 연결한다."""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from .models import Issue, OfficeRun, Target, Verification
from . import departments
from .retry_policy import CORRECTION_CODES, numeric_recheck, pending_question


def clarified(target: Target, request: str, subtopic_ids=None):
    """승인 화면의 명시적인 조건으로 기존 Research 입력을 만든다."""
    from fin_research.research.state import ClarifyResult
    return ClarifyResult(need_clarification=False, company=target.company, corp_code=target.corp_code,
                         years=[target.fiscal_year], scope=target.scope, focus=[request], subtopic_ids=subtopic_ids or [])


def resolved(target: Target):
    """기존 데이터 준비 코드와 동일한 대상 자료형을 사용한다."""
    from fin_research.api.company_resolver import ResolvedRequest
    from fin_research.retrieval.search_target import SearchTarget
    return ResolvedRequest(target.company, "", SearchTarget(target.corp_code, target.fiscal_year,
                          target.scope, target.rcept_no), "사용자 지정 사업보고서", "사람이 확인한 조사 범위")


class MockBackend:
    """실제 기업 수치 대신 합성 근거로 승인·전달·재조사 흐름만 검증한다."""
    def __init__(self):
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    @asynccontextmanager
    async def session(self, run: OfficeRun, emit):
        """모의 실행은 네트워크·API 키·실제 데이터 저장소에 접근하지 않는다."""
        self.emit = emit
        departments.runtime_for(self, run)
        yield self

    async def plan(self, run: OfficeRun) -> dict[str, dict]:
        """모의 실행도 실제 조직 엔진의 회의·부서별 업무 경로를 따른다."""
        return await departments.planning(self, run)

    async def collect(self, run, selected):
        """승인된 합성 과제를 C는 숫자, D는 문서 담당으로 수행한다."""
        return await departments.collecting(self, run, selected)

    async def verify(self, run, *, final):
        """모의 응답으로 E의 업무 전달을 검증한다."""
        return await departments.verifying(self, run, final)

    async def write(self, run):
        """모의 응답으로 F의 업무 전달을 검증한다."""
        return await departments.writing(self, run)

    async def meeting(self, run, stage):
        """실제와 같은 회의 엔진에서 모의 발언을 생성한다."""
        return await departments.meeting(self, run, stage)

    async def _select_scope_tools(self, run):
        """모의 실행은 명시적인 '~만' 예문만 합성 규칙으로 처리한다. 실제 모델 이해도 평가는 아니다."""
        text = re.sub(r'\s+', '', run.request.request)
        if '만' not in text:
            return []
        names = {'profitability': ('수익성', '매출', '이익'), 'stability': ('재무안정성', '재무건전성', '부채', '유동성'),
                 'cashflow': ('현금흐름',), 'risk': ('리스크', '위험', '감사의견')}
        return [key for key, words in names.items() if any(word in text.split('만', 1)[0] for word in words)]

    async def _plan_tools(self, run: OfficeRun) -> dict[str, dict]:
        """기존 템플릿 조립기를 재사용해 승인 가능한 조사 계획을 만든다."""
        from fin_research.research.nodes.brief import build_brief, load_template
        return {t.key: build_brief(None, clarified(t, run.request.request, getattr(self, 'planning_material', {}).get('only_subtopics')), load_template()).model_dump(mode="json")
                for t in run.request.targets}

    async def _collect_tools(self, run: OfficeRun, selected: dict[str, list[str]]) -> None:
        """일부 과제를 재수집할 때도 나머지 결과와 근거 ID는 유지한다."""
        from fin_research.research.state import EvidenceRef, Finding, QuestionFinding
        from fin_research.llm.agent_scope import CURRENT_AGENT
        actor = CURRENT_AGENT.get().agent_id if CURRENT_AGENT.get() else None
        for target in run.request.targets:
            old = {f['subtopic_id']: f for f in run.findings.get(target.key, [])}
            evidence = {e['evidence_id']: e for e in run.evidences.get(target.key, [])}
            for topic in run.plans[target.key]['subtopics']:
                if topic['id'] not in selected.get(target.key, []):
                    continue
                eid = f"S{[x['id'] for x in run.plans[target.key]['subtopics']].index(topic['id'])+1}"
                text = f"모의 실행용 합성 {topic['title']} 근거입니다. 실제 기업 분석 결과가 아닙니다."
                cards = run.request.number_mode == 'cards'
                source_text = text + (" (단위: 백만원) 합성 금액 | 1,000" if cards else "")
                evidence[eid] = {"evidence_id": eid, "source_file": f"mock://{target.key}",
                                 "chunk_id": topic['id'], "text": source_text, "source_format": "mock"}
                # cards 모의: D는 원문 숫자 하나를 인용하고 숫자 없는 문장 하나를 낸다.
                card = {'status': 'answered', 'missing': [],
                        'quotes': [{'key': 'q1', 'label': f"{topic['title']} 합성 금액", 'period': 'current',
                                    'evidence_id': eid, 'source_text': '1,000', 'unit': '백만원', 'direction': 'none'}],
                        'statements': [{'text': f"{topic['title']} 합성 금액은 {{q1}}입니다.", 'evidence_ids': [eid]}]}
                # 모의 실행도 C의 숫자 업무 뒤에는 D가 처리할 미완료 설명 질문을 남긴다.
                questions = [QuestionFinding(question=q, status='insufficient_evidence' if actor == 'C' else 'draft',
                    summary='' if actor == 'C' else text, retryable=actor == 'C',
                    card_answer=card if cards and actor != 'C' else None) for q in topic.get('questions', [])]
                finding = Finding(subtopic_id=topic['id'], status="partial" if actor == 'C' and questions else "draft", summary=f"{text} [{eid}]",
                                  evidence_ids=[eid], sources=[EvidenceRef(id=eid, source_file=f"mock://{target.key}",
                                  chunk_id=topic['id'], quote=text)], round=run.research_round,
                                  question_results=questions, retryable=actor == 'C')
                old[topic['id']] = finding.model_dump(mode="json")
            run.findings[target.key] = list(old.values())
            run.evidences[target.key] = list(evidence.values())
            if run.request.number_mode == 'cards':
                from .card_collect import register_cards
                register_cards(run, target.key)

    async def _verify_numbers(self, run: OfficeRun, *, final: bool) -> Verification:
        """실제 정확도를 주장하지 않고 모의 검증임을 명시한다. cards 모의는 카드 문장 검사를 그대로 돌린다."""
        result = Verification(details={"mode": "mock", "stage": "report" if final else "collection",
                                       "note": "합성 흐름 검증이며 실제 수치·모델 성능 평가가 아님"})
        if run.request.number_mode == 'cards':
            from .fact_checks import card_checks
            for target in run.request.targets:
                detail, issues = card_checks(run, target.key, [], final=final)
                result.details[target.key] = detail
                result.issues.extend(issues)
        return result

    async def _write_tools(self, run: OfficeRun) -> dict[str, str]:
        """승인 전 산출물은 모의 표시와 근거를 포함한 초안으로 만든다."""
        if run.request.number_mode == 'cards':
            from .card_report import write_draft
            from .facts import Fact, FactBook

            async def ask(system, user):
                # 모의 F: D 문장을 그대로 옮긴다. 결론은 숫자 없는 고정 문장.
                if '[D 문장]' in user:
                    blocks = [user.split(f'[{name}]\n', 1)[1].split('\n\n', 1)[0] for name in ('C 문장', 'D 문장')]
                    return ' '.join(line.removeprefix('- ') for block in blocks for line in block.splitlines()
                                    if line != '- 없음')
                return '모의 결론입니다.'
            drafts = {}
            for t in run.request.targets:
                book = FactBook(t.key, [Fact.model_validate(f) for f in run.facts.get(t.key, [])])
                drafts[t.key], _ = await write_draft(ask, company=t.company, year=t.fiscal_year,
                    topics=run.plans[t.key]['subtopics'], statements=run.statements.get(t.key, []), book=book,
                    known={e['evidence_id'] for e in run.evidences.get(t.key, [])})
            return drafts
        return {t.key: f"# {t.company} 분석 보고서\n\n> MOCK: 실제 기업 분석이 아닌 합성 흐름 시연입니다.\n\n"
                + "\n\n".join(f"## {f['subtopic_id']}\n\n{f['summary']}" for f in run.findings.get(t.key, []))
                for t in run.request.targets}


class LiveBackend(MockBackend):
    """승인된 계획만 실제 SQL·검색 루프·검증 그래프·작성 노드로 전달한다."""
    def __init__(self):
        self.usage = {}
        self.data = {}
        self.registries = {}
        self.researchers = {}
        self.budget = None

    @asynccontextmanager
    async def session(self, run: OfficeRun, emit):
        """부서들이 동일한 예산과 준비 자료를 공유하고 모든 종료 경로에서 임시 색인을 닫는다."""
        from .agents import OfficeBudget
        remaining = max(0.01, run.request.max_execution_seconds - run.usage['execution_seconds'])
        self.budget = OfficeBudget(max_llm_calls=run.request.max_llm_calls,
                             max_total_tokens=run.request.max_total_tokens, max_seconds=remaining)
        self.budget.calls = run.usage['calls']
        self.budget.input_tokens = run.usage['input_tokens']
        self.budget.output_tokens = run.usage['output_tokens']
        from copy import deepcopy
        self.budget.by_role.update(deepcopy(run.usage.get('by_role', {})))
        self.emit = emit
        departments.runtime_for(self, run)
        async with AsyncExitStack() as stack:
            self.stack = stack
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='sai_office_')))
            try:
                yield self
            finally:
                self.usage = self.budget.summary()

    async def _select_scope_tools(self, run):
        """기존 Clarify 추출기로 한정한 조사 항목만 읽고 기업·연도·기준은 사람 입력을 유지한다."""
        from langchain_core.messages import HumanMessage, SystemMessage
        from fin_research.llm.router import get_llm_for_role
        from fin_research.llm.output_parser import ainvoke_structured
        from fin_research.research.nodes.common import load_prompt
        from fin_research.research.nodes.clarify import ClarifyExtraction
        extraction = await ainvoke_structured(get_llm_for_role('clarify', budget=self.budget),
            [SystemMessage(load_prompt('clarify')), HumanMessage(run.request.request)], ClarifyExtraction)
        return list(dict.fromkeys(extraction.only_subtopics))

    async def _plan_tools(self, run: OfficeRun) -> dict[str, dict]:
        """기존 Brief 노드로 계획만 생성하고 승인 전에는 goto 조사 명령을 실행하지 않는다."""
        from fin_research.research.graph import run_config
        from fin_research.research.nodes.brief import brief_node
        plans = {}
        for target in run.request.targets:
            # 구성원 회의와 보완 의견은 B의 역할 문맥으로 전달한다. 보고서의 관심 영역에는 원래 요청만 남긴다.
            result = await brief_node({'clarify': clarified(target, run.request.request,
                getattr(self, 'planning_material', {}).get('only_subtopics'))}, run_config(self.budget))
            plans[target.key] = result.update['brief'].model_dump(mode='json')
        return plans

    async def prepare(self, target: Target):
        """기존 데이터 준비 기능을 재사용하고 접수번호가 지정 기업의 공시인지 확인한다."""
        from fin_research.api.data_source import prepare_data
        from fin_research.ingestion.dart_client import DartClient
        if target.key in self.data:
            return self.data[target.key]
        client = DartClient.from_environment()
        reports = await asyncio.to_thread(client.search_business_reports, target.corp_code, target.fiscal_year,
                                          f'{target.fiscal_year+1}-01-01', f'{target.fiscal_year+1}-12-31')
        if target.rcept_no not in {r.rcept_no for r in reports}:
            raise ValueError('기업·사업연도에 속하지 않거나 확인되지 않은 접수번호입니다.')
        folder = self.root / target.key
        folder.mkdir()
        manager = prepare_data(target.company, resolved(target).target, client, folder,
                               on_state=lambda info: self.emit('data_preparation', target_key=target.key, data=info))
        data = await asyncio.to_thread(manager.__enter__)
        self.stack.push_async_callback(asyncio.to_thread, manager.__exit__, None, None, None)
        self.data[target.key] = data
        return data

    def config(self, run: OfficeRun, target: Target):
        """기업별 근거 장부와 실행 ID를 라운드 사이에 유지한다."""
        from fin_research.evidence.registry import EvidenceRegistry
        from fin_research.research.graph import run_config
        if target.key not in self.registries:
            registry = EvidenceRegistry()
            for item in run.evidences.get(target.key, []):
                assigned = registry.register(item)
                if assigned != item['evidence_id']:
                    raise ValueError('저장된 근거 번호와 재구성한 번호가 다릅니다.')
            self.registries[target.key] = registry
        return run_config(self.budget, self.registries[target.key], research_rcept_no=target.rcept_no,
                          research_session_id=f'{run.run_id}:{run.revision}:{target.key}')

    async def _collect_tools(self, run: OfficeRun, selected: dict[str, list[str]]) -> None:
        """상위 조직의 업무를 기존 다중 도구 Researcher에 전달하고 이전 검색 이력을 보존한다."""
        from fin_research.companies import use_run_companies
        from fin_research.research.nodes.researcher import make_loop_researcher
        from fin_research.research.state import Brief, Finding
        for target in run.request.targets:
            wanted = selected.get(target.key, [])
            if not wanted:
                continue
            data = await self.prepare(target)
            config = self.config(run, target)
            cards = run.request.number_mode == 'cards'
            if cards:
                from .card_collect import human_feedback, question_notes, register_cards
                issues = run.verification.issues if run.verification else []

                def card_inputs(topic_id, key=target.key):
                    # 질문은 그대로 두고, 사람 의견과 Guard 지적을 답변 프롬프트의 별도 칸으로 넘긴다.
                    from fin_research.llm.agent_scope import CURRENT_AGENT
                    if (CURRENT_AGENT.get().agent_id if CURRENT_AGENT.get() else None) != 'D':
                        return {}
                    return {'answer_format': 'cards', 'question_notes': question_notes(issues, key, topic_id),
                            'human_feedback': human_feedback(run.feedback), 'document_corrections': []}
            if target.key not in self.researchers:
                self.researchers[target.key] = make_loop_researcher(
                    search_tools=data.search_tools, account_tool=data.account_tool, source_format='xml',
                    xml_version=data.xml_version, questions_per_subtopic=run.request.questions_per_topic,
                    loop_rounds=run.request.loop_rounds,
                    progress=lambda message, key=target.key: self.emit('tool_progress', target_key=key, message=str(message)))
            researcher = self.researchers[target.key]
            # Guard ② 재시도 회차(이전 판정이 막음)는 지적받은 질문만 고친다. 새 질문은 고칠 기회가 없어 열지 않는다 (설계 18.3 안 A)
            repair_only = bool(run.guard_retries.get(f'r{run.revision}:collection') and run.verification
                               and any(i.severity == 'blocking' for i in run.verification.issues))
            brief = Brief.model_validate(run.plans[target.key])
            old = {f['subtopic_id']: Finding.model_validate(f) for f in run.findings.get(target.key, [])}
            with use_run_companies([resolved(target).company_config]):
                for topic in brief.subtopics:
                    if topic.id not in wanted:
                        continue
                    previous = old.get(topic.id)
                    retry = [q.retry_question or q.question for q in previous.question_results
                             if pending_question(q.model_dump(), 'document')] if previous else []
                    if retry:
                        topic = topic.model_copy(update={'questions': retry})
                    if run.feedback and not cards:
                        topic = topic.model_copy(update={'questions': [q + ' 추가 검토: ' + run.feedback[-1]
                                                                      for q in topic.questions]})
                    from fin_research.llm.agent_scope import CURRENT_AGENT
                    actor = CURRENT_AGENT.get().agent_id if CURRENT_AGENT.get() else None
                    self.emit('tool_task_started', actor=actor,
                              target_key=target.key, subtopic_id=topic.id)
                    out = await researcher({'subtopic': topic, 'brief': brief, 'round': run.research_round,
                                            'previous_finding': previous, 'task_kind': {'C': 'numeric', 'D': 'document'}.get(actor),
                                            'document_corrections':[{'text':i.location,'detail':i.detail} for i in (run.verification.issues if run.verification else [])
                                                if actor=='D' and i.code in CORRECTION_CODES and i.target_key==target.key and topic.id in i.subtopic_ids and i.location],
                                            'force_numeric': numeric_recheck(run, target.key, topic.id),
                                            'repair_only': repair_only,
                                            **(card_inputs(topic.id) if cards else {})}, config)
                    for finding in out['findings']:
                        old[finding.subtopic_id] = finding
                    self.emit('tool_task_completed', target_key=target.key, subtopic_id=topic.id)
            run.findings[target.key] = [f.model_dump(mode='json') for f in old.values()]
            run.evidences[target.key] = [e.model_dump(mode='json') for e in self.registries[target.key].values()]
            if cards:
                from .facts import chunk_loader
                local, shared = chunk_loader(target.key, self.root / target.key / 'data/processed/xml/dart'), chunk_loader(target.key)
                register_cards(run, target.key, lambda chunk_id: local(chunk_id) or shared(chunk_id))

    async def _verify_numbers(self, run: OfficeRun, *, final: bool) -> Verification:
        """수집 자료(Guard ②)와 초안(Guard ③)의 숫자가 인용 근거 원문이나 사실 장부에 있는지 대조한다.

        LLM 주장 추출·항목명 기반 DB 비교(fin_research.verify.graph)는 Office에서 쓰지 않는다.
        설계: docs/number_provenance_verification.md
        """
        from fin_research.tools.financial_expression import requirement_key
        from fin_research.tools.financial_models import FinancialContext
        from fin_research.verify.note_facts import extract_note_facts
        from .fact_ledger import build_fact_ledger
        from .number_provenance import collection_paragraphs, draft_paragraphs, verify_paragraphs
        result = Verification()
        for target in run.request.targets:
            data = await self.prepare(target)
            account_store=data.account_store.for_receipt(target.rcept_no) if hasattr(data.account_store,'for_receipt') else data.account_store
            ledger,ledger_issues=await asyncio.to_thread(build_fact_ledger,run,target,account_store)
            run.fact_ledger[target.key]=ledger
            result.issues.extend(ledger_issues)
            context=FinancialContext(company=target.company,corp_code=target.corp_code,year=target.fiscal_year,
                                      scope=target.scope,rcept_no=target.rcept_no)
            evidences = run.evidences.get(target.key, [])
            run.note_facts[target.key]=[f.model_dump(mode='json') for f in extract_note_facts(evidences,context)]
            if run.request.number_mode == 'cards':
                from .fact_checks import card_checks
                detail, issues = card_checks(run, target.key, ledger, final=final)
            else:
                paragraphs = (draft_paragraphs(run.drafts.get(target.key, '')) if final
                              else collection_paragraphs(run.findings.get(target.key, [])))
                detail, issues = verify_paragraphs(paragraphs, evidences, ledger, target.key)
            detail['fact_ledger']=ledger
            detail['note_facts']=run.note_facts[target.key]
            result.details[target.key] = detail
            result.issues.extend(issues)
            # 필수 검증 항목은 C가 DB·공통 공식으로 대조한 사실 장부에 있어야 한다.
            verified={requirement_key(f['label']) for f in ledger}
            for item in run.request.required_verification_items:
                if requirement_key(item) not in verified:
                    result.issues.append(Issue(code='required_verification_missing',detail=f'필수 항목 {item}의 검증을 완료하지 못했습니다.',
                        target_key=target.key,subject=item,category='missing_data',severity='blocking'))
        result.issues.append(Issue(code='semantic_review_required',
            detail='숫자가 출처에 있는지는 확인했지만, 숫자의 의미와 원인 해석이 근거에 의해 충분히 뒷받침되는지는 사람의 검토가 필요합니다.'))
        return result

    async def _write_tools(self, run: OfficeRun) -> dict[str, str]:
        """조사 결과와 독자용 한계로 기존 목차·작성 노드를 호출한다.

        검증 이슈의 설명 문장은 보고서에 넣지 않는다. 검증 결과는 run.verification에 남아 사람 A가 승인 화면에서 본다.
        (검증 문장 속 계산 숫자·Guard 오류 문장이 보고서로 들어가 다시 막히던 문제)
        Guard ③에서 출처에 없다고 막힌 문장은 '고칠 문장'으로 따로 넘기고, 재작성 뒤에도 남으면 코드가 지운다.
        """
        from fin_research.research.nodes.outline import build_outline
        from fin_research.research.nodes.writer import writer_node
        from fin_research.research.state import Brief, Finding
        from .number_provenance import drop_flagged_sentences, reader_limitations, report_corrections, report_review_notes
        if run.request.number_mode == 'cards':
            return await self._write_cards(run)
        reports = {}
        for target in run.request.targets:
            findings = [Finding.model_validate(f) for f in run.findings.get(target.key, [])]
            findings = [f.model_copy(update={'limitations': reader_limitations(f.limitations)}) for f in findings]
            issues = run.verification.issues if run.verification else []
            corrections = report_corrections(issues, target.key)
            state = {'request': run.request.request, 'brief': Brief.model_validate(run.plans[target.key]), 'findings': findings,
                     'corrections': corrections, 'review_notes': report_review_notes(issues, target.key)}
            state['fact_ledger']=run.fact_ledger.get(target.key,[])
            state['outline'] = build_outline(state)
            from fin_research.companies import use_run_companies
            with use_run_companies([resolved(target).company_config]):
                result = await writer_node(state, self.config(run, target))
            report, removed = drop_flagged_sentences(result.update['report'], corrections)
            if removed:
                self.emit('tool_progress', target_key=target.key,
                          message=f'출처에 없는 숫자가 든 문장 {len(removed)}개를 보고서에서 지웠습니다.')
            reports[target.key] = report
        return reports

    async def _write_cards(self, run: OfficeRun) -> dict[str, str]:
        """사실 카드 경로: F가 카드 번호로 쓴 초안. 숫자·근거 표시는 assemble 때 코드가 한다."""
        from langchain_core.messages import HumanMessage, SystemMessage
        from fin_research.llm.client import message_text
        from fin_research.llm.router import get_llm_for_role
        from .card_report import CONCLUSION, ledger_statements, retry_notes, write_draft
        from .facts import Fact, FactBook
        llm = get_llm_for_role('writer', budget=self.budget)

        async def ask(system: str, user: str) -> str:
            return message_text(await llm.ainvoke([SystemMessage(system), HumanMessage(user)]))
        issues = run.verification.issues if run.verification else []
        drafts = {}
        for target in run.request.targets:
            book = FactBook(target.key, [Fact.model_validate(f) for f in run.facts.get(target.key, [])])
            draft, warnings = await write_draft(
                ask, company=target.company, year=target.fiscal_year, topics=run.plans[target.key]['subtopics'],
                statements=run.statements.get(target.key, []), book=book,
                c_statements=ledger_statements(run.fact_ledger.get(target.key, []), book),
                known={e['evidence_id'] for e in run.evidences.get(target.key, [])},
                notes=retry_notes(issues, target.key,
                                  [t['title'] for t in run.plans[target.key]['subtopics']] + [CONCLUSION]))
            for warning in warnings:
                self.emit('tool_progress', target_key=target.key, message=f'F 작성: {warning}')
            run.facts[target.key] = [f.model_dump(mode='json') for f in book.facts]   # C 문장이 쓴 카드도 저장
            drafts[target.key] = draft
        return drafts


def make_backend(mode: str):
    """실제 실행은 live를 명시했을 때만 선택한다."""
    return LiveBackend() if mode == 'live' else MockBackend()
