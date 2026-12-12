"""조사 숫자를 DB·공통 계산과 직접 대조해 보고서가 재사용할 사실 장부를 만든다."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
import re

from fin_research.tools.financial_catalog import CATALOG
from fin_research.tools.financial_models import FinancialContext
from fin_research.tools.money import CStructuredAmount
from fin_research.verify.state import Claim
from fin_research.verify.nodes.verify_claim import judge, DB_ERRORS
from fin_research.verify.accounts import find_alias,normalize_name
from fin_research.tools.calc_tool import RATIO_INPUTS
from .models import Issue

RATIO_LABELS={'roe':'ROE','debt_ratio':'부채비율','current_ratio':'유동비율','operating_margin':'영업이익률'}


def required_source_metrics(metric, year):
    """계산 종류에 맞는 기본 계정·사업연도 근거를 요구한다."""
    if metric.startswith(('difference:','growth_rate:')):
        base=metric.split(':',1)[1]
        return {(base,year),(base,year-1)}
    if metric in RATIO_INPUTS:
        return {(m,y) for m in RATIO_INPUTS[metric] for y in
                ([year-1,year] if metric=='roe' and m=='total_equity' else [year])}
    return {(metric,year)}


def source_supports_metric(evidence,metric,year):
    """출처 ID가 존재하는 것뿐 아니라 실제 인용 계정과 기간도 맞는지 검사한다."""
    match=re.fullmatch(r'(\d{4})년 (.+): (-?[\d.,]+)원',evidence.get('text',''))
    if not match or int(match[1])!=year:return False
    if evidence.get('source_file')!='fin.dart_financial_accounts':return False
    source_alias=find_alias(match[2]);wanted=find_alias(metric_label(metric))
    if source_alias and wanted:
        return source_alias.key == wanted.key
    if normalize_name(match[2]) == normalize_name(metric_label(metric)):
        return True
    # 회사 표시명이 별칭표에 없어도 조회 도구가 같은 표준 계정 코드로 찾은 행은 인정한다.
    account_id = evidence.get('account_id') or (evidence.get('metadata') or {}).get('account_id')
    return bool(wanted and account_id and account_id in wanted.account_ids
                and normalize_name(match[2]) not in wanted.excluded_names)


def metric_label(metric, account_name=''):
    """기본 지표·동적 계정·공통 계산에 사람이 읽는 이름을 붙인다."""
    if metric.startswith(('difference:','growth_rate:')):
        op,base=metric.split(':',1)
        return metric_label(base)+(' 증감액' if op=='difference' else ' 증감률')
    return CATALOG.get(metric,{}).get('label') or RATIO_LABELS.get(metric) or account_name or metric.removeprefix('account:')


def build_fact_ledger(run, target, store):
    """모델 문장을 다시 추출하지 않고 구조화된 숫자를 직접 검증한다. 실패한 숫자는 장부에 넣지 않는다."""
    entries=[];issues=[];seen=set()
    evidence={e['evidence_id']:e for e in run.evidences.get(target.key,[])}
    expected=FinancialContext(company=target.company,corp_code=target.corp_code,year=target.fiscal_year,
                              scope=target.scope,rcept_no=target.rcept_no)
    for finding in run.findings.get(target.key,[]):
        for question in finding.get('question_results',[]):
            for number in question.get('numbers',[]):
                label=metric_label(number['metric'],number.get('account_name',''))
                common={'target_key':target.key,'subtopic_ids':[finding['subtopic_id']],'subject':label}
                try:
                    numeric=Decimal(str(number['value']))
                    if not numeric.is_finite():raise InvalidOperation()
                except (InvalidOperation,ValueError):
                    issues.append(Issue(code='fact_invalid_value',detail=f'{label}: 유한한 숫자가 아닙니다.',**common));continue
                context=FinancialContext.model_validate(number['context'])
                if context!=expected:
                    issues.append(Issue(code='fact_context_mismatch',detail=f'{label}: 기업·기간·기준·공시가 다릅니다.',**common));continue
                if number.get('amount_input') is not None:
                    try:
                        amount_input=CStructuredAmount.model_validate(number['amount_input'])
                        normalized=amount_input.normalize()
                        basis=amount_input.basis
                        if (number['unit']!='원' or normalized.value_won!=numeric or basis is None or
                            (basis.corp_code,basis.year,basis.scope,basis.rcept_no,basis.metric)!=
                            (context.corp_code,context.year,context.scope,context.rcept_no,number['metric'])):
                            raise ValueError('입력 기준 불일치')
                    except ValueError:
                        issues.append(Issue(code='fact_input_mismatch',detail=f'{label}: 저장 입력과 정규화 값·기준이 다릅니다.',
                            category='actual_error',severity='blocking',responsible_agents=['C'],**common));continue
                ids=list(dict.fromkeys(number.get('source_ids',[])))
                if not ids or any(i not in evidence for i in ids):
                    issues.append(Issue(code='fact_source_missing',detail=f'{label}: 실제 장부의 출처가 없습니다.',**common));continue
                if not all(any(source_supports_metric(evidence[i],metric,year) for i in ids)
                           for metric,year in required_source_metrics(number['metric'],context.year)):
                    issues.append(Issue(code='fact_source_mismatch',detail=f'{label}: 인용한 계정·기간이 계산 입력과 다릅니다.',**common));continue
                raw=Claim(id='structured',item=label,text=label,value=float(number['value']),value_text=number['value'],unit=number['unit'],
                          statement_type=number.get('statement_type') or 'unknown',value_role='amount',
                          year=context.year,scope=context.scope)
                try:
                    verdict=judge(raw,store,target.corp_code,target.fiscal_year,target.rcept_no)
                except DB_ERRORS:
                    issues.append(Issue(code='fact_missing_data',detail=f'{label}: 기준값 조회에 실패했습니다.',category='missing_data',**common));continue
                if verdict.label!='match':
                    issues.append(Issue(code='fact_mismatch' if verdict.label=='mismatch' else 'fact_unclear_basis',
                        detail=f'{label}: {verdict.explanation}',severity='blocking' if verdict.label=='mismatch' else 'warning',
                        category='actual_error' if verdict.label=='mismatch' else verdict.reason_code if verdict.reason_code in ('missing_data','unsupported','unclear_basis') else 'unclear_basis',
                        retryable=verdict.label=='mismatch',**common));continue
                identity=json.dumps([number['metric'],number['value'],number['unit'],number['context'],ids],sort_keys=True)
                identifier='F'+sha256(identity.encode()).hexdigest()[:16]
                if identifier in seen:continue
                seen.add(identifier)
                entries.append({'id':identifier,'metric':number['metric'],'label':label,'value':number['value'],
                    'unit':number['unit'],'context':number['context'],'source_ids':ids,
                    'amount_input':number.get('amount_input'), 'amount_comparison':verdict.amount_comparison,
                    'subtopic_id':finding['subtopic_id'],'verification':'verified','method':'db_and_common_formula',
                    'sources':[{k:evidence[i].get(k) for k in ('source_file','chunk_id','source_xpath','pdf_page')} for i in ids]})
    return entries,issues


def render_fact(fact):
    """검증된 원문 단위를 유지해 숫자와 출처를 코드로 표시한다."""
    amount=Decimal(str(fact['value']))
    if not amount.is_finite():raise ValueError('비유한 사실값입니다.')
    if fact['unit']=='%':amount=amount.quantize(Decimal('0.01'),ROUND_HALF_UP)
    elif amount==amount.to_integral_value():amount=amount.quantize(Decimal(1))
    return f"{amount:,f}{fact['unit']} "+' '.join('['+i+']' for i in fact['source_ids'])


def expand_fact_references(text, facts):
    """작성 AI가 쓴 사실 토큰만 교체한다. 없는 사실 ID는 오류로 남겨 출력 검사가 차단하게 한다."""
    verified={f['id']:f for f in facts if f.get('verification')=='verified'}
    def replace(match):
        fact=verified.get(match[1])
        if fact is None:return match[0]
        unit=match[2] or ''  # 값에 단위가 이미 붙으므로 작성 AI가 덧붙인 같은 단위는 버린다.
        return render_fact(fact)+('' if unit==fact['unit'] else unit)
    return re.sub(r'\[\[FACT:([^\]]+)\]\](원|%)?',replace,text)


# 차입약정의 부채비율 유지 조건. 예: "부채비율 200% 이하 유지"
_DEBT_RATIO_LIMIT=re.compile(r'부채\s*비율[^0-9%.\n]{0,15}?(\d[\d,]*(?:\.\d+)?)\s*%\s*(이하|미만|이내)')
_COVENANT_WORDS=re.compile(r'약정|유지|기한의\s*이익')
COVENANT_PREFIX='약정 기준 비교:'

def covenant_lines(facts,evidences,year):
    """공시에 적힌 부채비율 유지 조건을 검증된 부채비율이 넘으면 알리는 문장. 위반 여부는 판정하지 않는다.

    AI는 두 수치를 따로 쓰고 비교를 빠뜨릴 수 있어 코드가 비교한다.
    """
    ratio=next((f for f in facts if f.get('metric')=='debt_ratio' and f.get('verification')=='verified'
                and f.get('context',{}).get('year')==year),None)
    if ratio is None:return []
    actual=Decimal(str(ratio['value']))
    exceeded={}
    for evidence in evidences:
        text=evidence.get('text') or ''
        if not _COVENANT_WORDS.search(text):continue
        for number,word in _DEBT_RATIO_LIMIT.findall(text):
            if actual>Decimal(number.replace(',','')):
                exceeded.setdefault((number,word),[]).append(evidence['evidence_id'])
    shown=actual.quantize(Decimal('0.01'),ROUND_HALF_UP)
    return [f"{COVENANT_PREFIX} 공시에 적힌 약정 기준(부채비율 {number}% {word})을 {year}년 말 부채비율 {shown}%가 초과합니다 "
            f"[{', '.join(dict.fromkeys(ids+ratio['source_ids']))}]. 약정상 계산 방식과 채권자의 유예 여부는 원문 확인이 필요합니다."
            for (number,word),ids in exceeded.items()]

def add_covenant_lines(report,lines):
    """리스크 절(없으면 재무 안정성 절) 맨 앞에 넣어 눈에 띄게 한다."""
    if not lines:return report
    block='\n\n'.join(lines)
    for heading in ('## 리스크\n','## 재무 안정성\n'):
        if heading in report:
            return report.replace(heading,f'{heading}\n{block}\n',1)
    return f'{report.rstrip()}\n\n## 약정 기준 확인\n\n{block}\n'

def ledger_table(facts):
    """보고서에 실제 검증한 수치와 근거를 결정론적 표로 포함한다."""
    if not facts:return ''
    lines=['## 검증된 수치 장부','','| 사실 ID | 항목 | 값·출처 | 기준 |','|---|---|---|---|']
    shown=set()
    for f in facts:
        c=f['context'];basis=f"{c['year']}년 · {'연결' if c['scope']=='consolidated' else '별도'} · {c['rcept_no']}"
        row=(f['label'].replace('|','/'),render_fact(f),basis)
        if row in shown:continue  # 같은 값을 두 주제에서 조회한 경우
        shown.add(row)
        lines.append(f"| {f['id']} | {row[0]} | {row[1]} | {basis} |")
    if any(f['label']=='ROE' for f in facts):
        lines+=['','ROE = 당기순이익 / 기초·기말 평균 자본총계']
    if any(f['label']=='현금및현금성자산 증감액' for f in facts):
        lines+=['','현금및현금성자산 증감액 = 기말 잔액 − 기초 잔액. 환율변동 효과가 포함되어 현금흐름표의 순증감과 다를 수 있습니다.']
    return '\n'.join(lines)
