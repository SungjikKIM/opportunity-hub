# -*- coding: utf-8 -*-
"""한국생산기술연구원(KITECH) 사업공고 크롤러.

목록: GET https://www.kitech.re.kr/community/business?page=N  (서버 렌더링 HTML, 페이지당 20건)
  - 행: div.list-row (헤더 행은 div.list-row.table-title)
  - 컬럼: .no(번호) / .title a(제목, href=/pages/19?id=<글ID>&menuMode=READ&q=) / .date(등록일)
상세: GET https://www.kitech.re.kr/pages/19?id=<글ID>&menuMode=READ  (200, 본문 확인)

목록에 접수기간 컬럼이 없으므로 deadline 은 제목 안의 '(~9/22)' 같은 표기가 있을 때만
등록일 연도를 기준으로 추정한다. 없으면 "".
"""
import re

try:
    from common import get, auto_tags
except ImportError:
    from crawler.common import get, auto_tags

from bs4 import BeautifulSoup

BASE = "https://www.kitech.re.kr"
LIST_URL = BASE + "/community/business"
DETAIL_URL = BASE + "/pages/19?id={id}&menuMode=READ"

BASE_TAGS = [
    {"text": "#KITECH", "type": "agency"},
    {"text": "#산자부", "type": "ministry"},
]

MAX_PAGES = 2  # 페이지당 20건 → 최대 40건
ID_RE = re.compile(r"[?&]id=(\d+)")
DATE_RE = re.compile(r"(\d{4})[-.](\d{2})[-.](\d{2})")
TITLE_DL_RE = re.compile(r"~\s*(\d{1,2})\s*[/.]\s*(\d{1,2})")


def _title_deadline(title, pub_date):
    """제목의 '(~9/22)' 표기 → 'YYYY-09-22'. 연도는 등록일 기준(등록일보다 앞서면 다음 해)."""
    m = TITLE_DL_RE.search(title or "")
    if not m or not pub_date:
        return ""
    month, day = int(m.group(1)), int(m.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ""
    year = int(pub_date[:4])
    cand = f"{year:04d}-{month:02d}-{day:02d}"
    if cand < pub_date:
        cand = f"{year + 1:04d}-{month:02d}-{day:02d}"
    return cand


def _fetch_page(page):
    r = get(LIST_URL, params={"page": page}, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    rows = []
    for row in soup.select("div.list-row"):
        if "table-title" in (row.get("class") or []):
            continue
        a = row.select_one(".title a")
        if not a:
            continue
        m = ID_RE.search(a.get("href", ""))
        if not m:
            continue
        date_el = row.select_one(".date")
        dm = DATE_RE.search(date_el.get_text(strip=True) if date_el else "")
        rows.append({
            "pid": m.group(1),
            "title": a.get_text(" ", strip=True),
            "pubDate": f"{dm.group(1)}-{dm.group(2)}-{dm.group(3)}" if dm else "",
        })
    return rows


def run():
    notices = []
    seen = set()
    for page in range(1, MAX_PAGES + 1):
        rows = _fetch_page(page)
        if not rows:
            break
        for row in rows:
            nid = f"kitech_{row['pid']}"
            if nid in seen or not row["title"]:
                continue
            seen.add(nid)
            name = row["title"]
            try:
                tags = auto_tags(name, BASE_TAGS)
            except Exception:
                tags = list(BASE_TAGS)
            notices.append({
                "id": nid,
                "axis": "지원사업",
                "name": name,
                "sub": "사업공고",
                "perProject": "확인 필요",
                "totalBudget": "-",
                "ministry": "산업통상자원부",
                "agency": "한국생산기술연구원",
                "deadline": _title_deadline(name, row["pubDate"]),
                "period": "",
                "pubDate": row["pubDate"],
                "src": "KITECH",
                "url": DETAIL_URL.format(id=row["pid"]),
                "tags": tags,
            })
    return notices


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    result = run()
    print(f"수집: {len(result)}건")
    print(f"deadline 있음: {sum(1 for x in result if x['deadline'])}건")
    print(json.dumps(result[:3], ensure_ascii=False, indent=2))
