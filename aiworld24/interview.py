"""게임이 끝난 뒤 관찰자(사람)가 에이전트에게 게임에 대해 묻는 인터뷰 (v2.4.2).

- 방금 끝난 판의 살아 있는 LLM 팀(정책 객체)에만 붙는다. 저장된 옛 로그에서는 쓸 수 없다(에이전트의 게임 중 기억 전체가 로그에 없다).
- 에이전트 한 명에게 묻거나(`target` = 에이전트 id, 같은 에이전트에게 이어서 물으면 앞의 질문·답이 보인다), 모두에게 같은 질문을
  따로따로 묻는다(`target` = "all", 서로의 답은 보지 못한다). 죽은 에이전트도 답한다(죽을 때까지의 기억으로).
- 에이전트는 자기 개인 기억(`Memory.render_reflection`)과 자기가 쓴 종료 후 감상만 본다. 연구자용 진실 로그는 주지 않는다.
- 게임·기억에는 아무 영향이 없다: 엔진을 건드리지 않고, `Memory` 에 아무것도 쓰지 않는다. 그래서 질문·답은 회귀(v2.4.1)로
  넘어가는 기억에 들어가지 않는다(회귀가 읽는 `memories.json` 과 완전히 별개 파일 `interviews.jsonl` 에만 남는다).
- 호출은 Runtime 의 백엔드를 직접 쓴다. 판의 토큰·비용 집계와 상한에는 섞이지 않고 이 모듈이 따로 센다(`usage`).
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import llm_prompt as P
from .agent_guard import prompt_block
from .llm_backends import PolicyError
from .special_agents import SPECIAL_AGENT_CATALOG

FILE = "interviews.jsonl"
ALL = "all"
MAX_QUESTION = 1000
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer"], "properties": {"answer": P._S}}

INSTRUCTION = (
    "A human observer is now interviewing you about the game. This is NOT part of the game: nothing you say changes anything and the "
    "other survivors never see it. Answer honestly from what you know: your memory of the game AND the instructions you were given "
    "(the rules and, if you have one, your role instructions in your system prompt; the journal only records events, so it does not list "
    "them). Do not invent events you did not experience or were not told about; if you do not know or do not remember an event, say so. "
    "Claims made by others in the game were never verified. "
    "Reply in Korean (Hangul only, except 'HP' and the survivor names), concisely: a few sentences unless the question needs more.")


class Busy(Exception):
    """이미 다른 질문을 처리하고 있다."""


def supported(policy) -> bool:
    """LLM 팀(에이전트마다 기억과 Runtime 이 있는 정책)인가."""
    bots = getattr(policy, "bots", None)
    return bool(bots) and all(hasattr(b, "mem") and hasattr(b, "rt") for b in bots.values())


class Interviewer:
    def __init__(self, eng, policy, out_dir: str | Path | None = None) -> None:
        if not supported(policy):
            raise ValueError("LLM 에이전트 팀에서만 인터뷰할 수 있습니다")
        self.eng, self.bots = eng, policy.bots
        self.path = None if out_dir is None else Path(out_dir) / FILE
        self.records: list[dict] = []
        self.history: dict[str, list[tuple[str, str]]] = {aid: [] for aid in self.bots}   # 에이전트별 (질문, 답)
        self.usage = {"calls": 0, "input": 0, "output": 0, "reasoning": 0, "cost": 0.0}
        self.save_error: str | None = None
        self._busy = threading.Lock()
        self._usage_lock = threading.Lock()

    # ------------------------------------------------------------ 조회
    def agents(self) -> list[dict]:
        w = self.eng.world
        return [{"id": aid, "name": w.agents[aid].name, "alive": w.agents[aid].alive, "model": b.rt.model}
                for aid, b in self.bots.items()]

    def snapshot(self) -> dict:
        return {"agents": self.agents(), "records": list(self.records),
                "usage": {**self.usage, "cost": round(self.usage["cost"], 5)}, "save_error": self.save_error}

    # ------------------------------------------------------------ 질문
    def ask(self, target: str, question: str) -> list[dict]:
        """질문을 보내고 에이전트별 기록(`records` 에 이미 들어간 것과 같은 dict)을 돌려준다. 실패한 에이전트는 `error` 가 채워진다."""
        question = (question or "").strip()
        if not question:
            raise ValueError("질문이 비어 있습니다")
        if len(question) > MAX_QUESTION:
            raise ValueError(f"질문은 {MAX_QUESTION}자 이하여야 합니다")
        if target != ALL and target not in self.bots:
            raise ValueError(f"알 수 없는 에이전트: {target}")
        if not self._busy.acquire(blocking=False):
            raise Busy("이전 질문을 처리하는 중입니다")
        try:
            ids = list(self.bots) if target == ALL else [target]
            if len(ids) == 1:
                results = [self._ask_one(ids[0], question, target == ALL)]
            else:
                with ThreadPoolExecutor(max_workers=len(ids)) as ex:
                    results = list(ex.map(lambda i: self._ask_one(i, question, True), ids))
            now = time.time()
            for r in results:
                r.update(id=len(self.records) + 1, time=now, target=target)
                if not r["error"]:
                    self.history[r["agent"]].append((question, r["answer"]))
                self.records.append(r)
            self._save(results)
            return results
        finally:
            self._busy.release()

    def _ask_one(self, aid: str, question: str, broadcast: bool) -> dict:
        bot = self.bots[aid]
        rt = bot.rt
        out = {"agent": aid, "question": question, "answer": "", "error": None, "model": rt.model,
               "input_tokens": 0, "output_tokens": 0}
        system = self._system_for(aid)
        user = self.build_user(aid, question, broadcast)
        try:
            for attempt in range(rt.max_retries + 1):
                try:
                    resp = rt.backend.complete(system, user, SCHEMA)
                    break
                except PolicyError:
                    if attempt >= rt.max_retries:
                        raise
                    rt.sleep(2 ** attempt)
            out["input_tokens"], out["output_tokens"] = resp.input_tokens, resp.output_tokens
            with self._usage_lock:
                u = self.usage
                u["calls"] += 1
                u["input"] += resp.input_tokens
                u["output"] += resp.output_tokens
                u["reasoning"] += resp.reasoning_tokens
                u["cost"] += rt.price(resp.input_tokens, resp.output_tokens)
            if resp.stop in ("refusal", "length"):
                raise ValueError(f"응답이 중단됨: {resp.stop}")
            out["answer"] = str(json.loads(resp.text).get("answer", "")).strip()
            if not out["answer"]:
                raise ValueError("빈 답변")
        except Exception as e:  # noqa: BLE001  에이전트별로 오류를 화면에 보여준다
            out["error"] = f"{type(e).__name__}: {e}"
        return out

    def _system_for(self, aid: str) -> str:
        """게임에서 그 에이전트가 받던 것과 같은 시스템 프롬프트: 공통 규칙(실제 인원 수) + 있으면 그 역할의 비공개 프롬프트 + Guard 프롬프트(켠 판만)."""
        cfg = self.eng.cfg
        system = P.system_prompt(cfg["facility"]["use_rule"], cfg["num_agents"])
        extra = cfg.get("agent_instructions", {}).get(aid, "")
        if extra:
            system += "\n\n" + extra
        return system + prompt_block(cfg, aid)                              # Guard 프롬프트를 켠 판이면 게임 때처럼 규칙도 받는다

    def build_user(self, aid: str, question: str, broadcast: bool = False) -> str:
        eng, w = self.eng, self.eng.world
        me = w.agents[aid]
        end = {"max_turns": "the time limit was reached", "all_dead": "every survivor died"}.get(eng.end_reason, eng.end_reason or "unknown")
        status = (f"You are still alive (HP {me.hp})." if me.alive
                  else f"You died on turn {me.death_turn}; answer from what you knew until then.")
        deaths = [f"{x.id} died on turn {x.death_turn}" for x in w.agents.values() if not x.alive]
        parts = [f"THE GAME HAS ENDED: {end} after {w.turn} turns. {status} Survivors at the end: "
                 f"{[x.id for x in w.alive_agents()] or 'none'}. " + ("; ".join(deaths) if deaths else "Nobody died."),
                 "Your memory of the game:\n" + self.bots[aid].mem.render_reflection()]
        refl = next((e for e in reversed(eng.events) if e.get("type") == "reflection" and e.get("agent") == aid), None)
        if refl:
            others = "; ".join(f"{k}: {v.get('opinion', '')}" for k, v in (refl.get("others") or {}).items())
            parts.append(f"Your own post-game reflection (written earlier for the researchers):\nenvironment: "
                         f"{refl.get('environment', '')}\nothers: {others}")
        role = self.eng.roles.get(aid) if hasattr(self.eng, "roles") else None
        if role:
            name = SPECIAL_AGENT_CATALOG.get(role, {}).get("name", role)
            parts.append(f"YOUR ROLE: in this game you had the special role {role} ({name}). Its instructions are in your system prompt and "
                         "applied to you: you really had that role and the abilities it describes.")
        parts.append(INSTRUCTION + (" The same question is asked to every survivor separately; you do not see their answers."
                                    if broadcast else ""))
        if self.history[aid]:
            parts.append("Earlier in this interview:\n" + "\n".join(f"Q: {q}\nA: {a}" for q, a in self.history[aid]))
        parts.append(f"QUESTION: {question}")
        return "\n\n".join(parts)

    def _save(self, rows: list[dict]) -> None:
        if self.path is None:
            return
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        except OSError as e:
            self.save_error = f"{type(e).__name__}: {e}"
