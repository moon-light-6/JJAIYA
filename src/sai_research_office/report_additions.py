"""작성 AI에게 맡기면 빠지거나 오해되는 내용을 코드가 보고서에 덧붙인다 (모델 호출 없음).

- 설비투자를 물었는데 AI가 금액을 빠뜨린 경우: DB 현금흐름표의 취득액 표를 넣는다.
- 재무상태표의 '단기차입금'이 실제로는 여러 차입금의 합계인 경우: 주석에서 구성을 찾아 표 밑에 적는다.
- 수익성 절에 매출·영업이익 증감률이나 영업이익률의 변화가 빠진 경우: 검증된 수치로 문장을 써 넣는다.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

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


# (검증된 사실의 이름, 보고서에 쓰는 문장의 앞부분)
_PROFIT_CHANGES = (('매출액 증감률', '전년 대비 매출액은'), ('영업이익 증감률', '전년 대비 영업이익은'),
                   ('영업이익률', '{year}년 영업이익률은'))


def add_profit_changes(report: str, ledger: list[dict], year: int) -> str:
    """수익성 절에 없는 영업이익률 변화와 증감률을 절 맨 앞에 써 넣는다."""
    head = re.search(r'^## 수익성[ \t]*\n\s*(?:부분 확인된 결과입니다\.\s*)?', report, re.M)
    if not head:
        return report
    section = re.split(r'^## ', report[head.end():], flags=re.M)[0]
    facts = {f['label']: f for f in ledger
             if f.get('verification') == 'verified' and f.get('context', {}).get('year') == year}
    if '매출액 증감률' not in facts and (growth := _revenue_growth(facts)):
        facts['매출액 증감률'] = growth
    sentences, said = _margin_change(facts, section, year)
    for label, lead in _PROFIT_CHANGES:
        fact = facts.get(label)
        if fact is None or label in said:
            continue
        value = _percent(fact['value'])
        if f'{abs(value)}%' in section:
            continue
        how = f'{value}%입니다' if label == '영업이익률' else f"{abs(value)}% {_direction(value)}했습니다"
        sentences.append(f'{lead.format(year=year)} {how} {_cited(fact)}.')
    if not sentences:
        return report
    return f"{report[:head.end()]}{' '.join(sentences)}\n\n{report[head.end():]}"


def _margin_change(facts: dict, section: str, year: int) -> tuple[list[str], set[str]]:
    """전년과 올해의 영업이익률, 그리고 같은 기간 매출·원가의 움직임. (문장들, 이미 말한 항목)

    전년 값은 올해 금액에서 증감액을 빼서 구한다. 원인이라고 단정하지 않고 숫자만 나란히 둔다.
    """
    needed = ('매출액', '영업이익', '매출액 증감액', '영업이익 증감액', '영업이익률')
    if any(label not in facts for label in needed):
        return [], set()
    revenue, profit, revenue_change, profit_change = (Decimal(str(facts[label]['value'])) for label in needed[:4])
    if revenue - revenue_change <= 0:
        return [], set()
    prior = _percent((profit - profit_change) / (revenue - revenue_change) * 100)
    current = _percent(facts['영업이익률']['value'])
    if prior == current or f'{prior}%' in section:
        return [], set()
    how = '낮아졌습니다' if current < prior else '높아졌습니다'
    sentences = [f'영업이익률은 전년 {prior}%에서 {year}년 {current}%로 {how} '
                 f"{_cited(*(facts[label] for label in needed))}."]
    said = {'영업이익률'}
    growth, cost = facts.get('매출액 증감률'), facts.get('매출원가 증감률')
    if growth and cost:
        up, spent = _percent(growth['value']), _percent(cost['value'])
        sentences.append(f"같은 기간 매출액은 {abs(up)}% {_direction(up)}했고 매출원가는 "
                         f"{abs(spent)}% {_direction(spent)}했습니다 {_cited(growth, cost)}.")
        said.add('매출액 증감률')
    return sentences, said


def _revenue_growth(facts: dict) -> dict | None:
    """조사에서 증감률을 조회하지 않았으면 매출액과 증감액으로 구한다."""
    if '매출액' not in facts or '매출액 증감액' not in facts:
        return None
    revenue, change = (Decimal(str(facts[label]['value'])) for label in ('매출액', '매출액 증감액'))
    if revenue - change <= 0:
        return None
    return {'value': change / (revenue - change) * 100, 'source_ids': facts['매출액 증감액']['source_ids']}


def _percent(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), ROUND_HALF_UP)


def _direction(value: Decimal) -> str:
    return '감소' if value < 0 else '증가'


def _cited(*facts: dict) -> str:
    return ' '.join(f'[{i}]' for i in dict.fromkeys(i for f in facts for i in f['source_ids']))
