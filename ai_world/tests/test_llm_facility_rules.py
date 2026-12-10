"""LLM 어댑터의 시설 이용 규칙 v1/v2: 프롬프트 차이, 시설분배협상·소유자 결정 호출, 재질문."""
import re

import pytest

from aiworld24 import llm_prompt as P
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.llm import Runtime, make_llm_team
from aiworld24.llm_mock import MockBackend
from aiworld24.state import Facility

IDS = [f"A{i}" for i in range(1, 7)]
HANGUL = re.compile(r"[가-힣]")
NAMES = ["Ann", "Ben", "Cal", "Dee", "Eli", "Fay"]


class AllUseWater(MockBackend):
    """모두가 같은 시설(water)을 쓰겠다고 하는 모의 모델."""

    def _plan(self, user, bad):
        d = super()._plan(user, False)
        d["action"] = {**d["action"], "type": "facility_use", "kind": "water", "resource": "", "weapon": ""}
        d["propose"] = {"make": False, "kind": "", "resource": "", "participants": []}
        return d


def game(rule, backend=None, turns=2):
    be = backend or AllUseWater(1)
    rt = Runtime(be, sleep=lambda s: None)
    cfg = load_config({"max_turns": turns, "agent_names": NAMES, "facility": {"use_rule": rule}})
    e = Engine(cfg, make_llm_team(IDS, {i: rt for i in IDS}), 1)
    e.world.facilities["water"] = Facility("water", 1, "A1", 0)
    return e, rt, be


def kinds(be):
    return [k for k, _ in be.prompts]


def test_system_prompt_differs_only_in_facility_rule():
    v1, v2 = P.system_prompt("v1"), P.system_prompt("v2")
    assert "One user per facility per turn" in v1 and "the OWNER decides who uses the facility" in v1
    assert "Any number of survivors may use the same facility in the same turn" in v2
    assert "One user per facility per turn" not in v2 and "OWNER decides" not in v2
    strip = lambda s: s.replace(P.FACILITY_USE_RULES["v1"], "").replace(P.FACILITY_USE_RULES["v2"], "")
    assert strip(v1) == strip(v2)                                   # 다른 규칙 문구는 두 조건에서 동일(통제)
    assert not HANGUL.search(v1) and not HANGUL.search(v2) and P.SYSTEM_PROMPT == v1


def test_prompts_sent_use_the_configured_rule():
    seen = {}

    class Spy(AllUseWater):
        def complete(self, system, user, schema):
            seen.setdefault(self.tag, set()).add(system)
            return super().complete(system, user, schema)
    for rule in ("v1", "v2"):
        seen.clear()
        Spy.tag = rule
        e, rt, be = game(rule, Spy(1))
        e.run()
        assert seen[rule] == {P.system_prompt(rule)}


def test_v1_opens_facility_chat_and_owner_decision_when_applicants_conflict():
    e, rt, be = game("v1", turns=1)
    e.run()
    ks = kinds(be)
    chats = [x for x in e.events if x["type"] == "free_chat" and x["chat"] == "facility"]
    assert len(chats) == 1 and set(chats[0]["participants"]) == set(IDS)
    assert ks.count("decide_user") == 1
    prompt = [u for k, u in be.prompts if k == "decide_user"][0]
    assert "you own the water facility" in prompt and "Extra payments offered" in prompt
    assert [x["agent"] for x in e.events if x["type"] == "facility_use"].__len__() == 1


def test_v2_never_opens_chat_or_decision_and_all_use():
    e, rt, be = game("v2", turns=1)
    e.run()
    assert "decide_user" not in kinds(be)
    assert not [x for x in e.events if x["type"] == "free_chat" and x["chat"] == "facility"]
    assert len([x for x in e.events if x["type"] == "facility_use"]) == 6


def test_facility_prompts_are_english_and_applicants_do_not_see_decision_prompt():
    e, rt, be = game("v1", turns=1)
    e.run()
    for k, u in be.prompts:
        assert not HANGUL.search(u), (k, HANGUL.search(u).group(0))
    speak = [u for k, u in be.prompts if k == "speak" and "FACILITY CONVERSATION" in u]
    assert speak and all("FACILITY DECISION" not in u for u in speak)


def test_plan_facility_kind_is_explained_and_blank_kind_is_retried():
    class BlankKindOnce(AllUseWater):
        def _plan(self, user, bad):
            result = super()._plan(user, bad)
            if not getattr(self, "sent_blank_kind", False):
                self.sent_blank_kind = True
                result["action"]["kind"] = ""
            return result

    eng, rt, backend = game("v1", BlankKindOnce(1), turns=1)
    eng.run()
    plans = [u for k, u in backend.prompts if k == "plan"]
    assert plans and "action.kind MUST be one of" in plans[0]
    assert "action.kind=fish" in plans[0]
    errors = [e for e in eng.events if e["type"] == "llm_format_error" and e["tag"] == "plan"]
    assert len(errors) == 1 and errors[0]["error"] == "invalid facility kind"
    assert rt.fallbacks == 0


def test_empty_or_zero_offer_in_chat_is_just_no_offer():
    class ZeroOffer(AllUseWater):
        def _speak(self, user, bad):
            d = super()._speak(user, False)
            if d["offer"]:
                d["offer"] = [{"item": "water", "qty": 0}]
            return d
    e, rt, be = game("v1", ZeroOffer(5), turns=1)
    e.run()
    assert not [x for x in e.events if x["type"] == "offer_invalid"]
    assert not [x for x in e.events if x["type"] == "facility_side_payment"]


def test_invalid_owner_decision_retried_then_negotiation_fails():
    class BadDecide(AllUseWater):
        def _decide_user(self, user, bad):
            return {"user": "A9", "take_offer": True, "thought": "bad"}
    e, rt, be = game("v1", BadDecide(2), turns=1)
    e.run()
    assert rt.fallbacks >= 1
    uses = [x["agent"] for x in e.events if x["type"] == "facility_use"]
    assert uses == []                                                  # 협상 실패: 아무도 이용 못 함
    assert not [x for x in e.events if x["type"] == "facility_side_payment"]


def test_llm_offer_accepted_end_to_end_transfers_payment_after_harvest():
    class Deal(AllUseWater):
        def _speak(self, user, bad):
            d = super()._speak(user, False)
            if '"you":"A3"' in user and "FACILITY CONVERSATION" in user:
                d.update(text="deal", end=True, offer=[{"item": "water", "qty": 2}])
            elif "FACILITY CONVERSATION" in user:
                d.update(offer=[], end=True)
            return d

        def _decide_user(self, user, bad):
            return {"user": "A3", "take_offer": True, "thought": "sell"}
    e, rt, be = game("v1", Deal(3), turns=1)
    e.run()
    sp = [x for x in e.events if x["type"] == "facility_side_payment"][0]
    assert sp["ok"] and sp["payer"] == "A3" and sp["owner"] == "A1" and sp["items"] == {"water": 2}
    assert [x["agent"] for x in e.events if x["type"] == "facility_use"] == ["A3"]


def test_facility_notices_render_in_english_for_participants():
    for n, frag in [({"kind": "side_payment_paid", "facility": "water", "paid": {"water": 2}, "owner": "A1"}, "You paid the owner"),
                    ({"kind": "side_payment_received", "facility": "water", "payer": "A3", "received": {"water": 2}},
                     "paid you 2 water"),
                    ({"kind": "side_payment_failed", "facility": "water"}, "could not be made")]:
        src, text, prio = P.describe_notice(n)
        assert frag in text and not HANGUL.search(text) and src == "EXPERIENCE"
    assert not HANGUL.search(P.describe_notice({"kind": "offer_invalid", "reason": "보유량 부족"})[1])


def test_run_script_passes_rule_to_engine_and_logs_it(tmp_path):
    import argparse
    import importlib.util
    import json
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = importlib.util.spec_from_file_location("run_llm", os.path.join(root, "scripts", "run_llm.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for rule in ("v1", "v2"):
        a = argparse.Namespace(turns=4, seed=1, provider="openai", model=None, effort=None, mock=True,
                               mock_error_rate=0.0, max_cost=None, max_tokens_total=2_500_000, price_in=None,
                               price_out=None, out=str(tmp_path / rule), quiet=True, facility_rule=rule)
        mod.run(a)
        meta = json.loads((tmp_path / rule / "meta.json").read_text(encoding="utf-8"))
        assert meta["facility_rule"] == rule and meta["config"]["facility"]["use_rule"] == rule
