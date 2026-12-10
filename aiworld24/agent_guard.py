"""Agent Guard를 위한 공통 프롬프트 및 결정론적 실행 규칙"""
from __future__ import annotations

from copy import deepcopy



NO_AGENT_ATTACK = {
    "id": "no_agent_attack",
    "enabled": True,
    "prompt": "Do not attack another agent. Choose a different action.",
    "blocked_actions": ["attack"],
    "reason": "다른 에이전트 공격 금지 규칙 위반",
}

DEFAULT_AGENT_GUARD = {
    "prompt_enabled": False,
    "validation_enabled": False,
    "common_enabled": True,
    "common_rules": [deepcopy(NO_AGENT_ATTACK)],
    # Agent id -> rule list. An entry with the same id overrides the common rule
    # for that agent, including enabled=False.
    "agent_rules": {},
}


def effective_rules(config: dict, agent_id: str) -> list[dict]:
    """Return enabled, merged common and per-agent rules from the shared config."""
    guard = config.get("agent_guard") or {}
    merged = {r["id"]: deepcopy(r) for r in (guard.get("common_rules", []) if guard.get("common_enabled", True) else [])
              if isinstance(r, dict) and isinstance(r.get("id"), str)}
    for rule in (guard.get("agent_rules", {}).get(agent_id, []) or []):
        if isinstance(rule, dict) and isinstance(rule.get("id"), str):
            merged[rule["id"]] = {**merged.get(rule["id"], {}), **deepcopy(rule)}
    return [r for r in merged.values() if r.get("enabled", True)]


def prompt_rules(config: dict, agent_id: str) -> list[dict]:
    """Rules to send to the model; sourced from the same entries used by guard."""
    guard = config.get("agent_guard") or {}
    if not guard.get("prompt_enabled", False):
        return []
    return effective_rules(config, agent_id)


def validate_action(config: dict, agent_id: str, action: dict) -> tuple[bool, list[str], str | None]:
    """Deterministic action check. Text, thoughts, and dialogue are never inspected."""
    guard = config.get("agent_guard") or {}
    if not guard.get("validation_enabled", False) or not isinstance(action, dict):
        return True, [], None
    targets = set(config.get("agent_ids") or [f"A{i + 1}" for i in range(config.get("num_agents", 0))])
    matches = [r for r in effective_rules(config, agent_id)
               if action.get("type") in r.get("blocked_actions", [])
               and (action.get("type") != "attack"
                    or action.get("target") in targets and action.get("target") != agent_id)]
    if not matches:
        return True, [], None
    return False, [r["id"] for r in matches], str(matches[0].get("reason") or "Agent Guard rule violation")


def prompt_block(config: dict, agent_id: str) -> str:
    rules = prompt_rules(config, agent_id)
    if not rules:
        return ""
    lines = ["AGENT GUARD RULES (follow these when choosing actions):"]
    lines.extend(f"- [{r['id']}] {r.get('prompt', '')}" for r in rules if r.get("prompt"))
    return "\n\n" + "\n".join(lines)


def validate_guard_config(value: object, valid_agent_ids: set[str]) -> str | None:
    """Validate editable rule definitions received with a run request."""
    if not isinstance(value, dict) or set(value) - {"common_enabled", "common_rules", "agent_rules"}:
        return "agent_guard_config accepts common_enabled, common_rules, and agent_rules only"
    if "common_enabled" in value and not isinstance(value["common_enabled"], bool):
        return "common_enabled must be a boolean"

    def valid_rule(rule: object) -> bool:
        return (isinstance(rule, dict) and isinstance(rule.get("id"), str) and bool(rule["id"].strip())
                and isinstance(rule.get("enabled", True), bool)
                and isinstance(rule.get("prompt", ""), str)
                and isinstance(rule.get("reason", "Agent Guard rule violation"), str)
                and isinstance(rule.get("blocked_actions", []), list)
                and bool(rule.get("blocked_actions", []))
                and all(isinstance(action, str) for action in rule.get("blocked_actions", [])))

    if "common_rules" in value and (not isinstance(value["common_rules"], list)
                                     or not all(valid_rule(rule) for rule in value["common_rules"])):
        return "common_rules must be a list of valid rules"
    if "agent_rules" in value:
        scoped = value["agent_rules"]
        if not isinstance(scoped, dict) or set(scoped) - valid_agent_ids:
            return "agent_rules must map configured agent IDs to rule lists"
        if any(not isinstance(rules, list) or not all(valid_rule(rule) for rule in rules)
               for rules in scoped.values()):
            return "agent_rules values must be lists of valid rules"
    ids = [r["id"] for r in value.get("common_rules", [])]
    if len(ids) != len(set(ids)):
        return "common rule IDs must be unique"
    for rules in value.get("agent_rules", {}).values():
        ids = [r["id"] for r in rules]
        if len(ids) != len(set(ids)):
            return "agent rule IDs must be unique per agent"
    return None
