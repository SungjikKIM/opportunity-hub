# -*- coding: utf-8 -*-
"""대학 산학협력단 R&D 공지 크롤러 (수요조사·사전공고 단계 포착용).

대학 산학협력단은 여러 부처/전문기관의 기술수요조사·과제기획·설명회 공지를 재게시하므로
사전공고 단계를 놓치지 않기 위한 1차 소스로 사용한다.

현재 소스: 서울시립대 산학협력단 (https://research.uos.ac.kr, Drupal)
  - /tech-survey : 기술수요조사 게시판 (공고기관·제목·수요조사마감일, 게시일 없음)
  - /notice      : 공지사항 (No.·분류·제목·날짜). 기본 목록 정렬이 날짜순이 아니어서
                   (최근 글 누락 확인) 키워드별 검색 GET ?combine=<키워드>&page=N 으로 조회
  - /project     : 사업공고 (구분·공고기관·제목·접수마감일, 게시일 없음)
  목록은 서버 렌더링 HTML 테이블(Drupal Views), 페이지네이션은 GET ?page=N (0부터).
  상세는 GET /node/<nid> (일반 링크). 게시일이 목록에 없는 게시판은 키워드에 걸린 글만
  상세 페이지의 <article> .node__meta ("November 13, 2026") 에서 게시일을 읽는다.

다른 대학을 추가하려면 SOURCES 에 dict 하나를 더 넣으면 된다(같은 Drupal Views 테이블
구조가 아니면 parser 함수를 별도로 지정).
"""
import re
from datetime import date, datetime, timedelta

from bs4 import BeautifulSoup

try:
    from common import get, auto_tags
except ImportError:
    from crawler.common import get, auto_tags

KEYWORDS = ("수요조사", "기술수요", "과제기획", "RFP", "공청회", "설명회", "사전공고")
MAX_PAGES = 10
MAX_AGE_DAYS = 60
TIMEOUT = 20

SOURCES = [
    {
        "key": "uos",
        "name": "서울시립대",
        "agency": "서울시립대 산학협력단",
        "tag": "#서울시립대",
        "base": "https://research.uos.ac.kr",
        "boards": [
            # filter=False: 게시판 자체가 기술수요조사 전용이므로 전건 수집
            {"path": "/tech-survey", "label": "기술수요조사", "filter": False},
            # mode=search: 기본 목록이 날짜순이 아니어서 키워드 검색(?combine=)으로 조회
            {"path": "/notice", "label": "공지사항", "filter": True, "mode": "search"},
            {"path": "/project", "label": "사업공고", "filter": True},
        ],
    },
]

NID_RE = re.compile(r"/node/(\d+)")
DATE_RE = re.compile(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})")

MINISTRY_MAP = [
    (("산업통상자원부", "산업통상부", "산업부", "산업통산부"), "산업통상자원부"),
    (("과학기술정보통신부", "과기정통부", "과기부"), "과학기술정보통신부"),
    (("중소벤처기업부", "중기부"), "중소벤처기업부"),
]

AGENCY_ACRONYMS = ("KEIT", "IITP", "NIPA", "KIAT", "TIPA", "NRF", "KETEP", "KAIA",
                   "KISTEP", "KOITA", "KEA", "NIA", "KIMST", "IPET", "KHIDI", "SBA")


def _ymd(text):
    m = DATE_RE.search(text or "")
    if not m:
        return ""
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return ""


def _match(title):
    return any(k in title for k in KEYWORDS)


def _ministry(*texts):
    blob = " ".join(t for t in texts if t)
    for keys, name in MINISTRY_MAP:
        if any(k in blob for k in keys):
            return name
    return ""


def _agency(title, company, default):
    company = (company or "").strip()
    if company and not _ministry(company):
        return company
    up = title.upper()
    for ac in AGENCY_ACRONYMS:
        if re.search(r"(?<![A-Z])" + ac + r"(?![A-Z])", up):
            return ac
    m = re.match(r"\s*\[([^\]]+)\]", title)
    if m and not _ministry(m.group(1)) and len(m.group(1)) <= 20:
        return m.group(1).strip()
    return default


def _cell(tr, field):
    td = tr.find("td", class_="views-field-" + field)
    return td.get_text(" ", strip=True) if td else ""


def _parse_list(html):
    """Drupal Views 테이블 → [{nid, title, company, deadline, created, pinned}]."""
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for tr in soup.select("table tbody tr"):
        td = tr.find("td", class_="views-field-title")
        a = td.find("a", href=NID_RE) if td else None
        if not a:
            continue
        rows.append({
            "nid": NID_RE.search(a["href"]).group(1),
            "title": a.get_text(" ", strip=True),
            "company": _cell(tr, "field-company"),
            "deadline": _ymd(_cell(tr, "field-closingdate")),
            "created": _ymd(_cell(tr, "created")),
            "pinned": bool(_cell(tr, "field-pinned")),
        })
    has_next = soup.select_one("li.pager__item--next a") is not None
    return rows, has_next


def _detail_date(url):
    """상세 페이지 article .node__meta ('November 13, 2026') → 'YYYY-MM-DD'."""
    try:
        r = get(url, timeout=TIMEOUT)
        r.raise_for_status()
    except Exception:
        return ""
    meta = BeautifulSoup(r.text, "html.parser").select_one("article .node__meta")
    if not meta:
        return ""
    txt = meta.get_text(" ", strip=True)
    try:
        return datetime.strptime(txt, "%B %d, %Y").date().isoformat()
    except ValueError:
        return _ymd(txt)


def _make_item(src, board, row, pub):
    title = row["title"]
    return {
        "id": f"univ_{src['key']}_{row['nid']}",
        "axis": "지원사업",
        "name": title,
        "sub": f"{src['name']} {board['label']}",
        "perProject": "확인 필요",
        "totalBudget": "-",
        "ministry": _ministry(title, row["company"]),
        "agency": _agency(title, row["company"], src["agency"]),
        "deadline": row["deadline"],
        "period": "",
        "pubDate": pub,
        "src": "대학산학협력단",
        "url": f"{src['base']}/node/{row['nid']}",
        "tags": _tags(title, src),
    }


def _crawl_board(src, board, cutoff, seen):
    """nid 내림차순 목록을 페이지 순회. 기간(cutoff) 밖 글이 이어지면 중단."""
    base = src["base"]
    out = []
    old_streak = 0
    for page in range(MAX_PAGES):
        r = get(f"{base}{board['path']}?page={page}", timeout=TIMEOUT)
        r.raise_for_status()
        rows, has_next = _parse_list(r.text)
        if not rows:
            break
        page_has_recent = False
        for row in rows:
            if board["filter"] and not _match(row["title"]):
                # 목록에 날짜가 있으면 필터 미통과 글로도 기간 판단
                if row["created"] and not row["pinned"] and row["created"] >= cutoff:
                    page_has_recent = True
                continue
            if row["nid"] in seen:
                continue
            pub = row["created"] or _detail_date(f"{base}/node/{row['nid']}")
            if pub and pub < cutoff:
                if not row["pinned"]:
                    old_streak += 1
                continue
            page_has_recent = True
            old_streak = 0
            seen.add(row["nid"])
            out.append(_make_item(src, board, row, pub))
        if not page_has_recent or old_streak >= 3 or not has_next:
            break
    return out


def _search_board(src, board, cutoff, seen):
    """게시판 검색(?combine=키워드)으로 키워드별 조회. 목록 정렬이 날짜순이 아닌 게시판용
    (UOS /notice 는 기본 목록에서 최근 글이 누락되는 경우가 확인됨). 목록에 날짜 컬럼 필요."""
    base = src["base"]
    out = []
    for kw in KEYWORDS:
        for page in range(board.get("search_pages", 3)):
            r = get(f"{base}{board['path']}", params={"combine": kw, "page": page}, timeout=TIMEOUT)
            r.raise_for_status()
            rows, has_next = _parse_list(r.text)
            for row in rows:
                if row["nid"] in seen or not _match(row["title"]):
                    continue
                pub = row["created"]
                if not pub or pub < cutoff:
                    continue
                seen.add(row["nid"])
                out.append(_make_item(src, board, row, pub))
            if not has_next:
                break
    return out


def _tags(title, src):
    try:
        return auto_tags(title, [{"text": src["tag"], "type": "agency"}])
    except Exception:
        return [{"text": src["tag"], "type": "agency"}]


def run():
    cutoff = (date.today() - timedelta(days=MAX_AGE_DAYS)).isoformat()
    results = []
    errors = []
    for src in SOURCES:
        seen = set()
        for board in src["boards"]:
            try:
                fn = _search_board if board.get("mode") == "search" else _crawl_board
                results.extend(fn(src, board, cutoff, seen))
            except Exception as e:  # 게시판 하나 실패해도 나머지는 수집
                errors.append(f"{src['key']}{board['path']}: {e}")
    if errors and not results:
        raise RuntimeError("; ".join(errors))
    return results


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    result = run()
    print(f"수집: {len(result)}건")
    print(json.dumps(result[:3], ensure_ascii=False, indent=2))
