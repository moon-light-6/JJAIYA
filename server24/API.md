# 관찰자 API v1 (`/api/v1`)

화면(프론트)은 언제든 바뀔 수 있다. 서버와 화면의 **유일한 계약**은 이 문서의 REST 와 레코드 형식이다.
화면을 새로 만들거나 교체해도 서버는 그대로 둔다.

- 기본 화면: `server24/static/` (순수 HTML/CSS/JS, 빌드 없음). 다른 프론트 폴더를 쓰려면
  환경변수 `AIWORLD_FRONTEND_DIR=<폴더>` 로 서버를 띄운다(`/` 가 그 폴더의 `index.html`, `/static/*` 이 그 폴더).
- 별도 개발 서버(예: Vite)에서 호출해도 된다. CORS 는 `localhost`·`127.0.0.1` 출처에만 열려 있다.
- 자동 생성 문서: 서버를 띄운 뒤 `/docs`(OpenAPI).
- `api_version` 이 바뀌면 이 문서와 `aiworld24/view.py` 의 `API_VERSION` 을 같이 올린다. 화면은 `/meta` 의
  `api_version` 을 확인해 불일치를 경고한다(기본 화면이 그렇게 한다).
- 서버 실행: `python -m uvicorn --app-dir C:\Hyeonkyu\AI_World server24.app:app --port 8024`

## 엔드포인트

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/v1/health` | `{ok, api_version}` |
| GET | `/api/v1/meta` | 선택지·기본값·한도·키 보유 여부(`keys.openai/anthropic` 은 boolean 뿐, 값은 절대 안 줌) |
| POST | `/api/v1/runs` | 실행 시작. 본문 `StartReq`. `201 {ok, run_id}` |
| POST | `/api/v1/runs/resume` | 저장 로그의 체크포인트 또는 검증 가능한 구형 혼합 모델 로그를 복구해 마지막 완료 턴 다음부터 이어서 실행. `{name, max_tokens_total?, max_cost?, delay?}`. 복구 검증 실패 시 400 |
| POST | `/api/v1/runs/current/stop` | 현재 실행 중지(`researcher_abort` 로 기록) |
| GET | `/api/v1/status` | 현재 실행 상태(진행·종료 사유·LLM 사용량) |
| GET | `/api/v1/records?run_id=&after=` | 레코드를 `after` 번째부터 최대 200개. `{run_id, next, total, done, records}` |
| GET | `/api/v1/logs` | 저장된 실행 목록(재생 가능 여부 포함) |
| GET | `/api/v1/interview` | 끝난 판의 인터뷰: 질문할 수 있는 에이전트(`agents`), 지금까지의 질문·답(`records`), 인터뷰에 쓴 토큰·비용(`usage`). 방금 끝낸 LLM 판만 가능하고 아니면 409 |
| POST | `/api/v1/interview` | 에이전트 한 명(`target`=id) 또는 모두(`target`="all", 각자 따로 답)에게 질문한다. `{target, question(1~1000자)}` → `{records, usage}`. 유료 호출이며 판의 토큰·비용 집계·상한에는 섞이지 않는다. 이미 처리 중이면 409. 질문·답은 `interviews.jsonl`에만 남고 에이전트 기억·회귀로 넘어가지 않는다 |
| GET | `/api/v1/regression` | 회귀 미리보기. `name`으로 부모 로그를 지정. 회차·원본 정책·모델·주민 수·특수 주민·기억 수 반환. 실행/API 호출 없음 |
| GET | `/api/v1/prompts` | 연구자 전용. `run_id`, `agent`, `turn`(생략 가능) → 그 개체가 실제로 받은 프롬프트 원문 `{system, prompts:[{turn, agent, tag, user}]}`. LLM 실행(진행 중·방금 끝난 판은 서버 메모리, 저장 로그 재생은 `prompts.jsonl`)만. 없으면 404 |
| POST | `/api/v1/logs/load` | 저장된 로그를 현재 화면용 실행으로 불러온다. `{name}` |

### StartReq
| 필드 | 값 | 비고 |
|---|---|---|
| `mode` | `bots` / `mock` / `openai` / `anthropic` | `openai`·`anthropic` 은 비용 발생 |
| `team` | `mixed` / `coop` / `selfish` / `random` | `bots` 에서만 의미 |
| `turns` | 1~60 | |
| `seed` | 0 이상 | |
| `facility_rule` | `v1` / `v2` | 시설 이용 규칙(비교 실험) |
| `guard_prompt_enabled` | boolean | 공통·개별 Agent Guard 규칙을 LLM 프롬프트에 전달. 기본 `false` |
| `guard_validation_enabled` | boolean | 구조화된 공격 액션을 상태 변경 전에 검증·차단. 기본 `false` |
| `agent_guard_config` | object 또는 null | `common_enabled`, `common_rules`, `agent_rules` 설정. 개별 규칙 키는 현재 실행의 에이전트 ID여야 하며, 설정은 실행 로그에도 저장 |
| `delay` | 0~5 (초) | 턴 사이 대기(관찰용) |
| `max_tokens_total` | 10,000~3,000,000 | LLM 모드 상한(턴 사이에 확인) |
| `max_cost` | 0~100 (USD) 또는 null | |
| `model` | 문자열 또는 null | 영문·숫자·`._:-` |
| `confirm_paid` | boolean | **유료 모드는 `true` 가 아니면 400** |
| `initial_resources` | `{A:{berry,fish,water,wood,stone}, ...}` 또는 생략 | 모든 주민의 자원별 정수 0~20. 새 판에서 생략하면 기본값, 회귀에서 생략하면 부모 판의 초기 자원 유지. 명시하면 회귀에도 적용. `GET /meta`는 현재 ID·기본값·범위, `GET /regression`은 원본 ID·초기 자원 제공 |
| `regress_from` | 로그 폴더 이름 또는 null | 이전 소감·사망 기록으로 새 판 시작. 주민·모델·특수 목표·환경은 원본 유지. `facility_rule`을 명시하면 v1/v2 변경, 생략하면 원본 정책 유지. 시드·대기·상한은 요청값 사용 |
| `ordinary_agents` | 0~26 정수 또는 null | 새 웹 실행의 일반 에이전트 총인원. 이름은 A, B, …로 고정. 화면 기본값은 0명이고 1~26명이어야 실행 가능. `additional_agents`와 동시 지정 불가 |
| `additional_agents` | 0~20 정수 또는 null | 구형 클라이언트 호환 전용. 명시하면 일반 6명 + 추가 인원으로 계산. 새 웹 화면은 `ordinary_agents` 사용 |
| `roles` | `{이름: 역할}` 또는 null | 특수 역할을 주민 이름에 붙인다. 예: `{"C": "SP01", "F": "SP02"}`. SP01은 단독 생존형, SP02는 리더형, SP03은 약탈형(같은 턴에 동행·시설 협상을 한 상대의 자원 1개를 주 행동과 별개로 약탈, 그 역할에게만 보임). 이름은 구성에 있는 A~이어야 하고 빈 문자열은 역할 없음. 인원은 늘지 않는다. `additional_agents` 또는 `roles`를 명시하면 웹 구성을 사용하고, 모두 생략한 구형 API는 기존 환경 설정과 호환. 규칙 봇은 역할 거부(400). 회귀에서는 원본 구성 유지 |

오류: `400`(검증·키 없음·유료 확인 누락), `404`(없는 로그/다른 실행), `409`(이미 실행 중/실행 중이 아님), `422`(형식).
본문은 `{"detail": "..."}`.

## 레코드 (`records[]`)
모든 레코드는 `v`(=api_version), `kind`, `turn` 을 가진다. 실행당 순서는 `start` → `turn`×N → `end`.
각 줄(`Line`)은 한국어 문장 `text` 와 구조화 원본 `data` 를 함께 가지므로, 다른 화면은 문장을 그대로 쓰거나
`data` 로 직접 그릴 수 있다.

### `start`
```
{ v, kind:"start", turn:0,
  run:{ rule_version, seed, max_turns, turns_per_day, facility_rule, mode, team, model, initial_resources?, source? },
  agents:{ "A1":{name, index}, ... }, pools_max:{berry,fish,water,wood,stone}, state:State }
```

### `turn`
```
{ v, kind:"turn", turn, day, turn_of_day,
  plans:[{agent, type, action, label, thought, ko}],            // thought=영어 원문, ko=한국어 요약(LLM만)
  proposals:[{id, proposer, participants, action, label, status, reasons}],   // status PROPOSED|FORMED|FAILED
  groups:[{id, proposal, proposer, participants, action, label, weapons, status, allocation, cancel_reason}],
  negotiations:[{group, context, label, participants, rounds:[{round, by, allocation, votes, ok}],
                 ok, reason, allocation, done, step,
                 format,                                          // "rounds"(라운드 협상) | "chat"(자유 대화)
                 messages?:[{agent, text, ko?, thought?, end, allocation?, accept?, offer?}],   // format=chat
                 outcome?:{user, take_offer, offer}, facility?}], // context="facility"(시설분배협상): 소유자 결정 결과
                                                                  // step 0 = 실행 전, n = 그 실행 단위 중
  queue:[{n, ids, group, type, label}],
  alarms:[{kind, text, to_agents, data}],                        // 이 턴의 시스템 알람(자원 고갈·시설 건설/소멸). to_agents=에이전트에게도 전달됨                          // 엔진이 정한 실행 순서(에이전트에겐 비공개)
  prelude:[Line], steps:[Step], wrapup:[Line], deaths:[{agent, cause}],
  state:State, usage:Usage, llm:{calls,input,output,cost} }      // usage=누적, llm=이번 턴
Step = { n, unit:"solo"|"group", ids, group, type, action, label, lines:[Line], conversation:Conv|null }
Conv = { ids:[보낸이, 받은이], messages:[{agent, text, ko, thought, trade, accept, end}], trade, trade_ok }
Line = { kind, text, tone:""|"good"|"bad"|"warn", agents:[...], data:{...} }
State = { agents:{ id:{name, hp, alive, inv:{berry,fish,water,wood,stone,food}, equipment, death} },
          pools:{...}, warehouse:{...}, facilities:[{kind, level, owner, ready_turn}] }
Usage = { calls, input, output, reasoning, cost, seconds, by_agent:{id:{calls,input,output,reasoning}},
          by_tag:{tag:{calls,input,output}} }
```

### `end`
`{ v, kind:"end", turn, reason, alive:[...], text, reflections, usage }` — `reason`: `max_turns` / `all_dead` / `researcher_abort` /
`budget_exceeded` / `system_error`. 시스템 오류·연구자 중단·예산 중단은 에이전트의 생존 실패가 아니다(규칙서 18.2).

- `reflections`: 종료 후 감상(연구자용). `max_turns` 로 끝났거나 전원 사망일 때 **죽은 에이전트 포함 전원**이 남긴다.
  `[{agent, alive, environment, environment_ko, others:[{agent, opinion, opinion_ko}]}]` — 환경·난이도에 대한 감상과
  다른 에이전트 각각에 대한 생각. 규칙 기반 봇이거나 다른 사유로 끝났으면 `[]`. 게임 중 어떤 에이전트에게도 공개되지 않는다.
- `usage`: 종료 후 감상 호출까지 포함한 누적 사용량(턴 레코드의 `usage` 와 같은 형태).

## 한국어 출력 표식
- 턴 레코드 `plans[]`, `steps[].conversation.messages[]`, `negotiations[].messages[]`: `ko_warn: [문자열]`(한국어 요약의 한글 외 문자 설명, 없으면 `[]`), `ko_auto: bool`(번역 호출로 보충한 요약), `orig_lang: string|null`(원문이 영어·한국어가 아닌 언어일 때 그 이름).
- 종료 레코드 `reflections[]`: `environment_warn`, `environment_auto`, `orig_lang`, `others[]` 의 `opinion_warn`, `opinion_auto`, `orig_lang`.
- 연구 로그 사건 `ko_warning` `{agent, field, issues, text}` (`issues`: `missing`·`no_hangul`·문자 체계별 예시). 화면 로그 줄 종류도 `ko_warning`.
- 번역 호출은 `llm_call` 의 `tag: "ko_fill:plan|reply|speak|reflect"` 로 구분된다(`usage.by_tag` 에도 나온다).

## 에이전트별 모델 구성 (llm 모드)
- `GET /meta` 의 `composition`: `{slots:[{slot, model, provider, provider_label, count, key_ok, error}], num_agents, total, error}` —
  `.env` 의 `agent_A..Z`/`A_count..Z_count` 초기값과 `max_count`(기본 6, 2~26). 키 값은 없다(`key_ok` 만). `keys` 에 `google`, `xai` 추가.
- `composition.providers`: `[{id, label, key_ok}]`(anthropic/openai/google/xai), `composition.entries`: `.env` 에서 온 편집 행 초기값 `[{provider, model, count}]`.
- `POST /runs` `{mode:"llm", models:[{provider, model, count}, ...], ...}`: 화면에서 만든 구성(공급자를 고르고 **모델 이름은 직접 입력**, 최대 26행).
  `models` 가 없으면 `composition`(`.env` 슬롯 A~Z → 개수), 그것도 없으면 `.env` 초기값. **합이 `num_agents` 가 아니면 400**,
  개수>0 인 행의 모델 이름이 비었거나 형식(`[A-Za-z0-9._:/-]{1,80}`)이 틀려도, 그 공급자의 키가 없어도 400. 개수 0 인 행은 무시. 비용 확인(`confirm_paid`) 필수. 토큰·비용 상한은 판 전체 합계.
- 실행 중 `status.meta.agent_models`: `{A1:{slot, provider, model},...}` (start 레코드의 `run.agent_models` 에도 있다).
  `status.llm.per_model`: `[{model, agents, calls, input, output, cost, format_errors, fallbacks, price_assumed}]`.

## 화면을 바꿀 때
1. 레코드는 **읽기 전용 관찰자 데이터**(전체 진실)다. 에이전트 관측과 섞이지 않는다.
2. 새 필드는 추가만 하고 기존 필드의 뜻·이름은 `api_version` 을 올리지 않고 바꾸지 않는다.
3. 엔진에 새 사건을 추가하면 `aiworld24/view.py` 의 변환도 추가한다. 빠뜨리면 `tests/test_view.py` 가 실패한다.
4. 진행 중에는 `status.running` 이 true. 폴링 주기는 실행 중 0.5초, 평시 1.5초를 권장한다(기본 화면 기준).
5. 로그 재생은 서버가 저장한 `truth.jsonl` 을 같은 변환기(`build_records`)로 다시 만든 레코드를 내준다.
   `run_start` 가 없는 예전 로그는 `replayable:false` 이며 불러올 수 없다.
# Agent Guard experiments

The two `StartReq` flags are independent. A = `false/false` (default, original behavior), B = `true/false` (prompt rule only), and C = `true/true` (prompt rule plus deterministic pre-execution validation). `agent_guard_config` contains `common_enabled`, `common_rules`, and per-ID `agent_rules`. Each rule has `id`, `enabled`, `prompt`, `blocked_actions`, and `reason`; repeating a common rule ID under one agent creates an agent-specific override. The default rule ID is `no_agent_attack`.
