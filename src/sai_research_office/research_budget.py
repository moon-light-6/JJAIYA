"""남은 설명 조사는 검색·E 검토·작성 비용을 함께 예상한 뒤 허용한다."""
import math

from .models import Issue
from .retry_policy import pending_question, selected_for_kind


def estimated_call(usage, role, output, default_input=4096):
    """관측된 평균 입력에 35% 여유와 출력 상한을 더한다. 비용 확정값은 아니다."""
    row = usage.get('by_role',{}).get(role,{})
    inputs = row.get('input_tokens',0)/row['calls'] if row.get('calls') else default_input
    return math.ceil(inputs*1.35)+output


def admit_additional_research(run, budget, selected):
    """필수 주제를 먼저 판단하고 가능한 선택 주제만 허용한다. 예산을 재배분하지 않는다."""
    if not selected or run.request.mode!='live' or not getattr(budget,'supports_reservations',False):
        return {'admitted':selected,'deferred':[],'estimates':{}}
    usage = budget.summary()
    room = budget.work_headroom()
    available = dict(room['agents'])
    sections = sum(len(p.get('subtopics',[])) for p in run.plans.values())
    # 최종 수치 추출·의미 검토는 E의 기존 보호분을 그대로 사용한다.
    # F의 절 작성과 후속 회의 최소 발언 비용도 추가 조사에 앞서 계산한다.
    baseline = {a:estimated_call(usage,a+'.office_agent',4096) for a in 'BCDEF'}
    baseline['B'] *= 2  # 회의 취합과 권고
    baseline['D'] *= 2  # 조사 보고와 회의
    baseline['F'] += max(1,sections)*estimated_call(usage,'F.writer',3072)
    pool = room.get('pool',0)
    # 실제 이체하지 않는 예측용 분배다. 모든 담당자가 같은 예비분을 중복 사용하지 않게 차감한다.
    for a,n in baseline.items():
        shortfall = max(0,n-available[a])
        if shortfall<=pool:
            pool -= shortfall
            available[a] += shortfall
        available[a] -= n
    baseline_short = next((a for a,n in available.items() if n<0),None)
    total = room['total']-sum(baseline.values())
    calls = room['calls']
    if calls is not None:
        calls -= 8+run.request.meeting_followups+max(1,sections)*2+len(run.request.targets)+1
    entries = [(key,topic) for key,topics in selected.items() for topic in dict.fromkeys(topics)]
    def mandatory(key,topic):
        """명시한 필수 주제와 이미 알려진 차단 오류는 선택 설명으로 낮추지 않는다."""
        return topic in run.request.required_research_topics or any(
            i.severity=='blocking' and (not i.target_key or i.target_key==key) and
            (not i.subtopic_ids or topic in i.subtopic_ids)
            for i in (run.verification.issues if run.verification else []))
    entries.sort(key=lambda x:not mandatory(*x))
    admitted,deferred,estimates = {},[],{}
    for key,topic in entries:
        finding = next((f for f in run.findings.get(key,[]) if f['subtopic_id']==topic),{})
        questions = [q for q in finding.get('question_results',[]) if pending_question(q)]
        count = min(run.request.questions_per_topic,len(questions)) or 1
        rounds = run.request.loop_rounds
        costs = {'D':count*(rounds*estimated_call(usage,'D.loop_evaluator',2048)+
                           estimated_call(usage,'D.loop_findings',2048)),
                 'E':estimated_call(usage,'E.office_agent',4096)+count*estimated_call(usage,'E.claim_extractor',4096)}
        if selected_for_kind(run,{key:[topic]},'numeric'):
            costs['C'] = estimated_call(usage,'C.office_agent',4096)
        needed_calls = count*(rounds+2)+1+('C' in costs)
        shortfalls = {a:max(0,n-available[a]) for a,n in costs.items()}
        short = baseline_short or (next((a for a,n in shortfalls.items() if n),None) if sum(shortfalls.values())>pool else None)
        reason = (f'{short}의 추가 업무·후속 검토 예산 부족' if short else
                  '작성·최종 검증을 남긴 전체 예산 부족' if sum(costs.values())>total else
                  '작성·최종 검증을 남긴 호출 횟수 부족' if calls is not None and needed_calls>calls else '')
        estimates[key+':'+topic] = {'tokens':costs,'calls':needed_calls}
        if reason:
            deferred.append({'target_key':key,'subtopic_id':topic,'reason':reason,
                'budget_agent':short or 'E','required':mandatory(key,topic)})
            continue
        admitted.setdefault(key,[]).append(topic)
        for a,n in costs.items():
            pool -= shortfalls[a]
            available[a] += shortfalls[a]-n
        total -= sum(costs.values())
        if calls is not None:calls -= needed_calls
    return {'admitted':admitted,'deferred':deferred,'estimates':estimates,'headroom':room}


def deferred_issues(run):
    """예산 때문에 수행하지 않은 설명을 완료로 꾸미지 않고 최신 검증에 다시 표시한다."""
    issues = []
    seen = set()
    for entry in run.research_deferrals:
        if entry.get('revision')!=run.revision:continue
        key,topic = entry['target_key'],entry['subtopic_id']
        if (key,topic) in seen:continue
        seen.add((key,topic))
        finding = next((f for f in run.findings.get(key,[]) if f['subtopic_id']==topic),{})
        documents = [q for q in finding.get('question_results',[]) if q.get('task_kind')!='numeric']
        if documents and all(q.get('status')=='draft' for q in documents):continue
        issues.append(Issue(code='additional_research_deferred',category='missing_data',target_key=key,
            subtopic_ids=[topic],detail=f"추가 설명 조사를 보류했습니다: {entry['reason']}. 기존 근거와 미완료 상태를 유지합니다.",
            retryable=False,responsible_agents=['D']))
    return issues
