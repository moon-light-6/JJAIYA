"""금액·손익 기여·현금흐름 조정을 구분한다. 손실이라는 단어만 보고 모든 금액을 음수로 만들지 않는다."""
import re
from decimal import Decimal,ROUND_HALF_UP
from fin_research.tools.financial_expression import resolve_expression
from fin_research.verify.accounts import find_alias

# 현금이 나가기만 하는 계정.
_OUTFLOW_ID = re.compile(r'^(?:ifrs-full|dart)_(?:Purchase|AcquisitionOf|Repayments?Of|PaymentsOf|PaymentsFor|PaymentFor|PaymentsTo|'
                         r'CashPayments|CashOutflow|CashFlowsUsedInObtainingControl|DividendsPaid|InterestPaid|IncomeTaxesPaid)')
_OUTFLOW_NAME = re.compile(r'(?:취득|상환|지급|납부)(?:액)?$')  # 표준 계정 코드가 없는 행
# 순액이라 반대 방향(수입)일 수 있는 계정
_NET_ID = re.compile(r'PaidRefund|ObtainingControl')


def statement_basis(claim):
    """명시된 표와 원문 문맥이 충돌하면 모호함으로 반환한다."""
    inferred='CF' if re.search(r'현금흐름표|비현금\s*조정|현금흐름\s*조정',claim.text) else (
        'NOTE' if re.search(r'주석|순손익\s*표|금융비용의\s*세부',claim.text) else 'unknown')
    if claim.statement_type!='unknown' and inferred!='unknown' and claim.statement_type!=inferred:
        return 'conflict'
    return claim.statement_type if claim.statement_type!='unknown' else inferred


def lookup_for_claim(store,claim,corp,year,item,scope,period):
    """원문 표 종류가 있으면 해당 표에 한정하고 다른 표의 동명 계정으로 대체하지 않는다."""
    basis=statement_basis(claim)
    statements={'CF':('CF',),'BS':('BS',),'IS':('IS','CIS'),'CIS':('IS','CIS'),'NOTE':('IS','CIS','BS')}.get(basis)
    if basis=='conflict':return None
    if statements and hasattr(store,'lookup_statement'):
        return store.lookup_statement(corp,year,item,scope,period,statements)
    found=store.lookup(corp,year,item,scope,period)
    return None if found and statements and found.sj_div not in statements else found


def comparable_amount(claim,found):
    """확인된 현금흐름 이익 차감만 부호를 맞추고, 알 수 없는 조정 개념은 비교를 보류한다."""
    basis=statement_basis(claim)
    identifier=found.account_id or ''
    is_adjustment=found.sj_div=='CF' and 'AdjustmentsFor' in identifier
    if basis=='conflict':return None
    if is_adjustment and basis!='CF':return None
    amount=found.amount
    if is_adjustment and claim.value_role!='amount' and re.search(r'AdjustmentsForGains?(?:On|From)',identifier):
        # XBRL 조정 계정의 이익 금액은 양수여도 현금흐름 표에서는 차감한다.
        amount=-abs(amount)
    signed_effect=claim.value_role=='signed_effect' or (claim.value_role=='unknown' and basis=='NOTE' and re.search(r'순손익\s*표',claim.text))
    if signed_effect and not is_adjustment:
        if re.search(r'비용|차손|손실',claim.item):amount=-abs(amount)
    return outflow_amount(claim,found,amount)


def outflow_amount(claim,found,amount):
    """현금흐름표의 지출 금액은 부호가 표기 방식이다. 원문은 (100)으로, DB는 보통 100으로 적는다."""
    if found.sj_div!='CF' or claim.value is None:return amount
    identifier=found.account_id or ''
    standard=identifier.startswith(('ifrs-full_','dart_'))
    name=re.sub(r'\s','',found.account_nm or '')
    if not (_OUTFLOW_ID.search(identifier) if standard else _OUTFLOW_NAME.search(name)):return amount
    # 증감액·증감률은 부호가 늘었는지 줄었는지를 뜻하므로 바꾸지 않는다.
    if resolve_expression(claim.item,claim.operation,claim.base_item,claim.value_kind).operation!='level':return amount
    if claim.value<0:return -abs(amount)
    # 환급이 섞일 수 있는 순액 계정은 DB의 음수를 양수 주장에 맞추지 않는다.
    return amount if _NET_ID.search(identifier) else abs(amount)


def result_loss(claim):
    """영업손실·당기순손실은 결과값으로 음수다. 비용 항목의 '손실'과 구분한다."""
    alias=find_alias(claim.base_item or claim.item)
    return bool('손실' in claim.item and not re.search(r'\(\s*손실\s*\)',claim.item)
                and alias and alias.key in ('operating_income','net_income'))


_DECREASE_WORDS = r'(?:감소|하락|축소|줄어|줄었)'


def stated_decrease(claim, value):
    """원문에서 추출한 숫자 바로 뒤에 '감소·하락' 같은 말이 붙어 있으면 증감 값을 음수로 본다.

    예: '전년 대비 4.7% 감소'에서 4.7을 양수로 뽑은 경우. 숫자 뒤에 붙은 말만 보고,
    문장 다른 곳의 '감소'는 보지 않는다. 이미 음수면 그대로 둔다.
    """
    from fin_research.verify.numbers import parse_number
    if value is None or value <= 0:
        return False
    pattern = r'(\d[\d,]*(?:\.\d+)?)\s*(?:%p?|퍼센트(?:포인트)?|(?:백만|십억|[조억만천])?\s*원)?\s*' + _DECREASE_WORDS
    return any(parse_number(text) == abs(value) for text in re.findall(pattern, claim.text))


def other_amount_matches(claim, value, unit, db_value):
    """주장 원문에서, 추출한 숫자 말고 같은 단위로 적힌 다른 금액 중 DB 값과 일치하는 것이 있는지 본다.

    예: '차감잔액 503,125백만원 … 장기차입금 300,000백만원'에서 503,125를 '장기차입금'으로 뽑은 경우.
    원문이 틀린 것이 아니라 추출한 숫자의 기준(합계·차감 전 금액 등)이 다를 수 있다.
    허용 오차는 기존 compare 규칙을 그대로 쓰고 넓히지 않는다.
    """
    from fin_research.verify.numbers import UNIT_SCALE, compare, normalize_unit, parse_number
    canonical = normalize_unit(unit)
    if canonical not in UNIT_SCALE or value is None:
        return False
    pattern = r'([△▲−-]?\d[\d,]*(?:\.\d+)?)\s*' + r'\s*'.join(map(re.escape, canonical))
    for text in re.findall(pattern, claim.text):
        number = parse_number(text)
        if number is None or abs(number) == abs(value):
            continue  # 추출한 숫자 자신은 건너뛴다
        result = compare(text.lstrip('△▲−-'), canonical, abs(db_value))
        if result is not None and result.label == 'match':
            return True
    return False


def rounded_operand_difference(claim,current,previous,value):
    """명시된 두 반올림 입력의 차이와 같을 때만 정밀도 차이를 식별한다. 허용 오차를 넓히지 않는다."""
    from fin_research.verify.numbers import UNIT_SCALE,normalize_unit,decimal_places,parse_number
    unit=normalize_unit(claim.unit)
    if unit not in UNIT_SCALE or claim.value is None:return False
    scale=Decimal(UNIT_SCALE[unit]);step=Decimal(10)**-decimal_places(claim.value)
    first=(Decimal(str(current))/scale).quantize(step,rounding=ROUND_HALF_UP)
    second=(Decimal(str(previous))/scale).quantize(step,rounding=ROUND_HALF_UP)
    pattern=r'([△▲−-]?\d[\d,]*(?:\.\d+)?)\s*'+r'\s*'.join(map(re.escape,unit))
    amounts={Decimal(str(parse_number(v))) for v in re.findall(pattern,claim.text) if parse_number(v) is not None}
    return first in amounts and second in amounts and first-second==Decimal(str(value))
