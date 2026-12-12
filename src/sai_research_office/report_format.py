"""형식만 보완할 때 원문·조사·미변경 절을 재생성하지 않는다."""
import hashlib
import json
import re
from fin_research.research.report_output import normalize_section,format_problems,ReportBodyError


def is_format_issue(issue):
    """형식 코드와 수치 검토를 구분한다. 숫자 오류를 형식 문제로 낮추지 않는다."""
    issue=issue if isinstance(issue,dict) else issue.model_dump(mode='json')
    return issue.get('code') in ('format_error','report_format_error','writer_format_error') and (
        issue.get('check_kind')!='numeric' and not issue.get('numeric_check'))


def affected_sections(text, issues, outline):
    """실제 JSON이 있는 절을 우선하고, 없으면 승인된 제목·주제 범위만 사용한다."""
    from .report_parts import sections,heading
    malformed={heading(part) for part in sections(text) if format_problems(part)}
    available={s.title for s in outline.sections}
    if malformed & available:return malformed & available
    selected=set()
    for issue in issues:
        named={title for title in available if title in issue.location}
        if named:selected.update(named)
        elif issue.subtopic_ids:
            selected.update(s.title for s in outline.sections if set(s.subtopic_ids)&set(issue.subtopic_ids))
        else:selected.update(available)
    return selected


def normalize_report(text, allowed_ids):
    """절 안의 명확한 JSON 포장만 교체한다. 그 밖의 바이트와 절은 그대로 보존한다."""
    edits=[]
    fences=list(re.finditer(r'(?m)^```(?:json)?[^\S\r\n]*\r?\n[\s\S]*?^```[^\S\r\n]*$',text))
    candidates=[(m.start(),m.end()) for m in fences]
    for match in re.finditer(r'(?m)^[ \t]*\{',text):
        if any(start<=match.start()<end for start,end in candidates):continue
        start=text.index('{',match.start(),match.end())
        try:_,length=json.JSONDecoder().raw_decode(text[start:])
        except ValueError as exc:raise ReportBodyError('보고서 JSON을 안전하게 해제할 수 없습니다') from exc
        candidates.append((start,start+length))
    for start,end in sorted(candidates):
        titles=list(re.finditer(r'(?m)^##\s+(.+)$',text[:start]))
        if not titles:raise ReportBodyError('JSON 본문의 소속 절을 확인하지 못했습니다')
        title=titles[-1][1].strip()
        new=normalize_section(text[start:end],title,allowed_ids)
        if new!=text[start:end]:edits.append((start,end,new,title))
    result=text
    for start,end,new,_ in reversed(edits):result=result[:start]+new+result[end:]
    if format_problems(result):raise ReportBodyError('정리되지 않은 JSON 응답 포장이 남았습니다')
    return result,list(dict.fromkeys(title for _,_,_,title in edits))


def repair_format_only(run, emit):
    """Guard 재시도에서 형식만 고친 뒤 E가 다시 검사하게 한다. 기존 오류는 지우지 않는다."""
    blockers=[i for i in run.verification.issues if i.severity=='blocking'] if run.verification else []
    if not run.drafts or not blockers or not all(is_format_issue(i) for i in blockers):return False
    # JSON 외의 형식 문제는 기존 작성 경로에서 해당 절을 보완한다.
    if not all('json' in (i.detail+' '+i.subject).lower() for i in blockers):return False
    revised={};records=[]
    try:
        for key,original in run.drafts.items():
            ids={e['evidence_id'] for e in run.evidences.get(key,[])}
            ids|={key+'.'+i for i in list(ids)}
            revised[key],titles=normalize_report(original,ids)
            records.append({'target_key':key,'sections':titles,
                'before_hash':hashlib.sha256(original.encode()).hexdigest(),
                'after_hash':hashlib.sha256(revised[key].encode()).hexdigest(),
                'status':'repaired' if revised[key]!=original else 'already_clean'})
    except ReportBodyError:
        return False  # 모호한 필드나 미등록 출처는 부분 수정하지 않고 기존 작성·검증 경로로 보낸다.
    # 형식 오류가 있었던 주제의 E 검토만 다시 요청한다. 최종 전체 검토는 항상 별도로 수행된다.
    invalidated=[]
    for key,cached in list(run.verification_cache.items()):
        if not key.startswith('semantic:') or not key.endswith(':guard_report'):continue
        cached_issues=cached.get('review',{}).get('issues',[])
        target_topic=key[len('semantic:'):-len(':guard_report')]
        target,topic=target_topic.rsplit(':',1)
        if any(is_format_issue(i) for i in cached_issues) or any(
            (not i.target_key or i.target_key==target) and topic in i.subtopic_ids for i in blockers):
            del run.verification_cache[key];invalidated.append(target_topic)
    run.drafts=revised
    record={'revision':run.revision,'records':records,'invalidated_reviews':invalidated,
            'method':'deterministic_json_unwrap','e_review_required':True}
    run.report_format_repairs.append(record)
    emit('report_format_repaired',**{k:v for k,v in record.items() if k!='revision'})
    return True
