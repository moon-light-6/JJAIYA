"""실제로 인용된 원문의 기간·단위·표시값으로 비교 기준을 확인한다."""
import json
import re
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
from fin_research.verify.accounts import find_alias, normalize_name
from fin_research.verify.numbers import UNIT_SCALE, normalize_unit

CELL = r'(?:\([\d,]+(?:\.\d+)?\)|[−△▲+-]?[\d,]+(?:\.\d+)?|-)'


def number(text):
    """표 괄호는 음수로, 금액 칸의 대시는 0으로 읽는다."""
    text = text.strip().replace(',', '').replace('−', '-').replace('△', '-').replace('▲', '-')
    if text == '-':
        return Decimal(0)
    return -Decimal(text[1:-1]) if text.startswith('(') else Decimal(text)


def cited_sources(claim, sources, corp, year, receipt):
    """실행 장부의 대상 메타데이터와 실제 인용을 확인한다."""
    ids = set(re.findall(r'(?<![\w])S\d+(?!\w)', claim.text))
    for source in sources:
        if source.get('evidence_id') not in ids:
            continue
        try:
            context = source.get('context_key', {})
            context = json.loads(context) if isinstance(context, str) else context
        except (ValueError, TypeError):
            continue
        if not isinstance(context, dict):
            continue
        source_receipts = set(re.findall(r'(?<!\d)\d{14}(?!\d)', source.get('source_file', '')))
        if source_receipts and source_receipts != {receipt}:
            continue
        if (context.get('corp_code'), context.get('year'), context.get('scope'), context.get('rcept_no')) != (
                corp, year, claim.scope, receipt):
            continue
        yield source


def source_rows(claim, sources, corp, year, receipt, item):
    """계정 행·단위·당기/전기 순서를 함께 확인한다. 없는 헤더는 추측하지 않는다."""
    alias = find_alias(item)
    names = alias.names if alias else {normalize_name(item)}
    for source in cited_sources(claim, sources, corp, year, receipt):
        text = source.get('text', '')
        units = re.findall(r'단위\s*[:：]\s*(백만원|천원|억원|조원|만원|원)(?![가-힣])', text)
        if len(set(units)) != 1:
            continue
        ordered = bool(re.search(r'(?:당기(?:말)?|'+str(year)+r'년).*?(?:전기(?:말)?|'+str(year-1)+r'년)', text, re.S))
        terms = re.search(r'제\s*(\d+)\s*기\s*(?:\('+str(year)+r'년\))?\s*[,|]?\s*제\s*(\d+)\s*기', text)
        if not ordered and not (terms and int(terms[1]) == int(terms[2])+1):
            continue
        matches = set()
        for name in names:
            pattern = r'\s*'.join(re.escape(c) for c in name)
            for row in re.finditer(r'(?<![가-힣A-Za-z])'+pattern+r'(?:\s*\|\s*|\s+)('+CELL+r')(?:\s*\|\s*|\s+)('+CELL+r')(?![\d.,])', text):
                matches.add((row[1], row[2]))
        if len(matches) == 1:
            first, second = next(iter(matches))
            yield source, normalize_unit(units[0]), first, second


def display_difference(claim, current, previous, value, sources, corp, year, receipt, item):
    """표시값 차이가 맞는 경우만 정밀도 기준 불명확으로 분류한다. 일치로 승격하지 않는다."""
    claim_scale = UNIT_SCALE.get(normalize_unit(claim.unit))
    if claim_scale is None:
        return False
    for _, unit, first, second in source_rows(claim, sources, corp, year, receipt, item):
        scale = Decimal(UNIT_SCALE[unit])
        def compatible(raw, exact):
            shown = number(raw)
            step = Decimal(10)**shown.as_tuple().exponent
            actual = Decimal(str(exact))/scale
            return shown in {actual.quantize(step, rounding=r) for r in (ROUND_HALF_UP, ROUND_DOWN)}
        if compatible(first, current) and compatible(second, previous) and (
                number(first)-number(second))*scale == Decimal(str(value))*Decimal(claim_scale):
            return True
    return False


def cashflow_amount(claim, found, sources, corp, year, receipt, period):
    """양수 유출액과 음수 현금효과를 검증된 같은 행에 한해 연결한다."""
    if found.sj_div != 'CF' or claim.statement_type != 'CF':
        return None
    amounts = set()
    for source, unit, first, second in source_rows(claim, sources, corp, year, receipt, found.account_nm):
        if '현금흐름표' not in source.get('text', '')[:250] and '현금흐름표' not in source.get('title', ''):
            continue
        raw = number(first if period == 'current' else second)*Decimal(UNIT_SCALE[unit])
        if abs(raw) != abs(Decimal(str(found.amount))):
            continue
        if claim.value_role in ('amount', 'expense_amount'):
            amounts.add(abs(raw))
        elif claim.value_role in ('cashflow_adjustment', 'signed_effect'):
            amounts.add(raw)
    return next(iter(amounts)) if len(amounts) == 1 else None
