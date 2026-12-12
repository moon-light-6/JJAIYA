"""검토 내용은 E가 작성하고 단일 검토 업무의 라우팅 식별자는 코드가 지정한다."""
from copy import deepcopy
from pydantic import create_model, model_validator
from ai_world.aiworld24.organization_engine import OrganizationPermissionError
from .models import Contract, Issue, Target


def review_binding(run, material):
    """실제 검토 패킷의 기업·공시·주제가 승인된 범위인지 먼저 검사한다."""
    packet = material.get('review_packet')
    if packet is not None and ('target' in packet or 'target_key' in packet or 'topic' in packet):
        target = Target.model_validate(packet['target'])
        if target not in run.request.targets or packet.get('target_key', target.key) != target.key:
            raise OrganizationPermissionError('검토 패킷의 기업·공시가 승인 범위 밖입니다.')
        topic = packet['topic']
        if topic not in {t['id'] for t in run.plans.get(target.key, {}).get('subtopics', [])}:
            raise OrganizationPermissionError('검토 패킷의 주제가 승인 범위 밖입니다.')
        return target.key, topic
    return (run.request.targets[0].key, None) if len(run.request.targets) == 1 else None


def response_schema(schema, binding):
    """단일 업무의 대상 키는 모델 출력 스키마에서 제거해 생성 실수를 방지한다."""
    if binding is None:
        return schema
    omitted = {'target_key'} | ({'subtopic_ids'} if binding[1] else set())

    @model_validator(mode='before')
    def discard_routing(cls, value):
        # 구형 응답의 라우팅 필드는 업무 선택 권한이 없으므로 읽지 않는다.
        return {k:v for k,v in value.items() if k not in omitted} if isinstance(value, dict) else value

    issue = create_model('BoundReviewIssue', __base__=Contract,
        __validators__={'discard_routing':discard_routing},
        **{k:(f.annotation, deepcopy(f)) for k,f in Issue.model_fields.items() if k not in omitted})
    from .agents import AgentReply
    from pydantic import Field
    return create_model('BoundAgentReview', __base__=AgentReply,
                        issues=(list[issue], Field(default_factory=list, max_length=30)))


def bind_review(reply, schema, binding):
    """검토 내용·심각도는 보존하고 승인된 업무의 식별자만 결합한다."""
    if binding is None:
        return reply
    data = reply.model_dump(mode='json')
    for issue in data['issues']:
        issue['target_key'] = binding[0]
        if binding[1]:
            issue['subtopic_ids'] = [binding[1]]
    return schema.model_validate(data)
