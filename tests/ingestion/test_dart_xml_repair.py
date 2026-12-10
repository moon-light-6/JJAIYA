"""OpenDART XML 문법 오류 복구: 정상 문서는 그대로, 실패한 문서만 2차 복구."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from fin_research.ingestion.report_parser import escape_non_dart_tags
from fin_research.ingestion.xml_documents import parse_dart_xml


def text_of(root):
    return " ".join(" ".join(root.itertext()).split())


class EscapeNonDartTagsTest(unittest.TestCase):
    def test_bracketed_titles_become_text(self):
        fixed, count = escape_non_dart_tags("<P>- 제11회 <ACI 세미나></P><P><KCON>, <MAMA> 등</P>")
        self.assertEqual(count, 3)
        self.assertIn("&lt;ACI 세미나>", fixed)
        self.assertEqual(text_of(ElementTree.fromstring(f"<BODY>{fixed}</BODY>")), "- 제11회 <ACI 세미나> <KCON>, <MAMA> 등")

    def test_dart_tags_untouched(self):
        source = '<SECTION-1><TITLE>제목</TITLE><TABLE-GROUP><TE ENG="">값</TE></TABLE-GROUP><PGBRK/></SECTION-1>'
        self.assertEqual(escape_non_dart_tags(source), (source, 0))

    def test_prefix_of_dart_tag_is_not_whitelisted(self):
        self.assertEqual(escape_non_dart_tags("<P><Pricing></P>")[1], 1)  # P로 시작해도 P 태그가 아니다


class ParseDartXmlTest(unittest.TestCase):
    def test_valid_document_uses_no_fallback(self):
        root, stats = parse_dart_xml("<DOCUMENT><P>R&D 본문</P></DOCUMENT>")
        self.assertEqual(stats["escaped_non_dart_tags"], 0)
        self.assertEqual(stats["repaired_half_broken_attributes"], 0)
        self.assertEqual(stats["escaped_ampersands"], 1)

    def test_fallback_repairs_tags_and_half_broken_quotes(self):
        source = ('<DOCUMENT><P>데뷔 앨범 <The Chase>가 1위</P>'
                  '<TABLE><TR><TE ENG=""Snow Corporation" VALIGN="MIDDLE">스노우</TE>'
                  '<TE ENG="" VALIGN="MIDDLE">빈 값</TE></TR></TABLE></DOCUMENT>')
        root, stats = parse_dart_xml(source)
        self.assertEqual(stats["escaped_non_dart_tags"], 1)
        self.assertEqual(stats["repaired_half_broken_attributes"], 1)
        self.assertIn("데뷔 앨범 <The Chase>가 1위", text_of(root))
        cells = root.findall(".//TE")
        self.assertEqual(cells[0].get("ENG"), "Snow Corporation")
        self.assertEqual(cells[1].get("ENG"), "")  # 정상적인 빈 값은 그대로

    def test_both_sides_broken_quotes_still_repaired(self):
        root, stats = parse_dart_xml('<DOCUMENT><TH ENG="" KB Insurance Co., Ltd "">㈜KB</TH></DOCUMENT>')
        self.assertEqual(stats["repaired_broken_attributes"], 1)
        self.assertEqual(root.find("TH").get("ENG").strip(), "KB Insurance Co., Ltd")

    def test_unrecoverable_document_still_raises(self):
        with self.assertRaises(ElementTree.ParseError):
            parse_dart_xml("<DOCUMENT><P>닫히지 않음</DOCUMENT>")


if __name__ == "__main__":
    unittest.main()
