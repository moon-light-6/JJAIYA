"""공통 부서 계약을 실제 DeepResearch와 무과금 모의 실행에 연결한다."""
from __future__ import annotations
from .feedback import human_feedback, automatic_feedback

import asyncio
import json
import re
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from .models import Issue, OfficeRun, Target, Verification
from . import departments
from .retry_policy import numeric_recheck, pending_question


def narrative_only(report: str) -> str:
    """코드가 만든 표·약정 문장은 별도 장부로 검증하므로 LLM 주장 추출 입력에서 뺀다."""
    from fin_research.research.nodes.writer import STATEMENTS_TITLE
    from .fact_ledger import COVENANT_PREFIX
    from .report_additions import CAPEX_TITLE
    code_sections = (f'## {STATEMENTS_TITLE}', '## 검증된 수치 장부', f'## {CAPEX_TITLE}')
    kept, skipping = [], False
    for line in report.splitlines():
        if line.startswith('## '):
            skipping = line.strip() in code_sections
        if not skipping and not line.startswith(COVENANT_PREFIX):
            kept.append(line)
    return '\n'.join(kept)


REPORT_NOTE_POINTER = "자동 검증에서 확인이 필요한 항목이 더 있습니다. 보고서 끝의 '검증 결과와 한계'를 참고하세요."


def report_notes(issues, subtopic_id):
    """내부 검증 기록은 본문에 복사하지 않고, 해당 절에는 안내문만 남긴다."""
    mine = any(issue.found_in != 'agent_statement'
               and (not issue.subtopic_ids or subtopic_id in issue.subtopic_ids)
               for issue in issues)
    return [REPORT_NOTE_POINTER] if mine else []


def only_in_research_memo(quote: str, report: str) -> bool:
    body, memo, in_memo = [], [], False
    for line in report.splitlines():
        if line.startswith('## '):
            in_memo = False
        elif line.startswith(('확인하지 못한 내용:', '확보한 공시 근거로 이 항목을 확인하지 못했습니다')):
            in_memo = True
        (memo if in_memo else body).append(line)
    compact = ''.join(quote.split())
    return bool(compact) and compact in ''.join(''.join(memo).split()) and compact not in ''.join(''.join(body).split())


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


def filing_access(data, target: Target):
    """승인한 공시에 묶인 계정 저장소와 조회 기준을 만든다."""
    from fin_research.tools.financial_models import FinancialContext
    store = data.account_store
    if hasattr(store, 'for_receipt'):
        store = store.for_receipt(target.rcept_no)
    return store, FinancialContext(company=target.company, corp_code=target.corp_code,
                                   year=target.fiscal_year, scope=target.scope, rcept_no=target.rcept_no)


def collection_text(run: OfficeRun, target: Target) -> str:
    """보고서 작성 전에 수집된 설명·숫자를 검증할 자료 묶음으로 만든다."""
    lines = [f"# {target.company} {target.fiscal_year}년 {'연결' if target.scope == 'consolidated' else '별도'} 조사 자료"]
    for finding in run.findings.get(target.key, []):
        lines += [f"## {finding['subtopic_id']}", finding['summary']]
        for question in finding.get('question_results', []):
            for number in question.get('numbers', []):
                lines.append(f"{number['metric']}: {number['value']} {number['unit']}")
    return "\n\n".join(lines)


def verdict_topics(detail, verdict, findings):
    """주장 항목을 조사 숫자와 매칭해 한 숫자의 오류가 네 주제 전체 재조사를 유발하지 않게 한다."""
    from fin_research.verify.accounts import find_alias, normalize_name
    claim = next((c for c in detail.get('claims', []) if c.get('id') == verdict.get('claim_id')), {})
    from fin_research.tools.financial_expression import resolve_expression
    base=resolve_expression(claim.get('item',''),claim.get('operation','level'),claim.get('base_item'),claim.get('value_kind','level')).item
    item = normalize_name(base)
    alias = find_alias(base)
    metric = ('operating_profit' if alias.key == 'operating_income' else alias.key) if alias else {
        'roe':'roe', '자기자본이익률':'roe', '자기자본수익률':'roe', '부채비율':'debt_ratio',
        '유동비율':'current_ratio', '영업이익률':'operating_margin'}.get(item)
    return [f['subtopic_id'] for f in findings if (claim.get('text') and claim['text'] in f.get('summary','')) or
            (metric and any(n.get('metric') == metric for q in f.get('question_results', []) for n in q.get('numbers', [])))]


class MockBackend:
    """실제 기업 수치 대신 합성 근거로 승인·전달·재조사 흐름만 검증한다."""
    def __init__(self):
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        self.emit = lambda *_args, **_kwargs: None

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

    async def revise(self, run, verification):
        """보고서 Guard 통과 뒤의 사후 수정 지점. 초안이 바뀌면 service.recheck가 report_revision으로 재검증한다.

        통합 브랜치는 문장별 근거 확인(report_checks) 기반 사후 수정을 제거하고, 보고서 Guard 실패 시
        F 재작성(guarded 재시도)으로 고친다. 그래서 기본 구현은 초안을 바꾸지 않으며 재검증은 생략 기록만 남긴다.
        """
        return None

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

    async def _allocate_budget_tools(self, run, plans):
        """모의 B도 실제 계획의 조회·문서 질문 수에 따라 배분 계약을 생성한다."""
        from .token_budget import workload_plan
        from .token_budget import NEW_RUN_TOKEN_LIMIT
        return workload_plan(min(run.request.max_total_tokens, NEW_RUN_TOKEN_LIMIT), plans)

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
                evidence[eid] = {"evidence_id": eid, "source_file": f"mock://{target.key}",
                                 "chunk_id": topic['id'], "text": text, "source_format": "mock"}
                # 모의 실행도 C의 숫자 업무 뒤에는 D가 처리할 미완료 설명 질문을 남긴다.
                questions = [QuestionFinding(question=q, status='insufficient_evidence' if actor == 'C' else 'draft',
                    summary='' if actor == 'C' else text, retryable=actor == 'C') for q in topic.get('questions', [])]
                finding = Finding(subtopic_id=topic['id'], status="partial" if actor == 'C' and questions else "draft", summary=f"{text} [{eid}]",
                                  evidence_ids=[eid], sources=[EvidenceRef(id=eid, source_file=f"mock://{target.key}",
                                  chunk_id=topic['id'], quote=text)], round=run.research_round,
                                  question_results=questions, retryable=actor == 'C')
                old[topic['id']] = finding.model_dump(mode="json")
                run.findings[target.key] = list(old.values())
                run.evidences[target.key] = list(evidence.values())
                self.emit('tool_task_completed', target_key=target.key, subtopic_id=topic['id'], checkpoint=True)

    async def _verify_numbers(self, run: OfficeRun, *, final: bool) -> Verification:
        """실제 정확도를 주장하지 않고 모의 검증임을 명시한다."""
        return Verification(details={"mode": "mock", "stage": "report" if final else "collection",
                                     "note": "합성 흐름 검증이며 실제 수치·모델 성능 평가가 아님"})

    async def _capex_table(self, run: OfficeRun, target) -> str:
        from .report_additions import asks_capex, capex_rows, capex_section
        if not asks_capex(run.request.request):
            return ''
        store, context = filing_access(await self.prepare(target), target)
        return capex_section(await asyncio.to_thread(capex_rows, store, context), context)

    async def _write_tools(self, run: OfficeRun) -> dict[str, str]:
        """승인 전 산출물은 모의 표시와 근거를 포함한 초안으로 만든다."""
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
        remaining = max(0.01, run.limit('max_execution_seconds') - run.usage['execution_seconds'])
        self.budget = OfficeBudget(max_llm_calls=run.limit('max_llm_calls'),
                             max_total_tokens=run.limit('max_total_tokens'), max_seconds=remaining,
                             plan=run.token_budget,
                             on_change=lambda snapshot: emit('token_budget_updated', usage_snapshot=snapshot),
                             on_transfer=lambda event: emit('contingency_'+event['action'],**event))
        self.budget.restore(run.usage)
        self.emit = emit
        departments.runtime_for(self, run)
        async with AsyncExitStack() as stack:
            self.stack = stack
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='sai_office_')))
            try:
                yield self
            finally:
                self.budget.close()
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

    async def _allocate_budget_tools(self, run, plans):
        """B가 조회·원문 질문의 양과 이미 사용한 예산을 보고 구조화 배분안을 제안한다."""
        from langchain_core.messages import HumanMessage
        from fin_research.llm.router import get_llm_for_role
        from fin_research.llm.output_parser import ainvoke_structured
        from .models import TokenBudgetPlan
        from fin_research.llm.output_parser import OutputParseError
        if run.token_budget is None:
            return await super()._allocate_budget_tools(run, plans)
        extra_rule = ('80만 실행은 기존 60만 배분에서 E에게만 20만을 추가한다. '
                      'B 7만, C 6만, D 9만, E 47만, F 8만, 공통 예비분 3만을 유지한다. '
                      if run.request.max_total_tokens==800000 else
                      '50만을 초과한 증액분은 기존 E 17만에 더하고 공통 예비분 3만을 유지한다. '
                      if run.request.max_total_tokens>500000 else '')
        try:
            return await ainvoke_structured(get_llm_for_role('office_agent', budget=self.budget),
              [HumanMessage('너는 B 계획 담당자다. 제공된 조사 계획의 업무량에 따라 B·C·D·E·F 예산을 배분하라. '
                '배분액+공통 예비분 합계는 요청 총액과 같아야 한다. E 최종 검증에 최소 총액 20%를 '
                'E 배정액 안에서 확보하라. 이미 사용한 토큰과 E의 계획·수집 검토 비용도 감안한다. '
                +extra_rule+'proposed_by는 B로 하고 각 배분 이유를 적는다. 사람의 승인을 대신하지 않는다.')],
              TokenBudgetPlan, max_retries=1)
        except OutputParseError:
            from .token_budget import BudgetPlanError
            raise BudgetPlanError('예산 JSON의 다섯 담당자·총액 합계·E 최종 검증 예약 조건을 맞춰 다시 제안하세요.') from None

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
        # 조사기가 마지막 라운드를 Office의 조사 라운드 한도와 같게 판단하게 한다(budget.yaml 값과 어긋나지 않게).
        return run_config(self.budget, self.registries[target.key], research_rcept_no=target.rcept_no,
                          research_session_id=f'{run.run_id}:{run.revision}:{target.key}',
                          max_rounds=run.request.max_research_rounds)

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
            if target.key not in self.researchers:
                self.researchers[target.key] = make_loop_researcher(
                    search_tools=data.search_tools, account_tool=data.account_tool, source_format='xml',
                    xml_version=data.xml_version, **researcher_options(run),
                    progress=lambda message, key=target.key: self.emit('tool_progress', target_key=key, message=str(message)))
            researcher = self.researchers[target.key]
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
                    if human_feedback(run):
                        topic = topic.model_copy(update={'questions': [q + ' 추가 검토: ' + human_feedback(run)[-1]
                                                                      for q in topic.questions]})
                    from fin_research.llm.agent_scope import CURRENT_AGENT
                    actor = CURRENT_AGENT.get().agent_id if CURRENT_AGENT.get() else None
                    from .corrections import pending_for
                    corrections = [t['issue'] for t in pending_for(run, actor, 'collection')
                        if (not t['issue']['target_key'] or t['issue']['target_key']==target.key)
                        and (not t['issue']['subtopic_ids'] or topic.id in t['issue']['subtopic_ids'])]
                    self.emit('tool_task_started', actor=actor,
                              target_key=target.key, subtopic_id=topic.id)
                    def save_question_checkpoint(finding):
                        old[finding.subtopic_id] = finding
                        run.findings[target.key] = [f.model_dump(mode='json') for f in old.values()]
                        run.evidences[target.key] = [e.model_dump(mode='json') for e in self.registries[target.key].values()]
                        self.emit('checkpoint_saved', unit='research_question', target_key=target.key,
                                  subtopic_id=topic.id,
                                  completed_questions=[q.question for q in finding.question_results if q.status == 'draft'])
                    out = await researcher({'subtopic': topic, 'brief': brief, 'round': run.research_round,
                                            'previous_finding': previous, 'task_kind': {'C': 'numeric', 'D': 'document'}.get(actor),
                                            'checkpoint': save_question_checkpoint,
                                            'document_corrections':[{'text':i['location'],'detail':i['detail']} for i in corrections if actor=='D' and i['location']],
                                            'force_numeric': numeric_recheck(run, target.key, topic.id)}, config)
                    for finding in out['findings']:
                        old[finding.subtopic_id] = finding
                    run.findings[target.key] = [f.model_dump(mode='json') for f in old.values()]
                    run.evidences[target.key] = [e.model_dump(mode='json') for e in self.registries[target.key].values()]
                    self.emit('tool_task_completed', target_key=target.key, subtopic_id=topic.id,
                              finding_ids=[f.subtopic_id for f in out['findings']], checkpoint=True)

    async def _verify_numbers(self, run: OfficeRun, *, final: bool) -> Verification:
        """수집 자료와 작성 후 초안을 기존 주장 추출·DB 비교 그래프로 각각 검사한다."""
        from fin_research.companies import use_run_companies
        from fin_research.api.research_service import report_pages, to_plain, unchecked_metrics
        from fin_research.verify.graph import build_graph, run_config
        from fin_research.research.state import Finding
        result = Verification()
        for target in run.request.targets:
            data = await self.prepare(target)
            from .fact_ledger import build_fact_ledger
            from fin_research.verify.note_facts import extract_note_facts
            from fin_research.tools.financial_models import FinancialContext
            account_store=data.account_store.for_receipt(target.rcept_no) if hasattr(data.account_store,'for_receipt') else data.account_store
            ledger,ledger_issues=await asyncio.to_thread(build_fact_ledger,run,target,account_store)
            run.fact_ledger[target.key]=ledger
            result.issues.extend(ledger_issues)
            context=FinancialContext(company=target.company,corp_code=target.corp_code,year=target.fiscal_year,
                                      scope=target.scope,rcept_no=target.rcept_no)
            run.note_facts[target.key]=[f.model_dump(mode='json') for f in extract_note_facts(run.evidences.get(target.key,[]),context)]
            from .verification_efficiency import collection_narrative
            text = run.drafts.get(target.key, '') if final else collection_narrative(run,target)
            checked_sections = []
            if final:
                from .report_parts import verification_report
                text, checked_sections = verification_report(run,target)
            structured_count = sum(len(q.get('numbers',[])) for f in run.findings.get(target.key,[])
                                   for q in f.get('question_results',[]))
            if not final and not text.strip() and not structured_count:
                # 구조화 수치가 없는 과거 입력·빈 입력은 기존 그래프의 대상·기업 검사를 유지한다.
                text = collection_text(run,target)
            path = self.root / target.key / ('draft_pages.json' if final else 'finding_pages.json')
            path.write_text(json.dumps({'pages': report_pages(text)}, ensure_ascii=False), encoding='utf-8')
            if text.strip():
                with use_run_companies([resolved(target).company_config]):
                    raw = await build_graph().ainvoke({'pdf_path': str(path), 'company': target.company},
                          run_config(self.budget, account_store=account_store, claim_model_key='small',
                                     extraction_cache=run.verification_cache,
                                     extraction_lineage=run.evidences.get(target.key,[]),
                                     extraction_context=target.model_dump(mode='json'),
                                     note_facts=run.note_facts[target.key],
                                     source_evidences=run.evidences.get(target.key, [])))
            else:
                # 수치는 E 단계에서 이미 DB와 대조했다. 설명이 없으면 중복 추출만 생략한다.
                raw = {'corp_code':target.corp_code,'fiscal_year':target.fiscal_year,'rcept_no':target.rcept_no,
                       'claims':[],'verdicts':[],'errors':[],'warnings':[],'coverage':{'selected':0}}
            if (raw.get('corp_code'), raw.get('fiscal_year'), raw.get('rcept_no')) != (
                    target.corp_code, target.fiscal_year, target.rcept_no):
                raise ValueError('검증 결과의 기업·기간·공시가 승인 범위와 다릅니다.')
            detail = to_plain(raw)
            detail['code_verified_sections'] = checked_sections
            from fin_research.verify.diagnostics import split_diagnostics
            detail['errors'],detail['warnings']=split_diagnostics(detail.get('errors',[]),detail.get('warnings',[]))
            detail['fact_ledger']=ledger
            detail['structured_verification'] = {'method':'independent_db_and_formula',
                'input_count':structured_count,
                'verified_unique_facts':len(ledger),'issue_count':len(ledger_issues),
                'narrative_extraction_skipped':not bool(text.strip())}
            detail['note_facts']=run.note_facts[target.key]
            result.details[target.key] = detail
            for verdict in detail.get('verdicts') or []:
                label = verdict['label']
                if label != 'match':
                    claim=next((c for c in detail.get('claims',[]) if c['id']==verdict['claim_id']),{})
                    category=verdict.get('reason_code')
                    from fin_research.tools.financial_expression import resolve_expression,expression_label
                    subject=expression_label(resolve_expression(claim.get('item',''),claim.get('operation','level'),claim.get('base_item'),claim.get('value_kind','level')))
                    category='actual_error' if label=='mismatch' else category if category in ('missing_data','unsupported','unclear_basis') else ('missing_data' if label=='not_found' else 'unsupported')
                    result.issues.append(Issue(code=f'verdict_{label}', detail=verdict.get('explanation', label),
                          severity='blocking' if label == 'mismatch' else 'warning', target_key=target.key,
                          category=category,subject=subject,location=claim.get('text',''),
                          subtopic_ids=verdict_topics(detail, verdict, run.findings.get(target.key, [])) if label == 'mismatch' else [],
                          retryable=label == 'mismatch'))
            from fin_research.tools.financial_expression import requirement_key
            matched={requirement_key(c['item'],c.get('operation','level'),c.get('base_item'),c.get('value_kind','level')) for c in detail.get('claims',[])
                     if any(v['claim_id']==c['id'] and v['label']=='match' for v in detail.get('verdicts',[]))}
            matched.update(requirement_key(f['label']) for f in ledger)
            for item in run.request.required_verification_items:
                if requirement_key(item) not in matched:
                    result.issues.append(Issue(code='required_verification_missing',detail=f'필수 항목 {item}의 검증을 완료하지 못했습니다.',
                        target_key=target.key,subject=item,category='missing_data',severity='blocking'))
            if detail.get('errors'):
                result.issues.append(Issue(code='verification_error', detail='주장 추출·검증 중 오류가 남아 있습니다.',
                                          severity='blocking', target_key=target.key))
            if detail.get('warnings'):
                result.issues.append(Issue(code='verification_scope_partial',detail=' / '.join(detail['warnings']),
                    category='review_required',target_key=target.key))
            if not detail.get('verdicts') and not ledger:
                result.issues.append(Issue(code='no_numeric_verdict', detail='수치 검증 결과가 없습니다.', target_key=target.key))
            # 직접 검증한 사실은 LLM의 주장 개수 제한 때문에 미검증으로 되돌리지 않는다.
            checked=list(detail.get('claims') or [])+[{'item':f['label']} for f in ledger]
            missing = unchecked_metrics([Finding.model_validate(f) for f in run.findings.get(target.key, [])],text,checked)
            if missing:
                result.issues.append(Issue(code='claims_incomplete', detail='검증에서 빠진 지표: ' + ', '.join(missing),
                                          target_key=target.key))
        result.issues.append(Issue(code='semantic_review_required',
            detail='수치·근거 연결 검사는 수행했지만, 원인 해석과 문장이 근거에 의해 충분히 뒷받침되는지는 사람의 검토가 필요합니다.'))
        return result

    async def _write_tools(self, run: OfficeRun) -> dict[str, str]:
        """검증 결과와 한계를 입력에 포함해 기존 목차·작성 노드를 호출한다."""
        from fin_research.research.nodes.outline import build_outline
        from fin_research.research.nodes.writer import writer_node
        from fin_research.research.state import Brief, Finding
        reports = {}
        for target in run.request.targets:
            findings = [Finding.model_validate(f) for f in run.findings.get(target.key, [])]
            from .report_format import is_format_issue,affected_sections
            blockers=[i for i in (run.verification.issues if run.verification else []) if i.severity=='blocking']
            format_only=bool(run.guard_retries.get(f'r{run.revision}:report') and blockers and all(is_format_issue(i) for i in blockers))
            writing_issues=run.verification.issues if run.verification else []
            if format_only:
                # 형식 문제로 돌아온 경우 최초 작성 때의 조사 경고를 유지해 미변경 절의 캐시를 보존한다.
                previous=next((h for h in reversed(run.verification_history) if h.get('stage')=='collection'),None)
                if previous:writing_issues=[Issue.model_validate(i) for i in previous.get('issues',[])]
            # 지난 검사 전체를 각 절에 반복 복사하지 않는다. 현재 주제의 보완 사항만 전달한다.
            issues = [i for i in writing_issues
                      if (not i.target_key or i.target_key == target.key) and not is_format_issue(i)]
            # 검사 의견을 Finding.limitations에 섞으면 확정 수치로 재추출될 수 있다.
            # 실제 조사 한계는 유지하고, 검사 지시는 별도 입력·별도 표시로 전달한다.
            review_notes = list(dict.fromkeys(
                f'{i.subject or i.code}: {i.detail}' for i in issues))
            run.report_verification_notes[target.key] = review_notes
            state = {'request': run.request.request, 'brief': Brief.model_validate(run.plans[target.key]), 'findings': findings}
            state['fact_ledger']=run.fact_ledger.get(target.key,[])
            state['outline'] = build_outline(state)
            writer_config = self.config(run,target)
            from .verification_efficiency import fingerprint
            writer_config['configurable']['writer_cache'] = run.verification_cache
            writer_config['configurable']['writer_review_corrections'] = {
                f.subtopic_id: [f'{i.subject or i.code}: {i.detail}' for i in issues
                    if not i.subtopic_ids or f.subtopic_id in i.subtopic_ids] for f in findings}
            target_errors=[i for i in blockers if not i.target_key or i.target_key==target.key]
            writer_config['configurable']['writer_format_corrections'] = {
                title:[i.detail for i in target_errors] for title in affected_sections(
                    run.drafts.get(target.key,''),target_errors,state['outline'])} if format_only else {}
            writer_config['configurable']['writer_cache_context'] = {
                'target':target.model_dump(mode='json'),'request':run.request.request,
                'human_feedback':human_feedback(run),
                'required_verification_items':run.request.required_verification_items,
                'required_research_topics':run.request.required_research_topics}
            writer_config['configurable']['writer_cache_lineage'] = [
                {'evidence_id':e['evidence_id'],'fingerprint':fingerprint(e)} for e in run.evidences.get(target.key,[])]
            from fin_research.companies import use_run_companies
            with use_run_companies([resolved(target).company_config]):
                result = await writer_node(state, writer_config)
            from .verification_notes import render_notes
            reports[target.key] = result.update['report'] + '\n' + render_notes(review_notes)
        return reports


def researcher_options(run: OfficeRun) -> dict:
    """Office 요청의 조사 설정을 조사기 설정으로 옮긴다. 라운드 한도는 config()의 max_rounds로 따로 전달한다."""
    return {'questions_per_subtopic': run.request.questions_per_topic, 'loop_rounds': run.request.loop_rounds,
            'final_round_limit': run.request.final_round_limit}


def make_backend(mode: str):
    """실제 실행은 live를 명시했을 때만 선택한다."""
    return LiveBackend() if mode == 'live' else MockBackend()
