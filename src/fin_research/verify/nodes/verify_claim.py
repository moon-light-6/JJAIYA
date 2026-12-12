"""verify_claim 노드: 주장 하나를 DB 기준값과 비교해 Verdict를 만든다.

claim_extract가 주장마다 Send로 병렬 실행한다. 1차 버전은 LLM을 쓰지 않는다.
  항목 이름 → accounts.find_alias / 비율 공식 → AccountStore.lookup(DB) → numbers.compare

판정 순서 (처음 걸리는 것):
  ① 숫자 없음                         → unverifiable
  ② 지원하지 않는 항목                → unverifiable
  ③ 보고서 연도·전년도가 아닌 연도     → unverifiable
  ④ 그 기업·연결별도 데이터가 DB에 없음 → not_found   (우리 데이터 문제)
  ⑤ 데이터는 있는데 그 항목 값이 없음   → unverifiable (금융지주의 매출액 등, 주장의 문제)
  ⑥ 단위 해석 불가                     → unverifiable
  ⑦ 비교 결과                          → match / mismatch
"""
from __future__ import annotations

import asyncio
import re
from decimal import Decimal
from functools import lru_cache
from typing import NamedTuple

from langchain_core.runnables import RunnableConfig

from fin_research.verify.accounts import (
    SCOPE_TO_FS_DIV,
    AccountStore,
    AccountValue,
    find_alias,
    normalize_name,
    AmbiguousAccountError,
)
from fin_research.tools.financial_expression import resolve_expression, calculate_period_change
from fin_research.verify.numbers import PERCENT, UNIT_SCALE, compare, normalize_unit, to_won
from fin_research.tools.money import (CStructuredAmount, DDocumentAmount, AmountBasis, AmountOrigin,
                                      compare_amounts, decimal_amount)
from fin_research.verify.state import Claim, ClaimVerifyInput, Verdict, VerifyEvidence
from fin_research.verify.measurement_basis import result_loss,lookup_for_claim,comparable_amount,statement_basis,stated_decrease

from fin_research.tools.metric_identity import metric_key, METRICS

DB_SOURCE = "fin.dart_financial_accounts"

# 기존 외부 참조 이름은 유지하되 공식·별칭의 원본은 공통 지표 정의 하나만 사용한다.
RATIOS = {alias: parts for key, (_, parts, names) in METRICS.items()
          if key != 'roe' for alias in names}
ROE_NAMES = set(METRICS['roe'][2])

try:  # DB 장애는 주장 하나의 not_found로 끝내고, 코드 버그(ValueError 등)는 숨기지 않는다
    import psycopg2

    DB_ERRORS: tuple[type[BaseException], ...] = (psycopg2.Error, RuntimeError, TimeoutError, OSError)
except ImportError:  # pragma: no cover
    DB_ERRORS = (RuntimeError, TimeoutError, OSError)


# ─────────────────────────── 도우미 (순수 함수) ───────────────────────────

@lru_cache(maxsize=1)
def _default_store() -> AccountStore:
    return AccountStore()


def get_account_store(config: RunnableConfig | None) -> AccountStore:
    """config["configurable"]["account_store"]. 병렬 노드가 같은 캐시를 쓰도록 그래프가 넣어 준다."""
    store = ((config or {}).get("configurable") or {}).get("account_store")
    return store or _default_store()


def format_won(won: float | None) -> str:
    """2208138388720 → '2.21조원', 58400000000 → '584억원', 50000000 → '5,000만원', 1234 → '1,234원'."""
    if won is None:
        return "-"
    if abs(won) >= 10**12:
        return f"{won / 10**12:,.2f}조원"
    if abs(won) >= 10**8:
        return f"{won / 10**8:,.0f}억원"
    if abs(won) >= 10**4:
        return f"{won / 10**4:,.0f}만원"
    return f"{won:,.0f}원"


def format_value(value: float | None, is_ratio: bool) -> str:
    if value is None:
        return "-"
    return f"{value:,.1f}%" if is_ratio else format_won(value)


def resolve_period(claim: Claim, fiscal_year: int) -> tuple[str | None, list[str]]:
    """(current/prior 또는 None=범위 밖, 가정 메모). year가 있으면 period보다 year를 믿는다."""
    if claim.year is not None:
        if claim.year == fiscal_year:
            return "current", []
        if claim.year == fiscal_year - 1:
            return "prior", []
        return None, []
    if claim.period == "prior":
        return "prior", [f"{fiscal_year - 1}년(전기)으로 가정"]
    return "current", [f"{fiscal_year}년으로 가정"]


_LOSS_IN_PARENS = re.compile(r"\(\s*손실\s*\)")


def signed_value(claim: Claim) -> float | None:
    """'영업손실 1,234억'(value=1234) → -1234. '영업이익(손실)'은 계정명이라 그대로."""
    value = claim.value
    if value is None:
        return None
    is_loss = result_loss(claim)
    return -value if is_loss and value > 0 else value


class Target(NamedTuple):
    is_ratio: bool
    label: str  # 화면에 보여 줄 기준 항목
    parts: tuple[str, ...]  # 조회할 항목 이름 (금액은 1개, 비율은 분자·분모)
    metric: str | None = None  # 표시 이름과 무관한 계산식 선택 기준


def resolve_target(item: str) -> Target | None:
    identity = metric_key(item)
    if identity:
        _, parts, _ = METRICS[identity]
        label = '당기순이익/평균자본총계' if identity == 'roe' else '/'.join(parts)
        return Target(True, label, parts, identity)
    spec = find_alias(item)
    if spec is None:
        return None
    return Target(False, spec.label, (item,))


def _verdict(claim: Claim, label: str, explanation: str, notes: list[str], **fields) -> Verdict:
    fields.setdefault('reason_code', {'match':'verified','mismatch':'numeric_mismatch',
                                      'not_found':'missing_data','unverifiable':'unsupported'}[label])
    evidence = [VerifyEvidence(id=f"{claim.id}.pdf", kind="pdf", pdf_page=claim.page)] if claim.page else []
    if fields.get("db_value_won") is not None:
        evidence.append(VerifyEvidence(id=f"{claim.id}.db", kind="db", source_file=DB_SOURCE))
    text = " · ".join([explanation, *notes])
    return Verdict(claim_id=claim.id, label=label, explanation=text, evidence=evidence, **fields)


# ─────────────────────────── 판정 (DB 조회는 store로) ───────────────────────────

def _judge(claim: Claim, store: AccountStore, corp_code: str, fiscal_year: int,
          rcept_no: str | None = None, source_evidences=()) -> Verdict:
    """주장 하나 → Verdict. DB 장애(DB_ERRORS)는 호출하는 쪽이 처리한다."""
    notes: list[str] = []
    value = signed_value(claim)
    # ① 숫자
    if value is None:
        return _verdict(claim, "unverifiable", "주장에서 숫자를 읽지 못했습니다", notes)
    # ② 항목
    expression=resolve_expression(claim.item,claim.operation,claim.base_item,claim.value_kind,statement_basis(claim))
    named_target = resolve_target(claim.item)
    if named_target and named_target.is_ratio:
        # 비율의 base_item은 분자 설명일 수 있다. 지표 자체를 영업이익 금액으로 바꾸지 않는다.
        from fin_research.tools.financial_expression import FinancialExpression
        expression = FinancialExpression(claim.item, claim.operation)
        target = named_target
    else:
        target = resolve_target(expression.item)
    if target and target.is_ratio and claim.unit and normalize_unit(claim.unit)!=PERCENT:
        return _verdict(claim,'unverifiable','비율 지표에 % 단위가 명시되지 않았습니다',notes,reason_code='unclear_basis')
    if target and target.is_ratio and not claim.unit:
        notes.append('비율 이름에 따라 % 단위로 가정')
    if (not target or not target.is_ratio) and expression.operation!='growth_rate' and normalize_unit(claim.unit)==PERCENT:
        return _verdict(claim,'unverifiable','금액 계정과 % 단위를 직접 비교하지 않습니다',notes,reason_code='unclear_basis')
    dynamic=target is None
    if dynamic and normalize_unit(claim.unit) not in UNIT_SCALE and expression.operation!='growth_rate':
        return _verdict(claim,'unverifiable',f"'{claim.item}'은(는) 원화 DB 계정 검증 지원 항목이 아닙니다",notes)
    if dynamic:
        target=Target(False,expression.item,(expression.item,))
    # ③ 연도 → 당기/전기
    period, assumed = resolve_period(claim, fiscal_year)
    if period is None:
        return _verdict(claim, "unverifiable",
                        f"{claim.year}년 자료는 {fiscal_year}년 사업보고서에 없습니다", notes, reason_code='unclear_basis')
    notes += assumed
    scope = claim.scope
    if scope == "unknown":
        notes.append("연결 기준으로 가정")
    # ④ 기업 데이터
    if not store.has_company_data(corp_code, fiscal_year, scope):
        basis = "별도" if SCOPE_TO_FS_DIV[scope] == "OFS" else "연결"
        return _verdict(claim, "not_found", f"{basis} 기준 재무 데이터가 적재되어 있지 않습니다", notes)
    # ⑤ 항목 값
    values: list[AccountValue] = []
    for part in target.parts:
        try:
            found = (store.lookup(corp_code,fiscal_year,part,scope,period) if target.is_ratio else
                     lookup_for_claim(store,claim,corp_code,fiscal_year,part,scope,period))
        except AmbiguousAccountError:
            return _verdict(claim,'unverifiable','계정 후보가 여러 개여서 기준을 확정하지 못했습니다',notes,reason_code='unclear_basis')
        if found is None:
            if statement_basis(claim)!='unknown':
                return _verdict(claim,'unverifiable','원문 표 종류에 맞는 기준값이 없어 다른 표의 동명 계정과 비교하지 않습니다',notes,reason_code='unclear_basis')
            explanation=(f"'{claim.item}'은(는) 검증 지원 항목이 아닙니다. 동일한 DB 계정도 찾지 못했습니다" if dynamic
                         else f"이 기업 재무제표에 '{part}' 항목이 없습니다")
            return _verdict(claim, "unverifiable", explanation, notes,reason_code='unsupported' if dynamic else 'missing_data')
        values.append(found)
    normalized=[v.amount if target.is_ratio else comparable_amount(claim,v) for v in values]
    if not target.is_ratio and statement_basis(claim)=='CF':
        from fin_research.verify.source_basis import cashflow_amount
        for index, found in enumerate(values):
            sourced = cashflow_amount(claim,found,source_evidences,corp_code,fiscal_year,rcept_no,period)
            if sourced is not None:
                normalized[index] = sourced
                notes.append('동일 공시 원문의 현금흐름 행과 금액·부호 기준 확인')
    if any(v is None for v in normalized):
        return _verdict(claim,'unverifiable','금액 자체와 현금흐름 조정의 부호 기준을 확정하지 못했습니다',notes,reason_code='unclear_basis')
    values=[v._replace(amount=amount) for v,amount in zip(values,normalized)]
    if expression.operation != 'level':
        if (expression.operation=='growth_rate' and normalize_unit(claim.unit)!=PERCENT) or (
                expression.operation=='difference' and normalize_unit(claim.unit) not in UNIT_SCALE):
            return _verdict(claim,'unverifiable','계산 종류와 주장 단위가 다릅니다.',notes,reason_code='unclear_basis')
        if target.is_ratio or period != 'current':
            return _verdict(claim, 'unverifiable', '비율 증감 또는 전기 증감액에는 추가 비교 자료가 필요합니다', notes,reason_code='missing_data')
        previous = lookup_for_claim(store,claim,corp_code,fiscal_year,target.parts[0],scope,'prior')
        if previous is None:
            return _verdict(claim, 'unverifiable', '증감액 비교에 필요한 전기 값이 없습니다', notes,reason_code='missing_data')
        prior_amount=comparable_amount(claim,previous)
        if statement_basis(claim)=='CF':
            from fin_research.verify.source_basis import cashflow_amount
            sourced = cashflow_amount(claim,previous,source_evidences,corp_code,fiscal_year,rcept_no,'prior')
            if sourced is not None:
                prior_amount = sourced
        if prior_amount is None:
            return _verdict(claim,'unverifiable','전기 값의 부호 기준을 확정하지 못했습니다',notes,reason_code='unclear_basis')
        previous=previous._replace(amount=prior_amount)
        if (previous.rcept_no, previous.fs_div,previous.sj_div) != (values[0].rcept_no, values[0].fs_div,values[0].sj_div):
            return _verdict(claim, 'unverifiable', '증감액 구성 값의 공시·기준이 다릅니다', notes,reason_code='unclear_basis')
        try:
            db_value=calculate_period_change(values[0].amount,previous.amount,expression.operation)
        except ValueError as exc:
            return _verdict(claim,'unverifiable',str(exc),notes,reason_code='unclear_basis')
        if expression.direction<0 or stated_decrease(claim,value):
            value=-abs(value)
        if expression.operation=='growth_rate':
            target=Target(True,target.label+' 증감률',target.parts)
        unit, account_id, account_nm = claim.unit, values[0].account_id, target.label
        notes.append('동일 공시의 당기·전기 값으로 공통 증감 공식 적용')
    elif target.metric == 'roe':
        # 계산 도구와 동일하게 전체 순이익 / 기초·기말 전체자본의 평균을 사용한다.
        # 전기 ROE에는 전전기말 자본이 필요하다. 현재 공시의 기말 잔액으로 대체하지 않는다.
        if period != 'current':
            return _verdict(claim, 'unverifiable', '전기 ROE 검증에는 전전기말 자본총계가 추가로 필요합니다', notes,reason_code='missing_data')
        opening = store.lookup(corp_code, fiscal_year, '자본총계', scope, 'prior')
        if opening is None:
            return _verdict(claim, 'unverifiable', 'ROE 검증에 필요한 기초 자본총계가 없습니다', notes,reason_code='missing_data')
        if any(v.rcept_no != values[0].rcept_no or v.fs_div != values[0].fs_div for v in [*values, opening]):
            return _verdict(claim, 'unverifiable', 'ROE 구성 값의 공시·연결/별도 기준이 다릅니다', notes,reason_code='unclear_basis')
        from fin_research.tools.ratios import return_on_equity, UndefinedRatioError
        try:
            db_value = float(return_on_equity(Decimal(str(values[0].amount)),
                Decimal(str(opening.amount)), Decimal(str(values[1].amount))))
        except UndefinedRatioError:
            return _verdict(claim, 'unverifiable', 'ROE의 평균 자본총계가 0 이하입니다', notes,reason_code='unclear_basis')
        unit, account_id, account_nm = '%', 'ratio:roe', target.label
        notes.append('ROE = 당기순이익 / ((기초 자본총계 + 기말 자본총계) / 2) × 100')
    elif target.is_ratio:
        numerator, denominator = (v.amount for v in values)
        if denominator == 0:
            return _verdict(claim, "unverifiable", f"{target.label}의 분모가 0입니다", notes)
        db_value = numerator / denominator * 100
        unit = claim.unit if normalize_unit(claim.unit) == PERCENT else "%"
        account_id, account_nm = f"ratio:{normalize_name(claim.item)}", target.label
    else:
        db_value, unit = values[0].amount, claim.unit
        account_id, account_nm = values[0].account_id, values[0].account_nm
    db_rcept = values[0].rcept_no
    if rcept_no and db_rcept != rcept_no:
        return _verdict(claim,'unverifiable',f"DB 공시({db_rcept})가 설정 공시({rcept_no})와 다릅니다",notes,reason_code='unclear_basis')
    common = {"db_value_won": db_value, "account_id": account_id, "account_nm": account_nm, "rcept_no": db_rcept}
    # ⑥ 원문 숫자 문자열이 있으면 자릿수를 보존하고 기존 숫자 입력도 수용한다.
    compare_value = value
    if claim.value_text is not None:
        try:
            from fin_research.verify.numbers import normalize_numeric_lexeme
            lexical = normalize_numeric_lexeme(claim.value_text, claim.unit)
            if (abs(lexical) != abs(Decimal(str(claim.value))) and
                    float(abs(lexical)) != abs(claim.value)):
                return _verdict(claim, 'unverifiable', '원문 숫자 문자열과 추출 값이 다릅니다.', notes,
                                reason_code='unclear_basis', **common)
            compare_value = -abs(lexical) if value < 0 else lexical
        except ValueError:
            return _verdict(claim, 'unverifiable', '원문 숫자 문자열을 해석하지 못했습니다.', notes,
                            reason_code='unclear_basis', **common)
    elif isinstance(value, float) and value.is_integer():
        compare_value = int(value)
    result = compare(compare_value, unit, db_value)
    if normalize_unit(unit) in UNIT_SCALE and result is not None:
        # C의 DB 입력과 D의 문서 입력은 분리하고 같은 의미로 정렬한 후 비교한다.
        basis = AmountBasis(corp_code=corp_code, year=fiscal_year-(period=='prior'),
            scope='separate' if values[0].fs_div=='OFS' else 'consolidated',
            rcept_no=db_rcept, metric=account_id or account_nm, operation=expression.operation,
            value_role='amount' if claim.value_role=='unknown' else claim.value_role)
        reference = CStructuredAmount(stored_value=db_value,
            source_kind='calculation' if expression.operation!='level' else 'dart_db', basis=basis,
            origin=AmountOrigin(source_file=DB_SOURCE, lineage_id='dart:'+db_rcept)).normalize()
        document = DDocumentAmount(raw_value=compare_value, raw_unit=unit, quote=claim.text, basis=basis,
            origin=AmountOrigin(pdf_page=claim.page)).normalize()
        common['amount_comparison'] = compare_amounts(reference, document).model_dump(mode='json')

    if result is None:
        unit_text = f"단위 '{claim.unit}'을(를) 해석할 수 없습니다" if claim.unit else "주장에 단위가 없습니다"
        return _verdict(claim, "unverifiable", unit_text, notes,
                        claim_value_won=to_won(value, unit), reason_code='unclear_basis', **common)
    if result.label=='mismatch' and expression.operation=='difference':
        from fin_research.verify.measurement_basis import rounded_operand_difference
        from fin_research.verify.source_basis import display_difference
        if rounded_operand_difference(claim,values[0].amount,previous.amount,value) or display_difference(
                claim,values[0].amount,previous.amount,value,source_evidences,corp_code,fiscal_year,rcept_no,expression.item):
            return _verdict(claim,'unverifiable','원문에 명시된 반올림 당기·전기 값의 차이와는 같지만 정밀 계산값과 다릅니다. 계산 기준 확인이 필요합니다.',
                notes,reason_code='unclear_basis',claim_value_won=result.claim_won,**common)
    if (result.label == 'mismatch' and claim.year is None and not target.is_ratio
            and expression.operation == 'level' and len(values) == 1):
        # 연도 없이 추측한 당기·전기 표시가 반대일 수 있다. 반대 기간 값과 맞으면 막지 않고 확인을 요청한다.
        other = 'current' if period == 'prior' else 'prior'
        try:
            found = lookup_for_claim(store, claim, corp_code, fiscal_year, target.parts[0], scope, other)
        except AmbiguousAccountError:
            found = None
        amount = comparable_amount(claim, found) if found is not None else None
        if amount is not None and found.rcept_no == db_rcept:
            swapped = compare(value, unit, amount)
            if swapped is not None and swapped.label == 'match':
                label = '당기' if other == 'current' else '전기'
                return _verdict(claim, 'unverifiable',
                    f"{label} DB 값({format_won(amount)})과 일치합니다. "
                    "추출한 기간 표시(당기·전기)가 반대일 수 있어 확인이 필요합니다.",
                    notes, reason_code='unclear_basis', claim_value_won=result.claim_won, **common)
    if result.label == 'mismatch' and not target.is_ratio and expression.operation == 'level':
        from fin_research.verify.measurement_basis import other_amount_matches
        if other_amount_matches(claim, value, unit, db_value):
            return _verdict(claim, 'unverifiable',
                f"원문 문장에 DB 값({format_won(db_value)})과 같은 다른 금액이 있습니다. "
                "추출한 숫자가 다른 기준(합계·차감 전 금액 등)일 수 있어 기준 확인이 필요합니다.",
                notes, reason_code='unclear_basis', claim_value_won=result.claim_won, **common)
    # ⑦ 일치 / 불일치
    db_text = format_value(db_value, target.is_ratio)
    claim_text = format_value(result.claim_won, target.is_ratio)
    if result.label == "match":
        # 비율 허용 오차는 0.05%p처럼 작아서 소수 첫째 자리로 반올림하면 틀린 값이 보인다
        tolerance = f"{result.tolerance_won:g}%p" if target.is_ratio else format_won(result.tolerance_won)
        explanation = f"DB {db_text}과 일치 (주장 {claim_text}, 허용 ±{tolerance})"
    else:
        if target.is_ratio:
            diff = f"{result.claim_won - float(db_value):+.1f}%p"
        elif result.diff_ratio is not None:
            diff = f"{result.diff_ratio:+.1%}"
        else:
            diff = "DB 값 0"
        explanation = f"DB {db_text}과 다름 (주장 {claim_text}, {diff})"
    return _verdict(claim, result.label, explanation, notes, claim_value_won=result.claim_won,
                    diff_ratio=result.diff_ratio, **common)


def judge(claim: Claim, store: AccountStore, corp_code: str, fiscal_year: int, rcept_no: str | None = None, source_evidences=()):
    """당기·전기 어느 조회에서든 계정이 모호하면 잘못된 숫자로 비교하지 않는다."""
    try:
        return _judge(claim,store,corp_code,fiscal_year,rcept_no,source_evidences)
    except AmbiguousAccountError:
        return _verdict(claim,'unverifiable','계정 후보가 여러 개여서 기준을 확정하지 못했습니다',[],reason_code='unclear_basis')


# ─────────────────────────── 노드 ───────────────────────────

async def verify_claim_node(state: ClaimVerifyInput, config: RunnableConfig) -> dict:
    """병렬 노드라 주장 하나의 실패가 전체를 멈추지 않게 한다. 다음은 항상 aggregate (엣지)."""
    claim = state["claim"]
    corp_code, fiscal_year = state.get("corp_code"), state.get("fiscal_year")
    if not corp_code or not fiscal_year:
        verdict = _verdict(claim, "not_found", "검증할 기업·사업연도가 정해지지 않았습니다", [])
        return {"verdicts": [verdict]}
    store = get_account_store(config)
    from fin_research.verify.note_facts import judge_note
    note_result=judge_note(claim,((config or {}).get('configurable') or {}).get('note_facts',[]),
                           corp_code,int(fiscal_year),state.get('rcept_no'))
    if note_result is not None:
        return {'verdicts':[note_result]}
    try:
        # 첫 조회는 DB에 접속하는 동기 함수라 스레드로 보낸다 (다른 병렬 노드가 멈추지 않게)
        verdict = await asyncio.to_thread(judge, claim, store, corp_code, int(fiscal_year), state.get("rcept_no"),
            ((config or {}).get('configurable') or {}).get('source_evidences', []))
    except DB_ERRORS as e:
        verdict = _verdict(claim, "not_found", "DB 조회에 실패했습니다", [])
        return {"verdicts": [verdict], "errors": [f"verify_claim {claim.id}: {type(e).__name__}: {e}"]}
    return {"verdicts": [verdict]}
