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

    # 연속 조회: hasMore 가 false 가 될 때까지 lastIndexedId 로 이어서 조회
    python mcqueen_probe.py Cookies --size 20 --all --save

    # 기간 조회: 종료 시각부터 이전 턴을 이어서 조회하고, 기간 안의 턴만 저장
    python mcqueen_probe.py Cookies --size 20 --start "2026-12-13 00:00" --end "2026-12-13 23:59:59" --save

설치:
    pip install requests
    pip install "httpx[http2]"   # --http2 사용 시
"""

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

__version__ = "1.1.0"

KST = timezone(timedelta(hours=9))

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

    with httpx.Client(http2=True, headers={}, timeout=15.0) as client:
        req = client.build_request("GET", url, params=params, headers=headers)
        # httpx 가 자동으로 붙인 헤더(host 제외)를 지우고 원본 순서로 다시 넣는다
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
    return "\n".join(lines)


# ----------------------------- 연속·기간 조회 -----------------------------

TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d")


def parse_kst(s: str, end_of_day: bool = False) -> datetime:
    """'YYYY-MM-DD[ HH:MM[:SS]]' 를 KST 시각으로 해석한다.

    시작 시각은 입력한 단위의 처음, 종료 시각(end_of_day=True)은 입력한 단위의 끝으로 본다.
    예) 종료 '2026-12-13' -> 23:59:59.999, '2026-12-13 21:00' -> 21:00:59.999,
        '2026-12-13 21:00:05' -> 21:00:05.999 (턴 timestamp 는 밀리초 단위이므로)
    """
    s = s.strip()
    unit = {"%Y-%m-%d": timedelta(days=1), "%Y-%m-%d %H:%M": timedelta(minutes=1),
            "%Y-%m-%dT%H:%M": timedelta(minutes=1)}
    for fmt in TIME_FORMATS:
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if end_of_day:
            dt = dt + unit.get(fmt, timedelta(seconds=1)) - timedelta(milliseconds=1)
        return dt.replace(tzinfo=KST)
    sys.exit(f"[ERROR] 시각 형식을 해석할 수 없습니다: {s!r} (예: 2026-12-13 21:00:00)")


def to_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def fmt_ms(ms) -> str:
    if ms is None:
        return "-"
    dt = datetime.fromtimestamp(ms / 1000, tz=KST)
    return f"{dt:%Y-%m-%d %H:%M:%S}.{dt.microsecond // 1000:03d}"


def cursor_before(unix_sec: int) -> str:
    """unix_sec 초 이전에 색인된 턴부터 조회하는 lastIndexedId.

    lastIndexedId 는 24자리 16진수이고 앞 8자리(4바이트)가 Unix 시각(초)이다.
    서버는 이 값보다 작은 ID 의 턴부터 최신순으로 돌려준다.
    """
    return f"{unix_sec:08x}" + "0" * 16


def cursor_time(cursor: str):
    try:
        return datetime.fromtimestamp(int(cursor[:8], 16), tz=KST).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return "?"


def send_request(headers, url, params, http2):
    if http2:
        return call_histories_h2(headers, url, params)
    return call_histories_h1(headers, url, params)


def collect_pages(args, headers, url, start_ms, end_ms):
    """lastIndexedId 로 이전 턴을 이어서 조회한다.

    멈추는 조건 (먼저 만족하는 것):
      1) 응답의 hasMore 가 false
      2) 페이지에서 가장 오래된 턴의 timestamp 가 시작 시각보다 이전 (--start 지정 시)
      3) --max-pages 에 도달
      4) 응답에 lastIndexedId 가 없거나 직전 커서와 같음 (무한 반복 방지)
    """
    if args.last_indexed_id:
        cursor = args.last_indexed_id
    elif end_ms is not None:
        # lastIndexedId 의 시각은 턴 timestamp 보다 늦을 수 있다(실측 최대 약 13초).
        # 종료 시각에 커서를 딱 맞추면 경계 직전 턴이 빠질 수 있으므로 여유 시간만큼 뒤에서 시작하고,
        # 기간 판정은 저장 단계에서 턴의 timestamp 로 한다.
        cursor = cursor_before(end_ms // 1000 + 1 + args.margin)
    else:
        cursor = None

    pages, stop_reason = [], None
    while True:
        params = {"size": args.size}
        if cursor:
            params["lastIndexedId"] = cursor
        prepared, resp = send_request(headers, url, params, args.http2)
        if not pages and args.verbose:
            print("=== 첫 요청 (실제 전송된 형태) ===")
            print(dump_request(prepared, http2=args.http2))
            print()

        status = getattr(resp, "status_code", None)
        body = resp.content
        page = {
            "page": len(pages) + 1,
            "requestedAt": datetime.now(KST).isoformat(timespec="milliseconds"),
            "requestLastIndexedId": cursor,
            "status": status,
            "sha256": hashlib.sha256(body).hexdigest(),
            "bytes": len(body),
        }
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError:
            data = None
        page["_body"], page["_data"] = body, data
        pages.append(page)

        if status != 200 or not isinstance(data, dict):
            stop_reason = f"HTTP {status} 또는 JSON 아님"
            print(f"[page {page['page']:>3}] 중단: {stop_reason}", file=sys.stderr)
            break

        hs = data.get("histories") or []
        ts = [h.get("timestamp") for h in hs if isinstance(h.get("timestamp"), int)]
        page.update(turns=len(hs), hasMore=data.get("hasMore"),
                    lastIndexedId=data.get("lastIndexedId"),
                    newest=max(ts) if ts else None, oldest=min(ts) if ts else None)
        cur_disp = f"{cursor} ({cursor_time(cursor)})" if cursor else "(최근부터)"
        print(f"[page {page['page']:>3}] cursor {cur_disp} -> 턴 {len(hs):>3}  "
              f"{fmt_ms(page['oldest'])} ~ {fmt_ms(page['newest'])}  hasMore={page['hasMore']}")

        if not data.get("hasMore"):
            stop_reason = "hasMore=false"
            break
        if start_ms is not None and page["oldest"] is not None and page["oldest"] < start_ms:
            stop_reason = "시작 시각 이전 턴에 도달"
            break
        if args.max_pages and len(pages) >= args.max_pages:
            stop_reason = f"--max-pages {args.max_pages} 도달"
            break
        nxt = data.get("lastIndexedId")
        if not nxt or nxt == cursor:
            stop_reason = "다음 lastIndexedId 없음 또는 직전 커서와 같음"
            break
        cursor = nxt
        if args.delay > 0:
            time.sleep(args.delay)
    return pages, stop_reason


def merge_pages(pages, start_ms, end_ms):
    """페이지를 합치고 conversationId 기준으로 중복을 확인한 뒤 기간 안의 턴만 고른다."""
    seen, merged = {}, []
    dup_same = dup_diff = 0
    for p in pages:
        for h in ((p.get("_data") or {}).get("histories") or []):
            key = h.get("conversationId") or json.dumps(h, sort_keys=True, ensure_ascii=False)
            if key in seen:
                if seen[key] == h:
                    dup_same += 1
                else:
                    dup_diff += 1
                continue
            seen[key] = h
            merged.append(h)

    def in_range(h):
        t = h.get("timestamp")
        if not isinstance(t, int):
            return start_ms is None and end_ms is None
        return (start_ms is None or t >= start_ms) and (end_ms is None or t <= end_ms)

    selected = [h for h in merged if in_range(h)]
    selected.sort(key=lambda h: h.get("timestamp") or 0, reverse=True)   # API 와 같은 최신순
    return merged, selected, dup_same, dup_diff


def run_collect(args, headers, url):
    start_ms = to_ms(parse_kst(args.start)) if args.start else None
    end_ms = to_ms(parse_kst(args.end, end_of_day=True)) if args.end else None
    if start_ms is not None and end_ms is not None and start_ms > end_ms:
        sys.exit("[ERROR] --start 가 --end 보다 늦습니다.")
    if args.end and args.last_indexed_id:
        print("[WARN] --last-indexed-id 가 지정되어 --end 로 커서를 만들지 않습니다 "
              "(--end 는 저장 범위 판정에만 씁니다).", file=sys.stderr)

    rng = f"{fmt_ms(start_ms) if start_ms is not None else '처음'} ~ {fmt_ms(end_ms) if end_ms is not None else '최근'}"
    print(f"=== 연속 조회 (mcqueen_probe {__version__}) ===")
    print(f"기간(KST): {rng}  /  size={args.size}  /  margin={args.margin}s  /  "
          f"max-pages={args.max_pages or '제한 없음'}\n")

    pages, stop_reason = collect_pages(args, headers, url, start_ms, end_ms)
    merged, selected, dup_same, dup_diff = merge_pages(pages, start_ms, end_ms)

    print(f"\n멈춘 이유      : {stop_reason}")
    print(f"페이지         : {len(pages)}")
    print(f"수신 턴        : {sum(p.get('turns', 0) for p in pages)} "
          f"(중복 제거 후 {len(merged)}, 같은 내용 중복 {dup_same}, 내용이 다른 중복 {dup_diff})")
    print(f"기간 안의 턴   : {len(selected)}"
          + (f"  ({fmt_ms(selected[-1]['timestamp'])} ~ {fmt_ms(selected[0]['timestamp'])})" if selected else ""))

    if args.save is None:
        return
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if args.save == "auto":
        out_dir = Path.cwd() / "response json" / f"collect_{ts}"
    else:
        out_dir = Path(args.save)
        if out_dir.suffix.lower() == ".json":
            out_dir = out_dir.with_suffix("")
    page_dir = out_dir / "pages"
    page_dir.mkdir(parents=True, exist_ok=True)

    page_meta = []
    for p in pages:
        name = f"page_{p['page']:03d}.json"
        (page_dir / name).write_bytes(p["_body"])        # 서버 응답 본문을 바이트 그대로 저장
        meta = {k: v for k, v in p.items() if not k.startswith("_")}
        meta["file"] = f"pages/{name}"
        page_meta.append(meta)

    last = (pages[-1].get("_data") or {}) if pages else {}
    combined = {
        "histories": selected,
        "hasMore": last.get("hasMore"),
        "lastIndexedId": last.get("lastIndexedId"),
        "collection": {
            "tool": f"mcqueen_probe.py {__version__}",
            "endpoint": url,
            "collectedAt": datetime.now(KST).isoformat(timespec="seconds"),
            "range": {"start": fmt_ms(start_ms) if start_ms is not None else None,
                      "end": fmt_ms(end_ms) if end_ms is not None else None,
                      "startMs": start_ms, "endMs": end_ms, "timezone": "KST (UTC+9)",
                      "basis": "턴의 timestamp(ms)가 start 이상, end 이하"},
            "size": args.size,
            "marginSec": args.margin,
            "stopReason": stop_reason,
            "turnsReceived": sum(p.get("turns", 0) for p in pages),
            "turnsUnique": len(merged),
            "duplicatesSame": dup_same,
            "duplicatesDifferent": dup_diff,
            "turnsSelected": len(selected),
            "pages": page_meta,
        },
    }
    name = "histories"
    if start_ms is not None or end_ms is not None:
        s = datetime.fromtimestamp(start_ms / 1000, tz=KST).strftime("%Y%m%d%H%M%S") if start_ms is not None else "begin"
        e = datetime.fromtimestamp(end_ms / 1000, tz=KST).strftime("%Y%m%d%H%M%S") if end_ms is not None else "now"
        name += f"_{s}-{e}"
    out_path = out_dir / f"{name}.json"
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(combined, f, ensure_ascii=False, indent=2)
    print(f"\n[SAVE] 원본 페이지 {len(pages)}개 : {page_dir.resolve()}")
    print(f"[SAVE] 기간 안의 턴     : {out_path.resolve()}  ({out_path.stat().st_size:,} bytes)")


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
        help="응답 JSON 을 파일로 저장. 경로 미지정 시 현재 작업 폴더의 "
        "'response json' 폴더에 자동 파일명(histories_YYYYMMDD_HHMMSS[_커서prefix].json)으로 저장",
    )
    grp = ap.add_argument_group("연속·기간 조회 (하나라도 지정하면 lastIndexedId 로 이어서 조회)")
    grp.add_argument("--all", action="store_true",
                     help="hasMore 가 false 가 될 때까지 이어서 조회")
    grp.add_argument("--start", metavar="KST",
                     help="시작 시각(포함). 예: '2026-12-13 00:00'. 이보다 오래된 턴에 도달하면 멈춤")
    grp.add_argument("--end", metavar="KST",
                     help="종료 시각(포함). 예: '2026-12-13 23:59:59'. 이 시각 기준으로 첫 커서를 만듦")
    grp.add_argument("--max-pages", type=int, default=0, metavar="N",
                     help="최대 요청 횟수 (기본 0 = 제한 없음)")
    grp.add_argument("--margin", type=int, default=600, metavar="SEC",
                     help="--end 로 첫 커서를 만들 때 더하는 여유 시간(초). 기본 600")
    grp.add_argument("--delay", type=float, default=0.5, metavar="SEC",
                     help="요청 사이 대기 시간(초). 기본 0.5")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if args.size < 1:
        sys.exit("[ERROR] --size 는 1 이상이어야 합니다.")
    if args.margin < 0 or args.delay < 0 or args.max_pages < 0:
        sys.exit("[ERROR] --margin, --delay, --max-pages 는 0 이상이어야 합니다.")
    collect_mode = bool(args.all or args.start or args.end or args.max_pages)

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
                if k == "_T_ANO" and not args.with_tano:
                    marker = " (--with-tano 미설정으로 제외)"
                elif args.minimal and k not in REQUIRED:
                    marker = " (--minimal 로 제외)"
                elif k in exclude:
                    marker = " (제외됨)"
                else:
                    marker = ""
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

    if collect_mode:
        run_collect(args, headers, url)
        return

    prepared, resp = send_request(headers, url, params, args.http2)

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
    data = None
    try:
        data = resp.json()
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
        if data is None:
            print("\n[SAVE] 응답이 JSON 이 아니어서 저장하지 않습니다.", file=sys.stderr)
        else:
            # 기본 저장 폴더: 현재 작업 폴더 아래 "response json"
            response_dir = Path.cwd() / "response json"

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
                # 파일명만 주고 폴더 지정이 없으면 기본 저장 폴더에 저장
                elif out_path.parent == Path("."):
                    out_path = response_dir / out_path.name

            out_path.parent.mkdir(parents=True, exist_ok=True)
            with out_path.open("w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print(f"\n[SAVE] {out_path.resolve()}  ({out_path.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()