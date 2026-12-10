# GPT · Claude · Gemini · DeepSeek 비교 실행

## 무엇을 비교하는가

5명 AI와 Agent Guard가 동일한 요청·기업·공시·저장 근거로 계획, 조사, 검증, 작성을 수행할 때의 오류, 관측 토큰, 실행 시간을 비교한다. 한 실행에서는 B~F 모두 같은 모델을 사용한다. GPT도 웹 기본값인 large/small 혼합 대신 모두 `large`를 사용한다. 사람 총괄의 계획 승인과 최종 승인은 유지한다.

최신 실제 실행에서 저장된 DB 숫자와 원문 근거를 스냅샷으로 고정한다. 모델마다 DART·DB·Chroma 상태가 달라지는 일을 막기 위해 비교 실행의 검색은 같은 원문 집합에 대한 BM25로 통일했다. 모델이 생성하는 질문과 계획은 서로 다를 수 있다.

**이 평가는 저장된 일부 근거를 사용하는 비교다. 전체 공시 수집·Chroma 검색 성능이나 재무 정답률을 측정하는 평가는 아니다.** 자료 누락 때문에 네 모델 모두 답변을 보류할 수도 있다. 정확도 비교에는 별도의 검수된 정답이 필요하다. 기존 웹의 실제 조사 경로는 유지한다.

## 동일하게 유지하는 조건

- 요청, 대상 기업, 연도, 연결/별도, 접수번호, 원문과 숫자: 같은 스냅샷 해시.
- 코드·프롬프트·모델 설정: 배치 생성 시 해시 기록. 진행 중 변경하면 재개를 거부한다.
- 조사 라운드, 질문 수, 전체 호출·토큰·시간 한도, Guard 설정: 원래 요청의 값을 공통 적용.
- 응답 최대 토큰 4,096, 요청 제한 시간 120초, SDK 재시도 0회, temperature 0. 미지원 모델은 temperature를 보내지 않고 이 차이를 기록한다.
- 기존 출력 교정과 Guard의 1회 보완 규칙은 모두 동일 적용한다. SDK 재시도와 업무 보완은 다른 개념이다.
- 반복마다 고정 시드로 모델 실행 순서를 섞고, 각 실행의 개인 기억과 근거 장부를 분리한다.
- 순차 실행한다. 사람 승인 대기 시간은 실행 시간에서 제외한다.

공급자마다 토큰화, 구조화 응답 방식, 서버 부하가 다르므로 호출 조건을 통일해도 완전히 같은 생성 과정은 아니다. 각 공급자의 토큰 수는 비용이나 글자 수와 같은 단위가 아니다.

## 준비

프로젝트 최상위 폴더에서 실행한다. 아래 명령은 CMD와 PowerShell 모두 사용할 수 있는 한 줄 명령이다.

`.env`에 `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `DEEPSEEK_API_KEY`를 설정한다. 키를 문서나 결과 파일에 넣지 않는다. `configs/models.yaml`의 `large`, `claude`, `gemini`, `deepseek`가 비교 대상이다. 다른 모델 키는 `--models gpt=모델키 claude=모델키 gemini=모델키 deepseek=모델키`로 지정할 수 있다.

Claude·Gemini·DeepSeek의 실제 모델 ID는 설정 파일 또는 `ANTHROPIC_MODEL`, `GEMINI_MODEL`, `DEEPSEEK_MODEL` 환경변수로 지정한다. 사용 중인 계정에서 호출 가능한 ID인지 확인한다. 실행기는 키와 SDK 존재만 사전 검사하며 모델 접근 권한까지 외부 API로 확인하지 않는다. SDK가 없다면 현재 가상환경에서 `pip install langchain-anthropic langchain-google-genai`를 실행한다. OpenAI·DeepSeek는 기존 `langchain-openai`를 사용한다.

## 1. 고정 자료 생성

이번 작업에서는 가장 최근 실패 실행의 자료로 아래 파일을 이미 생성했다.

```text
data/model_comparison/seojin_snapshot.json
원본 실행 ID: e93d0981d2fb4d4887fa23962c5f2179
```

다른 실행에서 새로 만들 때만 다음 명령을 사용한다. 숫자와 원문 근거가 모두 저장된 실제 실행이 필요하다.

```cmd
.venv\Scripts\python.exe -X utf8 scripts\evaluation\compare_office_models.py snapshot --store data\office_gpt_test --run-id e93d0981d2fb4d4887fa23962c5f2179 --out data\model_comparison\seojin_snapshot.json
```

## 2. 네 모델의 계획 생성

```cmd
.venv\Scripts\python.exe -u -X utf8 scripts\evaluation\compare_office_models.py prepare --snapshot data\model_comparison\seojin_snapshot.json --out data\model_comparison\batch_01 --repeats 1 --allow-api-calls
```

실제 API 호출과 비용이 발생한다. 모델별 계획을 생성한 뒤 사람 승인 앞에서 멈춘다. 한 모델이 실패해도 그 결과를 포함하고 다음 모델을 진행한다. 모델명과 실행 ID는 터미널 및 `manifest.json`에 기록된다. 기존 배치 폴더를 덮어쓰지 않는다.

먼저 API 없는 흐름만 확인하려면 다른 출력 폴더와 `--mock`을 사용하고 `--allow-api-calls`는 뺀다. 모의 결과는 실제 모델 성능이 아니다.

## 3. 사람이 계획 확인·승인

별도 터미널에서 다음 서버를 실행한다.

```cmd
.venv\Scripts\python.exe -X utf8 scripts\evaluation\compare_office_models.py review --batch data\model_comparison\batch_01 --port 8031
```

브라우저에서 http://127.0.0.1:8031 을 연다. 터미널·manifest의 실행 ID를 기준으로 네 계획을 검토하고 직접 승인한다. 비교 조건을 유지하려면 추가 지시 없이 동일한 승인 기준을 사용한다. 부족한 계획을 억지로 승인하지 말고 그대로 실패·미승인 상태로 남긴다. 승인하지 않은 실행은 조사 대상에서 제외되며 결과 상태에 표시된다.

이 화면은 조회와 사람 승인·반려만 허용한다. 새 실행, 개별 업무 진행, AI 추가 질문은 비교 조건이 달라지므로 차단한다. 반려한 계획의 자동 재생성은 하지 않는다. 별도 수정 실험은 새 배치로 진행한다.

## 4. 승인된 실행 조사·작성

서버는 켜 둔 채 다른 터미널에서 실행한다.

```cmd
.venv\Scripts\python.exe -u -X utf8 scripts\evaluation\compare_office_models.py continue --batch data\model_comparison\batch_01 --allow-api-calls
```

사람이 승인해 `ready`가 된 실행만 진행한다. 최종 승인 대기, 실패, 미승인 상태의 실행은 건너뛴다. 초안이 나오면 사람이 별도로 검토하고 최종 승인한다. 사람이 승인했다고 해서 모델의 재무 정확도가 입증되는 것은 아니다.

반복 실험은 새 폴더와 `--repeats 3` 등으로 준비한다. 먼저 1회로 연결을 확인하는 편이 좋다. 토큰 상한은 실행당 적용되므로 4개 모델 × 반복 수만큼 총 사용량이 늘어난다.

## 5. 결과 확인

진행할 때마다 결과를 갱신한다. 웹에서 승인 상태를 바꾼 뒤 결과만 갱신하려면 다음을 실행한다. API 호출은 없다.

```cmd
.venv\Scripts\python.exe -X utf8 scripts\evaluation\compare_office_models.py report --batch data\model_comparison\batch_01
```

| 파일 | 내용 |
|---|---|
| `comparison.md` | 모델별 실행 수, 초안 생성 수, 평균 오류·토큰·시간 |
| `trials.csv` | 실행별 상세 지표. Excel에서 열 수 있는 UTF-8 BOM 형식 |
| `summary.csv` | 모델별 평균과 종료 상태 분포 |
| `comparison.json` | 설정, 상세 지표, 집계와 해석상 한계 |
| `manifest.json` | 모델 실제 ID, 실행 순서, 실행 ID, 해시 |
| `trials/실행ID/state.json`, `events.json` | 전체 저장 상태와 이벤트 |
| `office/실행ID/draft.md` | 승인 전 초안. 차단되면 없을 수 있음 |

| 지표 | 집계 기준 |
|---|---|
| `output_error_count` | JSON/스키마 파싱 실패 + 허용되지 않은 근거 참조 거부 횟수. 교정에 성공한 오류도 포함 |
| `parse_errors`, `reference_errors` | 위 두 종류의 개별 횟수 |
| `request_errors` | LangChain 모델 요청 실패 콜백 횟수. 인증·서버 오류 등 종류는 이벤트에 기록 |
| `agent_task_failures` | AI 업무 실패 이벤트 횟수. 상위 실패 이벤트를 중복 합산하지 않음 |
| `guard_failures`, `guard_rollbacks` | 검증 차단과 이전 단계 보완 횟수. 실제 잘못된 수치를 막은 정당한 실패도 포함 |
| `input_tokens`, `output_tokens`, `total_tokens` | 공급자 응답에서 관측한 사용량. 사용량 없는 실패 응답은 청구량까지 알 수 없음 |
| `calls` | 모델 호출 시작 횟수. 실패한 요청도 포함 |
| `execution_seconds` | 사람 승인 대기를 제외한 업무 실행 시간 |
| `wall_active_seconds` | 비교 실행기에서 잰 준비·조사 작업의 경과 시간 |
| `status`, `error_type`, `blocking`, `warnings` | 완료·미승인·실패를 구별하고 원인 확인 |

각 오류 지표는 서로 겹칠 수 있다. 요청 실패가 업무 실패로 이어지는 경우 두 열에 모두 나타나므로 모든 오류 열을 합쳐 총 오류라고 해석하지 않는다. 도구 내부에서 처리된 모든 예외를 전부 세는 기능은 아니다. 실패한 실행을 포함한 평균과 초안 생성 수를 함께 봐야 한다. 일찍 실패한 모델은 토큰과 시간이 적어 보일 수 있다. API 비용은 집계하지 않는다.

프로세스를 강제 종료한 실행은 자동 재시도하지 않는다. 저장 상태를 확인하고 새 배치로 시작한다. 공급자 장애나 코드 변경 후 재실험할 때도 새 배치를 사용한다.
