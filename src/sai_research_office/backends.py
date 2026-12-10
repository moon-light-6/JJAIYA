"""공통 부서 계약을 실제 DeepResearch와 무과금 모의 실행에 연결한다."""
from __future__ import annotations

import asyncio
import json
import re
import tempfile
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from .models import Issue, OfficeRun, Target, Verification


def clarified(target: Target, request: str):
    """승인 화면의 명시적인 조건으로 기존 Research 입력을 만든다."""
    from fin_research.research.state import ClarifyResult
    return ClarifyResult(need_clarification=False, company=target.company, corp_code=target.corp_code,
                         years=[target.fiscal_year], scope=target.scope, focus=[request])


def resolved(target: Target):
    """기존 데이터 준비 코드와 동일한 대상 자료형을 사용한다."""
    from fin_research.api.company_resolver import ResolvedRequest
    from fin_research.retrieval.search_target import SearchTarget
    return ResolvedRequest(target.company, "", SearchTarget(target.corp_code, target.fiscal_year,
                          target.scope, target.rcept_no), "사용자 지정 사업보고서", "사람이 확인한 조사 범위")


def collection_text(run: OfficeRun, target: Target) -> str:
    """보고서 작성 전에 수집된 설명·숫자를 검증할 자료 묶음으로 만든다."""
    lines = [f"# {target.company} {target.fiscal_year}년 {'연결' if target.scope == 'consolidated' else '별도'} 조사 자료"]
    for finding in run.findings.get(target.key, []):
        lines += [f"## {finding['subtopic_id']}", finding['summary']]
        for question in finding.get('question_results', []):
            for number in question.get('numbers', []):
                lines.append(f"{number['metric']}: {number['value']} {number['unit']}")
    return "\n\n".join(lines)


class MockBackend:
    """실제 기업 수치 대신 합성 근거로 승인·전달·재조사 흐름만 검증한다."""
    def __init__(self):
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    @asynccontextmanager
    async def session(self, run: OfficeRun, emit):
        """모의 실행은 네트워크·API 키·실제 데이터 저장소에 접근하지 않는다."""
        yield self

    async def plan(self, run: OfficeRun) -> dict[str, dict]:
        """기존 템플릿 조립기를 재사용해 승인 가능한 조사 계획을 만든다."""
        from fin_research.research.nodes.brief import build_brief, load_template
        return {t.key: build_brief(None, clarified(t, run.request.request), load_template()).model_dump(mode="json")
                for t in run.request.targets}

    async def collect(self, run: OfficeRun, selected: dict[str, list[str]]) -> None:
        """일부 과제를 재수집할 때도 나머지 결과와 근거 ID는 유지한다."""
        from fin_research.research.state import EvidenceRef, Finding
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
                finding = Finding(subtopic_id=topic['id'], status="draft", summary=f"{text} [{eid}]",
                                  evidence_ids=[eid], sources=[EvidenceRef(id=eid, source_file=f"mock://{target.key}",
                                  chunk_id=topic['id'], quote=text)], round=run.research_round)
                old[topic['id']] = finding.model_dump(mode="json")
            run.findings[target.key] = list(old.values())
            run.evidences[target.key] = list(evidence.values())

    async def verify(self, run: OfficeRun, *, final: bool) -> Verification:
        """실제 정확도를 주장하지 않고 모의 검증임을 명시한다."""
        return Verification(details={"mode": "mock", "stage": "report" if final else "collection",
                                     "note": "합성 흐름 검증이며 실제 수치·모델 성능 평가가 아님"})

    async def write(self, run: OfficeRun) -> dict[str, str]:
        """승인 전 산출물은 모의 표시와 근거를 포함한 초안으로 만든다."""
        return {t.key: f"# {t.company} 분석 보고서\n\n> MOCK: 실제 기업 분석이 아닌 합성 흐름 시연입니다.\n\n"
                + "\n\n".join(f"## {f['subtopic_id']}\n\n{f['summary']}" for f in run.findings.get(t.key, []))
                for t in run.request.targets}


class LiveBackend:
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
        from fin_research.llm.budget import Budget
        remaining = max(0.01, run.request.max_execution_seconds - run.usage['execution_seconds'])
        self.budget = Budget(max_llm_calls=run.request.max_llm_calls,
                             max_total_tokens=run.request.max_total_tokens, max_seconds=remaining)
        self.budget.calls = run.usage['calls']
        self.budget.input_tokens = run.usage['input_tokens']
        self.budget.output_tokens = run.usage['output_tokens']
        self.emit = emit
        async with AsyncExitStack() as stack:
            self.stack = stack
            self.root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='sai_office_')))
            try:
                yield self
            finally:
                self.usage = self.budget.summary()

    async def plan(self, run: OfficeRun) -> dict[str, dict]:
        """기존 Brief 노드로 계획만 생성하고 승인 전에는 goto 조사 명령을 실행하지 않는다."""
        from fin_research.research.graph import run_config
        from fin_research.research.nodes.brief import brief_node
        plans = {}
        for target in run.request.targets:
            result = await brief_node({'clarify': clarified(target, run.request.request + '\n' + '\n'.join(run.feedback))},
                                      run_config(self.budget))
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

    async def collect(self, run: OfficeRun, selected: dict[str, list[str]]) -> None:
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
                    xml_version=data.xml_version, questions_per_subtopic=run.request.questions_per_topic,
                    loop_rounds=run.request.loop_rounds,
                    progress=lambda message: self.emit('tool_progress', target_key=target.key, message=str(message)))
            researcher = self.researchers[target.key]
            brief = Brief.model_validate(run.plans[target.key])
            old = {f['subtopic_id']: Finding.model_validate(f) for f in run.findings.get(target.key, [])}
            with use_run_companies([resolved(target).company_config]):
                for topic in brief.subtopics:
                    if topic.id not in wanted:
                        continue
                    previous = old.get(topic.id)
                    retry = [q.retry_question or q.question for q in previous.question_results
                             if q.status != 'draft' and q.retryable] if previous else []
                    if retry:
                        topic = topic.model_copy(update={'questions': retry})
                    if run.feedback:
                        topic = topic.model_copy(update={'questions': [q + ' 추가 검토: ' + run.feedback[-1]
                                                                      for q in topic.questions]})
                    self.emit('tool_task_started', actor='H' if brief.subtopics.index(next(t for t in brief.subtopics if t.id == topic.id)) % 2 == 0 else 'I',
                              target_key=target.key, subtopic_id=topic.id)
                    out = await researcher({'subtopic': topic, 'brief': brief, 'round': run.research_round,
                                            'previous_finding': previous}, config)
                    for finding in out['findings']:
                        old[finding.subtopic_id] = finding
                    self.emit('tool_task_completed', target_key=target.key, subtopic_id=topic.id)
            run.findings[target.key] = [f.model_dump(mode='json') for f in old.values()]
            run.evidences[target.key] = [e.model_dump(mode='json') for e in self.registries[target.key].values()]

    async def verify(self, run: OfficeRun, *, final: bool) -> Verification:
        """수집 자료와 작성 후 초안을 기존 주장 추출·DB 비교 그래프로 각각 검사한다."""
        from fin_research.companies import use_run_companies
        from fin_research.api.research_service import report_pages, to_plain, unchecked_metrics
        from fin_research.verify.graph import build_graph, run_config
        from fin_research.research.state import Finding
        result = Verification()
        for target in run.request.targets:
            data = await self.prepare(target)
            text = run.drafts.get(target.key, '') if final else collection_text(run, target)
            path = self.root / target.key / ('draft_pages.json' if final else 'finding_pages.json')
            path.write_text(json.dumps({'pages': report_pages(text)}, ensure_ascii=False), encoding='utf-8')
            with use_run_companies([resolved(target).company_config]):
                raw = await build_graph().ainvoke({'pdf_path': str(path), 'company': target.company},
                      run_config(self.budget, account_store=data.account_store, claim_model_key='small'))
            if (raw.get('corp_code'), raw.get('fiscal_year'), raw.get('rcept_no')) != (
                    target.corp_code, target.fiscal_year, target.rcept_no):
                raise ValueError('검증 결과의 기업·기간·공시가 승인 범위와 다릅니다.')
            detail = to_plain(raw)
            result.details[target.key] = detail
            topics = [f['subtopic_id'] for f in run.findings.get(target.key, [])]
            for verdict in detail.get('verdicts') or []:
                label = verdict['label']
                if label != 'match':
                    result.issues.append(Issue(code=f'verdict_{label}', detail=verdict.get('explanation', label),
                          severity='blocking' if label == 'mismatch' else 'warning', target_key=target.key,
                          subtopic_ids=topics, retryable=True))
            if detail.get('errors'):
                result.issues.append(Issue(code='verification_error', detail='주장 추출·검증 중 오류가 남아 있습니다.',
                                          severity='blocking', target_key=target.key))
            if not detail.get('verdicts'):
                result.issues.append(Issue(code='no_numeric_verdict', detail='수치 검증 결과가 없습니다.', target_key=target.key))
            missing = unchecked_metrics([Finding.model_validate(f) for f in run.findings.get(target.key, [])],
                                        text, detail.get('claims') or [])
            if missing:
                result.issues.append(Issue(code='claims_incomplete', detail='검증에서 빠진 지표: ' + ', '.join(missing),
                                          target_key=target.key))
        result.issues.append(Issue(code='semantic_review_required',
            detail='수치·근거 연결 검사는 수행했지만, 원인 해석과 문장이 근거에 의해 충분히 뒷받침되는지는 사람의 검토가 필요합니다.'))
        return result

    async def write(self, run: OfficeRun) -> dict[str, str]:
        """검증 결과와 한계를 입력에 포함해 기존 목차·작성 노드를 호출한다."""
        from fin_research.research.nodes.outline import build_outline
        from fin_research.research.nodes.writer import writer_node
        from fin_research.research.state import Brief, Finding
        reports = {}
        for target in run.request.targets:
            findings = [Finding.model_validate(f) for f in run.findings.get(target.key, [])]
            notes = [i.detail for i in (run.verification.issues if run.verification else [])
                     if not i.target_key or i.target_key == target.key]
            if notes:
                findings = [f.model_copy(update={'limitations': list(dict.fromkeys(f.limitations + notes))}) for f in findings]
            state = {'brief': Brief.model_validate(run.plans[target.key]), 'findings': findings}
            state['outline'] = build_outline(state)
            result = await writer_node(state, self.config(run, target))
            reports[target.key] = result.update['report']
        return reports


def make_backend(mode: str):
    """실제 실행은 live를 명시했을 때만 선택한다."""
    return LiveBackend() if mode == 'live' else MockBackend()
