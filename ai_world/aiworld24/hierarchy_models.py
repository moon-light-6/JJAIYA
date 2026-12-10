"""수직사회 고정 주민·모델 배정. 공급자와 모델을 별도로 기록한다."""
LEADER_MODELS = {
    'gpt-6-luna': 'openai',
    'claude-haiku-5-5': 'anthropic',
    'gemini-3.1-flash-lite': 'google',
    'deepseek-flash': 'deepseek',
}
FIXED_LEADER = 'A'
FIXED_CHIEFS = {'berry': 'B', 'fish': 'C', 'water': 'D', 'materials': 'E'}
CHIEF_MODELS = dict(zip('BCDE', LEADER_MODELS))
WORKER_MODEL = 'gpt-6-luna'


def fixed_assignment(ids, leader_model, chief_models=None, worker_model=None):
    """리더 A와 초기 반장 B~E는 고정. 리더·반장(B~E 각각)·일꾼의 모델은 네 모델 중에서 고른다(생략하면 기본 모델)."""
    chosen = {**CHIEF_MODELS, **(chief_models or {})}
    worker = worker_model or WORKER_MODEL
    picked = [leader_model, worker, *chosen.values()]
    if any(m not in LEADER_MODELS for m in picked) or set(chosen) != set(CHIEF_MODELS):
        raise ValueError('리더·반장·일꾼 모델은 지정된 GPT·Claude·Gemini·DeepSeek 네 모델 중에서 선택하십시오')
    if len(ids) < 5 or not set('ABCDE').issubset(ids):
        raise ValueError('고정 구성에는 리더 A와 반장 B·C·D·E가 필요합니다')
    result = {}
    for index, aid in enumerate(ids):
        model = leader_model if aid == 'A' else chosen.get(aid, worker)
        result[aid] = {'slot': chr(65+index), 'provider': LEADER_MODELS[model], 'model': model, 'spec': model}
    return result
