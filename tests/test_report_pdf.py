"""보고서 Markdown → PDF 변환 (실제 인쇄는 Chrome이 있을 때만)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fin_research import report_pdf
from fin_research.report_pdf import PdfExportError, find_chrome, markdown_to_html, markdown_to_pdf

REPORT = """# 주성엔지니어링 재무 분석 보고서 (2025년)

## 재무제표 원문

| 계정 | 2025년 | 출처 |
|---|---:|---|
| 영업활동현금흐름 | -30,678,160,138 | [S1] |

<script>alert(1)</script>
"""


class HtmlTest(unittest.TestCase):
    def test_headings_table_and_alignment(self):
        page = markdown_to_html(REPORT, title="제목")
        self.assertIn("<h1>주성엔지니어링 재무 분석 보고서 (2025년)</h1>", page)
        self.assertIn("<h2>재무제표 원문</h2>", page)
        self.assertIn('<td style="text-align:right">-30,678,160,138</td>', page)
        self.assertIn("<title>제목</title>", page)

    def test_korean_fonts_and_charset(self):
        page = markdown_to_html(REPORT)
        self.assertIn("<meta charset='utf-8'>", page)
        for font in ("Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR"):
            self.assertIn(font, page)

    def test_raw_html_in_report_is_escaped(self):
        self.assertNotIn("<script>", markdown_to_html(REPORT))


class FindChromeTest(unittest.TestCase):
    def test_env_path_wins(self):
        with tempfile.NamedTemporaryFile() as fake:
            self.assertEqual(find_chrome({"CHROME_PATH": fake.name}), fake.name)

    def test_missing_env_path_is_none(self):
        self.assertIsNone(find_chrome({"CHROME_PATH": "/no/such/chrome"}))

    def test_none_when_nothing_installed(self):
        with patch.object(report_pdf.Path, "is_file", return_value=False), \
                patch.object(report_pdf.shutil, "which", return_value=None):
            self.assertIsNone(find_chrome({}, platform="linux"))

    def test_missing_chrome_raises(self):
        with patch.object(report_pdf, "find_chrome", return_value=None), tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(PdfExportError):
                markdown_to_pdf(REPORT, Path(tmp) / "a.pdf")
            self.assertFalse((Path(tmp) / "a.pdf").exists())


@unittest.skipUnless(find_chrome(), "Chrome이 없어 실제 PDF 생성은 건너뜀")
class ChromePrintTest(unittest.TestCase):
    def test_writes_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = markdown_to_pdf(REPORT, Path(tmp) / "out" / "보고서.pdf")
            self.assertTrue(path.read_bytes().startswith(b"%PDF"))
            self.assertFalse(path.with_suffix(".pdf.part").exists())


if __name__ == "__main__":
    unittest.main()
