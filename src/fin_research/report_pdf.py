"""Markdown 보고서를 A4 PDF로 저장한다.

Markdown → HTML(한글 글꼴·표 스타일) → Chrome 헤드리스 인쇄.
보고서 본문은 계속 Markdown 문자열로 다루고(검증·품질 검사가 사용), 파일로 남길 때만 PDF로 바꾼다.
Chrome은 운영체제별 기본 위치에서 찾고, .env의 CHROME_PATH로 직접 지정할 수 있다.
"""

from __future__ import annotations

import html
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from markdown_it import MarkdownIt


class PdfExportError(RuntimeError):
    """Chrome이 없거나 인쇄에 실패해 PDF를 만들지 못했다."""


# 운영체제별 Chrome·Chromium·Edge 기본 위치 (앞에 있을수록 우선)
CHROME_CANDIDATES = {
    "darwin": [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ],
    "win32": [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ],
    "linux": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"],
}

# 한글이 깨지지 않도록 운영체제마다 있는 글꼴을 차례로 지정한다 (macOS → Windows → Linux)
CSS = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: 'Apple SD Gothic Neo', 'Malgun Gothic', 'Noto Sans KR', 'Noto Sans CJK KR', sans-serif;
       font-size: 10.5pt; line-height: 1.65; color: #222; }
h1 { font-size: 19pt; border-bottom: 2px solid #333; padding-bottom: 6px; margin: 0 0 14px; }
h2 { font-size: 14pt; margin: 22px 0 8px; padding-left: 8px; border-left: 4px solid #2f5d8a; page-break-after: avoid; }
h3 { font-size: 11.5pt; margin: 14px 0 6px; page-break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 6px 0 10px; font-size: 9.5pt; page-break-inside: avoid; }
th, td { border: 1px solid #c8c8c8; padding: 4px 7px; }
th { background: #eef2f6; }
td { font-variant-numeric: tabular-nums; }
ul { padding-left: 20px; }
li { margin: 2px 0; }
p { margin: 6px 0; text-align: justify; }
blockquote { margin: 6px 0; padding: 2px 10px; border-left: 3px solid #ccc; color: #555; }
code { font-size: 9.5pt; }
"""


def markdown_to_html(markdown: str, title: str = "재무 분석 보고서") -> str:
    """보고서 Markdown을 인쇄용 HTML 문서로. 표 정렬(|---:|)은 그대로 따른다."""
    body = MarkdownIt("commonmark", {"html": False}).enable("table").render(markdown)
    return (f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body>{body}</body></html>")


def find_chrome(env: dict | None = None, platform: str | None = None) -> str | None:
    """CHROME_PATH → 운영체제별 기본 위치 순서로 실행 파일을 찾는다. 없으면 None."""
    env = os.environ if env is None else env
    if env.get("CHROME_PATH"):
        return env["CHROME_PATH"] if Path(env["CHROME_PATH"]).is_file() else None
    key = platform or sys.platform
    key = "linux" if key.startswith("linux") else key
    for candidate in CHROME_CANDIDATES.get(key, []):
        if Path(candidate).is_file():
            return candidate
        found = shutil.which(candidate)
        if found:
            return found
    return None


def markdown_to_pdf(markdown: str, pdf_path: str | Path, title: str = "재무 분석 보고서",
                    chrome: str | None = None, timeout: int = 60) -> Path:
    """Markdown 보고서를 pdf_path에 저장하고 경로를 돌려준다. 실패하면 PdfExportError."""
    chrome = chrome or find_chrome()
    if not chrome:
        raise PdfExportError("Chrome을 찾지 못했습니다. Chrome을 설치하거나 .env에 CHROME_PATH를 지정하세요.")
    pdf_path = Path(pdf_path).resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "report.html"
        page.write_text(markdown_to_html(markdown, title), encoding="utf-8")
        partial = pdf_path.with_suffix(".pdf.part")  # 실패한 인쇄가 기존 PDF를 덮지 않게
        try:
            subprocess.run(
                [chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                 f"--user-data-dir={Path(tmp) / 'profile'}",  # 사용자의 Chrome 프로필과 분리
                 f"--print-to-pdf={partial}", page.as_uri()],
                check=True, capture_output=True, timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as e:
            partial.unlink(missing_ok=True)
            raise PdfExportError(f"Chrome으로 PDF를 만들지 못했습니다: {type(e).__name__}") from e
        if not partial.is_file() or not partial.read_bytes().startswith(b"%PDF"):
            partial.unlink(missing_ok=True)
            raise PdfExportError("Chrome이 PDF 파일을 만들지 않았습니다.")
        partial.replace(pdf_path)
    return pdf_path
