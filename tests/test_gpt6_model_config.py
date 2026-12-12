"""GPT 역할과 이전 모델 키 모두 GPT-6 Luna로 연결되는지 무과금으로 검사한다."""
from fin_research.llm.client import get_chat_model,load_model_config
from sai_research_office.agents import AgentRuntime
from sai_research_office.models import OfficeRun,OfficeRequest


def test_all_gpt_aliases_use_luna_and_drop_temperature(monkeypatch):
    """기존 large·small 명시 호출도 GPT-4로 돌아가지 않으며 지원하지 않는 옵션을 제외한다."""
    monkeypatch.setenv('OPENAI_API_KEY','test-only')
    for key in ('large','small','gpt6'):
        assert load_model_config()['models'][key]['model']=='gpt-6-luna'
        model=get_chat_model(key,temperature=.3)
        assert model.model_name=='gpt-6-luna' and model.temperature is None


def test_all_five_agents_default_to_gpt6_and_keep_explicit_provider_choices():
    """GPT 선택을 역할에 따라 나누지 않으며 다른 공급자의 명시 배정은 유지한다."""
    request=OfficeRequest(request='합성 조사',targets=[dict(company='합성기업',corp_code='99999999',
        fiscal_year=2025,rcept_no='20260101000000')])
    runtime=AgentRuntime(OfficeRun(request=request),lambda *args,**kwargs:None)
    assert {runtime.model_key(a) for a in 'BCDEF'}=={'gpt6'}
    runtime.run.request.agent_models['D']='claude'
    assert runtime.model_key('D')=='claude'
