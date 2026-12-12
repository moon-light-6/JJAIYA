"""P1 테스트용 합성 공시 XML과 가짜 벡터 저장소.

구조는 실제 DART 연결현금흐름표(제목 표의 '(단위: 원)' 셀, 값 없는 '영업활동현금흐름 :' 구간 행)와
주석 29(도입 문장 → '(단위: 천원)'만 있는 표 → 본문 표)를 본떴다. 수치는 모두 합성값이다.
"""
from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from langchain_core.documents import Document

CORP, YEAR, SCOPE, RECEIPT = "00838005", 2025, "consolidated", "20260323001543"


def _rows(items):
    return "".join(f"<TR><TD>{name}</TD><TD>{a}</TD><TD>{b}</TD></TR>" if a is not None
                   else f"<TR><TD>{name}</TD><TD></TD><TD></TD></TR>" for name, a, b in items)


OPERATING = ([("영업활동현금흐름 :", None, None), ("당기순이익(손실)", "(102,420,702,080)", "83,921,126,833"),
              ("비현금항목의 조정 :", None, None)]
             + [(f"조정항목{n}", f"{n},111,111", f"{n},222,222") for n in range(1, 16)]
             + [("운전자본의 변동 :", None, None), ("매입채무 및 기타채무의 증가", "14,924,732,539", "11,007,694,701")]
             + [(f"운전자본{n}", f"{n},333,333", f"{n},444,444") for n in range(1, 8)]
             + [("영업활동으로 인한 순현금흐름", "(39,756,707,314)", "(113,460,812,374)")])
INVESTING = ([("투자활동현금흐름 :", None, None), ("유형자산의 취득", "(292,650,814,802)", "(177,062,278,472)"),
              ("유형자산의 처분", "4,961,043,070", "3,923,489,100")]
             + [(f"투자항목{n}", f"({n},555,555)", f"({n},666,666)") for n in range(1, 10)]
             + [("투자활동으로 인한 순현금흐름액", "(305,564,211,571)", "(211,777,015,417)")])
FINANCING = ([("재무활동현금흐름 :", None, None), ("단기차입금의 차입", "1,283,697,912,923", "840,718,684,193"),
              ("단기차입금의 상환", "(1,063,420,816,200)", "(751,237,952,314)")]
             + [(f"재무항목{n}", f"{n},777,777", f"{n},888,888") for n in range(1, 10)]
             + [("재무활동으로 인한 순현금흐름액", "333,834,778,084", "349,036,428,373")])

CASHFLOW_XML = f"""<SECTION-1><TITLE>연결현금흐름표</TITLE>
<TABLE><TR><TD>연결현금흐름표</TD></TR><TR><TD>제 19(당) 기 2025년 01월 01일부터 2025년 12월 31일까지</TD></TR>
<TR><TD>주식회사 합성기업과 그 종속기업</TD><TD>(단위: 원)</TD></TR></TABLE>
<TABLE><THEAD><TR><TH>과목</TH><TH>제 19(당) 기</TH><TH>제 18(전) 기</TH></TR></THEAD><TBODY>{_rows(OPERATING + INVESTING + FINANCING)}</TBODY></TABLE>
</SECTION-1>"""

NOTE29_XML = """<SECTION-2><TITLE>29. 기타수익과 기타비용</TITLE>
<P>당기 및 전기 중 기타수익 및 기타비용의 내용은 다음과 같습니다.</P>
<TABLE><TR><TD>(단위: 천원)</TD></TR></TABLE>
<TABLE><THEAD><TR><TH>구분</TH><TH>당기</TH><TH>전기</TH></TR></THEAD><TBODY>
<TR><TD>기타수익 :</TD><TD></TD><TD></TD></TR><TR><TD>유형자산처분이익</TD><TD>220,675</TD><TD>1,508,435</TD></TR>
<TR><TD>잡이익</TD><TD>3,120,004</TD><TD>2,110,213</TD></TR>
<TR><TD>기타비용 :</TD><TD></TD><TD></TD></TR><TR><TD>기부금</TD><TD>512,300</TD><TD>411,000</TD></TR>
<TR><TD>잡손실</TD><TD>1,004,220</TD><TD>870,400</TD></TR></TBODY></TABLE>
<P>(단위: 원)</P>
<TABLE><THEAD><TR><TH>구분</TH><TH>당기</TH><TH>전기</TH></TR></THEAD><TBODY><TR><TD>외화환산손실</TD><TD>50,515,753</TD><TD>38,841,096</TD></TR></TBODY></TABLE>
</SECTION-2>"""


def records(year=YEAR, corp=CORP, scope=SCOPE, receipt=RECEIPT):
    """build_xml_documents가 쓰는 element_text로 검색용 문서 레코드를 만든다."""
    from fin_research.ingestion.xml_documents import element_text
    out = []
    for n, (xml, kind, section, title) in enumerate([
            (CASHFLOW_XML, "xml_financial_statement", "연결재무제표", "현금흐름표"),
            (NOTE29_XML, "xml_note", "연결재무제표 주석", "29. 기타수익과 기타비용")], 1):
        out.append(dict(page_id=f"{corp}_{year}_{scope}_xml_{n:04d}", company="합성기업", fiscal_year=year,
                        statement_scope=scope, document_type=kind, source_format="xml",
                        source_file=f"{receipt}_00761.xml", source_xpath=f"/DOCUMENT/BODY/SECTION-{n}",
                        source_element_index=n, section=section, title=title, text=element_text(ET.fromstring(xml))))
    return out


def chunks(chunk_size=600, chunk_overlap=100, **options):
    from scripts.processing.build_xml_chunks_v2 import build_xml_chunks
    return build_xml_chunks(records(**options), chunk_size, chunk_overlap)


def documents(items):
    """build_xml_chroma와 같이 스칼라 메타데이터만 남긴 Document 목록."""
    return [Document(page_content=c["text"], metadata={k: v for k, v in c.items() if k != "text"
                                                         and isinstance(v, (str, int, float, bool))}) for c in items]


def _match(meta, where):
    for condition in where.get("$and", [where]):
        for key, value in condition.items():
            if isinstance(value, dict) and "$in" in value:
                if meta.get(key) not in value["$in"]:
                    return False
            elif meta.get(key) != value:
                return False
    return True


class FakeCollection:
    def __init__(self, docs):
        self.docs = docs

    def count(self):
        return len(self.docs)

    def get(self, where=None, include=None, limit=None):
        found = [d for d in self.docs if _match(d.metadata, where or {})]
        return {"documents": [d.page_content for d in found], "metadatas": [d.metadata for d in found]}


class FakeVectorStore:
    """임베딩 대신 질문 단어 일치 수로 순위를 매기는 결정적 저장소. hits를 주면 그 순서를 그대로 돌려준다."""

    def __init__(self, docs, hits=None):
        self._collection = FakeCollection(docs)
        self.hits = hits

    def similarity_search_with_score(self, question, k=4, filter=None):
        docs = [d for d in self._collection.docs if _match(d.metadata, filter or {})]
        if self.hits is not None:
            chosen = [d for key in self.hits for d in docs if d.metadata["chunk_id"] == key]
            return [(d, 0.1 * n) for n, d in enumerate(chosen, 1)][:k]
        words = [w for w in re.split(r"\s+", question) if len(w) >= 2]
        scored = sorted(((sum(w in d.page_content for w in words), d) for d in docs), key=lambda x: -x[0])
        return [(d, 1.0 / (1 + s)) for s, d in scored if s > 0][:k]


def search_tool(tmp_path, docs, hits=None):
    """색인 파일 없이 가짜 저장소로 XMLDocumentSearchTool을 연다."""
    from fin_research.retrieval.search_target import SearchTarget
    from fin_research.tools.doc_search_tool import XMLDocumentSearchTool
    (tmp_path / "chroma.sqlite3").touch()
    tool = XMLDocumentSearchTool(tmp_path, SearchTarget(CORP, YEAR, SCOPE, RECEIPT))
    tool._vectorstore = FakeVectorStore(docs, hits)
    return tool
