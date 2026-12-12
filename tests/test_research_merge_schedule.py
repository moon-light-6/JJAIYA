"""라운드 병합 시 설명·인용 보존과 재조사 질문 선택 규칙을 실제 API 없이 검증한다."""
import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "src"))

from fin_research.llm.budget import BudgetExceeded
from fin_research.research.multi_tool_adapter import (
    make_tool_researcher, merge_question, question_priority, select_questions)
from fin_research.research.state import (
    Brief, EvidenceRef, Finding, QuestionFinding, ResearchNumber, SubTopic)
from fin_research.tools.financial_models import FinancialContext

CONTEXT = FinancialContext(company="서진시스템", corp_code="00838005", year=2025,
                           scope="consolidated", rcept_no="20260323001543")
ESS = "경영진은 미국 관세정책 변화로 ESS 장비 고객사 주문이 이연되어 매출이 감소했다고 설명했습니다 [S37]."
SEGMENT = "영업부문 외부매출은 EMS 부문이 871,404,073으로 가장 컸습니다 [S57]."
PRODUCT = "제품매출은 당기 1,038,997,689, 전기 1,151,737,662입니다 [S185]."


def source(identifier):
    return EvidenceRef(id=identifier, source_file=f"{CONTEXT.rcept_no}.xml", chunk_id=f"chunk-{identifier}")


def check(text, passed=True):
    return {"section": "조사 답변", "text": text, "passed": passed, "reason": "" if passed else "근거 줄 불일치", "quotes": []}


def record(explanation="", ids=(), status="partial", numbers=(), checks=None, round_=1, limitations=(), **extra):
    """라운드 하나의 질문 결과. 설명 문장마다 통과한 문장 확인 기록을 붙인다."""
    sentences = [s for s in (explanation.split("]. ") if explanation else []) if s]
    return QuestionFinding(
        question="매출 변동 원인은?", status=status, explanation=explanation, summary=explanation,
        evidence_ids=list(ids), sources=[source(i) for i in ids], numbers=list(numbers),
        limitations=list(limitations), component_status={"explanation": "complete" if status == "draft" else "unavailable"},
        sentence_checks=checks if checks is not None else [check(s if s.endswith(".") else s + "].") for s in sentences],
        attempts=[{"round": round_, "question": "매출 변동 원인은?", "status": status, "stop_reason": "max_rounds", "tool_trace": []}],
        **extra)


# ---------------- 병합 ----------------

def test_round1_explanation_and_citations_survive_round2():
    previous = record(f"{ESS} {SEGMENT}", ["S37", "S57"])
    current = record(PRODUCT, ["S185"], round_=2)
    merged = merge_question(previous, current)
    # 라운드 1의 원인 설명(ESS 주문 이연)과 인용이 최종 답변에 남는다.
    assert ESS in merged.explanation and SEGMENT in merged.explanation and PRODUCT in merged.explanation
    for identifier in ("S37", "S57", "S185"):
        assert f"[{identifier}]" in merged.summary
    assert merged.evidence_ids == ["S37", "S57", "S185"]
    assert [s.id for s in merged.sources] == merged.evidence_ids
    assert merged.status == "partial"
    assert [a["round"] for a in merged.attempts] == [1, 2]


def test_same_sentence_and_evidence_id_are_stored_once():
    previous = record(f"{ESS} {SEGMENT}", ["S37", "S57"])
    current = record(f"{ESS.replace(' ', '  ', 2)} {PRODUCT}", ["S37", "S185"], round_=2)  # 공백만 다른 같은 문장
    merged = merge_question(previous, current)
    assert merged.explanation.count("ESS 장비") == 1
    assert len(merged.evidence_ids) == len(set(merged.evidence_ids)) == 3
    assert len(merged.sources) == len({s.id for s in merged.sources}) == 3
    assert len(merged.sentence_checks) == len({c["text"] for c in merged.sentence_checks})


def test_only_covered_duplicates_are_dropped_and_narrative_causes_are_kept():
    old_number = "차입금 잔액은 당기말 792,860,020입니다 [S70]."
    narrative = "경영진은 관세 영향으로 주문이 이연되었다고 설명했습니다 [S37]."
    previous = record(f"{old_number} {narrative}", ["S70", "S37"])
    # 현재 설명은 같은 출처·숫자를 더 자세히 쓰고, S37을 다른 내용으로 인용한다.
    new_number = "차입금 잔액은 당기말 792,860,020, 전기말 517,271,922입니다 [S70]."
    other = "외화환산손실이 증가했습니다 [S37]."
    merged = merge_question(previous, record(f"{new_number} {other}", ["S70", "S37"], round_=2))
    assert old_number not in merged.explanation            # 숫자·출처가 모두 현재 설명에 있는 문장만 뺀다
    assert narrative in merged.explanation                 # 숫자 없는 원인 설명은 같은 문장이 아니면 남긴다
    assert new_number in merged.explanation and other in merged.explanation
    trace = merged.attempts[-1]["merge"]
    assert trace["previous_sentences_dropped"] == [old_number]
    assert trace["previous_sentences_kept"] == 1


def test_year_mention_does_not_block_duplicate_detection():
    """'2025년'은 비교할 수치가 아니다. 같은 출처·숫자를 현재 설명이 이미 담으면 이전 문장을 뺀다."""
    old = "2025년 연결 기준 차입금 잔액은 792,860,020입니다 [S70]."
    new = "차입금 잔액은 당기말 792,860,020, 전기말 517,271,922입니다 [S70]."
    merged = merge_question(record(old, ["S70"]), record(new, ["S70"], round_=2))
    assert old not in merged.explanation and new in merged.explanation
    # 금액 2,025는 연도가 아니므로 비교 대상으로 남는다.
    amount = "차입금은 2,025억원입니다 [S70]."
    kept = merge_question(record(amount, ["S70"]), record(new, ["S70"], round_=2))
    assert amount in kept.explanation


def test_number_source_ids_from_db_and_calculation_are_preserved():
    revenue = ResearchNumber(metric="revenue", value="1000", unit="원", context=CONTEXT, source_ids=["S1"])
    margin = ResearchNumber(metric="operating_margin", value="20", unit="%", context=CONTEXT, source_ids=["S1", "S9"])
    previous = record("", ["S1", "S9"], numbers=[revenue, margin])
    merged = merge_question(previous, record(PRODUCT, ["S185"], round_=2))
    assert {n.metric: n.source_ids for n in merged.numbers} == {"revenue": ["S1"], "operating_margin": ["S1", "S9"]}
    assert merged.evidence_ids == ["S1", "S9", "S185"]
    assert "[S9]" in merged.summary and PRODUCT in merged.summary


def test_evidence_ids_and_sources_match_citations_and_stale_ids_are_traced():
    previous = record(ESS, ["S37", "S99"])  # S99는 답변 어디에도 인용되지 않은 오래된 ID
    merged = merge_question(previous, record(PRODUCT, ["S185"], round_=2))
    assert merged.evidence_ids == ["S37", "S185"]
    assert {s.id for s in merged.sources} == {"S37", "S185"}
    trace = merged.attempts[-1]["merge"]
    assert trace["evidence_ids_cited"] == ["S37", "S185"]
    assert trace["evidence_ids_not_in_answer"] == ["S99"]


def test_sentence_checks_match_the_final_explanation():
    removed = check("근거와 맞지 않아 뺀 문장 [S5].", passed=False)
    previous = record(ESS, ["S37"], checks=[check(ESS), removed])
    current = record(PRODUCT, ["S185"], checks=[check(PRODUCT), removed], round_=2)
    merged = merge_question(previous, current)
    passed = [c["text"] for c in merged.sentence_checks if c["passed"]]
    assert passed == [ESS, PRODUCT]
    assert all(text in merged.explanation for text in passed)
    assert [c["text"] for c in merged.sentence_checks if not c["passed"]] == [removed["text"]]  # 실패 기록은 한 번만


def test_completed_retry_keeps_previous_explanation_and_drops_old_limitations():
    previous = record(ESS, ["S37"], limitations=["품목별 매출 미확인"])
    current = record(PRODUCT, ["S185"], status="draft", round_=2)
    merged = merge_question(previous, current)
    assert merged.status == "draft"
    assert ESS in merged.summary and PRODUCT in merged.summary
    assert merged.limitations == []
    assert "설명 부분은 필요한 근거" not in merged.summary


def test_merge_with_temporary_ids_without_registry():
    """근거 장부가 없을 때 쓰는 임시 번호(주제.r1.q1.S1)도 인용으로 추적한다."""
    previous = record("원인 설명 [profitability.r1.q1.S1].", ["profitability.r1.q1.S1"])
    current = record("추가 설명 [profitability.r2.q1.S2].", ["profitability.r2.q1.S2"], round_=2)
    merged = merge_question(previous, current)
    assert merged.evidence_ids == ["profitability.r1.q1.S1", "profitability.r2.q1.S2"]


# ---------------- 질문 선택 규칙 ----------------

def pending(status="partial", attempts=0, evidence=0):
    return QuestionFinding(question="q", status=status, evidence_ids=[f"S{n}" for n in range(evidence)],
                           attempts=[{"round": n + 1} for n in range(attempts)])


def test_insufficient_question_is_prioritized_over_partial():
    records = [pending("partial", 1, 3), pending("insufficient_evidence", 1, 0)]
    assert select_questions(records, [0, 1], limit=1, final_round=False) == [1]


def test_partial_question_is_included_when_slots_allow():
    records = [pending("partial", 1, 2), pending("partial", 1, 1)]
    assert select_questions(records, [0, 1], limit=2, final_round=False) == [1, 0]


def test_unexecuted_question_and_correction_keep_their_priority():
    records = [pending("partial", 1, 1), pending("insufficient_evidence", 0, 0), pending("partial", 1, 5)]
    assert select_questions(records, [0, 1, 2], limit=1, final_round=False) == [1]
    assert select_questions(records, [0, 1, 2], limit=1, final_round=False, corrections={2}) == [2]


def test_selection_rotates_instead_of_repeating_one_question():
    records = [pending("insufficient_evidence", 0, 0) for _ in range(3)]
    chosen = []
    for round_ in range(3):
        index = select_questions(records, [0, 1, 2], limit=1, final_round=False)[0]
        chosen.append(index)
        records[index].attempts.append({"round": round_ + 1})
    assert sorted(chosen) == [0, 1, 2]


def test_final_round_selects_every_pending_question_and_respects_limit():
    records = [pending("partial", 1, 1), pending("insufficient_evidence", 1, 0), pending("insufficient_evidence", 0, 0)]
    assert select_questions(records, [0, 1, 2], limit=1, final_round=True) == [2, 1, 0]
    assert select_questions(records, [0, 1, 2], limit=1, final_round=True, final_round_limit=2) == [2, 1]
    # 상한이 평소 한도보다 작아도 평소 한도만큼은 실행한다.
    assert select_questions(records, [0, 1, 2], limit=2, final_round=True, final_round_limit=1) == [2, 1]
    assert question_priority(2, records[2]) < question_priority(1, records[1]) < question_priority(0, records[0])


# ---------------- 조사 노드 통합(가짜 조사 함수) ----------------

class Search:
    persist_directory = Path("unused")

    def session(self, *args, **kwargs):
        return lambda *a: []


def fake_loop(calls, outcome):
    """질문마다 지정한 결과를 돌려주는 가짜 다중 도구 조사. 모델·검색·DB를 부르지 않는다."""
    def loop(question, *args, **kwargs):
        calls.append(question)
        status = outcome(question)
        n = len(calls)
        evidence = [dict(evidence_id="S1", source_file=f"{CONTEXT.rcept_no}.xml", chunk_id=f"c{n}",
                         source_xpath=f"/P[{n}]", text=f"{question} 원문", metadata={})]
        answer = f"{question} 확인 [S1]." if status != "insufficient_evidence" else "확보한 근거로 답할 수 없습니다."
        return dict(context=CONTEXT.model_dump(), stop_reason="completed" if status == "draft" else "max_rounds",
                    numbers=[], calculations=[], evidences=evidence if status != "insufficient_evidence" else [],
                    component_status={"explanation": "complete" if status == "draft" else "unavailable"},
                    document_summary=answer if status != "insufficient_evidence" else "",
                    findings=dict(status=status, answer=answer,
                                  evidence_ids=["S1"] if status != "insufficient_evidence" else [], limitations=[]))
    return loop


def run_node(node, questions, round_, previous=None, max_rounds=2, budget=None):
    topic = SubTopic(id="profitability", title="수익성", questions=questions, fixed_questions=True)
    brief = Brief(company=CONTEXT.company, corp_code=CONTEXT.corp_code, years=[2025], scope="consolidated",
                  objective="검수", subtopics=[topic])
    config = {"configurable": {"research_rcept_no": CONTEXT.rcept_no, "max_rounds": max_rounds,
                               **({"budget": budget} if budget else {})}}
    out = asyncio.run(node(dict(subtopic=topic, brief=brief, round=round_, previous_finding=previous,
                                task_kind="document"), config))
    return out["findings"][0]


QUESTIONS = ["질문 1", "질문 2", "질문 3"]


def test_final_round_leaves_no_pending_question_unexecuted():
    """마지막 라운드 상한이 남은 질문 수 이상이면 미완료 질문을 모두 한 번씩 실행한다."""
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: "partial"),
                                questions_per_subtopic=1, final_round_limit=len(QUESTIONS))
    first = run_node(node, QUESTIONS, 1)
    assert calls == ["질문 1"]
    second = run_node(node, QUESTIONS, 2, previous=first)
    # 마지막 라운드: 미실행 질문을 먼저, 이미 시도한 질문도 한 번 더 실행한다. 같은 질문은 한 번만.
    assert calls[1:] == ["질문 2", "질문 3", "질문 1"]
    assert [len(r.attempts) for r in second.question_results] == [2, 1, 1]


def test_max_rounds_one_runs_all_questions_in_first_round():
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: "partial"),
                                questions_per_subtopic=1, final_round_limit=len(QUESTIONS))
    run_node(node, QUESTIONS, 1, max_rounds=1)
    assert calls == QUESTIONS


def test_final_round_limit_caps_the_last_round():
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: "partial"),
                                questions_per_subtopic=1, final_round_limit=2)
    run_node(node, QUESTIONS, 1, max_rounds=1)
    assert calls == ["질문 1", "질문 2"]


def test_completed_or_terminal_questions_are_not_retried():
    calls = []
    outcome = {"질문 1": "draft", "질문 2": "partial", "질문 3": "partial"}
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, outcome.get), questions_per_subtopic=3)
    first = run_node(node, QUESTIONS, 1)
    first.question_results[2].retryable = False  # 반복 검색 종료 등 재시도 불가 질문
    calls.clear()
    second = run_node(node, QUESTIONS, 2, previous=first)
    assert calls == ["질문 2"]
    assert second.question_results[0].status == "draft" and len(second.question_results[0].attempts) == 1


def test_budget_exceeded_stops_further_calls_in_final_round():
    class Budget:
        def __init__(self, allowed):
            self.allowed = allowed

        def check(self):
            if self.allowed <= 0:
                raise BudgetExceeded("합성 예산 초과")
            self.allowed -= 1

    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: "partial"),
                                questions_per_subtopic=1, final_round_limit=len(QUESTIONS))
    finding = run_node(node, QUESTIONS, 1, max_rounds=1, budget=Budget(allowed=2))
    assert calls == ["질문 1", "질문 2"]  # 예산이 떨어진 뒤에는 조사 함수를 부르지 않는다
    stopped = finding.question_results[2]
    assert stopped.stop_reason == "budget_exceeded" and stopped.retryable is False


def test_guard_correction_round_does_not_widen_to_all_pending_questions():
    """Guard가 특정 문장 정정을 되돌린 작업은 마지막 라운드여도 정정 질문부터 평소 한도만 실행한다."""
    calls = []
    node = make_tool_researcher(search_tools=Search(), loop_fn=fake_loop(calls, lambda q: "draft"),
                                questions_per_subtopic=1)
    previous = Finding(subtopic_id="profitability", status="partial", summary="매출 100억원 [S9]", context=CONTEXT,
                       question_results=[QuestionFinding(question="질문 1"),
                                         QuestionFinding(question="질문 2", status="draft", summary="매출 100억원 [S9]",
                                                         retryable=False, evidence_ids=["S9"], attempts=[{"round": 1}]),
                                         QuestionFinding(question="질문 3")])
    topic = SubTopic(id="profitability", title="수익성", questions=QUESTIONS, fixed_questions=True)
    brief = Brief(company=CONTEXT.company, corp_code=CONTEXT.corp_code, years=[2025], scope="consolidated",
                  objective="검수", subtopics=[topic])
    asyncio.run(node(dict(subtopic=topic, brief=brief, round=2, previous_finding=previous, task_kind="document",
                          document_corrections=[dict(text="매출 100억원", detail="단위 오류")]),
                     {"configurable": {"research_rcept_no": CONTEXT.rcept_no, "max_rounds": 2}}))
    assert len(calls) == 1 and "오류 문장을 정정" in calls[0]


def test_office_passes_its_research_round_limit_to_the_researcher():
    from sai_research_office.backends import LiveBackend
    from sai_research_office.models import OfficeRequest, OfficeRun
    request = OfficeRequest(request="합성 조사", mode="live", max_research_rounds=3, targets=[dict(
        company="평가용가상기업", corp_code="99999999", fiscal_year=2025, rcept_no="20260101000000")])
    backend = LiveBackend()
    backend.budget = None
    run = OfficeRun(request=request)
    config = backend.config(run, request.targets[0])
    assert config["configurable"]["max_rounds"] == 3
