"""실제 회의 발언은 유지하고 전달 자료와 출력량을 업무별로 제한한다."""
import hashlib
import json


def output_contract(phase):
    """회의는 짧은 발언, 검토는 구조화 오류, 작성은 본문으로 구분한다."""
    if phase=='write_report':
        return {'format':'markdown_section','max_tokens':3072,
                'rule':'작성 도구가 요청한 절의 본문만 한국어 마크다운 문장으로 출력한다. 회의용 speech/questions/evidence_ids JSON, agent_id/phase 메타데이터, JSON 코드블록을 쓰지 않는다. 출처는 본문의 [S번호]로 표시하고 한계는 본문 문장으로 보존한다.'}
    if phase in ('meeting','meeting_summary','meeting_reply'):
        return {'speech_chars':700,'max_tokens':1024,
                'rule':'이미 공유된 수치·역할 소개·전체 조사 내용을 반복하지 않는다. 새 결과·이견·결정할 안건만 3문장 이내로 말한다. 질문은 실제 미해결 안건만 제시한다.'}
    if phase in ('research_report','writing_report'):
        return {'speech_chars':900,'max_tokens':1536,
                'rule':'저장된 산출물을 다시 작성하지 않는다. 완료한 업무, 남은 한계, 필요한 결정만 짧게 보고한다.'}
    if phase.startswith('guard_') or phase=='meeting_research_recommendations':
        return {'speech_chars':900,'max_tokens':4096,
                'rule':'speech는 검토 범위와 결론만 요약한다. 오류 상세는 issues에 한 번만 기재하고 동일 문제를 반복하지 않는다. 원문 검토와 수치 이의 제기 형식은 유지한다.'}
    return {'speech_chars':2400,'max_tokens':4096,'rule':'해당 업무의 산출물만 작성한다.'}


def finding_digest(finding):
    """문구뿐 아니라 수치·출처·한계가 바뀌어도 새 업무 결과로 식별한다."""
    return hashlib.sha256(json.dumps(finding,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()


def meeting_packet(run, aid, value):
    """전체 장부 대신 변경된 주제·역할별 안건을 제공한다. 실제 자료는 실행에 보존한다."""
    from .context_material import compact_issue, short_text
    wrapped = value.get('material') if isinstance(value.get('material'),dict) else value
    prior = next((m.get('finding_fingerprints',{}) for m in reversed(run.meetings)
                  if m.get('revision')==run.revision and m.get('finding_fingerprints')), {})
    changed, unchanged = {}, []
    for key, findings in run.findings.items():
        for finding in findings:
            identifier = key+':'+finding['subtopic_id']
            if prior.get(identifier)==finding_digest(finding):
                unchanged.append(identifier)
                continue
            changed.setdefault(key,[]).append({'subtopic_id':finding['subtopic_id'],
                'status':finding.get('status'),'summary':short_text(finding.get('summary',''),600),
                'evidence_ids':finding.get('evidence_ids',[]),'limitations':finding.get('limitations',[])})
    issues = []
    for issue in run.verification.issues if run.verification else []:
        item = compact_issue(issue.model_dump(mode='json'))
        # 긴 원문 인용은 회의마다 복사하지 않는다. 상세 위치·문장은 Guard 검토와 실행 기록에 남는다.
        item.pop('location',None)
        item['issue_ref'] = 'I'+hashlib.sha256(issue.model_dump_json().encode()).hexdigest()[:16]
        if issue.severity!='blocking' and len(item.get('detail',''))>300:
            item.pop('detail',None)
            item['detail_available_in'] = 'verification.issues'
        if item not in issues:issues.append(item)
    packet = {'changed_findings':changed,'unchanged_topics':unchanged,'current_issues':issues,
        'fact_register':{key:{'count':len(facts),'ids':[f['id'] for f in facts]} for key,facts in run.fact_ledger.items()},
        'agenda':{'B':'범위·업무 조정','C':'수치 오류·계산 기준','D':'근거의 누락·설명','E':'검증 결과·미해결 이견','F':'보고서 구성·보완'}[aid],
        'rule':'변경 사항과 결정할 문제만 논의한다. 발언은 근거 검증을 대신하지 않으며 전체 원문 검토는 E의 별도 업무다.'}
    packet['plans'] = {key:{'company':p.get('company'),'years':p.get('years'),'scope':p.get('scope'),
        'objective':p.get('objective'),'topics':[{'id':s['id'],'title':s.get('title')} for s in p.get('subtopics',[])]}
        for key,p in run.plans.items()}
    for name in ('question','human_question','response_validation_feedback'):
        if name in value or name in wrapped:packet[name]=value.get(name,wrapped.get(name))
    packet['transcript'] = [{k:r.get(k) for k in ('agent_id','speech','questions','evidence_ids')}
                            for r in value.get('transcript',[])[-5:]]
    return packet
