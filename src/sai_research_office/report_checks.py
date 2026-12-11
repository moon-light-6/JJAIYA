"""조사 답변·보고서를 쓸 때 문장마다 확인한 결과를 검증 결과로 바꾼다."""
from __future__ import annotations

from .models import Issue


def research_checks(findings: list[dict]) -> list[dict]:
    """조사 답변을 만들 때 남긴 문장별 확인 결과."""
    return [c for f in findings for q in f.get('question_results', []) for c in q.get('sentence_checks', [])]


def cited_detail(checks: list[dict]) -> dict:
    """작성 때의 문장별 확인 결과를 화면이 읽는 검증 결과 모양으로 바꾼다. 뺀 문장은 글에 없다."""
    kept = [c for c in checks if c['passed']]
    removed = [c for c in checks if not c['passed']]
    return {'claims': [{'id': f'C{n}', 'item': c['section'], 'text': c['text'], 'quotes': c.get('quotes', [])}
                       for n, c in enumerate(kept, 1)],
            'verdicts': [{'claim_id': f'C{n}', 'label': 'match', 'explanation': '숫자가 고른 근거 줄에 있습니다.'}
                         for n in range(1, len(kept) + 1)],
            'summary': {'match': len(kept), 'mismatch': 0, 'unverifiable': 0, 'not_found': 0, 'total': len(kept)},
            'removed_sentences': removed, 'errors': [], 'warnings': []}


def missing_required(required: list[str], verified: set, target_key: str) -> list[Issue]:
    """필수 검증 항목 가운데 확인하지 못한 것."""
    from fin_research.tools.financial_expression import requirement_key
    return [Issue(code='required_verification_missing', detail=f'필수 항목 {item}의 검증을 완료하지 못했습니다.',
                  target_key=target_key, subject=item, category='missing_data', severity='blocking')
            for item in required if requirement_key(item) not in verified]


def cited_issues(detail: dict, ledger: list[dict], required: list[str], target_key: str,
                 final: bool = True) -> list[Issue]:
    """final이 아니면 조사 결과다. 숫자만 조사한 경우 설명 문장이 없어도 되므로 막지 않는다."""
    from fin_research.tools.financial_expression import requirement_key
    issues = []
    if removed := detail['removed_sentences']:
        listed = ' / '.join(f"{c['section']}: {c['reason']}" for c in removed[:5])
        issues.append(Issue(code='sentences_removed', target_key=target_key, category='review_required',
                            detail=f"근거와 맞지 않는 문장 {len(removed)}개를 {'보고서' if final else '조사 결과'}에서 뺐습니다. {listed}"))
    if final and not detail['claims']:
        issues.append(Issue(code='no_numeric_verdict', detail='근거를 확인한 문장이 없습니다.', severity='blocking',
                            target_key=target_key))
    verified = {requirement_key(f['label']) for f in ledger}
    return issues + missing_required(required, verified, target_key)
