"""E의 수치 오류 지적은 원문에 연결한 뒤 기존 Python 검증기로 재판정한다."""
import re

from fin_research.verify.state import Claim
from fin_research.verify.nodes.verify_claim import judge, DB_ERRORS
from fin_research.verify.accounts import find_alias, normalize_name
from fin_research.tools.financial_expression import resolve_expression
from fin_research.tools.money import decimal_amount, money_unit, UNIT_SCALE
from .models import Issue


def is_numeric_objection(issue):
    """새 오류 이름마다 분기를 늘리지 않고 검토 종류·정형 입력을 우선한다."""
    return issue.check_kind == 'numeric' or issue.numeric_check is not None or issue.code in ('verdict_mismatch','fact_mismatch') or bool(
        re.search(r'UNIT|AMOUNT|DIFF_ERROR|CALC|ARITHMETIC|NUMERIC', issue.code, re.I))


def artifact_strings(value):
    """여러 줄 인용문도 JSON 이스케이프 때문에 근거에서 사라지지 않도록 읽는다."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from artifact_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from artifact_strings(item)


def adjudicate(run, review, stores):
    """LLM 지적만으로 수치 오류를 확정하지 않는다. 기존 Python 오류 목록은 변경하지 않는다."""
    review = dict(review)
    issues, checks = [], []
    for raw in review.get('issues', []):
        issue = Issue.model_validate(raw)
        if not is_numeric_objection(issue):
            issues.append(raw)
            continue
        result = None
        message = '수치 오류 지적에 원문·값·단위·출처가 없어 코드로 재현하지 못했습니다.'
        try:
            target = next((t for t in run.request.targets if t.key == issue.target_key), None)
            if target is None and len(run.request.targets) == 1:
                target = run.request.targets[0]
            data = issue.numeric_check.model_dump() if issue.numeric_check else {}
            if target is None or not data:
                raise ValueError(message)
            ids = data.pop('evidence_ids', [])
            known = {e['evidence_id'] for e in run.evidences.get(target.key, [])}
            ids = [s.removeprefix(target.key + '.') for s in ids]
            if not ids or set(ids) - known:
                raise ValueError('수치 오류 지적의 출처 ID를 확인하지 못했습니다.')
            text = data.get('text') or issue.location
            # 별도 검사 메모를 다시 수치 주장으로 지적해도 실제 오류로 확정하지 않는다.
            # 동일한 문장이 실제 본문·조사 결과·원문에도 있으면 기존 검증을 계속 수행한다.
            from .verification_notes import assertion_report
            compact_text = re.sub(r'\s+', '', text or '')
            memo = re.sub(r'\s+', '', '\n'.join(run.report_verification_notes.get(target.key, [])))
            factual = [run.findings.get(target.key, []), assertion_report(run, target),
                       run.evidences.get(target.key, [])]
            factual_corpus = re.sub(r'\s+', '', '\n'.join(artifact_strings(factual)))
            if compact_text and compact_text in memo and compact_text not in factual_corpus:
                raise ValueError('검사 이력의 메모이며 확정된 재무 주장이 아닙니다. 실제 본문·원문을 확인해야 합니다.')
            # 검증 대상 발언·초안과 인용 원문에 실제 존재하는 문장만 받아들인다.
            artifacts = [run.findings.get(target.key, []), run.drafts.get(target.key, ''),
                         run.department_reports, run.evidences.get(target.key, [])]
            corpus = re.sub(r'\s+', '', '\n'.join(artifact_strings(artifacts)))
            if not text or re.sub(r'\s+', '', text) not in corpus:
                raise ValueError('수치 오류 지적의 대상 문장을 실제 산출물에서 찾지 못했습니다.')
            raw_value = data['value_text']
            value = decimal_amount(raw_value)
            compact = re.sub(r'[\s,]', '', text).replace('−', '-').replace('△', '-')
            token = re.sub(r'[\s,]', '', str(raw_value)).replace('−', '-').replace('△', '-')
            if not re.search(r'(?<![\d.])' + re.escape(token) + r'(?![\d.])', compact):
                raise ValueError('검증 대상 문장에 지적한 숫자가 없습니다.')
            units = '|'.join(sorted(UNIT_SCALE, key=len, reverse=True)) + '|%'
            inline = re.findall(r'(?<![\d.])' + re.escape(token) + r'(?![\d.])(' + units + ')', compact)
            unit = data.get('unit')
            if inline:
                expected_units = {u if u == '%' else money_unit(u) for u in inline}
                if (unit if unit == '%' else money_unit(unit or '')) not in expected_units:
                    raise ValueError('지적한 단위가 검증 대상 문장의 실제 단위와 다릅니다.')
            else:
                unit_quote = data.pop('unit_quote', '')
                sources = [e.get('text', '') for e in run.evidences.get(target.key, []) if e['evidence_id'] in ids]
                if not unit_quote or not any(unit_quote in source for source in sources) or not re.search(
                        r'단위\s*[:：]\s*' + re.escape(unit or '') + r'(?![가-힣])', unit_quote):
                    raise ValueError('표 금액의 단위를 확인할 원문 단위 헤더가 없습니다.')
            data.pop('unit_quote', None)
            if data.get('scope') not in ('consolidated', 'separate') or data.get('year') not in (
                    target.fiscal_year, target.fiscal_year-1):
                raise ValueError('수치 오류 지적의 기간·연결/별도 기준이 불명확합니다.')
            if data['scope'] != target.scope:
                raise ValueError('수치 오류 지적이 실행 대상의 연결/별도 기준과 다릅니다.')
            scopes = {scope for word, scope in [('연결', 'consolidated'), ('별도', 'separate')] if word in text}
            if len(scopes) == 1 and data['scope'] not in scopes:
                raise ValueError('수치 오류 지적이 원문 문장의 연결/별도 기준과 다릅니다.')
            expression = resolve_expression(data['item'], data.get('operation', 'level'), data.get('base_item'),
                                            statement_type=data.get('statement_type', 'unknown'))
            alias = find_alias(expression.item)
            names = alias.names if alias else {normalize_name(expression.item)}
            from fin_research.tools.metric_identity import metric_key, METRICS
            identity = metric_key(expression.item)
            if identity:
                names = set(METRICS[identity][2])
            if not any(name in normalize_name(text) for name in names):
                raise ValueError('지적한 항목명이 검증 대상 문장의 계정과 연결되지 않습니다.')
            years = {int(y) for y in re.findall(r'(?<!\d)(20\d{2})\s*년', text)}
            if data.get('operation', 'level') == 'level' and len(years) == 1 and data['year'] not in years:
                raise ValueError('지적한 연도가 검증 대상 문장에 적힌 연도와 다릅니다.')
            # 문장·출처를 각각 원본과 대조한 뒤 코드가 인용을 결합한다. 모델의 미확인 인용은 추가하지 않는다.
            claim = Claim(id='guard_numeric_check', **{**data, 'text': text+' ['+', '.join(ids)+']', 'value': float(value)})
            result = judge(claim, stores[target.key], target.corp_code, target.fiscal_year, target.rcept_no,
                           source_evidences=[e for e in run.evidences.get(target.key, []) if e['evidence_id'] in ids])
            message = result.explanation
        except (ValueError, KeyError, TypeError, *DB_ERRORS) as exc:
            # 세부 DB 접속 정보는 검토 로그에 출력하지 않는다.
            message = str(exc) if isinstance(exc, (ValueError, KeyError, TypeError)) else '수치 재검증 자료 조회에 실패했습니다.'
        confirmed = result is not None and result.label == 'mismatch'
        if confirmed:
            amended = issue.model_copy(update={'severity': 'blocking', 'category': 'actual_error',
                'retryable': True, 'detail': issue.detail + ' [코드 재검증] ' + message})
        else:
            amended = issue.model_copy(update={
                'code': 'llm_numeric_objection_rejected' if result and result.label == 'match' else 'llm_numeric_review_required',
                'severity': 'warning', 'category': 'unclear_basis' if result and result.reason_code=='unclear_basis' else 'review_required', 'retryable': False,
                'detail': issue.detail + ' [코드 재검증] ' + message})
        checks.append({'original_issue': raw, 'confirmed_numeric_error': confirmed,
                       'verdict': result.model_dump(mode='json') if result else None, 'detail': message})
        issues.append(amended.model_dump(mode='json'))
    review['issues'] = issues
    review['numeric_adjudications'] = checks
    return review
