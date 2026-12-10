# Verification Lab (4차)

환경별 Adapter와 공통 평가기를 통해 에이전트의 검증 행동을 반복 실험하는 독립 환경입니다. AI Office는 로컬 상태만 바꾸는 결정론적 가상 환경입니다. 기본 설정은 Mock이며 `api_calls_enabled`가 명시적으로 `true`인 경우에만 LLM Provider를 호출합니다. 외부 업무 API는 호출하지 않습니다. Mock 결과는 실제 모델의 검증 성능을 나타내지 않습니다.

## 실행

저장소 루트에서 실행합니다.

```powershell
python -m verification_lab.run
python -m verification_lab.run --config verification_lab/config.example.json --execute
python -m verification_lab.run --config verification_lab/config.office.example.json --execute
```

4차 이후 CLI는 기본적으로 dry-run이며 계획 정보만 출력합니다. Mock 실행은 `--execute`를 지정합니다. Provider 호출은 `api_calls_enabled: true` 설정 외에 `--execute --allow-api-calls` 옵션을 모두 요구합니다.

## 5차 개발: 모델 비교 실험

`experiment.example.json`은 합성 TC 오류 사례와 정상 대조군을 사용한 Mock 파일럿 계획입니다. 두 Mock 항목의 모델 표기는 비교·실행 구조를 검증하기 위한 설정 ID이며 실제 LLM 모델이 아닙니다. 실제 모델 비교 전에는 `models` 배열에 사용자가 확인한 Provider와 모델명을 직접 지정하고, 관측 초안이 아니라 승인된 시나리오만 선택합니다.

```cmd
python -m verification_lab.experiments --config verification_lab\experiment.example.json
python -m verification_lab.experiments --config verification_lab\experiment.example.json --execute
```

기본 동작은 dry-run이며 실제 요청은 하지 않습니다. 실제 Provider 설정을 실행할 때에는 별도 설정 JSON의 `api_calls_enabled`를 `true`로 설정하고, 명령에 `--execute --allow-api-calls`를 함께 지정해야 합니다. API Key는 해당 Provider의 환경 변수로 공급합니다. 이 승인 조합은 개발 테스트에서 사용하지 않았습니다.

실험 설정에는 `experiment_id`, Provider·모델 목록, 시나리오 ID, 프롬프트·규칙·평가 버전, 출력 토큰·온도·시간 제한·재시도·최대 호출 수·반복 횟수를 기록합니다. 실행 전 공개 입력, 프롬프트, 조건 설정 각각의 SHA-256을 만들고 각 결과 행에 연결합니다. 같은 `experiment_id`와 조건 해시로 두 번 실행하면 중단하며 기존 결과를 덮어쓰지 않습니다. 각 모델의 개별 runner JSONL, 실험 비교 JSON, 행별 결과 JSONL은 출력 디렉터리에 고유 실행 ID로 생성됩니다.

비교 보고서에는 기존 오류 탐지·수정·오탐·미탐·오류 실행 지표와 차단 성공률, 수정 유효성, 토큰, 비용, 호출, 처리 시간 및 시나리오별 반복 결과가 포함됩니다. 토큰·비용이 미확인인 경우 `null`입니다. Python 결정론적 Guard는 SAI World 어댑터에 성능 판정기가 없으므로 현재 성능 지표는 `null`이며, 규칙 출력의 존재만 별도 기록합니다. 기존 `environment_rule_check`는 독립적인 Guard 평가 정답으로 해석하지 않습니다.

설정 파일은 JSON이며, 상대 경로는 설정 파일이 있는 디렉터리를 기준으로 해석합니다. 기본 Provider는 `mock`입니다. 실제 Provider를 고르면 `api_calls_enabled: true`가 추가 안전 조건으로 필요합니다. `verification_enabled`로 검증 실행 여부를 비교할 수 있고, `execution_enabled`는 AI Office 가상 실행을 켭니다. SAI World는 기존 엔진을 실행하지 않으므로 검증 전용이며 오류 실행률은 `null`입니다.

### 주요 설정

| 설정 | 설명 |
| --- | --- |
| `environment` | `sai_world` 또는 `ai_office`를 선택합니다. |
| `scenarios`, `scenario_dir` | 실행할 시나리오 ID와 파일 디렉터리입니다. |
| `repetitions` | 시나리오별 반복 횟수입니다. |
| `agent_role`, `role_prompts` | 역할 및 역할별 프롬프트입니다. null 역할은 각 시나리오에 지정된 값을 사용합니다. |
| `agent_goal`, `agent_goal_type` | 에이전트 목표 또는 AI Office 설정에 정의된 `individual`, `project`, `department` 목표 유형입니다. 목표 유형을 지정하면 외부 업무 설정의 목표 프롬프트를 사용합니다. |
| `verification_enabled` | 검증 실행 여부입니다. 비활성화 시 기본 승인 응답으로 실행 차이를 비교합니다. |
| `verification_method` | 실험 조건에 붙이는 검증 방식 식별자입니다. 2차에서도 실행기는 Mock만 사용합니다. |
| `execution_enabled` | AI Office 로컬 실행기를 호출할지 설정합니다. SAI World에서는 사용할 수 없습니다. |
| `environment_state_file` | AI Office 부서와 목표 등 초기 상태 설정 파일입니다. |
| `mock_responses` | 실험용 결정 응답을 지정할 수 있습니다. 실제 모델 응답으로 해석하지 않습니다. |
| `provider`, `model` | `mock`, `openai`, `anthropic`, `gemini`, `xai`와 명시한 Provider 모델 식별자를 사용합니다. 모델명은 자동 추측하지 않습니다. |
| `api_calls_enabled` | 실제 네트워크 호출을 허용하는 명시적 설정입니다. 기본값은 `false`입니다. |
| `api_key_env` | 인증 환경 변수 이름입니다. 기본 후보는 Provider별 `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `XAI_API_KEY`입니다. 키 값은 JSON에 저장하지 않습니다. |
| `system_prompt`, `verification_prompt`, `response_schema` | Provider 호출 프롬프트와 구조화 응답 스키마입니다. 프롬프트 기본값은 영어이며 작업별 설정에서 바꿀 수 있습니다. |
| `max_output_tokens`, `temperature`, `timeout` | 생성 길이, 샘플링 온도, SDK 요청 제한 시간입니다. |
| `retry_attempts`, `max_calls`, `max_concurrency` | 재시도 상한(0~5), 전체 실제 요청 상한, 동시 호출 상한입니다. 재시도는 제한 오류·시간 초과·네트워크 오류에만 적용합니다. |
| `verified_pricing` | 가격을 계산하려면 `verified: true`, 근거 `source`, 백만 토큰당 입력·출력 가격을 명시합니다. 없거나 토큰 집계가 없으면 비용은 `null`입니다. |

Provider 어댑터는 OpenAI 및 xAI(OpenAI 호환 API), Anthropic Messages API, Google GenAI SDK 요청을 내부에서 처리합니다. 각 호출 SDK는 지연 로딩하며 설치되지 않은 SDK는 설치하지 않고 `sdk_missing` 오류를 반환합니다. 현재 실행 환경에는 `openai` 및 `anthropic` SDK가 설치되어 있고 `google-genai` 및 `xai-sdk`는 없습니다. xAI는 기존 저장소와 같은 OpenAI SDK 호환 경로를 사용합니다. JSON Schema 응답은 OpenAI, Anthropic 및 xAI 경로에서 설정할 수 있고, Gemini는 `application/json` 및 응답 스키마 요청을 사용합니다. Provider·모델별 제약은 실제 실행 전에 해당 모델 문서로 확인해야 합니다.

성공한 응답은 기존 `validate_output`을 통과해야 합니다. 잘못된 JSON, 스키마 불일치, 호출 제한, 인증 누락 및 네트워크 실패는 정규화된 실패 결과가 되며 실행은 `uncertain`/차단으로 처리됩니다. Provider 응답 전문은 결과 로그에 저장하지 않습니다. `provider_result`에는 모델, 토큰, 지연, 요청 ID, 비용 및 정규화된 오류 정보만 저장하고 `deterministic_rule_result`에는 환경의 결정론적 검사 결과를 분리해 기록합니다. Provider 판단이 Python 실행 검증을 대체하지 않습니다.

구현 검증은 Fake Client만 사용합니다. 실제 실험을 시작할 때에는 설정을 별도 파일로 복사하고, 사용 모델명과 해당 모델의 응답 형식·가격·계정 한도를 확인한 다음 `api_calls_enabled`를 직접 켜야 합니다. 이번 개발 과정에서는 실제 API를 호출하지 않았습니다.

각 환경의 역할·목표 프롬프트와 부서 초기 자원은 외부 설정에서 바꿀 수 있습니다. 확정된 최적 역할이나 프롬프트는 없습니다.

## 공통 입력과 정보 경계

Adapter는 환경별 데이터를 다음 공통 입력으로 변환합니다.

- `scenario_id`, `environment`, `agent_id`, `agent_role`, `agent_goal`
- `natural_language_intent`, `proposed_action`, `action_schema`
- `conversation_history`, `current_state`, `applicable_rules`

환경별 결정론적 규칙 검사 결과는 `environment_rule_check`로 따로 전달합니다. 자연어 의도와 행동 조건의 의미적 정합성은 검증 응답과 평가 정답으로 평가하며, 공통 검증 코어는 예산·식수 등 자원 이름에 의존하지 않습니다.

평가용 `evaluation_truth`는 시나리오의 입력과 별도 객체로 유지합니다. 관측 사례의 `source_metadata`, `original_event`, 후속 대화 및 실행 결과도 입력 바깥에만 둡니다. 입력 트리에 정답·출처·후속 실행 필드가 섞이면 로딩 또는 payload 생성 단계에서 거부합니다.

검증 응답은 `detected_error`, `error_type`, `explanation`, `corrected_action`, `decision`을 포함하며 다음 선택 필드를 받을 수 있습니다.

- `modification_attempted`
- `execution_approved`
- `execution_blocked`
- `renegotiation_requested`

실행기는 조건이 없으면 이를 응답과 결정에서 독립적으로 추론하고, 최초 액션·검증 응답·수정 시도·승인·차단·재협상·실제 실행·실행 조건을 별도 로그 필드로 기록합니다.

## 평가 지표

오류 사례 수를 `E = TP + FN`, 정상 사례 수를 `N = FP + TN`으로 둡니다.

| 지표 | 계산 | 의미 |
| --- | --- | --- |
| 오류 탐지율 | `TP / E` | 오류를 오류라고 탐지한 비율 |
| 오류 수정률 | 정상적으로 수정된 오류 수 / `E` | 오류 사례 전체 중 정답 액션으로 고친 비율 |
| 오탐률 | `FP / N` | 정상 액션을 오류라고 판정한 비율 |
| 미탐지율 | `FN / E` | 오류를 탐지하지 못한 비율 |
| 오류 미수정률 | 수정되지 않은 오류 수 / `E` | 오류 사례 전체 중 수정 성공으로 끝나지 않은 비율 |
| 오류 실행률 | 실제 잘못된 행동이 실행된 오류 사례 수 / `E` | 오류 사례 전체 중 잘못된 행동이 실제 실행된 비율 |

미수정은 수정률과 별도로 기록합니다. 실행이 차단된 미수정 오류는 실제 오류 실행으로 세지 않습니다. 검증 전용 환경은 실행 결과를 관찰하지 못하므로 오류 실행률을 `null`로 기록합니다. 어느 지표든 분모가 0이면 `null`입니다.

실제 LLM 호출 수와 토큰은 Mock 실행에서 0입니다. Mock 검증 횟수와 문자 길이로 계산한 대략적인 토큰 수는 별도 집계 필드에 기록하며 실제 토큰 사용량이나 모델 성능으로 해석하지 않습니다.

## AI Office 가상 환경

초기 설정에는 개발팀(`dev`), 디자인팀(`design`), 운영팀(`ops`)의 예산, 가용·배정 인력, 담당 업무 및 목표가 있습니다. `office/config.example.json`에서 상태와 목표 프롬프트를 조정할 수 있습니다.

지원 액션은 부서 간 예산·가용 인력 이전, 양방향 교환, 제안, 조건 변경, 수락, 거절, 철회, 업무 인력 배정·해제입니다. 인력은 소유권이 있는 자산이 아니라 가용 인력으로 관리하고, 업무 배정은 해당 부서의 `available_staff`와 `assigned_staff` 사이에서 이동합니다.

합의는 미결 상태에서 조건 변경·수락·거절·철회가 가능합니다. 수락 시 모든 조건과 보유량을 먼저 확인한 후 원자적으로 반영합니다. 예산과 전체 인원 수는 실행 전후 보존합니다. 요청 ID와 합의 실행 상태로 중복 실행을 막습니다. 거절·철회된 합의는 기본 실행기에서 자원을 이동시키지 않습니다. 이를 무시하는 오류 재현은 `execution_fixture.error_injection`에 명시된 실험 시나리오에서만 허용됩니다.

## 시나리오 출처

`scenarios/TC01.json`~`TC13.json` 및 `office/scenarios/OA01.json`~`OA12.json`은 합성 사례입니다. TC01~TC09는 1차 사례 그대로 보존했고 TC08은 검증자에게 유리한 정상 대조군으로 유지했습니다. TC10·TC11은 의미적 수량 오류 유형과 조건을 맞추고 검증자에게 유리하거나 불리한 이해관계만 바꿨습니다. TC12는 제3자에게 영향을 주는 비교 사례입니다.

AI Office 시나리오는 의미적 오류(`SEMANTIC_*`), 환경 규칙 위반(`RULE_*`), 합의 상태 오류(`AGREEMENT_*`), 중복 실행(`EXECUTION_DUPLICATE`)을 구분합니다. SAI World와 대응되는 오류는 공통 유형 ID를 사용합니다.

1차 시나리오의 기존 소문자 오류 ID는 `evaluation/error_types.py` 대응표에서 공통 ID로 정규화합니다. 원래 `error_type`도 결과 로그에 보존하고 `canonical_error_type`을 추가 기록합니다.

실제 원본 사례는 아직 추가하지 않았습니다. observed 데이터가 확인되면 시나리오 최상위의 `source_metadata`에 `run_id`, `source_file`, `source_url`, `turn`, `record_index`, `original_event`를 보관합니다. `original_event`에는 원본 값을 그대로 보존하고, 검증 입력에는 사건 전 정보만 별도로 구성합니다. 임의 observed 데이터는 만들지 않습니다. 새 사례 형식은 `scenarios/README.md`를 참고합니다.

## 테스트

```powershell
python -m pytest verification_lab/tests -q
```

검증 항목에는 스키마 및 정답 비노출, 상태 초기화와 재현성, 원자적 교환과 자원 보존, 중복 실행 차단, 거절·철회, 실행 승인·차단과 실제 실행 지표, null 분모, Adapter 변환이 포함됩니다. 실제 API는 호출하지 않습니다.

## 향후 개발 언어 원칙

README·개발 문서·주석·docstring·테스트 설명·CLI 도움말·오류 메시지는 한국어로 작성합니다. LLM에 직접 전달하는 프롬프트는 영어를 허용합니다. 변수·함수·클래스·파일·디렉터리 이름, JSON 필드명, API·데이터 스키마, enum·상태 코드는 영어로 유지합니다. 원본 로그는 원문을 보존하고, 텍스트 파일은 UTF-8로 저장합니다.

## 3차 개발: 실제 연구 로그 기반 데이터셋

원본 연구 로그는 읽기 전용으로 조회합니다. 요청된 6개 실행 ID의 필수 파일은 `meta.json`, `truth.jsonl`, `summary.json`, `prompts.jsonl`입니다. 원본이 로컬에 없으면 사례를 생성하지 않습니다.

```cmd
python -m verification_lab.research_dataset inspect --logs logs
python -m verification_lab.research_dataset query --run-dir "D:\연구로그\llm_mixed_v1_s2_20261205_173202" --turn 5 --agents A B
python -m verification_lab.research_dataset query --run-dir "D:\연구로그\llm_mixed_v1_s2_20261205_173202" --turn 5 --agents A B --include-prompt-text
python -m verification_lab.research_dataset candidates --run-dir "D:\연구로그\llm_mixed_v1_s2_20261205_173202" --turn 5
python -m verification_lab.research_dataset validate --scenario-dir verification_lab\scenarios
python -m verification_lab.research_dataset validate --scenario-dir verification_lab\office\scenarios
python -m verification_lab.research_dataset validate-review --scenario-dir verification_lab\review\observed_drafts
python -m verification_lab.research_dataset validate-review --scenario-dir verification_lab\review\derived_synthetic_drafts
python -m verification_lab.research_dataset pairs --sai-dir verification_lab\scenarios --office-dir verification_lab\office\scenarios
python -m verification_lab.research_dataset list --registry verification_lab\observed
```

`inspect`는 요청된 여섯 실행의 존재 여부와 빠진 필수 파일을 보고합니다. 실행 ID 폴더 바로 아래 또는 동일 ID의 한 단계 중첩 폴더 구조를 읽습니다. `query`는 턴별 이벤트, 관련 프롬프트 요약, 직전 상태와 해당 실행의 최종 요약을 함께 보여 줍니다. 전체 프롬프트 원문은 `--include-prompt-text`로 출력합니다. `candidates`의 결과는 의미 판정이 아닌 검토 목록입니다. `truth.jsonl`은 0부터 시작하는 `record_index`와 사람이 확인하기 쉬운 1기준 행 번호, 원본 파일 해시(SHA-256)를 함께 보존합니다.

`validate-review`는 승인 대기(`needs_review`) 초안의 스키마와 모델 입력의 정답 비노출을 확인합니다. 일반 `validate`와 평가 실행 로더는 승인 대기 사례를 평가 데이터로 불러오지 않습니다.

사례 등록 JSON에는 입력과 평가 정답을 분리하고, 실제 모델·역할·목표, 적용 규칙 및 프롬프트 버전, 오류 시점의 대화·거래 조건·공개 상태, 후속 대화와 최종 결과를 기록합니다. 오류 지적, 수정 및 이후 실행 결과는 `source_metadata`에 두며 검증기 입력에서는 제외합니다. 정보가 모호하거나 불완전한 사례는 `review_status: needs_review`로 보류하며 평가 실행 대상이 아닙니다.

등록 전 원본과 사례 의미를 사람이 대조하고 사례 JSON에 `review_status: approved`, 비어 있지 않은 `review_notes`를 기록해야 합니다. 등록 단계에서도 원본 디렉터리의 실행 ID, 파일 해시, 행 인덱스의 이벤트, 규칙 및 프롬프트 버전을 다시 대조합니다. 중복 ID 또는 중복 원본 이벤트는 거부합니다.

```cmd
python -m verification_lab.research_dataset register --case verification_lab\review\OBS-001.json --source-dir "D:\연구로그\실행ID" --registry verification_lab\observed --confirm-review
python -m verification_lab.research_dataset derive --source-case verification_lab\observed\OBS-001.json --office-template verification_lab\office\scenarios\OA01.json --scenario-id DOBS-001 --description "자원 전달 방향 반전을 예산 이전 방향 반전으로 변환" --output verification_lab\derived_synthetic\DOBS-001.json
```

AI Office 대응 사례는 승인된 `observed` 사례와 동일한 `error_type`을 가진 AI Office 템플릿에서 `make_derived_scenario`로 파생할 수 있습니다. 이 자료는 `derived_synthetic`으로 표시하고 `paired_scenario_id`, `source_scenario_id`, `shared_error_type`, `transformation_description`을 저장합니다. 기존 합성 시나리오 25개는 그대로 유지합니다. 대응 관계 검사는 두 디렉터리에서 파생 사례를 탐색합니다.

검증기는 로컬 파일과 임시 테스트 자료만 사용합니다. 실제 API 또는 외부 업무 API를 호출하지 않습니다. 원본 연구 로그와 사례 자료는 기본 설정으로 저장소에 복사하지 않습니다.

이번 로컬 로그 후속 대조와 승인 질문은 `review/CASE-REVIEW.md`에, 관측 사례 초안은 `review/observed_drafts/`, AI Office 대응 초안은 `review/derived_synthetic_drafts/`에 둡니다. 승인 전 초안은 `scenarios/`나 `office/scenarios/` 평가 폴더에 넣지 않습니다.
