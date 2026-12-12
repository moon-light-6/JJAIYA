"""사람 승인 경계를 유지하는 4개 공급자 고정 자료 비교 실행기."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import time

from evaluation.office_snapshot import export_snapshot,load_snapshot,SnapshotBackend,digest
from sai_research_office.backends import MockBackend
from sai_research_office.models import OfficeRequest
from sai_research_office.service import OfficeService
from sai_research_office.store import RunStore
from fin_research.llm.agent_scope import model_options,CURRENT_AGENT
from fin_research.llm.output_parser import PARSE_OBSERVER
from fin_research.llm.budget import CALL_ERROR_OBSERVER
from fin_research.llm.client import load_model_config,PROJECT_ROOT,PROVIDERS

DEFAULT_MODELS={'gpt':'large','claude':'claude','gemini':'gemini','deepseek':'deepseek'}
COMMON_OPTIONS={'temperature':0.0,'max_tokens':4096,'timeout':120,'max_retries':0}


def save(path,value):
    """중단 시에도 이전 기록을 보존하도록 JSON을 원자 저장한다."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(path)


def fingerprint():
    """실험 중 코드·프롬프트·모델 설정 변경을 감지한다. 비밀 환경파일은 읽지 않는다."""
    paths=[]
    for name in ('src/fin_research','src/sai_research_office','configs'):
        paths.extend(p for p in (PROJECT_ROOT/name).rglob('*') if p.suffix in ('.py','.md','.yaml','.json'))
    paths.extend([Path(__file__),Path(__file__).with_name('office_snapshot.py')])
    return digest({str(p.relative_to(PROJECT_ROOT)):__import__('hashlib').sha256(p.read_bytes()).hexdigest() for p in sorted(paths)})


def model_metadata(models, live=True):
    """실제 적용할 모델 ID와 생성 설정을 기록하고 유료 호출 전에 키·SDK 존재를 일괄 검사한다."""
    config=load_model_config()['models'];result={};errors=[]
    modules={'openai':'langchain_openai','anthropic':'langchain_anthropic','google':'langchain_google_genai','deepseek':'langchain_openai'}
    for label,key in models.items():
        if key not in config or key=='embedding':raise ValueError('없는 채팅 모델 키: '+key)
        spec=config[key];provider=spec.get('provider','openai');variable=spec.get('model_env')
        model_id=os.getenv(variable,'').strip() if variable else ''
        key_env=spec.get('api_key_env') or PROVIDERS[provider]['key_env']
        if live and not os.getenv(key_env):errors.append(label+': '+key_env+' 누락')
        if live and importlib.util.find_spec(modules[provider]) is None:errors.append(label+': SDK 누락')
        result[label]={'model_key':key,'provider':provider,'model_id':model_id or spec.get('model'),
                      'temperature':0.0 if spec.get('supports_temperature',True) else '공급자 기본값(지정 미지원)',
                      'max_tokens':4096,'timeout':120,'sdk_max_retries':0}
    if errors:raise ValueError('모델 설정을 먼저 확인하세요: '+'; '.join(errors))
    return result


@contextmanager
def measured(service,run_id):
    """파싱 실패 이벤트를 수집하고 모든 역할에 같은 생성 설정을 전달한다."""
    def failure(schema,attempt,retry):
        agent=CURRENT_AGENT.get()
        service.store.event(run_id,'model_parse_error',agent_id=agent.agent_id if agent else None,
                            schema=schema,attempt=attempt,retry=retry)
    token=PARSE_OBSERVER.set(failure)
    error_token=CALL_ERROR_OBSERVER.set(lambda role,error_type:service.store.event(
        run_id,'model_request_error',role=role,error_type=error_type))
    try:
        with model_options(COMMON_OPTIONS):yield
    finally:
        PARSE_OBSERVER.reset(token)
        CALL_ERROR_OBSERVER.reset(error_token)


def open_batch(folder,check_code=True):
    """배치가 준비된 입력과 현재 코드·모델이 같은지 확인한다."""
    folder=Path(folder).resolve();manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    snapshot=load_snapshot(folder/'snapshot.json')
    if manifest['snapshot_sha256']!=snapshot['sha256']:raise ValueError('배치와 스냅샷이 다릅니다.')
    if check_code and manifest['code_sha256']!=fingerprint():raise ValueError('실험 도중 코드·설정이 바뀌었습니다. 새 배치를 만드세요.')
    if check_code and manifest['models']!=model_metadata({k:v['model_key'] for k,v in manifest['models'].items()},False):
        raise ValueError('모델 ID 또는 환경변수 설정이 바뀌었습니다. 새 배치를 만드세요.')
    return folder,manifest,snapshot


def service_for(folder,snapshot,mock=False,factory=None):
    """각 실행의 기억과 검색 세션을 새로 만들고 같은 고정 입력만 주입한다."""
    return OfficeService(RunStore(folder/'office'),lambda mode:factory() if factory else MockBackend() if mock else SnapshotBackend(snapshot),allow_live=not mock)


async def prepare_batch(snapshot_path,folder,models,repeats=1,seed=42,mock=False,allow=False,factory=None):
    """모델별 계획만 생성한 뒤 사람 승인 앞에서 멈춘다. 승인이나 최종 확정을 자동 대행하지 않는다."""
    if not mock and not allow:raise ValueError('실제 호출에는 --allow-api-calls가 필요합니다.')
    if not 1<=repeats<=20:raise ValueError('반복 횟수는 1~20입니다.')
    folder=Path(folder).resolve()
    if (folder/'manifest.json').exists():raise ValueError('이미 있는 배치입니다. 다른 출력 폴더를 사용하세요.')
    snapshot=load_snapshot(snapshot_path);metadata=model_metadata(models,not mock)
    save(folder/'snapshot.json',snapshot)
    manifest={'version':1,'execution_mode':'mock' if mock else 'live','snapshot_sha256':snapshot['sha256'],
              'code_sha256':fingerprint(),'models':metadata,'common_options':COMMON_OPTIONS,'seed':seed,
              'comparison':'고정된 저장 근거 기반 Office 재생, GPT는 5명 모두 같은 large 모델',
              'limitations':snapshot['payload']['limitations'],'trials':[]}
    save(folder/'manifest.json',manifest)
    service=service_for(folder,snapshot,mock,factory)
    for repeat in range(1,repeats+1):
        order=list(models);random.Random(seed+repeat).shuffle(order)
        for label in order:
            data={**snapshot['payload']['request'],'mode':'mock' if mock else 'live',
                  'agent_models':{aid:models[label] for aid in 'BCDEF'}}
            # 과거 스냅샷도 새 비교 실행에서는 요청 범위 내의 같은 80만 상한을 적용한다.
            data['max_total_tokens']=min(data.get('max_total_tokens',800000),800000)
            run=service.register_request(OfficeRequest.model_validate(data))
            trial={'model':label,'repeat':repeat,'run_id':run.run_id,'wall_active_seconds':0.0,'plan_status':'planning'}
            manifest['trials'].append(trial);save(folder/'manifest.json',manifest)
            print(f"[{label} / {repeat}] 계획 생성 {run.run_id}",flush=True)
            started=time.perf_counter()
            try:
                with measured(service,run.run_id):run=await service.prepare_plan(run.run_id)
            finally:
                trial['wall_active_seconds']+=time.perf_counter()-started
                trial['plan_status']=service.store.get(run.run_id).status
                save(folder/'manifest.json',manifest);summarize(folder)
    return manifest


async def continue_batch(folder,allow=False,factory=None):
    """사람이 승인해 ready가 된 실행만 조사한다. 최종 보고서 승인도 사람에게 남긴다."""
    folder,manifest,snapshot=open_batch(folder)
    mock=manifest['execution_mode']=='mock'
    if not mock and not allow:raise ValueError('실제 호출에는 --allow-api-calls가 필요합니다.')
    if not mock:model_metadata({k:v['model_key'] for k,v in manifest['models'].items()},True)
    service=service_for(folder,snapshot,mock,factory)
    for trial in manifest['trials']:
        run=service.store.get(trial['run_id'])
        if run.status!='ready':
            print(f"[{trial['model']}] 건너뜀: {run.status}",flush=True);continue
        print(f"[{trial['model']}] 승인된 조사 시작",flush=True)
        started=time.perf_counter()
        try:
            with measured(service,run.run_id):await service.advance(run.run_id)
        finally:
            trial['wall_active_seconds']+=time.perf_counter()-started
            save(folder/'manifest.json',manifest);summarize(folder)
    return summarize(folder)


def trial_metrics(run,events,trial):
    """출력 오류·작업 실패·Guard 차단을 구분한다. 같은 오류의 상위 task_failed는 중복 합산하지 않는다."""
    counts=Counter(e['kind'] for e in events);usage=run.usage
    return {**trial,'status':run.status,'error_type':(run.error or {}).get('code',''),
            'output_error_count':counts['model_parse_error']+counts['agent_response_rejected'],
            'parse_errors':counts['model_parse_error'],'reference_errors':counts['agent_response_rejected'],
            'request_errors':counts['model_request_error'],
            'agent_task_failures':counts['agent_task_failed'],
            'guard_failures':sum(not g['passed'] for g in run.guard_history),
            'guard_rollbacks':counts['guard_rollback'],'calls':usage['calls'],
            'input_tokens':usage['input_tokens'],'output_tokens':usage['output_tokens'],'total_tokens':usage['total_tokens'],
            'execution_seconds':usage['execution_seconds'],'report_ready':bool(run.report),
            'warnings':sum(i.severity=='warning' for i in run.verification.issues) if run.verification else 0,
            'blocking':sum(i.severity=='blocking' for i in run.verification.issues) if run.verification else 0}


def summarize(folder):
    """실패한 실행도 포함한 CSV·JSON·요약 표를 저장하며 토큰·시간을 성공 사례만으로 편향시키지 않는다."""
    folder,manifest,_=open_batch(folder,False);store=RunStore(folder/'office');rows=[]
    for trial in manifest['trials']:
        run=store.get(trial['run_id']);events=store.events(run.run_id)
        rows.append(trial_metrics(run,events,trial))
        save(folder/'trials'/run.run_id/'state.json',run.model_dump(mode='json'))
        save(folder/'trials'/run.run_id/'events.json',events)
    groups=defaultdict(list)
    for row in rows:groups[row['model']].append(row)
    summary=[]
    for model,items in groups.items():
        result={'model':model,'runs':len(items),'reports_ready':sum(r['report_ready'] for r in items)}
        for key in ('output_error_count','parse_errors','reference_errors','request_errors','agent_task_failures','guard_failures','calls','total_tokens','execution_seconds'):
            result[key+'_mean']=sum(r[key] for r in items)/len(items)
        result['statuses']=dict(Counter(r['status'] for r in items));summary.append(result)
    result={'execution_mode':manifest['execution_mode'],'snapshot_sha256':manifest['snapshot_sha256'],
            'model_settings':manifest['models'],'trials':rows,'summary':summary,
            'notes':['오류 횟수는 형식 파싱 실패+근거 참조 거부다. Guard 실패는 정당한 차단일 수도 있어 별도로 센다.',
                     '실행 시간은 사람 승인 대기를 제외한다. 토큰은 관측 사용량이며 실패 요청의 청구 토큰은 누락될 수 있다.',
                     '자료는 저장된 일부 근거와 BM25 검색이다. 전체 공시·Chroma 성능이나 재무 정확도 순위를 의미하지 않는다.',
                     '생성 설정은 공통이지만 temperature 미지원 모델은 공급자 기본값이다. 실제 청구 금액·정확도는 별도 평가한다.']}
    save(folder/'comparison.json',result)
    for name,records in [('trials.csv',rows),('summary.csv',summary)]:
        with (folder/name).open('w',encoding='utf-8-sig',newline='') as stream:
            if records:
                writer=csv.DictWriter(stream,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    lines=['# 모델 비교 결과',f"실행 모드: {manifest['execution_mode']} / 고정 자료: {manifest['snapshot_sha256']}",
           '', '| 모델 | 실행 수 | 초안 생성 | 평균 출력 오류 | 평균 요청 실패 | 평균 Guard 실패 | 평균 토큰 | 평균 실행 초 |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for r in summary:lines.append(f"| {r['model']} | {r['runs']} | {r['reports_ready']} | {r['output_error_count_mean']:.1f} | {r['request_errors_mean']:.1f} | {r['guard_failures_mean']:.1f} | {r['total_tokens_mean']:,.0f} | {r['execution_seconds_mean']:.1f} |")
    lines+=['',*('- '+n for n in result['notes'])]
    (folder/'comparison.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return result


def review_app(folder):
    """비교 중 웹에서는 조회와 사람 승인만 허용해 별도 실행·질의로 조건이 바뀌는 것을 막는다."""
    from sai_research_office.api import create_app
    from fastapi.responses import JSONResponse
    folder,manifest,snapshot=open_batch(folder)
    app=create_app(service=service_for(folder,snapshot,manifest['execution_mode']=='mock'))
    @app.middleware('http')
    async def review_only(request,call_next):
        if request.method!='GET' and not (request.method=='POST' and re.fullmatch(r'/api/office/runs/[a-f0-9]+/decisions/(plan|final)',request.url.path)):
            return JSONResponse({'detail':'비교 화면은 조회·사람 승인 전용입니다. 조사는 continue 명령으로 진행하세요.'},status_code=409)
        return await call_next(request)
    return app


def main():
    """실제 호출은 prepare·continue의 명시적 플래그로만 허용한다."""
    parser=argparse.ArgumentParser(description='고정 자료 기반 Office 모델 비교')
    sub=parser.add_subparsers(dest='command',required=True)
    snap=sub.add_parser('snapshot');snap.add_argument('--store',required=True);snap.add_argument('--run-id',required=True);snap.add_argument('--out',required=True)
    prep=sub.add_parser('prepare');prep.add_argument('--snapshot',required=True);prep.add_argument('--out',required=True)
    prep.add_argument('--repeats',type=int,default=1);prep.add_argument('--seed',type=int,default=42)
    prep.add_argument('--models',nargs='+',default=[k+'='+v for k,v in DEFAULT_MODELS.items()])
    prep.add_argument('--mock',action='store_true');prep.add_argument('--allow-api-calls',action='store_true')
    cont=sub.add_parser('continue');cont.add_argument('--batch',required=True);cont.add_argument('--allow-api-calls',action='store_true')
    report=sub.add_parser('report');report.add_argument('--batch',required=True)
    review=sub.add_parser('review');review.add_argument('--batch',required=True);review.add_argument('--port',type=int,default=8031)
    args=parser.parse_args()
    if args.command=='snapshot':
        value=export_snapshot(args.store,args.run_id,args.out);print('스냅샷 저장:',args.out,value['sha256'])
    elif args.command=='prepare':
        models=dict(item.split('=',1) for item in args.models)
        asyncio.run(prepare_batch(args.snapshot,args.out,models,args.repeats,args.seed,args.mock,args.allow_api_calls))
    elif args.command=='continue':asyncio.run(continue_batch(args.batch,args.allow_api_calls))
    elif args.command=='report':summarize(args.batch);print('비교 결과 저장:',args.batch)
    else:
        import uvicorn
        uvicorn.run(review_app(args.batch),host='127.0.0.1',port=args.port)


if __name__=='__main__':main()
