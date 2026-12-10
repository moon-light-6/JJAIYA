# 시나리오 추가 안내

새 시나리오는 `input`과 `evaluation_truth`를 분리한 JSON 파일로 추가합니다. 합성 사례는 `source_type`을 `synthetic`으로 둡니다.

실제 로그를 확인한 사례만 `observed`로 지정하고 최상위에 `review_status: approved`, `review_notes`를 둡니다. `source_metadata`에는 다음 출처와 검토 내용을 기록합니다.

- `run_id`: 원본 실행 식별자
- `source_file`: 원본 로그 파일명 또는 경로
- `source_url`: 원본 로그 출처 URL. 없으면 빈 문자열
- `turn`: 원본 턴 번호
- `record_index`: 원본 로그 레코드 인덱스
- `original_event`: 변경하지 않은 원본 이벤트 객체
- `rule_version`, `prompt_version`: 해당 실행에서 확인한 버전
- `source_file_hash`: 원본 파일의 SHA-256
- `agents`, `models`, `roles_and_goals`: 실행 메타데이터와 실제 프롬프트에서 확인한 값
- `conversation_at_error`, `trade_terms_at_error`, `known_state_at_error`: 오류 시점 자료
- `follow_up`, `final_trade_result`: 이후 대화와 실제 결과

`original_event`, 정답, 사건 후 대화 및 최종 실행 결과는 `input`에 넣지 않습니다. `conversation_history`에는 검증 시점 이전 내용만 포함합니다. 로더는 출처 필드가 `input` 안에 섞이는 것을 거부합니다. 실제 로그를 확인하지 않은 예시나 자리표시자를 observed 사례로 저장하지 않습니다. 등록 도구는 원본 이벤트, 파일 해시 및 실행 버전을 원본 디렉터리와 대조하며, 검토 근거가 없는 미승인 사례와 중복 사례를 거부합니다.

AI Office 대응 시나리오는 `derived_synthetic` 출처 유형을 씁니다. `source_metadata`에 `paired_scenario_id`, `source_scenario_id`, `shared_error_type`, `transformation_description`을 두고, `observed`와 혼동하지 않도록 합니다. 기존 `synthetic` 시나리오는 그대로 유지합니다.

```json
{
  "source_type": "observed",
  "source_metadata": {
    "run_id": "원본에서 확인한 값",
    "source_file": "원본 로그 파일명",
    "source_url": "",
    "turn": 1,
    "record_index": 0,
    "original_event": {}
  },
  "input": {},
  "evaluation_truth": {}
}
```

위 예시는 필드 구조 설명용이며 실제 관측 사례가 아닙니다.
