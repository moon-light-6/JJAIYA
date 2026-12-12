"""회의용 JSON과 보고서 본문을 분리하고 확인된 포장 형식만 결정론적으로 해제한다."""
import json
import re


class ReportBodyError(ValueError):
    """본문과 제어 데이터가 섞였거나 내용 보존을 확인할 수 없는 응답이다."""


def format_problems(text):
    """회의·작성 프로토콜을 최종 본문으로 승인하지 않는다."""
    problems=[]
    if re.search(r'```\s*json\b',text,re.I) or (
            '{' in text and re.search(r'"(?:section_body|section_text|agent_id|speech|evidence_ids)"\s*:',text)):
        problems.append('보고서 본문에 JSON 응답 포장이 남아 있습니다')
    if re.match(r'^\s*[{\[]',text):
        try:
            if isinstance(json.loads(text), (dict,list)):
                problems.append('보고서 본문 대신 JSON을 반환했습니다')
        except ValueError:pass
    return list(dict.fromkeys(problems))


def normalize_section(text, title, allowed_ids=None):
    """실제 관측된 section_body/section_text 포장만 해제하고 한계·인용을 보존한다."""
    text=text.strip()
    fence=re.fullmatch(r'```(?:json)?\s*\n?([\s\S]*?)\n?```',text,re.I)
    candidate=fence[1].strip() if fence else text
    if not candidate.startswith('{'):
        if format_problems(text):raise ReportBodyError('해제할 수 없는 보고서 JSON 형식입니다')
        return text
    try:data=json.loads(candidate)
    except ValueError as exc:raise ReportBodyError('보고서 JSON이 완성되지 않았습니다') from exc
    known={'section_body','section_text','section','section_title','agent_id','phase',
           'evidence_ids','limitations','uncertain_points','needs_human_review'}
    if not isinstance(data,dict) or set(data)-known:
        raise ReportBodyError('회의용 응답 또는 알 수 없는 필드가 포함된 보고서입니다')
    bodies=[data[k] for k in ('section_body','section_text') if k in data]
    if not bodies or any(not isinstance(b,str) or not b.strip() for b in bodies) or len(set(bodies))!=1:
        raise ReportBodyError('단일 보고서 본문을 확정하지 못했습니다')
    if any(data[k]!=title for k in ('section','section_title') if k in data):
        raise ReportBodyError('보고서 절 제목이 요청과 다릅니다')
    if data.get('agent_id','F')!='F' or data.get('phase','write_report')!='write_report':
        raise ReportBodyError('회의·검토 응답을 보고서 본문으로 사용할 수 없습니다')
    ids=data.get('evidence_ids',[])
    if not isinstance(ids,list) or any(not isinstance(i,str) for i in ids):
        raise ReportBodyError('보고서 출처 형식이 잘못되었습니다')
    if allowed_ids is not None and set(ids)-set(allowed_ids):
        raise ReportBodyError('입력에 없는 보고서 출처입니다')
    body=bodies[0].strip()
    for key,label in (('limitations','확인하지 못한 내용'),('uncertain_points','추가 확인이 필요한 내용')):
        notes=data.get(key,[])
        if isinstance(notes,str):notes=[notes]
        if not isinstance(notes,list) or any(not isinstance(n,str) for n in notes):
            raise ReportBodyError('보고서 한계·불확실성 형식이 잘못되었습니다')
        notes=list(dict.fromkeys(n.strip() for n in notes if n.strip() and n.strip() not in body))
        if notes:body+='\n\n'+label+':\n'+'\n'.join('- '+n for n in notes)
    missing=[i for i in dict.fromkeys(ids) if not re.search(r'\[[^\]]*(?<!\w)'+re.escape(i)+r'(?!\w)[^\]]*\]',body)]
    if missing:body+='\n\n관련 원문: '+' '.join('['+i+']' for i in missing)
    if data.get('needs_human_review') is True:body+='\n\n해석은 사람의 확인이 필요합니다.'
    elif data.get('needs_human_review') not in (None,False):raise ReportBodyError('사람 확인 여부 형식이 잘못되었습니다')
    if format_problems(body):raise ReportBodyError('본문 내부에도 JSON 응답 포장이 남아 있습니다')
    return body
