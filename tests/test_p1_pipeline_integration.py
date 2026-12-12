"""P1 통합: 원문 XML → 표 조각 → 검색·인접 확장 → 숫자 근거 공유 → 질문 병합 → findings·fact_ledger까지 출처가 이어지는지.

실제 코드 경로를 쓰고, 모델 응답(가짜 조사 함수)·벡터 유사도(단어 일치)·금액 대조(judge)만 대역으로 바꾼다. 수치는 합성값이다.
"""
import asyncio
from pathlib import Path
from types import SimpleNamespace

from fin_research.evidence.registry import EvidenceRegistry
from fin_research.research.graph import run_config
from fin_research.research.multi_tool_adapter import make_tool_researcher
from fin_research.research.state import Brief, SubTopic
from tests.p1_fixtures import RECEIPT, chunks, documents, search_tool
from tests.test_research_merge_schedule import CONTEXT

QUESTION = "서진시스템의 2025년 연결 기준 투자활동현금흐름의 주요 사용처와 변동 배경은 무엇인가?"


class Tools:
    """조사기가 여는 검색 세션: 합성 조각을 담은 실제 XMLDocumentSearchTool."""
    def __init__(self, tmp_path):
        self.persist_directory = Path(tmp_path)
        self.tool = search_tool(tmp_path, documents(chunks()))

    def session(self, target, **kwargs):
        assert (target.corp_code, target.rcept_no) == (CONTEXT.corp_code, CONTEXT.rcept_no)
        return self.tool.search


DB = [dict(evidence_id="S1", source_file="fin.dart_financial_accounts", chunk_id="dart:inv:2025",
           text="2025년 투자활동현금흐름: -305564211571원", metadata=CONTEXT.model_dump()),
      dict(evidence_id="S2", source_file="fin.dart_financial_accounts", chunk_id="dart:op:2025",
           text="2025년 영업활동현금흐름: -39756707314원", metadata=CONTEXT.model_dump())]


def governing_section(text, row):
    """행 바로 위에서 가장 가까운 구간 표시: '[표 구간] 이름' 머리 줄이나 값 없는 '이름 : |  |' 행."""
    from fin_research.ingestion.xml_layout import SECTION_MARK, _section_label
    found = ""
    for line in text.split(f"\n{row} |", 1)[0].splitlines():
        if line.startswith(SECTION_MARK):
            found = line.removeprefix(SECTION_MARK)
        elif line.rstrip(" |").endswith(":") and _section_label(line):
            found = _section_label(line)
    return found


def loop(log):
    """숫자 조회는 DB 근거를, 설명 조사는 실제 검색 결과에서 '유형자산의 취득' 행이 있는 조각과 공유 DB 근거를 인용한다."""
    def run(question, context, directory, **kwargs):
        if kwargs.get("plan_override", {}).get("metrics"):
            return dict(context=context.model_dump(), stop_reason="completed", evidences=DB, calculations=[],
                        numbers=[dict(metric="investing_cash_flow", value="-305564211571", unit="원",
                                      context=context.model_dump(), source_ids=["S1"]),
                                 dict(metric="operating_cash_flow", value="-39756707314", unit="원",
                                      context=context.model_dump(), source_ids=["S2"])],
                        component_status={"metrics": "complete"},
                        findings=dict(status="draft", answer="투자활동현금흐름 [S1]\n영업활동현금흐름 [S2]",
                                      evidence_ids=["S1", "S2"], limitations=[]))
        memory = kwargs.get("document_memory") or {}
        hits = kwargs["search_function"](question, 3)
        evidences = list(memory.get("evidences", []))
        known = {(e["source_file"], e["chunk_id"]) for e in evidences}
        evidences += [{**h, "evidence_id": f"S{len(evidences) + n}"} for n, h in
                      enumerate([h for h in hits if (h["source_file"], h["chunk_id"]) not in known], 1)]
        log.append(hits)
        body = next((e for e in evidences if "\n유형자산의 취득 |" in e["text"]), None)
        shared = next(e for e in evidences if e["source_file"] == "fin.dart_financial_accounts")
        round_ = len(log)
        if round_ == 1:
            answer = (f"유형자산의 취득이 투자활동 현금 유출의 주된 항목입니다 [{body['evidence_id']}]. "
                      f"투자활동현금흐름은 -305,564,211,571원입니다 [{shared['evidence_id']}].")
            cited, status = [body["evidence_id"], shared["evidence_id"]], "partial"
        else:
            other = next(e for e in evidences if "\n투자활동으로 인한 순현금흐름액 |" in e["text"])
            answer = f"투자활동으로 인한 순현금흐름액은 전기보다 유출이 커졌습니다 [{other['evidence_id']}]."
            cited, status = [other["evidence_id"]], "draft"
        return dict(context=context.model_dump(), stop_reason="max_rounds" if status == "partial" else "sufficient_evidence",
                    evidences=evidences, numbers=[], calculations=[], document_summary=answer,
                    component_status={"explanation": "unavailable" if status == "partial" else "complete"},
                    document_research={"evidences": evidences, "queries": [question], "history": [{}]},
                    findings=dict(status=status, answer=answer, evidence_ids=cited, limitations=[]))
    return run


def test_source_traceability_from_xml_to_findings_and_fact_ledger(tmp_path, monkeypatch):
    registry, log = EvidenceRegistry(), []
    topic = SubTopic(id="cashflow", title="현금흐름", questions=[QUESTION], fixed_questions=True,
                     db_items=["investing_cash_flow", "operating_cash_flow"])
    brief = Brief(company=CONTEXT.company, corp_code=CONTEXT.corp_code, years=[2025], scope="consolidated",
                  objective="통합 검수", subtopics=[topic])
    node = make_tool_researcher(search_tools=Tools(tmp_path), loop_fn=loop(log))
    config = run_config(None, registry, research_rcept_no=CONTEXT.rcept_no, max_rounds=2)
    first = asyncio.run(node({"subtopic": topic, "brief": brief, "round": 1}, config))["findings"][0]
    final = asyncio.run(node({"subtopic": topic, "brief": brief, "round": 2, "previous_finding": first}, config))["findings"][0]

    numeric, doc = final.question_results
    inv_id = numeric.numbers[0].source_ids[0]
    # 1~5. 원문 표 조각이 단위·구간을 지닌 채 검색되고, 인접 조각은 표시된다.
    hits = log[0]
    xml_hits = [h for h in hits if h["source_file"] == f"{RECEIPT}_00761.xml"]
    assert any(h["neighbor_expansion"] and h["expanded_from"] for h in xml_hits)
    assert doc.search_memory["neighbor_chunk_ids"]
    cited_body = next(e for e in registry.values() if "\n유형자산의 취득 |" in e.text)
    assert "(단위: 원)" in cited_body.text
    assert governing_section(cited_body.text, "유형자산의 취득").startswith("투자활동현금흐름")
    # 6~7. 숫자 조회의 DB 근거가 설명 질문에 원래 전역 ID로 전달·인용된다(검색 결과 뒤에 붙는다).
    assert hits[-1]["shared_from"]["evidence_id"] == inv_id and hits[-1]["source_file"] == "fin.dart_financial_accounts"
    assert doc.attempts[0]["shared_evidence"]["cited"] == [inv_id]
    # 8. 2라운드 병합에서 1라운드 설명·인용(표 조각·공유 근거)이 유지된다.
    assert len(doc.attempts) == 2 and doc.status == "draft"
    assert {cited_body.evidence_id, inv_id} <= set(doc.evidence_ids)
    assert "유형자산의 취득이 투자활동" in doc.summary and "순현금흐름액은 전기보다" in doc.summary
    # 9. findings·sources·fact_ledger의 출처가 같은 근거 장부를 가리킨다.
    assert all(registry.get(i) is not None for i in final.evidence_ids)
    assert {s.id for s in doc.sources} == set(doc.evidence_ids)

    from sai_research_office import fact_ledger
    from sai_research_office.models import OfficeRequest, OfficeRun
    monkeypatch.setattr(fact_ledger, "judge", lambda *a, **k: SimpleNamespace(label="match", explanation="", reason_code=None,
                                                                             amount_comparison=None))
    run = OfficeRun(request=OfficeRequest(request="통합 검수", mode="live", targets=[dict(
        company=CONTEXT.company, corp_code=CONTEXT.corp_code, fiscal_year=2025, rcept_no=CONTEXT.rcept_no)]))
    target = run.request.targets[0]
    run.findings[target.key] = [final.model_dump(mode="json")]
    run.evidences[target.key] = [e.model_dump(mode="json") for e in registry.values()]
    entries, issues = fact_ledger.build_fact_ledger(run, target, store=None)
    ledger = {e["metric"]: e for e in entries}
    assert not issues and ledger["investing_cash_flow"]["source_ids"] == [inv_id]
    assert ledger["investing_cash_flow"]["sources"][0]["chunk_id"] == "dart:inv:2025"
    # 보고서 설명이 인용한 공유 근거와 장부의 근거가 같은 전역 ID다.
    assert inv_id in doc.evidence_ids
