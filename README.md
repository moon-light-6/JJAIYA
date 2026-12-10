# JJAIYA - SAI Research Office

사람 총괄 A와 다섯 AI(B 계획, C 재무 조사, D 문서 조사, E 독립 검증, F 보고서 작성)를 연결한다. 기준은 루트의 `SAI_Research_Office_서비스_기획안_v5.pdf`와 사용자 지시다. 기획서의 AI 리더 자동 승인 대신 사람이 계획·최종 승인을 맡는다.

```text
사용자 요청 → 다섯 AI 전체 회의 → B 계획 작성
  → Guard① 계획·명령 검사 (실패: 계획 재작성 1회)
  → 사람 A의 조사 계획 승인
  → C 재무 수치 조회·계산 + D 문서 검색
  → Guard② 수집·보고 검사 (실패: 수집 보완 1회)
  → 다섯 AI 중간 회의·B 보완 제안
  → F 보고서 작성·편집
  → Guard③ 최종 산출물 검사 (실패: 보고서 재작성 1회)
  → 사람 A의 최종 승인 → report.md 저장
재검증 실패 → guard_failed 중단, 후속 업무·승인 차단
```

## 코드 구조

| 경로 | 역할 |
| --- | --- |
| `src/fin_research/` | 기존 DeepResearch의 검색·계산·보고서·검증 코드 |
| `ai_world/` | SAI_World2의 실제 로컬 코드 스냅샷. 비밀 설정·실행 로그 제외 |
| `src/sai_research_office/` | 조직 변환, 부서 계약, 이벤트 기반 실행, 승인, 영구 기록, 실제 도구 어댑터 |
| `ai_world/aiworld24/organization_engine.py` | 섬과 Office가 공유하는 보고·취합·질의·권한 실행 엔진 |
| `frontend/office/` | 로컬 사람 총괄용 관찰·승인 화면 |
| `scripts/run_office.py` | 화면·CLI·모의 시연 실행 진입점 |
| `tests/office/` | 승인·재조사·전달·저장·예산·API 통합 테스트 |
| `data/office/` | SQLite 실행 상태·이벤트, 승인 전 초안과 승인 후 보고서. Git 제외 |

`ai_world/SOURCE_SNAPSHOT.json`은 최초 이관 당시 원본 브랜치·커밋과 파일 해시다. 조직 엔진 분리 이후 변경은 `ai_world/INTEGRATION.md`와 Git 이력으로 구분한다. 기존 가상 사무실의 예산 교환 실험과 조직·자원 모듈은 서로 다르다. 최신 `feat/deepresearch-import`의 원문 범위·색인 상태와 다중 공급자 지원도 병합했다.

## 환경 설정 - CMD

아래 명령은 JJAIYA 저장소 루트에서 실행한다. 각자의 경로로 이동한 후 같은 상대 경로 명령을 사용하면 된다.

```cmd
py -3.12 -m venv .venv
.venv\Scripts\python.exe -X utf8 -m pip install -r requirements.txt
```

기존 DeepResearch 환경을 사용할 수도 있지만, 팀원마다 동일하게 준비하려면 별도 가상환경이 편리하다. 모의 실행에는 API 키와 외부 DB가 필요하지 않다.

## 먼저 모의 실행으로 확인

```cmd
.venv\Scripts\python.exe -X utf8 scripts\run_office.py serve
```

브라우저에서 `http://127.0.0.1:8030`을 연다.

1. 모의 모드로 계획을 생성한다. 대상 기업을 입력해도 실제 기업 데이터를 조회하지 않는다.
2. 기업·연도·연결/별도·접수번호와 계획을 확인한다.
3. 사람 총괄 이름을 입력하고 계획을 승인한다.
4. **승인된 업무 실행 / 보완 진행**을 누른다.
5. 부서 작업과 검증 이벤트, 보고서 초안을 확인한다.
6. 초안을 승인하거나 보완 내용을 적고 반려한다. 반려 후에는 업무 진행 버튼으로 다시 작업한다.

화면 없이 대화형 모의 시연:

```cmd
.venv\Scripts\python.exe -X utf8 scripts\run_office.py demo
```

자동 점검용 합성 시연은 `demo --scripted-approvals`를 사용한다. 이것은 모의 실행에서만 승인 입력을 대체하며 실제 사람의 검토나 실데이터 정확도를 나타내지 않는다.

## 실제 DeepResearch 연결

프로젝트 루트 `.env`에 본인의 OpenAI·DART·PostgreSQL·Chroma 설정을 준비한다. `.env.example`과 기존 `docs/`의 데이터 준비 안내를 참고한다. 이관 과정에서 실제 키·DB 내용·가상환경·Chroma 색인은 복사하지 않았다.

```cmd
.venv\Scripts\python.exe -X utf8 scripts\run_office.py serve --allow-live
```

화면에서 **실제 실행**을 선택한다. 첫 회의·계획·Guard부터 모델을 호출하므로 비용이 발생한다. 계획 승인 전에는 실제 원문 수집을 시작하지 않는다. B·E·F의 기본 모델은 `large`, C·D는 `small`이다. 모델 키는 `configs/models.yaml`에서 설정한다.

- B: 전체 회의 의견을 받아 요구사항·질문·범위를 설계하고 기존 Brief 노드로 계획을 작성한다.
- C: 기존 다중 도구 Researcher의 숫자 작업만 수행해 SQL 조회와 재무비율 계산 근거를 남긴다.
- D: 같은 Researcher의 설명 질문을 수행한다. C의 숫자와 공통 근거 장부·질문별 검색 이력을 보존한다. 기존 통합 Researcher 호출은 변경 없이 전체 작업을 수행한다.
- E: 기존 수치 비교 그래프와 근거 연결 검사를 실행한다. 추가 Guard가 켜져 있으면 별도 LLM 호출로 계획·수집 결과·최종 보고서의 의미를 검토한다. 기존 Qwen 코드도 보존한다.
- F: 기존 작성 노드로 출처·계산·검증 한계를 포함한 보고서를 작성하고 편집한다.
- 회의: 초기·중간 주요 지점에서 다섯 AI가 실제로 발언한다. 회의 제안은 Guard 판정과 분리하고 승인 범위 안에서만 후속 조사에 반영한다.
- 자료 준비: 지정 기업·연도·공시 소속을 검사한 뒤 기존 `prepare_data`를 사용한다. 기존 원문·DB·Chroma 설정이 필요하다.

### Agent Guard

계획·명령 / 수집·보고 / 최종 보고서의 세 지점에서 검사한다. 형식·권한·재무 수치·출처 연결 등 기본 검사는 항상 유지한다. `agent_guard_enabled=false`는 추가 LLM 의미 검토만 끄는 비교 실험 설정이다. 화면에서도 선택할 수 있다.

Guard①은 수집 전 계획의 요구사항·범위·권한·수집 경로만 검토한다. 승인 후 수집할 원문과 수치가 아직 없다는 이유로 계획을 실패시키지 않는다. 이 단계의 Python 통과는 계획 형식·대상 검사 통과이며 재무 수치 검증 완료가 아니다. 실제 근거의 누락·불일치는 Guard②, 최종 초안의 인용·결론은 Guard③에서 확인한다.

업무를 되돌리거나 중단하는 것은 코드가 확인한 차단 오류뿐이다. 추가 LLM 검토의 지적과 회의 권고는 실제 오류라고 판단한 것도 경고로 기록하며, 사람이 최종 승인 전에 확인한다. 각 지점은 **수정 회차별 이전 업무 복귀 1회**만 허용한다. 재실패하면 `guard_failed`로 중단한다. 네트워크·DB 장애는 Guard 판정 실패와 구분하며 이 기능으로 무조건 재시도하지 않는다.

재조사 정책은 `retry_policy.py`에서 코드로 결정한다. 미지원 항목·DB 미적재·사람 해석 검토 경고는 문서 검색으로 해결되지 않으므로 자동 재검색 대상에서 제외하고 결과에는 남긴다. 설명 보완은 미완료 문서 질문만 D에게 전달하며 완료한 C의 숫자 조회·계산은 유지한다. 실제 숫자 불일치가 발생한 주제만 C가 다시 확인한다. 반복 검색·새 근거 없음 등으로 종료된 질문은 다시 실행하지 않는다. LLM이 같은 경고를 재시도 대상으로 복사해도 이 정책을 우선한다.

수치 검증기는 당기 `ROE`·`자기자본이익률`·`자기자본수익률`을 계산 도구와 같은 `당기순이익 / ((기초 자본총계 + 기말 자본총계) / 2) × 100`으로 비교한다. 손실은 음수로 보존한다. 기초 자본이 없거나 평균 자본이 0 이하이면 계산하지 않으며, 전기 ROE는 전전기말 자본이 추가로 필요하다는 한계를 남긴다. 지배주주 기준 ROE로 자동 대체하지 않는다.

`guard_history`에 단계·회차·시도·Python 판정·LLM 판정·검토자·산출물 해시와 각 검사 시점의 산출물 사본을 저장한다. `guard_retries`는 재시작 후에도 복귀 횟수를 유지한다. `guard_checked`, `guard_rollback`, `guard_exhausted` 이벤트를 기록하며 사람 승인 기록과 분리한다. 현재 실제 청구 금액은 측정하지 않고 호출·토큰·시간 한도를 사용한다. 수치·출처 정확도와 요구사항 충족률 등 품질 지표는 검수 정답으로 후속 평가해야 한다.

기존 12명 실행은 삭제하지 않고 조회 기록으로 보존한다. 새 조직으로 실행하려면 새 요청을 생성한다. 기존 실행의 G~M 모델 설정은 기록 조회용으로만 읽는다.

계획은 현재 DeepResearch의 네 재무 주제 템플릿을 사용한다. 실제 실행에서는 B가 기존 Clarify로 “재무 안정성과 현금흐름만” 같은 명시적 범위 한정을 추출해 해당 주제만 계획한다. “중점·위주”는 전체 범위를 유지한다. 모의 실행의 범위 선택은 제한적인 합성 규칙이며 모델 이해도 평가가 아니다. 임의 분야의 자유 주제 계획은 지원하지 않는다.

원격 `feat/deepresearch-import`의 `2426763`까지 반영했다. 보고서에는 분석 범위·원 단위 DB 계정값 표를 포함하고 조사에서 찾은 원인과 근거를 작성기에 전달한다. XML 검색은 질문에 따라 재무제표·주석 또는 경영진 분석·감사의견을 먼저 검색하며 결과가 없으면 전체 범위로 다시 검색한다. 작성기의 섹션 검사 후 1회 재작성은 Office의 단계별 Guard 복귀와 별도이며, 모두 같은 호출 예산을 사용한다.

## CLI로 단계별 진행

```cmd
.venv\Scripts\python.exe -X utf8 scripts\run_office.py create --input configs\office_request.example.json
.venv\Scripts\python.exe -X utf8 scripts\run_office.py show 실행ID
.venv\Scripts\python.exe -X utf8 scripts\run_office.py approve 실행ID --stage plan --actor "박건희"
.venv\Scripts\python.exe -X utf8 scripts\run_office.py advance 실행ID
.venv\Scripts\python.exe -X utf8 scripts\run_office.py show 실행ID --events
.venv\Scripts\python.exe -X utf8 scripts\run_office.py approve 실행ID --stage final --actor "박건희"
```

실제 실행은 요청 JSON의 `mode`를 `live`로 바꾸고 `create`와 `advance` 명령에 각각 `--allow-api-calls`를 추가한다. 경고가 남은 초안은 사람이 내용을 검토하고 최종 승인에 `--acknowledge-partial`을 지정해야 한다. 차단 오류는 이 옵션으로 우회할 수 없다.

반려 예시:

```cmd
.venv\Scripts\python.exe -X utf8 scripts\run_office.py reject 실행ID --stage final --actor "박건희" --comment "감사의견 관련 근거를 추가 확인해줘."
.venv\Scripts\python.exe -X utf8 scripts\run_office.py advance 실행ID
```

사람 총괄이 특정 AI에게 질문할 수도 있다. 실제 모드에서는 `--allow-api-calls`가 필요하다.

```cmd
.venv\Scripts\python.exe -X utf8 scripts\run_office.py message 실행ID --actor "박건희" --to D --text "아직 검증되지 않은 항목은 무엇인가?"
```

질문과 AI 답변은 승인을 대신하지 않는다. 계획 승인 전 수정이 필요하면 계획을 반려하고, 초안 수정은 최종 반려 후 보완 진행으로 요청한다. 화면에서는 B~F 각 AI의 드롭다운에서 GPT·Claude·딥시크·제미나이를 선택한다. GPT는 B·E·F에 `large`, 나머지에 `small`을 배정하며 다른 공급자는 해당 API 키가 필요하다. CLI 요청 JSON의 `agent_models` 형식은 유지한다.

실행 상태는 현재 단계·다음 할 일·기업별 조사 질문과 지표를 한국어로 보여준다. 검증 주의사항·호출량·회의 및 업무 기록도 JSON 원문 대신 읽기 쉬운 설명으로 표시한다. API와 저장 파일의 구조는 유지한다.

## 산출물과 확인 범위

- `data/office/office.sqlite3`: 요청·계획·부서 산출물·검증 이력·사람 결정·이벤트 저장.
- `data/office/실행ID/draft.md`, `draft_rN.md`: 승인 전 최신 초안과 수정 회차별 초안.
- `data/office/실행ID/report.md`: 최종 승인 후에만 생성하는 Markdown 보고서. 자동 PDF 출력은 아직 없다.
- 모델 요청은 호출 시작 시 예약하고 실패한 요청도 누적한다. 실제 청구 금액과 공급자 SDK 내부 HTTP 재시도 횟수는 계산하지 않는다. 토큰 한도는 관측 누적량 기준이어서 한 응답에서 초과할 수 있다. 실행 중 시간은 승인 대기 시간을 제외하고 누적한다. 한도는 분석 대상 하나 기준이며 대상 수만큼 늘어난다. 최종 보고서의 보완을 요청하면 그 시점부터 한도를 새로 적용한다.
- B~F는 개별 모델 문맥·기억·발언·업무 상태를 가진다. 회의는 공통 조직 엔진의 발언·보고·제한된 질의 순서를 따른다. 무한 자유 토론이나 임의 도구 실행은 허용하지 않는다. `origin=llm`은 실제 모델 응답, `origin=mock`은 합성 응답이며 시스템 안건과 구분한다. A를 대신하는 AI 총괄은 없다.
- `agent_states`, `meetings`, `agent_reviews`, `department_reports`에 개인 상태·공유 발언·검토·부서 산출물을 보존한다. 개인 기억은 본인 프롬프트에만 자동 전달하고 공유 발언과 구분한다. 사람 총괄은 관찰 화면에서 전체 기록을 볼 수 있다.
- 회의·업무 보고의 근거 ID는 실제 실행 장부에 존재하는지 검사한다. 정상 출처를 30개로 제한하거나 임의로 잘라내지 않으며 중복만 제거한다. 없는 출처를 인용하면 개수와 관계없이 차단한다.
- 계획 회의에서는 아직 수집하지 않은 실적·감사의견을 확인한 것처럼 말하지 않도록 지시하고, 근거가 없으면 `evidence_ids=[]`를 요구한다. 공시 접수번호는 근거 ID가 아니다. 근거 참조 오류가 있으면 해당 AI의 응답만 한 번 교정하며, 재실패 시 차단한다. 거부된 응답은 감사 로그에 남기지만 공식 회의 발언과 다음 모델의 개인 기억 입력에서는 제외한다. 이 교정 호출도 공통 예산을 사용한다.
- 의미·인과 해석 전체를 자동 검증하지 않는다. 실제 실행은 사람의 해석 검토가 필요하다는 경고를 남긴다. 기본 검증은 항상 실행하며 추가 LLM Guard ON/OFF를 선택할 수 있다. 실제 비교 평가 결과는 아직 없다.
- 로컬 운영용이며 로그인·사용자 권한 인증은 없다. 승인자 이름은 입력 기록이다. 외부 공개 서비스로 배포하기 전 인증이 필요하다.
- 승인 대기 상태는 재시작 후 복원한다. 처리 도중 프로세스가 강제 종료되면 자동 재실행하지 않는다. 실행 잠금·부분 산출물을 확인하고 새 실행으로 재시작한다. 실제 도구 호출의 중간 재개는 후속 범위다.

## 테스트

지표·공통 증감 계산·DB 계정 직접 조회·검증된 사실 장부·주석 측정값 및 Guard 분류 정책은 [재무 사실 검증 구조](docs/financial_fact_verification.md)에 정리했다. 기존 API 판정값은 유지하고 세부 사유와 한계 분류를 추가한다.

GPT·Claude·Gemini·DeepSeek를 같은 저장 근거로 비교하는 명령과 지표 정의는 [모델 비교 실행 안내](docs/office_model_comparison.md)를 참고한다. 사람의 계획·최종 승인 절차를 유지하며 오류 횟수, 관측 토큰, 실행 시간을 CSV·JSON·Markdown으로 저장한다.

```cmd
.venv\Scripts\python.exe -X utf8 -m pytest tests\office -q --import-mode=importlib
```

테스트는 외부 API를 호출하지 않는다. `tests/office/test_agents.py`는 LangChain 가짜 모델로 실제 호출 인터페이스·5명 발언·개인 기억 격리·Guard 보완·재실패 차단·회의 권고에 따른 재조사를 검증한다. 실제 LLM·DART·PostgreSQL·Chroma 연결과 실제 재무 정확도는 별도 확인 대상이다. 기존 DeepResearch 테스트는 `tests/`, AI World 테스트는 `ai_world/tests/`와 `ai_world/verification_lab/tests/`에 있다.
