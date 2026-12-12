"""모델별 추론 설정과 최종 답변 공간을 분리하고 응답 종료 원인을 정규화한다."""
import os
import re

POLICY_VERSION = 'provider-generation-v1'


class GenerationConfigurationError(ValueError):
    """지원 범위 또는 추론·답변 예산이 모순된 요청은 전송 전에 중단한다."""


def effective_model(cfg):
    """별칭이 아니라 환경변수까지 반영한 실제 모델 ID로 기능을 판별한다."""
    return (os.getenv(cfg.get('model_env',''),'').strip() or str(cfg.get('model',''))).lower()


def configure(cfg, options, answer_limit, phase='', *, recovery=False, settings=None):
    """지원이 확인된 옵션만 전달한다. 추론 예약은 호출 총량에 포함하며 전체 예산을 늘리지 않는다."""
    settings = settings or {}
    maximum = int(settings.get('max_call_tokens',8192))
    reserve = int(settings.get('reasoning_reserve_tokens',2048))
    if maximum<1 or reserve<0:
        raise GenerationConfigurationError('모델 생성 예산 설정이 잘못되었습니다.')
    options = dict(options)
    provider, model = str(cfg.get('provider','openai')).lower(), effective_model(cfg)
    review = phase.startswith('guard_')
    profile, controls, needs_reserve = 'plain', {}, False
    if provider=='anthropic':
        if re.search(r'claude-(?:fable|mythos)|claude-opus-5[.-]5',model):
            profile, controls, needs_reserve = 'claude_adaptive', {'thinking':{'type':'adaptive'},'reasoning_effort':'low'}, True
        elif 'claude-sonnet-5-5' in model or 'claude-sonnet-5.5' in model:
            profile = 'claude_between_tools'
            controls = {'thinking':{'type':'adaptive' if review else 'between_tools'},'reasoning_effort':'low'}
            needs_reserve = review
        elif (re.search(r'claude-(?:haiku|opus)-5(?:[.-]5)?(?:$|-)',model) or
              re.search(r'claude-(?:opus|sonnet)-4[.-][678]',model)):
            profile = 'claude_controlled'
            controls = {'thinking':{'type':'adaptive' if review else 'disabled'},'reasoning_effort':'low'}
            needs_reserve = review
        elif re.search(r'claude-(?:haiku|opus|sonnet)-4[.-]5',model):
            profile, controls = 'claude_legacy', {'thinking':{'type':'disabled'}}
        else:
            # 기능을 모르는 새 모델에는 disabled나 수동 추론 예산을 추측해 전송하지 않는다.
            profile, needs_reserve = 'anthropic_provider_default', True
    elif provider=='google':
        if re.search(r'gemini-(?:3(?:[.-]\d+)?|4(?:[.-]\d+)?)-',model):
            minimal = any(name in model for name in ('3.5-flash-lite','3.1-flash-lite','3-flash','3.6-flash'))
            profile, needs_reserve = 'gemini_level', True
            controls = {'reasoning_effort':'minimal' if minimal and not review else 'low', 'thinking_budget':None, 'thinking_config':None}
        elif 'gemini-2.5' in model:
            thinking = 1024 if review or 'pro' in model else 0
            profile, needs_reserve = 'gemini_budget', bool(thinking)
            controls = {'thinking_budget':thinking,'reasoning_effort':None,'thinking_config':None}
        else:
            profile, needs_reserve = 'google_provider_default', True
    elif provider=='deepseek':
        extra = {**cfg.get('extra_body',{}), **options.get('extra_body',{})}
        profile = 'deepseek_disabled'
        if model=='deepseek-reasoner':
            profile, needs_reserve = 'deepseek_reasoner', True
            extra.pop('thinking',None)
        else:
            extra['thinking'] = {'type':'disabled'}
        controls = {'extra_body':extra}
    elif provider=='openai' and not cfg.get('base_url') and not cfg.get('base_url_env') and re.match(r'(?:gpt-[56]|o[134])',model):
        profile, needs_reserve = 'openai_reasoning', True
        controls = {'reasoning_effort':'low','reasoning':None}
    options.update(controls)
    # 공급자 옵션은 모델 기본값보다 우선하며 None은 client가 전송 전에 제거한다.
    ceiling = min(maximum, answer_limit + (reserve if needs_reserve else 0))
    if recovery:
        ceiling = min(maximum,max(ceiling*2,4096))
    thinking = options.get('thinking',cfg.get('thinking')) or {}
    manual = thinking.get('budget_tokens',0) if isinstance(thinking,dict) and thinking.get('type')=='enabled' else 0
    if provider=='google':manual = max(0,options.get('thinking_budget',cfg.get('thinking_budget')) or 0)
    if manual:
        if manual+answer_limit>maximum:
            raise GenerationConfigurationError('추론 예산과 최종 답변 공간의 합계가 단일 호출 상한을 초과합니다.')
        ceiling = max(ceiling,manual+answer_limit)
    options['max_tokens'] = ceiling
    if provider=='deepseek':
        options['extra_body']['max_tokens'] = ceiling
    policy = {'version':POLICY_VERSION,'provider':provider,'model':model,'profile':profile,'phase':phase,
        'answer_target_tokens':answer_limit,'reasoning_reserve_tokens':max(0,ceiling-answer_limit),
        'request_max_tokens':ceiling,'max_call_tokens':maximum,'recovery':recovery}
    return options, policy


def response_diagnostics(response):
    """본문·종료 상태·사용량만 검사한다. 숨겨진 추론 내용은 읽거나 로그로 남기지 않는다."""
    from .client import message_text
    meta = getattr(response,'response_metadata',None) or {}
    usage = getattr(response,'usage_metadata',None) or {}
    output = usage.get('output_tokens')
    reasoning = (usage.get('output_token_details') or {}).get('reasoning',0)
    raw_usage = meta.get('token_usage') or meta.get('usage') or {}
    if output is None:output = raw_usage.get('completion_tokens',raw_usage.get('output_tokens'))
    reasoning = reasoning or (raw_usage.get('completion_tokens_details') or {}).get('reasoning_tokens',0)
    finish = meta.get('finish_reason') or meta.get('stop_reason') or ''
    finish = str(getattr(finish,'name',finish)).lower().rsplit('.',1)[-1]
    incomplete = meta.get('incomplete_details') or {}
    limited = finish in ('length','max_tokens','max_output_tokens','max_token','finish_reason.max_tokens') or (
        meta.get('status')=='incomplete' and incomplete.get('reason')=='max_output_tokens')
    text = message_text(response)
    additional = getattr(response,'additional_kwargs',None) or {}
    blocked = finish in ('content_filter','safety','refusal','recitation','blocklist','prohibited_content') or bool(meta.get('refusal') or additional.get('refusal'))
    has_output = bool(text.strip()) or meta.get('structured_output_parsed') is True
    reason = ('blocked' if blocked else 'output_limit' if limited else 'reasoning_only' if not has_output and reasoning
              else 'empty_response' if not has_output else 'ok')
    return {'reason':reason,'finish_reason':finish,'output_tokens':output,'reasoning_tokens':reasoning,
            'text_chars':len(text),'retryable':reason in ('output_limit','reasoning_only','empty_response')}
