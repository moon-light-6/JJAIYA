"""글자 수로 잘려 표 중간부터 시작하는 검색 조각에 그 표의 제목 줄을 다시 붙인다.

제목 줄이 없으면 어느 열이 당기이고 전기인지 알 수 없다. 색인은 그대로 두고 검색 결과에만 붙인다.
"""
from __future__ import annotations

import re

_VALUE = re.compile(r"\(?[-−△]?[\d,]+(?:\.\d+)?\)?%?|[-−]")
_HEADER_WORD = re.compile(r"당\s*기|전\s*기|구\s*분|과\s*목|계\s*정|금\s*액|단\s*위|제\s*\d+\s*기")
MARK = "[앞 조각에서 이어지는 표의 제목 줄]"


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.split("|")]


def _is_data_row(line: str) -> bool:
    return "|" in line and any(_VALUE.fullmatch(cell) for cell in _cells(line)[1:])


def _is_header_row(line: str) -> bool:
    return "|" in line and not _is_data_row(line) and bool(_HEADER_WORD.search(line))


def with_table_header(text: str, chunk_id: str, texts: dict[str, str]) -> str:
    """texts는 같은 색인의 {청크 ID: 본문}. 붙일 제목 줄을 못 찾으면 text를 그대로 돌려준다."""
    group, _, number = chunk_id.rpartition("_")
    first = next((line for line in text.splitlines() if line.strip()), "")
    if not number.isdigit() or not _is_data_row(first):
        return text
    header: list[str] = []
    top = first.strip()  # 지금까지 거슬러 올라간 가장 윗줄
    for previous in range(int(number) - 1, 0, -1):
        body = texts.get(f"{group}_{previous:0{len(number)}d}")
        if body is None:
            break
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        if not lines:
            break
        # 조각끼리 겹치므로 겹치는 줄부터 아래는 보지 않는다. 그 아래에는 다음 표의 제목이 있을 수 있다.
        if top in lines:
            lines = lines[:len(lines) - 1 - lines[::-1].index(top)]
        for line in reversed(lines):
            if _is_header_row(line) or (header and "|" in line and not _is_data_row(line)):
                header.insert(0, line)  # 두 줄 이상인 제목은 위로 이어서 모은다.
            elif header:
                if "|" not in line and "단위" in line:
                    header.insert(0, line)
                return "\n".join([MARK, *header, "", text])
            elif "|" not in line:
                return text  # 제목을 만나기 전에 표가 끝났다. 다른 표의 제목은 붙이지 않는다.
        top = body.strip().splitlines()[0].strip()
    return "\n".join([MARK, *header, "", text]) if header else text
