"""P1-3: 같은 주제의 숫자 조회가 확보한 DB 조회·계산 근거를 설명 질문에 전달하고 출처를 추적하는지 검증한다."""
import asyncio
import json
from pathlib import Path

from fin_research.evidence.registry import EvidenceRegistry
from fin_research.research.loop.graph import _same_filing
from fin_research.research.multi_tool_adapter import (
    SHARED_STRUCTURED_LIMIT, make_tool_researcher, merge_question, shared_structured_evidence)
from fin_research.research.state import Brief, QuestionFinding, ResearchNumber, SubTopic
from fin_research.retrieval.search_target import SearchTarget
from fin_research.tools.financial_models import FinancialContext
from tests.test_research_merge_schedule import CONTEXT, record

OTHER = CONTEXT.model_copy(update={"rcept_no": "20250320000001"})


def db(registry, account, value, context=CONTEXT, line=1):
    return registry.register({"source_file": "fin.dart_financial_accounts", "source_format": "db",
                              "chunk_id": f"dart:{context.rcept_no}:CFS:{line}:{account}",
                              "text": f"2025년 {account}: {value}원", "context_key": context.model_dump_json()})


def calc(registry, metric, inputs, context=CONTEXT):
    return registry.register({"source_file": "코드 계산 (tools/ratios.py)", "source_format": "calc", "title": metric,
                              "chunk_id": f"calc:{context.model_dump_json()}:{metric}", "context_key": context.model_dump_json(),
                              "text": json.dumps({"metric": metric, "value": "1", "unit": "원", "source_ids": inputs,
                                                  "inputs": {"a": "1"}}, ensure_ascii=False)})


def number(metric, ids, context=CONTEXT):
    return ResearchNumber(metric=metric, value="1", unit="원", context=context, source_ids=ids)


def setup():
    registry = EvidenceRegistry()
    op = db(registry, "영업활동현금흐름", "-39756707314", line=1)
    op_prior = db(registry, "영업활동현금흐름(전기)", "-113460812374", line=2)
    inv = db(registry, "투자활동현금흐름", "-305564211571", line=3)
    change = calc(registry, "difference:operating_cash_flow", [f"dart:{CONTEXT.rcept_no}:CFS:1:영업활동현금흐름",
                                                                f"dart:{CONTEXT.rcept_no}:CFS:2:영업활동현금흐름(전기)"])
    numeric = QuestionFinding(question="숫자 조회", task_kind="numeric", status="draft", numbers=[
        number("operating_cash_flow", [op]), number("difference:operating_cash_flow", [op, op_prior, change]),
        number("investing_cash_flow", [inv])])
    return registry, numeric, dict(op=op, prior=op_prior, inv=inv, change=change)


def test_only_metrics_named_in_the_question_are_shared_with_types_and_original_ids():
    registry, numeric, ids = setup()
    doc = QuestionFinding(question="영업활동현금흐름과 당기순이익 간 차이의 원인은?")
    shared = shared_structured_evidence([numeric, doc], 1, doc.question, registry, CONTEXT)
    kinds = {item["shared_from"]["evidence_id"]: item["shared_from"]["kind"] for item in shared}
    assert kinds == {ids["op"]: "db", ids["prior"]: "db", ids["change"]: "derived"}  # 투자활동은 질문과 무관
    derived = next(i for i in shared if i["shared_from"]["kind"] == "derived")
    assert f"입력 출처: {ids['op']}, {ids['prior']}" in derived["title"]
    assert json.loads(derived["text"])["source_ids"]  # 계산식·입력 출처 원문은 그대로
    assert all(item["context_key"] == CONTEXT.model_dump_json() for item in shared)
    assert all(registry.get(item["shared_from"]["evidence_id"]).chunk_id == item["chunk_id"] for item in shared)


def test_other_filing_unrelated_or_missing_sources_are_not_shared():
    registry, numeric, ids = setup()
    foreign = db(registry, "투자활동현금흐름", "1", context=OTHER, line=9)
    numeric.numbers.append(number("investing_cash_flow", [foreign]))
    shared = shared_structured_evidence([numeric], 5, "투자활동현금흐름의 주요 사용처", registry, CONTEXT)
    assert [i["shared_from"]["evidence_id"] for i in shared] == [ids["inv"]]
    assert shared_structured_evidence([numeric], 5, "감사의견은?", registry, CONTEXT) == []
    assert shared_structured_evidence([numeric], 5, "투자활동현금흐름", None, CONTEXT) == []
    assert shared_structured_evidence([numeric], 0, "투자활동현금흐름", registry, CONTEXT) == []  # 숫자 질문 자신은 제외


def test_shared_evidence_count_is_capped():
    registry = EvidenceRegistry()
    many = [db(registry, "영업활동현금흐름", str(n), line=n) for n in range(1, 12)]
    numeric = QuestionFinding(question="숫자", task_kind="numeric", numbers=[number("operating_cash_flow", many)])
    assert len(shared_structured_evidence([numeric], 3, "영업활동현금흐름 원인", registry, CONTEXT)) == SHARED_STRUCTURED_LIMIT


def test_same_filing_accepts_structured_evidence_only_for_the_same_basis():
    target = SearchTarget(CONTEXT.corp_code, CONTEXT.year, CONTEXT.scope, CONTEXT.rcept_no)
    assert _same_filing({"source_file": f"{CONTEXT.rcept_no}_00761.xml"}, target)
    same = {"source_file": "fin.dart_financial_accounts", "source_format": "db", "context_key": CONTEXT.model_dump_json()}
    assert _same_filing(same, target)
    assert not _same_filing({**same, "context_key": OTHER.model_dump_json()}, target)
    assert not _same_filing({**same, "source_format": "pdf"}, target)
    assert not _same_filing({"source_file": "fin.dart_financial_accounts", "source_format": "db"}, target)


# ---------------- 조사 노드에서의 전달·추적 ----------------

class Search:
    persist_directory = Path("unused")

    def session(self, *args, **kwargs):
        return lambda question, top_k: [{"source_file": f"{CONTEXT.rcept_no}_00761.xml", "chunk_id": "note-1",
                                          "source_xpath": "/DOCUMENT/P[1]", "text": "영업활동 현금흐름 감소는 운전자본 증가 때문입니다.",
                                          "metadata": {}}]


DB_HITS = [dict(evidence_id="S1", source_file="fin.dart_financial_accounts", chunk_id="dart:op:2025",
                text="2025년 영업활동현금흐름: -39756707314원", metadata=CONTEXT.model_dump())]


def fake_loop(seen, cite_shared):
    def loop(question, context, directory, **kwargs):
        if kwargs.get("plan_override", {}).get("metrics"):  # 숫자 조회
            return dict(context=context.model_dump(), stop_reason="completed", evidences=DB_HITS, calculations=[],
                        numbers=[dict(metric="operating_cash_flow", value="-39756707314", unit="원",
                                      context=context.model_dump(), source_ids=["S1"])],
                        component_status={"metrics": "complete"},
                        findings=dict(status="draft", answer="영업활동현금흐름: -39,756,707,314원 [S1]",
                                      evidence_ids=["S1"], limitations=[]))
        hits = kwargs["search_function"](question, 5)
        seen.append(hits)
        evidences = [{**hit, "evidence_id": f"S{n}"} for n, hit in enumerate(hits, 1)]
        shared = next(e["evidence_id"] for e in evidences if e["source_file"] == "fin.dart_financial_accounts")
        cited = ["S1", shared] if cite_shared else ["S1"]
        answer = "운전자본 증가로 영업활동현금흐름이 감소했습니다 [S1]." + (f" 금액은 -39,756,707,314원입니다 [{shared}]." if cite_shared else "")
        return dict(context=context.model_dump(), stop_reason="sufficient_evidence", evidences=evidences, numbers=[],
                    calculations=[], component_status={"explanation": "complete"}, document_summary=answer,
                    document_research={"evidences": evidences, "queries": [question], "history": [{}]},
                    findings=dict(status="draft", answer=answer, evidence_ids=cited, limitations=[]))
    return loop


def run(cite_shared):
    from fin_research.research.graph import run_config
    registry, seen = EvidenceRegistry(), []
    topic = SubTopic(id="cashflow", title="현금흐름", questions=["영업활동현금흐름과 당기순이익 차이의 원인은?"],
                     db_items=["operating_cash_flow"], fixed_questions=True)
    brief = Brief(company=CONTEXT.company, corp_code=CONTEXT.corp_code, years=[2025], scope="consolidated",
                  objective="검수", subtopics=[topic])
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(seen, cite_shared))
    config = run_config(None, registry, research_rcept_no=CONTEXT.rcept_no)
    finding = asyncio.run(node({"subtopic": topic, "brief": brief, "round": 1}, config))["findings"][0]
    return finding, registry, seen


def test_explanation_question_receives_numeric_db_evidence_after_search_results():
    finding, registry, seen = run(cite_shared=True)
    numeric, doc = finding.question_results
    db_id = numeric.numbers[0].source_ids[0]
    assert [h["source_file"] for h in seen[0]] == [f"{CONTEXT.rcept_no}_00761.xml", "fin.dart_financial_accounts"]
    assert seen[0][1]["shared_from"] == {"evidence_id": db_id, "kind": "db", "metric": "operating_cash_flow",
                                         "question": numeric.question}
    assert db_id in doc.evidence_ids and f"[{db_id}]" in doc.summary   # 원래 전역 ID 그대로 인용
    assert len([e for e in registry.values() if e.source_file == "fin.dart_financial_accounts"]) == 1  # 중복 등록 없음
    assert doc.attempts[-1]["shared_evidence"] == {"provided": [db_id], "cited": [db_id]}


def test_shared_but_uncited_evidence_is_not_counted_as_cited():
    finding, _, _ = run(cite_shared=False)
    numeric, doc = finding.question_results
    db_id = numeric.numbers[0].source_ids[0]
    assert db_id not in doc.evidence_ids
    assert doc.attempts[-1]["shared_evidence"] == {"provided": [db_id], "cited": []}


def test_merge_keeps_only_shared_ids_that_remain_cited():
    previous = record("운전자본 증가로 감소했습니다 [S7]. 금액은 -39,756,707,314원입니다 [S25].", ["S7", "S25", "S30"])
    merged = merge_question(previous, record("추가 설명입니다 [S40].", ["S40"], round_=2))
    assert merged.evidence_ids == ["S7", "S25", "S40"]  # 인용이 남은 공유 근거 S25는 유지, 인용 없는 S30은 제외
    assert merged.attempts[-1]["merge"]["evidence_ids_not_in_answer"] == ["S30"]
