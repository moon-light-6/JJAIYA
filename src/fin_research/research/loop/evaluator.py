"""질문과 누적 근거를 비교해 답변 가능 여부와 다음 검색어를 평가합니다."""

import json
from contextvars import ContextVar
from pathlib import Path

from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ConfigDict, Field

from fin_research.llm.client import structured

PROMPT_PATH = (
    Path(__file__).resolve().parents[4]
    / "configs/prompts/research/loop_evaluator.md"
)
EVALUATION_CONTEXT = ContextVar('evidence_evaluation_context', default=None)


def evidence_packet(evidences, context=None, limit=12000):
    """새 근거·이전에 인용한 원문을 우선해 완전한 청크만 전달하고 생략 범위를 명시한다."""
    context = context or {}
    previous = context.get('previous') or {}
    relevant = set(previous.get('evidence_ids', []))
    fresh = set(context.get('new_ids', []))
    # 새 원문과 이전에 중요하다고 판단한 원문을 함께 검토한다. 과거 요약만으로 충분 판정하지 않는다.
    old = [e for e in evidences if e['evidence_id'] in relevant]
    new = [e for e in evidences if e['evidence_id'] in fresh]
    priority = []
    for i in range(max(len(old),len(new))):
        if i<len(new): priority.append(new[i])
        if i<len(old): priority.append(old[i])
    priority += list(evidences)
    selected,seen,size = [],set(),0
    for e in priority:
        if e['evidence_id'] in seen: continue
        seen.add(e['evidence_id'])
        # 원문 해석에 필요한 표·헤더 정보는 유지하고 검색 점수·임베딩·중복 경로는 제외한다.
        card = {k:v for k,v in e.items() if k in ('evidence_id','source_file','source_xpath','pdf_page',
            'chunk_id','text','section_path','table_structure','table_layout_version','metadata')}
        if isinstance(card.get('metadata'),dict):
            card['metadata'] = {k:v for k,v in card['metadata'].items() if k in ('company','corp_code','fiscal_year',
                'statement_scope','rcept_no','section_path','table_headers','unit','period','table_structure')}
        count = len(json.dumps(card,ensure_ascii=False,default=str))
        if size+count>limit: continue
        selected.append(card);size+=count
    return {'items':selected,'previous_evaluation':previous,
        'coverage':{'total':len(evidences),'provided':len(selected),'omitted':len(evidences)-len(selected),
                    'rule':'제공한 원문에 근거해 판단한다. 생략 원문을 확인했다고 주장하지 않는다.'}}


class EvidenceEvaluation(BaseModel):
    """근거 충분성에 대한 모델 평가이며 공식 수치 검증과 구분합니다."""

    model_config = ConfigDict(extra="forbid")
    sufficient: bool
    reason: str = Field(min_length=1, description="평가 이유")
    evidence_ids: list[str] = Field(description="질문에 직접 관련된 제공 근거 ID")
    missing_items: list[str] = Field(description="답변을 위해 추가로 필요한 정보")
    next_query: str | None = Field(description="근거 부족 시 사용할 새로운 검색어. 종료 시 null")


def evaluate_evidence(
    question: str, evidences: list[dict], previous_queries: list[str], model,
) -> EvidenceEvaluation:
    prompt = ChatPromptTemplate.from_messages([
        ("system", PROMPT_PATH.read_text(encoding="utf-8")),
        ("human", "원래 질문\n{question}\n\n이전 검색어\n{queries}\n\n누적 근거\n{evidences}"),
    ])
    chain = prompt | structured(model, EvidenceEvaluation)
    packet = evidence_packet(evidences,EVALUATION_CONTEXT.get())
    result = EvidenceEvaluation.model_validate(chain.invoke({
        "question": question,
        "queries": json.dumps(previous_queries[-6:], ensure_ascii=False),
        "evidences": json.dumps(packet, ensure_ascii=False),
    }))
    available = {item["evidence_id"] for item in packet['items']}
    return normalize_evaluation(result, available)


def normalize_evaluation(result: EvidenceEvaluation, available: set[str]) -> EvidenceEvaluation:
    """모델 평가의 모순을 예외 대신 보정한다. 예외를 던지면 이미 찾은 근거까지 버리고 질문 전체가 실패한다.

    - 검색되지 않은 출처 ID는 빼고, reason에 뺀 ID를 남긴다
    - '충분'인데 쓸 출처가 하나도 없으면 '부족'으로 바꾼다 (다음 검색어가 있으면 재검색)
    - '충분'인데 missing_items가 남아 있으면 부족으로 정정한다.
      원문 근거와 기존 숫자는 보존하고, 상위 결과는 전체 완료로 승격하지 않는다.
    """
    known = [evidence_id for evidence_id in result.evidence_ids if evidence_id in available]
    dropped = [evidence_id for evidence_id in result.evidence_ids if evidence_id not in available]
    updates: dict = {}
    if dropped:
        updates["evidence_ids"] = known
        updates["reason"] = f"{result.reason} (검색되지 않은 출처 {', '.join(dropped)} 제외)"
    if result.sufficient and not known:
        updates["sufficient"] = False
        updates["missing_items"] = result.missing_items or ["답변에 사용할 출처가 지정되지 않았습니다."]
    elif result.sufficient and result.missing_items:
        # 부분 근거는 보존하되 필수 요구가 남은 상태를 전체 완료로 승격하지 않는다.
        updates["sufficient"] = False
    return result.model_copy(update=updates) if updates else result
