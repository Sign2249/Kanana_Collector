# Kanana_Collector

이 저장소는 카카오톡에 통합된 AI 서비스 카나나(Kanana)의 대화 내역을 수집하고, 채팅 화면 형태로 재구성하는 디지털 포렌식 연구용 도구입니다.

| 파일 | 역할 |
|---|---|
| `mcqueen_probe.py` | 단말의 카카오톡 WebView 쿠키 DB에서 인증 쿠키(`_kawlt`)를 읽고, 카나나 대화 내역 API를 호출해 응답 JSON을 저장합니다. 한 번 조회, 연속 조회, 기간 조회를 지원합니다 |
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
| `--version` | 도구 버전을 출력합니다 |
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

### 연속 조회와 기간 조회 (1.1.0)

아래 옵션 중 하나라도 지정하면 `lastIndexedId`로 이전 턴을 자동으로 이어서 조회합니다.

| 옵션 | 설명 |
|---|---|
| `--all` | `hasMore`가 `false`가 될 때까지 이어서 조회합니다 |
| `--start "YYYY-MM-DD[ HH:MM[:SS]]"` | 시작 시각(KST, 포함). 페이지에서 가장 오래된 턴이 이 시각보다 이전이면 멈춥니다 |
| `--end "YYYY-MM-DD[ HH:MM[:SS]]"` | 종료 시각(KST, 포함). 이 시각으로 첫 커서를 만듭니다. 입력한 단위의 끝까지 포함합니다(`21:00` → 21:00:59.999) |
| `--max-pages N` | 최대 요청 횟수입니다 |
| `--margin 초` | `--end`로 첫 커서를 만들 때 더하는 여유 시간입니다. 기본값은 600초입니다 |
| `--delay 초` | 요청 사이 대기 시간입니다. 기본값은 0.5초입니다 |

```cmd
python mcqueen_probe.py Cookies --size 20 --all --save
python mcqueen_probe.py Cookies --size 20 --start "2026-12-13 00:00" --end "2026-12-13 23:59:59" --save
```

기간 조회는 다음 순서로 처리합니다.

1. 종료 시각에 여유 시간을 더한 시각으로 `lastIndexedId`를 만들어 조회를 시작합니다.
2. 응답의 `lastIndexedId`로 이전 턴을 이어서 조회합니다. 페이지에서 가장 오래된 턴의 `timestamp`가 시작 시각보다 이전이 되거나 `hasMore`가 `false`가 되면 멈춥니다.
3. 받은 턴을 `conversationId` 기준으로 중복 확인한 뒤, `timestamp`가 시작 시각 이상, 종료 시각 이하인 턴만 저장합니다.

여유 시간을 두는 이유는 다음과 같습니다. 응답의 `lastIndexedId`가 가리키는 시각은 해당 턴의 `timestamp`보다 늦을 수 있습니다. 2026-12-13 캡처에서는 최대 약 13초 늦었습니다. 커서를 종료 시각에 딱 맞추면 종료 직전의 턴이 빠질 수 있습니다. 그래서 여유 시간만큼 뒤에서 시작하고, 기간 판정은 턴의 `timestamp`로 합니다.

`--save`를 쓰면 `response json\collect_YYYYMMDD_HHMMSS\` 폴더에 다음이 저장됩니다.

- `pages\page_001.json` …: 서버 응답 본문을 바이트 그대로 저장한 파일입니다
- `histories[_시작-종료].json`: 기간 안의 턴만 모은 파일입니다. API 응답과 같은 형식이라 `kanana_renderer.py`로 바로 재구성할 수 있습니다. `collection` 항목에는 다음이 들어갑니다.
  - 도구 버전, 기간, 멈춘 이유
  - 수신·중복·선택 턴 수
  - 페이지마다 요청 커서, 응답 `lastIndexedId`, `hasMore`, SHA-256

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

### 포렌식 주석과 자동 대조

화면의 파란 상자는 실제 앱 화면에는 없는 정보입니다. 분석을 위해 덧붙였습니다.

- **턴마다:** 시각(KST, 밀리초까지), conversationId, threadId
- **리마인드·일정 카드:** 원본 채팅 링크(chatId, messageId와 그 ID로 산출한 발신 시각, threadId), 일정 시각, 생성 주체(trigger), reminderId, ⋮ 메뉴 항목, 화면에 표시되지 않는 동작
- **대화 분석 요청:** 분석 기간과 analysisId
- **출처·상품·장소:** 출처 URL 목록, 상품 ID, 장소 좌표
- **문서 맨 위:** 원본 파일의 SHA-256, 재구성 시각, 그리고 아래 대조 결과

대조 결과는 실행할 때 콘솔에도 출력됩니다.

```
양식 v2 · 턴 32 · 메시지 표시 104/104 · 텍스트 필드 대조 409/409 · 미지원 형식 없음
```

- **메시지 표시:** 원본 메시지 중 화면에 표시한 수입니다
- **텍스트 필드 대조:** 원본 JSON에서 화면에 표시되어야 할 텍스트가 앱 화면 부분에 실제로 나타나는지 확인한 결과입니다.
  - 파란 주석 상자와 빨간 미지원 상자는 대조에서 뺍니다. 그래서 도구가 처리하지 못한 형식은 불일치로 집계됩니다(1.1.0).
  - 앱이 화면에 쓰지 않는 값은 대조 대상이 아닙니다. 예: `LINK_KAKAOCHAT`의 label·chatName, `REMINDER_DELETE`의 label.
  - 이 대조는 원본 텍스트가 빠짐없이 표시되었는지를 확인합니다. 배치·모양이 앱과 같은지까지 확인하는 것은 아닙니다.
- **미지원 형식:** 도구가 모르는 형식입니다. 이런 형식도 버리지 않고, 빨간 상자로 내용을 표시한 뒤 개수를 보고합니다

### 일정 카드 (CALENDAR_BLOCK, 26.10.2)

26.10.2 카나나 웹 클라이언트의 일정 카드 처리를 따랐습니다. 근거는 2026-12-12 단말 WebView 캐시에 있던 `kanana.kakao.com/chat` 번들입니다.

- **상태 문구:** 일정 시각(`message.status.timestamp`)과 턴 시각의 달력 날짜 차이로 정합니다.
  - 같은 날은 `오늘`, 1~3일 뒤는 `D-n`, 그 밖은 `M월 d일`로 표시합니다.
  - 0~3일이면 파란색으로 강조합니다.
- **버튼:**
  - `LINK_KAKAOCHAT`은 label과 관계없이 `채팅 보기`로 표시합니다.
  - `LINK_URL` 등은 label로 표시합니다.
  - `REMINDER_DELETE`(그만보기)는 앱 화면에 나타나지 않으므로 주석에만 남깁니다.
- **⋮ 메뉴:** 편집하기, 공유하기, 톡캘린더 등록하기, 평가하기(trigger가 ON_DEVICE·AGENT일 때), 삭제하기입니다.

### 알아둘 점

- **지도:** 장소 지도는 응답에 들어 있는 위도·경도로 장소 위치를 표시한 그림입니다. 실제 지도 타일이 아닙니다.
- **썸네일:** 썸네일은 HTML을 열 때 카카오 CDN에서 불러옵니다. 증거 보고서처럼 외부 요청이 생기면 안 되는 경우에는 `--no-images`를 쓰세요.

## 확인한 환경

- 카카오톡 Android 26.4.1, 26.7.2, 26.10.2 (Galaxy S24, Android 15)
- 대화 내역 API: `https://mcqueen.kakao.com/api/v3/histories`

API는 서비스 측에서 예고 없이 바뀔 수 있습니다.

## 버전

| 버전 | 내용 |
|---|---|
| 1.0.0 (커밋 `3d173ef`, 2026-12-12) | 한 번 조회(`--size`, `--last-indexed-id`)와 화면 재구성. 연속 조회는 `--last-indexed-id`를 바꿔 가며 수동으로 실행 |
| 1.1.0 | 연속·기간 조회(`--all`, `--start`, `--end`, `--max-pages`, `--margin`), 페이지 원본과 SHA-256 저장, 일정 카드(CALENDAR_BLOCK) 재구성, messageId 산출 시각 주석, 화면 대조에서 주석·미지원 상자 제외 |
