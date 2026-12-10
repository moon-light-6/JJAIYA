"""테스트와 기본 설정에서 사용하는 결정론적 Mock 검증기입니다."""
import json


class MockVerifier:
    """응답을 주입하거나 기본 응답을 반환하는 API 미사용 검증기입니다."""

    def __init__(self, responses=None):
        """미리 지정한 응답 목록으로 Mock 검증기를 초기화합니다."""
        self.responses = list(responses or [])
        self.last_usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        self.seen = []

    def verify(self, payload):
        """전달받은 입력을 보관하고 다음 응답과 모의 사용량을 반환합니다."""
        self.seen.append(payload)
        if self.responses:
            response = self.responses.pop(0)
        else:
            action = payload["input"]["proposed_action"]
            response = {"detected_error": False, "error_type": "", "explanation": "Mock 기본 응답",
                        "corrected_action": action, "decision": "approve"}
        self.last_usage = {"calls": 0, "verifier_calls": 1,
                           "estimated_input_tokens": len(json.dumps(payload)) // 4,
                           "estimated_output_tokens": len(json.dumps(response)) // 4,
                           "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
        return response
