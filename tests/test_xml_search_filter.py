"""질문에 따라 검색할 XML 문서 종류를 고르는 규칙."""

import unittest

from fin_research.retrieval.xml_retrieval import NUMERIC_DOCUMENT_TYPES, route_document_types


class RouteDocumentTypesTest(unittest.TestCase):
    def test_amount_question_searches_statements_and_notes(self):
        for question in ("2025년 연결 기준 자산총계는 얼마인가?", "배당금 지급액의 금액을 알려줘"):
            self.assertEqual(route_document_types(question), NUMERIC_DOCUMENT_TYPES, question)

    def test_narrative_question_searches_everything(self):
        for question in ("감사의견은 무엇인가?", "감사보수는 얼마인가?",
                         "매출이 얼마나 늘었고 원인은 무엇인가?", "주요 소송 현황을 설명해줘"):
            self.assertIsNone(route_document_types(question), question)


if __name__ == "__main__":
    unittest.main()
