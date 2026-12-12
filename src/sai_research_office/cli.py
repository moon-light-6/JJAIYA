"""SAI Research Office 실행·승인·결과 조회 명령."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from .models import Decision, HumanContribution, OfficeRequest
from .organization import ROOT
from .service import OfficeService
from .store import RunStore


def parser():
    """팀원 경로에 의존하지 않는 상대 경로 기반 명령을 정의한다."""
    p = argparse.ArgumentParser(description='SAI Research Office: 사람 총괄과 다섯 AI · 단계별 Agent Guard')
    p.add_argument('--store', type=Path, default=ROOT / 'data/office', help='상태·이벤트·보고서 저장 폴더')
    sub = p.add_subparsers(dest='command', required=True)
    serve = sub.add_parser('serve', help='관찰·승인 화면 실행')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=8030)
    serve.add_argument('--allow-live', action='store_true', help='화면에서 실제 API 모드 요청을 허용')
    create = sub.add_parser('create', help='JSON 요청으로 계획 생성')
    create.add_argument('--input', type=Path, required=True)
    create.add_argument('--allow-api-calls', action='store_true')
    advance = sub.add_parser('advance', help='승인된 업무 수행 또는 반려 계획 재작성')
    advance.add_argument('run_id')
    advance.add_argument('--allow-api-calls', action='store_true')
    show = sub.add_parser('show', help='저장된 실행과 이벤트 조회')
    show.add_argument('run_id')
    show.add_argument('--events', action='store_true')
    message = sub.add_parser('message', help='사람 총괄이 특정 AI에게 질문하고 답변 받기')
    message.add_argument('run_id')
    message.add_argument('--actor', required=True)
    message.add_argument('--to', choices=list('BCDEF'), required=True)
    message.add_argument('--text', required=True)
    message.add_argument('--allow-api-calls', action='store_true')
    for name in ('approve', 'reject'):
        cmd = sub.add_parser(name, help='사람의 계획 또는 최종 결정 기록')
        cmd.add_argument('run_id')
        cmd.add_argument('--stage', choices=['plan', 'final'], required=True)
        cmd.add_argument('--actor', required=True, help='결정한 사람의 이름 또는 로컬 식별자')
        cmd.add_argument('--comment', default='')
        cmd.add_argument('--acknowledge-partial', action='store_true')
    export = sub.add_parser('export-runs', help='실행 기록을 실행마다 JSON 파일로 내보내기 (Git 공유용)')
    export.add_argument('--out', type=Path, default=ROOT / 'data/office_export')
    export.add_argument('--run', action='append', dest='run_ids', help='이 실행만 (여러 번 지정 가능)')
    export.add_argument('--live-only', action='store_true', help='실제 실행만 내보내기')
    imported = sub.add_parser('import-runs', help='내보낸 JSON 파일 중 내 DB에 없는 실행만 들여오기')
    imported.add_argument('--input', type=Path, default=ROOT / 'data/office_export')
    imported.add_argument('--no-backup', action='store_true', help='들여오기 전 DB 백업(.bak)을 만들지 않기')
    demo = sub.add_parser('demo', help='실제 API 없이 전체 흐름 시연')
    demo.add_argument('--scripted-approvals', action='store_true', help='모의 시연에서만 승인 입력을 대체')
    return p


def summary(run):
    """사용자가 다음 승인 단계와 실행 ID를 알 수 있게 출력한다."""
    print(json.dumps({'run_id': run.run_id, 'mode': run.request.mode, 'status': run.status,
                      'research_round': run.research_round, 'usage': run.usage,
                      'ai_agents': len(run.agent_states), 'meetings': len(run.meetings),
                      'verification': run.verification.model_dump() if run.verification else None,
                      'error': run.error}, ensure_ascii=False, indent=2))


async def perform(args):
    """CLI와 화면이 같은 서비스·상태 전이를 사용하게 한다."""
    service = OfficeService(RunStore(args.store), allow_live=getattr(args, 'allow_api_calls', False))
    if args.command == 'create':
        summary(await service.create(OfficeRequest.model_validate_json(args.input.read_text(encoding='utf-8-sig'))))
    elif args.command == 'advance':
        run = service.store.get(args.run_id)
        if run.request.mode == 'live' and not args.allow_api_calls:
            raise ValueError('실제 실행은 --allow-api-calls를 지정해야 합니다.')
        summary(await service.advance(args.run_id))
    elif args.command == 'show':
        value = service.store.events(args.run_id) if args.events else service.store.get(args.run_id).model_dump(mode='json')
        print(json.dumps(value, ensure_ascii=False, indent=2))
    elif args.command == 'message':
        summary(await service.human_message(args.run_id, HumanContribution(
            actor=args.actor, recipient=args.to, text=args.text)))
    elif args.command in ('approve', 'reject'):
        summary(service.decide(args.run_id, args.stage, Decision(actor=args.actor, approve=args.command == 'approve',
                                comment=args.comment, acknowledge_partial=args.acknowledge_partial)))
    elif args.command == 'demo':
        request = OfficeRequest(request='평가용가상기업의 수익성과 재무 상태를 조사해줘.', targets=[{
            'company': '평가용가상기업', 'corp_code': '99999999', 'fiscal_year': 2025,
            'rcept_no': '20260101000000', 'scope': 'consolidated'}])
        run = await service.create(request)
        summary(run)
        if not args.scripted_approvals and input('계획을 승인할까요? [y/N] ').strip().lower() != 'y':
            return
        service.decide(run.run_id, 'plan', Decision(actor='모의 시연 운영자', approve=True))
        run = await service.advance(run.run_id)
        summary(run)
        print(run.report)
        if run.status != 'awaiting_final_approval':
            raise RuntimeError('모의 실행이 최종 승인 단계에 도달하지 못했습니다.')
        if not args.scripted_approvals and input('초안을 확인하고 최종 승인할까요? [y/N] ').strip().lower() != 'y':
            return
        summary(service.decide(run.run_id, 'final', Decision(actor='모의 시연 운영자', approve=True,
                                                            acknowledge_partial=True)))
        print('최종 보고서:', service.store.root / run.run_id / 'report.md')


def main():
    """명시적인 서버 옵션 또는 명령으로만 모델 실행을 허용한다."""
    args = parser().parse_args()
    if args.command == 'serve':
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(args.store, allow_live=args.allow_live), host=args.host, port=args.port)
    elif args.command in ('export-runs', 'import-runs'):
        print(exchange(args))
    else:
        asyncio.run(perform(args))


def exchange(args) -> str:
    """실행 기록 내보내기·들여오기. 모델·서비스를 만들지 않는다."""
    from .run_export import export_runs, import_runs
    db = args.store / 'office.sqlite3'
    if args.command == 'export-runs':
        r = export_runs(db, args.out, run_ids=args.run_ids, live_only=args.live_only)
        lines = [f"내보내기: 새로 씀 {len(r['written'])} · 변경 없음 {len(r['unchanged'])} · "
                 f"건너뜀 {len(r['skipped'])} → {args.out}"]
    else:
        r = import_runs(db, args.input, backup=not args.no_backup)
        lines = [f"들여오기: 추가 {len(r['added'])} · 이미 있음 {len(r['existing'])} · 건너뜀 {len(r['skipped'])}"]
    lines += [f'- 건너뜀 {name}: {reason}' for name, reason in r['skipped']]
    return '\n'.join(lines)
