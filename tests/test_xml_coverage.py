"""범위별 추출 상태와 Chroma 반영 여부 확인."""

import tempfile
import unittest
import zipfile
from pathlib import Path

import chromadb

from fin_research.ingestion.xml_documents import build_xml_documents
from fin_research.retrieval.xml_retrieval import check_chroma_coverage
from tests.ingestion.test_xml_documents import audit_xml

KIND = "xml_note"


def coverage(files: dict[str, str]) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "source.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name, text in files.items():
                archive.writestr(name, text)
        _, metadata = build_xml_documents(path, "00000001", 2025, "consolidated", "기업")
    return metadata["coverage_status"]


def business(body: str) -> str:
    return f"<DOCUMENT><DOCUMENT-NAME>사업보고서</DOCUMENT-NAME><BODY>{body}</BODY></DOCUMENT>"


class CoverageStatusTest(unittest.TestCase):
    def setUp(self):
        self.selected = audit_xml("연결감사보고서", "연결")

    def test_not_checked_without_business_report(self):
        result = coverage({"selected.xml": self.selected})
        self.assertEqual(result["xml_financial_statement"]["status"], "complete")
        self.assertEqual(result[KIND]["status"], "complete")
        self.assertEqual(result["xml_audit_opinion"]["status"], "not_found")
        self.assertEqual(result["xml_management_analysis"]["status"], "not_checked")

    def test_not_found_in_business_report(self):
        result = coverage({"selected.xml": self.selected, "business.xml": business("")})
        self.assertEqual(result["xml_management_analysis"]["status"], "not_found")

    def test_failed_when_section_body_is_empty(self):
        section = "<SECTION-1><TITLE>IV. 이사의 경영진단 및 분석의견</TITLE></SECTION-1>"
        result = coverage({"selected.xml": self.selected, "business.xml": business(section)})
        self.assertEqual(result["xml_management_analysis"]["status"], "failed")

    def test_failed_when_xml_is_unreadable(self):
        result = coverage({"selected.xml": self.selected, "broken.xml": "<DOCUMENT>"})
        self.assertEqual(result["xml_management_analysis"]["status"], "failed")
        self.assertIn("broken.xml", result["xml_management_analysis"]["detail"])


class ChromaCoverageTest(unittest.TestCase):
    CHUNKS = [
        {"chunk_id": "a", "text": "첫째", "document_type": KIND},
        {"chunk_id": "b", "text": "둘째", "document_type": KIND},
    ]

    def check(self, folder):
        return check_chroma_coverage(self.CHUNKS, folder, "fin_test", [KIND])[KIND]

    def test_missing_store_is_not_created(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(self.check(folder)["status"], "missing")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_partial_indexed_outdated(self):
        # Windows에서는 Chroma가 파일을 잡고 있어 삭제 실패를 무시한다.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            collection = chromadb.PersistentClient(path=folder).create_collection(
                "fin_test", embedding_function=None
            )

            def save(chunk_id, text):
                collection.upsert(ids=[chunk_id], documents=[text], embeddings=[[1.0, 0.0]],
                                  metadatas=[{"document_type": KIND}])

            save("a", "첫째")
            self.assertEqual(self.check(folder)["status"], "partial")
            save("b", "둘째")
            self.assertEqual(self.check(folder)["status"], "indexed")
            save("b", "옛 내용")
            self.assertEqual(self.check(folder)["status"], "outdated")


if __name__ == "__main__":
    unittest.main()
