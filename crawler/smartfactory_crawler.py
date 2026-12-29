# -*- coding: utf-8 -*-
"""스마트공장닷컴(smart-factory.kr) 사업공고 크롤러.

smart-factory.kr 은 React SPA 이므로 HTML 파싱 대신 내부 JSON API 를 직접 호출한다.
API: POST /usr/bg/ba/ma/bsnsPbanc/selectBsnsPbancPage.do
     body: {"key":"list", "rcptStts":"", "ordrSe":"REG", "currentPage": N}

통합공고(unyPbancYn == "Y", 예: 2027-U-0001 '2027년 스마트공장 구축지원사업 모집공고')는
dtlPbancNm 이 null 로 내려온다. 과거 코드는 None.strip() 에서 AttributeError 로
run() 전체가 죽어 스마트공장닷컴 수집분이 통째로 0건이 됐다.
→ 이름은 dtlPbancNm or pbancNm 으로 대체하고, 통합공고의 세부사업(정부일반형/제조AI특화/
  자율형/AX선도모델)은 공개 API 로 펼쳐 별도 항목으로 추가한다.
  - 세부사업 코드표: POST /cm/codeList.do {"groupCd":"DV1"}  (groupExpln "통합공고 세부사업")
  - 현재 접수 가능한 통합공고 분야 트리: POST /usr/bm/tr/aa/asmtAply/selectAsmtAplyUnyStep1.do
    {"key":"biz"} → bizList[].bizDept2List[].bizDept3List[].dv1 ("DV1001|DV1002" 등)
rcptStts: "1" 접수중, "2" 접수예정, "3" 접수마감 (목록 화면 JS 기준).
"""
import html
import re

try:
    from common import post, auto_tags, is_preselected
except ImportError:
    from crawler.common import post, auto_tags, is_preselected

BASE = "https://www.smart-factory.kr"
API_URL = BASE + "/usr/bg/ba/ma/bsnsPbanc/selectBsnsPbancPage.do"
LIST_URL = BASE + "/usr/bg/ba/ma/bsnsPbanc"
DETAIL_BASE = BASE + "/usr/bg/ba/ma/bsnsPbancDtl"

BASE_TAGS = [
    {"text": "#중기부", "type": "ministry"},
    {"text": "#TIPA", "type": "agency"},
]

CODE_URL = BASE + "/cm/codeList.do"
UNY_STEP1_URL = BASE + "/usr/bm/tr/aa/asmtAply/selectAsmtAplyUnyStep1.do"
APLY_REFERER = BASE + "/usr/bm/tr/aa/asmtAply"

DETAIL_API = BASE + "/usr/bg/ba/ma/bsnsPbanc/selectBsnsPbancDtlPage.do"

RCPT_STTS = {"1": "접수중", "2": "접수예정", "3": "마감"}
# 공고문/보도자료 표기에 맞춘 표시명 (코드표 label 이 다를 때만)
DV1_DISPLAY = {"자율형": "자율형공장", "AX선도모델": "상생형 AX 선도모델"}

DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
MAX_PAGES = 5  # 최대 50건 (페이지당 10건)


def _deadline(period_text):
    """'2026-06-18 00:00 ~ 2026-07-14 23:50' → '2026-07-14'. 없으면 ''."""
    dates = DATE_RE.findall(period_text or "")
    return dates[-1] if len(dates) >= 2 else (dates[0] if dates else "")


def _period(period_text):
    """'2026-06-18 00:00 ~ 2026-07-14 23:50' → '2026-06-18 ~ 2026-07-14'. 없으면 ''."""
    dates = DATE_RE.findall(period_text or "")
    if len(dates) >= 2:
        return f"{dates[0]} ~ {dates[1]}"
    return dates[0] if dates else ""


def _item_id(pbancId, pbancSn):
    safe = re.sub(r"[^A-Za-z0-9]", "_", str(pbancId))
    return f"sf_{safe}_{pbancSn}"


def _detail_url(pbancId, pbancSn):
    return f"{DETAIL_BASE}?pbancId={pbancId}&pbancSn={pbancSn}"


def _fetch_page(page):
    headers = {
        "Content-Type": "application/json",
        "Referer": LIST_URL,
    }
    r = post(API_URL, json={"key": "list", "rcptStts": "", "ordrSe": "REG", "currentPage": page},
             headers=headers, timeout=20)
    r.raise_for_status()
    data = r.json()
    model = data.get("modelAndView", {}).get("model", {})
    pbanc_list = model.get("pbancList") or []
    pagination = data.get("paginationInfo", {})
    total_pages = int(pagination.get("totalPageCount", 1))
    return pbanc_list, total_pages


def _json_headers(referer):
    return {"Content-Type": "application/json", "Referer": referer}


def _preselected(pbancId, pbancSn):
    """이미 심의가 끝난 기업만 신청하는 공고인지 상세 본문으로 확인. 실패하면 False."""
    try:
        info = post(DETAIL_API, json={"key": "info", "pbancId": pbancId, "pbancSn": pbancSn},
                    headers=_json_headers(_detail_url(pbancId, pbancSn)), timeout=20).json()
        body = (info.get("pbancInfo") or {}).get("pbancCn") or ""
        return is_preselected(html.unescape(re.sub(r"<[^>]+>", " ", body)))
    except Exception:  # noqa: BLE001
        return False


def _uny_sub_programs():
    """통합공고 세부사업 목록 [(code, label, [분야/수행기관 이름...]), ...]. 실패 시 []."""
    try:
        codes = post(CODE_URL, json={"groupCd": "DV1"},
                     headers=_json_headers(APLY_REFERER), timeout=20).json().get("DV1") or []
        tree = post(UNY_STEP1_URL, json={"key": "biz"},
                    headers=_json_headers(APLY_REFERER), timeout=20).json().get("bizList") or []
    except Exception:
        return []
    fields = {}  # DV1 code -> [대분류: 분야(수행기관)]
    for b1 in tree:
        for b2 in b1.get("bizDept2List") or []:
            for b3 in b2.get("bizDept3List") or []:
                for code in (b3.get("dv1") or "").split("|"):
                    if code:
                        fields.setdefault(code, []).append(f"{b1.get('value', '')}:{b3.get('value', '')}")
    out = []
    for c in codes:
        code, label = c.get("value", ""), (c.get("label") or "").strip()
        if not code or not label:
            continue
        # 트리에 해당 코드 분야가 하나도 없으면 현재 접수 대상이 아님 → 제외
        if tree and code not in fields:
            continue
        out.append((code, DV1_DISPLAY.get(label, label), fields.get(code, [])))
    return out


def run():
    notices = []
    uny_subs = None  # lazy
    seen_ids = set()

    for page in range(1, MAX_PAGES + 1):
        items, total_pages = _fetch_page(page)
        for item in items:
            pbanc_id = item.get("pbancId", "")
            pbanc_sn = item.get("pbancSn", 0)
            nid = _item_id(pbanc_id, pbanc_sn)
            if nid in seen_ids:
                continue
            seen_ids.add(nid)

            is_uny = item.get("unyPbancYn") == "Y"
            # 통합공고는 dtlPbancNm 이 null → pbancNm 으로 대체
            name = (item.get("dtlPbancNm") or item.get("pbancNm") or "").strip()
            if not name:
                continue

            rcpt_raw = item.get("rcptYmdDa2001") or ""
            ext_raw = item.get("rcptYmdDa2002") or ""  # 화면상 '기간연장' 값
            deadline = _deadline(ext_raw) or _deadline(rcpt_raw)
            period = _period(rcpt_raw)
            url = _detail_url(pbanc_id, pbanc_sn)

            try:
                tags = auto_tags(name, BASE_TAGS)
            except Exception:
                tags = []

            status = RCPT_STTS.get(str(item.get("rcptStts") or ""), "")
            sub = item.get("bizClsfYrNm") or ""
            notices.append({
                "id": nid,
                "axis": "지원사업",
                "name": name,
                "sub": sub,
                "perProject": "확인 필요",
                "totalBudget": "-",
                "ministry": "중소벤처기업부",
                "agency": "중소기업기술정보진흥원",
                "deadline": deadline,
                "period": period,
                "pubDate": item.get("pbancYmd") or "",
                "status": status,
                "src": "스마트공장닷컴",
                "url": url,
                "tags": tags,
            })

            if status in ("접수중", "접수예정") and _preselected(pbanc_id, pbanc_sn):
                notices[-1]["preselected"] = True

            # 통합공고(접수중/접수예정)는 세부사업을 펼쳐 개별 항목으로 추가
            if is_uny and status in ("접수중", "접수예정"):
                if uny_subs is None:
                    uny_subs = _uny_sub_programs()
                for code, label, flds in uny_subs:
                    sub_name = f"{name} - {label}"
                    try:
                        sub_tags = auto_tags(sub_name, BASE_TAGS)
                    except Exception:
                        sub_tags = []
                    detail = f"통합공고 세부사업 · 분야 {len(flds)}개" if flds else "통합공고 세부사업"
                    notices.append({
                        "id": f"{nid}_{code.lower()}",
                        "axis": "지원사업",
                        "name": sub_name,
                        "sub": detail,
                        "perProject": "확인 필요",
                        "totalBudget": "-",
                        "ministry": "중소벤처기업부",
                        "agency": "중소기업기술정보진흥원",
                        "deadline": deadline,
                        "period": period,
                        "pubDate": item.get("pbancYmd") or "",
                        "status": status,
                        "src": "스마트공장닷컴",
                        "url": url,
                        "tags": sub_tags,
                    })

        if page >= total_pages:
            break

    return notices


if __name__ == "__main__":
    import json
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    result = run()
    print(f"수집: {len(result)}건")
    print(json.dumps(result[:3], ensure_ascii=False, indent=2))
