"""작성 AI에게 맡기면 빠지거나 오해되는 내용을 코드가 보고서에 덧붙인다 (모델 호출 없음).

- 설비투자를 물었는데 AI가 금액을 빠뜨린 경우: DB 현금흐름표의 취득액 표를 넣는다.
- 재무상태표의 '단기차입금'이 실제로는 여러 차입금의 합계인 경우: 주석에서 구성을 찾아 표 밑에 적는다.
"""
from __future__ import annotations

import re

from fin_research.tools.financial_account_tool import _amount
from fin_research.verify.accounts import SCOPE_TO_FS_DIV, normalize_name

CAPEX_TITLE = '설비투자 지출'
_ASKS_CAPEX = re.compile(r'설비\s*투자|자본적\s*지출|capex', re.IGNORECASE)
# (표시 이름, DART 표준 ID, 표준 ID를 쓰지 않은 공시의 계정명)
_CAPEX_ACCOUNTS = (
    ('유형자산 취득', ('ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities',),
     ('유형자산의 취득', '유형자산의 증가')),
    ('투자부동산 취득', ('ifrs-full_PurchaseOfInvestmentProperty',), ('투자부동산의 취득', '투자부동산의 증가')),
    ('무형자산 취득', ('ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities',),
     ('무형자산의 취득', '무형자산의 증가')),
    ('사용권자산 취득', (), ('사용권자산의 취득', '사용권자산의 증가')),
)


def asks_capex(request: str) -> bool:
    return bool(_ASKS_CAPEX.search(request or ''))


def capex_rows(store, context) -> list[dict]:
    """현금흐름표의 자산 취득액. 같은 항목에 서로 다른 값이 있으면 고르지 않고 뺀다.

    store는 실행 중 검증에 쓰는 AccountStore다.
    """
    rows = [r for r in store.rows(context.corp_code, context.year, SCOPE_TO_FS_DIV[context.scope])
            if r.get('sj_div') == 'CF' and str(r.get('account_detail') or '-').strip() in ('-', '')]
    found = []
    for label, account_ids, account_names in _CAPEX_ACCOUNTS:
        wanted = {normalize_name(n) for n in account_names}
        matched = [r for r in rows if r.get('account_id') in account_ids or normalize_name(r.get('account_nm')) in wanted]
        values = {(_amount(r.get('thstrm_amount')), _amount(r.get('frmtrm_amount'))) for r in matched}
        if len(values) != 1:
            continue
        current, prior = values.pop()
        if current is not None:
            found.append({'label': label, 'account_name': matched[0]['account_nm'], 'current': abs(current),
                          'prior': None if prior is None else abs(prior)})
    return found


def capex_section(rows: list[dict], context) -> str:
    """취득액 표. 설비투자의 범위는 정하기 나름이라 합계는 내지 않는다. 행이 없으면 빈 글."""
    if not rows:
        return ''
    scope = '연결' if context.scope == 'consolidated' else '별도'
    lines = [f'## {CAPEX_TITLE}', '',
             f'DART 재무제표 DB · {scope} 현금흐름표의 지출액 · 접수번호 {context.rcept_no} · 단위: 원', '',
             f'| 항목 | {context.year}년 | {context.year - 1}년 | DART 계정명 |', '|---|---:|---:|---|']
    for row in rows:
        prior = '-' if row['prior'] is None else f"{row['prior']:,.0f}"
        lines.append(f"| {row['label']} | {row['current']:,.0f} | {prior} | {row['account_name']} |")
    lines += ['', '어느 항목까지 설비투자로 볼지에 따라 합계가 달라지므로 합산하지 않았습니다.']
    return '\n'.join(lines)


def add_capex_section(report: str, block: str) -> str:
    """요약 바로 앞에 넣는다."""
    if not block:
        return report
    if '\n## 요약\n' in report:
        return report.replace('\n## 요약\n', f'\n{block}\n\n## 요약\n', 1)
    return f'{report.rstrip()}\n\n{block}\n'


_BORROWING_PART = re.compile(
    r'(단기차입금|유동성\s*장기차입금|유동성\s*장기부채|유동성\s*사채|장기차입금|사채)\s*\|?\s*(\d{1,3}(?:,\d{3})*)')
_SUBTOTAL = r'소\s*계\s*\|?\s*'


def borrowing_notes(ledger: list[dict], evidences: list[dict], year: int) -> list[str]:
    """재무상태표의 차입금 값이 주석의 '소계'와 같으면 그 구성을 알려 준다.

    구성 항목의 합이 소계와 맞을 때만 쓴다. 맞지 않으면 표를 잘못 읽은 것이라 아무것도 쓰지 않는다.
    """
    notes = []
    for label in ('단기차입금', '장기차입금'):
        fact = next((f for f in ledger if f.get('label') == label and f.get('verification') == 'verified'
                     and f.get('context', {}).get('year') == year), None)
        if fact is None:
            continue
        found = next(filter(None, (_parts_of(label, float(fact['value']), e) for e in evidences)), None)
        if found:
            parts, unit, evidence_id = found
            listed = ', '.join(f'{name} {amount:,}{unit}' for name, amount in parts)
            notes.append(f"※ 표의 '{label}'은 {listed}을 합한 금액입니다 [{evidence_id}].")
    return notes


def _parts_of(label: str, value: float, evidence: dict):
    text = evidence.get('text') or ''
    for scale, unit in ((10 ** 6, '백만원'), (10 ** 3, '천원')):
        total = round(value / scale)
        for match in re.finditer(_SUBTOTAL + re.escape(f'{total:,}') + r'(?![\d,])', text):
            # 앞 소계 다음부터가 이 소계에 속한 항목이다.
            segment = re.split(_SUBTOTAL, text[:match.start()])[-1][-400:]
            parts = [(' '.join(name.split()), int(number.replace(',', '')))
                     for name, number in _BORROWING_PART.findall(segment)]
            if (len(parts) >= 2 and any(name == label for name, _ in parts)
                    and abs(sum(amount for _, amount in parts) - total) <= len(parts)):
                return parts, unit, evidence['evidence_id']
    return None


def add_borrowing_notes(report: str, notes: list[str]) -> str:
    """재무상태표 표 바로 아래에 넣는다."""
    start = report.find('### 재무상태표')
    if not notes or start < 0:
        return report
    following = re.search(r'\n#{2,3} ', report[start + 1:])
    end = start + 1 + following.start() if following else len(report)
    block = '\n\n'.join(notes)
    return f'{report[:end].rstrip()}\n\n{block}\n{report[end:]}'
