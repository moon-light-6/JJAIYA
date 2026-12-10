"""섬과 사무실이 공유하는 보고·취합·질의·권한 실행 엔진.

생존 자원·턴·LLM 공급자에는 의존하지 않는다. 상위 총괄의 결정은 호출자가
전달하며 사람 총괄을 모델로 대체하거나 시스템이 발언을 만들어내지 않는다.
"""
from __future__ import annotations

from copy import deepcopy


class OrganizationPermissionError(ValueError):
    """조직 외 구성원·부서 권한·총괄의 AI 대행을 거부한다."""


class ReportExchange:
    """기존 Hierarchy.collect의 구성원 보고와 부서장 취합 순서를 공통화한다."""
    def __init__(self, chiefs: dict[str, str], departments: dict[str, str], manager: str):
        """상위 총괄과 부서장·구성원 소속을 검증한다."""
        self.manager = manager
        self.chiefs = dict(chiefs)
        self.departments = dict(departments)
        if manager in self.chiefs.values() or len(set(self.chiefs.values())) != len(self.chiefs):
            raise OrganizationPermissionError('총괄과 부서장은 서로 달라야 합니다.')
        if any(dept not in self.chiefs for dept in self.departments.values()):
            raise OrganizationPermissionError('존재하지 않는 부서입니다.')

    def members(self, department: str) -> list[str]:
        """부서장과 총괄을 제외한 실제 실무 구성원을 돌려준다."""
        return [aid for aid, dept in self.departments.items()
                if dept == department and aid != self.manager and aid not in self.chiefs.values()]

    def collect_sync(self, ask_worker, ask_chief) -> dict:
        """기존 섬 실행의 동기 보고·취합 동작을 그대로 보존한다."""
        reports = {}
        for aid, department in self.departments.items():
            if aid != self.manager and aid not in self.chiefs.values():
                reports[aid] = ask_worker(aid, department)
        for department, chief in self.chiefs.items():
            own = {aid: reports[aid] for aid in self.members(department) if aid in reports}
            reports[chief] = ask_chief(chief, department, own)
        return reports

    async def collect(self, ask_worker, ask_chief) -> dict:
        """사무실의 실제 비동기 AI 발언을 구성원부터 부서장 순으로 취합한다."""
        reports = {}
        for aid, department in self.departments.items():
            if aid != self.manager and aid not in self.chiefs.values():
                reports[aid] = await ask_worker(aid, department)
        for department, chief in self.chiefs.items():
            own = {aid: reports[aid] for aid in self.members(department) if aid in reports}
            reports[chief] = await ask_chief(chief, department, own)
        return reports

    def validate_assignments(self, department: str, assignments: list[dict], expected_ids: list[str]) -> None:
        """부서장 배정이 승인 범위 안의 업무를 중복·누락 없이 맡기는지 검사한다."""
        actual = [a['task_id'] for a in assignments]
        if len(actual) != len(set(actual)) or set(actual) != set(expected_ids):
            raise OrganizationPermissionError('업무 배정에 중복·누락 또는 승인 범위 밖 업무가 있습니다.')
        if any(a['worker'] not in self.members(department) for a in assignments):
            raise OrganizationPermissionError('다른 부서 구성원 또는 사람 총괄에게 AI 업무를 배정할 수 없습니다.')


class OrganizationEngine(ReportExchange):
    """보고 엔진에 실제 회의 발언·제한된 질의와 업무 상태 전이를 연결한다."""
    def __init__(self, chiefs, departments, manager, state: dict, emit):
        """저장된 구성원 상태를 재사용하며 새로운 고정 턴을 만들지 않는다."""
        super().__init__(chiefs, departments, manager)
        self.state, self.emit = state, emit
        for aid in self.departments:
            self.state.setdefault(aid, {'status': 'standby', 'completed_tasks': 0, 'memory': []})

    async def meeting(self, meeting_id: str, ask, material: dict, max_followups: int = 4) -> list[dict]:
        """전체 구성원이 실제로 발언하고 지정된 수신자에게 제한된 후속 질문을 전달한다."""
        transcript = []
        async def worker(aid, department):
            reply = await ask(aid, 'meeting', {'meeting_id': meeting_id, 'material': material,
                                               'transcript': deepcopy(transcript[-12:])})
            transcript.append({'agent_id': aid, **reply})
            return reply
        async def chief(aid, department, reports):
            reply = await ask(aid, 'meeting_summary', {'meeting_id': meeting_id, 'material': material,
                    'worker_reports': reports, 'transcript': deepcopy(transcript[-12:])})
            transcript.append({'agent_id': aid, **reply})
            return reply
        reports = await self.collect(worker, chief)
        pending, answered = [], 0
        for aid, reply in reports.items():
            for question in reply.get('questions', []):
                pending.append({'from': aid, **question})
        for question in pending:
            recipient = question['to']
            if recipient == self.manager:
                self.emit('human_question', meeting_id=meeting_id, **question)
                continue
            if recipient not in self.departments:
                raise OrganizationPermissionError('존재하지 않는 회의 수신자입니다.')
            if answered >= max_followups:
                self.emit('question_deferred', meeting_id=meeting_id, **question)
                continue
            reply = await ask(recipient, 'meeting_reply', {'meeting_id': meeting_id, 'question': question,
                        'material': material, 'transcript': deepcopy(transcript[-12:])})
            transcript.append({'agent_id': recipient, 'reply_to': question['from'], **reply})
            answered += 1
        return transcript

    async def work(self, aid: str, task_id: str, function):
        """실제 업무 함수를 배정된 AI 신원으로 실행하고 실패를 성공으로 바꾸지 않는다."""
        if aid == self.manager or aid not in self.departments:
            raise OrganizationPermissionError('사람 총괄은 AI 업무 실행 대상이 아닙니다.')
        state = self.state[aid]
        if state['status'] == 'working':
            raise OrganizationPermissionError('같은 구성원에게 업무를 중복 실행할 수 없습니다.')
        state.update(status='working', task_id=task_id)
        self.emit('agent_task_started', agent_id=aid, task_id=task_id, department=self.departments[aid])
        try:
            result = await function()
        except BaseException as exc:
            state.update(status='failed', last_error=type(exc).__name__)
            self.emit('agent_task_failed', agent_id=aid, task_id=task_id, error_type=type(exc).__name__)
            raise
        state.update(status='standby', completed_tasks=state['completed_tasks'] + 1)
        self.emit('agent_task_completed', agent_id=aid, task_id=task_id, department=self.departments[aid])
        return result
