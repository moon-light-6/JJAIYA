"""P1-1: XML 표 조각의 구간명·단위·표 설명 보존과 원문 행 보존을 합성 공시로 검증한다."""
import re

from fin_research.ingestion.xml_layout import SECTION_MARK, split_layout_chunks, split_layout_text
from langchain_text_splitters import RecursiveCharacterTextSplitter
from tests.p1_fixtures import FINANCING, INVESTING, OPERATING, chunks, records


def cash_chunks(**options):
    return [c for c in chunks(**options) if c["title"] == "현금흐름표" and c.get("table_index") == 2]


def header_lines(text):
    """[표 시작]부터 첫 본문 행 전까지의 머리 줄."""
    lines = text.split("[표 시작]", 1)[1].splitlines()
    return [line for line in lines if line.startswith("[표 헤더]")]


def holding(row_name, items):
    return [c for c in items if f"\n{row_name} |" in c["text"]]


def test_operating_rows_keep_operating_section():
    items = cash_chunks()
    first = holding("조정항목1", items)[0]
    assert first["table_section"].startswith("영업활동현금흐름")
    assert "영업활동현금흐름" in first["table_sections"]


def test_investing_rows_keep_investing_section_without_operating_header():
    for chunk in holding("유형자산의 취득", cash_chunks()):
        assert "투자활동현금흐름" in chunk["table_sections"]
        assert not any("영업활동" in line for line in header_lines(chunk["text"]))
    only_investing = [c for c in cash_chunks() if c["table_section"] == "투자활동현금흐름"]
    assert only_investing and all(f"{SECTION_MARK}투자활동현금흐름" in c["text"] for c in only_investing)


def test_financing_rows_keep_financing_section():
    chunk = holding("단기차입금의 차입", cash_chunks())[-1]
    assert "재무활동현금흐름" in chunk["table_sections"]
    last = holding("재무활동으로 인한 순현금흐름액", cash_chunks())[-1]
    assert last["table_section"] == "재무활동현금흐름" and f"{SECTION_MARK}재무활동현금흐름" in last["text"]


def test_section_label_row_appears_once_and_never_as_repeated_header():
    items = cash_chunks()
    for label in ("영업활동현금흐름 :", "투자활동현금흐름 :", "재무활동현금흐름 :"):
        assert sum(f"\n{label}" in c["text"] for c in items) == 1
    assert all(header_lines(c["text"]) == ["[표 헤더] 과목 | 제 19(당) 기 | 제 18(전) 기"] for c in items)


def test_units_are_attached_to_their_own_table_bodies():
    items = chunks()
    cash = cash_chunks()
    assert len(cash) >= 3 and all(c["table_unit"] == "(단위: 원)" and "(단위: 원)" in c["text"] for c in cash)
    note = [c for c in items if c["title"].startswith("29.")]
    body = holding("유형자산처분이익", note)[0]
    assert body["table_unit"] == "(단위: 천원)" and "(단위: 천원)" in body["text"]
    # 단위만 있는 표는 따로 조각이 되지 않는다.
    assert not [c for c in note if re.fullmatch(r"\s*\[검색 문맥[^\]]*\]\s*\[표 시작\]\s*\(단위: 천원\)\s*\[표 끝\]\s*", c["text"])]


def test_table_caption_links_intro_sentence_to_body():
    body = holding("유형자산처분이익", chunks())[0]
    assert body["table_caption"] == "당기 및 전기 중 기타수익 및 기타비용의 내용은 다음과 같습니다."
    assert "[표 설명] 당기 및 전기 중 기타수익" in body["text"]
    assert body["table_section"] == "기타수익" and "기타비용" in body["table_sections"]


def test_split_body_chunks_keep_metadata():
    items = cash_chunks(chunk_size=400, chunk_overlap=60)
    assert len(items) >= 5
    keys = ("company", "fiscal_year", "statement_scope", "document_type", "source_file", "source_xpath",
            "section", "title", "parent_id", "table_index", "table_unit")
    assert len({tuple(c[k] for k in keys) for c in items}) == 1
    numbers = [int(c["chunk_id"].rsplit("_", 1)[1]) for c in items]
    assert numbers == sorted(numbers) and len(set(numbers)) == len(numbers)
    assert all(len(c["text"]) <= 400 for c in items)


def test_titles_and_units_of_different_tables_do_not_mix():
    note = [c for c in chunks() if c["title"].startswith("29.")]
    other = holding("외화환산손실", note)[0]
    assert other["table_unit"] == "(단위: 원)" and "table_caption" not in other and "(단위: 천원)" not in other["text"]
    first = holding("유형자산처분이익", note)[0]
    assert "(단위: 원)\n" not in first["text"]
    assert {c["table_index"] for c in note if "table_index" in c} == {2, 3}


def test_original_rows_are_preserved_verbatim():
    texts = "\n".join(c["text"] for c in chunks(chunk_size=400, chunk_overlap=60))
    for name, current, prior in OPERATING + INVESTING + FINANCING:
        row = f"{name} | {current} | {prior}" if current is not None else f"{name} |  | "
        assert row in texts, row


def test_unit_only_table_without_following_table_is_kept_in_place():
    splitter = RecursiveCharacterTextSplitter(chunk_size=600, chunk_overlap=0)
    text = "도입 문장입니다.\n[표 시작]\n(단위: 천원)\n[표 끝]\n이어지는 문단입니다."
    items = split_layout_chunks(text, "[검색 문맥 | 주석 | 시험]", 600, 0, splitter)
    assert [("(단위: 천원)" in i["text"], "이어지는" in i["text"]) for i in items] == [(False, False), (True, False), (False, True)]
    assert split_layout_text(text, "[검색 문맥 | 주석 | 시험]", 600, 0, splitter) == [i["text"] for i in items]


def test_tables_without_section_rows_are_unchanged():
    """구간 행이 없는 표는 머리 줄 구성이 예전과 같다(구간 표시 없음)."""
    splitter = RecursiveCharacterTextSplitter(chunk_size=600, chunk_overlap=0)
    text = "(단위: 백만원)\n[표 시작]\n[표 헤더] 구분 | 2025 | 2024\n자본총계 | 733,461 | 869,989\n[표 끝]"
    item = [i for i in split_layout_chunks(text, "[검색 문맥 | 분석 | 시험]", 600, 0, splitter) if "table_index" in i][0]
    assert item["text"] == "[검색 문맥 | 분석 | 시험]\n(단위: 백만원)\n[표 시작]\n[표 헤더] 구분 | 2025 | 2024\n자본총계 | 733,461 | 869,989\n[표 끝]"
    assert "table_section" not in item and item["table_unit"] == "(단위: 백만원)"


def test_v1_builder_keeps_table_metadata_too():
    from scripts.processing.build_xml_chunks import build_xml_chunks
    items = [c for c in build_xml_chunks(records(), 600, 100) if c.get("table_index") == 2 and c["title"] == "현금흐름표"]
    assert items and all(c["table_unit"] == "(단위: 원)" for c in items)
    assert any(c.get("table_section") == "투자활동현금흐름" for c in items)
