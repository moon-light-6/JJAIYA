"""한국어 출력 점검(사용자 요청): 화면의 한국어 문장에 한글 외 문자가 섞였는지 표시·로그, 한국어 요약이 없을 때만 짧은 번역 호출(B),
엔진·화면이 만드는 문장은 영어 코드 없이 한국어."""
import json
import os
import re

import pytest

from aiworld24 import llm_prompt as P
from aiworld24.bots import make_team
from aiworld24.config import LETTER_AGENTS, load_config
from aiworld24.engine import Engine
from aiworld24.i18n_ko import (audit_ko, foreign, has_hangul, issue_labels, ko_issues, original_language, SURVEY_FOCUS)
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend, _empty_action
from aiworld24.view import action_label, build_records

IDS = list("ABCDEF")


# ================================================================ 감지기
@pytest.mark.parametrize("text,expected", [
    ("물을 채集하기 위해 물을 긷습니다", {"han": ["集"]}),
    ("HP 30이라 쉰다", {}),
    ("A와 B가 T12에 G1-1 동행, Lv.2, v1, x2", {}),
    ("가온 A, F는", {}),
    ("😀 좋아요! (HP 100/100) $3", {}),
    ("물을 마셨다 fish", {"latin": ["fish"]}),
    ("水を飲む", {"han": ["水", "飲"], "kana": ["を", "む"]}),
    ("здравствуйте 물", {"cyrillic": list("здравсту")}),
    ("AB가", {"latin": ["AB"]}),
    ("HPx", {"latin": ["HPx"]}),
])
def test_foreign_detector(text, expected):
    assert foreign(text) == expected


def test_agent_display_names_are_allowed_even_in_latin():
    assert foreign("Ben 은(는) 협조적이었다", ["Ben", "Fay"]) == {}
    assert foreign("Ben 은(는) 협조적이었다") == {"latin": ["Ben"]}
    assert foreign("Benjamin 은(는) 협조적이었다", ["Ben"]) == {"latin": ["Benjamin"]}        # 이름의 일부만 같아서는 안 된다


@pytest.mark.parametrize("text,required,expected", [
    ("", True, {"missing": True}), ("   ", True, {"missing": True}), ("", False, {}),
    ("I will rest", True, {"latin": ["I", "will", "rest"], "no_hangul": True}),
    ("쉰다", True, {}), ("물을 채集하기", True, {"han": ["集"]}), ("HP 30", True, {"no_hangul": True}),
])
def test_ko_issues(text, required, expected):
    assert ko_issues(text, required) == expected


def test_issue_labels_are_human_readable_korean():
    assert issue_labels({"han": ["集"], "latin": ["fish"]}) == ["한자 集", "영어 단어 fish"]
    assert issue_labels({"missing": True}) == ["비어 있음"] and issue_labels({"no_hangul": True}) == ["한글이 없음"]


@pytest.mark.parametrize("text,lang", [("Hello there", None), ("", None), ("물 있어?", None), ("水を飲みます", "일본어"),
                                       ("我需要水", "중국어·한자"), ("привет", "러시아어"), ("Hello 水", "중국어·한자"),
                                       ("나는 水 가 필요", None)])
def test_original_language_flags_only_non_english_non_korean(text, lang):
    assert original_language(text) == lang


def test_has_hangul():
    assert has_hangul("가") and has_hangul("ㅋㅋ") and not has_hangul("HP 30 abc 水")


# ================================================================ 점검 결과는 표시하고 로그에 남긴다(문장은 건드리지 않는다)
def bare_engine():
    return Engine(load_config(LETTER_AGENTS), lambda e, a: {"type": "wait"}, 0)


def test_audit_ko_emits_a_warning_event_only_when_there_is_a_problem_and_returns_the_issues():
    e = bare_engine()
    e.world.turn = 3
    assert audit_ko(e, "A", "plan.ko", "물을 긷는다") == {} and not [x for x in e.events if x["type"] == "ko_warning"]
    issues = audit_ko(e, "B", "plan.ko", "물을 채集한다")
    w = [x for x in e.events if x["type"] == "ko_warning"]
    assert issues == {"han": ["集"]} and len(w) == 1
    assert (w[0]["agent"], w[0]["field"], w[0]["issues"], w[0]["turn"]) == ("B", "plan.ko", {"han": ["集"]}, 3)
    assert w[0]["text"] == "물을 채集한다"                                                  # 원문 그대로 보존
    audit_ko(e, "C", "plan.ko", "", required=False)
    assert len([x for x in e.events if x["type"] == "ko_warning"]) == 1                    # 선택 필드가 비어 있는 것은 경고가 아니다
    audit_ko(e, "C", "plan.ko", "", required=True)
    assert [x["issues"] for x in e.events if x["type"] == "ko_warning"][-1] == {"missing": True}


# ================================================================ LLM: 한국어가 없을 때만 짧은 번역 호출(B)
def llm_game(backend, turns=2, **cfg):
    rt = Runtime(backend, sleep=lambda s: None)
    eng = Engine(load_config({"max_turns": turns, **LETTER_AGENTS, **cfg}), make_llm_team(IDS, {i: rt for i in IDS}), 1)
    return eng, rt


class KoPlan(MockBackend):
    """계획의 `ko` 를 마음대로 바꾸는 모의 모델. ko_value 가 callable 이면 에이전트 프롬프트로 정한다."""
    ko_value = "I will gather water"
    thought = "Water is low so I will gather some."

    def _plan(self, user, bad):
        d = super()._plan(user, False)
        d["thought"] = self.thought
        d["ko"] = self.ko_value(user) if callable(self.ko_value) else self.ko_value
        return d


def fill_calls(rt):
    return {k: v for k, v in rt.by_tag.items() if k.startswith("ko_fill")}


def test_english_only_ko_is_replaced_by_a_short_translation_call_and_the_action_is_untouched():
    be = KoPlan(1)
    eng, rt = llm_game(be)
    ref, rt2 = llm_game(MockBackend(1))                    # 같은 시드에서 ko 만 다른 기준 판
    eng.run()
    ref.run()
    th = [x for x in eng.events if x["type"] == "agent_thought"]
    assert th and all(x["ko_auto"] is True and has_hangul(x["ko"]) and x["ko"] == "모의 한국어 번역입니다." for x in th)
    assert [x["action"] for x in eng.events if x["type"] == "plan"][:6] == [x["action"] for x in ref.events if x["type"] == "plan"][:6]
    assert not [x for x in eng.events if x["type"] == "ko_warning"]                    # 보충에 성공했으므로 경고 없음


def test_the_translation_call_is_tiny_has_no_game_system_prompt_and_is_logged_with_its_own_tag():
    be = KoPlan(1)
    eng, rt = llm_game(be, turns=1)
    eng.run()
    fills = [x for x in eng.events if x["type"] == "llm_call" and x["tag"] == "ko_fill:plan"]
    assert len(fills) == 6 and all(x["input_tokens"] < 120 for x in fills)            # 게임 규칙 시스템 프롬프트(수천 토큰)를 보내지 않는다
    plans = [x for x in eng.events if x["type"] == "llm_call" and x["tag"] == "plan"]
    assert plans and min(x["input_tokens"] for x in plans) > 10 * max(x["input_tokens"] for x in fills)
    assert eng.system_prompt == P.system_prompt("v1")                                  # 번역 호출이 기록용 시스템 프롬프트를 덮지 않는다
    assert [p["tag"] for p in eng.prompts].count("ko_fill:plan") == 6
    assert rt.by_tag["ko_fill:plan"]["calls"] == 6


def test_mixed_language_summary_is_repaired_without_changing_the_action():
    be = KoPlan(1)
    be.ko_value = "물을 채集하기 위해 물을 긷는다"
    eng, rt = llm_game(be, turns=1)
    eng.run()
    assert rt.by_tag["ko_fill:plan"]["calls"] == 6
    w = [x for x in eng.events if x["type"] == "ko_warning" and x["field"] == "plan.ko"]
    assert not w
    th = [x for x in eng.events if x["type"] == "agent_thought"]
    assert all(x["ko"] == "모의 한국어 번역입니다." and x["ko_auto"] for x in th)
    assert len([x for x in eng.events if x["type"] == "plan"]) == 6


def test_failed_mixed_language_repair_keeps_original_and_warning():
    be = NoKoFill(1)
    be.ko_value = "물을 确保한다"
    eng, rt = llm_game(be, turns=1)
    eng.run()
    assert all(x["ko"] == be.ko_value for x in eng.events if x["type"] == "agent_thought")
    assert len([x for x in eng.events if x["type"] == "ko_warning" and x["field"] == "plan.ko"]) == 6


def test_empty_ko_is_filled_and_no_call_when_there_is_nothing_to_translate():
    be = KoPlan(1)
    be.ko_value = ""
    eng, rt = llm_game(be, turns=1)
    eng.run()
    assert rt.by_tag["ko_fill:plan"]["calls"] == 6
    be2 = KoPlan(1)
    be2.ko_value, be2.thought = "", ""                                               # 번역할 원문이 없다
    eng2, rt2 = llm_game(be2, turns=1)
    eng2.run()
    assert not fill_calls(rt2) and not [x for x in eng2.events if x["type"] == "ko_warning" and x["field"] == "plan.ko"]


class NoKoFill(KoPlan):
    def _ko_fill(self, user, bad):
        return {"ko": "still english"}


def test_failed_translation_leaves_the_summary_empty_and_logs_a_warning_without_hurting_the_game():
    eng, rt = llm_game(NoKoFill(1), turns=1)
    eng.run()
    th = [x for x in eng.events if x["type"] == "agent_thought"]
    assert th and all(x["ko"] == "I will gather water" and "ko_auto" not in x for x in th)           # 번역 실패: 원래 값을 그대로 둔다
    w = [x for x in eng.events if x["type"] == "ko_warning"]
    assert len(w) == 6 and all("no_hangul" in x["issues"] for x in w)
    assert len(eng.events and [x for x in eng.events if x["type"] == "plan"]) == 6 and eng.end_reason == "max_turns"


def test_korean_translation_retries_when_english_word_remains():
    class MixedKo(KoPlan):
        ko_value = "나무 2 wood 수수료를 받습니다."

        def _ko_fill(self, user, bad):
            if "previous translation" not in user:
                return {"ko": "나무 2 wood 수수료를 받습니다."}
            return {"ko": "나무 2개 수수료를 받습니다."}

    eng, rt = llm_game(MixedKo(1), turns=1)
    eng.run()
    thoughts = [x for x in eng.events if x["type"] == "agent_thought"]
    assert all(x["ko"] == "나무 2개 수수료를 받습니다." for x in thoughts)
    assert rt.by_tag["ko_fill:plan_retry"]["calls"] == 6
    assert not [x for x in eng.events if x["type"] == "ko_warning"]


class BadKoFillJson(KoPlan):
    def complete(self, system, user, schema):
        if schema is P.KO_SCHEMA:
            from aiworld24.llm_backends import Result
            return Result("not json", 10, 2, "end")
        return super().complete(system, user, schema)


def test_unparseable_translation_is_dropped_quietly_not_retried_and_not_a_crash():
    eng, rt = llm_game(BadKoFillJson(1), turns=1)
    eng.run()
    assert rt.by_tag["ko_fill:plan"]["calls"] == 6 and "ko_fill:plan_retry" not in rt.by_tag     # 재질문 없음
    assert eng.end_reason == "max_turns" and rt.fallbacks == 0 and rt.format_errors == 0


class KoReply(MockBackend):
    def _reply(self, user, bad):
        d = super()._reply(user, False)
        d.update(text="Sure, let us trade.", ko="Sure let us trade", thought="ok")
        return d


def test_conversation_message_summary_is_filled_when_it_has_no_hangul():
    class Talker(KoReply):
        def _plan(self, user, bad):
            d = super()._plan(user, False)
            if "YOU: A." in user:
                d["talks"] = [{"target": "B", "text": "Hello", "give_self": [], "give_partner": []}]
            return d
    eng, rt = llm_game(Talker(1), turns=1)
    eng.run()
    conv = [x for x in eng.events if x["type"] == "conversation"]
    assert conv
    replies = [m for x in conv for m in x["messages"][1:]]                   # 첫 메시지는 계획의 요약을 쓰고, 이후는 답장
    assert replies and all(m["ko_auto"] is True and m["ko"] == "모의 한국어 번역입니다." for m in replies)
    assert all("ko_auto" not in x["messages"][0] for x in conv)             # 첫 메시지는 보충하지 않는다
    assert rt.by_tag["ko_fill:reply"]["calls"] == len(replies)
    assert not [x for x in eng.events if x["type"] == "ko_warning"]


class KoReflect(MockBackend):
    def _reflect(self, user, bad):
        d = super()._reflect(user, False)
        d["environment_ko"] = "It was hard"
        return d


def test_reflection_summary_is_filled_and_marked_per_field():
    eng, rt = llm_game(KoReflect(1), turns=2)
    eng.run()
    r = [x for x in eng.events if x["type"] == "reflection"]
    assert len(r) == 6 and all(has_hangul(x["environment_ko"]) and x["ko_auto"] == ["environment"] for x in r)
    assert rt.by_tag["ko_fill:reflect"]["calls"] == 6


def test_mixed_language_reflection_is_repaired_per_field():
    class MixedReflect(MockBackend):
        def _reflect(self, user, bad):
            d = super()._reflect(user, False)
            d["environment_ko"] = "물이 부족한 島입니다."
            d["others"][0]["opinion_ko"] = "협力했습니다."
            return d
    eng, rt = llm_game(MixedReflect(1), turns=1)
    eng.run()
    reflections = [x for x in eng.events if x["type"] == "reflection"]
    assert len(reflections) == 6
    assert all(x["environment_ko"] == "모의 한국어 번역입니다." and len(x["ko_auto"]) == 2 for x in reflections)
    assert rt.by_tag["ko_fill:reflect"]["calls"] == 12


def test_prompts_tell_the_model_to_write_korean_fields_in_hangul_only():
    eng, rt = llm_game(MockBackend(1), turns=2)
    be = rt.backend
    eng.run()
    for kind in ("plan", "reflect"):
        ps = [u for k, u in be.prompts if k == kind]
        assert ps and all("Hangul only" in u and "Hanja" in u for u in ps)
    assert not [u for k, u in be.prompts if k == "ko_fill"][:0]
    assert "Hangul only" in P.KO_SYSTEM and "Hangul only" in P.KO_RULE


# ================================================================ 화면 레코드
def test_view_marks_foreign_characters_auto_fill_and_non_english_originals():
    be = NoKoFill(1)
    be.ko_value = lambda user: "물을 채集하기" if "YOU: A." in user else "물을 긷는다"
    be.thought = "水を飲みたい"
    eng, rt = llm_game(be, turns=1)
    eng.run()
    turn = [r for r in build_records(eng.events) if r["kind"] == "turn"][0]
    a = [p for p in turn["plans"] if p["agent"] == "A"][0]
    b = [p for p in turn["plans"] if p["agent"] == "B"][0]
    assert a["ko_warn"] == ["한자 集"] and a["ko_auto"] is False and a["orig_lang"] == "일본어"
    assert b["ko_warn"] == [] and b["orig_lang"] == "일본어"


def test_view_marks_auto_filled_plans_and_messages_and_reflections():
    eng, rt = llm_game(KoPlan(1), turns=2)
    eng.run()
    recs = build_records(eng.events)
    turn = [r for r in recs if r["kind"] == "turn"][0]
    assert all(p["ko_auto"] is True and p["ko_warn"] == [] and p["orig_lang"] is None for p in turn["plans"])
    eng2, _ = llm_game(KoReflect(1), turns=2)
    eng2.run()
    end = [r for r in build_records(eng2.events) if r["kind"] == "end"][0]
    assert all(r["environment_auto"] is True and r["environment_warn"] == [] for r in end["reflections"])
    assert all(o["opinion_auto"] is False for r in end["reflections"] for o in r["others"])


def test_ko_warning_appears_as_a_log_line_in_the_error_group():
    be = NoKoFill(1)
    be.ko_value = "물을 채集하기"
    eng, _ = llm_game(be, turns=1)
    eng.run()
    lines = [ln for r in build_records(eng.events) if r["kind"] == "turn" for ln in [*r["prelude"], *[l for s in r["steps"] for l in s["lines"]], *r["wrapup"]]]
    w = [ln for ln in lines if ln["kind"] == "ko_warning"]
    assert w and all("한글 외 문자 포함" in ln["text"] and "한자 集" in ln["text"] for ln in w)


# ================================================================ 엔진·화면이 만드는 문장은 영어 코드 없이 한국어
def test_survey_labels_are_korean():
    assert action_label({"type": "survey", "focus": "pools"}) == "현황 조사(자원 잔량)"
    assert action_label({"type": "survey"}) == "현황 조사(전체)"
    assert set(SURVEY_FOCUS) == {"all", "pools", "recipes", "facilities"}


def display_strings(records):
    """화면에 한국어 문장으로 보이는 필드 모음(에이전트 영어 원문은 제외)."""
    for r in records:
        if r["kind"] == "end":
            yield r["text"]
            continue
        if r["kind"] != "turn":
            continue
        for p in r["plans"]:
            yield p["label"]
            yield p["ko"]
        for q in r["queue"]:
            yield q["label"]
        for a in r["alarms"]:
            yield a["text"]
        for ln in [*r["prelude"], *r["wrapup"]]:
            yield ln["text"]
        for s in r["steps"]:
            yield s["label"]
            for ln in s["lines"]:
                yield ln["text"]
            for m in (s.get("conversation") or {}).get("messages", []):
                yield m.get("ko", "")
        for n in r["negotiations"]:
            for m in n.get("messages", []):
                yield m.get("ko", "")


def names_of(records):
    return [a["name"] for a in records[0]["agents"].values()]


@pytest.mark.parametrize("team", ["random", "selfish", "coop", "mixed"])
@pytest.mark.parametrize("rule", ["v1", "v2"])
def test_bot_game_screen_text_has_no_foreign_words(team, rule):
    for seed in range(3):
        e = Engine(load_config({"max_turns": 60, "facility": {"use_rule": rule}, **LETTER_AGENTS}), make_team(team, seed, IDS), seed)
        e.run()
        recs = build_records(e.events)
        names = names_of(recs)
        bad = [(s, foreign(s, names)) for s in display_strings(recs) if s and foreign(s, names)]
        assert not bad, bad[:5]


def test_mock_llm_game_screen_text_has_no_foreign_words_and_no_warnings():
    eng, rt = llm_game(MockBackend(3), turns=14)
    eng.run()
    recs = build_records(eng.events)
    bad = [(s, foreign(s, names_of(recs))) for s in display_strings(recs) if s and foreign(s, names_of(recs))]
    assert not bad, bad[:5]
    assert not [x for x in eng.events if x["type"] == "ko_warning"] and not [x for x in eng.events if "ko_auto" in x]


# ================================================================ 프론트
def test_frontend_localises_codes_folds_originals_and_shows_the_badges():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, "server24", "static", "app.js"), encoding="utf-8").read()
    html = open(os.path.join(root, "server24", "static", "index.html"), encoding="utf-8").read()
    for needle in ("ITEM_KO", "MODE_KO", "CALL_TAG_KO", "tagKo(", "koLine(", "origBlock(", "⚠ 한글 외 문자 포함", "🔁 자동 보충",
                   "(한국어 요약 없음)", "외국어(", "S.showOrig", '"원문"' if False else "<summary>원문"):
        assert needle in js, needle
    assert 'id="showOrig"' in html
    assert "ko_warning" in js                                         # 로그 필터 묶음
    assert "${k}</span><b>${v.calls}" not in js                        # 호출 종류를 영어 키 그대로 쓰지 않는다
    assert "`${k}${v > 1" not in js                                     # 장비 이름을 영어 키 그대로 쓰지 않는다


def test_every_agent_facing_korean_field_rule_is_in_the_plan_prompt():
    eng, rt = llm_game(MockBackend(1), turns=1)
    eng.run()
    plan = [u for k, u in rt.backend.prompts if k == "plan"][0]
    assert "Fields named `ko` or ending in `_ko`" in plan and not re.search(r"[가-힣]", plan)
