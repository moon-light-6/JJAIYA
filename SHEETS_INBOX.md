## 개인별 최초 설정 및 Google OAuth 인증

팀원 6명은 각자의 PC에서 개인 Google 계정으로 OAuth 인증을 진행해야 한다.

모든 팀원의 Google 계정은 Google Cloud OAuth 앱의 테스트 사용자로 사전 등록되어 있다. 또한 각 계정에는 팀 공용 스프레드시트의 편집 권한이 있어야 한다.

### 1. 개인 설정 파일 생성

프로젝트 루트에서 예시 설정 파일을 복사한다.

```cmd
copy google_sheets.export.example.json google_sheets.export.json
```

생성된 `google_sheets.export.json`에는 팀 공용 스프레드시트 ID와 OAuth 설정이 포함되어 있다.

### 2. OAuth 클라이언트 파일 준비

Google Cloud Console에서 발급한 OAuth 데스크톱 클라이언트 JSON을 프로젝트 루트에 배치한다.

파일명은 반드시 다음과 같이 지정한다.

```text
oauth_client.json
```

모든 팀원은 동일한 Google Cloud 프로젝트에서 발급된 OAuth 클라이언트를 사용한다.

### 3. 개인 Google 계정 인증 및 토큰 발급

프로젝트 루트에서 다음 명령어를 실행한다.

```cmd
python scripts/sheets_login.py
```

실행하면 Google 계정 로그인 브라우저가 열린다.

1. 본인이 사용할 Google 계정을 선택한다.
2. OAuth 권한 요청 화면에서 접근을 승인한다.
3. 인증이 완료되면 프로그램이 개인 OAuth 토큰을 로컬에 저장한다.

인증 성공 시 다음과 같은 메시지가 출력된다.

```text
[인증] OAuth 로그인을 완료했습니다.
토큰은 이 PC에 저장했습니다.
```

### 4. 개인 토큰 확인

인증이 완료되면 프로젝트 루트에 다음 파일이 자동 생성된다.

```text
.google_sheets_oauth_token.json
```

토큰은 PC별·사용자별로 개별 발급하며 다른 팀원의 토큰을 복사해서 사용하지 않는다.

### 5. 개인별 필수 파일

각 팀원의 프로젝트 루트에는 다음 파일이 준비되어 있어야 한다.

| 파일 | 용도 | Git 업로드 |
|---|---|---|
| `google_sheets.export.json` | 개인 설정 | 금지 |
| `oauth_client.json` | OAuth 클라이언트 정보 | 금지 |
| `.google_sheets_oauth_token.json` | 개인 인증 토큰 | 금지 |

세 파일 모두 `.gitignore` 정책에 따라 GitHub에 업로드하지 않는다.

### 6. 인증 및 접근 테스트

인증이 완료되면 로컬 로그를 이용해 Google Sheets 접근을 확인한다.

```cmd
python scripts/sheets_sync.py push <run_id> --dry-run
```

미리보기에서 실행 ID 조회와 기존 시트 데이터 비교가 정상적으로 이루어지면 인증 및 접근 테스트가 완료된 것이다.

이후 실제 반영은 다음 명령어로 진행한다.

```cmd
python scripts/sheets_sync.py push <run_id>
```

### 주의사항

- 모든 팀원은 본인이 사용할 Google 계정으로 인증한다.
- Google 계정은 OAuth 앱의 테스트 사용자로 등록되어 있어야 한다.
- Google 계정에 팀 스프레드시트 편집 권한이 있어야 한다.
- OAuth 토큰 파일은 개인 PC에만 보관한다.
- 다른 PC에서 발급받은 토큰을 공유하거나 GitHub에 업로드하지 않는다.
- 이미 다른 Google 계정으로 발급된 토큰이 있다면 해당 계정으로 계속 인증되지 않도록 기존 토큰을 정리한 후 다시 로그인한다.
- OAuth 인증은 PC별 최초 1회 진행한다. 토큰이 만료되거나 인증이 취소된 경우 다시 인증한다.