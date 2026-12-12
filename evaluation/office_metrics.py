"""v5 평가 지표: 저장된 Office 실행 기록만 읽는다. API를 호출하지 않는다 (docs/office_redesign_draft.md 13장).

자동 계산: 수치 정확도(구조), 출처 정확도(구조), 정보 전달 오류율, 요구사항 충족률, 실행 효율, Guard 적용 효과.
판단이 필요한 정확도는 사람 표본 확인표(sample_rows → CSV → read_labels)로 잰다. LLM 판정은 쓰지 않는다.
"""
from __future__ import annotations

from collections import Counter
import csv
from pathlib import Path
import random
import re

from sai_research_office.fact_checks import EVIDENCE_ID, EVIDENCE_REF, FACT_REF
from sai_research_office.guard import python_owned

CARD_CODES = ('bare_number', 'unknown_fact', 'direction_mismatch', 'unknown_evidence', 'quote_not_in_source',
              'unit_unknown', 'unit_mismatch', 'quote_evidence_missing', 'quote_undeclared',
              'direction_missing', 'direction_conflict', 'foreign_currency')
LEGACY_NUMBER_CODES = ('number_not_in_source',)
PASSING_PROVENANCE = ('cited', 'paragraph', 'ledger', 'other_source')
SAMPLE_SIZE = 20
SAMPLE_COLUMNS = ['번호', '종류', '보고서 문장', '표시 값', '근거 번호', '근거 원문 발췌', '판정', '메모']
VERDICTS = ('맞음', '틀림', '판단 불가')


def _ratio(numerator: float, denominator: float) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _mode(run) -> str:
    return getattr(run.request, 'number_mode', 'legacy')


# ---------- 지표 ----------

def numeric_accuracy(run) -> dict:
    """보고서 숫자 중 검증을 통과한 비율(구조 검사). 사람 표본 정확도는 따로 더한다."""
    if _mode(run) == 'cards':
        known = {f['fact_id'] for facts in run.facts.values() for f in facts}
        refs = [m.group(1) for draft in run.drafts.values() for m in FACT_REF.finditer(draft)]
        last = _last(run, 'report')
        bare = sum(1 for i in (last or {}).get('python', {}).get('issues', []) if i['code'] == 'bare_number')
        verified = sum(r in known for r in refs)
        return {'method': 'fact_cards', 'numbers': len(refs) + bare, 'verified': verified,
                'rate': _ratio(verified, len(refs) + bare)}
    counts = Counter()
    for key, detail in ((run.verification.details if run.verification else {}) or {}).items():
        if isinstance(detail, dict):
            counts.update(detail.get('counts') or {})
    total = sum(counts.values())
    passed = sum(counts[s] for s in PASSING_PROVENANCE)
    return {'method': 'provenance', 'numbers': total, 'verified': passed, 'rate': _ratio(passed, total)}


def citation_accuracy(run) -> dict:
    """보고서의 근거 번호 중 근거 목록에 있는 비율(구조 검사)."""
    known = {e['evidence_id'] for items in run.evidences.values() for e in items}
    cited = [m for ref in EVIDENCE_REF.finditer(run.report or '') for m in EVIDENCE_ID.findall(ref.group(1))]
    valid = sum(c in known for c in cited)
    return {'citations': len(cited), 'valid': valid, 'rate': _ratio(valid, len(cited))}


def _attempts(run, stage: str) -> list[dict]:
    return [g for g in run.guard_history if g['stage'] == stage]


def _last(run, stage: str) -> dict | None:
    entries = _attempts(run, stage)
    return entries[-1] if entries else None


def _blocking(entry: dict, side: str) -> list[dict]:
    section = entry.get(side) or {}
    issues = section.get('issues', []) if side == 'python' else ((section.get('review') or {}).get('issues', []))
    return [i for i in issues if i.get('severity') == 'blocking']


def transfer_errors(run, events: list[dict] = ()) -> dict:
    """부서 간 전달에서 생긴 막음 이슈. 단계별 첫 시도 기준."""
    codes = CARD_CODES if _mode(run) == 'cards' else LEGACY_NUMBER_CODES
    out = {}
    for stage, denominator in (('collection', sum(len(v) for v in run.statements.values())),
                               ('report', sum(len([p for p in re.split(r'\n\s*\n', d) if p.strip() and not p.startswith('#')])
                                              for d in run.drafts.values()))):
        firsts = [g for g in _attempts(run, stage) if g['attempt'] == 1]
        errors = sum(1 for g in firsts for i in _blocking(g, 'python') if i['code'] in codes)
        checked = denominator if _mode(run) == 'cards' else None
        out[stage] = {'first_attempt_errors': errors, 'checked': checked, 'rate': _ratio(errors, checked or 0)}
    fallbacks = sum(1 for e in events if e.get('kind') == 'tool_progress'
                    and 'D 문장 사용' in str((e.get('payload') or e).get('message', '')))
    sections = sum(len(run.plans.get(k, {}).get('subtopics', [])) + 1 for k in run.drafts)
    out['writer_fallback'] = {'sections': fallbacks, 'of': sections if _mode(run) == 'cards' else None}
    return out


def requirement_coverage(run) -> dict:
    """계획 질문 중 답을 찾은 비율(partial 0.5), 필수 항목 충족 여부."""
    score = {'answered': 1.0, 'draft': 1.0, 'partial': 0.5}
    statuses = []
    for key in [t.key for t in run.request.targets]:
        gaps = run.answer_gaps.get(key) if _mode(run) == 'cards' else None
        if gaps:
            statuses += [g['status'] for g in gaps]
        else:
            statuses += [q.get('status', 'insufficient_evidence') for f in run.findings.get(key, [])
                         for q in f.get('question_results') or [] if q.get('task_kind') != 'numeric']
    issues = run.verification.issues if run.verification else []
    missing_items = sorted({i.subject for i in issues if i.code == 'required_verification_missing'})
    return {'questions': len(statuses), 'counts': dict(Counter(statuses)),
            'rate': _ratio(sum(score.get(s, 0.0) for s in statuses), len(statuses)),
            'required_items_missing': missing_items}


def efficiency(run) -> dict:
    usage = run.usage or {}
    by_role = Counter()
    for name, value in (usage.get('by_role') or {}).items():
        by_role[name.split('.', 1)[0]] += value.get('input_tokens', 0) + value.get('output_tokens', 0)
    return {'status': run.status, 'total_tokens': usage.get('total_tokens', 0), 'calls': usage.get('calls', 0),
            'seconds': round(usage.get('execution_seconds', 0.0), 1), 'tokens_by_agent': dict(sorted(by_role.items())),
            'guard_retries': sum(1 for g in run.guard_history if g['attempt'] == 2)}


def guard_effect(run) -> dict:
    """첫 시도에 막힌 이슈(= Guard가 없었으면 다음 단계로 넘어갔을 문제), 재시도 해결, 중단."""
    out = {'llm_guard_enabled': run.request.agent_guard_enabled}
    for stage in ('plan', 'collection', 'report'):
        entries = _attempts(run, stage)
        firsts = [g for g in entries if g['attempt'] == 1]
        retried = [g for g in entries if g['attempt'] == 2]
        python_codes = Counter(i['code'] for g in firsts for i in _blocking(g, 'python'))
        llm_codes = Counter(i['code'] for g in firsts for i in _blocking(g, 'llm') if not python_owned(i['code']))
        out[stage] = {'checks': len(entries), 'first_attempt_blocked': sum(not g['passed'] for g in firsts),
                      'python_blocking': dict(python_codes), 'llm_blocking': dict(llm_codes),
                      'retried': len(retried), 'resolved_by_retry': sum(g['passed'] for g in retried)}
    out['guard_failed'] = run.status == 'guard_failed'
    return out


def run_metrics(run, events: list[dict] = (), labels: dict | None = None) -> dict:
    metrics = {'run_id': run.run_id, 'number_mode': _mode(run),
               'targets': [f'{t.company} {t.fiscal_year}' for t in run.request.targets],
               'numeric_accuracy': numeric_accuracy(run), 'citation_accuracy': citation_accuracy(run),
               'transfer_errors': transfer_errors(run, events), 'requirement_coverage': requirement_coverage(run),
               'efficiency': efficiency(run), 'guard_effect': guard_effect(run)}
    if labels:
        metrics['human_sample'] = labels
    return metrics


# ---------- 사람 표본 ----------

def _excerpt(text: str, needle: str = '', width: int = 200) -> str:
    at = text.find(needle) if needle else -1
    if at < 0:
        return text[:2 * width].replace('\n', ' / ')
    return text[max(0, at - width):at + len(needle) + width].replace('\n', ' / ')


def _sentences(text: str) -> list[str]:
    return [s.strip() for line in text.split('\n') if line.strip() and not line.startswith(('#', '|', '-'))
            for s in re.split(r'(?<=[.!?])\s+(?=\S)', line) if s.strip()]


def sample_rows(run, size: int = SAMPLE_SIZE, seed: int = 0) -> list[dict]:
    """숫자 표본(D 인용 카드 또는 legacy 보고서 숫자)과 설명 문장 표본. 같은 시드면 같은 표본."""
    rng = random.Random(f'{run.run_id}:{seed}')
    evidences = {(t.key, e['evidence_id']): e.get('text', '') for t in run.request.targets for e in run.evidences.get(t.key, [])}
    numbers, sentences = [], []
    for target in run.request.targets:
        if _mode(run) == 'cards':
            from sai_research_office.card_report import format_value
            from sai_research_office.facts import Fact
            for fact in run.facts.get(target.key, []):
                if fact['origin'] != 'source':
                    continue
                card = Fact.model_validate(fact)
                eid = card.evidence_ids[0]
                numbers.append({'종류': '숫자', '보고서 문장': card.label, '표시 값': format_value(card), '근거 번호': eid,
                                '근거 원문 발췌': _excerpt(evidences.get((target.key, eid), ''), card.source_text)})
            text = run.drafts.get(target.key, '')
        else:
            from sai_research_office.number_provenance import read_numbers
            text = run.drafts.get(target.key, '')
            for sentence in _sentences(text):
                ids = [i for ref in EVIDENCE_REF.finditer(sentence) for i in EVIDENCE_ID.findall(ref.group(1))]
                for mention in read_numbers(sentence):
                    numbers.append({'종류': '숫자', '보고서 문장': sentence, '표시 값': mention.raw,
                                    '근거 번호': ', '.join(ids),
                                    '근거 원문 발췌': _excerpt(evidences.get((target.key, ids[0]), '') if ids else '')})
        for sentence in _sentences(text):
            ids = [i for ref in EVIDENCE_REF.finditer(sentence) for i in EVIDENCE_ID.findall(ref.group(1))]
            if ids:
                sentences.append({'종류': '문장', '보고서 문장': sentence, '표시 값': '', '근거 번호': ', '.join(ids),
                                  '근거 원문 발췌': _excerpt(evidences.get((target.key, ids[0]), ''))})
    chosen = rng.sample(numbers, min(size, len(numbers))) + rng.sample(sentences, min(size, len(sentences)))
    return [{'번호': i, **row, '판정': '', '메모': ''} for i, row in enumerate(chosen, 1)]


def write_sample(rows: list[dict], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=SAMPLE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def read_labels(path: str | Path) -> dict:
    """사람이 채운 표. 빈칸은 미확인, '판단 불가'는 정확도 분모에서 뺀다."""
    out = {}
    with Path(path).open(encoding='utf-8-sig', newline='') as handle:
        for row in csv.DictReader(handle):
            kind = row.get('종류', '').strip() or '기타'
            verdict = row.get('판정', '').strip()
            bucket = out.setdefault(kind, Counter())
            bucket[verdict if verdict in VERDICTS else '미확인'] += 1
    return {kind: {**dict(c), 'rate': _ratio(c['맞음'], c['맞음'] + c['틀림'])} for kind, c in out.items()}


# ---------- 비교·출력 ----------

def flatten(value, prefix: str = '') -> dict:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            out.update(flatten(item, f'{prefix}.{key}' if prefix else str(key)))
        return out
    return {prefix: value}


SUMMARY_KEYS = [
    ('number_mode', '숫자 경로'), ('efficiency.status', '최종 상태'),
    ('numeric_accuracy.rate', '수치 정확도(구조)'), ('citation_accuracy.rate', '출처 정확도(구조)'),
    ('transfer_errors.collection.first_attempt_errors', '전달 오류 ② 첫 시도'),
    ('transfer_errors.report.first_attempt_errors', '전달 오류 ③ 첫 시도'),
    ('requirement_coverage.rate', '요구사항 충족률'), ('efficiency.total_tokens', '토큰'),
    ('efficiency.seconds', '시간(초)'), ('efficiency.guard_retries', 'Guard 재시도'),
    ('guard_effect.collection.first_attempt_blocked', 'Guard ② 첫 시도 막음'),
    ('guard_effect.report.first_attempt_blocked', 'Guard ③ 첫 시도 막음'),
    ('human_sample.숫자.rate', '수치 정확도(사람 표본)'), ('human_sample.문장.rate', '출처 정확도(사람 표본)'),
]


def summary_table(metrics_list: list[dict]) -> str:
    """실행 여러 개를 나란히. 값이 없으면 '해당 없음'."""
    flats = [flatten(m) for m in metrics_list]
    lines = ['| 지표 | ' + ' | '.join(m['run_id'][:8] for m in metrics_list) + ' |',
             '|---|' + '---|' * len(metrics_list)]
    for key, label in SUMMARY_KEYS:
        values = ['해당 없음' if f.get(key) is None else str(f[key]) for f in flats]
        lines.append(f'| {label} | ' + ' | '.join(values) + ' |')
    return '\n'.join(lines)
