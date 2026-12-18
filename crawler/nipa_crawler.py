# -*- coding: utf-8 -*-
"""정보통신산업진흥원(NIPA) 사업공고 크롤러.

목록: GET https://www.nipa.kr/home/2-2?curPage=N  (서버 렌더링 HTML, 페이지당 10건)
  table.tbgg tbody tr →
    td[1] div.d-day b    : 남은신청기간/상태 (예: '종료', 'D-5')
    td[2] a[href]        : /home/2-2/{게시물번호}  (제목)
          span.bluebox   : 사업명
          span.bco       : '신청기간 : YYYY-MM-DD HH:MM ~ YYYY-MM-DD HH:MM'
    td[4] span.bco       : 작성일자
상세: GET https://www.nipa.kr/home/2-2/{게시물번호}
"""
import re

try:
    from common import get, post, auto_tags  # noqa: F401
except ImportError:
    from crawler.common import get, post, auto_tags  # noqa: F401

from bs4 import BeautifulSoup

BASE = "https://www.nipa.kr"
LIST_URL = BASE + "/home/2-2"
MAX_PAGES = 5  # 페이지당 10건 → 최대 50건

BASE_TAGS = [
    {"text": "#NIPA", "type": "agency"},
    {"text": "#과기부", "type": "ministry"},
]

DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
ID_RE = re.compile(r"/home/2-2/(\d+)")


def _parse_page(html):
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for tr in soup.select("table.tbgg tbody tr"):
        a = tr.find("a", href=ID_RE)
        if not a:
            continue
        m = ID_RE.search(a["href"])
        tds = tr.find_all("td", recursive=False)
        status_el = tr.select_one("div.d-day")
        status = status_el.get_text(" ", strip=True) if status_el else ""
        sub_el = tr.select_one("span.bluebox")
        sub = sub_el.get_text(" ", strip=True) if sub_el else ""
        period_txt = ""
        for sp in tr.select("td.tl span.bco"):
            t = sp.get_text(" ", strip=True)
            if "신청기간" in t:
                period_txt = t
                break
        pub = ""
        if tds:
            pm = DATE_RE.search(tds[-1].get_text(" ", strip=True))
            pub = pm.group(1) if pm else ""
        rows.append({
            "no": m.group(1),
            "title": a.get_text(" ", strip=True),
            "sub": sub,
            "status": status,
            "period_txt": period_txt,
            "pub": pub,
        })
    return rows


def run():
    notices = []
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        r = get(LIST_URL, params={"curPage": page}, timeout=20)
        r.raise_for_status()
        rows = _parse_page(r.text)
        if not rows:
            break
        for row in rows:
            nid = f"nipa_{row['no']}"
            if nid in seen or not row["title"]:
                continue
            seen.add(nid)
            dates = DATE_RE.findall(row["period_txt"])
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
                "sub": row["sub"],
                "perProject": "확인 필요",
                "totalBudget": "-",
                "ministry": "과학기술정보통신부",
                "agency": "정보통신산업진흥원",
                "deadline": deadline,
                "period": period,
                "pubDate": row["pub"],
                "src": "NIPA",
                "url": f"{LIST_URL}/{row['no']}",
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
