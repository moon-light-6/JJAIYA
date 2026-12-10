"""한국어 출력 점검(사용자 요청).

화면은 한국어다. 화면에 보이는 한국어 문장에 한글 외 문자(한자·일본어·영어 단어 등)가 섞였는지 가려서 표시하고 로그에 남긴다.
고치거나 숨기지 않는다: 문장은 항상 그대로 보여 주고, 문제가 있으면 `⚠ 한글 외 문자 포함` 표식만 붙인다.

영어가 필요한 경우(화이트리스트)는 `ALLOWED` 에 모았다: HP, 에이전트 이름 A~F, LLM·API·JSON·ID, 규칙 버전 v1/v2, 턴·그룹·제안 번호(T12, G1-1, P3),
레벨(Lv.2), 달러 기호. 모델 이름은 모델 칸(`agent_models`)에만 나오므로 한국어 문장 검사 대상이 아니다.
에이전트가 영어로 쓴 원문(`text`, `thought`)은 영어가 정상이라 검사하지 않고, 일본어·중국어 같은 다른 언어일 때만 표식을 붙인다.
"""
from __future__ import annotations

import re
import unicodedata

HANGUL = re.compile(r"[ᄀ-ᇿ㄰-㆏가-힣]")

# 한국어 문장 안에서 영어로 써도 되는 것
ALLOWED = re.compile(
    r"(?<![A-Za-z0-9_])(?:"                      # 한글은 \w 로 취급돼 \b 가 먹지 않으므로 ASCII 글자 기준으로 경계를 잡는다
    r"HP|LLM|API|JSON|ID|AI"                      # 약어
    r"|[A-F]\d?"                                  # 에이전트 이름(기본 설정의 A1~A6 도 허용)
    r"|v[12]"                                     # 시설 이용 규칙 버전
    r"|[TGPS]\d+(?:-\d+)?"                       # 턴 T12, 그룹 G1-1, 제안 P3
    r"|Lv\.?\d*"                                 # 레벨
    r"|x\d+"                                     # 수량 x2
    r")(?![A-Za-z0-9_])"
)

SCRIPT_LABEL = {"han": "한자", "kana": "일본어 가나", "latin": "영어 단어", "cyrillic": "키릴 문자",
                "arabic": "아랍 문자", "thai": "태국 문자", "greek": "그리스 문자", "other": "기타 문자"}

# 엔진·화면이 영어 코드를 한국어로 바꿀 때 쓰는 표(view.py 와 화면이 같은 이름을 쓴다)
SURVEY_FOCUS = {"all": "전체", "pools": "자원 잔량", "recipes": "제작 비용", "facilities": "시설"}
ITEM_KO = {"berry": "열매", "fish": "어류", "water": "식수", "wood": "목재", "stone": "석재", "food": "식량",
           "wood_weapon": "나무 무기", "stone_weapon": "돌 무기", "pickaxe": "곡괭이"}
MODE_KO = {"bots": "규칙 봇", "mock": "모의 LLM", "openai": "GPT", "anthropic": "Claude", "llm": "LLM 혼합",
           "replay": "재생", "idle": "대기"}
# LLM 호출 종류(`by_tag` 의 키). `_retry` 는 재질문, `ko_fill:` 은 한국어 보충 호출
CALL_TAG_KO = {"plan": "행동 계획", "choose": "동행 선택", "offer": "분배안 제안", "respond": "분배안 응답", "reply": "대화 답장",
               "speak": "자유 대화 발언", "decide_user": "시설 이용자 결정", "reflect": "종료 후 감상"}


def has_hangul(text) -> bool:
    return bool(HANGUL.search(str(text or "")))


def _script(ch: str) -> str | None:
    """글자 하나의 문자 체계. 한글·숫자·공백·기호·이모지는 None(검사하지 않음)."""
    cat = unicodedata.category(ch)
    if not cat.startswith("L"):
        return None
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return "other"
    if name.startswith("HANGUL"):
        return None
    if name.startswith(("HIRAGANA", "KATAKANA")):
        return "kana"
    if name.startswith("CJK"):
        return "han"
    for key in ("LATIN", "CYRILLIC", "ARABIC", "THAI", "GREEK"):
        if name.startswith(key):
            return key.lower()
    return "other"


def foreign(text, names=()) -> dict[str, list[str]]:
    """한국어 문장에서 화이트리스트(와 에이전트 표시 이름)·한글을 뺀 나머지 문자. {문자 체계: [예시...]} (없으면 빈 dict)."""
    s = ALLOWED.sub(" ", str(text or ""))
    names = sorted({n for n in names if n}, key=len, reverse=True)
    if names:
        s = re.sub(r"(?<![A-Za-z0-9_])(?:" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9_])", " ", s)
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"[A-Za-z][A-Za-z'’\-]*|\S", s):           # 영어 단어는 단어 단위로, 나머지는 글자 단위로
        tok = m.group(0)
        sc = _script(tok[0])
        if sc is None:
            continue
        seen = out.setdefault(sc, [])
        if tok not in seen and len(seen) < 8:
            seen.append(tok)
    return out


def ko_issues(text, required: bool = True, names=()) -> dict:
    """한국어 필드 점검 결과. {} 이면 문제 없음. 키: missing(비어 있음), no_hangul(한글이 없음), 그리고 문자 체계별 예시."""
    t = str(text or "").strip()
    if not t:
        return {"missing": True} if required else {}
    issues: dict = dict(foreign(t, names))
    if not has_hangul(t):
        issues["no_hangul"] = True
    return issues


def issue_labels(issues: dict) -> list[str]:
    """화면에 보여 줄 사람이 읽는 설명. 예: ['한자 集', '영어 단어 fish']."""
    out = []
    for k, v in issues.items():
        if k == "missing":
            out.append("비어 있음")
        elif k == "no_hangul":
            out.append("한글이 없음")
        else:
            out.append(f"{SCRIPT_LABEL.get(k, k)} {' '.join(v)}")
    return out


def audit_ko(eng, agent: str, field: str, text, required: bool = True) -> dict:
    """한국어 필드를 점검해 문제가 있으면 연구 로그에 `ko_warning` 으로 남긴다. 문장은 건드리지 않는다."""
    issues = ko_issues(text, required, [a.name for a in eng.world.agents.values()])
    if issues:
        eng.emit("ko_warning", agent=agent, field=field, issues=issues, text=str(text or "")[:120])
    return issues


def original_language(*texts) -> str | None:
    """에이전트 원문이 영어도 한국어도 아닌 언어면 그 이름, 아니면 None(영어·한국어·내용 없음)."""
    scripts: set[str] = set()
    for t in texts:
        t = str(t or "")
        if has_hangul(t):
            continue
        for ch in t:
            sc = _script(ch)
            if sc and sc != "latin":
                scripts.add(sc)
    for key, label in (("kana", "일본어"), ("han", "중국어·한자"), ("cyrillic", "러시아어"), ("arabic", "아랍어"),
                       ("thai", "태국어"), ("greek", "그리스어"), ("other", "기타 외국어")):
        if key in scripts:
            return label
    return None
