"""P1-2: 표의 인접 조각 검색. 같은 표·같은 구간만 확장하고, 중복·순위·상한·출처를 지키는지 가짜 저장소로 검증한다."""
from unittest.mock import patch

import pytest
from langchain_core.documents import Document

from tests.p1_fixtures import CORP, RECEIPT, SCOPE, YEAR, chunks, documents, search_tool


def by_row(docs, row):
    return next(d for d in docs if f"\n{row} |" in d.page_content)


def chunk_key(page, number):
    return f"{CORP}_{YEAR}_{SCOPE}_xml_{page:04d}_{number:02d}"


def old_doc(page, number, text, title="29. 기타수익과 기타비용", **extra):
    """P1-1 이전 색인처럼 표 메타데이터가 없는 조각."""
    return Document(page_content=text, metadata={
        "chunk_id": chunk_key(page, number), "source_file": f"{RECEIPT}_00761.xml", "source_xpath": "/DOCUMENT/BODY/SECTION-2",
        "source_element_index": 2, "title": title, "section": "연결재무제표 주석", "source_format": "xml",
        "fiscal_year": YEAR, "statement_scope": SCOPE, "document_type": "xml_note", **extra})


CTX = "[검색 문맥 | 연결재무제표 주석 | 29. 기타수익과 기타비용]"
OLD_NOTE = [old_doc(9, 1, f"{CTX}\n29. 기타수익과 기타비용\n당기 및 전기 중 기타수익 및 기타비용의 내용은 다음과 같습니다."),
            old_doc(9, 2, f"{CTX}\n\n[표 시작]\n(단위: 천원)\n[표 끝]"),
            old_doc(9, 3, f"{CTX}\n\n[표 시작]\n[표 헤더] 구분 | 당기 | 전기\n잡이익 | 3,120,004 | 2,110,213\n[표 끝]"),
            old_doc(9, 4, f"{CTX}\n\n[표 시작]\n[표 헤더] 구분 | 당기 | 전기\n잡손실 | 1,004,220 | 870,400\n[표 끝]")]


def expand(tool, seeds, limit=5):
    return {doc.metadata["chunk_id"]: seed for doc, seed in tool._expand_neighbors(seeds, tool._filter(), limit)}


def test_title_table_hit_reaches_the_cash_flow_body(tmp_path):
    docs = documents(chunks())
    tool = search_tool(tmp_path, docs)
    title = next(d for d in docs if "주식회사 합성기업과 그 종속기업" in d.page_content)
    found = expand(tool, [title])
    body = by_row(docs, "당기순이익(손실)").metadata["chunk_id"]
    assert found[body] == title.metadata["chunk_id"]


def test_intro_hit_reaches_unit_and_body_in_an_old_index(tmp_path):
    tool = search_tool(tmp_path, OLD_NOTE)
    found = expand(tool, [OLD_NOTE[0]])
    assert set(found) == {chunk_key(9, 2), chunk_key(9, 3)}  # 예전 방식(±1)은 단위 조각만 가져왔다


def test_unit_hit_reaches_the_numeric_body(tmp_path):
    tool = search_tool(tmp_path, OLD_NOTE)
    assert chunk_key(9, 3) in expand(tool, [OLD_NOTE[1]])


def test_body_hit_already_has_title_unit_and_section(tmp_path):
    docs = documents(chunks())
    investing = by_row(docs, "유형자산의 취득")
    for text in ("(단위: 원)", "[표 헤더] 과목 | 제 19(당) 기 | 제 18(전) 기", "투자활동현금흐름"):
        assert text in investing.page_content
    note_body = by_row(docs, "유형자산처분이익")
    assert "(단위: 천원)" in note_body.page_content and "[표 설명]" in note_body.page_content


def test_body_expansion_stays_in_the_same_table_and_section(tmp_path):
    base = dict(title="현금흐름표", document_type="xml_financial_statement")
    docs = [old_doc(4, 1, "[표 시작]\n영업 | 1 | 2\n[표 끝]", table_index=2, table_sections="영업활동현금흐름 > 운전자본의 변동", **base),
            old_doc(4, 2, "[표 시작]\n투자 | 1 | 2\n[표 끝]", table_index=2, table_sections="투자활동현금흐름", **base),
            old_doc(4, 3, "[표 시작]\n투자합계 | 1 | 2\n재무 | 3 | 4\n[표 끝]", table_index=2,
                    table_sections="투자활동현금흐름 ; 재무활동현금흐름", **base),
            old_doc(4, 4, "[표 시작]\n다른표 | 1 | 2\n[표 끝]", table_index=3, table_sections="투자활동현금흐름", **base)]
    tool = search_tool(tmp_path, docs)
    assert set(expand(tool, [docs[1]])) == {chunk_key(4, 3)}  # 영업 구간 조각은 붙지 않는다
    assert set(expand(tool, [docs[2]])) == {chunk_key(4, 2)}  # 다른 표(3번)는 붙지 않는다


def test_other_year_and_company_chunks_are_not_mixed(tmp_path):
    docs = documents(chunks()) + documents(chunks(year=2024))
    tool = search_tool(tmp_path, docs)
    with patch.object(tool, "_lexical_hits", return_value=[]):
        results = tool.search("투자활동현금흐름 유형자산의 취득", 3)
    assert results and all(f"_{YEAR}_" in r["chunk_id"] for r in results)
    stranger = documents(chunks(corp="99999999"))
    tool = search_tool(tmp_path, stranger, hits=[stranger[3].metadata["chunk_id"]])
    with patch.object(tool, "_lexical_hits", return_value=[]), pytest.raises(ValueError, match="기업 또는 접수번호"):
        tool.search("투자활동현금흐름", 3)


def test_search_keeps_rank_and_source_and_marks_neighbors_without_duplicates(tmp_path):
    docs = documents(chunks())
    investing = by_row(docs, "유형자산의 취득").metadata["chunk_id"]
    neighbor = by_row(docs, "투자항목9").metadata["chunk_id"]
    tool = search_tool(tmp_path, docs, hits=[investing, neighbor])
    with patch.object(tool, "_lexical_hits", return_value=[]):
        results = tool.search("유형자산의 취득", 2)
    keys = [r["chunk_id"] for r in results]
    assert keys[:2] == [investing, neighbor] and len(keys) == len(set(keys))
    assert [r["rank"] for r in results] == list(range(1, len(results) + 1))
    assert not results[0]["neighbor_expansion"] and not results[1]["neighbor_expansion"]
    extra = results[2:]
    assert extra and all(r["neighbor_expansion"] and r["expanded_from"] in (investing, neighbor) for r in extra)
    assert all(r["source_file"] == f"{RECEIPT}_00761.xml" and r["source_xpath"] == "/DOCUMENT/BODY/SECTION-1" for r in results)


def test_no_hit_keeps_the_existing_empty_result(tmp_path):
    tool = search_tool(tmp_path, documents(chunks()), hits=[])
    with patch.object(tool, "_lexical_hits", return_value=[]):
        assert tool.search("관계없는 질문", 5) == []
    assert tool.last_search_info["neighbor_count"] == 0


@pytest.mark.parametrize("top_k", [1, 2, 3])
def test_neighbor_count_never_exceeds_top_k(tmp_path, top_k):
    docs = documents(chunks(chunk_size=300, chunk_overlap=40))
    tables = [d.metadata["chunk_id"] for d in docs if d.metadata.get("table_index") == 2]
    tool = search_tool(tmp_path, docs, hits=tables)
    with patch.object(tool, "_lexical_hits", return_value=[]):
        results = tool.search("현금흐름", top_k)
    assert sum(r["neighbor_expansion"] for r in results) <= top_k and len(results) <= 2 * top_k
    assert tool.last_search_info["neighbor_count"] <= top_k
