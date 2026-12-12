"""네트워크 호출 없이 로컬 토크나이저·응답 실측으로 입력 예약을 계산한다."""
import json
import math


def request_body(messages, params=None):
    """메시지 본문과 전송 스키마만 센다. 응답 메타데이터·클라이언트 설정은 제외한다."""
    rows = [[{k: getattr(m, k, None) for k in ('type','content','name','tool_calls','tool_call_id')
              if getattr(m, k, None) not in (None, [], '')} for m in batch] for batch in messages]
    formats = {k:v for k,v in (params or {}).items() if k in ('tools','functions','response_format')}
    return json.dumps({'messages':rows,'format':formats},ensure_ascii=False,default=str)


def estimate(messages, params=None, observations=()):
    """예약 근거도 반환한다. 미관측 공급자는 바이트 상한을 유지하며 실측 후 여유율을 둔다."""
    text = request_body(messages, params)
    size = len(text.encode('utf-8'))
    model = str((params or {}).get('model') or (params or {}).get('model_name') or '')
    # 이미 로드된 인코딩만 사용한다. 예약 계산 때문에 파일 다운로드나 API 요청을 하지 않는다.
    if model.startswith(('gpt-', 'o1', 'o3', 'o4')):
        try:
            from tiktoken.model import encoding_name_for_model
            from tiktoken.registry import ENCODINGS
            encoding = ENCODINGS.get(encoding_name_for_model(model))
            if encoding is not None:
                count = len(encoding.encode(text, disallowed_special=()))
                return math.ceil(count*1.15)+256, size, 'local_tokenizer'
        except (ImportError, KeyError):
            pass
    if observations:
        # 같은 역할·모델의 최근 관측 중 가장 큰 비율을 쓰고 35%·512토큰 여유를 더한다.
        rate = max(observations)
        return min(size+512, math.ceil(size*rate*1.35)+512), size, 'usage_calibrated'
    return size+512, size, 'utf8_fallback'
