"""사용자가 요청한 항목의 조사 내용이 보고서에서 빠지지 않았는지 확인한다.

조사 담당은 찾았는데 작성 AI가 옮기지 않는 경우가 있다. 조사 문장에서 요청 항목 이름 바로 뒤에
적힌 금액을 찾고, 보고서에 그 항목과 금액을 함께 말한 문장이 없으면 빠진 것으로 본다.
뜻을 해석하지 않고 이름과 금액만 맞춰 본다.
조사 담당이 옮기지 않은 것도 있어, 원문이 항목 이름에 금액을 바로 붙여 적은 문장도 같은 방법으로 확인한다.
"""
from __future__ import annotations

import re
from decimal import Decimal

from fin_research.research.cited_writing import UNCONFIRMED
from fin_research.research.text_checks import split_sentences

_CITATION = re.compile(r'\[[^\[\]]*\bS\d+\b[^\[\]]*\]')
_AMOUNT = re.compile(r'(\d[\d,]*(?:\.\d+)?)\)?(백만원|천원|억원|조원|억|조|원)')
_SCALE = {'원': 1, '천원': 10**3, '백만원': 10**6, '억': 10**8, '억원': 10**8, '조': 10**12, '조원': 10**12}
_NEAR = 60  # 이름 뒤 이 글자 수 안에 처음 나오는 금액을 그 항목의 금액으로 본다
_ROUNDING = Decimal('0.005')  # '2.13조원'처럼 반올림해 적은 금액도 같은 금액이다
_MAX_NOTES = 4  # 항목 하나에 대해 작성 AI에게 다시 주는 조사 문장 수
# 원문에서 한 문장씩 끊는 곳: 설명 항목 기호, 각주 번호, 띄어쓰기 없이 이어진 문장
_BREAK = re.compile(r'\s+[-ㆍ•※]\s+|\(\*\d*\)|(?<=다\.)')
_LONG_STATEMENT = 200  # 이보다 긴 것은 표나 여러 문장이 뭉친 것이라 옮기지 않는다
_PERCENT = re.compile(r'(\d+(?:\.\d+)?)%')
_BARE_WON = re.compile(r'\d{1,3}(?:,\d{3}){3,}')  # 단위 없이 원으로 적은 표의 값
# 요약에 가져올 문장은 항목 전체의 값을 말한 것부터 고른다. 세부 항목 하나의 값을 대표로 올리지 않기 위해서다
_HEADLINES = (r'\s*(?:의\s*)?(?:잔액|합계|총액|소계)(?:\s*\([^()]*\))?(?:은|는|이|가)\s', r'(?:은|는|이|가)\s(?!아니)')  # '우발부채가 아니므로'는 그 항목의 값이 아니다
_POINTING_BACK = re.compile(r'^(?:같은|해당|이)\s+\S+에서\s+')  # 요약에 옮기면 가리키는 곳이 없어지는 말
_SOURCE = re.compile(r'(?<![A-Za-z0-9_])S\d+(?![A-Za-z0-9_])')
_SAME_ITEM = 0.7  # 작년 값 문장의 말이 이 비율 이상 올해 값 문장에도 있으면 같은 항목으로 본다


def squash(text: str) -> str:
    return re.sub(r'\s+', '', text).lower()


def item_names(item) -> list[str]:
    """항목 이름과 다른 이름들. '미청구공사(계약자산)'처럼 괄호로 적으면 어느 한쪽만 있어도 된다."""
    names = (squash(part) for name in (item.name, *item.aliases) for part in re.split(r'[()（）]', name))
    return [name for name in dict.fromkeys(names) if name]


def _sentences(text: str):
    return (sentence for row in text.split('\n') for sentence in split_sentences(row))


def _won(amount: re.Match) -> Decimal:
    return Decimal(amount[1].replace(',', '')) * _SCALE[amount[2]]


def _same(said: Decimal, amount: Decimal) -> bool:
    return abs(said - amount) <= amount * _ROUNDING


def amounts_of(sentence: str, names: list[str]) -> list[Decimal]:
    """한 문장에서 항목 이름 뒤에 적힌 금액(원)."""
    plain = squash(_CITATION.sub('', sentence))
    found = []
    for name in names:
        # '배당금수익'(받은 것)은 '배당'(주는 것)과 다른 계정이다
        for match in re.finditer(re.escape(name) + r'(?!금?수익)', plain):
            if amount := _AMOUNT.search(plain[match.end():match.end() + _NEAR]):
                found.append(_won(amount))
    return found


def missing_requests(items: list, notes: list[tuple[str, dict]], report: str) -> list[tuple]:
    """notes는 (하위 주제 id, 조사 때 근거를 확인한 문장). [(빠진 항목, 그 항목을 말한 조사 문장들)]."""
    missing = []
    for item in items:
        names = item_names(item)
        related, wanted = [], set()
        for topic, note in notes:
            if not note.get('passed') or UNCONFIRMED.search(note['text']):
                continue
            if set(amounts_of(note['text'], names)) - wanted:  # 새 금액을 말한 문장만
                related.append((topic, note))
                wanted |= set(amounts_of(note['text'], names))
        if related and not any(_same(said, amount)
                               for sentence in _sentences(report)
                               for said in amounts_of(sentence, names) for amount in wanted):
            missing.append((item, related[:_MAX_NOTES]))
    return missing


def _attached_amounts(sentence: str, names: list[str]) -> list[Decimal]:
    """'2.13조원의 CapEx', 'CapEx는 2.13조원'처럼 항목 이름에 바로 붙여 적은 금액(원)."""
    plain = squash(_CITATION.sub('', sentence))
    found = []
    for name in names:
        name = re.escape(name)
        for pattern in (_AMOUNT.pattern + '의' + name + r'(?!금?수익)',
                        name + r'(?:은|는|이|가|:)?(?:총|약)?' + _AMOUNT.pattern):
            found += [_won(match) for match in re.finditer(pattern, plain)]
    return found


def missing_statements(items: list, evidences: list[dict], topics: dict[str, str], report: str) -> list[tuple]:
    """원문이 요청 항목의 금액을 직접 적었는데 보고서 어디에도 그 금액이 없는 것. missing_requests와 같은 모양.

    topics는 하위 주제 id별 제목·질문·조사 문장이다. 항목 이름이 가장 많이 나오는 주제에 넣는다.
    """
    if not topics:
        return []
    plain = squash(_CITATION.sub('', report))
    said = [_won(m) for m in _AMOUNT.finditer(plain)] + [Decimal(v.replace(',', '')) for v in _BARE_WON.findall(plain)]
    missing = []
    for item in items:
        names = item_names(item)
        # 보고서가 이미 금액을 말한 이름은 찾지 않는다. '배당금'을 적었으면 원문의 다른 배당 금액까지 넣지 않는다
        unsaid = [name for name in names
                  if not any(amounts_of(sentence, [name]) for sentence in _sentences(report))]
        found = next(((evidence['evidence_id'], part)
                      for evidence in evidences
                      for sentence in _sentences(evidence.get('text') or '')
                      for part in map(str.strip, _BREAK.split(sentence))
                      # 설명 문장만 본다. 별도 재무제표 기준 금액은 연결 보고서에 섞지 않는다
                      if len(part) <= _LONG_STATEMENT and re.search(r'다\.?$', part) and '별도' not in part
                      and (amounts := _attached_amounts(part, unsaid))
                      # 반올림한 값끼리는 우연히 겹치므로(2.13조원과 상환액 2,121,501백만원) 똑같은 금액만 이미 쓴 것으로 본다
                      and not any(amount in said for amount in amounts)), None)
        if found is None:
            continue
        source, quote = found
        topic = max(topics, key=lambda t: sum(squash(topics[t]).count(name) for name in names))
        missing.append((item, [(topic, {'text': f'공시 원문에는 "{quote.rstrip(".")}"라고 적혀 있습니다 [{source}].',
                                        'passed': True, 'quotes': [{'source_id': source, 'line': quote}]})]))
    return missing


def home_topics(items: list, subtopics: list) -> dict[str, str]:
    """항목마다 그 항목을 물은 하위 주제 id. 항목 이름으로 찾고, 없으면 다른 이름으로 찾는다."""
    found = {}
    for item in items:
        topic = next((t.id for name in item_names(item) for t in subtopics
                      if any(name in squash(question) for question in t.questions)), None)
        if topic:
            found[item.name] = topic
    return found


def summary_additions(items: list, summary: str, bodies: list[str]) -> list[str]:
    """요청 항목이 요약에 아예 없으면, 본문에서 그 항목의 값을 말한 문장을 가져온다."""
    plain = squash(summary)
    sentences = [s.strip() for text in bodies for s in _sentences(text) if not UNCONFIRMED.search(s)]
    added = []
    for item in items:
        if any(name in plain for name in item_names(item)):
            continue
        patterns = [re.compile(re.escape(name) + ending) for ending in _HEADLINES for name in (item.name, *item.aliases)]
        found = next((s for pattern in patterns for s in sentences
                      if pattern.search(s) and _AMOUNT.search(squash(s))), None)
        if found:
            added.append(_POINTING_BACK.sub('', found))
    return list(dict.fromkeys(added))


def _figures(text: str) -> tuple[list[Decimal], list[Decimal]]:
    """글에 적힌 (금액, 비율)."""
    plain = squash(_CITATION.sub('', text))
    return [_won(m) for m in _AMOUNT.finditer(plain)], [Decimal(v) for v in _PERCENT.findall(plain)]


def _says(text: str, note: str) -> bool:
    """note에 적힌 금액·비율 중 하나라도 글에 있는가. 숫자가 없는 문장은 있는 것으로 본다."""
    amounts, rates = _figures(text)
    wanted, percents = _figures(note)
    return (not (wanted or percents)
            or any(_same(a, w) for a in amounts for w in wanted)
            or any(abs(a - p) <= Decimal('0.05') for a in rates for p in percents))


def _wording(text: str) -> set[str]:
    """숫자·출처·당기/전기 표시를 뺀 말을 두 글자씩 나눈 것."""
    plain = re.sub(r'[^가-힣A-Za-z]', '', re.sub(r'\[[^\]]*\]|당기|전기|전년', '', text))
    return {plain[i:i + 2] for i in range(len(plain) - 1)}


def prior_year_note(note: str, others: list[str], year: int) -> str | None:
    """note가 올해 값만 말하면, 같은 원문에서 같은 항목의 작년 값만 말한 문장을 찾는다."""
    last_year = re.compile(rf'전기|전년|{year - 1}년')
    if last_year.search(note):
        return None
    sources, wording = set(_SOURCE.findall(note)), _wording(note)
    for other in others:
        mine = _wording(other)
        if (last_year.search(other) and not re.search(rf'당기|{year}년', other)
                and sources & set(_SOURCE.findall(other))
                and mine and len(mine & wording) >= _SAME_ITEM * len(mine)):
            return other
    return None


def add_prior_year(text: str, notes: list[str], year: int) -> str:
    """글에 올해 값만 있으면, 같은 항목의 작년 값을 말한 조사 문장을 그 값을 말한 문장 뒤에 넣는다."""
    notes = [n for n in dict.fromkeys(notes) if not UNCONFIRMED.search(n)]
    for note in notes:
        other = prior_year_note(note, notes, year)
        if not other or not any(_figures(note)) or not _says(text, note) or _says(text, other):
            continue
        said = next((s for s in _sentences(text) if any(_figures(s)) and _says(s, note)), None)
        text = text.replace(said, f'{said.rstrip()} {other}', 1) if said and said in text else f'{text} {other}'
    return text


def drop_denials(text: str, items: list) -> str:
    """내용을 찾아 넣은 항목을 '확인하지 못했다'고 말하는 문장을 지운다."""
    names = [name for item in items for name in item_names(item)]
    for sentence in list(_sentences(text)):
        if UNCONFIRMED.search(sentence) and any(name in squash(sentence) for name in names):
            text = text.replace(sentence, '')
    return re.sub(r'(?<=\S)[ \t]{2,}', ' ', text).strip()
