"""연구 로그 저장 (규칙서 21.2). 연구자 전체 진실 로그와 에이전트 관측을 분리한다.

run_dir/
  meta.json     run_id, rule_version, 시드, max_turns, 설정, 종료 사유, 팀 구성, (LLM 이면 모델·토큰은 이후 단계)
  truth.jsonl   엔진이 기록한 모든 사건(제안·선택·협상안·동의/거절·분배·자원 변화·조우·피해·시설·이용료 ...)
  rng.jsonl     모든 난수 판정(시드와 함께 재현 가능)
  views.jsonl   에이전트별·턴별로 실제로 준 관측(visible_information)
  notices.jsonl 에이전트별 비공개 통지 전체
  summary.json  지표
  prompts.jsonl LLM 에이전트에게 실제로 보낸 프롬프트 원문(첫 줄은 시스템 프롬프트). LLM 판에만 있고 토큰 소모와 무관하다.
                이어하기(resume)로 이어 쓴 판에는 이어하기 이후의 호출만 들어 있다.
  interviews.jsonl 종료 후 인터뷰(v2.4.2)의 질문·답. 서버가 판이 끝난 뒤 질문을 받을 때만 생기며 회귀 기억(memories.json)과는 무관하다.
  memories.json 회귀(v2.4.1)용 에이전트별 압축 기억(이전 판들 + 이 판). LLM 판에만 있다. meta.json 에 generation(회차)·parent_run.
"""
from __future__ import annotations

import json
import os

from . import regression
from .metrics import compute


def _dump(path: str, rows) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")


def export_run(eng, out_dir: str, run_id: str, extra: dict | None = None) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    cfg = eng.cfg
    summary = compute(eng)
    meta = {
        "run_id": run_id, "rule_version": cfg["rule_version"], "engine_seed": eng.rng.seed,
        "max_turns": cfg["max_turns"], "turns_per_day": cfg["turns_per_day"], "end_reason": eng.end_reason,
        "agents": {a.id: {"name": a.name, "alive": a.alive, "death_turn": a.death_turn,
                          "death_cause": a.death_cause, "killer": a.killer} for a in eng.world.agents.values()},
        "config": cfg, "model_name": None, "prompt_version": None, "input_tokens": None,
        "output_tokens": None, "call_count": None, **(extra or {}),
    }
    if eng.hierarchy:
        meta.update(experiment_mode='hierarchy',hierarchy_settings=eng.hierarchy.settings,organization=eng.hierarchy.state(),
                    organization_prompt_version=eng.hierarchy.settings['version'])
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2, default=str)
    _dump(os.path.join(out_dir, "truth.jsonl"), eng.events)
    _dump(os.path.join(out_dir, "rng.jsonl"), eng.rng.log)
    _dump(os.path.join(out_dir, "views.jsonl"), eng.views)
    prompts = getattr(eng, "prompts", None)
    if prompts:
        _dump(os.path.join(out_dir, "prompts.jsonl"), [{"system": eng.system_prompt}, *prompts])
    _dump(os.path.join(out_dir, "notices.jsonl"),
          ({"agent": aid, **n} for aid, ns in eng.notices.items() for n in ns))
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=str)
        
    # 회귀 테스트에서 사용할 에이전트 판단 기록 저장
    regression.save(
        eng,
        out_dir,
        meta.get("generation") or 1,
        meta.get("parent_run"),
        run_id,
    )

    # 실행 로그 저장이 끝난 후 구글 시트로 내보내기
    # 자동 내보내기 설정이 없으면 아무 작업도 수행하지 않음
    from .sheets_export import maybe_upload_completed_run
    # Legacy sheet columns describe the free society. Hierarchy metrics stay in JSON until a mapping is configured.
    if not eng.hierarchy:
        maybe_upload_completed_run(out_dir)

    return summary
