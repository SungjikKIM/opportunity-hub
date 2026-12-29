# -*- coding: utf-8 -*-
"""진입점: 전체 크롤러를 실행하고 data/notices.json 으로 병합 저장한다.

각 크롤러는 try/except 로 감싸 실패해도 나머지를 계속 진행한다.
기존 notices.json 이 있으면 id 기준 중복을 제거하고 병합한다.
모든 공고에 classify_size() 를 적용해 sz 필드를 자동 분류한다.
"""
import os
import sys
import json
import datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import iris_crawler
import keit_crawler
import iitp_crawler
import bizinfo_crawler
import news_crawler
import iris_pre_crawler
import ntis_crawler
import demand_crawler
import newsletter_crawler
import motir_crawler
import smartfactory_crawler
import keit_srome_crawler
import hankyung_industry_crawler
import itco_domestic_crawler
import itco_global_crawler
import univ_rnd_crawler
import kitech_crawler
import kiat_crawler
import nipa_crawler
import tipa_crawler
from common import (
    is_allowed_ministry, is_company_fit, classify_size, classify_domain,
    classify_role, classify_grade, classify_stage, compute_status, titles_similar, STAGES,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(ROOT, "data", "notices.json")
INDEX_PATH = os.path.join(ROOT, "index.html")

SAMPLE_START = "/*SAMPLE_DATA_START*/"
SAMPLE_END = "/*SAMPLE_DATA_END*/"

CRAWLERS = [
    ("IRIS",       iris_crawler),
    ("KEIT",       keit_crawler),
    ("IITP",       iitp_crawler),
    ("BIZINFO",    bizinfo_crawler),
    ("NEWS",       news_crawler),
    ("IRIS사전공고", iris_pre_crawler),
    ("NTIS",       ntis_crawler),
    ("수요조사",    demand_crawler),
    ("뉴스레터",    newsletter_crawler),
    ("산자부",      motir_crawler),
    ("스마트공장닷컴", smartfactory_crawler),
    ("KEIT통합", keit_srome_crawler),
    ("한경산업",    hankyung_industry_crawler),
    ("IT동향(국내)", itco_domestic_crawler),
    ("IT동향(해외)", itco_global_crawler),
    ("대학산학협력단", univ_rnd_crawler),
    ("KITECH",     kitech_crawler),
    ("KIAT",       kiat_crawler),
    ("NIPA",       nipa_crawler),
    ("TIPA",       tipa_crawler),
]

# 전체교체형 크롤러(CRAWLERS 의 이름 기준): 이번 실행에서 1건 이상 수집되면
# 그 크롤러가 예전에 넣은 항목(item["origin"])을 모두 새 데이터로 교체한다.
# 단, 수요조사 단계 항목은 교체 대상에서 빼고 이력으로 누적한다(_is_history).
# IRIS 계열(IRIS/KEIT/IITP/IT동향)은 병합형 — 마감/보관기간으로만 정리된다.
REPLACE_ORIGINS = {
    "BIZINFO", "NEWS", "IRIS사전공고", "NTIS", "수요조사", "뉴스레터", "산자부",
    "스마트공장닷컴", "KEIT통합", "한경산업",
    "대학산학협력단", "KITECH", "KIAT", "NIPA", "TIPA",
}
# origin 필드가 생기기 전에 저장된 항목용(구버전 src 기준 교체 규칙)
LEGACY_REPLACE_SRCS = {
    "BIZINFO", "뉴스", "IRIS사전공고", "NTIS", "수요조사", "뉴스레터", "산자부",
    "스마트공장닷컴", "KEIT통합", "한경", "전자신문", "AI타임스",
}

# src 자체로 화이트리스트를 통과시키는 출처(ministry 대신 출처로 판단).
# 대학 산학협력단은 여러 부처 수요조사를 재게시하므로 ministry 가 비어 있을 수 있다.
SRC_ALLOW = {
    "NTIS", "IRIS사전공고", "수요조사", "스마트공장닷컴", "KEIT통합",
    "대학산학협력단", "KITECH", "KIAT", "NIPA", "TIPA",
}

# 대기업 기준으로 보지 않는 지역 기관 출처(IRIS 의 지역 TP 공고, 예전 JBTP 수집분)
REGIONAL_SRCS = {"TP", "JBTP"}

# 마감된 수요조사 이력 보관 기간(마감일 기준)
DEMAND_HISTORY_DAYS = 365

# 같은 공고가 여러 출처에 있을 때 남길 출처 우선순위(작을수록 우선).
# 원 전문기관 > 범부처 시스템 > 재게시(기업마당·대학) 순.
SRC_PRIORITY = {
    "KEIT통합": 0, "수요조사": 0, "KEIT": 1, "IITP": 1, "NIPA": 1, "TIPA": 1, "KIAT": 1,
    "KETEP": 1, "KISTEP": 1, "NRF": 1, "KITECH": 1, "INNOPOLIS": 1, "TP": 2,
    "스마트공장닷컴": 1, "IRIS": 2, "IRIS사전공고": 2, "NTIS": 3, "산자부": 3,
    "BIZINFO": 4, "대학산학협력단": 5,
}


def _dedup_tags(item):
    tags = item.get("tags") or []
    seen, deduped = set(), []
    for t in tags:
        if t.get("text") not in seen:
            deduped.append(t)
            seen.add(t["text"])
    return {**item, "tags": deduped}


def load_existing():
    if os.path.exists(DATA_PATH):
        try:
            with open(DATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠ 기존 notices.json 읽기 실패: {e}")
    return []


def _ministry_ok(item):
    """소관부처·출처 화이트리스트 통과 여부.

    부처 화이트리스트는 "정부지원사업"(grant listing) 축에만 의미가 있다.
    IT회사 동향/산업별 뉴스는 ministry 개념이 없으므로 그대로 통과시킨다.
    """
    if item.get("axis") != "지원사업":
        return True
    # 지역 테크노파크는 지역 중소기업 대상이라 대기업 기준에선 제외
    if item.get("src") in REGIONAL_SRCS or "테크노파크" in (item.get("agency") or ""):
        return False
    # NTIS·사전공고·수요조사·스마트공장닷컴 등은 ministry 대신 src 로 허용
    if item.get("src") in SRC_ALLOW:
        return True
    return is_allowed_ministry(item.get("ministry"))


def _fit(item):
    """보존 여부. 지원사업은 role 이 None(소상공인·창업·농어업 등)일 때만 제외하고,
    뉴스 축은 기존 부적합 키워드 필터를 그대로 쓴다.
    """
    if item.get("axis") == "지원사업":
        return classify_role(item.get("name"), item.get("sub")) is not None
    return is_company_fit(item.get("name"), item.get("sub"))


def _is_history(item):
    """마감돼도 지우지 않고 이력으로 쌓는 항목: 지원사업 중 수요조사 단계."""
    return item.get("axis") == "지원사업" and (
        item.get("stage") == "수요조사"
        or classify_stage(item.get("name"), item.get("src")) == "수요조사"
    )


def _richness(item):
    """중복 공고 중 무엇을 남길지 정할 때의 정보량 점수."""
    return (
        bool(item.get("deadline")) + bool(item.get("period")) + bool(item.get("post"))
        + (item.get("perProject") not in (None, "", "확인 필요"))
    )


def dedup_similar(items):
    """출처가 달라도 제목이 유사한 지원사업 공고는 하나로 합친다.

    남길 항목: 출처 우선순위(SRC_PRIORITY) → 정보량 순. 버린 쪽 출처는 alsoIn 에 기록.
    양쪽 모두 마감일이 있는데 서로 다르면(차수·분야가 다른 공고) 합치지 않는다.
    """
    grants = [it for it in items if it.get("axis") == "지원사업"]
    others = [it for it in items if it not in grants]
    grants.sort(key=lambda it: (SRC_PRIORITY.get(it.get("src"), 3), -_richness(it)))
    kept = []
    removed = 0
    for it in grants:
        dup_of = None
        for k in kept:
            if it.get("deadline") and k.get("deadline") and it["deadline"] != k["deadline"]:
                continue
            if titles_similar(it.get("name"), k.get("name")):
                dup_of = k
                break
        if dup_of is None:
            kept.append(it)
            continue
        removed += 1
        also = [s for s in (dup_of.get("alsoIn") or []) if s]
        for s in [it.get("src")] + (it.get("alsoIn") or []):
            if s and s != dup_of.get("src") and s not in also:
                also.append(s)
        dup_of["alsoIn"] = also
        # 더 이른 단계 정보/누락 필드 보강
        for f in ("deadline", "period", "pubDate"):
            if not dup_of.get(f) and it.get(f):
                dup_of[f] = it[f]
    return kept + others, removed


def main():
    collected = []
    dropped = 0
    replaced_srcs = set()
    replaced_origins = set()

    for name, mod in CRAWLERS:
        try:
            items = mod.run() or []
            for it in items:
                it["origin"] = name
            kept = [it for it in items if _ministry_ok(it) and _fit(it)]
            dropped += len(items) - len(kept)
            collected.extend(kept)
            if kept and name in REPLACE_ORIGINS:
                replaced_origins.add(name)
            replaced_srcs |= {it["src"] for it in kept if it.get("src")} & LEGACY_REPLACE_SRCS
            print(f"✓ {name}: {len(kept)}개 수집")
        except Exception as e:  # noqa: BLE001
            print(f"⚠ {name} 실패: {e}")

    if dropped:
        print(f"  · 부처 화이트리스트/무관(소상공인·창업·농어업 등) 필터로 {dropped}건 제외")

    # 병합: 교체형 크롤러는 기존 항목을 버리고 새 데이터로 교체.
    # 단 수요조사 단계 항목은 사이트 목록에서 내려가도 이력으로 남긴다.
    merged = {}
    for item in load_existing():
        if not (isinstance(item, dict) and "id" in item):
            continue
        origin = item.get("origin")
        replaced = (origin in replaced_origins) if origin else (item.get("src") in replaced_srcs)
        if replaced and not _is_history(item):
            continue
        merged[item["id"]] = _dedup_tags(item)
    for item in collected:
        if isinstance(item, dict) and "id" in item:
            merged[item["id"]] = item

    # 화이트리스트 + 적합 필터 재적용 (기존 데이터 잔존 방어)
    result = [it for it in merged.values() if _ministry_ok(it) and _fit(it)]

    # 지원사업: stage(단계) · role(참여형태) · status(접수상태) 부여
    today = datetime.date.today().isoformat()
    for it in result:
        if it.get("axis") != "지원사업":
            continue
        it.pop("fit", None)
        it["stage"] = classify_stage(it.get("name"), it.get("src"))
        it["role"] = classify_role(it.get("name"), it.get("sub"))
        it["grade"], it["gradeWhy"] = classify_grade(it.get("name"), it.get("sub"))
        if it.get("preselected"):   # 접수기간이 남았어도 새로 신청할 수 없는 공고
            it["grade"], it["gradeWhy"] = "하", "대상 기업 확정"
        it["status"] = compute_status(it.get("period"), it.get("deadline"), today, it.get("status", ""))

    # 마감(deadline 경과) 공고 제거: IRIS 등 병합형 소스는 재수집 시 사라진 마감
    # 공고를 자동으로 걸러내지 못하므로, 여기서 deadline 기준으로 직접 제거한다.
    # deadline 이 없는 항목(뉴스·뉴스레터 등 상시성 콘텐츠)은 유지한다.
    # 수요조사 단계는 마감 후 DEMAND_HISTORY_DAYS 동안 이력으로 보존(status='마감').
    history_cutoff = (datetime.date.today() - datetime.timedelta(days=DEMAND_HISTORY_DAYS)).isoformat()
    before_cnt = len(result)
    result = [
        it for it in result
        if not it.get("deadline") or it["deadline"] >= today
        or (_is_history(it) and it["deadline"] >= history_cutoff)
    ]
    expired_cnt = before_cnt - len(result)
    if expired_cnt:
        print(f"  · 마감된 공고 {expired_cnt}건 제외")
    kept_hist = sum(1 for it in result if it.get("status") == "마감")
    if kept_hist:
        print(f"  · 마감된 수요조사 이력 {kept_hist}건 보존")

    # 출처가 달라도 같은 공고(제목 유사)는 하나로 합침
    result, dup_cnt = dedup_similar(result)
    if dup_cnt:
        print(f"  · 제목 유사 중복 공고 {dup_cnt}건 병합")

    # 오래된 뉴스 제거: IT회사 동향/산업별 뉴스 모두 pubDate 기준 7일(일주일)
    # 보관(사용자 지정). pubDate 가 없는 항목(뉴스레터처럼 개별 게시일을 못
    # 뽑는 소스)은 판단 불가이므로 유지한다.
    # 국내 IT회사는 공식 보도자료라 월 몇 건뿐이므로 60일 보관
    NEWS_MAX_AGE_DAYS = {"IT회사 동향": 7, "산업별 뉴스": 7}
    DOMESTIC_IT_MAX_AGE_DAYS = 60

    def _news_max_age(it):
        if it["axis"] == "IT회사 동향" and it.get("region") == "domestic":
            return DOMESTIC_IT_MAX_AGE_DAYS
        return NEWS_MAX_AGE_DAYS[it["axis"]]

    today_date = datetime.date.today()
    before_news_cnt = len(result)
    result = [
        it for it in result
        if it.get("axis") not in NEWS_MAX_AGE_DAYS
        or not it.get("pubDate")
        or it["pubDate"] >= (today_date - datetime.timedelta(days=_news_max_age(it))).isoformat()
    ]
    stale_news_cnt = before_news_cnt - len(result)
    if stale_news_cnt:
        print(f"  · 오래된 뉴스 {stale_news_cnt}건 제외")

    # ministry 필드 정규화: 표기 변형 통일
    _MINISTRY_MAP = {
        "산업통상부": "산업통상자원부",
        "산업부": "산업통상자원부",
        "중기부": "중소벤처기업부",
        "과기부": "과학기술정보통신부",
    }
    for it in result:
        m = it.get("ministry", "")
        if m in _MINISTRY_MAP:
            it["ministry"] = _MINISTRY_MAP[m]

    # 태그명 마이그레이션: #산업부 → #산자부
    for it in result:
        for t in (it.get("tags") or []):
            if t.get("text") == "#산업부":
                t["text"] = "#산자부"

    # 전문기관·출처 태그 타입 마이그레이션: "ministry" → "agency"
    _AGENCY_TEXTS = {
        "#KEIT", "#IITP", "#NRF", "#TIPA", "#KISTEP", "#KIAT", "#NIPA", "#KETEP", "#INNOPOLIS",
        "#IRIS", "#BIZINFO", "#NTIS", "#IRIS사전공고", "#전자신문", "#디지털타임스", "#KEIT이슈픽", "#AI타임스",
    }
    for it in result:
        for t in (it.get("tags") or []):
            if t.get("text") in _AGENCY_TEXTS and t.get("type") == "ministry":
                t["type"] = "agency"

    # 도메인 태그 재생성: KEYWORD_RULES 변경 시 기존 캐시 항목도 자동 갱신
    from common import auto_tags as _retag
    for it in result:
        non_domain = [t for t in (it.get("tags") or []) if t.get("type") != "domain"]
        it["tags"] = _retag(it.get("name", ""), non_domain)

    # 모든 공고에 sz(규모) 및 domain(분야) 자동 분류
    for it in result:
        it["sz"] = classify_size(it.get("perProject"), it.get("totalBudget"))
        it["domain"] = classify_domain(it.get("name"), it.get("sub"))

    cnt = {"large": 0, "mid": 0, "small": 0}
    for it in result:
        cnt[it["sz"]] = cnt.get(it["sz"], 0) + 1

    grants = [it for it in result if it.get("axis") == "지원사업"]
    stage_cnt = {s: sum(1 for it in grants if it.get("stage") == s) for s in STAGES}
    print("  · 단계별: " + " / ".join(f"{s} {n}" for s, n in stage_cnt.items()))

    os.makedirs(os.path.dirname(DATA_PATH), exist_ok=True)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(
        f"✓ 총 {len(result)}개 공고 저장 "
        f"(대형: {cnt['large']} / 중형: {cnt['mid']} / 소형: {cnt['small']})"
    )

    inject_fallback(result)


def inject_fallback(result):
    """index.html 의 SAMPLE_DATA(폴백)에 실데이터를 주입."""
    if not os.path.exists(INDEX_PATH):
        return
    try:
        html = open(INDEX_PATH, encoding="utf-8").read()
        s, e = html.find(SAMPLE_START), html.find(SAMPLE_END)
        if s == -1 or e == -1:
            return
        payload = json.dumps(result, ensure_ascii=False)
        block = f"{SAMPLE_START}\nconst SAMPLE_DATA = {payload};\n"
        html = html[:s] + block + html[e:]
        open(INDEX_PATH, "w", encoding="utf-8").write(html)
        print(f"✓ index.html 폴백 데이터 갱신({len(result)}건)")
    except Exception as ex:  # noqa: BLE001
        print(f"⚠ index.html 폴백 주입 실패: {ex}")


if __name__ == "__main__":
    main()
