# -*- coding: utf-8 -*-
"""중소기업기술정보진흥원(TIPA) 사업공고 크롤러.

tipa.or.kr 의 '지원사업공고'(/s0201) 메뉴는 자체 게시판이 아니라 외부 링크 2개로만 구성된다.
  - R&D지원사업   → SMTECH(smtech.go.kr) 'R&D 사업공고' 게시판  ← 이 크롤러의 수집 대상
  - 스마트공장    → smart-factory.kr (smartfactory_crawler.py 가 이미 수집)

목록: GET https://www.smtech.go.kr/front/ifg/no/notice02_list.do?pageIndex=N  (HTML, 페이지당 15건)
  table '사업공고 목록' 열: No | 시스템구분(SMTECH/IRIS) | 사업명 | 제목(a.board) | 접수기간 | 공고일 | 상태(img alt)
상세: GET /front/ifg/no/notice02_detail.do?buclYy=&ancmId=..&buclCd=..&dtlAncmSn=..&schdSe=..&aplySn=..
  (jsessionid 없이도 열림 확인)

참고: 시스템구분이 'IRIS' 인 행은 링크가 javascript:goMove()(iris.go.kr 새창)뿐이라 SMTECH 상세가 없다.
      iris_crawler 가 이미 수집하므로 여기서는 ancmId 없는 행(=IRIS 행)을 건너뛴다.
"""
import re
from urllib.parse import urlparse, parse_qs, urlencode

try:
    from common import get, post, auto_tags  # noqa: F401
except ImportError:
    from crawler.common import get, post, auto_tags  # noqa: F401

from bs4 import BeautifulSoup

BASE = "https://www.smtech.go.kr"
LIST_URL = BASE + "/front/ifg/no/notice02_list.do"
DETAIL_URL = BASE + "/front/ifg/no/notice02_detail.do"
MAX_PAGES = 4  # 페이지당 15건(그중 IRIS 행 제외) → 약 40건

BASE_TAGS = [
    {"text": "#TIPA", "type": "agency"},
    {"text": "#중기부", "type": "ministry"},
]

DATE_RE = re.compile(r"(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})")
DETAIL_KEYS = ("buclYy", "ancmId", "buclCd", "dtlAncmSn", "schdSe", "aplySn")


def _dates(text):
    return [f"{y}-{int(m):02d}-{int(d):02d}" for y, m, d in DATE_RE.findall(text or "")]


def _list_table(soup):
    for t in soup.select("table"):
        if t.caption and "사업공고 목록" in t.caption.get_text():
            return t
    return None


def _parse_page(html):
    soup = BeautifulSoup(html, "html.parser")
    table = _list_table(soup)
    if table is None:
        return []
    rows = []
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td", recursive=False)
        a = tr.select_one("a.board")
        if len(tds) < 7 or not a:
            continue
        # href 에 ;jsessionid=... 가 붙어 오므로 경로를 버리고 쿼리만 재조립
        qs = parse_qs(urlparse(a.get("href", "")).query, keep_blank_values=True)
        params = {k: qs.get(k, [""])[0] for k in DETAIL_KEYS}
        img = tds[6].find("img")
        status = (img.get("alt") if img else tds[6].get_text(strip=True)) or ""
        rows.append({
            "system": tds[1].get_text(" ", strip=True),
            "biz": tds[2].get_text(" ", strip=True),
            "title": a.get_text(" ", strip=True),
            "period": _dates(tds[4].get_text(" ", strip=True)),
            "pub": _dates(tds[5].get_text(" ", strip=True)),
            "status": status.strip(),
            "params": params,
        })
    return rows


def run():
    notices = []
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        r = get(LIST_URL, params={"pageIndex": page}, timeout=20)
        r.raise_for_status()
        rows = _parse_page(r.text)
        if not rows:
            break
        for row in rows:
            p = row["params"]
            if not p["ancmId"] or not row["title"]:
                continue
            raw_id = f"{p['ancmId']}_{p['buclCd']}_{p['dtlAncmSn']}"
            nid = "tipa_" + re.sub(r"[^A-Za-z0-9_]", "_", raw_id)
            if nid in seen:
                continue
            seen.add(nid)
            dates = row["period"]
            deadline = dates[-1] if dates else ""
            period = f"{dates[0]} ~ {dates[1]}" if len(dates) >= 2 else (dates[0] if dates else "")
            try:
                tags = auto_tags(row["title"], BASE_TAGS)
            except Exception:
                tags = []
            item = {
                "id": nid,
                "axis": "지원사업",
                "name": row["title"],
                "sub": row["biz"],
                "perProject": "확인 필요",
                "totalBudget": "-",
                "ministry": "중소벤처기업부",
                "agency": "중소기업기술정보진흥원",
                "deadline": deadline,
                "period": period,
                "pubDate": row["pub"][0] if row["pub"] else "",
                "src": "TIPA",
                "url": f"{DETAIL_URL}?{urlencode(p)}",
                "tags": tags,
            }
            if row["status"]:
                item["status"] = row["status"]
            notices.append(item)
    return notices


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    result = run()
    print(f"수집: {len(result)}건")
    print(json.dumps(result[:3], ensure_ascii=False, indent=2))
