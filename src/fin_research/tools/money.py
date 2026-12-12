"""C의 구조화 입력과 D의 원문 입력을 원 단위로 한 번만 환산한다."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

UNIT_SCALE = {'원': 1, '천원': 1000, '만원': 10000, '백만원': 1000000,
              '억원': 100000000, '십억원': 1000000000, '조원': 1000000000000}


def decimal_amount(value) -> Decimal:
    """빈칸·비유한 값은 거부하고 원문의 괄호·삼각형 음수와 자릿수를 보존한다."""
    if value is None or isinstance(value, bool):
        raise ValueError('금액이 없습니다.')
    raw = re.sub(r'[\s,]', '', str(value))
    if raw.startswith('(') and raw.endswith(')'):
        raw = '-' + raw[1:-1]
    raw = re.sub(r'^[△▲−－]', '-', raw)
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise ValueError('금액을 해석하지 못했습니다.') from None
    if not amount.is_finite():
        raise ValueError('금액은 유한해야 합니다.')
    return amount


def money_unit(unit: str) -> str:
    """원화 금액 단위만 허용한다. 비율·건수·외화는 금액으로 환산하지 않는다."""
    key = re.sub(r'\s+', '', unit).lower()
    if not key:
        raise ValueError('금액 단위가 없습니다.')
    key = {'krw': '원', 'won': '원'}.get(key, key)
    if key not in UNIT_SCALE and key + '원' in UNIT_SCALE:
        key += '원'
    if key not in UNIT_SCALE:
        raise ValueError('확인되지 않은 원화 금액 단위입니다.')
    return key


class AmountBasis(BaseModel):
    """같은 숫자여도 기업·연도·기준·개념·계산 종류가 다르면 비교하지 않는다."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    corp_code: str
    year: int
    scope: str
    rcept_no: str
    metric: str
    operation: str = 'level'
    value_role: str = 'amount'


class AmountOrigin(BaseModel):
    """원문 위치와 원출처를 보관한다. 다른 청크를 독립된 원출처로 세지 않는다."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    source_file: str = ''
    source_xpath: str = ''
    chunk_id: str = ''
    pdf_page: int | None = None
    lineage_id: str = ''


class CommonAmount(BaseModel):
    """환산 결과와 환산 전 숫자·단위·정밀도·근거를 함께 보관한다."""
    model_config = ConfigDict(extra='forbid', frozen=True, allow_inf_nan=False)
    value_won: Decimal
    original_value: str
    original_unit: str
    original_quote: str = ''
    unit_source: str = ''
    unit: Literal['원'] = '원'
    currency: Literal['KRW'] = 'KRW'
    rounding: Literal['exact', 'nearest', 'unknown']
    resolution_won: Decimal
    basis: AmountBasis | None = None
    origin: AmountOrigin = Field(default_factory=AmountOrigin)


def _normalize(raw, unit, currency, rounding, basis, origin) -> CommonAmount:
    """입력 스키마에서만 환산한다. 이미 정규화된 값은 다시 입력으로 쓰지 않는다."""
    if currency != 'KRW':
        raise ValueError('외화 환산 기준이 없습니다.')
    number = decimal_amount(raw)
    canonical = money_unit(unit)
    scale = Decimal(UNIT_SCALE[canonical])
    exponent = number.as_tuple().exponent
    return CommonAmount(value_won=number * scale, original_value=raw, original_unit=unit,
        rounding=rounding, resolution_won=Decimal(10) ** exponent * scale,
        basis=basis, origin=origin)


class CStructuredAmount(BaseModel):
    """C 입력: DB 저장 값과 라벨링 표시 값을 구분하며 DB 단위를 빌려 쓰지 않는다."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    source_kind: Literal['dart_db', 'label', 'calculation'] = 'dart_db'
    stored_value: str
    stored_unit: str = '원'
    currency: str = 'KRW'
    rounding: Literal['exact', 'nearest', 'unknown'] = 'exact'
    basis: AmountBasis | None = None
    origin: AmountOrigin = Field(default_factory=AmountOrigin)

    @field_validator('stored_value', mode='before')
    @classmethod
    def preserve_value(cls, value):
        """Decimal과 정수는 문자열로 옮겨 JSON에서도 자릿수를 보존한다."""
        decimal_amount(value)
        return str(value)

    def normalize(self) -> CommonAmount:
        """DART DB는 원 단위 계약을 확인한다. 라벨링 단위로 DB를 재환산하지 않는다."""
        if self.source_kind == 'dart_db' and money_unit(self.stored_unit) != '원':
            raise ValueError('DART DB 저장 단위는 원입니다. 표시 단위로 재환산할 수 없습니다.')
        return _normalize(self.stored_value, self.stored_unit, self.currency,
                          self.rounding, self.basis, self.origin)

    @classmethod
    def from_label(cls, row: dict, *, year: int | None = None,
                   basis: AmountBasis | None = None, rounding='unknown'):
        """검수 완료 정답의 값·단위만 읽는다. 평가 정답을 별도 공식 근거로 승격하지 않는다."""
        if row.get('annotation_status') != 'verified':
            raise ValueError('검수 완료 정답만 사용할 수 있습니다.')
        value = row.get('expected_value')
        if isinstance(value, dict):
            value = value.get(str(year))
        sources = row.get('gold_sources') or []
        source = sources[0] if len(sources) == 1 else {}
        return cls(source_kind='label', stored_value=value, stored_unit=row['unit'],
            rounding=rounding, basis=basis, origin=AmountOrigin(
                source_file=source.get('source_file', ''), source_xpath=source.get('source_xpath', '')))


class DDocumentAmount(BaseModel):
    """D 입력: 문서에 적힌 값·단위·인용문을 보존하며 원문에 없는 단위를 추정하지 않는다."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    raw_value: str
    raw_unit: str
    quote: str = ''
    unit_source: Literal['inline', 'table_header', 'legacy_extraction'] = 'legacy_extraction'
    currency: str = 'KRW'
    rounding: Literal['exact', 'nearest', 'unknown'] = 'nearest'
    basis: AmountBasis | None = None
    origin: AmountOrigin = Field(default_factory=AmountOrigin)

    @field_validator('raw_value', mode='before')
    @classmethod
    def preserve_value(cls, value):
        """원문 숫자의 소수 자릿수를 유지한다. 예전 float 입력도 읽을 수 있게 한다."""
        decimal_amount(value)
        return str(value)

    def normalize(self) -> CommonAmount:
        """확인한 원문 단위로 환산하고 원문 표기를 결과에 남긴다."""
        amount = _normalize(self.raw_value, self.raw_unit, self.currency,
                            self.rounding, self.basis, self.origin)
        return amount.model_copy(update={'original_quote': self.quote, 'unit_source': self.unit_source})


class AmountComparison(BaseModel):
    """정확한 일치·표시 정밀도 내 일치·불일치·기준 불명확을 구분한다."""
    kind: Literal['exact', 'precision_compatible', 'mismatch', 'unclear_basis']
    reason: str
    reference: CommonAmount
    document: CommonAmount
    difference_won: Decimal
    tolerance_won: Decimal = Decimal(0)
    source_relation: Literal['same_origin', 'unknown'] = 'unknown'


def compare_amounts(reference: CommonAmount, document: CommonAmount) -> AmountComparison:
    """같은 개념끼리 Decimal로 비교한다. 출처 수만 보고 독립성을 가정하지 않는다."""
    difference = document.value_won - reference.value_won
    same_origin = bool((reference.origin.lineage_id and
        reference.origin.lineage_id == document.origin.lineage_id) or
        (reference.origin.source_file and reference.origin.source_file == document.origin.source_file))
    fields = dict(reference=reference, document=document, difference_won=difference,
                  source_relation='same_origin' if same_origin else 'unknown')
    if reference.basis != document.basis:
        return AmountComparison(kind='unclear_basis', reason='기업·기간·기준·계정·계산 종류가 다릅니다.', **fields)
    if not difference:
        return AmountComparison(kind='exact', reason='원 단위 값이 정확히 같습니다.', **fields)
    if 'unknown' in (reference.rounding, document.rounding):
        return AmountComparison(kind='unclear_basis', reason='표시 값의 반올림·버림 기준을 확인해야 합니다.', **fields)
    tolerance = sum((a.resolution_won / 2 if a.rounding == 'nearest' else Decimal(0))
                    for a in (reference, document))
    compatible = reference.value_won * document.value_won >= 0 and abs(difference) <= tolerance
    return AmountComparison(kind='precision_compatible' if compatible else 'mismatch',
        reason='표시 정밀도 범위에서만 같습니다.' if compatible else '확인된 표시 정밀도 범위 밖입니다.',
        tolerance_won=tolerance, **fields)
