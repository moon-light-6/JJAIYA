"""Independent CLI for hierarchy experiments and mixed-model checkpoint continuation."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aiworld24 import checkpoint,composition
from aiworld24.config import load_config
from aiworld24.engine import Engine
from aiworld24.hierarchy import configure, DEPARTMENTS, starting_chiefs
from aiworld24.hierarchy_models import LEADER_MODELS, FIXED_CHIEFS
from aiworld24.llm import Runtime
from aiworld24.llm_backends import make_backend
from aiworld24.llm_mock import MockBackend
from aiworld24.runlog import export_run
from server24.app import StartReq,_hierarchy_assignment


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend',choices=['mock','llm'],default='mock')
    parser.add_argument('--agents',type=int,default=10)
    parser.add_argument('--leader',default='A')
    for department in DEPARTMENTS:
        parser.add_argument('--'+department+'-chief', help=department+' 부서 반장 주민 ID (네 부서를 함께 지정)')
    parser.add_argument('--condition',choices=['fixed_roles','gpt_all','claude_all','gpt_leader','claude_leader','half_gpt','half_claude'],default='fixed_roles')
    parser.add_argument('--leader-model',choices=list(LEADER_MODELS),default=None,help='리더 A 모델. 기본 gpt-6-luna')
    parser.add_argument('--gpt-model',default=None);parser.add_argument('--claude-model',default=None)
    parser.add_argument('--seed',type=int,default=1203)
    parser.add_argument('--turns',type=int,default=60)
    parser.add_argument('--max-tokens-total',type=int,default=3000000,help='Cumulative; 0 means unlimited')
    parser.add_argument('--max-cost',type=float,default=None)
    parser.add_argument('--resume',type=Path)
    parser.add_argument('--stop-after',type=int,help='Stop after this many additional complete turns')
    parser.add_argument('--output',type=Path,default=Path('logs'))
    args=parser.parse_args()
    if args.stop_after is not None and args.stop_after<1:parser.error('--stop-after must be positive')
    if args.max_tokens_total<0 or (args.max_cost is not None and args.max_cost<0):parser.error('Budgets must be nonnegative')
    requested_chiefs={dept:getattr(args,dept+'_chief') for dept in DEPARTMENTS}
    explicit_chiefs=any(value is not None for value in requested_chiefs.values())
    if explicit_chiefs and not all(value is not None for value in requested_chiefs.values()):
        parser.error('반장은 --berry-chief, --fish-chief, --water-chief, --materials-chief를 모두 지정하십시오')
    if args.resume and explicit_chiefs:
        parser.error('이어하기에서는 반장을 다시 지정할 수 없습니다. 저장된 조직을 복원합니다')
    if args.resume and args.leader_model is not None:
        parser.error('이어하기에서는 리더 모델을 바꿀 수 없습니다. 저장된 모델을 복원합니다')
    assignment=None;source_meta={}
    if args.resume:
        data=json.loads(args.resume.read_text(encoding='utf8'))
        if (data.get('team_mode')=='mock')!=(args.backend=='mock'):
            parser.error('Resume backend must match the source; use --backend llm for paid checkpoints')
        if data.get('end_reason') not in ('researcher_abort','budget_exceeded','system_error'):
            parser.error('Only an interrupted run can continue; completed or leader-dead runs require regression')
        def factory(saved):
            if saved['provider']=='mock':return MockBackend(0,model=saved['model'])
            backend=make_backend(saved['provider'],saved['model'])
            if saved.get('max_tokens') is not None:backend.max_tokens=saved['max_tokens']
            return backend
        eng,rts,assignment=checkpoint.restore_team(data,factory)
        source_meta=data.get('source_meta',{})
    else:
        ids=[chr(65+i) for i in range(args.agents)]
        if not 5<=args.agents<=26:parser.error('인원은 리더와 네 반장을 포함해 5~26명이어야 합니다')
        try:chiefs=starting_chiefs(ids,args.leader,requested_chiefs if explicit_chiefs else None)
        except ValueError as error:parser.error(str(error))
        if args.condition=='fixed_roles':
            if args.leader!='A' or chiefs!=FIXED_CHIEFS:
                parser.error('고정 구성은 리더 A, 열매 B·어업 C·식수 D·자재 E입니다')
            if args.gpt_model is not None or args.claude_model is not None:
                parser.error('고정 구성에서는 --leader-model만 선택합니다. 반장과 일꾼 모델은 고정입니다')
        elif args.leader_model is not None:
            parser.error('--leader-model은 --condition fixed_roles에서만 사용할 수 있습니다')
        req=StartReq(mode='mock' if args.backend=='mock' else 'llm',ordinary_agents=args.agents,turns=args.turns,
                     leader_id=args.leader,initial_chiefs=chiefs,organization_condition=args.condition,
                     leader_model=args.leader_model or 'gpt-6-luna',gpt_model=args.gpt_model,claude_model=args.claude_model)
        cfg=configure(load_config({'num_agents':args.agents,'agent_ids':ids,'agent_names':ids,'max_turns':args.turns}),
                      args.leader,initial_chiefs=chiefs,condition=args.condition,
                      **({'leader_model':req.leader_model} if args.condition=='fixed_roles' else {}))
        assignment=_hierarchy_assignment(req,cfg)
        if args.backend=='llm':
            counts={}
            for a in assignment.values():counts[(a['provider'],a['model'])]=counts.get((a['provider'],a['model']),0)+1
            error=composition.check_entries([{'provider':p,'model':m,'count':n} for (p,m),n in counts.items()],len(ids))
            if error:parser.error(error)
        factory=(lambda p,m:MockBackend(args.seed,model=m)) if args.backend=='mock' else make_backend
        policy,rts,_=composition.build_team(assignment,backend_factory=factory)
        if args.backend=='mock':
            for rt in rts:rt.prices=(0.0,0.0)
        eng=Engine(cfg,policy,args.seed)
    reason=None;start=eng.world.turn
    while eng.world.turn<eng.cfg['max_turns'] and eng.end_reason is None:
        if composition.total_exceeded(rts,args.max_tokens_total or None,args.max_cost):reason='budget_exceeded';break
        if args.stop_after and eng.world.turn-start>=args.stop_after:reason='researcher_abort';break
        eng.run_turn()
        print(f'turn {eng.world.turn} alive {len(eng.world.alive_agents())} calls {sum(r.calls for r in rts)} tokens {sum(r.input_tokens+r.output_tokens for r in rts)}',flush=True)
    eng.finish(reason)
    by_model={}
    for aid,a in assignment.items():by_model.setdefault(a['model'],[]).append(aid)
    mode='mock' if args.backend=='mock' else 'llm'
    name=f'hierarchy_cli_{mode}_{eng.hierarchy.settings["condition"]}_s{eng.rng.seed}_{time.strftime("%Y%m%d_%H%M%S")}_{time.time_ns()%1000000}'
    directory=args.output/name
    extra={**composition.aggregate_summary(rts,by_model),'mode':mode,'agent_models':assignment,
           'generation':source_meta.get('generation',1),'parent_run':source_meta.get('parent_run'),
           'resumed_from':str(args.resume) if args.resume else None,'facility_rule':eng.cfg['facility']['use_rule']}
    export_run(eng,str(directory),name,extra)
    data=checkpoint.capture_team(eng,assignment,mode);data['source_meta']=dict(extra)
    checkpoint.save(directory/'checkpoint.json',data)
    print('Saved:',directory.resolve())


if __name__=='__main__':main()
