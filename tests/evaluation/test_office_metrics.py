"""v5 평가 지표: 모의 실행 기록으로 계산 (API 호출 없음)."""
import asyncio
import csv

import pytest

from evaluation.office_metrics import read_labels, run_metrics, sample_rows, summary_table, write_sample
from sai_research_office.models import Decision, OfficeRequest
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore


def finished(tmp_path, **overrides):
    service = OfficeService(RunStore(tmp_path / 'office'))
    request = OfficeRequest(request='평가 기업의 재무 상태를 분석해줘.', targets=[{
        'company': '평가용가상기업', 'corp_code': '99999999', 'fiscal_year': 2025,
        'rcept_no': '20260101000000', 'scope': 'consolidated'}], **overrides)
    state = asyncio.run(service.create(request))
    service.decide(state.run_id, 'plan', Decision(actor='테스트 운영자', approve=True))
    asyncio.run(service.advance(state.run_id))
    return service.store, service.store.get(state.run_id)


def test_cards_metrics(tmp_path):
    store, run = finished(tmp_path, number_mode='cards')
    metrics = run_metrics(run, store.events(run.run_id))
    assert metrics['number_mode'] == 'cards' and metrics['efficiency']['status'] == 'awaiting_final_approval'
    numeric = metrics['numeric_accuracy']
    assert numeric['method'] == 'fact_cards' and numeric['numbers'] > 0 and numeric['rate'] == 1.0
    assert metrics['citation_accuracy']['rate'] == 1.0
    collection = metrics['transfer_errors']['collection']
    assert collection['first_attempt_errors'] == 0 and collection['checked'] == sum(map(len, run.statements.values())) > 0
    assert collection['rate'] == 0.0
    assert metrics['requirement_coverage']['rate'] == 1.0
    effect = metrics['guard_effect']
    assert effect['collection']['first_attempt_blocked'] == 0 and effect['guard_failed'] is False


def test_legacy_metrics_mark_card_only_values_as_absent(tmp_path):
    store, run = finished(tmp_path)
    metrics = run_metrics(run, store.events(run.run_id))
    assert metrics['number_mode'] == 'legacy' and metrics['numeric_accuracy']['method'] == 'provenance'
    assert metrics['transfer_errors']['collection']['checked'] is None
    table = summary_table([metrics])
    assert '| 숫자 경로 | legacy |' in table and '| 수치 정확도(사람 표본) | 해당 없음 |' in table


def test_sample_is_reproducible_and_labels_are_read(tmp_path):
    store, run = finished(tmp_path, number_mode='cards')
    first, again = sample_rows(run, size=2, seed=1), sample_rows(run, size=2, seed=1)
    assert first == again and {r['종류'] for r in first} == {'숫자', '문장'}
    number = next(r for r in first if r['종류'] == '숫자')
    assert number['표시 값'] == '10억 원' and '1,000' in number['근거 원문 발췌']
    path = write_sample(first, tmp_path / 'sample.csv')
    rows = list(csv.DictReader(path.open(encoding='utf-8-sig')))
    verdicts = ['맞음', '틀림', '판단 불가', '']
    for row, verdict in zip(rows, verdicts):
        row['판정'] = verdict
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    labels = read_labels(path)
    total = sum(v for kind in labels.values() for k, v in kind.items() if k != 'rate')
    assert total == len(rows)
    merged = run_metrics(run, labels=labels)
    assert 'human_sample' in merged


def test_read_labels_rate_excludes_undecided(tmp_path):
    path = tmp_path / 'l.csv'
    path.write_text('번호,종류,판정\n1,숫자,맞음\n2,숫자,틀림\n3,숫자,판단 불가\n4,숫자,\n5,문장,맞음\n', encoding='utf-8-sig')
    labels = read_labels(path)
    assert labels['숫자'] == {'맞음': 1, '틀림': 1, '판단 불가': 1, '미확인': 1, 'rate': 0.5}
    assert labels['문장']['rate'] == 1.0


def test_cli_report_and_sample(tmp_path, capsys):
    import importlib.util
    store, run = finished(tmp_path, number_mode='cards')
    spec = importlib.util.spec_from_file_location('office_metrics_cli', 'scripts/office_metrics.py')
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    cli.main(['--store', str(store.root), 'report', run.run_id[:8]])
    assert (store.root / run.run_id / 'metrics.json').exists() and '| 숫자 경로 | cards |' in capsys.readouterr().out
    cli.main(['--store', str(store.root), 'sample', run.run_id[:8], '--size', '3'])
    assert (store.root / run.run_id / 'review_sample.csv').exists()
    with pytest.raises(SystemExit):
        cli.main(['--store', str(store.root), 'report', 'zzzz'])
