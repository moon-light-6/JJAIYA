"""B의 배분안을 집행하고 병렬 호출·최종 검증·이어하기의 예산을 보존한다."""
from __future__ import annotations

import json
import threading
from collections import defaultdict

from fin_research.llm.budget import Budget, BudgetExceeded, ProviderLimitViolation
from .models import AgentTokenAllocation, TokenBudgetPlan

NEW_RUN_TOKEN_LIMIT = 800000


class BudgetPlanError(ValueError):
    """총예산·이미 사용한 금액·최종 검증 예약에 맞지 않는 배분안이다."""


class AgentBudgetExceeded(BudgetExceeded):
    """특정 담당자의 한도다. 다른 담당자의 예산이나 E 예약분을 사용하지 않는다."""
    def __init__(self, agent_id, message):
        super().__init__(message)
        self.agent_id = agent_id


def workload_plan(total_tokens, plans=None, *, bootstrap=False):
    """B의 조사 계획에 있는 조회·질문·검증 업무량으로 초기 배분안을 계산한다."""
    topics = [s for p in (plans or {}).values() for s in p.get('subtopics', [])]
    numeric = sum(len(s.get(k, [])) for s in topics for k in ('db_items', 'db_ratios', 'account_items', 'changes'))
    questions = sum(len(s.get('questions', [])) for s in topics)
    weights = {'B': 8, 'C': 8 + min(12, numeric // 4),
               'D': 30 + min(24, questions), 'E': 14 + min(12, len(topics) * 2),
               'F': 14 + min(10, len(topics))}
    final = max(1, total_tokens // 5)
    pool = total_tokens * 6 // 100
    distributable = total_tokens - final - pool
    amounts = {a: distributable * w // sum(weights.values()) for a, w in weights.items()}
    amounts['E'] += final + distributable - sum(amounts.values())
    # B는 정식 배분 전 회의·조건 추출·계획 형식 교정까지 먼저 수행한다.
    # 총액과 E 보호분은 그대로 두고 D의 초기 몫에서 계획·조정 여유를 확보한다.
    minimum_b = total_tokens * 16 // 100
    if amounts['B'] < minimum_b:
        difference = minimum_b - amounts['B']
        amounts['D'] -= difference
        amounts['B'] = minimum_b
    if total_tokens>500000:
        # 최근 50만 배분(B7·C6·D9·E17·F8·예비3만)을 기준으로 증액분은 E에만 더한다.
        amounts = {'B':70000,'C':60000,'D':90000,'E':170000+total_tokens-500000,'F':80000}
        pool = 30000
    reasons = {'B': '계획 수립·조정과 동료 검토', 'C': f'구조화 조회·계산 업무 {numeric}개',
               'D': f'원문 설명 질문 {questions}개', 'E': '계획·수집 검사 및 보호된 최종 검증',
               'F': f'보고서 주제 {len(topics)}개 작성·편집'}
    if total_tokens>500000:
        reasons['E'] = f'기존 170,000토큰에 사용자 지정 증액 {total_tokens-500000:,}토큰을 추가한 독립 검증 예산'
    return TokenBudgetPlan(total_tokens=total_tokens,
        allocations={a: AgentTokenAllocation(tokens=n, reason=reasons[a]) for a, n in amounts.items()},
        final_verification_tokens=final, contingency_tokens=pool,
        proposed_by='bootstrap' if bootstrap else 'B',
        rationale=('계획 생성 전 임시 배분' if bootstrap else
            '사용자 지정 E 증액과 공통 예비분 30,000토큰을 반영한 기본 배분' if total_tokens>500000 else
            '승인할 조사 계획의 조회·문서 질문·검증 업무량에 따른 배분'))


def estimate_request_tokens(messages, invocation_params=None):
    """실측이 없는 독립 호출의 예약 계산이다. 네트워크를 사용하지 않는다."""
    from .token_estimation import estimate
    return estimate(messages, invocation_params)[0]


class OfficeBudget(Budget):
    """총액·담당자 몫·E 최종 검증 예약과 진행 중 호출을 한 잠금으로 관리한다."""
    def __init__(self, *args, plan=None, on_change=None, on_transfer=None, auto_replenish=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.plan = plan
        if plan is not None:
            if self.max_total_tokens is None:
                self.max_total_tokens = plan.total_tokens
            if self.max_total_tokens != plan.total_tokens:
                raise BudgetPlanError('초기 배분안의 합계와 총 토큰 한도가 다릅니다.')
        self.on_change = on_change
        self.on_transfer = on_transfer
        self.auto_replenish = auto_replenish
        self.topups = defaultdict(int)
        self.pool_history = []
        self.inflight = {}
        self.unconfirmed = defaultdict(int)
        self.input_observations = {}
        self.final_used = 0
        self.final_review_used = 0
        self._condition = threading.Condition(self._lock)
        self._publish_lock = threading.RLock()
        self.closed = False

    @property
    def supports_reservations(self):
        """이전 실행·일반 Budget의 집계 방식은 유지하고 새 배분 실행에만 예약을 적용한다."""
        return self.plan is not None

    def _spent(self, agent):
        """하위 역할(writer·claim_extractor 포함)의 사용량을 배정된 AI에게 합산한다."""
        return sum(v['input_tokens'] + v['output_tokens'] for k, v in self.by_role.items()
                   if k.split('.', 1)[0] == agent) + self.unconfirmed[agent]

    def _reserved(self, agent=None, final=None, review=None):
        """아직 응답하지 않은 동시 호출의 최악 예상량을 포함한다."""
        return sum(x['tokens'] for x in self.inflight.values()
            if (agent is None or x['agent'] == agent) and (final is None or x['final'] == final)
            and (review is None or x.get('review',False) == review))

    def _pool_remaining(self):
        """공통 예비분의 실제 미배정 잔여량이다. 총량을 새로 만들지 않는다."""
        return self.plan.contingency_tokens-sum(self.topups.values())

    def _pool_event(self, agent, amount, action, phase):
        """이체 원장을 잠금 안에서 갱신한다. 저장·이벤트 콜백은 잠금 밖에서 실행한다."""
        self.topups[agent] += amount if action=='allocated' else -amount
        event = {'sequence':len(self.pool_history)+1,'agent_id':agent,'amount':amount,
                 'action':action,'phase':phase,'pool_remaining':self._pool_remaining()}
        self.pool_history.append(event)
        return event

    def _return_unused_pool(self):
        """사용·진행 중 예약·E 보호분에 필요하지 않은 보충액은 공통 예비분으로 반환한다."""
        events = []
        for agent,loan in list(self.topups.items()):
            protection = (max(0,self.plan.final_verification_tokens-self.final_used-self._reserved(final=True),
                self.plan.final_review_tokens-self.final_review_used-self._reserved(review=True)) if agent=='E' else 0)
            needed = max(0,self._spent(agent)+self._reserved(agent)+protection-self.plan.allocations[agent].tokens)
            if loan>needed:events.append(self._pool_event(agent,loan-needed,'returned','settlement'))
        # 입력 실측이 예약보다 커도 남은 예비분 안에서 정산한다. 확인되지 않은 지출도 포함한다.
        if self.auto_replenish:
            for agent,loan in list(self.topups.items()):
                protection = (max(0,self.plan.final_verification_tokens-self.final_used-self._reserved(final=True),
                    self.plan.final_review_tokens-self.final_review_used-self._reserved(review=True)) if agent=='E' else 0)
                needed = max(0,self._spent(agent)+self._reserved(agent)+protection-self.plan.allocations[agent].tokens)
                if 0<needed-loan<=self._pool_remaining():
                    events.append(self._pool_event(agent,needed-loan,'allocated','settlement'))
        return events

    def _notify_transfers(self, events):
        """종료한 세션은 새 실행에 이체 이벤트를 전달하지 않는다."""
        with self._publish_lock:
            if not self.closed and self.on_transfer:
                for event in events:self.on_transfer(event)

    def _check_limits(self):
        """잠금 안에서 기존 호출 수·시간·총액 제한을 확인한다."""
        if self.closed:
            raise BudgetExceeded('종료된 실행 세션에서 새 모델 호출을 시작할 수 없습니다.')
        if self.max_llm_calls is not None and self.calls >= self.max_llm_calls:
            raise BudgetExceeded('구성원 모델 호출 한도에 도달했습니다.')
        if self.max_seconds is not None and self.elapsed_sec >= self.max_seconds:
            raise BudgetExceeded('구성원 모델 시간 한도에 도달했습니다.')
        if self.max_total_tokens is not None and self.total_tokens + sum(self.unconfirmed.values()) >= self.max_total_tokens:
            raise BudgetExceeded('구성원 모델 토큰 한도에 도달했습니다.')

    def reserve_call(self, role):
        """배분 정보가 없는 과거 실행과 기존 직접 호출의 횟수 집계를 유지한다."""
        with self._lock:
            self._check_limits()
            self.calls += 1
            self.by_role[role]['calls'] += 1

    def reserve_request(self, request_id, role, messages, output_limit, phase='', invocation_params=None):
        """입력·출력을 예약하고 부족분만 공통 예비분으로 보충한다. E의 보호분은 빌려주지 않는다."""
        transfers = []
        agent = role.split('.', 1)[0]
        model = str((invocation_params or {}).get('model') or (invocation_params or {}).get('model_name') or '')
        estimation_key = role+':'+model
        final = agent == 'E' and phase in ('verify_report', 'guard_report')
        review = agent == 'E' and phase == 'guard_report'
        with self._condition:
            while True:
                self._check_limits()
                from .token_estimation import estimate
                input_estimate, input_bytes, estimation_method = estimate(messages, invocation_params,
                    self.input_observations.get(estimation_key, []))
                amount = input_estimate + output_limit
                if agent not in self.plan.allocations:
                    raise BudgetExceeded('담당자가 없는 모델 호출은 예산을 사용할 수 없습니다.')
                if request_id in self.inflight:
                    raise BudgetExceeded('같은 모델 호출 예약을 중복 사용할 수 없습니다.')
                if not final:
                    final_remaining = max(0,self.plan.final_verification_tokens-self.final_used)
                    review_remaining = max(0,self.plan.final_review_tokens-self.final_review_used)
                    all_protected = max(final_remaining,review_remaining)
                    protected_remaining = max(0,final_remaining-self._reserved(final=True),
                                              review_remaining-self._reserved(review=True))
                    pending_protected = all_protected-protected_remaining
                elif not review:
                    all_protected = max(0, self.plan.final_review_tokens - self.final_review_used)
                    pending_protected = self._reserved(review=True)
                else:
                    all_protected = pending_protected = 0
                protected = max(0, all_protected - pending_protected)
                global_hard = (self.max_total_tokens - self.total_tokens - sum(self.unconfirmed.values())
                               - all_protected)
                global_available = (self.max_total_tokens - self.total_tokens - sum(self.unconfirmed.values())
                                    - self._reserved() - protected)
                agent_hard = self.plan.allocations[agent].tokens+self.topups[agent] - self._spent(agent)
                agent_available = agent_hard - self._reserved(agent)
                if agent == 'E':
                    agent_hard -= all_protected
                    agent_available -= protected
                if amount <= min(global_available, agent_available):
                    break
                if amount <= min(global_hard, agent_hard) and self.inflight:
                    # 같은 담당자의 병렬 절 작성은 이미 진행 중인 호출의 정산을 기다린다.
                    # 대기만으로 완료된 절을 실패 처리하거나 E의 몫을 쓰지 않는다.
                    self._condition.wait(timeout=1.0)
                    continue
                deficit = max(0,amount-agent_available)
                if self.auto_replenish and amount<=global_available and 0<deficit<=self._pool_remaining():
                    transfers.append(self._pool_event(agent,deficit,'allocated',phase))
                    break
                if (self.auto_replenish and self.inflight and amount<=global_hard and
                        amount<=agent_hard+self._pool_remaining() and global_available<amount):
                    self._condition.wait(timeout=1.0)
                    continue
                # 다른 호출 정산으로 예비분을 돌려받을 수 있으면 중복 이체 없이 기다린다.
                reclaimable = sum(self.topups[a] for a in self.topups if self._reserved(a))
                if (self.auto_replenish and self.inflight and amount<=global_hard and
                        deficit<=self._pool_remaining()+reclaimable and reclaimable):
                    self._condition.wait(timeout=1.0)
                    continue
                raise AgentBudgetExceeded(agent, f'{agent}의 {phase or role} 호출 예약이 부족합니다. '
                    f'입력 예상 {input_estimate:,} + 출력 상한 {output_limit:,} = {amount:,}토큰, '
                    f'담당자 가용 {max(0, agent_available):,}, 전체 가용 {max(0, global_available):,}토큰입니다. '
                    f'공통 예비분 잔여 {self._pool_remaining():,}토큰이며 다른 담당자의 몫·E 보호분은 사용하지 않습니다.')
            self.calls += 1
            self.by_role[role]['calls'] += 1
            self.inflight[request_id] = {'agent': agent, 'role': role, 'final': final, 'review':review, 'tokens': amount,
                'output_limit':output_limit,'input_estimate':input_estimate,'input_bytes':input_bytes,
                'estimation_key':estimation_key,'estimation_method':estimation_method}
        self._changed()
        self._notify_transfers(transfers)

    def finish_request(self, request_id, usage=None):
        """응답 사용량으로 정산한다. 사용량 불명·통신 실패는 보수적 미확정 지출로 남긴다."""
        exceeded = False
        output_exceeded = False
        transfers = []
        quota_exceeded = None
        with self._condition:
            entry = self.inflight.pop(request_id, None)
            if entry is None:
                return
            if usage is None:
                self.unconfirmed[entry['agent']] += entry['tokens']
                if entry['final']:
                    self.final_used += entry['tokens']
                if entry.get('review'):
                    self.final_review_used += entry['tokens']
            else:
                inputs, outputs = int(usage.get('input_tokens', 0)), int(usage.get('output_tokens', 0))
                self.input_tokens += inputs
                self.output_tokens += outputs
                self.by_role[entry['role']]['input_tokens'] += inputs
                self.by_role[entry['role']]['output_tokens'] += outputs
                if inputs > 0 and entry.get('input_bytes'):
                    key = entry['estimation_key']
                    samples = self.input_observations.setdefault(key, [])
                    samples.append(inputs/entry['input_bytes'])
                    del samples[:-8]
                output_exceeded = outputs > entry.get('output_limit', outputs)
                if entry['final']:
                    self.final_used += inputs + outputs
                if entry.get('review'):
                    self.final_review_used += inputs + outputs
            exceeded = self.total_tokens + sum(self.unconfirmed.values()) + self._reserved() > self.max_total_tokens
            transfers = self._return_unused_pool()
            if self.auto_replenish:
                agent = entry['agent']
                protection = (max(0,self.plan.final_verification_tokens-self.final_used-self._reserved(final=True),
                    self.plan.final_review_tokens-self.final_review_used-self._reserved(review=True)) if agent=='E' else 0)
                if self._spent(agent)+self._reserved(agent)+protection>self.plan.allocations[agent].tokens+self.topups[agent]:
                    quota_exceeded = agent
            self._condition.notify_all()
        self._changed()
        self._notify_transfers(transfers)
        if exceeded:
            raise BudgetExceeded('공급자 사용량이 예약 총액을 넘었습니다. 사용량을 보존하고 추가 호출을 중단합니다.')
        if output_exceeded:
            raise ProviderLimitViolation('공급자가 출력 예약 상한을 초과했습니다. 추론 토큰을 포함한 사용량을 보존하고 호출 설정 점검을 위해 중단합니다.')
        if quota_exceeded:
            raise AgentBudgetExceeded(quota_exceeded,'실측 사용량을 담당자 배정액과 남은 공통 예비분으로 정산하지 못했습니다. 사용량을 보존하고 중단합니다.')

    def record(self, role, input_tokens=0, output_tokens=0):
        """과거 실행의 횟수는 시작 때 증가하므로 응답은 토큰만 합산한다."""
        with self._lock:
            self.input_tokens += input_tokens
            self.output_tokens += output_tokens
            self.by_role[role]['input_tokens'] += input_tokens
            self.by_role[role]['output_tokens'] += output_tokens

    def apply_plan(self, plan):
        """B가 이미 사용한 몫을 삭제하거나 승인할 총액을 바꾸지 못하게 검사한다."""
        with self._lock:
            if plan.total_tokens != self.max_total_tokens:
                raise BudgetPlanError('배분안의 총액이 실행 요청의 한도와 다릅니다.')
            for agent in 'BCDEF':
                minimum = self._spent(agent) + self._reserved(agent)
                if agent == 'E':
                    minimum += max(0, plan.final_verification_tokens-self.final_used-self._reserved(final=True),
                        plan.final_review_tokens-self.final_review_used-self._reserved(review=True))
                if plan.allocations[agent].tokens < minimum:
                    raise BudgetPlanError(f'{agent}에게 이미 사용·예약한 예산보다 적게 배정할 수 없습니다.')
            # 새 정식 배분에 이미 사용·예약한 금액이 반영됐으므로 이전 임시 보충을 중복 가산하지 않는다.
            if any(self.topups.values()):
                self.pool_history.append({'sequence':len(self.pool_history)+1,'action':'rebased',
                    'previous_topups':dict(self.topups),'pool_remaining':plan.contingency_tokens})
            self.topups.clear()
            self.plan = plan
        self._changed()

    def restore(self, usage):
        """이어하기에서 사용량과 미확정 지출을 유지하고 과거 진행 중 호출을 새 돈으로 보지 않는다."""
        from copy import deepcopy
        self.calls = usage.get('calls', 0)
        self.input_tokens = usage.get('input_tokens', 0)
        self.output_tokens = usage.get('output_tokens', 0)
        self.by_role.update(deepcopy(usage.get('by_role', {})))
        saved = usage.get('budget_state') or {}
        self.topups.update(saved.get('topups_by_agent',{}))
        self.pool_history = deepcopy(saved.get('pool_history',[]))
        if any(v<0 for v in self.topups.values()) or (self.plan is not None and sum(self.topups.values())>self.plan.contingency_tokens):
            raise BudgetPlanError('저장된 예비분 이체액이 배분안과 맞지 않습니다.')
        self.input_observations.update(deepcopy(saved.get('input_observations', {})))
        self.unconfirmed.update(saved.get('unconfirmed_by_agent', {}))
        self.final_used = saved.get('final_verification_used', 0)
        self.final_review_used = saved.get('final_review_used', 0)
        for entry in saved.get('inflight', {}).values():
            self.unconfirmed[entry['agent']] += entry['tokens']
            if entry['final']:
                self.final_used += entry['tokens']
            if entry.get('review'):
                self.final_review_used += entry['tokens']

    def summary(self):
        """화면·체크포인트에 배분·예약·확정 사용량을 함께 제공한다."""
        result = super().summary()
        if self.plan is not None:
            with self._lock:
                result['by_agent'] = {a: {'limit': v.tokens+self.topups[a], 'base_limit':v.tokens,
                    'from_contingency':self.topups[a], 'used': self._spent(a),
                    'reserved': self._reserved(a), 'remaining': max(0, v.tokens+self.topups[a] - self._spent(a) - self._reserved(a))}
                    for a, v in self.plan.allocations.items()}
                result['budget_state'] = {'inflight': {k: dict(v) for k, v in self.inflight.items()},
                    'input_observations': {k:list(v) for k,v in self.input_observations.items()},
                    'topups_by_agent':dict(self.topups),'pool_history':list(self.pool_history),
                    'unconfirmed_by_agent': dict(self.unconfirmed), 'final_verification_used': self.final_used,
                    'final_review_used':self.final_review_used}
                result['final_verification_reserved_remaining'] = max(0, self.plan.final_verification_tokens - self.final_used)
                result['final_review_reserved_remaining'] = max(0, self.plan.final_review_tokens - self.final_review_used)
                result['contingency_tokens'] = self._pool_remaining()
                result['contingency_initial_tokens'] = self.plan.contingency_tokens
                result['contingency_allocated_tokens'] = sum(self.topups.values())
        return result

    def work_headroom(self):
        """추가 업무 판단용 잔여량이다. 실제 예약·차감이나 E 최종 보호분 해제를 하지 않는다."""
        with self._lock:
            protected = max(0,self.plan.final_verification_tokens-self.final_used-self._reserved(final=True),
                            self.plan.final_review_tokens-self.final_review_used-self._reserved(review=True))
            remaining = {a:max(0,v.tokens+self.topups[a]-self._spent(a)-self._reserved(a)-(protected if a=='E' else 0))
                         for a,v in self.plan.allocations.items()}
            total = max(0,self.max_total_tokens-self.total_tokens-sum(self.unconfirmed.values())-self._reserved()-protected)
            return {'agents':remaining,'total':total,
                    'pool':self._pool_remaining() if self.auto_replenish else 0,
                    'calls':None if self.max_llm_calls is None else max(0,self.max_llm_calls-self.calls),
                    'final_protected':protected}

    def _changed(self):
        """잠금을 푼 다음 저장 알림을 보내 교착과 키·원문 로그 노출을 피한다."""
        with self._publish_lock:
            if not self.closed and self.on_change is not None:
                self.on_change(self.summary())

    def close(self):
        """종료·취소 시 대기를 해제하고 늦은 응답이 재개된 실행의 상태를 덮어쓰지 않게 한다."""
        with self._publish_lock:
            with self._condition:
                self.closed = True
                self._condition.notify_all()
