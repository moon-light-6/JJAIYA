"""저장된 Office 실행의 v5 평가 지표. API를 호출하지 않는다.

  report  <run_id>… [--labels 표.csv]   지표 표 출력, data/office/<id>/metrics.json 저장
  sample  <run_id> [--size 20 --seed 0] 사람 표본 확인표 data/office/<id>/review_sample.csv
  compare <run_a> <run_b>               두 실행 나란히 (legacy/cards, Guard 켬/끔)
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT))
from evaluation.office_metrics import read_labels, run_metrics, sample_rows, summary_table, write_sample  # noqa: E402
from sai_research_office.store import RunStore  # noqa: E402


def resolve(store: RunStore, prefix: str) -> str:
    """앞 8자리만 줘도 찾는다. 여러 개면 오류."""
    with store.connect() as conn:
        ids = [r[0] for r in conn.execute('SELECT id FROM runs WHERE id LIKE ?', (prefix + '%',))]
    if len(ids) != 1:
        raise SystemExit(f'실행 ID {prefix}: {len(ids)}개가 맞습니다.')
    return ids[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--store', default=str(ROOT / 'data/office'))
    commands = parser.add_subparsers(dest='command', required=True)
    report = commands.add_parser('report')
    report.add_argument('run_ids', nargs='+')
    report.add_argument('--labels')
    sample = commands.add_parser('sample')
    sample.add_argument('run_id')
    sample.add_argument('--size', type=int, default=20)
    sample.add_argument('--seed', type=int, default=0)
    compare = commands.add_parser('compare')
    compare.add_argument('run_ids', nargs=2)
    args = parser.parse_args(argv)
    store = RunStore(args.store)

    if args.command == 'sample':
        run_id = resolve(store, args.run_id)
        rows = sample_rows(store.get(run_id), args.size, args.seed)
        path = write_sample(rows, store.root / run_id / 'review_sample.csv')
        print(f'표본 {len(rows)}개: {path}')
        return
    metrics = []
    for prefix in args.run_ids:
        run_id = resolve(store, prefix)
        labels = read_labels(args.labels) if getattr(args, 'labels', None) else None
        result = run_metrics(store.get(run_id), store.events(run_id), labels)
        if args.command == 'report':
            path = store.root / run_id / 'metrics.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        metrics.append(result)
    print(summary_table(metrics))


if __name__ == '__main__':
    main()
