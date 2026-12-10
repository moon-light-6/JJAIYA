"""화면 안의 확인·알림·입력 창: 내장 브라우저는 기본 confirm 을 막아(늘 취소) '시작' 같은 비용 확인이 통과하지 못했다."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = (Path(__file__).resolve().parents[1] / "server24/static/app.js").read_text(encoding="utf-8")


def test_no_native_browser_dialogs_remain():
    code = re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", APP_JS, flags=re.S))        # 주석 제외
    assert not re.search(r"(?<![\w.])(alert|confirm|prompt)\(", code)


def test_start_and_regress_use_the_in_page_confirmation():
    assert "await uiConfirm(`${mi.label}" in APP_JS                               # 시작
    assert "await uiConfirm(`이 실행은 API 비용이 발생합니다." in APP_JS                # 회귀
    assert "await uiPrompt(`${info.generation}회차를 시작합니다." in APP_JS              # 회귀 시드 입력


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_in_page_dialogs_resolve_like_the_native_ones():
    fn = APP_JS[APP_JS.index("function uiDialog("):APP_JS.index("function fitCompRows(")]
    harness = r'''
const assert = require('node:assert/strict'), vm = require('node:vm');
function mk() { return { textContent: '', value: '', listeners: {}, addEventListener(n, f) { this.listeners[n] = f; }, focus() { doc.activeElement = this; }, select() {} }; }
let made;
const doc = { activeElement: null, listeners: {}, body: { appendChild() {} },
  addEventListener(n, f) { doc.listeners[n] = f; }, removeEventListener(n) { delete doc.listeners[n]; },
  createElement() {
    const msg = mk(), ok = mk(), no = mk(), field = mk();
    made = { msg, ok, no, field, html: "", removed: false, className: "",
      set innerHTML(h) { this.html = h; }, remove() { this.removed = true; },
      querySelector(sel) {
        if (sel === ".ui-dialog-msg") return msg;
        if (sel === ".ui-dialog-input") return this.html.includes("ui-dialog-input") ? field : null;
        if (sel === '[data-v="ok"]') return ok;
        if (sel === '[data-v="cancel"]') return this.html.includes('data-v="cancel"') ? no : null;
        return null;
      } };
    return made;
  } };
const ctx = { document: doc }; vm.createContext(ctx); vm.runInContext(CODE, ctx);
const run = src => vm.runInContext(src, ctx);
(async () => {
  let p = run('uiConfirm("시작할까요?\\n<b>x</b>")'); const d1 = made;
  assert.equal(d1.msg.textContent, "시작할까요?\n<b>x</b>"); assert.ok(!d1.html.includes("<b>"));   // 글자 그대로(HTML 로 해석하지 않음)
  d1.ok.listeners.click(); assert.equal(await p, true); assert.ok(d1.removed); assert.equal(Object.keys(doc.listeners).length, 0);
  p = run('uiConfirm("x")'); made.no.listeners.click(); assert.equal(await p, false);
  p = run('uiConfirm("x")'); doc.listeners.keydown({ key: "Escape", preventDefault() {} }); assert.equal(await p, false);
  p = run('uiConfirm("x")'); doc.activeElement = made.ok; doc.listeners.keydown({ key: "Enter", preventDefault() {} }); assert.equal(await p, true);
  p = run('uiAlert("알림")'); assert.ok(!made.html.includes('data-v="cancel"')); made.ok.listeners.click(); assert.equal(await p, true);   // 알림은 확인뿐
  p = run('uiPrompt("시드?", "2")'); assert.equal(made.field.value, "2"); made.field.value = "7"; made.ok.listeners.click(); assert.equal(await p, "7");
  p = run('uiPrompt("시드?", "2")'); made.no.listeners.click(); assert.equal(await p, null);
})().catch(e => { console.error(e); process.exit(1); });
'''
    result = subprocess.run(["node", "-e", harness.replace("CODE", json.dumps(fn))], capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
