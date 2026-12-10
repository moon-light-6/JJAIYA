# JJAIYA - SAI Research Office

사람 총괄 A와 계획수립 B, 딥리서치 수집 C, 검증 D, 보고서 작성 E 부서를 연결한다. 각 부서는 실무 구성원 두 명을 둔다. 기획 기준은 `docs/SAI_Research_Office_서비스_기획안_v3.pdf`다.

```text
사용자 요청
  → 계획 회의·조사 계획 생성
  → 사람의 계획 승인 대기
  → 자료 준비·검색·SQL·계산
  → 검증·중간 회의
      → 부족한 과제만 재조사 (상한 내)
  → 보고서 초안 작성
  → 작성 후 수치 재검증
  → 사람의 최종 승인 대기
      → 승인: 최종 보고서 저장
      → 반려: 보완 요청을 전달하고 재작업
```

## 코드 구조

| 경로 | 역할 |
| --- | --- |
| `src/fin_research/` | 기존 DeepResearch의 검색·계산·보고서·검증 코드 |
| `ai_world/` | SAI_World2의 실제 로컬 코드 스냅샷. 비밀 설정·실행 로그 제외 |
| `src/sai_research_office/` | 조직 변환, 부서 계약, 이벤트 기반 실행, 승인, 영구 기록, 실제 도구 어댑터 |
| `frontend/office/` | 로컬 사람 총괄용 관찰·승인 화면 |
| `scripts/run_office.py` | 화면·CLI·모의 시연 실행 진입점 |
| `tests/office/` | 승인·재조사·전달·저장·예산·API 통합 테스트 |
| `data/office/` | SQLite 실행 상태·이벤트, 승인 전 초안과 승인 후 보고서. Git 제외 |

`ai_world/SOURCE_SNAPSHOT.json`에 원본 브랜치·커밋과 파일 해시를 기록했다. 로컬 수정 및 Git 미관리 `verification_lab` 코드도 포함했다. 기존 가상 사무실의 예산 교환 실험(`verification_lab/office`)과 조직·자원 모듈(`verification_lab/ai_office`)은 서로 다르다.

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

화면에서 **실제 실행**을 선택한다. 계획 생성부터 기존 Brief 모델을 호출하므로 비용이 발생한다. 계획 승인이 없으면 원문 수집·Researcher 실행은 시작하지 않는다.

- 계획: 기존 `brief_node`의 조사 계획을 사용하고 자동 조사 라우팅은 실행하지 않는다.
- 자료 준비: 지정 접수번호의 기업·사업연도 소속을 확인한 뒤 기존 `prepare_data`를 사용한다. 로컬·공용 색인이 없으면 기존 임시 수집 기능을 사용한다.
- 수집: 기존 다중 도구 Researcher를 호출한다. 같은 실행의 근거 장부·연구 세션과 이전 Finding을 유지한다.
- 검증: 수집 결과와 작성 후 보고서에 기존 주장 추출·DB 비교 그래프를 각각 적용한다. 통합 경로에서는 `small` 모델을 사용해 GPT로 검증한다. 기존 Qwen 코드는 보존했다.
- 작성: 기존 목차·작성 노드에 검증 결과와 한계를 전달한다.
- 여러 기업: 기업별로 조사·검증하며 합친 보고서의 근거 ID에 기업·공시 키를 붙인다. 별도의 비교 추론 모델은 아직 추가하지 않았다.

계획은 현재 DeepResearch의 네 재무 주제 템플릿을 사용한다. 사용자 목적은 계획 입력에 전달하지만 임의 분야의 자유 주제 계획까지 구현했다는 의미는 아니다.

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

## 산출물과 확인 범위

- `data/office/office.sqlite3`: 요청·계획·부서 산출물·검증 이력·사람 결정·이벤트 저장.
- `data/office/실행ID/draft.md`, `draft_rN.md`: 승인 전 최신 초안과 수정 회차별 초안.
- `data/office/실행ID/report.md`: 최종 승인 후에만 생성하는 Markdown 보고서. 자동 PDF 출력은 아직 없다.
- 호출·토큰은 기존 모델 콜백의 관측값이고 실제 청구 금액은 계산하지 않는다. 토큰 한도는 호출 전 관측 누적량 기준이어서 한 번의 응답에서 초과할 수 있다. 실행 중 시간은 승인 대기 시간을 제외하고 누적한다.
- 회의 이벤트는 안건·업무·산출물 공유 기록이다. 12개 AI가 각자 독립적으로 대화·협상하는 자율 회의 엔진을 구현한 것은 아니다. 부서 업무는 기존 모델·도구가 수행하고 역할·담당자 ID로 기록한다.
- 의미·인과 해석 전체를 자동 검증하지 않는다. 실제 실행은 사람의 해석 검토가 필요하다는 경고를 남긴다. 검증 부서는 항상 실행하며 개선 기술 ON/OFF 비교 실험은 후속 범위다.
- 로컬 운영용이며 로그인·사용자 권한 인증은 없다. 승인자 이름은 입력 기록이다. 외부 공개 서비스로 배포하기 전 인증이 필요하다.
- 승인 대기 상태는 재시작 후 복원한다. 처리 도중 프로세스가 강제 종료되면 자동 재실행하지 않는다. 실행 잠금·부분 산출물을 확인하고 새 실행으로 재시작한다. 실제 도구 호출의 중간 재개는 후속 범위다.

## 테스트

```cmd
.venv\Scripts\python.exe -X utf8 -m pytest tests\office -q --import-mode=importlib
```

테스트는 외부 API를 호출하지 않는다. 실제 LLM·DART·PostgreSQL·Chroma의 최신 연결 상태와 실제 재무 정확도는 별도로 확인해야 한다. 기존 DeepResearch 테스트는 `tests/`에, AI World 원본 테스트는 `ai_world/tests/`와 `ai_world/verification_lab/tests/`에 보존했다.
