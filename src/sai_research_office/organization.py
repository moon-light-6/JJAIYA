"""사람 총괄과 다섯 AI의 역할·권한을 정의한다."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_IDS = 'BCDEF'
DEPARTMENTS = {
    'planning': ('B', [], '계획수립'),
    'research': ('C', ['D'], '재무·문서 조사'),
    'verification': ('E', [], '독립 검증'),
    'writing': ('F', [], '보고서 작성'),
}

def organization() -> dict:
    """AI 수와 승인 주체를 고정하고 새 실행의 조직 버전을 기록한다."""
    return {'name': 'SAI Research Office', 'version': 'five_ai_v5',
            'human_manager': 'A', 'ai_agent_count': 5,
            'departments': {key: {'leader': leader, 'members': members, 'name': name}
                            for key, (leader, members, name) in DEPARTMENTS.items()},
            'execution': 'event_driven', 'agent_execution': 'ai_world_hierarchy',
            'engine': 'ai_world.aiworld24.organization_engine.OrganizationEngine',
            'approval_authority': 'human_only'}
