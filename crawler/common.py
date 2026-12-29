# -*- coding: utf-8 -*-
"""크롤러 공통 유틸: HTTP 세션, SSL 프록시 대응, 키워드 기반 자동 태깅."""
import re
import warnings
import requests
import xml.etree.ElementTree as ET
from email.utils import parsedate

# ── 사내 SSL 프록시(MITM 자체서명 CA) 대응 ──────────────────────────────
# 사내망은 Zscaler 등 프록시가 TLS를 가로채며 자체 루트 CA로 재서명한다.
# 이 루트 CA는 보통 Windows 인증서 저장소에 설치돼 있으므로,
# truststore 로 OS 신뢰저장소를 파이썬 ssl 에 주입하면 검증이 통과된다.
_TRUSTSTORE_OK = False
try:
    import truststore
    truststore.inject_into_ssl()
    _TRUSTSTORE_OK = True
except Exception:
    # truststore 미설치/실패 시 get() 에서 verify=False 폴백 사용
    pass

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9",
}

# 리다이렉트/쿠키 유지를 위한 공용 세션
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
SESSION.trust_env = True  # 환경변수 프록시(HTTP_PROXY 등) 자동 적용

# (키워드 리스트, 태그텍스트, 태그타입)
KEYWORD_RULES = [
    (["산업부"], "#산자부", "ministry"),
    (["과기부"], "#과기부", "ministry"),
    (["중기부"], "#중기부", "ministry"),
    (["NIPA", "정보화진흥원"], "#NIPA", "agency"),
    (["KIAT", "산업기술진흥원"], "#KIAT", "agency"),
    (["KETEP", "에너지기술평가원"], "#KETEP", "agency"),
    (["기술개발"], "#기술개발", "biztype"),
    (["실증"], "#실증", "biztype"),
    (["보급", "확산"], "#보급확산", "biztype"),
    (["컨소시엄"], "#컨소시엄", "biztype"),
    (["AX", "AI전환", "선도모델"], "#AX전환", "biztype"),
    (["상생형", "상생협력", "대중소상생"], "#상생협력", "biztype"),
    (["주관기관모집", "주관기관 모집"], "#주관기관모집", "role"),
    (["TIPA", "기술정보진흥원"], "#TIPA", "agency"),
    (["주관"], "#주관기관", "role"),
    (["참여"], "#참여기관", "role"),
    (["수요기업"], "#수요기업", "role"),
    (["대기업"], "#대기업참여가능", "role"),
    # ── 도메인 (6 카테고리) ────────────────────────────────────────────────
    # 산업별 뉴스 탭의 6개 도메인 서브탭과 1:1 대응(동향/KEIT 탭은 도메인이 아니라
    # src=='뉴스레터' 로 별도 분리). classify_news_domain() 도 이 규칙을 재사용한다.
    # 순서 = 매칭 우선순위(좁은 카테고리 먼저, 소재·에너지가 마지막 캐치올).
    (["철강", "포스코", "현대제철", "동국제강", "세아제강",
      "철근", "후판", "냉연", "열연", "고로", "제철"], "#철강", "domain"),
    (["AI", "인공지능", "피지컬AI", "피지컬", "로봇", "협동로봇",
      "스마트공장", "스마트제조", "디지털전환", "DX", "디지털트윈",
      "예지보전", "비전검사", "머신비전", "자율제조", "자율화", "데이터",
      "에듀테크", "EdTech", "edtech", "이러닝", "e-러닝", "이-러닝",
      "스마트교육", "디지털교육", "교육플랫폼", "학습관리시스템", "LMS",
      "교육콘텐츠", "교육소프트웨어", "에드테크", "교육기술", "학습콘텐츠",
      "원격교육", "교육데이터", "AI교육", "AI 교육"], "#AI", "domain"),
    (["반도체", "디스플레이", "시스템반도체", "웨이퍼", "전자", "가전",
      "파운드리", "팹리스", "OLED"], "#반도체·전자", "domain"),
    (["자동차", "전기차", "수소차", "자율주행", "모빌리티", "EV",
      "배터리", "이차전지"], "#모빌리티·자동차", "domain"),
    (["석유화학", "화학공정", "화학산업", "화학소재", "정유"], "#석유화학", "domain"),
    (["금속재료", "금속", "소재", "뿌리기술", "세라믹", "화합물",
      "섬유", "탄소나노", "탄소소재", "탄소중립", "탄소", "ESG", "수소",
      "신재생", "재생에너지", "태양광", "풍력",
      "조선", "방산", "해양", "항공", "공급망", "SCM", "물류",
      "뿌리산업", "도금", "주조", "단조", "용접", "표면처리"], "#소재·에너지", "domain"),
]

# 산업별 뉴스 탭 도메인 서브탭 6개(고정 순서). classify_news_domain() 반환값은
# 항상 이 중 하나. '동향(KEIT)' 은 도메인이 아니라 src=='뉴스레터' 로 별도 탭 처리.
NEWS_DOMAINS = ["철강", "AI", "반도체·전자", "모빌리티·자동차", "소재·에너지", "석유화학"]
_NEWS_DOMAIN_RULES = [(kws, label.lstrip("#")) for kws, label, typ in KEYWORD_RULES if typ == "domain"]


def classify_news_domain(title, default=None):
    """기사 제목 → 산업별 뉴스 4개 도메인 중 하나(단일값, 첫 매칭 우선).

    한경 산업 섹션은 AI·로봇 전용 섹션이 없어(로봇 기사가 중공업/반도체·전자에
    섞여 나옴) 섹션 라벨 대신 이 키워드 분류기로 재분류한다. 매칭 안 되면
    default(호출부가 넘긴 원 섹션의 기본 도메인)를 반환.
    """
    text = title or ""
    for keywords, label in _NEWS_DOMAIN_RULES:
        if any(kw in text for kw in keywords):
            return label
    return default


# ── 소관부처 화이트리스트 ───────────────────────────────────────────────
# 이 부처들의 공고만 저장한다. 그 외(조달청·국토부·복지부·농진청 등)는 제외.
MINISTRY_WHITELIST = [
    "산업통상자원부",
    "과학기술정보통신부",
    "중소벤처기업부",
]

# 출처별 부처 표기 변형(IRIS '산업통상부', 기업마당 '중기부' 등)까지 허용하는
# 정규화 키워드. 화이트리스트 부처를 포괄하도록 핵심 토큰만 사용한다.
_ALLOW_KEYWORDS = (
    "산업통상", "산업부", "산업",   # 산업부 / 산업통상자원부 / 산업통상부
    "과학기술", "과기",            # 과학기술정보통신부 / 과기부
    "중소벤처", "중기",            # 중소벤처기업부 / 중기부
    "KEIT", "IITP", "KIAT", "NIPA", "KETEP", "KOTECH", "NTIS",  # 전문기관 직접 표기
    "TIPA", "기술정보진흥원",       # 중소기업기술정보진흥원
    "스마트공장",                   # 스마트공장 사업
    "교육부", "교육혁신",           # 에듀테크 관련 교육부
    "뉴스",                        # 뉴스/보도자료 항목
    "수요조사",                     # 수요조사 공고
    "뉴스레터",                     # 기관 간행물
)


def is_allowed_ministry(name):
    """소관부처명이 화이트리스트에 해당하는지(표기 변형 허용) 여부."""
    if not name:
        return False
    return any(kw in name for kw in _ALLOW_KEYWORDS)


# ── 대기업 대상 아닌 공고 키워드 ─────────────────────────────────────
# 소상공인·창업·투자/융자연계·농어업 등 회사 규모·성격에 맞지 않는 공고는
# 수집 단계에서 제외한다(저장하지 않음).
UNFIT_KEYWORDS = (
    "소상공인", "소공인", "자영업", "예비창업", "청년창업", "재창업",
    "초기창업", "창업초기", "창업도약", "1인 창업", "1인창업", "1인기업",
    "마을기업", "사회적기업", "사회적경제", "협동조합", "전통시장", "골목상권",
    "소셜벤처", "여성기업", "장애인기업", "시니어",
    "농업", "농촌", "어업", "어촌", "귀농", "임업", "축산", "수산업",
    "투자연계", "투자형", "융자", "보증", "바우처", "상권", "점포",
)


AMOUNT_RE = re.compile(r'(\d+[\.,]?\d*)\s*(억|조)')


def extract_amount(text):
    """텍스트에서 첫 번째 금액(억 단위 float) 추출. 없으면 None."""
    if not text:
        return None
    m = AMOUNT_RE.search(str(text))
    if not m:
        return None
    val = float(m.group(1).replace(',', ''))
    if m.group(2) == '조':
        val *= 10000
    return val


def classify_size(per_project=None, total=None):
    """규모 분류. 반환: 'large' | 'mid' | 'small'.

    대형: 과제당 20억↑ or 총사업비 500억↑
    중형: 과제당 5억~20억 or 총사업비 100억~500억
    소형/미확인: 그 이하 → 'small'
    """
    pp = extract_amount(str(per_project or ''))
    tb = extract_amount(str(total or ''))
    if (pp is not None and pp >= 20) or (tb is not None and tb >= 500):
        return 'large'
    if (pp is not None and pp >= 5) or (tb is not None and tb >= 100):
        return 'mid'
    return 'small'


def is_company_fit(name, sub=""):
    """대기업이 참여할 수 있는 공고인지(부적합 키워드 미포함) 여부.

    뉴스 축 필터용으로만 남겨 둔다. 지원사업 공고는 classify_role() 이
    None(=진짜 무관) 일 때만 제외하고, 나머지는 role 태그를 붙여 보존한다.
    """
    text = (name or "") + " " + (sub or "")
    return not any(kw in text for kw in UNFIT_KEYWORDS)


# ── 지원사업 role(공고 참여 형태) 분류 ───────────────────────────────────
# 공고를 지우지 않고 "공고가 어떤 참여 형태를 모집하는지" 태그만 붙인다.
#   공급기업 : 중소·중견 대상이지만 IT/솔루션 공급기업으로 참여 가능
#              (스마트공장·AI바우처·AX 보급 등)
#   주관     : 대기업/중견이 주관기관으로 신청 가능한 R&D·사업
#   참여기관 : 컨소시엄·공동연구 등 참여기관으로 들어가는 형태
# 소상공인·창업·농어업 등 진짜 무관한 것만 None(제외).

# 진짜 무관 키워드. UNFIT_KEYWORDS 에서 '바우처'(AI·데이터바우처는 공급기업
# 참여 가능)와 '투자연계/투자형'(R&D 트랙명에도 쓰임)은 뺐다.
ROLE_EXCLUDE_KEYWORDS = (
    "소상공인", "소공인", "자영업", "예비창업", "청년창업", "재창업",
    "초기창업", "창업초기", "창업도약", "1인 창업", "1인창업", "1인기업",
    "마을기업", "사회적기업", "사회적경제", "협동조합", "전통시장", "골목상권",
    "소셜벤처", "여성기업", "장애인기업", "시니어",
    "농업", "농촌", "어업", "어촌", "귀농", "임업", "축산", "수산업",
    "융자", "보증", "상권", "점포",
)
# 바우처 중 공급기업으로 들어갈 수 없는 종류(수혜기업만 받는 바우처)
_NON_SUPPLY_VOUCHER = ("수출바우처", "혁신바우처", "관광", "고용")

ROLE_SUPPLIER_KEYWORDS = (
    "스마트공장", "스마트팩토리", "스마트제조", "제조AI", "제조 AI", "자율형공장",
    "AI바우처", "AI 바우처", "데이터바우처", "데이터 바우처", "클라우드바우처",
    "바우처", "공급기업", "도입기업", "구축지원", "도입지원", "보급", "확산",
    "공정자동화", "로봇활용", "AX", "DX", "디지털전환", "AI전환", "선도모델", "상생형",
)
ROLE_LEAD_KEYWORDS = ("주관기관", "주관 기관", "대기업", "중견")
ROLE_PARTNER_KEYWORDS = (
    "컨소시엄", "참여기관", "공동연구", "공동 연구", "수요기업", "얼라이언스", "협의체",
)
ROLES = ("공급기업", "주관", "참여기관")


def classify_role(name, sub=""):
    """지원사업 → '공급기업' | '주관' | '참여기관' | None(무관, 제외).

    우선순위: 제외 > 공급기업 > 주관(명시) > 참여기관 > 주관(기본값, R&D 등).
    """
    text = (name or "") + " " + (sub or "")
    if any(kw in text for kw in ROLE_EXCLUDE_KEYWORDS):
        return None
    if "바우처" in text and any(kw in text for kw in _NON_SUPPLY_VOUCHER):
        return None
    if any(kw in text for kw in ROLE_SUPPLIER_KEYWORDS):
        return "공급기업"
    if any(kw in text for kw in ROLE_LEAD_KEYWORDS):
        return "주관"
    if any(kw in text for kw in ROLE_PARTNER_KEYWORDS):
        return "참여기관"
    return "주관"


# ── 지원사업 grade(적합도 상·중·하) 분류 ─────────────────────────────────
# 기준: "그룹 안팎의 제조기업을 AX 전환해 주는 회사"에 맞는 사업 성향인가.
# 제조산업이면 업종 불문 우리가 할 수 있다고 보고, 주최 기관·지원 대상 규모로 깎지 않는다.
# 공고를 지우지 않고 등급과 이유만 붙인다. 신청 자격은 판정하지 않는다.
#   상 : 제조 현장의 AI·자동화·디지털전환 사업
#   중 : 그 밖의 제조산업 사업 전체, 그리고 규모가 작은 기초단계 스마트공장
#   하 : 제조 사업이 아니거나, 성향이 교육·창업·전시·행정인 공고
GRADES = ("상", "중", "하")

# 제조 관련 말이 있어도 사업 성향이 다른 공고: (이유, 공고명에 들어가는 말)
_LOW_RULES = (
    ("창업", ("창업", "스타트업", "벤처", "액셀러레이", "IR 참여", "투자유치")),
    ("교육·인력양성", ("대학", "산학", "인재", "연구인력", "전문인력", "부트캠프", "교육훈련", "첫경력")),
    ("기초연구", ("기초연구", "연구실(", "미래연구센터", "양자컴퓨터")),
    ("전시·판로", ("전시회", "산업전 ", "한국관", "시장개척", "판로", "쇼룸", "수출컨소시엄")),
    ("행정 안내", ("평가 결과", "평가결과", "선정 결과", "선정결과", "평가기관", "운용사", "지정계획", "포상")),
)
_SMALL_SCALE = ("(기초", "_기초", "기초단계", "신규구축", "동일수준")

# 그 자체로 제조 AX 인 말
_AX_DIRECT_RE = re.compile(
    r"(?<![A-Za-z])M?\.?AX(?![A-Za-z])|스마트\s?공장|스마트\s?팩토리|스마트\s?제조|자율형\s?공장|자율\s?제조|"
    r"제조\s?AI|AI\s?제조|AI\s?팩토리|제조\s?데이터|공정\s?자동화|제조\s?혁신|마이크로팩토리|"
    r"상생형|자율실험실|가상공학|산업\s?AI|피지컬\s?AI"
)
# 제조 맥락이 함께 있어야 상으로 보는 말
_AI_RE = re.compile(
    r"(?<![A-Za-z])(AI|DX)(?![A-Za-z])|인공지능|디지털(?!\s?(?:헬스|콘텐츠))|스마트|디지털\s?트윈|로봇|자동화|지능형|에이전트"
)
_MANUFACTURING_KEYWORDS = (
    "제조", "공장", "생산", "공정", "산업기술", "소재", "부품", "소부장", "뿌리", "장비", "기계",
    "철강", "금속", "비철", "광물", "자원분야", "반도체", "디스플레이", "배터리", "이차전지", "전자", "전기기기",
    "자동차", "모빌리티", "조선", "항공", "우주", "방산", "화학", "PFAS", "세라믹", "섬유", "나노",
    "시멘트", "Carbon", "탄소규제", "산업그린", "바이오헬스", "의료기기", "식품", "플랜트", "원전",
    "산업 공급망", "가치사슬", "수소", "산업통상부-중기부",
)


def classify_grade(name, sub=""):
    """지원사업 → (등급 '상'|'중'|'하', 이유). 사업명만으로 성향을 본다."""
    name = (name or "").replace("중소벤처기업부", "중기부")   # '벤처' 규칙에 걸리지 않게
    text = name + " " + (sub or "")
    for reason, kws in _LOW_RULES:
        if any(kw in name for kw in kws):
            return "하", reason
    manufacturing = any(kw in text for kw in _MANUFACTURING_KEYWORDS)
    if _AX_DIRECT_RE.search(text) or (manufacturing and _AI_RE.search(text)):
        if any(kw in name for kw in _SMALL_SCALE):
            return "중", "제조 AX(소규모)"
        return "상", "제조 AX"
    if manufacturing:
        return "중", "제조산업"
    return "하", "제조 관련 언급 없음"


# ── 지원사업 stage(본공고 전 단계) 분류 ──────────────────────────────────
# 우선순위: 설명회·공청회 > 사전공고 > 수요조사 > 본공고.
# ('수요조사 설명회'는 설명회 일정이 핵심이라 설명회·공청회로 본다.)
STAGES = ("수요조사", "설명회·공청회", "사전공고", "본공고")
_STAGE_RULES = [
    ("설명회·공청회", ("설명회", "공청회", "간담회", "설명 회")),
    ("사전공고", ("사전공고", "사전 공고", "사전공개", "사전 공개", "사전안내", "사전 안내",
              "예고", "(안) 공개", "(안)공개")),
    ("수요조사", ("수요조사", "수요 조사", "기술수요", "수요발굴", "과제기획", "과제 기획",
              "기획 의견", "의견수렴", "의견 수렴", "RFP", "품목발굴", "아이디어 공모")),
]


def classify_stage(title, src=""):
    """공고 제목 → '수요조사' | '설명회·공청회' | '사전공고' | '본공고'.

    제목 키워드로 1차 분류하고, 키워드가 없더라도 수요조사 전용 출처(src='수요조사')
    항목은 수요조사로 본다.
    """
    text = title or ""
    for stage, kws in _STAGE_RULES:
        if any(kw in text for kw in kws):
            return stage
    if src == "수요조사":
        return "수요조사"
    return "본공고"


# ── 상세 본문 판독 ─────────────────────────────────────────────────────
# 접수기간이 남아 있어도 이미 뽑힌 기업만 신청할 수 있는 공고
_PRESELECTED_RE = re.compile(
    r"(심의|심사|선정)\s*(가|이)?\s*완료\s*된\s*\S*\s*(도입|참여|대상)?\s*기업|안내\s*받은\s*\S*\s*기업\S*\s*만"
)
_PERIOD_LABEL_RE = re.compile(r"(신청|접수|모집|제출)\s*(기간|기한)\s*[:：-]")
_PERIOD_END_RE = re.compile(r"[□☐▢▪◦❍※■]|\s[-·]\s|신청\s*(자격|방법|서류)|(접수|제출)\s*방법|지원\s*(규모|기간)|/")
_LOOSE_DATE_RE = re.compile(r"(?:(20\d{2}|\d{2})\s*\.\s*)?(\d{1,2})\s*\.\s*(\d{1,2})(?!\d)")
_KO_DATE_RE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")


def is_preselected(body):
    """본문에 '사전 심의 완료된 기업만 신청' 같은 제한이 있는지."""
    return bool(_PRESELECTED_RE.search(re.sub(r"\s+", " ", body or "")))


def body_period(body):
    """상세 본문의 '신청기간 : 2026. 3. 9. ~ 2026. 3. 31.' → ('2026-03-09', '2026-03-31').

    시작일이 없으면 첫 값이 ''. 마감일이 없거나(예산 소진 시까지 등) 못 읽으면 ('', '').
    """
    text = re.sub(r"\s+", " ", body or "")
    best = ("", "")
    for m in _PERIOD_LABEL_RE.finditer(text):
        seg = text[m.end():m.end() + 90]
        cut = _PERIOD_END_RE.search(seg)
        seg = _KO_DATE_RE.sub(r"\1.\2.\3.", seg[:cut.start()] if cut else seg)
        parts = re.split(r"[~∼～]", seg, maxsplit=1)
        if len(parts) != 2:
            continue
        dates, year = [], None
        for i, part in enumerate(parts):
            d = _LOOSE_DATE_RE.search(part)
            # '~ 예산소진 시까지 (1차 마감: ...)' 처럼 날짜보다 소진 문구가 먼저면 마감일 없음
            if not d or (i == 1 and re.search("소진|상시", part[:d.start()])):
                dates.append("")
                continue
            year = int(d.group(1)) if d.group(1) else year
            if year is None or not (1 <= int(d.group(2)) <= 12 and 1 <= int(d.group(3)) <= 31):
                dates.append("")
                continue
            year += 2000 if year < 100 else 0
            dates.append(f"{year}-{int(d.group(2)):02d}-{int(d.group(3)):02d}")
        if dates[1] and dates[1] > best[1]:   # 추가 모집 등 여러 번이면 가장 늦은 마감
            best = (dates[0], dates[1])
    return best


# ── 접수 상태(status) ─────────────────────────────────────────────────
_STATUS_ALIASES = (
    ("예정", ("예정", "대기", "준비")),
    ("마감", ("마감", "종료", "완료")),
    ("접수중", ("접수중", "진행", "접수 중", "모집중", "공고중")),
)
_ISO_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def normalize_status(raw):
    """사이트별 상태 문구(접수예정/접수마감/진행중 등) → '예정'|'접수중'|'마감'|''."""
    raw = raw or ""
    for norm, kws in _STATUS_ALIASES:
        if any(kw in raw for kw in kws):
            return norm
    return ""


def compute_status(period="", deadline="", today=None, raw=""):
    """접수 상태 계산. 사이트 원문 상태가 있으면 우선, 없으면 기간으로 계산.

    period 'YYYY-MM-DD ~ YYYY-MM-DD' 의 시작일이 미래면 '예정', deadline 이
    지났으면 '마감', 그 사이면 '접수중'. 날짜가 전혀 없으면 '미정'.
    """
    import datetime
    today = today or datetime.date.today().isoformat()
    # 날짜 정보가 있으면 날짜 기준이 더 최신(사이트 배지는 캐시/지연 가능)
    dates = _ISO_RE.findall(period or "")
    start = "-".join(dates[0]) if len(dates) >= 2 else ""
    end = deadline or ("-".join(dates[-1]) if dates else "")
    if end and end < today:
        return "마감"
    if start and start > today:
        return "예정"
    if end:
        return "접수중"
    return normalize_status(raw) or "미정"


# ── 제목 유사도 기반 중복 판정 ──────────────────────────────────────────
_TITLE_NOISE_RE = re.compile(r"[\s\[\]()（）<>〈〉『』「」【】\"'“”‘’·ㆍ,.:;!?~\-_/]+")
_TITLE_STOPWORDS = ("공고", "모집", "안내", "알림", "재공고", "변경", "연장", "수정")


def normalize_title(title):
    """중복 비교용 제목 정규화: 괄호·공백·구두점 제거, 공고/안내 등 상투어 제거."""
    t = title or ""
    t = re.sub(r"^\s*\[[^\]]{0,20}\]\s*", "", t)  # 앞머리 [공지]/[산업부] 등 말머리
    for w in _TITLE_STOPWORDS:
        t = t.replace(w, "")
    return _TITLE_NOISE_RE.sub("", t).lower()


def titles_similar(a, b, threshold=0.9):
    """정규화 제목 유사도(difflib) ≥ threshold 또는 한쪽이 다른 쪽을 포함(길이비 0.8↑)."""
    from difflib import SequenceMatcher
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    # 차수·연도 등 숫자가 다르면 다른 공고(제1차 vs 제2차, 2026 vs 2027)
    da, db = re.findall(r"\d+", na), re.findall(r"\d+", nb)
    if da and db and da != db:
        return False
    short, long_ = sorted((na, nb), key=len)
    if len(short) >= 12 and short in long_ and len(short) / len(long_) >= 0.8:
        return True
    sm = SequenceMatcher(None, na, nb)
    if sm.real_quick_ratio() < threshold or sm.quick_ratio() < threshold:
        return False
    return sm.ratio() >= threshold


def get(url, **kwargs):
    """공용 세션 GET. SSL 검증 실패 시 verify=False 로 1회 재시도."""
    kwargs.setdefault("timeout", 15)
    try:
        return SESSION.get(url, **kwargs)
    except requests.exceptions.SSLError:
        # truststore 로도 해결 안 되는 환경(루트 CA 미설치 등) 최후 폴백
        warnings.filterwarnings("ignore", message="Unverified HTTPS request")
        kwargs["verify"] = False
        return SESSION.get(url, **kwargs)


def post(url, **kwargs):
    """공용 세션 POST. JSON API 형식 공고 목록 수집용."""
    kwargs.setdefault("timeout", 15)
    try:
        return SESSION.post(url, **kwargs)
    except requests.exceptions.SSLError:
        warnings.filterwarnings("ignore", message="Unverified HTTPS request")
        kwargs["verify"] = False
        return SESSION.post(url, **kwargs)


_RSS_DATE_RE = re.compile(r'\d{4}[-./]\d{1,2}[-./]\d{1,2}')


def parse_rfc2822_date(date_str):
    """RSS pubDate(RFC 2822 등) → 'YYYY-MM-DD'. 실패 시 ''."""
    try:
        t = parsedate(date_str)
        if t:
            return f"{t[0]:04d}-{t[1]:02d}-{t[2]:02d}"
    except Exception:
        pass
    m = _RSS_DATE_RE.search(date_str or "")
    return m.group(0).replace(".", "-").replace("/", "-") if m else ""


def fetch_rss(url, limit=30, timeout=20):
    """RSS 2.0 피드를 [{title, link, pubDate}, ...] 로 파싱. 실패 시 예외 발생."""
    r = get(url, timeout=timeout)
    r.raise_for_status()
    content = r.content
    if b"<?xml" in content[:200]:
        content = re.sub(rb"encoding=['\"][^'\"]+['\"]", b'encoding="utf-8"', content, count=1)
    root = ET.fromstring(content)
    items = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if not title:
            continue
        items.append({"title": title, "link": link, "pubDate": parse_rfc2822_date(pub)})
        if len(items) >= limit:
            break
    return items


DOMAIN_RULES = [
    (["AX", "DX", "디지털전환", "AI전환", "보급확산", "선도모델",
      "상생형", "상생협력"], "AX/DX 솔루션 공급"),
    (["스마트공장", "스마트팩토리", "공장고도화", "현장자동화",
      "제조혁신", "설비", "로봇도입"], "스마트공장·제조현장 구축"),
    (["AI", "인공지능", "피지컬AI", "비전검사", "머신비전",
      "예지보전", "자율제조", "자율화", "디지털트윈"], "AI·피지컬AI R&D"),
    (["ERP", "그룹웨어", "RPA", "업무자동화", "기간계",
      "전자결재", "협업툴"], "기간계·업무시스템 전환"),
]


def classify_domain(name, sub=""):
    """사업명·세부사업명 기반 분야 분류. 중복 매칭 허용, 매칭 없으면 빈 리스트."""
    text = (name or "") + " " + (sub or "")
    return [domain for keywords, domain in DOMAIN_RULES if any(kw in text for kw in keywords)]


def auto_tags(name, base_tags=None):
    """사업명 키워드 기반으로 태그를 생성. base_tags(사이트 기본태그)와 병합."""
    seen = set()
    tags = []
    for t in (base_tags or []):
        if t["text"] not in seen:
            tags.append(t)
            seen.add(t["text"])
    text = name or ""
    for keywords, tag_text, tag_type in KEYWORD_RULES:
        if any(kw in text for kw in keywords) and tag_text not in seen:
            tags.append({"text": tag_text, "type": tag_type})
            seen.add(tag_text)
    return tags


# ── IT회사 동향 탭: 추적 기업 매칭 ───────────────────────────────────────
# 대기업 그룹 캡티브마켓을 보유한 SI/IT서비스 계열사 11개.
# 기사 제목/본문에 등장하면 최우선으로 'IT회사 동향(국내)'으로 분류한다.
DOMESTIC_IT_COMPANIES = [
    "삼성SDS", "LG CNS", "현대오토에버", "SK C&C", "포스코DX",
    "한화시스템", "롯데정보통신", "CJ올리브네트웍스",
    "두산디지털이노베이션", "KT DS", "코오롱베니트",
]

# 해외: 특정 기업으로 제한하지 않고 "글로벌 빅테크/반도체/AI 기업" 관련이면
# 포함한다. 주요 기업명을 폭넓게 등록해 제목 매칭에 사용한다(대소문자 무관).
GLOBAL_TECH_KEYWORDS = [
    "엔비디아", "NVIDIA", "구글", "Google", "알파벳", "Alphabet",
    "마이크로소프트", "Microsoft", "MS", "애플", "Apple", "아마존", "Amazon",
    "메타", "Meta", "테슬라", "Tesla", "오픈AI", "OpenAI", "알리바바", "Alibaba",
    "텐센트", "Tencent", "바이두", "Baidu", "화웨이", "Huawei", "샤오미", "Xiaomi",
    "마이크론", "Micron", "인텔", "Intel", "퀄컴", "Qualcomm", "ASML",
    "브로드컴", "Broadcom", "AMD", "IBM", "오라클", "Oracle",
    "세일즈포스", "Salesforce", "소프트뱅크", "SoftBank", "바이트댄스", "ByteDance",
]


def match_domestic_company(text):
    """국내 추적 IT기업 12개 중 제목/본문에 등장하는 첫 회사명. 없으면 None."""
    t = text or ""
    return next((c for c in DOMESTIC_IT_COMPANIES if c in t), None)


def match_global_tech(text):
    """글로벌 빅테크/반도체/AI 기업 키워드 매칭 여부(제목/본문). 매칭된 키워드 또는 None."""
    t = text or ""
    return next((k for k in GLOBAL_TECH_KEYWORDS if k.lower() in t.lower()), None)
