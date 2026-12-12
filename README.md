# Kanana_Collector

이 저장소는 카카오톡에 통합된 AI 서비스 카나나(Kanana)의 대화 내역을 수집하고, 채팅 화면 형태로 재구성하는 디지털 포렌식 연구용 도구입니다.

| 파일 | 역할 |
|---|---|
| `mcqueen_probe.py` | 단말의 카카오톡 WebView 쿠키 DB에서 인증 쿠키(`_kawlt`)를 읽고, 카나나 대화 내역 API를 호출해 응답 JSON을 저장합니다 |
| `kanana_renderer.py` | 저장한 JSON을 카나나 채팅방 화면 형태의 HTML로 재구성합니다. 원본 필드가 화면에 모두 표시되었는지도 자동으로 대조합니다 |

> **주의**: 수사, 연구, 또는 본인 계정 분석처럼 정당한 권한이 있는 경우에만 사용하세요. 쿠키와 응답 JSON에는 실제 인증 정보와 대화 내용이 들어 있으므로 증거물과 같은 수준으로 취급해야 합니다.

## 요구 사항

- Python 3 (3.14에서 동작 확인)
- `mcqueen_probe.py`
  - 필수: `pip install requests`
  - `--http2` 옵션을 쓸 때만: `pip install "httpx[http2]"`
- `kanana_renderer.py`: 표준 라이브러리만 사용합니다
- 쿠키 추출: 루팅된 Android 단말과 `adb`

## 1. 쿠키 DB 추출

카카오톡 WebView의 쿠키 DB는 `/data/data/com.kakao.talk/app_webview/Default/Cookies`에 있습니다. 루트 권한으로 복사한 뒤 PC로 가져옵니다.

```cmd
adb shell "su -c 'cp /data/data/com.kakao.talk/app_webview/Default/Cookies /sdcard/_ck; chmod 666 /sdcard/_ck'"
adb pull /sdcard/_ck Cookies
adb shell "su -c 'rm -f /sdcard/_ck'"
```

- 이 명령은 Windows의 cmd나 PowerShell에서 실행하세요. Git Bash는 `/sdcard` 경로를 Windows 경로로 바꿔서 명령이 실패합니다.
- `_kawlt` 쿠키는 발급 후 약 21시간 동안만 유효합니다. 추출하기 직전에 단말에서 카나나 화면을 한 번 열어 두면 쿠키가 새로 발급됩니다.

## 2. 대화 내역 수집: `mcqueen_probe.py`

```cmd
python mcqueen_probe.py Cookies --size 50 --save
```

이렇게 실행하면 응답이 `response json\histories_YYYYMMDD_HHMMSS.json`에 저장됩니다. 이 폴더는 명령을 실행한 폴더 아래에 생깁니다.

### 옵션

| 옵션 | 설명 |
|---|---|
| `cookies_path` | `Cookies` 파일 또는 그 파일이 들어 있는 폴더의 경로 |
| `--size N` | 한 번에 받을 턴 수입니다. 기본값은 20입니다 |
| `--last-indexed-id ID` | 이 ID보다 이전의 턴부터 조회합니다 (아래 "이어서 조회하기" 참고) |
| `--save [경로]` | 응답 JSON을 저장합니다. 경로를 생략하면 `response json` 폴더에 자동 파일명으로 저장합니다 |
| `--minimal` | `_kawlt` 쿠키 하나만 보냅니다. 최소 인증 조건을 확인할 때 씁니다 |
| `-v` | 사용한 쿠키와 요청 설정을 출력합니다 |
| `--http2`, `--with-tano`, `--exclude 쿠키명 ...` | 앱이 보낸 원본 요청을 흉내 내는 실험용 옵션입니다. 평소 수집에는 필요하지 않습니다 |

실행이 끝나면 화면 마지막 부분에 `>>> lastIndexedId`, `>>> hasMore`, `>>> histories count`가 출력됩니다.

### 이어서 조회하기

- 서버는 가장 최근 턴부터 최신순으로 `size`개를 돌려줍니다. 더 오래된 턴이 남아 있으면 응답의 `hasMore` 값이 `true`입니다.
- 응답에 들어 있는 `lastIndexedId`를 다음 요청의 `--last-indexed-id`로 넘기면, 그 이전 턴을 이어서 받을 수 있습니다. 이렇게 이어 받을 때 겹치거나 빠지는 턴이 없는 것을 확인했습니다.
- `lastIndexedId`는 24자리 16진수입니다. 앞 8자리는 Unix 시각(초)입니다. 원하는 시각 T를 16진수 8자리로 바꾸고 뒤에 `0`을 16개 붙이면, T 이전의 턴부터 조회할 수 있습니다.

```cmd
python mcqueen_probe.py Cookies --size 10 --save
python mcqueen_probe.py Cookies --size 10 --last-indexed-id <앞 응답의 lastIndexedId> --save
```

### 주의

- `-v` 옵션을 쓰면 쿠키 값의 일부가 출력됩니다. 또한 `-v` 여부와 관계없이 요청 덤프에는 Cookie 헤더 전체가 출력됩니다. 실행 결과를 다른 곳에 붙여 넣을 때는 쿠키 값을 가리세요.
- 수집 단위는 턴(conversation)입니다. 시각은 턴마다 하나(`timestamp`, ms)만 기록되고, 턴 안의 개별 메시지에는 시각이 없습니다.

## 3. 화면 재구성: `kanana_renderer.py`

```cmd
python kanana_renderer.py "response json\histories_20261212_204500.json"
```

이 명령은 입력 파일 옆에 같은 이름의 `.html` 파일을 만듭니다. 입력을 생략하면 명령을 실행한 폴더의 `response json` 안에 있는 JSON을 모두 변환합니다.

### 옵션

| 옵션 | 설명 |
|---|---|
| `-o 경로` | 출력할 HTML 경로입니다. 입력이 파일 하나일 때만 씁니다 |
| `--theme auto\|v1\|v2` | 화면 양식입니다. `v1`은 26.4.x의 말풍선형, `v2`는 26.7.2 이후 화면입니다. `auto`(기본값)는 데이터를 보고 자동으로 고릅니다 |
| `--no-meta` | 포렌식 주석을 숨기고 앱 화면처럼만 보여 줍니다. 주석은 HTML 안에 그대로 남습니다 |
| `--no-images` | 상품·장소 썸네일을 외부에서 불러오지 않고 자리표시로 대신합니다 |

### 재구성하는 내용

- **메시지:** 사용자 질의(USER), 카나나 응답(LLM), 처리 상태(PROGRESS), 정확성 경고(WARN). LLM 응답의 마크다운(제목, 목록, 표, 인용, 굵게, 링크)은 화면 서식으로 바꿉니다
- **26.4.x 카드:** WELCOME, REMINDER, NUDGE, PLACE_CARD_LIST
- **26.7.2 이후 카드 (UI_CONTENT):**
  - 블록: TEXT, SUGGEST, ACTIONS, COMMERCE(상품), COLLECTION(장소 지도와 카드)
  - 출처 목록
  - 사용자 질의 없이 생성된 선제 제안(nudge)

### 포렌식 주석과 자동 대조

화면의 파란 상자는 실제 앱 화면에는 없는 정보입니다. 분석을 위해 덧붙였습니다.

- **턴마다:** 시각(KST, 밀리초까지), conversationId, threadId
- **리마인드:** 원본 채팅 링크(채팅방 이름, chatId, messageId)
- **대화 분석 요청:** 분석 기간과 analysisId
- **출처·상품·장소:** 출처 URL 목록, 상품 ID, 장소 좌표
- **문서 맨 위:** 원본 파일의 SHA-256, 재구성 시각, 그리고 아래 대조 결과

대조 결과는 실행할 때 콘솔에도 출력됩니다.

```
양식 v2 · 턴 32 · 메시지 표시 104/104 · 텍스트 필드 대조 409/409 · 미지원 형식 없음
```

- **메시지 표시:** 원본 메시지 중 화면에 표시한 수입니다
- **텍스트 필드 대조:** 원본 JSON에서 화면에 표시되어야 할 텍스트가 HTML에 실제로 나타나는지 확인한 결과입니다
- **미지원 형식:** 도구가 모르는 형식입니다. 이런 형식도 버리지 않고, 빨간 상자로 내용을 표시한 뒤 개수를 보고합니다

### 알아둘 점

- **지도:** 장소 지도는 응답에 들어 있는 위도·경도로 장소 위치를 표시한 그림입니다. 실제 지도 타일이 아닙니다.
- **썸네일:** 썸네일은 HTML을 열 때 카카오 CDN에서 불러옵니다. 증거 보고서처럼 외부 요청이 생기면 안 되는 경우에는 `--no-images`를 쓰세요.

## 확인한 환경

- 카카오톡 Android 26.4.1, 26.7.2, 26.10.2 (Galaxy S24, Android 15)
- 대화 내역 API: `https://mcqueen.kakao.com/api/v3/histories`

API는 서비스 측에서 예고 없이 바뀔 수 있습니다.
