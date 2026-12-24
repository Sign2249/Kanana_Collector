# -*- coding: utf-8 -*-
"""
Kanana 대화 내역 API 응답(JSON) -> 카나나 채팅방 화면 형태의 HTML 재구성기.

사용법:
    python kanana_renderer.py <input.json>            -> <input>.html
    python kanana_renderer.py <input.json> -o out.html
    python kanana_renderer.py                          -> 현재 작업 폴더의 'response json' 폴더 안 모든 json

옵션:
    --theme auto|v1|v2   화면 양식. v1 = 26.4.x 화면(말풍선형), v2 = 26.7.2 이후 화면.
                         auto(기본)는 UI_CONTENT/WARN이 있으면 v2, 없으면 v1.
    --no-meta            포렌식 주석(턴 시각, ID, 분석 기간, 원본 채팅 링크 등) 숨김.
                         숨겨도 HTML에는 남아 있으며 화면에만 표시하지 않는다.
    --no-images          원격 이미지(상품·장소 썸네일)를 불러오지 않고 자리표시로 대체.

재구성 후 원본 JSON의 표시 대상 필드가 화면 텍스트에 모두 나타나는지 자동 대조하고,
결과(메시지 수, 텍스트 필드 일치 수, 처리하지 못한 형식)를 화면 머리와 콘솔에 출력한다.
대조는 앱 화면에 해당하는 부분만 본다. 포렌식 주석(파란 상자)과 미지원 형식 상자(빨간 상자)는
대조에서 빼므로, 처리하지 못한 형식의 텍스트는 불일치로 집계된다.
"""

import argparse
import collections
import hashlib
import html
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse

__version__ = "1.1.0"

KST = timezone(timedelta(hours=9))
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]
esc = html.escape


# ----------------------------- 시각 -----------------------------

def ts_to_dt(ms):
    return datetime.fromtimestamp(ms / 1000, tz=KST)


def fmt_date_separator(dt):
    return f"{dt.year}년 {dt.month}월 {dt.day}일 {WEEKDAYS_KO[dt.weekday()]}요일"


def fmt_time(dt):
    h = dt.hour
    return f"{'오전' if h < 12 else '오후'} {h % 12 or 12}:{dt.minute:02d}"


def fmt_full(ms):
    dt = ts_to_dt(ms)
    return (f"{dt:%Y-%m-%d}({WEEKDAYS_KO[dt.weekday()]}) "
            f"{dt:%H:%M:%S}.{dt.microsecond // 1000:03d} KST")


def fmt_min(ms):
    return f"{ts_to_dt(ms):%Y-%m-%d %H:%M:%S} KST"


# 카카오톡 메시지 ID의 상위 비트(id >> 23)는 2011-11-11 00:00 KST 기준 경과 밀리초다.
KAKAO_MSGID_EPOCH_MS = 1_320_937_200_000


def msgid_note(message_id):
    """messageId 와 그로부터 산출한 발신 시각(추정)."""
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return f"messageId {esc(str(message_id))}"
    if mid <= 0:
        return f"messageId {mid}"
    return f"messageId {mid} (ID 산출 시각 {fmt_full((mid >> 23) + KAKAO_MSGID_EPOCH_MS)})"


# ----------------------------- 마크다운 -----------------------------

LIST_RE = re.compile(r"^(\s*)([-*•+]|\d+[.)])\s+(.*)$")
HEAD_RE = re.compile(r"^\s*(#{1,6})\s+(.*)$")
QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
TABLE_RE = re.compile(r"^\s*\|.*\|\s*$")
TSEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def md_inline(text):
    s = esc(text)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
               r"<a href='\2' target='_blank' rel='noreferrer'>\1</a>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return s


def md_block(text):
    """제목(#~###), 글머리표(- * •), 번호 목록, 들여쓴 하위 목록과 이어지는 줄, 굵게, 링크."""
    out, para = [], []
    lst = None  # {'tag', 'start', 'items': [[str | ('sub', str)]]}

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(md_inline(x.strip()) for x in para) + "</p>")
            para.clear()

    def flush_list():
        nonlocal lst
        if not lst:
            return
        lis = []
        for it in lst["items"]:
            main = [md_inline(x) for x in it if isinstance(x, str)]
            subs = [md_inline(x[1]) for x in it if isinstance(x, tuple)]
            li = "<br>".join(main)
            if subs:
                li += "<ul class='md-list sub'>" + "".join(f"<li>{s}</li>" for s in subs) + "</ul>"
            lis.append(f"<li>{li}</li>")
        start = f" start='{lst['start']}'" if lst["tag"] == "ol" and lst["start"] != 1 else ""
        out.append(f"<{lst['tag']} class='md-list'{start}>" + "".join(lis) + f"</{lst['tag']}>")
        lst = None

    table = []

    def flush_table():
        if not table:
            return
        rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in table if not TSEP_RE.match(r)]
        has_head = len(table) > 1 and TSEP_RE.match(table[1])
        body = ""
        for i, r in enumerate(rows):
            tag = "th" if has_head and i == 0 else "td"
            body += "<tr>" + "".join(f"<{tag}>{md_inline(c)}</{tag}>" for c in r) + "</tr>"
        out.append(f"<table class='md-table'>{body}</table>")
        table.clear()

    blank = False
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if TABLE_RE.match(line) or (table and TSEP_RE.match(line)):
            flush_para(); flush_list()
            table.append(line)
            continue
        flush_table()
        if not line.strip():
            flush_para()
            blank = True
            continue
        h = HEAD_RE.match(line)
        m = LIST_RE.match(line)
        q = QUOTE_RE.match(line)
        if q:
            flush_para(); flush_list()
            out.append(f"<blockquote>{md_inline(q.group(1))}</blockquote>")
        elif h:
            flush_para(); flush_list()
            lvl = min(len(h.group(1)), 3)
            out.append(f"<div class='md-h md-h{lvl}'>{md_inline(h.group(2))}</div>")
        elif m and lst and len(m.group(1)) >= 2:          # 들여쓴 하위 목록
            lst["items"][-1].append(("sub", m.group(3).strip()))
        elif m:
            flush_para()
            tag = "ol" if m.group(2)[0].isdigit() else "ul"
            if lst and lst["tag"] != tag:
                flush_list()
            if not lst:
                lst = {"tag": tag, "items": [],
                       "start": int(re.match(r"\d+", m.group(2)).group()) if tag == "ol" else 1}
            lst["items"].append([m.group(3).strip()])
        elif lst and (raw[:1].isspace() or not blank):    # 목록 항목의 이어지는 줄
            lst["items"][-1].append(line.strip())
        else:
            flush_list()
            para.append(line)
        blank = False
    flush_table(); flush_para(); flush_list()
    return "".join(out)


# ----------------------------- 렌더링 상태 -----------------------------

class Ctx:
    def __init__(self, theme, images):
        self.theme = theme
        self.images = images
        self.msg_total = 0
        self.msg_rendered = 0
        self.unknown = collections.Counter()   # 처리하지 못한 role/type/block
        self.turn_ts = None                    # 현재 턴의 timestamp(ms). 일정 카드 D-day 기준

    def unk(self, kind):
        self.unknown[kind] += 1


class TurnState:
    def __init__(self, conv):
        self.refs = []
        self.biz = None
        self.nudge_ids = []
        self.shareable = conv.get("shareable", True)


def fx(inner, cls=""):
    """포렌식 주석: 실제 앱 화면에는 없고 분석을 위해 덧붙인 정보."""
    return f"<div class='fx {cls}'>{inner}</div>"


def img(ctx, url, alt="", cls=""):
    if not url or not ctx.images:
        return f"<div class='img-ph {cls}'>{esc(alt or '이미지')}</div>"
    return (f"<img class='{cls}' src='{esc(url)}' alt='{esc(alt)}' loading='lazy' "
            f"referrerpolicy='no-referrer'>")


def fallback(kind, obj):
    """처리하지 못한 형식도 버리지 않고 표시 텍스트를 모아 보여준다."""
    texts = []

    def walk(o, k=None):
        if isinstance(o, dict):
            for kk, v in o.items():
                walk(v, kk)
        elif isinstance(o, list):
            for v in o:
                walk(v, k)
        elif isinstance(o, str) and o.strip() and k in DISPLAY_KEYS | {"message"}:
            texts.append(o)
    walk(obj)
    body = "<br>".join(esc(t) for t in texts) or "(표시 텍스트 없음)"
    return f"<div class='unknown'><b>[미지원 형식: {esc(kind)}]</b><br>{body}</div>"


# ----------------------------- 26.4.x 카드 -----------------------------

def render_welcome(content):
    icon_map = {"question": "🌐", "gift": "🎁", "place": "📍", "chat": "💬"}
    items = "".join(
        f"<div class='sg-row'><span class='sg-ic'>{icon_map.get(s.get('icon'), '•')}</span>"
        f"<span class='sg-lb'>{esc(s.get('label', ''))}</span><span class='sg-arr'>›</span></div>"
        for s in content["message"].get("suggests", []))
    return f"<div class='card welcome-card'>{items}</div>"


def render_nudge(content):
    btns = "".join(
        f"<button class='nudge-btn'>{esc(it['data'].get('label', ''))}</button>"
        for it in content["message"] if it.get("type") == "QUERY")
    return (f"<div class='nudge-extra'>{btns}</div>"
            "<div class='nudge-footnote'>사용자의 대화 맥락을 이해하고 제안한 내용 <a>더 알아보기</a></div>")


def d_badge(reminder_ts_ms, ref_ts_ms):
    diff = (ts_to_dt(reminder_ts_ms).date() - ts_to_dt(ref_ts_ms).date()).days
    return ("오늘", "today") if diff <= 0 else (f"D-{diff}", "dminus")


def render_reminder(content, ref_ts_ms):
    cards = []
    for r in content["message"].get("reminders", []):
        badge_text, badge_cls = d_badge(r["timestamp"], ref_ts_ms)
        btns, notes = [], []
        for a in r.get("actions", []):
            dd = a.get("data", {})
            cmd = dd.get("command")
            if a.get("type") == "COMMAND" and cmd == "LINK_KAKAOCHAT":
                btns.append("<button class='rm-btn primary'>채팅 보기</button>")
                x = dd.get("data", {})
                notes.append(f"원본 채팅 링크(LINK_KAKAOCHAT): 채팅방 {esc(str(x.get('chatName', dd.get('label', ''))))}"
                             f" · chatId {x.get('chatId')} · {msgid_note(x.get('messageId'))}")
            elif a.get("type") == "QUERY":
                btns.append(f"<button class='rm-btn'>{esc(dd.get('label', ''))}</button>")
            else:
                notes.append(f"메뉴 명령: {esc(dd.get('label', ''))} ({esc(str(cmd))})")
        meta = [f"일정 시각 {fmt_min(r['timestamp'])}"]
        if r.get("trigger"):
            meta.append(f"trigger {esc(str(r['trigger']))}")
        meta.append(f"reminderId {esc(str(r.get('id')))}")
        cards.append(f"""
          <div class='reminder'>
            <div class='rm-head'>
              <span class='rm-badge {badge_cls}'>{badge_text}</span>
              <span class='rm-title'>{esc(r.get('title') or '')}</span>
              <span class='rm-more'>⋮</span>
            </div>
            <div class='rm-desc'>{esc(r.get('description') or '')}</div>
            <div class='rm-actions'>{''.join(btns)}</div>
            {fx(' · '.join(meta) + ('<br>' + '<br>'.join(notes) if notes else ''))}
          </div>""")
    return "<div class='reminder-list'>" + "".join(cards) + "</div>"


def render_place_list(content, ctx):
    msg = content["message"]
    cards = []
    for p in msg.get("places", []):
        rating, rc = p.get("rating"), p.get("reviewCount")
        rating_html = (f"<div class='pl-rating'>★ {rating} ({rc})</div>" if rating is not None
                       else "<div class='pl-rating muted'>평점 정보 없음</div>")
        chips = "".join(f"<span class='chip'>{esc(t)}</span>"
                        for t in ([p["featuringTag"]] if p.get("featuringTag") else []) + list(p.get("hashTags") or []))
        thumb = esc(p.get("thumbnailUrl") or "") if ctx.images else ""
        cards.append(f"""
          <div class='place-card'>
            <div class='pl-thumb' style="background-image:url('{thumb}')"><span class='pl-more'>⋮</span></div>
            <div class='pl-name'>{esc(p.get('name', ''))}</div>
            <div class='pl-desc'>{esc(p.get('description') or '')}</div>
            {rating_html}
            <div class='pl-tags'>{chips}</div>
            {fx(f"cid {p.get('cid')} · {esc(p.get('region') or '')}")}
          </div>""")
    return (f"<div class='place-block'><div class='pl-title'>{esc(msg.get('title', ''))}</div>"
            f"<div class='place-scroll'>{''.join(cards)}</div></div>")


# ----------------------------- 26.7.2 이후 UI_CONTENT 블록 -----------------------------

ANALYSIS_CMDS = {"RECOMMEND_DATE_ANALYSIS", "PICK_KAKAOROOMS_ANALYSIS",
                 "PICK_KAKAOROOMS_WITH_DATE_ANALYSIS", "REUSE_KAKAOROOMS_ANALYSIS"}


def q_links(actions):
    return "".join(f"<div class='q-link'>{esc(a.get('data', {}).get('label', ''))}</div>"
                   for a in actions or [] if a.get("type") == "QUERY")


def analysis_note(dd):
    x = dd.get("data", {}) or {}
    parts = [f"대화 분석 명령 {esc(str(dd.get('command')))}"]
    if x.get("analysisId"):
        parts.append(f"analysisId {esc(str(x['analysisId']))}")
    if x.get("startAt") and x.get("endAt"):
        parts.append(f"분석 기간 {fmt_min(x['startAt'])} ~ {fmt_min(x['endAt'])}")
    if x.get("direction"):
        parts.append(f"direction {esc(str(x['direction']))}")
    try:
        md = json.loads((dd.get("extra") or {}).get("metadata") or "{}")
    except ValueError:
        md = {}
    line = " · ".join(parts)
    if md.get("historyContext"):
        line += f"<br>historyContext: {esc(md['historyContext'])}"
    return line


def render_actions_block(b):
    links, btns, notes = [], [], []
    for a in b.get("actions") or []:
        dd = a.get("data", {}) or {}
        if a.get("type") == "QUERY":
            links.append(f"<div class='q-link'>{esc(dd.get('label', ''))}</div>")
        else:
            btns.append(f"<button class='pill-btn'>{esc(dd.get('label', ''))}</button>")
            if dd.get("command") in ANALYSIS_CMDS:
                if not notes:                      # 같은 analysisId의 버튼들은 한 번만 주석
                    notes.append(analysis_note(dd))
            else:
                notes.append(f"명령 {esc(str(dd.get('command') or dd.get('code') or a.get('type')))}")
    out = "".join(links)
    if btns:
        out += f"<div class='pill-row'>{''.join(btns)}</div>"
    if notes:
        out += fx("<br>".join(notes))
    return out


def cta_row(actions):
    btns, links = [], []
    for a in actions or []:
        dd = a.get("data", {}) or {}
        if a.get("type") == "QUERY":
            links.append(f"<div class='q-link'>{esc(dd.get('label', ''))}</div>")
        elif dd.get("command") == "TOGGLE_KAKAO_GIFT_WISH":
            btns.append(f"<button class='heart-btn'>♡<span class='sr'>{esc(dd.get('label', ''))}</span></button>")
        else:
            btns.append(f"<button class='cta-btn'>{esc(dd.get('label', ''))}</button>")
    return (f"<div class='cta-row'>{''.join(btns)}</div>" if btns else "") + "".join(links)


def commerce_card(b, ctx, grid=False):
    m = b.get("message", {}) or {}
    th = m.get("thumbnail") or {}
    badge = (th.get("badge") or {}).get("text")
    pic = img(ctx, th.get("imageUrl"), th.get("altText") or (m.get("title") or {}).get("text", ""), "cm-img")
    thumb = f"<div class='cm-thumb'>{pic}{f'<span class=cm-badge>{esc(badge)}</span>' if badge else ''}</div>"
    label = (m.get("label") or {}).get("text")
    title = (m.get("title") or {}).get("text", "")
    price = m.get("price") or {}
    price_html = ""
    if price.get("salePrice"):
        dr = f"<span class='cm-dc'>{esc(price['discountRate'])}</span> " if price.get("discountRate") else ""
        price_html = f"<div class='cm-price'>{dr}{esc(price['salePrice'])}</div>"
    rating = m.get("rating") or {}
    rating_html = (f"<div class='cm-rating'><span class='star'>★ {esc(rating.get('text', ''))}</span> "
                   f"{esc(rating.get('review', ''))}</div>") if rating else ""
    sat = m.get("satisfaction") or {}
    sat_html = f"<div class='cm-sat'>{esc(sat.get('text', ''))} {esc(sat.get('review', ''))}</div>" if sat else ""
    meta_only = m.get("metaOnly") or {}
    meta_html = (f"<div class='cm-meta'>{' · '.join(esc(v) for _, v in sorted(meta_only.items()) if v)}</div>"
                 if meta_only else "")
    tags = "".join(f"<span class='chip'>{esc(t.get('text', ''))}</span>" for t in m.get("tags") or [])
    info = (f"<div class='cm-info'>{f'<div class=cm-label>{esc(label)}</div>' if label else ''}"
            f"<div class='cm-title'>{esc(title)}</div>{price_html}{rating_html}{sat_html}{meta_html}"
            f"<div class='cm-tags'>{tags}</div></div>")
    md = f"<div class='cm-md'>{md_block(m['markdown'])}</div>" if m.get("markdown") else ""
    mdata = b.get("metadata") or {}
    note_bits = [f"{esc(str((b.get('moreMenu') or {}).get('provider') or mdata.get('provider') or ''))} id {esc(str(b.get('id')))}"]
    if mdata.get("mall"):
        note_bits.append(esc(mdata["mall"]))
    note = fx(" · ".join(note_bits))
    cls = "cm-card grid" if grid else "cm-card"
    return f"<div class='{cls}'><div class='cm-top'>{thumb}{info}</div>{md}{cta_row(b.get('actions'))}{note}</div>"


def render_collection(b, ctx):
    m = b.get("message", {}) or {}
    places = ((b.get("metadata") or {}).get("map") or {}).get("places") or []
    out = []
    for sec in m.get("sections") or []:
        title = (sec.get("tiaraCustomProps") or {}).get("place_group_title") or ""
        if title:
            out.append(f"<div class='col-title'>{esc(title)}</div>")
        sec_places = [p for p in places if p.get("sectionId") in (None, sec.get("id"))]
        if sec_places:
            out.append(map_svg(sec_places))
        cards = "".join(commerce_card(x, ctx, grid=True) if x.get("type") == "COMMERCE_BLOCK"
                        else render_block(x, ctx) for x in sec.get("blocks") or [])
        out.append(f"<div class='carousel'>{cards}</div>")
    return "".join(out)


def map_svg(places):
    lat = [p["latitude"] for p in places if "latitude" in p]
    lon = [p["longitude"] for p in places if "longitude" in p]
    if not lat:
        return ""
    W, H, pad = 420, 260, 34
    la0, la1, lo0, lo1 = min(lat), max(lat), min(lon), max(lon)
    sx = lambda v: pad + (v - lo0) / ((lo1 - lo0) or 1) * (W - 2 * pad)
    sy = lambda v: H - pad - (v - la0) / ((la1 - la0) or 1) * (H - 2 * pad)
    dots = []
    for p in places:
        if "latitude" not in p:
            continue
        x, y = sx(p["longitude"]), sy(p["latitude"])
        dots.append(f"<circle cx='{x:.1f}' cy='{y:.1f}' r='7' fill='#2f6bff' stroke='#fff' stroke-width='2'/>"
                    f"<text x='{x:.1f}' y='{y + 20:.1f}' text-anchor='middle'>{esc(p.get('name', ''))}</text>")
    coords = "<br>".join(f"{esc(p.get('name', ''))}: {p.get('latitude'):.5f}, {p.get('longitude'):.5f} (cid {p.get('cid')})"
                         for p in places if "latitude" in p)
    return (f"<div class='map-box'><svg viewBox='0 0 {W} {H}' class='map-svg'>{''.join(dots)}</svg></div>"
            + fx("지도 좌표<br>" + coords))


# ----------------------------- 일정 카드 (CALENDAR_BLOCK, 26.10.2) -----------------------------
# 26.10.2 카나나 웹 클라이언트(kanana.kakao.com/chat 번들, 2026-12-12 단말 WebView 캐시)의
# 일정 카드 처리를 따른다.
#   - 상태 문구: status.timestamp 와 말풍선(턴) 시각의 달력 날짜 차이 s 로 정한다.
#       timestamp 없음 -> '미정', s == 0 -> '오늘', s < 4 -> 'D-s', 그 밖 -> 'M월 d일'.
#       0 <= s <= 3 이면 파란색 강조.
#   - 버튼: COMMAND 중 앱이 처리하는 명령만 버튼이 된다. LINK_KAKAOCHAT·LINK_KAKAOROOM 은
#       label 과 관계없이 '채팅 보기'로, LINK_URL 등은 label 로 표시한다.
#       REMINDER_DELETE('그만보기')는 처리기가 없어 화면에 나타나지 않는다.
#   - ⋮ 메뉴: moreMenu.id 가 있으면 표시. 편집하기(subtype reminder), 공유하기(shareable),
#       톡캘린더 등록하기, 평가하기(trigger ON_DEVICE/AGENT), 삭제하기.
#   - QUERY 는 카드 아래 문장형 링크.

CAL_CHAT_CMDS = {"LINK_KAKAOCHAT", "LINK_KAKAOROOM"}
CAL_LABEL_CMDS = {"REMINDER_CREATE", "LINK_URL", "LINK_BOOKING", "PICK_KAKAOROOMS_ANALYSIS",
                  "REUSE_KAKAOROOMS_ANALYSIS", "PARTNER_YEOGI"}
TRIGGER_DESC = {"USER": "사용자 요청으로 등록", "ON_DEVICE": "단말에서 대화를 분석해 생성",
                "AGENT": "에이전트가 생성"}


def cal_status(ts_ms, ref_ms):
    if not ts_ms:
        return "미정", False
    d = ts_to_dt(ts_ms)
    s = (d.date() - ts_to_dt(ref_ms).date()).days if ref_ms else 0
    emph = 0 <= s <= 3
    if s == 0:
        return "오늘", emph
    if s < 4:
        return f"D-{s}", emph
    return f"{d.month}월 {d.day}일", emph


def cal_menu(mm, subtype):
    if not mm.get("id"):
        return []
    items = []
    if subtype == "reminder":
        items.append("편집하기")
    if mm.get("shareable"):
        items.append("공유하기")
    items.append("톡캘린더 등록하기")
    if mm.get("trigger") in ("ON_DEVICE", "AGENT"):
        items.append("평가하기")
    items.append("삭제하기")
    return items


def render_calendar(b, ctx):
    m = b.get("message", {}) or {}
    mm = b.get("moreMenu") or {}
    md = b.get("metadata") or {}
    st = m.get("status") or {}
    status_text, emph = cal_status(st.get("timestamp"), ctx.turn_ts)

    btns, links, notes = [], [], []
    for a in b.get("actions") or []:
        dd = a.get("data", {}) or {}
        cmd = dd.get("command")
        x = dd.get("data", {}) or {}
        if a.get("type") == "QUERY":
            links.append(f"<div class='q-link'>{esc(dd.get('label', ''))}</div>")
        elif a.get("type") == "SCHEME" or cmd in CAL_LABEL_CMDS:
            btns.append(f"<button class='cal-btn'>{esc(dd.get('label', ''))}</button>")
            if cmd == "LINK_URL" and x.get("url"):
                notes.append(f"LINK_URL {esc(x['url'])}")
            elif a.get("type") == "SCHEME" and dd.get("scheme"):
                notes.append(f"SCHEME {esc(dd['scheme'])}")
        elif cmd in CAL_CHAT_CMDS:
            btns.append("<button class='cal-btn'>채팅 보기</button>")
            if cmd == "LINK_KAKAOCHAT":
                notes.append(f"원본 채팅 링크(LINK_KAKAOCHAT, 원본 label '{esc(str(dd.get('label', '')))}'): "
                             f"chatId {x.get('chatId')} · {msgid_note(x.get('messageId'))}"
                             f" · threadId {x.get('threadId')}"
                             + (f" · chatName '{esc(str(x['chatName']))}'" if x.get("chatName") else ""))
            else:
                notes.append(f"LINK_KAKAOROOM talkUserId {esc(str(x.get('talkUserId')))}")
        else:
            notes.append(f"화면에 표시되지 않는 동작: {esc(str(cmd or a.get('type')))} "
                         f"(label '{esc(str(dd.get('label', '')))}'"
                         + (f", reminderId {esc(str(x['reminderId']))}" if x.get("reminderId") else "") + ")")

    menu = cal_menu(mm, md.get("subtype"))
    head = (f"<div class='cal-head'><span class='cal-status{' emph' if emph else ''}'>{esc(status_text)}</span>"
            f"<strong class='cal-title'>{esc(m.get('title') or '')}</strong>"
            + ("<span class='cal-more'>⋮</span>" if menu else "") + "</div>")
    desc = f"<div class='cal-desc'>{esc(m.get('description') or '')}</div>" if m.get("description") else ""
    row = f"<div class='cal-actions'>{''.join(btns)}</div>" if btns else ""

    trig = mm.get("trigger")
    meta = [f"일정 시각 {fmt_min(st['timestamp'])}" if st.get("timestamp") else "일정 시각 없음"]
    if st.get("type"):
        meta.append(f"status.type {esc(str(st['type']))}")
    if "isAllDay" in mm:
        meta.append(f"종일 {'예' if mm['isAllDay'] else '아니오'}")
    if trig:
        meta.append(f"trigger {esc(str(trig))}" + (f" ({TRIGGER_DESC[trig]})" if trig in TRIGGER_DESC else ""))
    rid = mm.get("id") or md.get("id")
    if rid:
        meta.append(f"{esc(str(mm.get('type') or md.get('subtype') or 'reminder'))}Id {esc(str(rid))}")
    if menu:
        meta.append("⋮ 메뉴: " + ", ".join(menu))
    fx_html = fx("일정 카드(CALENDAR_BLOCK) · " + " · ".join(meta) + ("<br>" + "<br>".join(notes) if notes else ""))
    return (f"<div class='cal-card'>{head}{desc}{row}</div>"
            + "".join(links) + fx_html)


def render_block(b, ctx):
    t = b.get("type")
    m = b.get("message", {}) or {}
    if t == "TEXT_BLOCK":
        return md_block(m.get("text", ""))
    if t == "SUGGEST_BLOCK":
        return (f"<div class='suggest'>{md_block(m.get('suggestMessage', ''))}"
                f"{q_links(b.get('actions'))}</div>")
    if t == "ACTIONS_BLOCK":
        return render_actions_block(b)
    if t == "COMMERCE_BLOCK":
        return commerce_card(b, ctx)
    if t == "COLLECTION_BLOCK":
        return render_collection(b, ctx)
    if t == "CALENDAR_BLOCK":
        return render_calendar(b, ctx)
    ctx.unk(f"block:{t}")
    return fallback(f"UI_CONTENT/{t}", b)


def render_ui_content(cdata, ctx, st):
    msg = cdata.get("message", {}) or {}
    st.refs.extend(msg.get("references") or [])
    footer = msg.get("footer") or {}
    if footer.get("businessInfoType"):
        st.biz = footer["businessInfoType"]
    md = msg.get("metadata") or {}
    if md.get("provider") == "nudge":
        st.nudge_ids.append(md.get("nudgeId"))
    if msg.get("shareable") is False:
        st.shareable = False
    return "".join(render_block(b, ctx) for b in msg.get("blocks") or [])


# ----------------------------- 턴 렌더링 -----------------------------

# 피드백 아이콘 (Feather Icons, MIT)
SVG_UP = ("<svg viewBox='0 0 24 24' width='17' height='17' fill='none' stroke='#333' stroke-width='1.8' "
          "stroke-linecap='round' stroke-linejoin='round'><path d='M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 "
          "2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3'/></svg>")
SVG_DOWN = ("<svg viewBox='0 0 24 24' width='17' height='17' fill='none' stroke='#333' stroke-width='1.8' "
            "stroke-linecap='round' stroke-linejoin='round'><path d='M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 "
            "1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17'/></svg>")
SVG_SHARE = ("<svg viewBox='0 0 24 24' width='17' height='17' fill='none' stroke='#333' stroke-width='1.8' "
             "stroke-linecap='round' stroke-linejoin='round'><path d='M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8'/>"
             "<polyline points='16 6 12 2 8 6'/><line x1='12' y1='2' x2='12' y2='15'/></svg>")


def footer_row(ctx, st, with_icons=True):
    out = ""
    if st.biz:
        out += "<div class='biz'>사업자 정보 ⌄</div>" + fx(f"businessInfoType {esc(str(st.biz))}")
    if st.nudge_ids:
        out += ("<div class='nudge-note'>이 제안은 어떻게 만들어졌나요? <u>더 알아보기</u></div>"
                + fx("선제 제안(nudge) · nudgeId " + ", ".join(esc(str(x)) for x in st.nudge_ids)))
    icons = ""
    if with_icons:
        icons = f"<span class='ic'>{SVG_UP}</span><span class='ic'>{SVG_DOWN}</span>"
        if st.shareable:
            icons += f"<span class='ic'>{SVG_SHARE}</span>"
    src = ""
    if st.refs:
        doms = []
        for r in st.refs:
            d = r.get("domain") or urlparse(r.get("url", "")).netloc
            if d and d not in doms:
                doms.append(d)
        dots = "".join(f"<span class='src-dot'>{esc(d[:1].upper())}</span>" for d in doms[:3])
        src = f"<span class='src-chip'>{dots} 출처</span>"
    if icons or src:
        out += f"<div class='fb-row'>{icons}<span class='sp'></span>{src}</div>"
    if st.refs:
        lis = "".join(f"<li>{esc(r.get('domain', ''))} — {esc(r.get('url', ''))}</li>" for r in st.refs)
        out += fx(f"<details><summary>출처 {len(st.refs)}건</summary><ol>{lis}</ol></details>")
    return out


def render_turn(conv, ctx, last_date, last_thread):
    parts = []
    ts_ms = conv["timestamp"]
    ctx.turn_ts = ts_ms
    dt = ts_to_dt(ts_ms)
    date_str = fmt_date_separator(dt)
    if date_str != last_date:
        parts.append(f"<div class='date-chip'>{date_str}</div>")
        if ctx.theme == "v1":
            parts.append("<div class='notice-chip'>AI가 생성한 응답은 정확하지 않을 수 있어요.<br>"
                         "중요한 내용은 확인해주세요.<br>안전한 이용을 위해 개인정보 및 민감정보 입력에 주의해주세요.</div>")
    if last_thread is not None and conv.get("threadId") != last_thread:
        parts.append("<div class='new-topic-chip'>새로운 주제로 대화를 시작할게요.</div>")
    parts.append(fx(f"⏱ {fmt_full(ts_ms)} ({fmt_time(dt)}) · conversationId {esc(conv.get('conversationId', ''))}"
                    f" · threadId {esc(str(conv.get('threadId', '')))}", "fx-turn"))

    st = TurnState(conv)
    segs = []            # 응답 묶음: {'items': [(html, place)], 'llm': bool}
    cur = None

    def ensure(llm_start=False):
        nonlocal cur
        if cur is None or (llm_start and ctx.theme == "v1"):
            cur = {"items": [], "llm": llm_start}
            segs.append(cur)
            parts.append(("SEG", cur))
        return cur

    for m in conv.get("messages", []):
        ctx.msg_total += 1
        role = m.get("role")
        d = m.get("data", {}) or {}
        handled = True
        if role == "USER":
            cur = None
            parts.append(f"<div class='row user'><div class='bubble user-bubble'>{md_inline(d.get('message', '')).replace(chr(10), '<br>')}</div></div>")
        elif role == "PROGRESS":
            cur = None
            parts.append(f"<div class='progress-chip'>· {esc(d.get('message', ''))} ·</div>")
        elif role == "LLM":
            seg = ensure(llm_start=True)
            if d.get("message", "").strip():
                seg["items"].append((md_block(d["message"]), "in"))
        elif role == "WARN":
            ensure()["items"].append((f"<div class='warn'>{esc(d.get('message', ''))}</div>", "in"))
        elif role == "CONTENT":
            ctype = d.get("type")
            seg = ensure()
            if ctype == "WELCOME":
                seg["items"].append((render_welcome(d), "in"))
            elif ctype == "REMINDER":
                seg["items"].append((render_reminder(d, ts_ms), "in"))
            elif ctype == "NUDGE":
                seg["items"].append((render_nudge(d), "out"))
            elif ctype == "PLACE_CARD_LIST":
                seg["items"].append((render_place_list(d, ctx), "out"))
            elif ctype == "UI_CONTENT":
                seg["items"].append((render_ui_content(d, ctx, st), "in"))
            else:
                ctx.unk(f"CONTENT:{ctype}")
                seg["items"].append((fallback(f"CONTENT/{ctype}", d), "in"))
                handled = False
        else:
            ctx.unk(f"role:{role}")
            ensure()["items"].append((fallback(f"role {role}", m), "in"))
            handled = False
        if handled:
            ctx.msg_rendered += 1

    # 응답 묶음을 HTML로
    html_parts = []
    last_seg = segs[-1] if segs else None
    for p in parts:
        if not (isinstance(p, tuple) and p[0] == "SEG"):
            html_parts.append(p)
            continue
        seg = p[1]
        is_last = seg is last_seg
        if ctx.theme == "v2":
            body = "".join(h for h, _ in seg["items"])
            foot = footer_row(ctx, st) if is_last else ""
            html_parts.append(f"<div class='resp'><div class='k-avatar'></div>{body}{foot}</div>")
        else:
            inner = "".join(h for h, pl in seg["items"] if pl == "in")
            outer = "".join(h for h, pl in seg["items"] if pl == "out")
            icons = ("<div class='actions'><span class='ic'>&#128077;</span><span class='ic'>&#128078;</span>"
                     "<span class='ic'>&#8682;</span></div>") if seg["llm"] else ""
            bubble = f"<div class='bubble llm-bubble'>{inner}{icons}</div>" if (inner or icons) else ""
            foot = footer_row(ctx, st, with_icons=False) if is_last else ""
            html_parts.append(f"<div class='row llm'><div class='avatar'></div><div class='llm-col'>"
                              f"<div class='sender'>Kanana</div>{bubble}{outer}{foot}</div></div>")
    return "\n".join(html_parts), date_str, conv.get("threadId")


def build_chat_html(data, ctx=None):
    ctx = ctx or Ctx(detect_theme(data), True)
    out, last_date, last_thread = [], None, None
    for conv in sorted(data.get("histories", []), key=lambda h: h["timestamp"]):
        h, last_date, last_thread = render_turn(conv, ctx, last_date, last_thread)
        out.append(h)
    return "\n".join(out)


def detect_theme(data):
    for h in data.get("histories", []):
        for m in h.get("messages", []):
            if m.get("role") == "WARN" or (m.get("data") or {}).get("type") == "UI_CONTENT":
                return "v2"
    return "v1"


# ----------------------------- 자동 대조 -----------------------------

DISPLAY_KEYS = {"text", "label", "suggestMessage", "title", "description", "name",
                "salePrice", "discountRate", "markdown", "chatName", "review"}
NOT_DISPLAYED_PATHS = ("metadata", "tiaraCustomProps", "extra", "moreMenu", "thumbnail.altText")
# 앱이 label 을 화면에 쓰지 않는 명령: 채팅 이동은 '채팅 보기'로 고정되고, REMINDER_DELETE 는 ⋮ 메뉴 동작이다.
# 이 명령의 label·chatName 은 화면 대조 대상에서 빼고 포렌식 주석으로만 남긴다.
NOT_DISPLAYED_COMMANDS = {"LINK_KAKAOCHAT", "LINK_KAKAOROOM", "REMINDER_DELETE"}
SCREEN_EXCLUDE_RE = re.compile(r"<div class='(?:fx|unknown)[^']*'>.*?</div>", re.S)


def norm_md(s):
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", s)
    s = re.sub(r"^\s*#{1,6}\s+", "", s, flags=re.M)
    s = re.sub(r"^\s*>\s?", "", s, flags=re.M)
    s = "\n".join(l for l in s.split("\n") if not TSEP_RE.match(l)).replace("|", "")
    s = re.sub(r"^\s*([-*•+]|\d+[.)])\s+", "", s, flags=re.M)
    s = s.replace("**", "")
    return re.sub(r"\s+", "", s)


def plain(h):
    h = re.sub(r"<[^>]+>", " ", h)
    return re.sub(r"\s+", "", html.unescape(h))


def screen_plain(h):
    """앱 화면에 해당하는 텍스트만: 포렌식 주석과 미지원 형식 상자를 뺀다."""
    return plain(SCREEN_EXCLUDE_RE.sub(" ", h))


def expected_strings(conv):
    out = []
    for m in conv.get("messages", []):
        d = m.get("data", {}) or {}
        if m.get("role") in ("USER", "LLM", "PROGRESS", "WARN"):
            out.append((m["role"], d.get("message", "")))
            continue

        def walk(o, path):
            if isinstance(o, dict):
                if o.get("command") in NOT_DISPLAYED_COMMANDS:
                    return
                for k, v in o.items():
                    walk(v, path + "." + k)
            elif isinstance(o, list):
                for v in o:
                    walk(v, path)
            elif isinstance(o, str) and o.strip():
                key = path.rsplit(".", 1)[-1]
                if key in DISPLAY_KEYS and not any(x in path for x in NOT_DISPLAYED_PATHS):
                    out.append((f"{d.get('type')}{path}", o))
        walk(d, "")
    return out


def verify(data, theme, images):
    ok = total = 0
    missing = []
    for conv in data.get("histories", []):
        ctx = Ctx(theme, images)
        h, _, _ = render_turn(conv, ctx, None, None)
        p = screen_plain(h)
        for where, s in expected_strings(conv):
            n = norm_md(s)
            if not n:
                continue
            total += 1
            if n in p:
                ok += 1
            else:
                missing.append((conv.get("conversationId", "")[:8], where, s[:60]))
    return ok, total, missing


# ----------------------------- HTML -----------------------------

HTML_TEMPLATE = """<!doctype html>
<html lang='ko'>
<head>
<meta charset='utf-8'>
<title>Kanana 채팅 재구성 - __TITLE__</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; background:#9aa3b1; font-family:'Apple SD Gothic Neo','Malgun Gothic','맑은 고딕',sans-serif; color:#1a1a1a; }
  .phone { max-width:460px; margin:24px auto; min-height:90vh; border-radius:28px; padding:14px 14px 80px; box-shadow:0 12px 40px rgba(0,0,0,.25); }
  .topbar { display:flex; align-items:center; gap:12px; padding:6px 4px 16px; font-weight:600; font-size:18px; }
  .topbar .name { flex:1; }
  .topbar .icons { letter-spacing:8px; }

  /* 포렌식 주석 */
  .fx { font:11.5px/1.5 Consolas,'D2Coding',monospace; color:#1d4fa3; background:#eef4ff;
        border-left:3px solid #6f9cf0; border-radius:4px; padding:4px 8px; margin:6px 0; word-break:break-all; }
  .fx-turn { margin-top:18px; }
  .fx details summary { cursor:pointer; }
  .fx ol { margin:4px 0 0 18px; padding:0; }
  body.no-meta .fx { display:none; }
  .report { max-width:460px; margin:24px auto 0; }
  .report table { width:100%; border-collapse:collapse; }
  .report td { padding:2px 6px; vertical-align:top; }
  .report td:first-child { white-space:nowrap; color:#3b5a8f; }
  /* 일정 카드 (CALENDAR_BLOCK) */
  .cal-card { border:1px solid #e3e5e9; border-radius:16px; padding:16px 16px 14px; margin:12px 0; background:#fff; }
  .cal-head { display:flex; align-items:baseline; gap:10px; }
  .cal-status { flex:none; font-size:14px; font-weight:700; color:#6b7078; }
  .cal-status.emph { color:#2f6bff; }
  .cal-title { flex:1; font-size:16px; }
  .cal-more { color:#9aa1ab; }
  .cal-desc { color:#4a4f57; font-size:14px; margin:6px 0 0; line-height:1.5; }
  .cal-actions { display:flex; gap:8px; flex-wrap:wrap; margin-top:12px; }
  .cal-btn { flex:1; background:#f2f3f5; border:none; border-radius:10px; padding:10px 12px; font-size:14px; color:#222; }
  .unknown { color:#b33; background:#fff1f1; border:1px dashed #e08a8a; border-radius:8px; padding:6px 10px; font-size:12.5px; margin:6px 0; }
  .img-ph { display:flex; align-items:center; justify-content:center; background:#eceef1; color:#8a9099; font-size:11px; text-align:center; padding:6px; }

  /* 공통 */
  .date-chip, .notice-chip, .new-topic-chip { display:block; max-width:90%; margin:16px auto 8px; text-align:center;
        border-radius:14px; padding:6px 14px; font-size:12.5px; line-height:1.5; }
  .progress-chip { text-align:center; color:#7a7f87; font-size:12px; margin:8px 0; }
  .md-h { font-weight:700; margin:10px 0 6px; }
  .md-h1 { font-size:19px; } .md-h2 { font-size:18px; } .md-h3 { font-size:17px; }
  .md-list { margin:6px 0; padding-left:20px; }
  .md-list li { margin:4px 0; }
  .md-table { border-collapse:collapse; margin:10px 0; font-size:14px; width:100%; }
  .md-table th, .md-table td { border:1px solid #e3e5e9; padding:6px 8px; text-align:left; vertical-align:top; }
  .md-table th { background:#f5f6f8; }
  blockquote { margin:10px 0; padding:8px 12px; background:#f5f6f8; border-left:3px solid #d5d8de; border-radius:6px; }
  .md-list.sub { margin:2px 0; }
  p { margin:6px 0; }
  .chip { background:#eef0f3; color:#3a3f47; font-size:12px; padding:3px 8px; border-radius:6px; }
  .q-link { display:table; margin:12px 0; font-weight:500; border-bottom:1.5px dotted #333; padding-bottom:2px; }
  .pill-row { display:flex; gap:8px; flex-wrap:wrap; margin:10px 0; }
  .pill-btn { background:#fff; border:1px solid #d9dce1; border-radius:999px; padding:9px 16px; font-size:14px; }
  .warn { color:#7a7f87; font-size:13px; line-height:1.5; margin:10px 0; }
  .biz { color:#7a7f87; font-size:13px; margin:12px 0 4px; }
  .nudge-note { color:#7a7f87; font-size:13px; margin:12px 0 4px; }
  .nudge-note u { text-decoration:none; border-bottom:1px dotted #7a7f87; }
  .fb-row { display:flex; align-items:center; gap:10px; margin:14px 0 6px; }
  .fb-row .ic { display:inline-flex; align-items:center; justify-content:center; width:34px; height:34px;
        border:1px solid #e3e5e9; border-radius:50%; font-size:14px; background:#fff; }
  .fb-row .sp { flex:1; }
  .src-chip { display:inline-flex; align-items:center; gap:4px; border:1px solid #e3e5e9; border-radius:999px; padding:5px 12px; font-size:13px; background:#fff; }
  .src-dot { display:inline-flex; width:18px; height:18px; border-radius:50%; background:#5b8def; color:#fff; font-size:10px; align-items:center; justify-content:center; margin-right:-6px; border:1.5px solid #fff; }
  .src-dot + .src-dot { background:#3cb46e; } .src-dot + .src-dot + .src-dot { background:#e8644a; }
  .suggest { margin-top:14px; }

  /* 상품·장소 카드 (UI_CONTENT) */
  .cm-card { margin:16px 0 22px; }
  .cm-top { display:flex; gap:14px; align-items:flex-start; }
  .cm-thumb { position:relative; flex:0 0 140px; height:140px; border:1px solid #eceef1; border-radius:14px; overflow:hidden; background:#f6f7f8; }
  .cm-thumb .cm-img, .cm-thumb .img-ph { width:100%; height:100%; object-fit:contain; }
  .cm-badge { position:absolute; top:8px; left:8px; background:rgba(60,60,60,.75); color:#fff; font-size:11px; padding:3px 8px; border-radius:999px; }
  .cm-info { flex:1; min-width:0; }
  .cm-label { color:#6b7078; font-size:12.5px; margin-bottom:2px; }
  .cm-title { font-size:15px; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
  .cm-price { font-weight:700; font-size:16px; margin:4px 0; }
  .cm-dc { color:#ff5a1f; }
  .cm-rating .star { color:#ff5a1f; font-weight:700; }
  .cm-rating, .cm-sat, .cm-meta { font-size:13px; color:#555; margin:2px 0; }
  .cm-tags { display:flex; gap:5px; flex-wrap:wrap; margin-top:6px; }
  .cm-md { margin-top:12px; }
  .cta-row { display:flex; gap:10px; align-items:center; margin:12px 0 4px; }
  .cta-btn { background:#fee500; border:none; border-radius:999px; padding:11px 22px; font-size:14.5px; font-weight:600; }
  .sr { position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0 0 0 0); }
  .heart-btn { background:#f2f3f5; border:none; width:42px; height:42px; border-radius:50%; font-size:18px; }
  .col-title { font-weight:700; font-size:17px; margin:14px 0 10px; }
  .map-box { background:#cfe3f7; border-radius:16px; padding:6px; }
  .map-svg { width:100%; height:auto; display:block; }
  .map-svg text { font-size:12px; fill:#1a1a1a; paint-order:stroke; stroke:#fff; stroke-width:3px; }
  .carousel { display:flex; gap:12px; overflow-x:auto; padding:10px 0 6px; }
  .cm-card.grid { flex:0 0 190px; margin:0; }
  .cm-card.grid .cm-top { flex-direction:column; gap:8px; }
  .cm-card.grid .cm-thumb { flex:none; width:190px; height:190px; }
  .cm-card.grid .cm-img { object-fit:cover; }
  .cm-card.grid .cm-title { font-weight:700; font-size:16px; }

  /* ===== v1: 26.4.x 말풍선형 화면 ===== */
  .theme-v1 .phone { background:#d7dde6; }
  .theme-v1 .date-chip { background:#c8cfdb; color:#3a3f47; }
  .theme-v1 .notice-chip { background:#c9d0db; color:#3a3f47; }
  .theme-v1 .new-topic-chip { background:#cfd5df; color:#3a3f47; font-size:12px; }
  .row { display:flex; margin:10px 0; align-items:flex-start; gap:8px; }
  .row.user { justify-content:flex-end; }
  .avatar { width:34px; height:34px; border-radius:50%; background:conic-gradient(from 200deg,#ff8a8a,#ff6fa0,#c45cff,#7b6aff); flex-shrink:0; }
  .llm-col { max-width:78%; }
  .sender { font-size:13px; color:#2a2f37; margin:2px 0 4px; }
  .bubble { padding:14px 16px; border-radius:16px; font-size:15px; line-height:1.55; word-break:break-word; }
  .llm-bubble { background:#fff; }
  .theme-v1 .user-bubble { background:#fde85b; border-radius:16px 4px 16px 16px; max-width:78%; }
  .actions { margin-top:10px; display:flex; gap:14px; color:#9aa1ab; }
  .actions .ic { display:inline-flex; align-items:center; justify-content:center; width:28px; height:28px; border:1px solid #e2e5ea; border-radius:50%; font-size:13px; }
  .welcome-card { margin-top:12px; }
  .sg-row { display:flex; align-items:center; gap:10px; padding:14px 4px; border-bottom:1px solid #e6e8ec; }
  .sg-row:last-child { border-bottom:none; }
  .sg-ic { width:24px; text-align:center; } .sg-lb { flex:1; } .sg-arr { color:#9aa1ab; }
  .nudge-extra { margin-top:8px; }
  .nudge-btn { background:#fff; border:1px solid #dfe2e7; padding:10px 16px; border-radius:999px; font-size:14px; color:#222; }
  .nudge-footnote { text-align:right; color:#7a7f87; font-size:12px; margin:8px 4px 0; }
  .nudge-footnote a { color:#3a3f47; text-decoration:underline; }
  .reminder-list { background:#fff; border-radius:16px; padding:6px 14px; margin-top:6px; }
  .reminder { padding:14px 0; border-bottom:1px solid #e6e8ec; }
  .reminder:last-child { border-bottom:none; }
  .rm-head { display:flex; align-items:center; gap:10px; }
  .rm-badge { font-size:12px; padding:3px 9px; border-radius:6px; }
  .rm-badge.today { background:#cfe0ff; color:#2a59c6; }
  .rm-badge.dminus { background:#ffd9c7; color:#c45a1c; }
  .rm-title { font-weight:700; flex:1; } .rm-more { color:#9aa1ab; }
  .rm-desc { color:#4a4f57; font-size:14px; margin:4px 0 10px; }
  .rm-actions { display:flex; gap:8px; }
  .rm-btn { background:#fff; border:1px solid #dfe2e7; padding:6px 14px; border-radius:999px; font-size:13px; }
  .place-block { margin-top:12px; background:#fff; border-radius:16px; padding:14px; }
  .pl-title { font-weight:700; font-size:15px; margin-bottom:10px; }
  .place-scroll { display:flex; gap:12px; overflow-x:auto; padding-bottom:6px; }
  .place-card { flex:0 0 180px; }
  .pl-thumb { width:100%; height:140px; border-radius:12px; background-size:cover; background-position:center; background-color:#eee; position:relative; }
  .pl-more { position:absolute; top:6px; right:8px; color:#fff; font-size:18px; text-shadow:0 1px 2px rgba(0,0,0,.4); }
  .pl-name { font-size:13px; color:#5a6068; margin-top:6px; }
  .pl-desc { font-size:14px; font-weight:600; margin:2px 0 4px; }
  .pl-rating { font-size:13px; color:#ff7a00; } .pl-rating.muted { color:#9aa1ab; }
  .pl-tags { margin-top:6px; display:flex; gap:6px; flex-wrap:wrap; }
  .theme-v1 .composer-inner { background:#e9ecf1; }

  /* ===== v2: 26.7.2 이후 화면 ===== */
  .theme-v2 .phone { background:#fff; }
  .theme-v2 .topbar .name { font-family:'Segoe UI',sans-serif; font-weight:500; font-size:21px; }
  .theme-v2 .date-chip { color:#8a8f97; font-size:12px; }
  .theme-v2 .new-topic-chip { color:#7a7f87; font-size:13px; margin:30px auto 18px; }
  .theme-v2 .row.user { margin:18px 0; }
  .theme-v2 .user-bubble { background:#f1f2f4; border-radius:24px; padding:14px 20px; max-width:82%; font-size:15.5px; }
  .theme-v2 .resp { margin:14px 0 26px; font-size:15.5px; line-height:1.75; word-break:break-word; }
  .k-avatar { width:26px; height:26px; border-radius:50%; margin:6px 0 14px;
        background:conic-gradient(from 30deg,#ffc400,#ff7a59,#ff4fa1,#b65cff,#ffc400);
        -webkit-mask:radial-gradient(circle,transparent 50%,#000 53%); mask:radial-gradient(circle,transparent 50%,#000 53%); }
  .theme-v2 .md-list { padding-left:22px; }
  .theme-v2 .composer-inner { background:#fff; border:1px solid #eceef1; box-shadow:0 2px 10px rgba(0,0,0,.06); }

  .composer { position:sticky; bottom:0; padding-top:8px; background:inherit; }
  .composer-inner { display:flex; align-items:center; gap:8px; border-radius:999px; padding:12px 16px; color:#7a7f87; }
  .composer-inner .send { width:30px; height:30px; border-radius:50%; background:#eef0f3; display:flex; align-items:center; justify-content:center; }
</style>
</head>
<body class='__BODYCLS__'>
__REPORT__
  <div class='phone'>
    <div class='topbar'><span>←</span><span class='name'>__APPNAME__</span><span class='icons'>⟳ ☰</span></div>
    <div class='chat'>
__CHAT__
    </div>
    <div class='composer'><div class='composer-inner'><span style='flex:1'>카나나에게 물어보세요</span><span class='send'>↑</span></div></div>
  </div>
</body>
</html>
"""


def render_file(in_path, out_path, theme="auto", meta=True, images=True):
    raw = in_path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    th = detect_theme(data) if theme == "auto" else theme
    ctx = Ctx(th, images)
    chat_html = build_chat_html(data, ctx)
    ok, total, missing = verify(data, th, images)

    H = data.get("histories", [])
    ts = [h["timestamp"] for h in H]
    unk = ", ".join(f"{k} {v}건" for k, v in ctx.unknown.items()) or "없음"
    rows = [
        ("원본 파일", esc(in_path.name)),
        ("SHA-256", hashlib.sha256(raw).hexdigest()),
        ("파일 크기", f"{len(raw):,} bytes"),
        ("재구성 시각", datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")),
        ("시간대", "KST (UTC+9), 턴 timestamp(ms) 기준. 턴 안의 메시지에는 개별 시각 없음"),
        ("턴 / 기간", f"{len(H)}턴 · " + (f"{fmt_min(min(ts))} ~ {fmt_min(max(ts))}" if ts else "-")
         + f" · hasMore {data.get('hasMore')}"),
        ("메시지 표시", f"{ctx.msg_rendered} / {ctx.msg_total}"),
        ("텍스트 필드 대조", f"{ok} / {total} 일치"),
        ("미지원 형식", esc(unk)),
        ("화면 양식", "v2 (26.7.2 이후)" if th == "v2" else "v1 (26.4.x)"),
        ("대조 기준", "원본의 표시 대상 텍스트가 앱 화면 부분(주석·미지원 상자 제외)에 나타나는지 확인"),
        ("재구성 도구", f"kanana_renderer.py {__version__}"),
    ]
    col = data.get("collection") or {}
    if col:
        rg = col.get("range") or {}
        rows.insert(6, ("수집", esc(f"{col.get('tool', '')} · {rg.get('start') or '처음'} ~ {rg.get('end') or '최근'} (KST)"
                                   f" · 페이지 {len(col.get('pages') or [])} · 수신 턴 {col.get('turnsReceived')}"
                                   f" · 기간 안 {col.get('turnsSelected')} · 멈춘 이유 {col.get('stopReason')}")))
    report = ("<div class='report fx'><b>Kanana 대화 내역 재구성 정보</b><table>"
              + "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</table>"
              + ("<div>대조 불일치:<br>" + "<br>".join(esc(str(x)) for x in missing[:20]) + "</div>" if missing else "")
              + "<div>파란 상자는 분석을 위해 덧붙인 주석이며 실제 앱 화면에는 표시되지 않는다.</div></div>")

    full = (HTML_TEMPLATE.replace("__CHAT__", chat_html).replace("__REPORT__", report)
            .replace("__TITLE__", esc(in_path.name))
            .replace("__APPNAME__", "kanana" if th == "v2" else "Kanana")
            .replace("__BODYCLS__", f"theme-{th}" + ("" if meta else " no-meta")))
    out_path.write_text(full, encoding="utf-8")
    print(f"[+] 생성 완료: {out_path}")
    print(f"    양식 {th} · 턴 {len(H)} · 메시지 표시 {ctx.msg_rendered}/{ctx.msg_total} · "
          f"텍스트 필드 대조 {ok}/{total} · 미지원 형식 {unk}")
    for x in missing[:10]:
        print("    [불일치]", x)


def main():
    ap = argparse.ArgumentParser(description="Kanana 대화 내역 JSON -> 채팅 화면 HTML")
    ap.add_argument("input", nargs="?", default=None,
                    help="histories JSON 파일 또는 폴더 (생략 시 현재 작업 폴더의 'response json' 폴더 전체)")
    ap.add_argument("-o", "--output", default=None, help="출력 HTML 경로 (단일 파일일 때만)")
    ap.add_argument("--theme", choices=["auto", "v1", "v2"], default="auto")
    ap.add_argument("--no-meta", action="store_true", help="포렌식 주석을 화면에서 숨김")
    ap.add_argument("--no-images", action="store_true", help="원격 이미지를 불러오지 않음")
    a = ap.parse_args()

    in_path = Path(a.input) if a.input else Path.cwd() / "response json"
    if not in_path.exists():
        raise SystemExit(f"[!] 경로를 찾을 수 없습니다: {in_path}")
    kw = dict(theme=a.theme, meta=not a.no_meta, images=not a.no_images)
    if in_path.is_dir():
        files = sorted(in_path.glob("*.json"))
        if not files:
            raise SystemExit(f"[!] JSON 파일이 없습니다: {in_path}")
        for jf in files:
            render_file(jf, jf.with_suffix(".html"), **kw)
        print(f"\n[+] 총 {len(files)}개 파일 렌더링 완료.")
    else:
        render_file(in_path, Path(a.output) if a.output else in_path.with_suffix(".html"), **kw)


if __name__ == "__main__":
    main()
