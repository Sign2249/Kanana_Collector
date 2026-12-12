#!/usr/bin/env python3
"""
mcqueen.kakao.com 카나나 채팅 히스토리 조회 실험 도구

캡처된 원본 webview 요청을 헤더 순서/Cookie 순서까지 그대로 모사한다.

기본  : requests 로 HTTP/1.1 전송, _T_ANO 제외
옵션  : --http2 로 HTTP/2 전송 (httpx[http2] 필요)
        --with-tano 로 _T_ANO 포함
        --exclude _kadu _kau 로 특정 쿠키 제외

사용 예:
    # CASE 1: HTTP/1.1, _T_ANO 없이
    python mcqueen_probe.py /path/to/Cookies -v

    # CASE 2: HTTP/2 + _T_ANO 포함 + _kadu, _kau 제외
    python mcqueen_probe.py /path/to/Cookies -v --http2 --with-tano --exclude _kadu _kau

설치:
    pip install requests
    pip install "httpx[http2]"   # --http2 사용 시
"""

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse

# 쿠키 목록. 순서가 곧 Cookie 헤더 안에서의 순서(원본 캡처와 동일).
COOKIE_ORDER = [
    "_kadu",
    "_kawlt",
    "_kawltea",
    "_karmt",
    "_karmtea",
    "_kahai",
    "_kau",
    "_T_ANO",
]
# 실측 결과: /api/v3/histories 는 _kawlt 하나만 있으면 200 응답을 반환한다.
# 따라서 _kawlt 만 필수로 두고, 나머지는 원본 요청 모사를 위한 선택 쿠키로 둔다.
REQUIRED = ["_kawlt"]
OPTIONAL = ["_kadu", "_kawltea", "_karmt", "_karmtea", "_kahai", "_kau", "_T_ANO"]

HOST_PRIORITY = [".kakao.com", "kakao.com"]

UA = (
    "Mozilla/5.0 (Linux; Android 15; SM-S921N Build/AP3A.240905.015.A2; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 "
    "Chrome/150.0.7845.0 Safari/537.36 KAKAOTALK/26.4.1 (KANANA)"
)


def build_header_order(cookie_header_value: str, http2: bool) -> "OrderedDict[str, str]":
    """원본 캡처와 동일한 헤더 순서.

    HTTP/2 모드에서는 Connection 헤더가 금지(RFC 9113)되어 있으므로 제외한다.
    HTTP/2 는 Host 대신 :authority 의사헤더를 쓰지만 httpx 가 자동 처리한다.
    """
    od: "OrderedDict[str, str]" = OrderedDict()
    od["Cookie"] = cookie_header_value
    od["Pragma"] = "no-cache"
    od["Cache-Control"] = "no-cache"
    od["Domain"] = "kanana"
    od["Sec-Ch-Ua-Platform"] = '"Android"'
    od["User-Agent"] = UA
    od["Sec-Ch-Ua"] = '"Not;A=Brand";v="8", "Chromium";v="150", "Android WebView";v="150"'
    od["Content-Type"] = "application/json"
    od["Sec-Ch-Ua-Mobile"] = "?1"
    od["Accept"] = "*/*"
    od["Origin"] = "https://kanana.kakao.com"
    od["X-Requested-With"] = "com.kakao.talk"
    od["Sec-Fetch-Site"] = "same-site"
    od["Sec-Fetch-Mode"] = "cors"
    od["Sec-Fetch-Dest"] = "empty"
    od["Referer"] = "https://kanana.kakao.com/"
    od["Accept-Encoding"] = "gzip, deflate, br"
    od["Accept-Language"] = "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"
    od["Priority"] = "u=1, i"
    if not http2:
        od["Connection"] = "keep-alive"
    return od


def extract_cookies(db_path: str, verbose: bool = False) -> dict:
    src = Path(db_path).expanduser().resolve()
    if not src.exists():
        sys.exit(f"[ERROR] 경로를 찾을 수 없습니다: {src}")

    if src.is_dir():
        for cand in ("Cookies", "cookies", "Cookies.db"):
            p = src / cand
            if p.is_file():
                src = p
                break
        else:
            sys.exit(
                f"[ERROR] {src} 는 디렉토리인데 안에 Cookies 파일이 없습니다.\n"
                f"        디렉토리 내용: {[p.name for p in src.iterdir()][:20]}"
            )

    if not src.is_file():
        sys.exit(f"[ERROR] 파일이 아닙니다: {src}")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        shutil.copy2(src, tmp.name)
        tmp_path = tmp.name

    cookies: dict[str, str] = {}
    try:
        conn = sqlite3.connect(tmp_path)
        cur = conn.cursor()
        cur.execute(
            "SELECT host_key, name, value, encrypted_value "
            "FROM cookies WHERE host_key LIKE '%kakao%'"
        )
        rows = cur.fetchall()
        conn.close()

        wanted = set(REQUIRED + OPTIONAL)
        candidates: dict[str, list[tuple[str, str]]] = {}
        for host, name, value, enc in rows:
            if name not in wanted:
                continue
            if value:
                candidates.setdefault(name, []).append((host, value))
            elif enc:
                print(
                    f"[WARN] {name}@{host} 는 암호화 값만 있음 "
                    "(OS 키체인 필요). 건너뜀.",
                    file=sys.stderr,
                )

        for name, items in candidates.items():
            chosen_host, chosen_value = None, None
            for pref in HOST_PRIORITY:
                for h, v in items:
                    if h == pref:
                        chosen_host, chosen_value = h, v
                        break
                if chosen_host is not None:
                    break
            if chosen_host is None:
                chosen_host, chosen_value = items[0]
            cookies[name] = chosen_value
            if verbose:
                others = [h for h, _ in items if h != chosen_host]
                extra = f"  (다른 host_key: {others})" if others else ""
                print(
                    f"[추출] {name:10} from host_key={chosen_host}{extra}",
                    file=sys.stderr,
                )
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    return cookies


def build_cookie_header(
    cookies: dict, include_tano: bool, exclude: set, minimal: bool = False
) -> str:
    """COOKIE_ORDER 순서대로 Cookie 헤더 문자열을 만들되, exclude 에 든 것은 뺀다.

    minimal=True 이면 필수 쿠키(_kawlt)만 전송한다. 실측상 이 값 하나만으로
    /api/v3/histories 가 200 을 반환하므로, 논문의 최소 인증 조건을 재현할 때 쓴다.
    """
    pairs = []
    for name in COOKIE_ORDER:
        if minimal and name not in REQUIRED:
            continue
        if name in exclude:
            continue
        if name == "_T_ANO" and not include_tano:
            continue
        if name in cookies:
            pairs.append(f"{name}={cookies[name]}")
    return "; ".join(pairs)


def call_histories_h1(headers: dict, url: str, params: dict):
    import requests

    session = requests.Session()
    session.headers.clear()

    req = requests.Request(method="GET", url=url, params=params, headers=headers)
    prepared = session.prepare_request(req)
    prepared.headers.clear()
    for k, v in headers.items():
        prepared.headers[k] = v

    resp = session.send(prepared, timeout=15)
    return prepared, resp


def call_histories_h2(headers: dict, url: str, params: dict):
    try:
        import httpx
    except ImportError:
        sys.exit('[ERROR] --http2 사용을 위해 설치 필요: pip install "httpx[http2]"')

    # http2=True 설정 + 자동 헤더 비활성화
    with httpx.Client(http2=True, headers={}, timeout=15.0) as client:
        # httpx 는 기본적으로 user-agent 등을 자동 부여하므로
        # client.headers 를 비우고 우리 헤더만 사용
        req = client.build_request("GET", url, params=params, headers=headers)
        # 자동 추가된 헤더(host 제외)를 제거하고 우리가 준 순서로 재설정
        for h in list(req.headers.keys()):
            if h.lower() not in ("host",):
                del req.headers[h]
        for k, v in headers.items():
            req.headers[k] = v

        resp = client.send(req)

    return req, resp


def dump_request(prepared, http2: bool) -> str:
    """캡처툴에서 보는 raw HTTP 요청 형태로 출력."""
    parsed = urlparse(str(prepared.url))
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    host = parsed.netloc
    proto = "HTTP/2" if http2 else "HTTP/1.1"

    lines = [f"{prepared.method} {path} {proto}"]
    lines.append(f"Host: {host}")
    for k, v in prepared.headers.items():
        if k.lower() == "host":
            continue
        lines.append(f"{k}: {v}")
    body = getattr(prepared, "body", None) or getattr(prepared, "content", None)
    if body:
        if isinstance(body, (bytes, bytearray)):
            try:
                body = body.decode()
            except UnicodeDecodeError:
                body = repr(body)
        lines.append("")
        lines.append(body)
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "cookies_path",
        help="Cookies SQLite 파일 경로 또는 그 디렉토리",
    )
    ap.add_argument("--size", type=int, default=20)
    ap.add_argument("--last-indexed-id", default=None)
    ap.add_argument(
        "--with-tano",
        action="store_true",
        help="_T_ANO 쿠키도 함께 전송",
    )
    ap.add_argument(
        "--exclude",
        nargs="*",
        default=[],
        metavar="COOKIE",
        help="제외할 쿠키 이름 (예: --exclude _kadu _kau)",
    )
    ap.add_argument(
        "--http2",
        action="store_true",
        help="HTTP/2 로 전송 (httpx[http2] 필요)",
    )
    ap.add_argument(
        "--minimal",
        action="store_true",
        help="필수 쿠키(_kawlt)만 전송해 최소 인증 조건을 검증",
    )
    ap.add_argument(
        "--save",
        nargs="?",
        const="auto",
        default=None,
        metavar="PATH",
        help="응답 JSON 을 파일로 저장. 경로 미지정 시 자동 파일명 "
        "(histories_YYYYMMDD_HHMMSS[_커서prefix].json) 사용",
    )
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    cookies = extract_cookies(args.cookies_path, verbose=args.verbose)

    exclude = set(args.exclude)
    # exclude 된 쿠키는 missing 검사에서 제외
    effective_required = [c for c in REQUIRED if c not in exclude]
    missing = [c for c in effective_required if c not in cookies]
    if missing:
        sys.exit(f"[ERROR] 필수 쿠키 누락: {missing}")

    if args.verbose:
        print("\n[채택된 쿠키 값]")
        for k in COOKIE_ORDER:
            if k in cookies:
                marker = " (제외됨)" if k in exclude else ""
                if args.minimal and k not in REQUIRED:
                    marker = " (--minimal 로 제외)"
                if k == "_T_ANO" and not args.with_tano:
                    marker = " (--with-tano 미설정으로 제외)"
                v = cookies[k]
                disp = v if len(v) <= 60 else v[:57] + "..."
                print(f"  {k:10} = {disp}{marker}")
        proto = "HTTP/2" if args.http2 else "HTTP/1.1"
        sent = "포함" if args.with_tano else "제외"
        print(
            f"\n[요청 설정] {proto}  /  _T_ANO {sent}  /  size={args.size}  /  "
            f"lastIndexedId={args.last_indexed_id}  /  exclude={sorted(exclude)}\n"
        )

    url = "https://mcqueen.kakao.com/api/v3/histories"
    params: dict = {"size": args.size}
    if args.last_indexed_id:
        params["lastIndexedId"] = args.last_indexed_id

    cookie_header = build_cookie_header(
        cookies, args.with_tano, exclude, minimal=args.minimal
    )
    headers = build_header_order(cookie_header, http2=args.http2)

    if args.http2:
        prepared, resp = call_histories_h2(headers, url, params)
    else:
        prepared, resp = call_histories_h1(headers, url, params)

    print("=== Request (실제 전송된 형태) ===")
    print(dump_request(prepared, http2=args.http2))
    print()

    print("=== Response ===")
    status = getattr(resp, "status_code", None)
    reason = getattr(resp, "reason", None) or getattr(resp, "reason_phrase", "")
    print(f"Status       : {status} {reason}")
    print(f"HTTP version : {getattr(resp, 'http_version', 'HTTP/1.1')}")
    print(f"Content-Len  : {resp.headers.get('Content-Length', '?')}")

    print("\n--- Set-Cookie (서버가 내려준 쿠키) ---")
    if resp.cookies:
        for c in resp.cookies:
            if hasattr(c, "name"):  # requests Cookie 객체
                name, value, domain, path = c.name, c.value, c.domain, c.path
            else:  # httpx 의 경우 name iterable
                name = c
                value = resp.cookies[c]
                domain, path = "?", "?"
            disp = value if len(value) <= 60 else value[:57] + "..."
            print(f"  {name} = {disp}  (domain={domain}, path={path})")
    else:
        print("  (없음)")

    print("\n--- Body ---")
    parsed_json = None
    try:
        data = resp.json()
        parsed_json = data
        body = json.dumps(data, ensure_ascii=False, indent=2)
        if len(body) > 3000:
            print(body[:3000] + "\n... (truncated)")
        else:
            print(body)
        if isinstance(data, dict):
            if "lastIndexedId" in data:
                print(f"\n>>> lastIndexedId   : {data['lastIndexedId']}")
            if "hasMore" in data:
                print(f">>> hasMore         : {data['hasMore']}")
            if "histories" in data:
                print(f">>> histories count : {len(data['histories'])}")
    except ValueError:
        print(resp.text[:2000])

    # --save 처리
    if args.save is not None:
        if parsed_json is None:
            print("\n[SAVE] 응답이 JSON 이 아니어서 저장하지 않습니다.", file=sys.stderr)
        else:
            from datetime import datetime

            # 저장 폴더: 프로젝트 루트의 "response json"
            # (스크립트 파일 기준이라 실행 위치와 무관하게 항상 같은 곳)
            response_dir = Path(__file__).resolve().parent.parent / "response json"

            def auto_name() -> str:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                cursor_part = ""
                if args.last_indexed_id:
                    cursor_part = f"_from_{args.last_indexed_id[:8]}"
                return f"histories_{ts}{cursor_part}.json"

            if args.save == "auto":
                out_path = response_dir / auto_name()
            else:
                out_path = Path(args.save)
                # 디렉토리만 지정된 경우 자동 파일명 추가
                if out_path.is_dir():
                    out_path = out_path / auto_name()
                # 파일명만 주고 폴더 지정이 없으면 response json 폴더에 저장
                elif out_path.parent == Path("."):
                    out_path = response_dir / out_path.name

            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("w", encoding="utf-8") as f:
                json.dump(parsed_json, f, ensure_ascii=False, indent=2)
            print(f"\n[SAVE] {out_path.resolve()}  ({out_path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()