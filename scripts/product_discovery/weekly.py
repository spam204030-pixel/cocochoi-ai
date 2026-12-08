"""상품 발굴 — 주간 보고서 (1장 Markdown + CSV)

사용법 (cocochoi-ai 폴더에서, collect → history → score first → score final 실행 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/weekly.py
    ... weekly.py --date 2026-12-08

읽는 파일 (모두 읽기만 함):
  reports/product_discovery/날짜_1차.csv, 날짜_최종.csv — 같은 날 여러 판이면 가장 최근 판 (최종이 없으면 1차만으로 작성)
  data/product_discovery/history.csv, keywords.csv, manual_input.csv
  data/product_discovery/price_check.csv  대표가 네이버 쇼핑에서 본 경쟁 가격·리뷰 (없으면 빈 양식만 만들어 줌)
  data/product_discovery/test_status.csv  대표가 적는 사입 승인·판매 테스트 상태 (없으면 빈 양식만 만들어 줌)

쓰는 파일:
  reports/product_discovery/weekly/날짜_주간.md / .csv
  같은 날짜 보고서가 이미 있으면 덮어쓰지 않고 _v2, _v3 … 로 새로 만든다.

원칙:
  - 값마다 출처 구분: 실측(네이버 API) / 대표 입력 / 미확인 / 참고(계산값)
  - 지난 조사가 없으면 '비교 불가'
  - 비용이 미확인이면 사입 검토 후보를 표시하지 않는다
  - '사입 검토 후보'(시스템 제안)와 '사입 승인'(대표가 test_status.csv 에 적은 것)을 구분
  - 점수는 판매 성공 예측이 아니다
  - 기준을 못 넘으면 TOP 5를 억지로 채우지 않는다
  - 자동 사입·자동 상품 등록 없음
"""
import argparse
import csv
import sys
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from score import latest_report_csv  # noqa: E402  (같은 날짜의 가장 최근 판 보고서를 읽음)

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG = ROOT / "config" / "product_scoring.yaml"
DATA = ROOT / "data" / "product_discovery"
REPORTS = ROOT / "reports" / "product_discovery"
NO_COMPARE = "비교 불가"
UNKNOWN = "미확인"

PRICE_COLS = ["조사일", "keyword_id", "키워드", "경쟁최저가(원)", "경쟁평균가(원)", "상위상품리뷰수", "메모"]
TEST_COLS = ["product_id", "키워드", "상태(승인/테스트중/종료)", "승인일", "시작일", "메모"]
CSV_COLS = ["섹션", "순위", "keyword_id", "product_id", "키워드", "지표", "값", "데이터구분", "근거"]
COMP_ORDER = {"낮음": 0, "중간": 1, "높음": 2}


def load_config() -> dict:
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def ensure_template(path: Path, cols: list[str]) -> bool:
    """대표 입력용 빈 양식. 파일이 이미 있으면 절대 건드리지 않는다."""
    if path.exists():
        return False
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        csv.DictWriter(f, fieldnames=cols).writeheader()
    return True


def num(v):
    try:
        return float(str(v).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return None


def out_paths(day: str) -> tuple[Path, Path]:
    d = REPORTS / "weekly"
    d.mkdir(parents=True, exist_ok=True)
    base, n = f"{day}_주간", 1
    while (d / f"{base}{'' if n == 1 else f'_v{n}'}.md").exists() or (d / f"{base}{'' if n == 1 else f'_v{n}'}.csv").exists():
        n += 1
    suffix = "" if n == 1 else f"_v{n}"
    return d / f"{base}{suffix}.md", d / f"{base}{suffix}.csv"


def content_ideas(kw: str, cfg: dict, manual: dict | None) -> str:
    """키워드 속성으로 만드는 콘텐츠 아이디어 초안 (규칙 기반, 대표가 다듬어 쓰는 용도)."""
    aw = cfg["purchase_intent"]["attribute_words"]
    hit = {g: [w for w in ws if w in kw] for g, ws in aw.items()}
    ideas = []
    if hit["material"]:
        ideas.append(f"{hit['material'][0]} 소재 고르는 기준·관리법 쇼츠")
    if hit["function"]:
        ideas.append(f"{hit['function'][0]} 기능 실사용 테스트 클립")
    if hit["gift"]:
        ideas.append("가격대별 선물 추천 리스트 블로그")
    if hit["use"]:
        ideas.append(f"{hit['use'][0]} 상황 코디 3가지")
    if not ideas:
        ideas.append(f"{kw} 코디 3가지 쇼츠")
    if manual and (manual.get("선물시즌연결(Y/N)") or "").strip().upper() in {"Y", "O", "예"} and not hit["gift"]:
        ideas.append("연말 선물 포인트 카드뉴스")
    return " · ".join(ideas[:2])


def build(day: str) -> dict:
    cfg = load_config()
    wr = cfg["weekly_report"]
    fp, lp = latest_report_csv(day, "1차", REPORTS), latest_report_csv(day, "최종", REPORTS)
    first = read_csv(fp) if fp else []
    if not first:
        sys.exit(f"[오류] reports/product_discovery/{day}_1차.csv 가 없습니다. 먼저 score.py first 를 실행하세요.")
    final_rows = read_csv(lp) if lp else []
    final = {r["keyword_id"] or r["키워드"]: r for r in final_rows}
    history = read_csv(DATA / "history.csv")
    kw_first = {k["keyword_id"]: k["최초조사일"] for k in read_csv(DATA / "keywords.csv")}
    manual = {(m.get("keyword_id") or m.get("키워드")): m for m in read_csv(DATA / "manual_input.csv")}
    made_price = ensure_template(DATA / "price_check.csv", PRICE_COLS)
    made_test = ensure_template(DATA / "test_status.csv", TEST_COLS)
    prices = read_csv(DATA / "price_check.csv")
    tests = read_csv(DATA / "test_status.csv")
    unknown_costs = [k for k, v in cfg["costs"].items() if v is None]
    prev_days = sorted({h["조사일"] for h in history if h["조사일"] < day})
    first_week = not prev_days

    for r in first:
        r["_key"] = r["keyword_id"] or r["키워드"]
    scored = [r for r in first if r["상태"] == "평가 완료"]
    held = [r for r in first if r["상태"] == "평가 보류"]   # 정보형(블로그 주제)은 보류가 아님
    for r in scored:
        r["_auto"] = int(r["자동점수(/45)"])
    hist_today = {h["keyword_id"]: h for h in history if h["조사일"] == day}

    rows_csv, S = [], {}

    def add(section, rank, r, metric, value, kind, why=""):
        rows_csv.append({"섹션": section, "순위": rank, "keyword_id": r.get("keyword_id", ""),
                         "product_id": r.get("product_id", ""), "키워드": r.get("키워드", ""),
                         "지표": metric, "값": value, "데이터구분": kind, "근거": why})

    # 1. 유망 TOP 5 — 최종 확정 점수가 있으면 그 순서, 없으면 자동 점수. 기준 미달은 넣지 않음
    def sort_key(r):
        f = final.get(r["_key"], {})
        fs = num(f.get("최종점수(/100)"))
        return (fs is None, -(fs or 0), -r["_auto"], int(r["1차순위"]))
    promising = [r for r in sorted(scored, key=sort_key) if r["_auto"] >= wr["promising_min_auto"]][:wr["promising_top_n"]]
    S["promising"] = promising
    for i, r in enumerate(promising, 1):
        f = final.get(r["_key"], {})
        fs = f.get("최종점수(/100)", "최종 평가 전")
        add("1.유망TOP5", i, r, "자동점수/최종점수", f"{r['_auto']}/45 · {fs}", "참고(계산값)", r["근거"])

    # 2. 사입 검토 후보 TOP 1~2 (비용 미확인이면 비움) + 3. 대표 승인·테스트 상품은 test_status.csv 에서만
    buys = []
    if not unknown_costs:
        buys = sorted([f for f in final_rows if f["사입판정"].startswith("사입 검토 후보")],
                      key=lambda f: -(num(f["최종점수(/100)"]) or 0))[:wr["buy_review_top_n"]]
    S["buys"] = buys
    for i, f in enumerate(buys, 1):
        add("2.사입검토후보", i, f, "최종점수", f["최종점수(/100)"], "참고(계산값)", f"{f['사입판정']} · {f['초도수량제안']}")
    status_col = "상태(승인/테스트중/종료)"
    approved = [t for t in tests if (t.get(status_col) or "").strip() in ("승인", "테스트중")]
    S["approved"] = approved
    for t in approved:
        add("2-1.대표승인상품", "", t, "상태", t[status_col], "대표 입력", t.get("메모", ""))

    # 3. 제휴 콘텐츠 우선 후보 — 사입과 별개
    def di(r):
        return int(r["검색수요(/20)"]) + int(r["구매의도(/10)"])
    need = cfg["route_rules"]["affiliate_candidate"]["demand_plus_intent_min"]
    aff = []
    for r in scored:
        f = final.get(r["_key"])
        label = f["제휴판정"] if f else ("제휴 콘텐츠 후보" if di(r) >= need else "제휴 약함")
        if label.startswith("제휴") and "약함" not in label:
            aff.append((r, label))
    aff.sort(key=lambda x: (not x[1].startswith("제휴 우선"), -di(x[0]), -x[0]["_auto"]))
    aff = aff[:wr["affiliate_top_n"]]
    S["aff"] = aff
    for i, (r, label) in enumerate(aff, 1):
        add("3.제휴우선후보", i, r, "수요+의도", f"{di(r)}점", "참고(계산값)", label)

    # 4. 지난주 대비 증감률 — 입력 키워드 + 유망 상품
    tracked = {r["_key"]: r for r in scored + held if r.get("구분") == "입력"}
    tracked.update({r["_key"]: r for r in promising})
    S["trend"] = []
    for r in tracked.values():
        h = hist_today.get(r["keyword_id"], {})
        ch = h.get("증감률(%)", NO_COMPARE) or NO_COMPARE
        S["trend"].append((r, ch, h.get("이전조사일", NO_COMPARE)))
        add("4.검색량증감", "", r, "증감률(%)", ch, "실측(네이버 API)" if num(ch) is not None else NO_COMPARE,
            f"이전 조사 {h.get('이전조사일', NO_COMPARE)} → 이번 {r['총검색량']}")

    # 5. 신규 발견 (이번 조사에서 처음 나온 키워드). 첫 조사 주는 전부 신규라 비교 불가로 안내
    new = [] if first_week else [r for r in scored if kw_first.get(r["keyword_id"]) == day]
    new.sort(key=lambda r: -r["_auto"])
    S["new"] = new[:wr["section_max_rows"]]
    for r in S["new"]:
        add("5.신규발견", "", r, "자동점수", r["_auto"], "참고(계산값)", "이번 조사에서 처음 발견")

    # 6. 검색 수요 상승
    rise = [(r, num(hist_today.get(r["keyword_id"], {}).get("증감률(%)"))) for r in scored]
    rise = sorted([x for x in rise if x[1] is not None and x[1] >= wr["rise_threshold_pct"]], key=lambda x: -x[1])
    S["rise"] = rise[:wr["section_max_rows"]]
    for r, v in S["rise"]:
        add("6.검색수요상승", "", r, "증감률(%)", v, "실측(네이버 API)", f"기준 +{wr['rise_threshold_pct']}% 이상")

    # 7. 경쟁도 개선 — 바로 앞 정상 조사보다 경쟁정도가 낮아진 키워드
    better = []
    for r in scored:
        prev = [h for h in history if h["keyword_id"] == r["keyword_id"] and h["조사일"] < day and h["상태"] == "정상"]
        if prev:
            p = max(prev, key=lambda h: h["조사일"])
            if p["경쟁정도"] in COMP_ORDER and r["경쟁정도"] in COMP_ORDER and COMP_ORDER[r["경쟁정도"]] < COMP_ORDER[p["경쟁정도"]]:
                better.append((r, p["경쟁정도"], p["조사일"]))
    S["comp"] = better[:wr["section_max_rows"]]
    for r, was, d in S["comp"]:
        add("7.경쟁도개선", "", r, "경쟁정도", f"{was} → {r['경쟁정도']}", "실측(네이버 API)", f"이전 조사 {d}")

    # 8. 가격 경쟁력 개선 — price_check.csv 의 경쟁 평균가와 우리 판매가로 '가격 여유율' 비교
    by_kw = {}
    for p in prices:
        by_kw.setdefault(p.get("keyword_id") or p.get("키워드"), []).append(p)
    price_better, price_unknown = [], 0
    for r in promising:
        sale = num((manual.get(r["_key"]) or {}).get("판매가(원)"))
        checks = sorted([p for p in by_kw.get(r["_key"], []) if num(p.get("경쟁평균가(원)"))], key=lambda p: p["조사일"])
        if sale is None or len(checks) < 2:
            price_unknown += 1
            continue
        a, b = num(checks[-2]["경쟁평균가(원)"]), num(checks[-1]["경쟁평균가(원)"])
        ra, rb = (a - sale) / a, (b - sale) / b
        if rb > ra:
            price_better.append((r, ra, rb, checks[-1]["조사일"]))
    S["price"], S["price_unknown"] = price_better, price_unknown
    for r, ra, rb, d in price_better:
        add("8.가격경쟁력개선", "", r, "가격여유율", f"{ra:.1%} → {rb:.1%}", "대표 입력", f"경쟁 평균가 대비 우리 판매가, {d} 확인")

    # 9. 판매 테스트 진행 중
    S["testing"] = [t for t in tests if (t.get(status_col) or "").strip() == "테스트중"]
    for t in S["testing"]:
        add("9.판매테스트중", "", t, "시작일", t.get("시작일", ""), "대표 입력", t.get("메모", ""))

    # 10. 소싱 위험 — 유망 상품 기준
    src_col = "소싱(입고리오더가능/입고만가능/불확실)"
    S["sourcing"] = []
    for r in promising:
        v = ((manual.get(r["_key"]) or {}).get(src_col) or "").replace(" ", "")
        risk = {"입고리오더가능": "안정", "입고만가능": "주의(리오더 불가)", "불확실": "위험(공급 불확실)"}.get(v, UNKNOWN)
        S["sourcing"].append((r, risk))
        add("10.소싱위험", "", r, "공급 안정성", risk, "대표 입력" if risk != UNKNOWN else UNKNOWN, v or "소싱 미입력")

    # 11. 콘텐츠 아이디어 — 유망 + 제휴 후보
    seen, S["ideas"] = set(), []
    for r in promising + [x[0] for x in aff]:
        if r["_key"] in seen:
            continue
        seen.add(r["_key"])
        idea = content_ideas(r["키워드"], cfg, manual.get(r["_key"]))
        S["ideas"].append((r, idea))
        add("11.콘텐츠아이디어", "", r, "아이디어(초안)", idea, "참고(규칙 기반 초안)", "")
    S["ideas"] = S["ideas"][:wr["section_max_rows"]]

    # 12. 이번 주 핵심 업무 3가지 — 막혀 있는 것부터
    todo = []
    missing_manual = [r for r in promising if not (manual.get(r["_key"]) or {}).get("공급가(원)")]
    if unknown_costs:
        todo.append("비용 4개 확정 (수수료율·배송비·포장비·반품률) → 마진·사입 판단의 전제")
    if missing_manual:
        todo.append(f"manual_input.csv 입력: {', '.join(r['키워드'] for r in missing_manual[:3])} 등 {len(missing_manual)}개 (판매가·공급가·소싱·콘텐츠 체크)")
    if buys:
        todo.append(f"사입 검토 후보 {len(buys)}개 승인 여부 결정 → 승인하면 test_status.csv 에 '승인' 기록")
    if price_unknown:
        todo.append(f"유망 상품 {price_unknown}개 네이버 쇼핑 경쟁 가격·리뷰 확인 → price_check.csv 기록 (2주 이상 쌓이면 가격 경쟁력 비교)")
    if aff:
        todo.append(f"제휴 콘텐츠 1개 제작: {aff[0][0]['키워드']} — {content_ideas(aff[0][0]['키워드'], cfg, None)}")
    if S["testing"]:
        todo.append(f"판매 테스트 {len(S['testing'])}개 판매 수량 기록")
    S["todo"] = todo[:3]
    for i, t in enumerate(S["todo"], 1):
        add("12.이번주핵심업무", i, {}, "업무", t, "참고(규칙 기반)", "")

    md_path, csv_path = out_paths(day)
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS)
        w.writeheader()
        w.writerows(rows_csv)
    md_path.write_text(render(day, cfg, S, first_week, prev_days, unknown_costs, final_rows, held, scored),
                       encoding="utf-8")
    return {"md": md_path, "csv": csv_path, "S": S, "made_price": made_price, "made_test": made_test}


def render(day, cfg, S, first_week, prev_days, unknown_costs, final_rows, held, scored) -> str:
    wr = cfg["weekly_report"]
    L = [f"# 코코초이 상품 발굴 주간 보고서 — {day}", "",
         f"> 실측 = 네이버 검색광고 API 조회값 · 대표 입력 = manual_input / price_check / test_status · 미확인 = 값 없음 · 참고 = 점수·규칙 기반 계산",
         f"> 점수는 판매 성공 예측이 아닙니다. **자동 사입·자동 상품 등록 없음. 구매·비용 집행은 대표 승인 후.**", "",
         f"- 조사: 평가 {len(scored)}개 · 평가 보류(미확인) {len(held)}개 · 비교 기준 "
         + (f"{prev_days[-1]}" if prev_days else "없음(첫 조사 — 증감 비교 불가)"),
         f"- 최종 평가: " + ("실행됨" if final_rows else "아직 실행 안 함 (1차 점수 기준)")
         + (f" · 비용 미확인 {len(unknown_costs)}개 → 사입 검토 후보 표시 안 함" if unknown_costs else ""), ""]

    L += [f"## 1. 유망 상품 TOP {wr['promising_top_n']}", ""]
    if S["promising"]:
        L += ["| # | 키워드 | 상품 | 자동 | 최종 | 월 검색량(실측) | 증감 |", "| --- | --- | --- | --- | --- | --- | --- |"]
        trend = {r["_key"]: (ch if num(ch) is None else f"{num(ch):+.1f}%") for r, ch, _ in S["trend"]}
        for i, r in enumerate(S["promising"], 1):
            L.append(f"| {i} | {r['키워드']} | {r['product_id'] or '-'} | {r['_auto']} | "
                     f"{next((f['최종점수(/100)'] for f in final_rows if (f['keyword_id'] or f['키워드']) == r['_key']), '최종 전')} | "
                     f"{int(num(r['총검색량'])):,} | {trend.get(r['_key'], NO_COMPARE)} |")
    if len(S["promising"]) < wr["promising_top_n"]:
        L.append(f"- 기준(자동 {wr['promising_min_auto']}점 이상)을 넘은 상품이 {len(S['promising'])}개뿐이라 억지로 채우지 않음")

    L += ["", "## 2. 사입 검토 후보 (시스템 제안 — 승인 아님)", ""]
    if unknown_costs:
        L.append("- 없음: 비용 미확인이라 마진을 계산할 수 없어 사입 가능 여부를 판단하지 않음")
    elif not S["buys"]:
        L.append("- 없음: 조건(최종 70점 이상 + 마진·소싱 20점 이상)을 만족하는 상품 없음")
    for f in S["buys"]:
        L.append(f"- **{f['키워드']}** 최종 {f['최종점수(/100)']}점 · 실질 마진율 {f['실질마진율']} · {f['초도수량제안']}")
    L.append("- **대표 승인 상품:** " + (", ".join(f"{t['키워드']}({t['상태(승인/테스트중/종료)']})" for t in S["approved"])
                                    or "없음 (test_status.csv 에 기록된 승인 없음)"))

    L += ["", "## 3. 제휴 콘텐츠 우선 후보 (사입과 별개)", ""]
    L += [f"- {r['키워드']} — {label} (수요+의도 {int(r['검색수요(/20)']) + int(r['구매의도(/10)'])}점)" for r, label in S["aff"]] \
        or ["- 없음"]

    L += ["", "## 4~9. 지난주 대비 변화", ""]
    trend_txt = ", ".join(f"{r['키워드']} {ch if num(ch) is None else f'{num(ch):+.1f}%'}" for r, ch, _ in S["trend"][:wr["section_max_rows"]])
    L.append(f"- **4. 검색량 증감:** {trend_txt or '없음'}" + (" (첫 조사라 모두 비교 불가)" if first_week else ""))
    L.append("- **5. 신규 발견:** " + ("첫 조사 주 — 전체가 신규라 구분하지 않음" if first_week
                                    else (", ".join(r["키워드"] for r in S["new"]) or "없음")))
    L.append("- **6. 검색 수요 상승:** " + (", ".join(f"{r['키워드']} {v:+.1f}%" for r, v in S["rise"]) or
                                        ("비교 불가" if first_week else f"없음 (+{wr['rise_threshold_pct']}% 기준)")))
    L.append("- **7. 경쟁도 개선:** " + (", ".join(f"{r['키워드']} {was}→{r['경쟁정도']}" for r, was, _ in S["comp"]) or
                                      ("비교 불가" if first_week else "없음")))
    L.append("- **8. 가격 경쟁력 개선:** " + (", ".join(f"{r['키워드']} 여유율 {a:.0%}→{b:.0%}" for r, a, b, _ in S["price"]) or
                                          f"미확인 (price_check.csv 경쟁 가격 기록 2회 이상 필요, 부족 {S['price_unknown']}개)"))
    L.append("- **9. 판매 테스트 중:** " + (", ".join(f"{t['키워드']}(시작 {t.get('시작일') or '미기록'})" for t in S["testing"]) or "없음"))

    L += ["", "## 10. 소싱 위험·공급 안정성 (유망 상품)", ""]
    L += [f"- {r['키워드']}: {risk}" for r, risk in S["sourcing"]] or ["- 대상 없음"]

    L += ["", "## 11. 콘텐츠 아이디어 (초안)", ""]
    L += [f"- {r['키워드']}: {idea}" for r, idea in S["ideas"]] or ["- 대상 없음"]

    L += ["", "## 12. 이번 주 대표 핵심 업무", ""]
    L += [f"{i}. {t}" for i, t in enumerate(S["todo"], 1)] or ["1. 특별히 막힌 일 없음"]
    L.append("")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="상품 발굴 주간 보고서")
    ap.add_argument("--date", default=date.today().isoformat(), help="조사 날짜 YYYY-MM-DD (기본: 오늘)")
    args = ap.parse_args()
    s = build(args.date)
    print(f"[주간 보고서 — {args.date}]")
    print(f"  보고서: {s['md'].relative_to(ROOT)}")
    print(f"  데이터: {s['csv'].relative_to(ROOT)}")
    if s["made_price"] or s["made_test"]:
        print("  빈 입력 양식 생성: " + ", ".join(n for n, m in [("price_check.csv", s["made_price"]),
                                                          ("test_status.csv", s["made_test"])] if m))
    print("  ※ 자동 사입 없음. 구매·비용 집행은 대표 승인 후 진행합니다.")


if __name__ == "__main__":
    main()
