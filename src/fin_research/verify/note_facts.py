"""주석의 숫자를 사건·기간·단위·원문 위치와 묶는다. 표 머리글을 추정하거나 사건 금액을 합산하지 않는다."""
from decimal import Decimal
import re
from typing import Literal
from pydantic import BaseModel, Field
from fin_research.tools.financial_models import FinancialContext
from fin_research.verify.numbers import compare
from fin_research.verify.state import Verdict, VerifyEvidence


class NoteFact(BaseModel):
    """확보한 원문의 관측값이다. 기준이 불명확하면 검증 기준값으로 쓰지 않는다."""
    metric: str
    value: Decimal
    unit: str
    context: FinancialContext
    evidence_id: str
    source_file: str
    chunk_id: str
    source_xpath: str | None = None
    pdf_page: int | None = None
    quote: str
    period_basis: Literal['explicit','unknown'] = 'unknown'
    scope_basis: Literal['explicit','unknown'] = 'unknown'
    aggregation: Literal['total','unspecified'] = 'unspecified'
    party: Literal['plaintiff','defendant','unspecified'] = 'unspecified'


def note_metric(item):
    """주석 측정값을 계정 잔액과 구분한다. 청구금액과 충당부채는 다른 개념이다."""
    name=re.sub(r'\s+','',item)
    if name in ('소송건수','소송사건건수','전체소송건수','총소송건수'):
        return 'litigation_count'
    if name in ('소송가액','소송금액','소송청구금액','소송청구가액'):
        return 'litigation_claim_amount'
    return None


def extract_note_facts(evidences, context):
    """단위가 값 바로 옆에 명시된 원문만 구조화한다. 연도·기준이 없으면 후보로만 저장한다."""
    facts=[];seen=set()
    pattern=re.compile(r'(?P<label>(?:총\s*)?소송\s*(?:사건\s*)?건수|소송\s*(?:가액|금액|청구금액|청구가액))\s*(?:은|는|이|가|:|：|\|)?\s*'
                       r'(?P<value>[\d,]+(?:\.\d+)?)\s*(?P<unit>조\s*원|억\s*원|백만\s*원|천\s*원|원|건)')
    for evidence in evidences:
        if evidence.get('source_format') not in ('xml','pdf'):
            continue
        source=str(evidence.get('source_file') or '')
        meta=evidence.get('metadata') or {}
        receipt=evidence.get('rcept_no') or meta.get('rcept_no')
        if meta.get('corp_code') and meta['corp_code']!=context.corp_code:
            continue
        if meta.get('scope') and meta['scope']!=context.scope:
            continue
        if receipt and receipt!=context.rcept_no:
            continue
        if not receipt and context.rcept_no not in source:
            continue
        for quote in re.split(r'\n|(?<=[다요])\.\s+',evidence.get('text','')):
            for match in pattern.finditer(quote):
                if re.search(r'USD|JPY|EUR|CNY|달러|유로|위안|외화',quote,re.I):
                    continue
                label,value,unit=match.group('label','value','unit')
                unit=re.sub(r'\s+','',unit)
                metric='litigation_count' if unit=='건' else 'litigation_claim_amount'
                if ('건수' in re.sub(r'\s+','',label)) != (unit=='건'):
                    continue
                years={int(y) for y in re.findall(r'(20\d{2})\s*년',quote)}
                period='explicit' if years=={context.year} and not re.search(r'전기|전년|지난해|작년',quote) else 'unknown'
                source_scope=meta.get('statement_scope') or meta.get('scope') or evidence.get('statement_scope')
                scope='explicit' if source_scope==context.scope or (
                    ('연결' if context.scope=='consolidated' else '별도') in quote
                    and ('별도' if context.scope=='consolidated' else '연결') not in quote) else 'unknown'
                key=(source,quote,metric,value,unit)
                if key in seen:continue
                seen.add(key)
                facts.append(NoteFact(metric=metric,value=Decimal(value.replace(',','')),unit=unit,context=context,
                    evidence_id=evidence['evidence_id'],source_file=source,chunk_id=evidence['chunk_id'],
                    source_xpath=evidence.get('source_xpath'),pdf_page=evidence.get('pdf_page'),quote=quote,
                    period_basis=period,scope_basis=scope,aggregation='total' if '총' in label else 'unspecified',
                    party='defendant' if '피고' in quote and '원고' not in quote else
                          'plaintiff' if '원고' in quote and '피고' not in quote else 'unspecified'))
    return facts


def judge_note(claim, facts, corp_code, fiscal_year, rcept_no):
    """동일 사건 범위의 원문과만 비교하며 누락·모호함을 숫자 오류로 바꾸지 않는다."""
    metric=note_metric(claim.item)
    if metric is None:return None
    def deferred(reason,code='missing_data'):
        return Verdict(claim_id=claim.id,label='unverifiable',reason_code=code,explanation=reason)
    if claim.operation!='level' or claim.value_kind!='level':
        return deferred('주석 증감 계산에는 사건별 비교 자료가 필요합니다.','unsupported')
    if claim.year not in (None,fiscal_year) or claim.period=='prior':
        return deferred('주석의 비교 기간을 확정하지 못했습니다.','unclear_basis')
    selected=[NoteFact.model_validate(f) for f in facts if f['metric']==metric] if facts and isinstance(facts[0],dict) else [f for f in facts if f.metric==metric]
    selected=[f for f in selected if f.context.corp_code==corp_code and f.context.year==fiscal_year
              and f.context.rcept_no==rcept_no and (claim.scope=='unknown' or f.context.scope==claim.scope)]
    if '총' in claim.item or '전체' in claim.item:selected=[f for f in selected if f.aggregation=='total']
    if '피고' in claim.text:selected=[f for f in selected if f.party=='defendant']
    elif '원고' in claim.text:selected=[f for f in selected if f.party=='plaintiff']
    if not selected:return deferred('비교할 주석 원문 측정값을 확보하지 못했습니다.')
    if len({(f.source_file,f.quote,f.value,f.unit,f.party,f.aggregation) for f in selected})!=1:
        return deferred('여러 사건·원문 측정값이 있어 하나의 합계로 비교할 수 없습니다.','unclear_basis')
    fact=selected[0]
    if fact.period_basis!='explicit' or fact.scope_basis!='explicit' or not (fact.source_xpath or fact.pdf_page):
        return deferred('주석의 기간·연결/별도 또는 원문 위치가 불명확합니다.','unclear_basis')
    if metric=='litigation_count':
        if claim.unit!='건' or claim.value is None:return deferred('사건 건수 단위를 확정하지 못했습니다.','unclear_basis')
        label='match' if Decimal(str(claim.value))==fact.value else 'mismatch'
        baseline=float(fact.value)
    else:
        from fin_research.verify.numbers import to_won
        from fin_research.tools.money import DDocumentAmount, compare_amounts
        reference=DDocumentAmount(raw_value=str(fact.value),raw_unit=fact.unit,quote=fact.quote,
                                  rounding='exact',unit_source='inline').normalize()
        baseline=reference.value_won
        raw = claim.value
        if claim.value_text is not None:
            from fin_research.verify.numbers import normalize_numeric_lexeme
            try:
                raw = normalize_numeric_lexeme(claim.value_text,claim.unit)
                if claim.value is None or (abs(raw)!=abs(Decimal(str(claim.value))) and float(abs(raw))!=abs(claim.value)):
                    return deferred('원문 숫자 문자열과 추출 값이 다릅니다.','unclear_basis')
                if claim.value<0:raw=-abs(raw)
            except ValueError:
                return deferred('주석의 원문 숫자·단위 문자열을 확정하지 못했습니다.','unclear_basis')
        result=compare(raw,claim.unit,baseline) if baseline is not None and raw is not None else None
        if result is None:return deferred('주석 금액 단위를 확정하지 못했습니다.','unclear_basis')
        label=result.label
    comparison=None
    if metric!='litigation_count':
        raw=raw if claim.value_text is not None else (int(claim.value) if float(claim.value).is_integer() else claim.value)
        document=DDocumentAmount(raw_value=raw,raw_unit=claim.unit,quote=claim.text).normalize()
        comparison=compare_amounts(reference,document).model_dump(mode='json')
    return Verdict(claim_id=claim.id,label=label,reason_code='verified' if label=='match' else 'numeric_mismatch',
        amount_comparison=comparison,db_value_won=baseline if metric!='litigation_count' else None,rcept_no=fact.context.rcept_no,
        explanation='주석의 명시된 기간·기준·측정값과 '+('일치합니다.' if label=='match' else '다릅니다.'),
        evidence=[VerifyEvidence(id=fact.evidence_id,kind='xml' if fact.source_xpath else 'pdf',source_file=fact.source_file,
            chunk_id=fact.chunk_id,source_xpath=fact.source_xpath,pdf_page=fact.pdf_page)])
