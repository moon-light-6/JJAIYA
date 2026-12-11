"""부문·자회사 수치를 회사 전체 값과 비교해 틀렸다고 하지 않게 한다 (모델 호출 없음)."""
from __future__ import annotations

import re


# 부문·자회사 이름과 수치 항목 사이에 올 수 있는 말: 괄호 설명, 조사, '11.8% 증가한'
_BEFORE_FIGURE = (r'(?:\s*\([^()]{0,20}\))?(?:의|은|는|이|가|에서)?\s*'
                  r'(?:(?:전년\s*대비\s*)?[\d.,]+\s*%\s*(?:증가|감소|성장)(?:한|하여|하며)?\s*)?'
                  r'[(（]?\s*(?:[:：]|매출|영업|당기|순)')
# '유통업 부문: 매출액', '호텔레저업 부문 매출액'처럼 특정 사업부문의 수치를 말하는 표현
_SEGMENT = re.compile(r'([가-힣A-Za-z0-9·]+)\s*부문' + _BEFORE_FIGURE)
# 특정 부문의 이름이 아닌 말. '당사의 부문', '6개 부문'처럼 조사·단위로 끝나는 말도 이름이 아니다.
_GENERIC_SEGMENT = {'영업', '보고', '사업', '각', '전', '전체', '전사', '모든', '주요', '연결', '별도', '당사', '회사',
                    '해당', '관련', '다른', '나머지', '여러', '일부', '상기', '다음', '신규', '기존'}
_NOT_NAME_ENDINGS = ('의', '은', '는', '을', '를', '과', '와', '한', '된', '개', '별', '및', '로', '에')


def segment_names(evidences: list[dict]) -> set[str]:
    """공시 원문의 '건설업 부문' 같은 표현에서 부문 이름을 읽는다. 문장에서 '부문'을 빼고 써도 알아보기 위해서다."""
    found = {name for e in evidences for name in re.findall(r'([가-힣A-Za-z·]{2,})\s*부문', e.get('text', ''))}
    return {name for name in found - _GENERIC_SEGMENT if not name.endswith(_NOT_NAME_ENDINGS)}


_COMPANY_MARK = r'(?:㈜|\(주\)|주식회사)'
_COMPANY_NAME = r'([가-힣A-Za-z0-9&]{2,})'
_MARKED_NAME = rf'(?:{_COMPANY_MARK}\s*{_COMPANY_NAME}|{_COMPANY_NAME}\s*{_COMPANY_MARK})'
_SUBSIDIARY = (
    # '종속기업인 주식회사 지마켓', '종속기업인 신세계건설 주식회사'
    re.compile(rf'종속(?:기업|회사)인\s*{_MARKED_NAME}'),
    # 지분율 표: '주식회사 에스씨케이컴퍼니 | 67.5 |', '신세계건설 주식회사와 그 종속기업(*1) | 100 |'
    re.compile(rf'{_MARKED_NAME}(?:와)?(?:\s*그 종속기업)?(?:\(\*\d+\))*\s*\|\s*(?:100|\d{{1,2}})(?:\.\d+)?\s*%?\s*\|'),
)
_SUBSIDIARY_LIST = re.compile(r'종속(?:기업|회사)\(((?:\(주\)|[^()])+)\)')  # '종속기업(신세계건설㈜, ㈜에스에스지닷컴)'


def subsidiary_names(evidences: list[dict], company: str) -> set[str]:
    """공시가 종속기업이라고 밝힌 회사 이름을 읽는다. 조사 대상 회사 자신은 넣지 않는다."""
    found = set()
    for evidence in evidences:
        text = evidence.get('text', '')
        found.update(match[1] or match[2] for pattern in _SUBSIDIARY for match in pattern.finditer(text))
        for listed in _SUBSIDIARY_LIST.findall(text):
            found.update(match[1] or match[2] for match in re.finditer(_MARKED_NAME, listed))
    found = {re.sub(r'(?<=..)(?:은|는|가|와|과|의|를|을|에)$', '', name) for name in found}
    return found - _GENERIC_SEGMENT - {'이하', company.replace(' ', '')}


def names_segment(claim: dict, names: set[str] = frozenset()) -> bool:
    text = f"{claim.get('item', '')} {claim.get('text', '')}"
    if any(match[1] not in _GENERIC_SEGMENT for match in _SEGMENT.finditer(text)):
        return True
    return any(re.search(r'(?<![가-힣A-Za-z0-9])' + re.escape(name) + _BEFORE_FIGURE, text) for name in names)


def check_segment_claims(detail: dict, evidences: list[dict], ledger: list[dict], company: str = '') -> None:
    """DB에는 부문·자회사별 값이 없어 이 수치를 회사 전체 값과 비교하면 항상 틀린 것으로 나온다.

    '불일치'로 나온 부문·자회사 수치는 대신 근거 원문에 있는 숫자인지 확인한다. 문장의 숫자가 모두 원문에 있으면
    검증 불가(경고)로 바꾸고, 하나라도 없거나 읽을 수 없으면 불일치(차단)로 둔다.
    """
    from .number_provenance import ProvenanceChecker
    claims = {c.get('id'): c for c in detail.get('claims') or []}
    names = segment_names(evidences) | (subsidiary_names(evidences, company) if company else set())
    checker = None
    for verdict in detail.get('verdicts') or []:
        claim = claims.get(verdict.get('claim_id'), {})
        if verdict.get('label') != 'mismatch' or not names_segment(claim, names):
            continue
        checker = checker or ProvenanceChecker({e['evidence_id']: e.get('text', '') for e in evidences}, ledger)
        found = checker.check_paragraph(claim.get('text', ''))
        missing = list(dict.fromkeys(r.mention.raw for r in found if r.status == 'missing'))
        if missing:
            verdict['explanation'] = f"사업부문·자회사 수치 {', '.join(missing)}이(가) 근거 원문에 없습니다."
        elif found:
            verdict.update(label='unverifiable', reason_code='unclear_basis',
                           explanation='사업부문·자회사 수치라 회사 전체 값과 비교하지 않았습니다. 숫자는 근거 원문에 있습니다.')
            if summary := detail.get('summary'):
                summary['mismatch'] -= 1
                summary['unverifiable'] += 1
