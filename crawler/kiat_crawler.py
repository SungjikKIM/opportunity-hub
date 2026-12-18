# -*- coding: utf-8 -*-
"""한국산업기술진흥원(KIAT) 사업공고 크롤러.

1) KIAT 홈페이지 사업공고 게시판 (board_id=90) — 주 수집원
   목록 페이지(/front/board/boardContentsListPage.do)는 껍데기이고, 실제 표는 JS(boardLiat)가
   POST /front/board/boardContentsListAjax.do 로 listFrm 을 직렬화해 HTML 조각을 받아 채운다.
     form: board_id=90, MenuId=b159c9dac684471b87256f1e25404f5e, miv_pageNo=N, miv_pageSize=20,
           state_filter=''(전체; 'W' 는 접수중만), searchkey=T ...
   행: tbody tr → td.td_title a[href="javascript:contentsView('<contents_id>')"],
       td.td_reg_date(공고일), td.td_app_term('YYYY-MM-DD~YYYY-MM-DD'),
       td.td_app_state span.app_state[data-start][data-end] (상태 텍스트는 JS 가 날짜로 계산)
   상세: GET /front/board/boardContentsView.do?contents_id=<id>  (200, 본문 확인)

2) K-PASS(KIAT 과제관리시스템) 사업공고 — 보조 수집원
   https://www.k-pass.kr 루트는 187바이트짜리 JS 리다이렉트(document.location → /main.do).
   목록: GET /notice/ancList.do?pageIndex=N (서버 렌더링, 페이지당 10건)
     행: 번호 | 구분(과제/수요조사/기타) | 공고명(span onclick="ancList.ancView('P3121','NEW')")
         | 접수기간 'YYYY-MM-DD ~ YYYY-MM-DD' + span.status '[접수중]'
   상세: GET /notice/ancView.do?ancId=<id>&gubun=NEW  (200, 본문 확인. 원래는 같은 폼 POST)
   KIAT 게시판과 대부분 겹치므로 공고명이 같은 건은 건너뛰고, 국제협력 등 K-PASS 에만
   있는 공고만 보탠다. K-PASS '공지사항'(noticeList)은 시스템 운영 공지라 수집하지 않는다.
"""
import re
from datetime import date

try:
    from common import get, post, auto_tags
except ImportError:
    from crawler.common import get, post, auto_tags

from bs4 import BeautifulSoup

KIAT_BASE = "https://www.kiat.or.kr"
KIAT_MENU_ID = "b159c9dac684471b87256f1e25404f5e"
KIAT_LIST_PAGE = KIAT_BASE + f"/front/board/boardContentsListPage.do?board_id=90&MenuId={KIAT_MENU_ID}"
KIAT_LIST_AJAX = KIAT_BASE + "/front/board/boardContentsListAjax.do"
KIAT_DETAIL = KIAT_BASE + "/front/board/boardContentsView.do?contents_id={cid}"

KPASS_BASE = "https://www.k-pass.kr"
KPASS_LIST = KPASS_BASE + "/notice/ancList.do"
KPASS_DETAIL = KPASS_BASE + "/notice/ancView.do?ancId={aid}&gubun=NEW"

BASE_TAGS = [
    {"text": "#KIAT", "type": "agency"},
    {"text": "#산자부", "type": "ministry"},
]

KIAT_PAGES = 2      # 페이지당 20건 → 최대 40건
KIAT_PAGE_SIZE = 20
KPASS_PAGES = 2     # 페이지당 10건 → 최대 20건 (KIAT 와 중복 제외 후 보탬)

DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
CONTENTS_RE = re.compile(r"contentsView\('([0-9a-zA-Z]+)'\)")
ANC_RE = re.compile(r"ancView\('([^']+)'")


def _norm(title):
    return re.sub(r"[\s\W_]+", "", title or "")


def _status(start, end, today=None):
    """KIAT app_state.js(fn_app_state2) 와 같은 규칙: 기간 내 접수중 / 시작 전 예정 / 그 외 마감."""
    if not (start and end):
        return ""
    today = today or date.today().isoformat()
    if start <= today <= end:
        return "접수중"
    if today < start:
        return "예정"
    return "마감"


def _item(nid, name, sub, start, end, pub_date, status, url):
    try:
        tags = auto_tags(name, BASE_TAGS)
    except Exception:
        tags = list(BASE_TAGS)
    item = {
        "id": nid,
        "axis": "지원사업",
        "name": name,
        "sub": sub,
        "perProject": "확인 필요",
        "totalBudget": "-",
        "ministry": "산업통상자원부",
        "agency": "한국산업기술진흥원",
        "deadline": end or "",
        "period": f"{start} ~ {end}" if start and end else "",
        "pubDate": pub_date or "",
        "src": "KIAT",
        "url": url,
        "tags": tags,
    }
    if status:
        item["status"] = status
    return item


# ---------------------------------------------------------------- KIAT 게시판
def _kiat_page(page):
    form = {
        "miv_pageNo": str(page), "miv_pageSize": str(KIAT_PAGE_SIZE), "total_cnt": "",
        "LISTOP": "", "mode": "W", "contents_id": "", "board_id": "90", "cate_id": "",
        "field_id": "", "intropage_boardUseYn": "", "MenuId": KIAT_MENU_ID,
        "state_filter": "", "contents_year": "", "start_date": "", "end_date": "",
        "searchkey": "T", "searchtxt": "",
    }
    headers = {"Referer": KIAT_LIST_PAGE, "X-Requested-With": "XMLHttpRequest"}
    r = post(KIAT_LIST_AJAX, data=form, headers=headers, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    rows = []
    for tr in soup.select("tbody tr"):
        a = tr.select_one("td.td_title a")
        if not a:
            continue
        m = CONTENTS_RE.search(a.get("href", "") + (a.get("onclick") or ""))
        if not m:
            continue
        reg = tr.select_one("td.td_reg_date")
        term = tr.select_one("td.td_app_term")
        st = tr.select_one("span.app_state")
        dates = DATE_RE.findall(term.get_text(" ", strip=True) if term else "")
        start = (st.get("data-start") if st else "") or (dates[0] if dates else "")
        end = (st.get("data-end") if st else "") or (dates[1] if len(dates) > 1 else "")
        pm = DATE_RE.search(reg.get_text(strip=True) if reg else "")
        rows.append({
            "cid": m.group(1),
            "title": a.get_text(" ", strip=True),
            "start": start,
            "end": end,
            "pubDate": pm.group(1) if pm else "",
        })
    return rows


def _collect_kiat():
    out = []
    for page in range(1, KIAT_PAGES + 1):
        rows = _kiat_page(page)
        if not rows:
            break
        for row in rows:
            if not row["title"]:
                continue
            out.append(_item(
                f"kiat_{row['cid']}", row["title"], "사업공고",
                row["start"], row["end"], row["pubDate"],
                _status(row["start"], row["end"]),
                KIAT_DETAIL.format(cid=row["cid"]),
            ))
    return out


# ---------------------------------------------------------------- K-PASS
def _kpass_page(page):
    r = get(KPASS_LIST, params={"pageIndex": page}, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    rows = []
    for tr in soup.select("tbody tr"):
        tds = tr.find_all("td")
        subj = tr.select_one("td.subject span[onclick]")
        if len(tds) < 4 or not subj:
            continue
        m = ANC_RE.search(subj.get("onclick", ""))
        if not m:
            continue
        term_td = subj.find_parent("td").find_next_sibling("td")
        term_text = term_td.get_text(" ", strip=True) if term_td else ""
        dates = DATE_RE.findall(term_text)
        st = term_td.select_one("span.status") if term_td else None
        raw_status = st.get_text(strip=True).strip("[]") if st else ""
        rows.append({
            "aid": m.group(1),
            "gubun": tds[1].get_text(strip=True),
            "title": subj.get_text(" ", strip=True),
            "start": dates[0] if dates else "",
            "end": dates[1] if len(dates) > 1 else "",
            "status": raw_status,
        })
    return rows


_KPASS_STATUS = {"접수중": "접수중", "접수전": "예정", "마감": "마감"}


def _collect_kpass(seen_titles):
    out = []
    for page in range(1, KPASS_PAGES + 1):
        rows = _kpass_page(page)
        if not rows:
            break
        for row in rows:
            key = _norm(row["title"])
            if not key or key in seen_titles:
                continue
            seen_titles.add(key)
            status = _KPASS_STATUS.get(row["status"], row["status"]) or _status(row["start"], row["end"])
            sub = f"K-PASS {row['gubun']}".strip()
            out.append(_item(
                f"kiat_kpass_{re.sub(r'[^A-Za-z0-9]', '_', row['aid'])}", row["title"], sub,
                row["start"], row["end"], "", status,
                KPASS_DETAIL.format(aid=row["aid"]),
            ))
    return out


def run():
    notices = []
    seen_ids = set()
    for it in _collect_kiat():
        if it["id"] not in seen_ids:
            seen_ids.add(it["id"])
            notices.append(it)

    seen_titles = {_norm(it["name"]) for it in notices}
    try:
        for it in _collect_kpass(seen_titles):
            if it["id"] not in seen_ids:
                seen_ids.add(it["id"])
                notices.append(it)
    except Exception as e:  # K-PASS 는 보조 수집원 — 실패해도 KIAT 결과는 유지
        print(f"[KIAT] K-PASS 수집 실패: {e}")

    return notices


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    result = run()
    print(f"수집: {len(result)}건 (K-PASS 보탬 {sum(1 for x in result if x['id'].startswith('kiat_kpass_'))}건)")
    print(f"deadline 있음: {sum(1 for x in result if x['deadline'])}건")
    print(json.dumps(result[:3], ensure_ascii=False, indent=2))
