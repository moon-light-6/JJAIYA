"""조사에서 근거를 확인한 문장이 초안 본문에서 빠지지 않았는지 확인한다."""
from __future__ import annotations

import re

from fin_research.research.cited_writing import UNCONFIRMED

_CITATION = re.compile(r'\[[^\[\]]*\bS\d+\b[^\[\]]*\]')
_NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')
_MAX_PER_SECTION = 4
_SHINGLE = 5
_REASON = re.compile(r'인하여|인해|때문|따라|위해|통해|설명|약정|계약|보증|담보|의무|출자|편입|발행|취득|처분|소송|전환|상환|증가하였|감소하였|증가했|감소했|지급|제공')
_SHARE = 0.35


def _plain(text: str) -> str:
    return re.sub(r'[\s"\'“”‘’·]', '', _CITATION.sub('', text)).lower()


def _tokens(text: str) -> set[str]:
    """연도·작은 숫자를 뺀 수치 토큰. 쉼표 표기 차이는 무시한다."""
    found = set()
    for raw in _NUMBER.findall(_CITATION.sub('', text)):
        digits = raw.replace(',', '').rstrip('.')
        if (len(digits.replace('.', '')) >= 4 and not re.fullmatch(r'20\d\d', digits)
                or '.' in digits and len(digits) >= 3):
            found.add(digits)
    return found


def _shingles(text: str) -> set[str]:
    plain = _plain(text)
    return {plain[i:i + _SHINGLE] for i in range(max(1, len(plain) - _SHINGLE + 1))}


def is_covered(note: str, report: str) -> bool:
    """수치의 절반 이상 또는 숫자 없는 문장의 말 조각이 본문에 있으면 반영으로 본다."""
    body = _CITATION.sub('', report).replace(',', '')
    numbers = _tokens(note)
    if numbers:
        return sum(number in body for number in numbers) * 2 >= len(numbers)
    wanted = _shingles(note)
    return bool(wanted) and len(wanted & _shingles(report)) >= _SHARE * len(wanted)


def uncovered_notes(notes: list[tuple[str, dict]], section_of: dict[str, str], written: dict[str, str]) -> dict[str, list[dict]]:
    """본문에서 빠진 확인 완료 문장을 절별로 반환한다. 원인·약정 문장을 우선한다."""
    picked: dict[str, list[dict]] = {}
    seen: set[str] = set()
    for topic, note in notes:
        title, text = section_of.get(topic), note.get('text') or ''
        if title is None or not note.get('passed') or UNCONFIRMED.search(text) or len(text) < 20:
            continue
        key = _plain(text)[:40]
        if key in seen or is_covered(text, written.get(title, '')):
            continue
        seen.add(key)
        picked.setdefault(title, []).append(note)

    def weight(note: dict) -> int:
        return 2 * bool(_REASON.search(note['text'])) + bool(_tokens(note['text']))

    return {title: sorted(items, key=lambda note: (-weight(note), len(note['text'])))[:_MAX_PER_SECTION]
            for title, items in picked.items()}
