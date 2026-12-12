"""검색 근거를 바탕으로 답변 초안을 생성하고 출처 표기의 유효성을 검사합니다."""

import json
import re
from pathlib import Path
from typing import Literal

from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ConfigDict, Field

from fin_research.llm.client import structured

PROMPT_PATH = (
    Path(__file__).resolve().parents[4]
    / "configs/prompts/research/loop_findings.md"
)
CARDS_PROMPT_PATH = PROMPT_PATH.with_name("loop_findings_cards.md")


class GroundedAnswer(BaseModel):
    """검색 근거로 작성한 답변 초안이며, 수치 검증 수행 여부는 별도 결과로 관리합니다."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["draft", "insufficient_evidence"]
    answer: str = Field(min_length=1, description="한국어 답변. 근거를 사용한 문장에 [S1]처럼 표기")
    evidence_ids: list[str] = Field(description="실제로 인용한 근거 ID 목록")
    limitations: list[str] = Field(description="누락된 정보나 검증하지 못한 내용")


def generate_findings(question: str, evidences: list[dict], model) -> GroundedAnswer:
    if not evidences:
        return GroundedAnswer(
            status="insufficient_evidence",
            answer="검색된 근거가 없어 답변을 작성할 수 없습니다.",
            evidence_ids=[],
            limitations=["관련 공시 근거를 추가로 확보해야 합니다."],
        )

    prompt = ChatPromptTemplate.from_messages([
        ("system", PROMPT_PATH.read_text(encoding="utf-8")),
        ("human", "질문\n{question}\n\n검색 근거 JSON\n{evidences}"),
    ])
    structured_model = structured(model, GroundedAnswer)
    chain = prompt | structured_model
    result = chain.invoke({
        "question": question,
        "evidences": json.dumps(evidences, ensure_ascii=False),
    })
    result = GroundedAnswer.model_validate(result)

    available = {item["evidence_id"] for item in evidences}
    return normalize_citations(result, available)


_CITATION = re.compile(r"\[([^\[\]]*?\bS\d+\b[^\[\]]*?)\]")  # [S1], [S1, S3], [S1·S3]
_SOURCE_ID = re.compile(r"\bS\d+\b")


def inline_citations(answer: str) -> list[str]:
    """답변 본문의 대괄호 안 출처 번호 (등장 순서, 중복 제거). '갤럭시 S25' 같은 본문 단어는 제외."""
    ids = [i for group in _CITATION.findall(answer) for i in _SOURCE_ID.findall(group)]
    return list(dict.fromkeys(ids))


def normalize_citations(result: GroundedAnswer, available: set[str]) -> GroundedAnswer:
    """출처 표기를 검사하되, 형식만 어긋난 맞는 답은 버리지 않고 바로잡는다.

    오류로 처리 (findings_node가 한 번 다시 요청):
      - 검색 결과에 없는 출처 ID를 쓴 경우 (지어낸 인용)
      - draft인데 출처가 하나도 없는 경우
    바로잡음:
      - 본문에 [S#]가 없고 evidence_ids만 있으면 → 답변 끝에 [S1, S2]를 붙인다
      - 둘 다 있는데 목록이 다르면 → 본문 표기를 기준으로 evidence_ids를 맞춘다
    """
    listed = list(dict.fromkeys(result.evidence_ids))
    inline = inline_citations(result.answer)
    unknown = sorted({*listed, *inline} - available)
    if unknown:
        raise ValueError(f"모델이 검색 결과에 없는 출처 ID를 인용했습니다: {', '.join(unknown)}")
    if result.status == "draft" and not listed and not inline:
        raise ValueError("답변 초안에 출처가 없습니다.")
    if listed and not inline:
        return result.model_copy(update={"answer": f"{result.answer.rstrip()} [{', '.join(listed)}]"})
    if inline != listed:
        return result.model_copy(update={"evidence_ids": inline})
    return result


# ---------- 사실 카드 형식 (SAI Research Office number_mode='cards') ----------

class CardQuote(BaseModel):
    """근거 원문에서 글자 그대로 옮긴 숫자 하나."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^q\d+$", description="문장에서 {q1}처럼 가리킬 인용 번호")
    label: str = Field(description="항목명. 예: 연결 영업이익 증가액")
    period: Literal["current", "prior", "change"] = Field(description="current 당기, prior 전기, change 증감")
    evidence_id: str = Field(description="숫자가 있는 근거 ID. 예: S4")
    source_text: str = Field(description="근거 원문에 적힌 글자 그대로. 예: '1,121,395', '2,754억 원'")
    unit: str = Field(description="원문 표기 그대로의 단위. 예: '백만원', '억 원', '%', '%p', '건'")
    direction: Literal["increase", "decrease", "none"] = Field(description="증감 인용의 방향. period가 change면 increase(증가) 또는 decrease(감소), 아니면 none. 원문이 감소액을 양수로 적어도 decrease")


class CardStatement(BaseModel):
    """숫자 없이 {q#}로 인용을 가리키는 설명 문장."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(description="한국어 문장. 숫자 대신 {q1}, 근거 표기 없이")
    evidence_ids: list[str] = Field(description="이 문장의 근거 ID")


class CardAnswer(BaseModel):
    """질문 하나의 답: 인용 숫자, 설명 문장, 찾지 못한 부분."""

    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "partial", "not_found"]
    quotes: list[CardQuote]
    statements: list[CardStatement]
    missing: list[str] = Field(description="찾지 못한 부분. 짧은 명사구")


def card_prompt_input(question: str, evidences: list[dict], notes=(), human_feedback: str = "") -> str:
    """질문·사람 의견·검증 지적·근거를 서로 다른 칸으로 넘긴다."""
    parts = [f"질문\n{question}"]
    if human_feedback:
        parts.append(f"[사람 총괄 의견]\n{human_feedback}")
    if notes:
        parts.append("[이전 답변의 검증 지적]\n" + "\n".join(f"- {n}" for n in notes))
    parts.append("검색 근거 JSON\n" + json.dumps(evidences, ensure_ascii=False))
    return "\n\n".join(parts)


def check_card_answer(answer: CardAnswer, available: set[str]) -> CardAnswer:
    """없는 근거 ID와 빈 답을 오류로 본다(한 번 다시 요청). 인용 글자·단위 검사는 Office가 한다."""
    used = {q.evidence_id for q in answer.quotes} | {e for s in answer.statements for e in s.evidence_ids}
    unknown = sorted(used - available)
    if unknown:
        raise ValueError(f"검색 결과에 없는 근거 ID를 썼습니다: {', '.join(unknown)}")
    if answer.status != "not_found" and not answer.statements:
        raise ValueError("answered·partial 답에는 문장이 필요합니다.")
    if any(not s.evidence_ids for s in answer.statements):
        raise ValueError("모든 문장에 evidence_ids가 필요합니다.")
    undirected = [q.key for q in answer.quotes if q.period == "change" and q.direction == "none"]
    if undirected:
        raise ValueError(f"증감 인용에는 direction(increase·decrease)이 필요합니다: {', '.join(undirected)}")
    if answer.status == "not_found":
        return answer.model_copy(update={"quotes": [], "statements": []})
    return answer


def generate_card_findings(question: str, evidences: list[dict], model, notes=(), human_feedback: str = "") -> CardAnswer:
    """카드 형식 답변. 문장에는 숫자가 없고 숫자는 원문 글자 인용으로만 낸다."""
    if not evidences:
        return CardAnswer(status="not_found", quotes=[], statements=[], missing=["관련 공시 근거"])
    # 프롬프트 본문의 {q1}·{q1|abs}는 지시 예시다. 템플릿 변수로 읽히지 않게 메시지 객체로 넣는다.
    prompt = ChatPromptTemplate.from_messages([
        SystemMessage(content=CARDS_PROMPT_PATH.read_text(encoding="utf-8")), ("human", "{content}")])
    result = (prompt | structured(model, CardAnswer)).invoke(
        {"content": card_prompt_input(question, evidences, notes, human_feedback)})
    return check_card_answer(CardAnswer.model_validate(result), {e["evidence_id"] for e in evidences})


def card_as_findings(answer: CardAnswer) -> dict:
    """기존 GroundedAnswer 자리에 넣을 dict. 기존 완료 판정이 그대로 동작하게 상태·근거를 맞추고 card_answer를 덧붙인다."""
    lines = [s.text + " [" + ", ".join(s.evidence_ids) + "]" for s in answer.statements]
    ids = list(dict.fromkeys(e for s in answer.statements for e in s.evidence_ids))
    return {"status": "insufficient_evidence" if answer.status == "not_found" else "draft",
            "answer": "\n".join(lines) or "확보한 근거만으로는 질문에 대한 답변을 확정할 수 없습니다.",
            "evidence_ids": ids, "limitations": list(answer.missing), "card_answer": answer.model_dump()}


def remap_card(card: dict | None, mapping: dict[str, str]) -> dict | None:
    """카드 답변의 근거 ID를 상위 번호로 바꾼다. 없는 ID는 오류다."""
    if not card:
        return card
    def one(identifier: str) -> str:
        if identifier not in mapping:
            raise ValueError(f"카드 답변에 확보하지 않은 근거가 있습니다: {identifier}")
        return mapping[identifier]
    return {**card, "quotes": [{**q, "evidence_id": one(q["evidence_id"])} for q in card["quotes"]],
            "statements": [{**s, "evidence_ids": [one(e) for e in s["evidence_ids"]]} for s in card["statements"]]}
