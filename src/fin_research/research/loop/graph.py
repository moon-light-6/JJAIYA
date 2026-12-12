"""1회 검색 흐름과 근거 평가·재검색을 수행하는 LangGraph를 제공합니다."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Callable
from typing import TYPE_CHECKING

from fin_research.progress import ProgressCallback, report_progress
from fin_research.llm.budget import BudgetExceeded
from fin_research.llm.client import model_label
from fin_research.research.loop.evaluator import evaluate_evidence
from fin_research.research.loop.executor import execute_search
from fin_research.research.loop.findings import GroundedAnswer, generate_findings
from fin_research.research.loop.state import LoopState
from fin_research.tools.doc_search_tool import DocumentSearchTool

if TYPE_CHECKING:
    from fin_research.llm.budget import Budget
    from fin_research.retrieval.search_target import SearchTarget


def _role_model(role: str, model_name: str | None, budget: Budget | None):
    """models.yaml roles 기준으로 LLM 생성. model_name을 주면 이번 실행만 large/small 지정.

    budget을 주면 호출 수·토큰이 오케스트레이션 Budget에 집계되고 상한 초과 시 중단된다.
    """
    from fin_research.llm.router import get_llm_for_role

    return get_llm_for_role(role, budget=budget, model_key=model_name)


def evidence_location(evidence: dict) -> str:
    """XML은 XPath를, PDF는 페이지를 표시하고 위치가 없으면 미확인으로 남긴다."""
    if evidence.get("source_xpath"):
        return f"XPath {evidence['source_xpath']}"
    page = evidence.get("pdf_page")
    return f"{page}쪽" if page is not None else "위치 미확인"


def _location(item):
    """팀원 표시 함수와 XML XPath 중심 진행 로그의 호환을 유지한다."""
    if item.get("pdf_page") is not None:
        return f"{item['pdf_page']}쪽"
    return item.get("title") or item.get("source_xpath") or "위치 정보 없음"


def _same_filing(evidence: dict, target) -> bool:
    """이전 근거가 같은 공시의 것인지. 원문 근거는 파일명, 같은 주제에서 넘겨받은 DB·계산 근거는 조사 기준으로 확인한다."""
    if str(evidence.get("source_file", "")).startswith(target.rcept_no):
        return True
    if evidence.get("source_format") not in ("db", "calc") or not evidence.get("context_key"):
        return False
    import json
    try:
        context = json.loads(evidence["context_key"])
    except (TypeError, ValueError):
        return False
    return (context.get("rcept_no"), context.get("corp_code"), context.get("year"), context.get("scope")) == (
        target.rcept_no, target.corp_code, target.fiscal_year, target.statement_scope)


def run_once(
    question: str,
    persist_directory: Path,
    top_k: int = 5,
    model_name: str | None = None,
    search_only: bool = False,
    *,
    budget: Budget | None = None,
    target: SearchTarget | None = None,
    progress: ProgressCallback | None = None,
) -> dict:
    """검색 1회 + (선택) 답변 초안. target을 주면 그 기업·공시의 컬렉션을 검색한다."""
    if not question.strip():
        raise ValueError("질문을 입력하세요.")
    report_progress(progress, f"1회 조사 시작 · 질문: {question.strip()}")

    model = None
    if not search_only:
        # 로컬 임베딩 모델을 불러오기 전에 API 키를 확인하고, 누락 시 즉시 중단합니다.
        model = _role_model("loop_findings", model_name, budget)

    report_progress(progress, "문서 검색 시작 · 임베딩 모델을 처음 불러오면 시간이 걸릴 수 있습니다.")
    evidences = execute_search(question.strip(), persist_directory, top_k, target)
    report_progress(progress, f"검색 완료 · 근거 {len(evidences)}개")
    for item in evidences:
        report_progress(progress, f"근거 {item.get('evidence_id', '')} · {item['source_file']} "
                        f"{evidence_location(item)} · 청크 {item['chunk_id']}")
    findings = None
    if not search_only:
        report_progress(progress, "확보한 근거로 답변 생성 중")
        findings = generate_findings(question, evidences, model).model_dump()
        report_progress(progress, f"답변 생성 완료 · 상태: {findings['status']}")

    report_progress(progress, "조사 종료 · single_pass (1회 실행)")

    return {
        "question": question.strip(),
        "mode": "search_only" if search_only else "search_and_draft",
        "model": model_label(model),
        "stop_reason": "single_pass",
        "tool_calls": 1,
        "evidence_count": len(evidences),
        "evidences": evidences,
        "findings": findings,
        "numeric_verification": "not_performed",
        "collection": target.collection_name if target else None,
    }


def run_research_loop(
    question: str,
    persist_directory: Path,
    top_k: int = 5,
    model_name: str | None = None,
    max_rounds: int = 3,
    *,
    model=None,
    search_function: Callable[[str, int], list[dict]] | None = None,
    budget: Budget | None = None,
    target: SearchTarget | None = None,
    progress: ProgressCallback | None = None,
    previous_result: dict | None = None,
    keep_partial: bool = False,
) -> dict:
    """검색·평가를 제한 횟수만큼 반복하고 근거와 조사 이력을 반환합니다.

    model을 주면(테스트) 평가·작성 모두 그 모델을 쓰고, 없으면 models.yaml의
    loop_evaluator·loop_findings 역할로 각각 생성한다.
    target(SearchTarget)을 주면 그 기업·공시의 Chroma 컬렉션을 검색한다.
    keep_partial이면 근거가 일부 부족해도 확인된 범위를 partial로 남긴다(기본은 답변 보류).
    """
    if not question.strip():
        raise ValueError("질문을 입력하세요.")
    if not 1 <= max_rounds <= 5:
        raise ValueError("max_rounds는 1~5 사이여야 합니다.")
    if not 1 <= top_k <= 10:
        raise ValueError("top_k는 1~10 사이여야 합니다.")
    report_progress(progress, f"재검색 조사 시작 · 최대 {max_rounds}회 · 질문: {question.strip()}")
    if model is not None:
        evaluator_model = findings_model = model
    else:
        evaluator_model = _role_model("loop_evaluator", model_name, budget)
        findings_model = _role_model("loop_findings", model_name, budget)
    selected_collection = target.collection_name if search_function is None and target else None
    if search_function is None:
        search_function = DocumentSearchTool(persist_directory, target).search

    from langgraph.graph import END, START, StateGraph

    def search_node(state: LoopState) -> dict:
        query = state["query"]
        round_number = state["rounds"] + 1
        report_progress(progress, f"[조사 {round_number}/{max_rounds}] 문서 검색 시작 · 검색어: {query}")
        if round_number == 1:
            report_progress(progress, "임베딩 모델을 처음 불러오면 검색에 시간이 걸릴 수 있습니다.")
        history = {
            "round": state["rounds"] + 1, "query": query,
            "new_evidence_count": 0, "evaluation": None,
        }
        if " ".join(query.split()).casefold() in {" ".join(q.split()).casefold() for q in state["queries"]}:
            # 상위 재조사에서도 이미 사용한 검색어로 동일 도구를 다시 호출하지 않는다.
            history["skipped"] = True
            return {"history": state["history"] + [history], "stop_reason": "repeated_query"}
        try:
            hits = search_function(query, top_k)
        except BudgetExceeded:
            # 상위 조사도 같은 예산으로 중단할 수 있도록 예외를 전달한다.
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            report_progress(progress, "문서 검색 실패 · 도구 오류로 조사를 종료합니다.")
            history["error"] = str(exc)
            return {
                "rounds": state["rounds"] + 1,
                "queries": state["queries"] + [query],
                "history": state["history"] + [history],
                "stop_reason": "tool_error",
            }

        # 같은 청크는 누적하지 않고, 조사 전체에서 출처 ID를 고정합니다.
        owner = getattr(search_function, "__self__", None)
        history["search_info"] = dict(getattr(owner, "last_search_info", {}))
        if history["search_info"]:
            report_progress(progress, f"검색 전략: {history['search_info'].get('strategy', 'unknown')}")
        history["retrieved_count"] = len(hits)
        evidences = list(state["evidences"])
        known = {(item["source_file"], item["chunk_id"]) for item in evidences}
        for hit in hits:
            key = (hit["source_file"], hit["chunk_id"])
            if key not in known:
                evidences.append({**hit, "evidence_id": f"S{len(evidences) + 1}"})
                known.add(key)
                history["new_evidence_count"] += 1
                report_progress(progress, f"새 근거 S{len(evidences)} · {hit['source_file']} "
                                f"{_location(hit)} · 청크 {hit['chunk_id']} · {evidence_location(hit)}")
        no_new_evidence = bool(state["queries"]) and history["new_evidence_count"] == 0
        report_progress(progress, f"검색 완료 · 반환 {len(hits)}개 · 신규 "
                        f"{history['new_evidence_count']}개 · 누적 {len(evidences)}개")
        if no_new_evidence:
            report_progress(progress, "새 근거가 없어 추가 평가·재검색을 중단합니다.")
        return {
            "evidences": evidences,
            "rounds": state["rounds"] + 1,
            "queries": state["queries"] + [query],
            "history": state["history"] + [history],
            "stop_reason": "no_new_evidence" if no_new_evidence else "",
        }

    def evaluate_node(state: LoopState) -> dict:
        if state["stop_reason"]:
            return {}
        report_progress(progress, f"[조사 {state['rounds']}/{max_rounds}] 근거 충분성 평가 중")
        from .evaluator import EVALUATION_CONTEXT
        count = state['history'][-1].get('new_evidence_count',0) if state['history'] else len(state['evidences'])
        token = EVALUATION_CONTEXT.set({'previous':state.get('evaluation'),
            'new_ids':[e['evidence_id'] for e in state['evidences'][-count:]] if count else []})
        try:
            evaluation = evaluate_evidence(
                state["question"], state["evidences"], state["queries"], evaluator_model,
            )
        finally:
            EVALUATION_CONTEXT.reset(token)
        next_query = (evaluation.next_query or "").strip()
        normalized_queries = {" ".join(q.split()).casefold() for q in state["queries"]}
        if evaluation.sufficient:
            stop_reason = "sufficient_evidence"
        elif state["rounds"] >= max_rounds:
            stop_reason = "max_rounds"
        elif not next_query:
            stop_reason = "no_next_query"
        elif " ".join(next_query.split()).casefold() in normalized_queries:
            stop_reason = "repeated_query"
        else:
            stop_reason = ""

        report_progress(progress, f"평가 결과: {'충분' if evaluation.sufficient else '부족'} · {evaluation.reason}")
        if evaluation.missing_items:
            report_progress(progress, "부족한 정보: " + "; ".join(evaluation.missing_items))
        if not stop_reason:
            report_progress(progress, f"재검색 결정 · 다음 검색어: {next_query}")
        else:
            report_progress(progress, f"검색 단계 종료 · {stop_reason}")

        history = state["history"][:-1] + [
            {**state["history"][-1], "evaluation": evaluation.model_dump()}
        ]
        return {
            "evaluation": evaluation.model_dump(), "history": history,
            "query": next_query, "stop_reason": stop_reason,
            "llm_calls": state["llm_calls"] + 1,
        }

    def findings_node(state: LoopState) -> dict:
        evaluation = state["evaluation"] or {}
        if state["stop_reason"] == "sufficient_evidence":
            selected_ids = set(evaluation["evidence_ids"])
            selected = [item for item in state["evidences"] if item["evidence_id"] in selected_ids]
            errors = []
            generation_question = state["question"]
            for attempt in range(2):
                try:
                    report_progress(progress, f"출처가 연결된 답변 생성 중 · 시도 {attempt + 1}/2")
                    findings = generate_findings(generation_question, selected, findings_model)
                    report_progress(progress, f"답변 생성 완료 · 상태: {findings.status}")
                    return {
                        "findings": findings.model_dump(),
                        "llm_calls": state["llm_calls"] + attempt + 1,
                        "generation_errors": errors,
                        "stop_reason": (
                            "answer_insufficient" if findings.status == "insufficient_evidence"
                            else state["stop_reason"]
                        ),
                    }
                except ValueError as exc:
                    report_progress(progress, "답변의 출처·형식 검사 실패 · "
                                    + ("한 번 수정 요청합니다." if attempt == 0 else "답변을 확정하지 않습니다."))
                    errors.append(str(exc))
                    generation_question = (
                        state["question"]
                        + "\n\n이전 답변의 출력 검사가 실패했습니다. "
                        + str(exc)
                        + " 답변에 [S1] 같은 개별 출처를 표기하고 evidence_ids와 정확히 맞춰 다시 작성하세요."
                    )
            findings = GroundedAnswer(
                status="insufficient_evidence",
                answer="답변의 출처 또는 출력 형식을 확인하지 못해 초안을 확정할 수 없습니다.",
                evidence_ids=[], limitations=errors,
            )
            return {
                "findings": findings.model_dump(),
                "llm_calls": state["llm_calls"] + 2,
                "generation_errors": errors,
                "stop_reason": "generation_validation_failed",
            }

        # 평가에서 부족한 근거를 답변 생성 단계가 임의로 충분하다고 바꾸지 못하게 합니다.
        limitations = list(evaluation.get("missing_items", []))
        if state["stop_reason"] == "tool_error":
            limitations.append("문서 검색 도구 실행에 실패했습니다. history의 오류를 확인하세요.")
        limitations.append(f"조사 종료 이유: {state['stop_reason']}")
        # 일부만 확인된 경우 찾은 내용까지 버리지 않는다. 완료(draft)가 아닌 partial로 구분해 남긴다.
        related_ids = set(evaluation.get("evidence_ids", []))
        related = [item for item in state["evidences"] if item["evidence_id"] in related_ids]
        llm_calls = state["llm_calls"]
        if keep_partial and related and state["stop_reason"] != "tool_error":
            report_progress(progress, "근거가 일부 부족해 확인된 범위만 정리합니다.")
            llm_calls += 1
            request = (state["question"] + "\n\n질문 전체에 답하기에는 근거가 부족합니다. 근거로 확인되는 부분만 "
                       "status=draft로 답하고, 확인하지 못한 부분은 답을 만들지 말고 limitations에 적으세요. "
                       "부족한 정보: " + "; ".join(evaluation.get("missing_items", [])))
            try:
                found = generate_findings(request, related, findings_model)
            except ValueError as exc:
                report_progress(progress, f"확인된 범위의 답변을 만들지 못했습니다 · {exc}")
            else:
                if found.status == "draft":
                    return {"findings": {**found.model_dump(), "status": "partial",
                                         "limitations": list(dict.fromkeys(found.limitations + limitations))},
                            "llm_calls": llm_calls}
        findings = GroundedAnswer(
            status="insufficient_evidence",
            answer="확보한 근거만으로는 질문에 대한 답변을 확정할 수 없습니다.",
            evidence_ids=[], limitations=limitations,
        )
        report_progress(progress, "근거가 충분하지 않아 답변을 확정하지 않습니다.")
        return {"findings": findings.model_dump(), "llm_calls": llm_calls}

    graph = StateGraph(LoopState)
    graph.add_node("search", search_node)
    graph.add_node("evaluate", evaluate_node)
    graph.add_node("findings", findings_node)
    graph.add_edge(START, "search")
    graph.add_edge("search", "evaluate")
    graph.add_conditional_edges(
        "evaluate",
        lambda state: "finish" if state["stop_reason"] else "retry",
        {"finish": "findings", "retry": "search"},
    )
    graph.add_edge("findings", END)
    initial_state: LoopState = {
        "question": question.strip(), "query": question.strip(),
        "queries": [], "evidences": [], "history": [],
        "evaluation": None, "findings": None,
        "rounds": 0, "llm_calls": 0, "stop_reason": "",
        "generation_errors": [],
    }
    if previous_result:
        # 청크 원문은 실행 중 메모리로만 넘기고 상위 Finding에는 검색어·청크 ID만 기록한다.
        old_evidences = previous_result.get("evidences", [])
        if target and any(not _same_filing(e, target) for e in old_evidences):
            raise ValueError("이전 검색 근거의 접수번호가 다릅니다.")
        initial_state.update(evidences=old_evidences,
            queries=list(previous_result.get("queries", [])),
            history=list(previous_result.get("history", [])), evaluation=previous_result.get("evaluation"))
    state = graph.compile().invoke(initial_state, {"recursion_limit": 2 * max_rounds + 5})
    report_progress(progress, f"조사 종료 · {state['stop_reason']} · 검색 {state['rounds']}회 · "
                    f"LLM 호출 {state['llm_calls']}회 · 누적 근거 {len(state['evidences'])}개")
    return {
        "question": state["question"], "mode": "iterative_research",
        "model": model_label(findings_model),
        "evaluator_model": model_label(evaluator_model),
        "stop_reason": state["stop_reason"], "tool_calls": state["rounds"],
        "max_rounds": max_rounds, "llm_calls": state["llm_calls"],
        "evidence_count": len(state["evidences"]), "evidences": state["evidences"],
        "evaluation": state["evaluation"], "history": state["history"],
        "history_start": len((previous_result or {}).get("history", [])),
        "queries": state["queries"],
        "generation_errors": state["generation_errors"],
        "findings": state["findings"], "numeric_verification": "not_performed",
        "collection": getattr(getattr(search_function, "__self__", None), "collection_name", selected_collection),
    }
