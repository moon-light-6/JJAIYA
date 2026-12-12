"""표시 이름과 분리된 비율 식별자. 다른 개념의 괄호 설명은 임의로 제거하지 않는다."""
import re


METRICS = {
    'roe': ('자기자본이익률', ('당기순이익', '자본총계'),
            ('roe', '자기자본이익률', '자기자본수익률', '평균전체자본roe', '평균자기자본이익률')),
    'debt_ratio': ('부채비율', ('부채총계', '자본총계'), ('부채비율',)),
    'current_ratio': ('유동비율', ('유동자산', '유동부채'), ('유동비율',)),
    'operating_margin': ('영업이익률', ('영업이익', '매출액'), ('영업이익률',)),
    'net_margin': ('순이익률', ('당기순이익', '매출액'), ('순이익률', '당기순이익률')),
    'equity_ratio': ('자기자본비율', ('자본총계', '자산총계'), ('자기자본비율',)),
}


def metric_key(name):
    """공백·대소문자와 동일 개념의 한영 병기만 통일한다. ROE(기말) 등은 보류한다."""
    text = re.sub(r'\s+', '', str(name)).lower()
    aliases = {alias: key for key, (_, _, names) in METRICS.items() for alias in names}
    if text in aliases:
        return aliases[text]
    paired = re.fullmatch(r'([^()（）]+)[(（]([^()（）]+)[)）]', text)
    if paired:
        left, right = (aliases.get(part) for part in paired.groups())
        if left and left == right:
            return left
    return None
