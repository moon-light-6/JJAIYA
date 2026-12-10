"""지표와 연산을 분리한다. 임의 수식 실행 없이 모든 계정에 같은 증감 공식을 적용한다."""
from dataclasses import dataclass
from decimal import Decimal
import re


@dataclass(frozen=True)
class FinancialExpression:
    """계정 이름과 허용된 연산, 감소율의 표시 방향을 보관한다."""
    item: str
    operation: str = 'level'
    direction: int = 1


def resolve_expression(item, operation='level', base_item=None, value_kind='level'):
    """기본 항목 이름은 유지하고 공통 접미사만 연산으로 분리한다."""
    text=str(item).strip()
    suffix=re.fullmatch(r'(.+?)\s*(증감률|증가율|감소율|성장률|증감액|증가액|감소액|증감|증가|감소)',text)
    direction=1
    if suffix:
        text,word=suffix.groups()
        operation='growth_rate' if word.endswith('률') or word.endswith('율') else 'difference'
        direction=-1 if word.startswith('감소') else 1
    if value_kind=='change' and operation=='level':
        operation='difference'
    return FinancialExpression(base_item or text.strip(),operation,direction)


def calculate_period_change(current, previous, operation):
    """증감액과 전년 대비 증감률을 Decimal로 계산한다. 0·음수 기준의 비율은 보류한다."""
    current,previous=Decimal(str(current)),Decimal(str(previous))
    if not current.is_finite() or not previous.is_finite():
        raise ValueError('비유한 입력으로 계산할 수 없습니다.')
    if operation=='difference':
        return current-previous
    if operation=='growth_rate':
        if previous<=0:
            raise ValueError('전기 값이 0 이하인 증감률은 별도 해석이 필요합니다.')
        return (current-previous)/previous*100
    if operation=='level':
        return current
    raise ValueError('허용하지 않은 연산입니다.')


def expression_label(expression):
    """기본 실적과 그 증감 계산을 사람에게 보여 줄 때도 구분한다."""
    return expression.item+{'level':'','difference':' 증감액','growth_rate':' 증감률'}[expression.operation]


def requirement_key(item, operation='level', base_item=None, value_kind='level'):
    """필수 항목 판정에서 이름의 별칭은 통일하고 실적·증감·증감률은 다른 요구로 유지한다."""
    from fin_research.verify.accounts import find_alias,normalize_name
    expression=resolve_expression(item,operation,base_item,value_kind)
    alias=find_alias(expression.item)
    name=normalize_name(expression.item)
    if name in ('roe','자기자본이익률','자기자본수익률','평균전체자본roe','평균자기자본이익률'):name='roe'
    return (alias.key if alias else name,expression.operation)
