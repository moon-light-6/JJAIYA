"""조사 숫자를 DB·공통 계산과 직접 대조해 보고서가 재사용할 사실 장부를 만든다."""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

from fin_research.tools.financial_catalog import CATALOG
from fin_research.tools.financial_models import FinancialContext
from fin_research.verify.state import Claim
from fin_research.verify.nodes.verify_claim import judge, DB_ERRORS
from .models import Issue

RATIO_LABELS={'roe':'ROE','debt_ratio':'부채비율','current_ratio':'유동비율','operating_margin':'영업이익률'}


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
                context=FinancialContext.model_validate(number['context'])
                if context!=expected:
                    issues.append(Issue(code='fact_context_mismatch',detail=f'{label}: 기업·기간·기준·공시가 다릅니다.',**common));continue
                ids=list(dict.fromkeys(number.get('source_ids',[])))
                if not ids or any(i not in evidence for i in ids):
                    issues.append(Issue(code='fact_source_missing',detail=f'{label}: 실제 장부의 출처가 없습니다.',**common));continue
                raw=Claim(id='structured',item=label,text=label,value=float(number['value']),unit=number['unit'],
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
                    'subtopic_id':finding['subtopic_id'],'verification':'verified','method':'db_and_common_formula',
                    'sources':[{k:evidence[i].get(k) for k in ('source_file','chunk_id','source_xpath','pdf_page')} for i in ids]})
    return entries,issues


def render_fact(fact):
    """검증된 원문 단위를 유지해 숫자와 출처를 코드로 표시한다."""
    amount=Decimal(str(fact['value']))
    if not amount.is_finite():raise ValueError('비유한 사실값입니다.')
    if amount==amount.to_integral_value():amount=amount.quantize(Decimal(1))
    return f"{amount:,f}{fact['unit']} "+' '.join('['+i+']' for i in fact['source_ids'])


def expand_fact_references(text, facts):
    """작성 AI가 쓴 사실 토큰만 교체한다. 없는 사실 ID는 오류로 남겨 출력 검사가 차단하게 한다."""
    values={f['id']:render_fact(f) for f in facts if f.get('verification')=='verified'}
    return re.sub(r'\[\[FACT:([^\]]+)\]\]',lambda m:values.get(m[1],m[0]),text)


def ledger_table(facts):
    """보고서에 실제 검증한 수치와 근거를 결정론적 표로 포함한다."""
    if not facts:return ''
    lines=['## 검증된 수치 장부','','| 사실 ID | 항목 | 값·출처 | 기준 |','|---|---|---|---|']
    for f in facts:
        c=f['context'];basis=f"{c['year']}년 · {'연결' if c['scope']=='consolidated' else '별도'} · {c['rcept_no']}"
        lines.append(f"| {f['id']} | {f['label'].replace('|','/')} | {render_fact(f)} | {basis} |")
    return '\n'.join(lines)
