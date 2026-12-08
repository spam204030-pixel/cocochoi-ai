"""네이버 블로그 콘텐츠 발굴 — 정보형·복합형 키워드를 콘텐츠 후보로 정리

사용법 (cocochoi-ai 폴더에서, collect → history → score first 실행 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/content.py
    ... content.py --date 2026-12-08

두 시스템의 관계:
  정보형 키워드 → 블로그 콘텐츠 → 관련 상품 연결 → 쇼핑 링크 → 구매 전환      (이 파일)
  구매형 키워드 → 상품 발굴 → 경쟁 분석 → 소싱 → 수익성 평가 → 판매          (score.py)
  키워드 ID(K-)·상품 ID(P-)는 같은 목록(keywords.csv·products.csv)을 쓰고, 점수·순위는 따로 매긴다.
  → 콘텐츠 후보는 상품 발굴 TOP 10 순위에 영향을 주지 않는다 (상품 쪽 파일은 읽기만 함)

콘텐츠 우선순위: 기존 블로그 기준 docs/blog/03_keyword_scoring.md 트랙 A(35점)를 따른다.
  자동 5항목(검색 수요·광고 수익 잠재력(추정)·구매 의도·제휴 상품·확장성) = 잠정 점수 /25
  경쟁도(검색 결과 화면)·제작 효율은 '미확인' — 대표가 확인한 뒤 35점으로 확정
  모바일 월 500 미만은 트랙 B(롱테일, 별도 평가)로 표시만 한다

쓰는 파일:
  data/product_discovery/content_candidates.csv     콘텐츠 후보 이력 (뒤에 붙이기만, 같은 날짜·키워드는 한 번)
  reports/product_discovery/content/날짜_콘텐츠.md / .csv   (같은 날 다시 만들면 _v2 …, 덮어쓰지 않음)
"""
import argparse
import csv
import re
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score as s  # noqa: E402

ROOT = HERE.parent.parent
UNKNOWN = "미확인"

COLS = ["조사일", "keyword_id", "원본검색어", "월간총검색량", "PC검색량", "모바일검색량", "검색의도", "의도근거",
        "콘텐츠유형", "주제유형", "추천블로그주제", "제목아이디어", "연결상품ID", "연결상품키워드", "연결근거",
        "콘텐츠점수(자동/25)", "점수근거", "미확인항목", "콘텐츠우선순위", "트랙", "조사상태"]

# 정보 단어 → 주제 유형
TOPIC_OF = [
    (("매는법", "묶는법", "착용법", "코디", "스타일링"), "연출·코디"),
    (("세탁", "세척법", "관리", "보관", "손질", "수선"), "소재 관리"),
    (("사이즈",), "사이즈"),
    (("고르는법", "고르기"), "고르는 기준"),
    (("차이", "비교", "추천", "vs", "VS"), "비교·추천"),
    (("방법", "하는법", "뜻"), "방법"),
]
# 주제 유형별 블로그 주제·제목 초안 (연령·경력 앵글 없이, 검색 의도 중심)
TEMPLATES = {
    "연출·코디": ("{n} 연출법: 아우터와 체형에 맞게 매는 방법",
               ["{n} 매는 법, 코트·패딩별로 어울리는 방법 정리", "{n} 하나로 달라지는 겨울 코디 3가지"]),
    "소재 관리": ("{n} 오래 쓰는 세탁·관리 방법",
               ["{n} 세탁, 집에서 망치지 않는 순서", "{n} 보풀·변형 줄이는 보관과 관리법"]),
    "사이즈": ("{n} 사이즈 고르는 법: 손·체형 기준으로 실패 줄이기",
            ["{n} 사이즈, 재는 법부터 고르는 기준까지", "{n} 살 때 사이즈 실패하지 않는 3가지"]),
    "고르는 기준": ("{n} 고르는 기준: 소재·두께·마감 체크 포인트",
               ["{n} 살 때 꼭 보는 3가지", "{n} 소재별 차이와 고르는 법"]),
    "비교·추천": ("{n} 비교: 소재·가격대별로 무엇이 다른지",
              ["{n} 비교, 가격대별로 정리했어요", "{n} 살 때 비교해야 할 포인트"]),
    "방법": ("{n} 방법 정리",
           ["{n} 방법, 처음이라면 이것부터", "{n} 쉽게 하는 방법 정리"]),
}


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def topic_type(kw: str, why: list[str]) -> str:
    for words, name in TOPIC_OF:
        if any(w in kw for w in words):
            return name
    return "방법"


def core_noun(kw: str, cfg: dict) -> str:
    """정보·문맥 단어를 떼어 낸 대상 단어 (머플러매는법 → 머플러, 장갑사이즈측정법 → 장갑)."""
    ik = cfg.get("info_keywords") or {}
    words = sorted(set(ik.get("words", []) + ik.get("ambiguous", []) + ik.get("purchase_context", [])
                       + ["측정법", "측정", "만드는법"]) - {"는법"}, key=len, reverse=True)
    n = kw
    for w in words:                              # 목록 단어 먼저 (매는법·고르는법·추천하는법 …)
        n = n.replace(w, "")
    n = re.sub(r"[가-힣]는법$", "", n)          # 목록에 없는 ~는법 (뜨는법 → 목도리)
    n = re.sub(r"법$", "", n)
    return n or kw


def link_product(kw: str, seed: str, products: list[dict], cfg: dict):
    """연결 상품 찾기. products = 상품 후보 키워드(구매형·복합형) 목록.
    1) 검색어 안에 들어 있는 상품 키워드(가장 긴 것)  2) 같은 소재가 들어간 상품 키워드(자동 점수 높은 것)
    3) 기준 키워드의 상품. 연결은 상품 ID(P-) 기준."""
    inside = [p for p in products if p["키워드"] != kw and p["키워드"] in kw and p["product_id"]]
    if inside:
        p = max(inside, key=lambda p: len(p["키워드"]))
        return p["product_id"], p["키워드"], "검색어 포함"
    pi = cfg["purchase_intent"]
    mats = [m for m in pi["attribute_words"]["material"] if m in s.strip_false(kw, m, pi.get("false_matches") or {})]
    same = [p for p in products if p["product_id"] and any(m in p["키워드"] for m in mats)]
    if same:
        p = max(same, key=lambda p: (s.num(p.get("자동점수(/45)")) or 0))
        return p["product_id"], p["키워드"], f"소재 일치({'·'.join(mats)})"
    seed_p = [p for p in products if p["키워드"] == seed and p["product_id"]]
    if seed_p:
        return seed_p[0]["product_id"], seed, "기준 키워드"
    return "", "", "연결 상품 없음"


def band(v, bands, key="min"):
    return next(b["score"] for b in bands if v >= b[key])


def build(day: str) -> dict:
    cfg = s.load_config()
    cs = cfg["content_scoring"]
    collected = read_csv(s.DATA / f"collected_{day}.csv")
    first_csv = s.latest_report_csv(day, "1차")
    if not collected or not first_csv:
        sys.exit(f"[오류] {day} 수집 결과 또는 1차 결과가 없습니다. 먼저 collect → history → score first 를 실행하세요.")
    first = read_csv(first_csv)
    ids = {k["키워드"]: k["keyword_id"] for k in s.read_csv(s.DATA / "keywords.csv")}
    owner = {}
    for p in s.read_csv(s.DATA / "products.csv"):
        for k in filter(None, p["연결키워드ID"].split(";")):
            owner[k] = p["product_id"]
    product_kws = [r for r in first if r.get("검색의도", s.INTENT_BUY) != s.INTENT_INFO]   # 상품 쪽(읽기만)

    cands = []
    for row in collected:
        kw = row["키워드"]                       # 원본 검색어 그대로 (API 가 준 표기)
        intent, why = s.classify_intent(kw.replace(" ", ""), cfg)
        if intent == s.INTENT_BUY:
            continue
        kid = ids.get(kw.replace(" ", ""), "")
        topic = topic_type(kw, why)
        noun = core_noun(kw.replace(" ", ""), cfg)
        pid, pkw, how = link_product(kw.replace(" ", ""), row.get("기준키워드", ""), product_kws, cfg)
        if not pid and kid in owner:            # 상품 후보 목록에 없어도 같은 상품 ID에 묶여 있으면 그 ID
            pid, how = owner[kid], "같은 상품 묶음"
        subject, titles = TEMPLATES[topic]
        cands.append({"row": row, "kw": kw, "kid": kid, "intent": intent, "why": why, "topic": topic,
                      "noun": noun, "pid": pid, "pkw": pkw, "how": how,
                      "subject": subject.format(n=noun), "titles": [t.format(n=noun) for t in titles]})

    # 확장성: 같은 대상 단어를 가진 다른 콘텐츠 후보 수
    for c in cands:
        c["siblings"] = sum(1 for o in cands if o is not c and o["noun"] == c["noun"])

    rows = []
    for c in cands:
        r = c["row"]
        total, pc, mo = s.num(r.get("총검색량")), s.num(r.get("PC검색량")), s.num(r.get("모바일검색량"))
        ok = r.get("상태") == "정상" and total is not None
        base = {"조사일": day, "keyword_id": c["kid"], "원본검색어": c["kw"],
                "월간총검색량": int(total) if total is not None else UNKNOWN,
                "PC검색량": int(pc) if pc is not None else UNKNOWN, "모바일검색량": int(mo) if mo is not None else UNKNOWN,
                "검색의도": c["intent"], "의도근거": "·".join(c["why"]), "주제유형": c["topic"],
                "추천블로그주제": c["subject"], "제목아이디어": " / ".join(c["titles"]),
                "연결상품ID": c["pid"] or "없음", "연결상품키워드": c["pkw"] or "-", "연결근거": c["how"],
                "조사상태": "정상" if ok else UNKNOWN}
        if not ok:
            base.update({"콘텐츠유형": "보류", "콘텐츠점수(자동/25)": UNKNOWN, "점수근거": "검색량 미확인",
                         "미확인항목": "검색량", "콘텐츠우선순위": "평가 보류", "트랙": UNKNOWN})
        elif mo is None or mo < cs["track_a_min_mobile"]:
            base.update({"콘텐츠유형": "구매 전환형(롱테일 기본)", "콘텐츠점수(자동/25)": "트랙 B",
                         "점수근거": f"모바일 월 {int(mo or 0):,} < {cs['track_a_min_mobile']} → 03 문서 트랙 B(20점)로 별도 평가",
                         "미확인항목": "트랙 B 4항목", "콘텐츠우선순위": "트랙 B", "트랙": "B"})
        else:
            demand = band(total, cs["search_demand_bands"])
            ad = cs["ad_potential_by_comp"].get(r.get("경쟁정도"), None)
            intent_s = cs["intent_by_topic"][c["topic"]]
            aff = cs["affiliate_linked"] if c["pid"] else cs["affiliate_none"]
            expand = band(c["siblings"], cs["expand_bands"])
            parts = {"검색 수요": demand, "광고 수익 잠재력(추정)": ad, "구매 의도": intent_s, "제휴 상품": aff, "확장성": expand}
            missing = ["경쟁도(검색 결과 화면)", "제작 효율"] + ([] if ad is not None else ["광고 수익 잠재력"])
            auto = sum(v for v in parts.values() if v is not None)
            # 03 문서 유형 분류
            traffic, convert = demand + (ad or 0), intent_s + aff
            if traffic >= 6 and convert >= 6:
                kind = "복합 수익형"
            elif traffic >= 7 and intent_s <= 2:
                kind = "트래픽형"
            elif convert >= 7 and demand <= 2:
                kind = "구매 전환형"
            else:
                kind = "보류(03 문서 유형 기준 미달)"
            base.update({"콘텐츠유형": kind, "콘텐츠점수(자동/25)": auto,
                         "점수근거": " · ".join(f"{k} {v if v is not None else UNKNOWN}" for k, v in parts.items())
                                    + f" (월 {int(total):,}회, 경쟁 {r.get('경쟁정도')}, 같은 대상 키워드 {c['siblings']}개)",
                         "미확인항목": " / ".join(missing),
                         "콘텐츠우선순위": next(b["label"] for b in cs["priority_bands"] if auto >= b["min"]) + " (잠정)",
                         "트랙": "A"})
        rows.append(base)

    order = {"상 (잠정)": 0, "중 (잠정)": 1, "하 (잠정)": 2, "트랙 B": 3, "평가 보류": 4}
    rows.sort(key=lambda x: (order.get(x["콘텐츠우선순위"], 5),
                             -(x["콘텐츠점수(자동/25)"] if isinstance(x["콘텐츠점수(자동/25)"], int) else 0),
                             -(x["월간총검색량"] if isinstance(x["월간총검색량"], int) else 0)))

    # 이력: 같은 날짜·같은 키워드(ID 없으면 원본 검색어)는 한 번만, 뒤에 붙이기만
    hist_path = s.DATA / "content_candidates.csv"
    done = {(h["조사일"], h["keyword_id"] or h["원본검색어"]) for h in read_csv(hist_path)}
    new = [x for x in rows if (day, x["keyword_id"] or x["원본검색어"]) not in done]
    if new:
        is_new = not hist_path.exists()
        with open(hist_path, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=COLS)
            if is_new:
                w.writeheader()
            w.writerows(new)

    target = s.REPORTS / "content"                     # 보고서는 덮어쓰지 않음 (_v2 …)
    target.mkdir(parents=True, exist_ok=True)
    md_path, csv_path = target / f"{day}_콘텐츠.md", target / f"{day}_콘텐츠.csv"
    n = 1
    while md_path.exists() or csv_path.exists():
        n += 1
        md_path, csv_path = target / f"{day}_콘텐츠_v{n}.md", target / f"{day}_콘텐츠_v{n}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    md_path.write_text(render(day, rows), encoding="utf-8")
    return {"rows": rows, "added": len(new), "skipped": len(rows) - len(new), "md": md_path, "csv": csv_path}


def render(day: str, rows: list[dict]) -> str:
    a = [r for r in rows if r["트랙"] == "A"]
    L = [f"# 블로그 콘텐츠 후보 — {day}", "",
         "- 정보형·복합형 키워드로 만든 콘텐츠 후보입니다. 상품 발굴 TOP 10 순위와는 따로 평가합니다.",
         "- 우선순위는 `docs/blog/03_keyword_scoring.md` 트랙 A 기준의 **잠정 점수(자동 25점)**입니다. "
         "경쟁도(검색 결과 화면)와 제작 효율을 확인하면 35점으로 확정합니다.",
         "- 검색량은 실측(네이버 검색광고 API), 광고 수익 잠재력은 추정, 주제·제목은 규칙 기반 초안입니다.", "",
         f"## 트랙 A 후보 {len(a)}개", "",
         "| 우선 | 검색어 | 월 검색량 | 의도 | 유형 | 잠정 | 연결 상품 | 블로그 주제(초안) |",
         "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in a[:15]:
        L.append(f"| {r['콘텐츠우선순위'].split()[0]} | {r['원본검색어']} | {r['월간총검색량']:,} | {r['검색의도']} | "
                 f"{r['콘텐츠유형']} | {r['콘텐츠점수(자동/25)']} | {r['연결상품ID']} {r['연결상품키워드']} | {r['추천블로그주제']} |")
    if len(a) > 15:
        L.append(f"- 나머지 {len(a) - 15}개는 CSV 에 있습니다.")
    L += ["", "## 제목 아이디어 (상위 5개)", ""]
    L += [f"- **{r['원본검색어']}**: {r['제목아이디어']}" for r in a[:5]] or ["- 없음"]
    b = [r for r in rows if r["트랙"] != "A"]
    if b:
        L += ["", f"## 트랙 B·보류 {len(b)}개", ""]
        L += [f"- {r['원본검색어']} ({r['콘텐츠우선순위']}): {r['점수근거']}" for r in b[:10]]
    L.append("")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="블로그 콘텐츠 후보 정리")
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    r = build(args.date)
    a = [x for x in r["rows"] if x["트랙"] == "A"]
    print(f"[콘텐츠 후보 — {args.date}] 전체 {len(r['rows'])}개 (트랙 A {len(a)}개) · 이력 {r['added']}줄 추가, 건너뜀 {r['skipped']}줄")
    for x in a[:5]:
        print(f"  {x['콘텐츠우선순위']:<8} {x['원본검색어']:<14} 월 {x['월간총검색량']:,}회 · {x['콘텐츠유형']} · 연결 {x['연결상품ID']} {x['연결상품키워드']}")
    print(f"  보고서: {r['md'].relative_to(ROOT)}")
    print(f"  데이터: {r['csv'].relative_to(ROOT)} · 누적: data/product_discovery/content_candidates.csv")


if __name__ == "__main__":
    main()
