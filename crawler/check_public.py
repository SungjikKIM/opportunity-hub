# -*- coding: utf-8 -*-
"""공개 repo 차단 검사: 내부 정보가 공개 데이터에 섞이면 실패(exit 1)한다.

자동 갱신 workflow 가 커밋 직전에 실행한다. 실패하면 그날 결과는 커밋되지 않는다.
검사 대상: data/notices.json, index.html, data/curated.json(있으면 안 됨)
"""
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BLOCKED_WORDS = ("VNTG", "curated")   # 공개 데이터·화면에 나오면 안 되는 말
BLOCKED_FIELDS = ("fit",)              # 내부 적합도 판정 필드

problems = []

if os.path.exists(os.path.join(ROOT, "data", "curated.json")):
    problems.append("data/curated.json 이 있습니다 (내부 검토 목록은 공개 repo 에 두지 않음)")

with open(os.path.join(ROOT, "data", "notices.json"), encoding="utf-8") as f:
    items = json.load(f)
for it in items:
    bad = [k for k in BLOCKED_FIELDS if k in it]
    if bad:
        problems.append(f"notices.json id={it.get('id')} 에 내부 필드 {bad}")

for rel in ("data/notices.json", "index.html"):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        text = f.read()
    for w in BLOCKED_WORDS:
        n = text.count(w)
        if n:
            problems.append(f"{rel} 에 '{w}' {n}건")

if problems:
    print("❌ 공개 차단 검사 실패 — 커밋하지 않습니다.")
    for p in problems[:30]:
        print("  -", p)
    sys.exit(1)
print(f"✅ 공개 차단 검사 통과 (공고 {len(items)}건)")
