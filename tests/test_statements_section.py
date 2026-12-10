"""보고서 '재무제표 원문' 섹션: 조사 때 DB에서 읽은 계정값을 원 단위 그대로 표로 (LLM 호출 없음)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fin_research.research.nodes.writer import _won_text, statements_section
from fin_research.research.state import Finding, QuestionFinding, ResearchNumber
from fin_research.tools.financial_models import FinancialContext

CONTEXT = FinancialContext(company="주성엔지니어링", corp_code="00252135", year=2025,
                           scope="consolidated", rcept_no="20260318000323")


def number(metric, value, sj="", name="", unit="원", ids=("S1",)):
    return ResearchNumber(metric=metric, value=value, unit=unit, context=CONTEXT, source_ids=list(ids),
                          account_name=name, statement_type=sj)


def finding(subtopic, *numbers):
    return Finding(subtopic_id=subtopic, status="draft", summary="x",
                   question_results=[QuestionFinding(question="q", numbers=list(numbers))])


class StatementsSectionTest(unittest.TestCase):
    def test_won_text_keeps_exact_amount(self):
        self.assertEqual(_won_text("310692584812.0"), "310,692,584,812")
        self.assertEqual(_won_text("-30678160138"), "-30,678,160,138")
        self.assertEqual(_won_text("1234.5"), "1,234.5")  # 소수가 있으면 반올림하지 않는다

    def test_groups_by_statement_in_fixed_order(self):
        text = statements_section([
            finding("profitability", number("revenue", "310692584812", "CIS", "수익(매출액)", ids=("S2",))),
            finding("stability", number("total_liabilities", "297436347858", "BS", "부채총계", ids=("S1",))),
        ])
        self.assertIn("DART 재무제표 DB · 연결 · 2025년 사업보고서 (접수번호 20260318000323) · 단위: 원", text)
        self.assertLess(text.index("### 재무상태표"), text.index("### 포괄손익계산서"))
        self.assertIn("| 부채총계 | 297,436,347,858 | 부채총계 | [S1] |", text)
        self.assertIn("| 매출액 | 310,692,584,812 | 수익(매출액) | [S2] |", text)

    def test_ratios_excluded(self):
        text = statements_section([finding("stability", number("total_equity", "590456566398", "BS", "자본총계"),
                                           number("debt_ratio", "50.37", unit="%"))])
        self.assertNotIn("부채비율", text)
        self.assertNotIn("50.37", text)

    def test_duplicate_metric_shown_once_and_conflict_flagged(self):
        same = statements_section([finding("a", number("total_equity", "100", "BS")),
                                   finding("b", number("total_equity", "100.0", "BS"))])
        self.assertEqual(same.count("| 자본총계 |"), 1)
        self.assertNotIn("값이 서로 다른", same)
        diff = statements_section([finding("a", number("total_equity", "100", "BS")),
                                   finding("b", number("total_equity", "200", "BS"))])
        self.assertIn("값이 서로 다른 조사 결과가 있어 먼저 확인한 값을 표시했습니다: 자본총계", diff)

    def test_no_db_values(self):
        self.assertEqual(statements_section([finding("risk")]), "DART 재무제표 DB에서 확인한 계정값이 없습니다.")

    def test_unknown_statement_goes_to_other(self):
        self.assertIn("### 기타", statements_section([finding("a", number("revenue", "1"))]))


if __name__ == "__main__":
    unittest.main()
