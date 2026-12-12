"""보고서 수정 전후의 Guard 결과를 비교한다.

F가 E의 지적을 반영한 뒤 같은 보고서 검증을 다시 실행하고, 최초 검증의 오류가 해결됐는지(resolved),
남아 있는지(remaining), 수정하면서 새로 생겼는지(new)를 구분한다.
같은 오류인지는 문장이 아니라 오류 코드·조사 대상 키·조사 주제·재무 항목·보고서 위치로 판단한다.
구분 정보가 부족해 같은 오류인지 확실하지 않으면 해결로 보지 않고 남은 오류(ambiguous)로 둔다.
진행 차단 여부는 기존 정책대로 Python 검사 결과로만 정한다. LLM 지적은 비교 기록에만 남는다.
"""
from __future__ import annotations

from hashlib import sha256
import json
import re

from .guard import blocks
from .models import Issue

_BRIEF_FIELDS = ('code', 'severity', 'category', 'target_key', 'subtopic_ids', 'subject', 'location', 'detail')
# numeric_review는 코드로 확인되지 않은 E의 수치 지적 코드를 바꿔 경고로 남긴다. 같은 수치 지적으로 본다.
_SAME_CODE = {'llm_numeric_review_required': 'fact_mismatch', 'llm_numeric_objection_rejected': 'fact_mismatch'}


def revision_digest(run) -> str:
    """F의 수정이 실제로 보고서를 바꿨는지 판단하는 해시. 초안과 보고서 검증 메모를 함께 본다.

    통합 브랜치의 OfficeRun에는 문장별 근거 확인(report_checks) 필드가 없으므로 있을 때만 포함한다.
    """
    data = {'drafts': run.drafts, 'report_verification_notes': getattr(run, 'report_verification_notes', None),
            'report_checks': getattr(run, 'report_checks', None)}
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def _norm(text) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip().lower()


def _code(issue: dict) -> str:
    code = issue.get('code', '')
    return _SAME_CODE.get(code, code)


def _identity(issue: dict) -> tuple:
    return (_code(issue), issue.get('target_key', ''), tuple(sorted(issue.get('subtopic_ids') or [])),
            _norm(issue.get('subject')), _norm(issue.get('location')))


def _weak(issue: dict) -> bool:
    """오류 코드 외에 대상·주제·항목·위치가 하나도 없으면 같은 오류인지 구분할 수 없다."""
    return not (issue.get('target_key') or issue.get('subtopic_ids') or issue.get('subject') or issue.get('location'))


def _blocking(issue: dict, stage: str) -> bool:
    """진행 차단은 Python 판정만 따른다. LLM 지적은 advisory 경고다."""
    if issue['origin'] != 'python':
        return False
    return blocks(Issue.model_validate({k: v for k, v in issue.items() if k in Issue.model_fields}), stage)


def _items(entry: dict) -> list[dict]:
    """Guard 기록에서 Python·LLM 지적을 출처 표시와 함께 꺼낸다."""
    found = [{**i, 'origin': 'python'} for i in entry.get('python', {}).get('issues', [])]
    review = (entry.get('llm') or {}).get('review') or {}
    found += [{**i, 'origin': 'llm'} for i in review.get('issues', [])]
    return found


def _same(rule: str, before: dict, after: dict) -> bool:
    if rule == 'exact':
        return _identity(before) == _identity(after) and _norm(before.get('detail')) == _norm(after.get('detail'))
    if rule == 'identity':
        # 금액·문구가 바뀌어도 대상·주제·항목·위치가 같으면 같은 오류다.
        return not (_weak(before) or _weak(after)) and _identity(before) == _identity(after)
    # ambiguous: 한쪽이라도 구분 정보가 없으면 같은 코드·같은 대상을 같은 오류일 수 있다고 본다.
    targets = {before.get('target_key'), after.get('target_key')} - {'', None}
    return (_code(before) == _code(after) and (_weak(before) or _weak(after)) and len(targets) <= 1)


def _brief(issue: dict) -> dict:
    return {'origin': issue['origin'], **{k: issue.get(k, '' if k != 'subtopic_ids' else []) for k in _BRIEF_FIELDS}}


def compare(baseline: dict, revised: dict, stage: str = 'report_revision') -> dict:
    """최초 보고서 Guard 기록과 수정 후 Guard 기록을 비교한다."""
    before, after = _items(baseline), _items(revised)
    left, right = list(range(len(before))), list(range(len(after)))
    remaining = []
    for rule in ('exact', 'identity', 'ambiguous'):
        for b in list(left):
            match = next((a for a in right if _same(rule, before[b], after[a])), None)
            if match is None:
                continue
            left.remove(b)
            right.remove(match)
            item = after[match]
            remaining.append({**_brief(item), 'match': rule, 'before_detail': before[b].get('detail', ''),
                              'before_severity': before[b].get('severity', ''),
                              'blocking': _blocking(item, stage)})
    resolved = [{**_brief(before[b]), 'blocking_before': _blocking(before[b], baseline.get('stage', 'report'))}
                for b in left]
    new = [{**_brief(after[a]), 'blocking': _blocking(after[a], stage)} for a in right]
    return {
        'method': '오류 코드·대상 키·조사 주제·재무 항목·보고서 위치 기준 비교. 구분 정보가 부족하면 해결로 보지 않음',
        'resolved': resolved, 'remaining': remaining, 'new': new,
        'counts': {'resolved': len(resolved), 'remaining': len(remaining), 'new': len(new),
                   'remaining_blocking': sum(i['blocking'] for i in remaining),
                   'new_blocking': sum(i['blocking'] for i in new),
                   'ambiguous': sum(i['match'] == 'ambiguous' for i in remaining)},
    }
