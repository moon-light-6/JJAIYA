"""요청별 조사 항목 선택('~만')과 보고서 '분석 범위' 섹션 (LLM 호출 없음)."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pydantic import ValidationError

from fin_research.research.nodes.brief import build_brief, load_template, select_template
from fin_research.research.nodes.clarify import ClarifyExtraction, validate_request
from fin_research.research.nodes.outline import build_outline
from fin_research.research.nodes.writer import SCOPE_TITLE, STATEMENTS_TITLE, scope_section, writer_node
from fin_research.research.state import ClarifyResult, EvidenceRef, Finding


def extraction(**overrides) -> ClarifyExtraction:
    values = dict(company_mentions=["주성엔지니어링"], explicit_years=[2025], recent_n_years=None,
                  focus=[], scopes=["consolidated"])
    return ClarifyExtraction(**{**values, **overrides})


class SelectTemplateTest(unittest.TestCase):
    def test_keeps_template_order(self):
        ids = [s["id"] for s in select_template(load_template(), ["cashflow", "stability"])]
        self.assertEqual(ids, ["stability", "cashflow"])

    def test_empty_selection_means_all(self):
        self.assertEqual(select_template(load_template(), []), load_template())

    def test_unknown_id_rejected_by_schema(self):
        with self.assertRaises(ValidationError):
            ClarifyResult(need_clarification=False, subtopic_ids=["growth"])


class ClarifySelectionTest(unittest.TestCase):
    def test_only_subtopics_passed_through_deduplicated(self):
        result = validate_request(extraction(only_subtopics=["stability", "cashflow", "stability"]))
        self.assertEqual(result.subtopic_ids, ["stability", "cashflow"])

    def test_focus_without_only_keeps_all(self):
        result = validate_request(extraction(focus=["재무 안정성"]))
        self.assertEqual(result.subtopic_ids, [])
        self.assertEqual(result.focus, ["재무 안정성"])

    def test_old_extraction_without_field_still_valid(self):
        self.assertEqual(extraction().only_subtopics, [])


class BriefSelectionTest(unittest.TestCase):
    def clarify(self, ids):
        return validate_request(extraction(only_subtopics=ids))

    def test_brief_contains_only_selected(self):
        brief = build_brief(None, self.clarify(["stability", "cashflow"]), load_template())
        self.assertEqual([s.id for s in brief.subtopics], ["stability", "cashflow"])
        self.assertIn("요청에 따라 재무 안정성, 현금흐름 항목만 조사합니다.", brief.notes)

    def test_brief_all_when_not_limited(self):
        brief = build_brief(None, self.clarify([]), load_template())
        self.assertEqual(len(brief.subtopics), len(load_template()))
        self.assertFalse(any("항목만 조사" in n for n in brief.notes))


class ScopeSectionTest(unittest.TestCase):
    def setUp(self):
        self.brief = build_brief(None, validate_request(extraction(focus=["재무 안정성"], only_subtopics=["stability"])),
                                 load_template())

    def test_lists_confirmed_conditions(self):
        text = scope_section(self.brief, "주성엔지니어링 2025년\n재무 안정성만 봐줘", [])
        self.assertIn("- 대상 기업: 주성엔지니어링 (DART 고유번호 00252135)", text)
        self.assertIn("- 사업연도: 2025년", text)
        self.assertIn("- 재무제표 기준: 연결", text)
        self.assertIn("- 사용자 요청: 주성엔지니어링 2025년 재무 안정성만 봐줘", text)  # 줄바꿈 제거
        self.assertIn("- 관심 영역: 재무 안정성", text)
        self.assertIn("- 조사 항목: 재무 안정성", text)
        self.assertIn("  - 요청에 따라 재무 안정성 항목만 조사합니다.", text)

    def test_report_number_falls_back_to_companies_yaml(self):
        text = scope_section(self.brief, None, [])
        self.assertIn("DART 2025년 사업보고서 (접수번호 20260318000323)", text)
        self.assertIn("DART 재무제표 계정", text)
        self.assertNotIn("사용자 요청", text)

    def test_report_number_prefers_sources_used(self):
        finding = Finding(subtopic_id="stability", status="draft", summary="x [S1]", evidence_ids=["S1"],
                          sources=[EvidenceRef(id="S1", rcept_no="99999999999999")])
        text = scope_section(self.brief, None, [finding])
        self.assertIn("접수번호 99999999999999", text)
        self.assertNotIn("20260318000323", text)


class WriterPlacementTest(unittest.TestCase):
    def test_scope_section_follows_title(self):
        brief = build_brief(None, validate_request(extraction(only_subtopics=["risk"])), load_template())
        state = {"request": "주성엔지니어링 리스크만", "brief": brief, "findings": []}
        state["outline"] = build_outline(state)
        report = asyncio.run(writer_node(state, {"configurable": {}})).update["report"]
        headings = [line for line in report.splitlines() if line.startswith("#")]
        self.assertEqual(headings[:4], ["# 주성엔지니어링 재무 분석 보고서 (2025년)", f"## {SCOPE_TITLE}",
                                        f"## {STATEMENTS_TITLE}", "## 요약"])
        self.assertIn("## 리스크", headings)
        self.assertNotIn("## 수익성", headings)


if __name__ == "__main__":
    unittest.main()
