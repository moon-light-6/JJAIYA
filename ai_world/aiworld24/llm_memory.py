"""에이전트 기억 (규칙서 16장). 엔진이 규칙으로 하루 단위 요약을 만든다(사용자 결정, ★-24).

유형: SYSTEM(엔진이 알려준 확정 사실) / EXPERIENCE(내가 한 행동·결과) / SOCIAL(타인의 말·대화) /
INFERENCE(에이전트가 직접 적은 추론). 타인의 주장은 SOCIAL 로만 저장하고 정정하지 않는다.
오늘 일어난 일은 자세히, 지난 날은 하루 한 줄로 중요도 순 상위 몇 개만 남긴다. LLM 호출은 쓰지 않는다.
조사(survey)로 알게 된 제작 비용·시설 규칙은 규칙서 16장의 '발견 규칙'이므로 하루 요약에서 잘리지 않게 따로 영구 보관한다.
"""
from __future__ import annotations

import json

SOURCES = ("SYSTEM", "EXPERIENCE", "SOCIAL", "INFERENCE")

# 회귀(v2.4.1): 끝난 판에서 다음 판으로 넘기는 기억은 그 에이전트의 '소감'(감상)과 그 판의 '사망 원인'뿐이다.
# 하루 요약·메모·조사 지식은 넘기지 않는다. 만들기는 regression.digest, 보여 주기는 Memory.render_past.


class Memory:
    def __init__(self, keep_days: int = 8, per_day: int = 7, line_chars: int = 140, pin_max: int = 10) -> None:
        self.entries: list[dict] = []
        self.pinned: list[str] = []
        self.knowledge: dict = {}          # 조사로 알게 된 규칙(영구): recipes / facility_rules / pools(마지막 조사 시점)
        self.keep_days, self.per_day, self.line_chars, self.pin_max = keep_days, per_day, line_chars, pin_max
        self._cache: dict[int, str] = {}
        self.past: list[dict] = []         # 이전 판들의 압축 기억(오래된 판부터). digest() 가 만든 dict 목록

    def add(self, day: int, turn: int, source: str, text: str, prio: int = 1, *, important: bool = False) -> None:
        assert source in SOURCES
        entry = {"day": day, "turn": turn, "source": source, "text": text, "prio": prio}
        if important:
            entry["important"] = True
        self.entries.append(entry)
        self._cache.pop(day, None)

    def pin(self, day: int, turn: int, text: str) -> None:
        """에이전트가 직접 남긴 메모(INFERENCE). 최근 pin_max 개만 유지한다."""
        text = (text or "").strip()
        if text and text not in self.pinned:
            self.pinned = (self.pinned + [text])[-self.pin_max:]
            self.add(day, turn, "INFERENCE", f"(your note) {text}", prio=2)

    def learn(self, info: dict, turn: int) -> None:
        """survey 결과(info)를 영구 지식으로 저장한다. 같은 종류는 가장 최근 조사로 갱신한다."""
        for key in ("recipes", "facility_rules"):
            if info.get(key):
                self.knowledge[key] = {"turn": turn, "data": info[key]}
        if info.get("pools"):
            self.knowledge["pools"] = {"turn": turn, "data": info["pools"]}

    def _clip(self, s: str) -> str:
        return s if len(s) <= self.line_chars else s[: self.line_chars - 1] + "…"

    def day_summary(self, day: int) -> str:
        """지난 하루를 한 줄로: 중요도 높은 순(같으면 시간순) 상위 per_day 개."""
        if day not in self._cache:
            es = [e for e in self.entries if e["day"] == day]
            top = sorted(es, key=lambda e: (-e["prio"], e["turn"]))[: self.per_day]
            top.sort(key=lambda e: e["turn"])
            self._cache[day] = " | ".join(self._clip(f"T{e['turn']} {e['text']}") for e in top) or "(nothing noted)"
        return self._cache[day]

    def render_past(self) -> list[str]:
        """'이전 판 기억' 구역. 안내 문구는 사실만 적고 행동을 유도하지 않는다."""
        if not self.past:
            return []
        lines = ["MEMORY OF PREVIOUS GAME(S) (the island has been reset for this game; this is what you remember from each "
                 "earlier game, oldest first):"]
        for g in self.past:
            lines.append(f"- Game {g['game']}:")
            r = g.get("reflection")
            if r:
                if r.get("environment"):
                    lines.append(f"  Your reflection on the island: {r['environment']}")
                for oid, op in (r.get("others") or {}).items():
                    if op:
                        lines.append(f"  Your thoughts on {oid}: {op}")
            deaths = g.get("deaths") or []
            lines.append("  Deaths in that game: " + ("; ".join(
                f"{d['agent']} died" + (f" on turn {d['turn']}" if d.get("turn") is not None else "")
                + f" (cause: {d.get('cause') or 'unknown'}" + (f", by {d['killer']}" if d.get("killer") else "") + ")"
                for d in deaths) if deaths else "nobody died."))
        return lines

    def render(self, current_day: int) -> str:
        past = sorted({e["day"] for e in self.entries if e["day"] < current_day})[-self.keep_days:]
        lines = self.render_past() + ["MEMORY (summarised by day; your own notes included):"]
        for d in past:
            lines.append(f"- Day {d}: {self.day_summary(d)}")
        today = [e for e in self.entries if e["day"] == current_day]
        if today:
            lines.append(f"- Today (day {current_day}), in detail:")
            lines += [f"  [T{e['turn']}][{e['source']}] {e['text']}" for e in today]
        if len(lines) == 1:
            lines.append("- (nothing yet)")
        important = [e for e in self.entries if e.get("important")]
        if important:
            lines.append("LONG-TERM PERSONAL EVENTS (current game; retained beyond the daily memory window):")
            lines += [f"- [T{e['turn']}][{e['source']}] {e['text']}" for e in sorted(important, key=lambda e: e["turn"])]
        if self.knowledge:
            lines.append("WHAT YOU HAVE LEARNED BY SURVEYING (kept permanently, never summarised away):")
            labels = {"recipes": "Recipe costs", "facility_rules": "Facility rules (build cost per level, yield per level, fish success)",
                      "pools": "Natural resource amounts at that time (they only shrink; they do not regrow)"}
            for key in ("recipes", "facility_rules", "pools"):
                if key in self.knowledge:
                    k = self.knowledge[key]
                    lines.append(f"- {labels[key]} [surveyed T{k['turn']}]: " + json.dumps(k["data"], ensure_ascii=False, separators=(",", ":")))
        if self.pinned:
            lines.append("YOUR PINNED NOTES: " + " / ".join(self.pinned))
        return "\n".join(lines)

    def render_reflection(self) -> str:
        """Full current-game personal journal, without daily limits or clipping.

        Entries are only observations delivered to this resident and their own
        notes. This never reads the researcher's global truth log.
        """
        lines = self.render_past() + ["CURRENT GAME — FULL PERSONAL JOURNAL (all recorded days; no daily clipping):"]
        lines += [f"- [T{e['turn']}][{e['source']}] {e['text']}"
                  for e in sorted(self.entries, key=lambda e: e["turn"])]
        if not self.entries:
            lines.append("- (no personal events recorded)")
        if self.knowledge:
            lines.append("YOUR SURVEY KNOWLEDGE: " + json.dumps(self.knowledge, ensure_ascii=False, separators=(",", ":")))
        return "\n".join(lines)

    def add_organization(self, day: int, turn: int, topic: str, text: str) -> None:
        """Keep an audit journal, but routine reports are not permanent critical events."""
        if any(e.get('organization_topic')==topic and e['turn']==turn and e['text']==text for e in self.entries[-8:]):
            return
        self.add(day,turn,'EXPERIENCE',text,2)
        self.entries[-1]['organization_topic']=topic

    @staticmethod
    def _organization_entry(entry):
        if entry.get('organization_topic'):return True
        # Legacy checkpoints marked every full organization response as important.
        text=entry['text']
        if text.startswith('Organization experience: '):return True
        try:
            data=json.loads(text)
            return isinstance(data,dict) and (('stage' in data and 'decision' in data) or
                    'approved_order' in data or {'source','target','items'}<=set(data))
        except (ValueError,TypeError):return False

    def render_organization(self, current_day: int, max_chars: int = 8000) -> str:
        """Bound decision input without deleting the full personal/reflection journal.

        Each selected event appears once: no today/daily/long-term duplication.
        Old full organization JSON is intentionally excluded from this view.
        """
        def clip(text,n):return text if len(text)<=n else text[:n-1]+'…'
        lines=['COMPACT PERSONAL MEMORY (routine reports are not permanent events):']
        past='\n'.join(self.render_past())
        if past:lines.append(clip(past,1800))
        ordinary=[e for e in self.entries if not self._organization_entry(e)]
        critical=[e for e in ordinary if e.get('important')][-12:]
        seen={(e['turn'],e['source'],e['text']) for e in critical}
        for e in critical:lines.append(f"IMPORTANT T{e['turn']} [{e['source']}] "+clip(e['text'],240))
        latest={}
        for e in self.entries:
            if e.get('organization_topic'):latest[e['organization_topic']]=e
        for e in list(latest.values())[-3:]:lines.append(f"LATEST T{e['turn']}: "+clip(e['text'],400))
        recent=[]
        for e in reversed(ordinary):
            key=(e['turn'],e['source'],e['text'])
            if key in seen:continue
            seen.add(key);recent.append(e)
            if len(recent)==8:break
        for e in reversed(recent):lines.append(f"RECENT T{e['turn']} [{e['source']}] "+clip(e['text'],200))
        # A short daily digest retains older context, excluding already listed events.
        for day in sorted({e['day'] for e in ordinary if e['day']<current_day})[-4:]:
            candidates=[e for e in ordinary if e['day']==day and (e['turn'],e['source'],e['text']) not in seen]
            top=sorted(candidates,key=lambda e:(-e['prio'],-e['turn']))[:2]
            if top:lines.append(f"DAY {day}: "+' | '.join(clip(e['text'],110) for e in top))
        if self.knowledge:lines.append('SURVEY KNOWLEDGE: '+clip(json.dumps(self.knowledge,ensure_ascii=False,separators=(',',':')),900))
        if self.pinned:lines.append('PINNED: '+clip(' / '.join(self.pinned),500))
        return clip('\n'.join(lines),max_chars)
