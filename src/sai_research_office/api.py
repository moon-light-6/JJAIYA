"""사람 승인과 부서 실행 과정을 확인하는 로컬 관찰 API·화면."""
from __future__ import annotations

from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response

from .models import Decision, HumanContribution, OfficeRequest
from .organization import ROOT
from .service import OfficeService
from .store import Conflict, RunStore


def create_app(root: str | Path | None = None, *, allow_live: bool = False, service=None) -> FastAPI:
    """모의 모드가 기본이며 기존 DeepResearch 모듈은 어댑터로 재사용한다."""
    app = FastAPI(title='SAI Research Office', version='0.1.0')
    service = service or OfficeService(RunStore(root or ROOT / 'data/office'), allow_live=allow_live)
    app.state.office = service
    service.store.recover_stale_runs()

    @app.exception_handler(Conflict)
    async def conflict_handler(request, exc):
        """승인·중복 실행 충돌은 내부 오류와 구분한다."""
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={'detail': str(exc)})

    @app.exception_handler(KeyError)
    async def missing_handler(request, exc):
        """없는 실행 ID는 파일 경로와 내부 정보를 노출하지 않는다."""
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=404, content={'detail': '실행을 찾을 수 없습니다.'})

    @app.get('/', response_class=HTMLResponse)
    def home():
        """소스 트리에 포함된 관찰 화면을 제공한다."""
        return (ROOT / 'frontend/office/index.html').read_text(encoding='utf-8')

    @app.get('/office.js')
    def browser_script():
        """화면 제어 스크립트를 외부 의존성 없이 제공한다."""
        return Response((ROOT / 'frontend/office/app.js').read_text(encoding='utf-8'),
                        media_type='application/javascript')

    @app.get('/api/office/health')
    def health():
        """실제 API 허용 여부를 화면에서 확인한다."""
        return {'status': 'ok', 'allow_live': service.allow_live, 'human_approval_required': True}

    @app.get('/api/office/runs')
    def list_runs():
        """서버 재시작 후 저장된 실행 목록을 다시 조회한다."""
        return service.store.list_runs()

    @app.post('/api/office/runs', status_code=201)
    async def create(body: OfficeRequest, background: BackgroundTasks):
        """ID를 즉시 반환하고 첫 5명 회의도 진행 중 폴링할 수 있게 한다."""
        run = service.register_request(body)
        background.add_task(service.prepare_plan, run.run_id)
        return run

    @app.get('/api/office/runs/{run_id}')
    def get(run_id: str):
        """계획·부서 산출물·검증·사용량·최종 상태를 조회한다."""
        return service.store.get(run_id)

    @app.get('/api/office/runs/{run_id}/events')
    def events(run_id: str, after: int = Query(default=0, ge=0)):
        """회의·업무·도구·승인 이벤트를 순서대로 제공한다."""
        return service.store.events(run_id, after)

    @app.post('/api/office/runs/{run_id}/decisions/{stage}')
    def decide(run_id: str, stage: str, body: Decision):
        """사람이 제출한 계획·최종 승인 또는 반려를 처리한다."""
        return service.decide(run_id, stage, body)

    @app.post('/api/office/runs/{run_id}/messages')
    async def human_message(run_id: str, body: HumanContribution):
        """사람 총괄의 질의에 지정된 AI가 답하되 승인 상태는 자동 변경하지 않는다."""
        return await service.human_message(run_id, body)

    @app.post('/api/office/runs/{run_id}/advance', status_code=202)
    def advance(run_id: str, background: BackgroundTasks):
        """실행 중에도 화면이 진행 기록을 폴링할 수 있도록 작업을 예약한다."""
        run = service.store.get(run_id)
        if run.status not in ('ready', 'needs_revision', 'planning'):
            raise Conflict('먼저 계획을 승인하거나 반려된 작업을 확인하세요.')
        async def work():
            """중복 예약은 상태·실행 잠금으로 차단하며 두 번 수행하지 않는다."""
            try:
                await service.advance(run_id)
            except Conflict:
                pass
        background.add_task(work)
        return {'run_id': run_id, 'accepted': True}

    @app.post('/api/office/runs/{run_id}/resume', status_code=202)
    def resume(run_id: str, background: BackgroundTasks):
        """같은 실행 ID에서 마지막 저장된 미완료 작업을 재개한다."""
        run = service.store.get(run_id)
        if run.status not in ('interrupted', 'action_required'):
            raise Conflict('이어하기 가능한 중단 실행이 아닙니다.')
        if run.request.mode == 'live' and not service.allow_live:
            raise Conflict('실제 실행 이어하기는 --allow-live로 실행한 서버에서 진행하세요.')
        # 요청 접수는 실행 잠금 밖이므로 읽어 온 옛 상태를 체크포인트로 덮어쓰지 않는다.
        service.store.event(run.run_id, 'resume_requested', revision=run.revision,
                            stage=run.current_stage, task=run.current_task)
        async def work():
            try:
                await service.advance(run_id)
            except Conflict:
                pass
        background.add_task(work)
        return {'run_id': run_id, 'accepted': True, 'resume': True}

    @app.get('/api/office/runs/{run_id}/report')
    def report(run_id: str, final: bool = False):
        """승인 전 초안과 최종 승인 보고서를 구분해서 내려준다."""
        run = service.store.get(run_id)
        if not run.report or (final and run.status != 'completed'):
            raise HTTPException(409, '요청한 초안 또는 최종 승인 보고서가 아직 없습니다.')
        return Response(run.report, media_type='text/markdown; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="office_{run_id}_{"final" if final else "draft"}.md"'})

    return app
