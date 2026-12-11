"""claim_extract 노드: PDF 텍스트에서 숫자 주장을 추출한다.

① 페이지를 [p.N] 표시와 함께 묶어 LLM(claim_extractor)에 동시에 보낸다
② LLM은 주장을 '뽑기'만 한다 (ClaimExtraction). 결과는 코드가 다시 확인한다
   - ground_claim: 원문 문장이 실제로 PDF에 있는지 (지어낸 주장 제거, 쪽 번호 보정)
   - fill_value:   '32조 7,260억'처럼 LLM이 놓치기 쉬운 금액을 코드가 다시 읽기
   - dedupe:       요약·본문에 반복된 같은 주장 하나로
③ Command로 주장마다 verify_claim에 Send (주장이 없으면 aggregate로)
"""
from __future__ import annotations

import asyncio
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Literal, NamedTuple

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command, Send

from fin_research.companies import available_years, find_companies
from fin_research.llm.budget import BudgetExceeded, load_budget_config
from fin_research.llm.output_parser import OutputParseError, ainvoke_structured
from fin_research.llm.router import get_llm_for_role
from fin_research.research.nodes.common import get_budget, load_prompt
from fin_research.verify.numbers import UNIT_SCALE, normalize_unit, to_won
from fin_research.verify.state import (
    ClaimDraft,
    ClaimExtraction,
    ClaimVerifyInput,
    VerifyState,
    number_claims,
)

DEFAULTS = {"max_claims": 40, "max_concurrent_extract": 4, "batch_max_chars": 6000}
BUDGET_EXCEEDED_MARK = "[예산 초과]"

Page = tuple[int, str]  # (쪽 번호, 텍스트)


def verify_settings() -> dict:
    return {**DEFAULTS, **(load_budget_config().get("verify") or {})}


def extraction_limits(llm, settings: dict, model_key: str | None = None) -> tuple[int, int]:
    """Qwen과 기존 GPT의 입력 묶음 크기·동시 추출 수를 구분한다."""
    is_qwen = model_key == "qwen" or str(getattr(llm, "model_name", "")).startswith("Qwen/")
    if is_qwen:
        # Qwen3.5-4B는 단일 GPU의 첫 실험에서 묶음 하나씩 처리한다.
        size = settings.get("qwen_batch_max_chars", 3000)
        concurrency = settings.get("qwen_max_concurrent_extract", 1)
    else:
        # 기존 GPT 모델의 처리 크기·동시 호출 수를 보존한다.
        size, concurrency = settings["batch_max_chars"], settings["max_concurrent_extract"]
    if type(size) is not int or size <= 0 or type(concurrency) is not int or concurrency <= 0:
        raise ValueError("추출 묶음 크기와 동시 호출 수는 양의 정수여야 합니다.")
    return size, concurrency


# ─────────────────────────── 입력 준비 (순수 함수) ───────────────────────────

def load_pages(path: str | Path) -> list[Page]:
    """PDF 또는 API가 저장한 추출 JSON({job_id}_pages.json) → 빈 쪽을 뺀 (쪽, 텍스트) 목록."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        from fin_research.ingestion.pdf_parser import extract_pdf_pages  # PyMuPDF는 필요할 때만

        data = extract_pdf_pages(path)
    pages = data.get("pages") if isinstance(data, dict) else None
    if not isinstance(pages, list):
        raise ValueError(f"페이지 목록이 없습니다: {path}")
    return [
        (int(p["page_number"]), str(p.get("text") or ""))
        for p in pages
        if not p.get("is_blank") and str(p.get("text") or "").strip()
    ]


def _page_blocks(number: int, text: str, max_chars: int) -> list[str]:
    """한 쪽이 묶음 크기보다 길면 줄 단위로 나눈다.

    나눈 조각에도 같은 [p.N] 표시를 달아 원문 대조(ground_claim)와 쪽 번호가 그대로 맞는다.
    한 줄이 묶음 크기보다 길면 그 줄은 자르지 않고 혼자 둔다.
    """
    marker = f"[p.{number}]\n"
    whole = marker + text.strip()
    if len(whole) <= max_chars:
        return [whole]
    blocks: list[str] = []
    lines: list[str] = []
    for line in text.strip().splitlines():
        if lines and len(marker) + len("\n".join([*lines, line])) > max_chars:
            blocks.append(marker + "\n".join(lines))
            lines = []
        lines.append(line)
    if lines:
        blocks.append(marker + "\n".join(lines))
    return blocks


def batch_pages(pages: list[Page], max_chars: int = DEFAULTS["batch_max_chars"]) -> list[str]:
    """쪽마다 [p.N] 표시를 붙여 글자 수 기준으로 묶는다. 긴 쪽은 줄 단위로 나눈다."""
    batches: list[str] = []
    current: list[str] = []
    size = 0
    for number, text in pages:
        for block in _page_blocks(number, text, max_chars):
            if current and size + len(block) > max_chars:
                batches.append("\n\n".join(current))
                current, size = [], 0
            current.append(block)
            size += len(block)
    if current:
        batches.append("\n\n".join(current))
    return batches


_PAGE_MARK = re.compile(r"^\[p\.(\d+)\]$")


def split_batch(batch: str) -> tuple[str, str] | None:
    """묶음을 내용 줄 기준으로 반으로 나눈다. 각 절반은 줄마다 원래 [p.N] 표시를 유지한다.

    응답이 출력 한도에서 잘리면 같은 묶음을 다시 보내도 같은 곳에서 잘린다. 그래서 묶음을 줄여 다시 뽑는다.
    내용 줄이 2개 미만이면 더 나눌 수 없어 None.
    """
    rows: list[tuple[int | None, str]] = []
    page: int | None = None
    for line in batch.splitlines():
        mark = _PAGE_MARK.match(line.strip())
        if mark:
            page = int(mark[1])
        elif line.strip():
            rows.append((page, line))
    if len(rows) < 2:
        return None

    def build(part: list[tuple[int | None, str]]) -> str:
        out: list[str] = []
        last: object = object()
        for number, line in part:
            if number != last and number is not None:
                out.append(("\n" if out else "") + f"[p.{number}]")
            last = number
            out.append(line)
        return "\n".join(out)

    middle = len(rows) // 2
    return build(rows[:middle]), build(rows[middle:])


# ─────────────────────────── 후처리 (순수 함수, LLM을 믿지 않는 부분) ───────────────────────────

def _compact(text: str | None) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def ground_claim(draft: ClaimDraft, pages: dict[int, str]) -> ClaimDraft | None:
    """원문 문장이 그 쪽에 있으면 그대로, 다른 쪽에 있으면 쪽 번호를 고치고, 어디에도 없으면 None.

    공백·줄바꿈만 무시하고 비교한다 (PDF 줄바꿈과 LLM 띄어쓰기가 달라도 같은 문장으로 본다).
    """
    key = _compact(draft.text)
    if not key:
        return None
    if draft.page in pages and key in _compact(pages[draft.page]):
        return draft
    for number, text in pages.items():
        if key in _compact(text):
            return draft.model_copy(update={"page": number})
    return None


# '32조 7,260억', '2.2조', '△1,345억'처럼 조·억·만이 이어진 금액 하나
_AMOUNT_SPAN = re.compile(r"([△▲\-－−]?)\s*((?:\d[\d,]*(?:\.\d+)?\s*(?:조|억|만)\s*)+)")
_AMOUNT_PART = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(조|억|만)")
_PART_UNIT = {"조": "조원", "억": "억원", "만": "만원"}


class _Span(NamedTuple):
    start: int
    value: float
    unit: str  # 금액에 나온 가장 작은 단위
    parts: tuple[tuple[float, str], ...]  # '41조 845억' → ((41, '조원'), (845, '억원'))


def _amount_spans(text: str) -> list[_Span]:
    spans: list[_Span] = []
    for match in _AMOUNT_SPAN.finditer(text):
        sign, span = match.groups()
        parts = [(Decimal(n.replace(",", "")), _PART_UNIT[u]) for n, u in _AMOUNT_PART.findall(span)]
        smallest = min((u for _, u in parts), key=lambda u: UNIT_SCALE[u])
        total = sum(n * UNIT_SCALE[u] for n, u in parts) / UNIT_SCALE[smallest]
        spans.append(_Span(
            match.start(), float(-total if sign else total), smallest,
            tuple((float(-n if sign else n), u) for n, u in parts),
        ))
    return spans


def korean_amounts(text: str) -> list[tuple[float, str]]:
    """문장 속 조·억·만 금액들을 (값, 단위)로.

    '32조 7,260억' → (327260, '억원'): 정밀도(±0.5억)를 잃지 않으려고 원으로 바꾸지 않는다.
    """
    return [(s.value, s.unit) for s in _amount_spans(text)]


# 조·억·만 없이 적은 금액: '5,406백만원', '(384)백만원', '102,420,702,080원'
_PLAIN_AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*\)?\s*(백만\s*원|십억\s*원|천\s*원|원)")


def _written_as_is(text: str, value: float, unit: str | None) -> bool:
    """LLM이 읽은 값이 그 단위 그대로 문장에 적혀 있는지."""
    canonical = normalize_unit(unit)
    return any(normalize_unit(found.replace(" ", "")) == canonical
               and Decimal(number.replace(",", "")) == abs(Decimal(str(value)))
               for number, found in _PLAIN_AMOUNT.findall(text))


def amount_for_item(text: str, item: str) -> tuple[float, str] | None:
    """문장에서 이 항목의 금액. 금액이 하나면 그것, 여럿이면 항목 이름 바로 뒤의 첫 금액.

    '자산총계는 41조 845억원, 부채총계는 12.1조원' + '부채총계' → (12.1, '조원').
    항목 이름이 문장에 없으면(매출액 ↔ '영업수익(매출)') 정할 수 없어 None.
    """
    spans = _amount_spans(text)
    # '영업이익 11억원에 기타수익 5,406백만원'처럼 다른 표기의 금액이 있으면 하나뿐이라고 보지 않는다.
    if len(spans) == 1 and not _PLAIN_AMOUNT.search(text):
        return spans[0].value, spans[0].unit
    position = text.find(item.strip()) if item and item.strip() else -1
    if position < 0:
        return None
    after = [s for s in spans if s.start >= position + len(item.strip())]
    return (after[0].value, after[0].unit) if after else None


def _whole_amount(value: float | None, unit: str | None, spans: list[_Span]) -> tuple[float, str] | None:
    """LLM 값이 섞인 금액의 한 조각이면 전체 금액. '41조 845억' 중 (41, 조원)이나 (845, 억원) → (410845, 억원)."""
    canonical = normalize_unit(unit)
    for span in spans:
        if len(span.parts) > 1 and (value, canonical) in span.parts:
            return span.value, span.unit
    return None


def fill_value(draft: ClaimDraft) -> ClaimDraft:
    """문장에서 이 항목의 조·억·만 금액을 코드가 정할 수 있으면 그 값과 단위를 쓴다.

    - LLM이 value를 비웠으면 채운다 ('32조 7,260억'은 프롬프트에서 null로 두라고 했다)
    - LLM 값이 다르면 바로잡는다 (환산 실수, 자릿수 누락)
    - 값이 같아도 단위는 원문 단위로 되돌린다: LLM이 2.2조를 2.2e12원으로 바꾸면
      허용 오차가 ±0.05조에서 ±0.5원이 되어 반올림한 주장이 모두 불일치가 된다
    - 금액이 여러 개인데 항목 이름으로 정할 수 없는 문장, 비율(%)은 LLM 값을 그대로 둔다
      ('영업이익은 2.2조원으로 전년 1.98조원 대비'의 전기 주장 1.98을 2.2로 덮어쓰지 않도록,
       금액이 여럿일 때는 LLM 값이 비어 있을 때만 채운다)
    """
    # 금액 단위이거나 값이 비어 있을 때만 바로잡는다. 단위 없는 숫자(비율일 수 있음)는 건드리지 않는다.
    if normalize_unit(draft.unit) not in UNIT_SCALE and draft.value is not None:
        return draft
    # 원·백만원·십억원으로 적힌 값을 옳게 읽었으면 같은 문장의 억 단위 금액(다른 항목)으로 덮어쓰지 않는다.
    if draft.value is not None and _written_as_is(draft.text, draft.value, draft.unit):
        return draft
    spans = _amount_spans(draft.text)
    # LLM이 '41조 845억'을 41조와 845억 두 주장으로 쪼갠 경우 → 둘 다 전체 금액으로 (dedupe가 하나로 합친다)
    found = _whole_amount(draft.value, draft.unit, spans)
    if found is None and len(spans) > 1 and draft.value is not None:
        return draft
    found = found or amount_for_item(draft.text, draft.item)
    if found is None:
        return draft
    value, unit = found
    # 명시적인 손실·적자에서 읽은 음수를 단위 정규화 과정이 양수로 바꾸지 않게 한다.
    if draft.value is not None and draft.value < 0 and value > 0 and re.search(r'손실|적자', draft.text):
        value = -value
    if draft.value == value and normalize_unit(draft.unit) == unit:
        return draft
    return draft.model_copy(update={"value": value, "unit": unit})


def classify_change(draft: ClaimDraft) -> ClaimDraft:
    """금액 바로 뒤에 명시된 증감을 전기 잔액과 구분한다. 모호한 문장은 임의 판정하지 않는다."""
    if draft.value is None:
        return draft
    for span, match in zip(_amount_spans(draft.text), _AMOUNT_SPAN.finditer(draft.text)):
        if normalize_unit(draft.unit) != normalize_unit(span.unit) or abs(draft.value) != abs(span.value):
            continue
        direction = re.match(r'(?:원)?\s*(감소|줄|증가|늘)', draft.text[match.end():])
        if direction:
            sign = -1 if direction[1] in ('감소', '줄') else 1
            # '전년 대비'의 비교 대상을 전기 실적으로 오인한 경우만 당기로 돌린다.
            # 문장이 명시적으로 전기 실적을 설명하면 기간을 유지한다.
            current_comparison = (draft.year is None and '전년 대비' in draft.text
                                  and not re.search(r'전기|지난해|작년|전년도', draft.text))
            return draft.model_copy(update={'value_kind':'change','value':sign * abs(draft.value),
                                            'period':'current' if current_comparison else draft.period})
    return draft


def dedupe(drafts: list[ClaimDraft]) -> list[ClaimDraft]:
    """같은 (항목, 원 단위 값, 연도, 연결/별도, 기간)은 처음 나온 하나만 남긴다."""
    seen: set[tuple] = set()
    kept: list[ClaimDraft] = []
    for draft in drafts:
        won = to_won(draft.value, draft.unit)
        key = (_compact(draft.item),draft.base_item,draft.operation, draft.value_kind, round(won, 2) if won is not None else draft.text,
               draft.year, draft.scope, draft.period)
        if key not in seen:
            seen.add(key)
            kept.append(draft)
    return kept


_BOUND = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:%|조원|억원|억|백만원|천원|원|배)?\s*(?:이하|이상|미만|이내)")


def is_covenant_limit(draft: ClaimDraft) -> bool:
    """'부채비율 200% 이하 유지' 같은 약정 기준값. 회사의 실제 수치가 아니므로 DB와 대조하지 않는다."""
    if draft.value is None or not re.search(r"약정|유지|기한의\s*이익", draft.text):
        return False
    return any(float(number.replace(",", "")) == abs(draft.value) for number in _BOUND.findall(draft.text))


def postprocess(drafts: list[ClaimDraft], pages: list[Page], max_claims: int, coverage=None) -> tuple[list[ClaimDraft], list[str]]:
    """ground → fill → dedupe → 개수 제한. (남은 주장, 안내 메시지)."""
    by_page = dict(pages)
    grounded = [g for g in (ground_claim(d, by_page) for d in drafts) if g is not None]
    notes: list[str] = []
    if len(grounded) < len(drafts):
        notes.append(f"claim_extract: 원문에서 찾지 못한 주장 {len(drafts) - len(grounded)}개를 제외했습니다.")
    unique = dedupe([d for d in (classify_change(fill_value(d)) for d in grounded) if not is_covenant_limit(d)])
    if coverage is not None:
        coverage.update(extracted=len(drafts),grounded=len(grounded),unique=len(unique),
                        selected=min(len(unique),max_claims),omitted=max(0,len(unique)-max_claims),
                        rejected_unquoted=len(drafts)-len(grounded))
    if len(unique) > max_claims:
        notes.append(f"claim_extract: 주장 {len(unique)}개 중 앞의 {max_claims}개만 검증합니다.")
        unique = unique[:max_claims]
    return unique, notes


# ─────────────────────────── 기업 확정 ───────────────────────────

def resolve_company(name: str | None) -> tuple[dict | None, str | None]:
    """(기업, 오류). 이번 주는 입력(company)으로 받는다. PDF에서 찾기는 3주차."""
    if not name or not name.strip():
        return None, "claim_extract: 검증할 기업(company)이 지정되지 않았습니다."
    candidates = find_companies(name)
    if len(candidates) != 1:
        found = ", ".join(c["name"] for c in candidates) or "없음"
        return None, f"claim_extract: 기업 '{name}'을 하나로 정할 수 없습니다 (후보: {found})."
    if not available_years(candidates[0]):
        return None, f"claim_extract: {candidates[0]['name']}은 수집된 사업보고서가 없습니다."
    return candidates[0], None


# ─────────────────────────── 노드 ───────────────────────────

def _stop(errors: list[str], **update) -> Command:
    """검증할 주장이 없으면 aggregate로 가서 빈 요약이라도 만든다."""
    return Command(update={"claims": [], "errors": errors,'warnings':[],'coverage':{'selected':0}, "step": "claim_extract", **update}, goto="aggregate")


MAX_SPLIT_DEPTH = 2  # 응답이 깨진 묶음을 반으로 나누는 최대 횟수 (묶음 1개 → 최대 4개)


async def _extract_batches(llm, system: str, company: str, batches: list[str], concurrency: int):
    semaphore = asyncio.Semaphore(max(1, concurrency))

    async def call(batch: str, max_retries: int) -> ClaimExtraction:
        async with semaphore:
            messages = [SystemMessage(system), HumanMessage(f"기업: {company}\n\n보고서 내용:\n{batch}")]
            return await ainvoke_structured(llm, messages, ClaimExtraction, max_retries=max_retries)

    async def run(batch: str, depth: int = 0) -> ClaimExtraction:
        halves = split_batch(batch) if depth < MAX_SPLIT_DEPTH else None
        if halves is None:
            return await call(batch, max_retries=2)  # 더 나눌 수 없으면 기존처럼 자기 교정 재시도
        try:
            # 잘린 응답은 같은 묶음으로 다시 보내도 같은 곳에서 잘린다. 한 번만 보내고 실패하면 나눈다.
            return await call(batch, max_retries=0)
        except OutputParseError:
            parts = [await run(half, depth + 1) for half in halves]
            return ClaimExtraction(claims=[claim for part in parts for claim in part.claims])

    return await asyncio.gather(*(run(b) for b in batches), return_exceptions=True)


async def claim_extract_node(
    state: VerifyState, config: RunnableConfig
) -> Command[Literal["verify_claim", "aggregate"]]:
    company, error = resolve_company(state.get("company"))
    if error:
        return _stop([error])
    fiscal_year = max(available_years(company))
    rcept_no = ((company.get("reports") or {}).get(str(fiscal_year)) or {}).get("rcept_no")
    target = {"company": company["name"], "corp_code": company["corp_code"],
              "fiscal_year": fiscal_year, "rcept_no": rcept_no}

    try:
        pages = load_pages(state["pdf_path"])
    except Exception as e:  # PDF 손상·경로 오류·JSON 형식 오류 모두 사용자에게 알리고 멈춘다
        return _stop([f"claim_extract: PDF를 읽지 못했습니다 ({type(e).__name__}: {e})"], **target)
    if not pages:
        return _stop(["claim_extract: 텍스트가 있는 쪽이 없습니다 (스캔 PDF일 수 있습니다)."], **target)

    settings = verify_settings()
    # 기존 GPT 모델 호출 보존: 이전에는 이 역할이 models.yaml의 small(GPT)을 가리켰다.
    # llm = get_llm_for_role("claim_extractor", budget=get_budget(config))
    # 새 Qwen 모델 호출: 기본 역할 설정을 따르며 CLI에서 small을 지정하면 GPT 비교가 가능하다.
    model_key = ((config or {}).get("configurable") or {}).get("claim_model_key")
    options = {"model_key": model_key} if model_key is not None else {}
    llm = get_llm_for_role("claim_extractor", budget=get_budget(config), **options)
    batch_size, concurrency = extraction_limits(llm, settings, model_key)
    results = await _extract_batches(
        llm, load_prompt("claim_extract", folder="verify"), company["name"],
        batch_pages(pages, batch_size), concurrency,
    )

    drafts: list[ClaimDraft] = []
    errors: list[str] = []
    for index, result in enumerate(results, start=1):
        if isinstance(result, ClaimExtraction):
            drafts.extend(result.claims)
        elif isinstance(result, BudgetExceeded):
            # 이미 뽑은 주장은 살리고, 예산 초과는 결과에 남긴다
            errors.append(f"claim_extract: {BUDGET_EXCEEDED_MARK} {index}번째 묶음을 처리하지 못했습니다 ({result})")
        elif isinstance(result, OutputParseError):
            errors.append(f"claim_extract: {index}번째 묶음 응답을 해석하지 못했습니다 ({result})")
        else:
            raise result  # 예상하지 못한 오류(네트워크 등)는 숨기지 않는다

    coverage={}
    kept, notes = postprocess(drafts, pages, settings["max_claims"],coverage)
    claims = number_claims(kept)
    sends = [
        Send("verify_claim", ClaimVerifyInput(claim=claim, corp_code=target["corp_code"],
                                              fiscal_year=fiscal_year, rcept_no=rcept_no))
        for claim in claims
    ]
    return Command(
        update={"claims": claims, "errors": errors,'warnings':notes,'coverage':coverage, "step": "claim_extract", **target},
        goto=sends or "aggregate",
    )
