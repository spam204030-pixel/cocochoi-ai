"""상품 발굴 — 점수 계산

사용법 (cocochoi-ai 폴더에서, collect.py → history.py 실행 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/score.py first
    ... score.py first --date 2026-12-08     # 특정 날짜 수집 결과로 계산

first (1차): 자동 45점(검색 수요 20 + 구매 의도 10 + 경쟁 강도 15)
  - 배점·구간은 config/product_scoring.yaml 그대로 사용
  - 값이 '미확인'인 항목은 0점으로 치지 않고 '평가 보류'로 따로 표시 (순위에서 제외)
  - 동점은 같은 순위(공동 n위). 10위가 동점이면 동점 후보를 모두 포함
  - 점수마다 근거를 함께 기록
  - 결과: reports/product_discovery/날짜_1차.md / .csv
  - 수동 입력 양식: data/product_discovery/manual_input.csv
      · 처음이면 새로 만들고, 이미 있으면 대표가 적은 줄은 한 글자도 건드리지 않고 새 후보 줄만 뒤에 추가
  - 1차 순위는 '후보 순위'일 뿐 최종 순위가 아니다. 최종(수동 55점 포함)은 final 단계에서 계산.
  - 검색량 증감률(history.csv)은 참고로만 표시하고 점수에는 넣지 않는다 (추세 점수는 2단계 데이터랩 연결 후)
"""
import argparse
import csv
import sys
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG = ROOT / "config" / "product_scoring.yaml"
DATA = ROOT / "data" / "product_discovery"
REPORTS = ROOT / "reports" / "product_discovery"
UNKNOWN = "미확인"
HOLD = "평가 보류"

MANUAL_COLS = ["keyword_id", "product_id", "키워드", "추가일",
               "판매가(원)", "공급가(원)", "판매가능주수", "소싱(입고리오더가능/입고만가능/불확실)",
               "코디3가지이상(Y/N)", "쇼츠한편설명(Y/N)", "선물시즌연결(Y/N)", "메모"]
FIRST_COLS = ["1차순위", "동점", "keyword_id", "product_id", "키워드", "구분", "기준키워드", "자동점수(/45)",
              "검색수요(/20)", "구매의도(/10)", "경쟁강도(/15)", "총검색량", "경쟁정도", "모바일클릭률(%)",
              "검색량증감률(%)_참고", "근거", "상태"]


def load_config() -> dict:
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def band_score(value: float, bands: list[dict], key: str = "min"):
    for b in bands:
        if value >= b[key]:
            return b
    return None


# ------------------------------------------------------------------ 자동 점수 3항목
# 각 함수는 (점수 또는 None, 근거 문장) 을 돌려준다. None = 미확인이라 평가 보류.

def score_demand(row: dict, cfg: dict):
    v = num(row.get("총검색량"))
    if v is None:
        return None, "검색 수요 미확인(검색량 없음)"
    b = band_score(v, cfg["search_demand_bands"])
    return b["score"], f"검색 수요 {b['score']}점 (월 {int(v):,}회, {b['min']:,}회 이상 구간)"


def score_intent(row: dict, cfg: dict):
    pi = cfg["purchase_intent"]
    kw = row["키워드"]
    hits = [w for words in pi["attribute_words"].values() for w in words if w in kw]
    attr = pi["attribute_word_score"] if hits else 0
    attr_why = f"속성어 {'·'.join(hits)} +{attr}" if hits else "속성어 없음 +0"
    ctr = num(row.get("모바일클릭률(%)"))
    if ctr is None:
        return None, f"구매 의도 미확인({attr_why}, 모바일 클릭률 없음)"
    b = band_score(ctr, pi["mobile_ctr_bands"])
    return attr + b["score"], f"구매 의도 {attr + b['score']}점 ({attr_why}, 모바일 클릭률 {ctr:.2f}% +{b['score']})"


def score_competition(row: dict, cfg: dict):
    comp = (row.get("경쟁정도") or "").strip()
    if comp not in cfg["competition_scores"]:
        return None, f"경쟁 강도 미확인(경쟁정도 '{comp or '없음'}')"
    s = cfg["competition_scores"][comp]
    return s, f"경쟁 강도 {s}점 (경쟁정도 {comp})"


def evaluate(row: dict, cfg: dict) -> dict:
    parts = [score_demand(row, cfg), score_intent(row, cfg), score_competition(row, cfg)]
    scores = [p[0] for p in parts]
    held = row.get("상태") != "정상" or any(s is None for s in scores)
    return {
        "검색수요(/20)": UNKNOWN if scores[0] is None else scores[0],
        "구매의도(/10)": UNKNOWN if scores[1] is None else scores[1],
        "경쟁강도(/15)": UNKNOWN if scores[2] is None else scores[2],
        "자동점수(/45)": HOLD if held else sum(scores),
        "근거": " / ".join(p[1] for p in parts),
        "상태": HOLD if held else "평가 완료",
    }


def rank(rows: list[dict]) -> None:
    """점수 높은 순. 동점은 같은 순위(1, 2, 2, 4 …). 같은 점수 안에서는 검색량 많은 순으로만 보여준다."""
    rows.sort(key=lambda r: (-r["자동점수(/45)"], -(num(r["총검색량"]) or 0), r["키워드"]))
    counts = {}
    for r in rows:
        counts[r["자동점수(/45)"]] = counts.get(r["자동점수(/45)"], 0) + 1
    prev, prev_rank = None, 0
    for i, r in enumerate(rows, 1):
        if r["자동점수(/45)"] != prev:
            prev, prev_rank = r["자동점수(/45)"], i
        r["1차순위"] = prev_rank
        r["동점"] = f"공동 {prev_rank}위 ({counts[prev]}개)" if counts[prev] > 1 else ""


def top_n(rows: list[dict], n: int) -> list[dict]:
    """상위 n개. n번째와 같은 순위(동점)는 모두 포함한다."""
    if len(rows) <= n:
        return rows
    cut = rows[n - 1]["1차순위"]
    return [r for r in rows if r["1차순위"] <= cut]


def first(day: str) -> dict:
    cfg = load_config()
    collected_path = DATA / f"collected_{day}.csv"
    collected = read_csv(collected_path)
    if not collected:
        sys.exit(f"[오류] {collected_path.relative_to(ROOT)} 가 없습니다. 먼저 collect.py 를 실행하세요.")

    ids = {k["키워드"]: k["keyword_id"] for k in read_csv(DATA / "keywords.csv")}
    hist = {h["keyword_id"]: h for h in read_csv(DATA / "history.csv") if h["조사일"] == day}
    owner = {}
    for p in read_csv(DATA / "products.csv"):
        for k in filter(None, p["연결키워드ID"].split(";")):
            owner[k] = p["product_id"]
    missing_ids = 0

    scored, held = [], []
    for row in collected:
        kw = row["키워드"].replace(" ", "")
        kid = ids.get(kw, "")
        missing_ids += not kid
        h = hist.get(kid)
        out = {"keyword_id": kid, "product_id": owner.get(kid, ""), "키워드": kw, "구분": row.get("구분", ""),
               "기준키워드": row.get("기준키워드", ""), "총검색량": row.get("총검색량", UNKNOWN),
               "경쟁정도": row.get("경쟁정도", UNKNOWN), "모바일클릭률(%)": row.get("모바일클릭률(%)", UNKNOWN),
               "검색량증감률(%)_참고": h["증감률(%)"] if h else "이력 없음"}
        out.update(evaluate(row, cfg))
        (held if out["상태"] == HOLD else scored).append(out)

    rank(scored)
    top = top_n(scored, cfg["first_round_top_n"])
    for r in held:
        r["1차순위"], r["동점"] = HOLD, ""

    REPORTS.mkdir(parents=True, exist_ok=True)
    csv_path = REPORTS / f"{day}_1차.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIRST_COLS)
        w.writeheader()
        w.writerows(scored + held)
    md_path = REPORTS / f"{day}_1차.md"
    md_path.write_text(render_md(day, cfg, top, scored, held), encoding="utf-8")

    added, kept = update_manual(top, day)
    return {"scored": len(scored), "held": len(held), "top": len(top), "csv": csv_path, "md": md_path,
            "manual_added": added, "manual_kept": kept, "missing_ids": missing_ids}


def update_manual(top: list[dict], day: str):
    """manual_input.csv: 기존 줄은 그대로 두고, 아직 없는 후보만 빈칸 양식으로 뒤에 추가."""
    path = DATA / "manual_input.csv"
    existing = read_csv(path)
    have = {(r.get("keyword_id") or r.get("키워드")) for r in existing}
    new_rows = []
    for r in top:
        key = r["keyword_id"] or r["키워드"]
        if key in have:
            continue
        have.add(key)
        new_rows.append({c: "" for c in MANUAL_COLS} | {"keyword_id": r["keyword_id"], "product_id": r["product_id"],
                                                         "키워드": r["키워드"], "추가일": day})
    if new_rows:
        is_new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=MANUAL_COLS)
            if is_new:
                w.writeheader()
            w.writerows(new_rows)
    return len(new_rows), len(existing)


def render_md(day: str, cfg: dict, top: list[dict], scored: list[dict], held: list[dict]) -> str:
    unknown_costs = [k for k, v in cfg["costs"].items() if v is None]
    L = [f"# 상품 발굴 1차 후보 — {day}", "",
         f"- 데이터: 실제 수집값 (`data/product_discovery/collected_{day}.csv`, 출처 네이버 검색광고 키워드도구, 조회일 {day})",
         f"- 자동 점수 45점 = 검색 수요 {cfg['weights']['search_demand']} + 구매 의도 {cfg['weights']['purchase_intent']}"
         f" + 경쟁 강도 {cfg['weights']['competition']} (기준: `config/product_scoring.yaml`)",
         "- **이 순위는 1차 후보 순위이며 최종 순위가 아닙니다.** 수동 55점(마진·판매 기간·소싱·콘텐츠)을 입력한 뒤 최종 단계에서 확정합니다.",
         f"- 수익성: 아직 계산하지 않음. 비용 설정 미확인 {len(unknown_costs)}개 ({', '.join(unknown_costs) or '없음'})",
         "- 검색량 증감률은 참고용이며 점수에 넣지 않았습니다 (추세 점수는 2단계).", "",
         f"## 상위 후보 {len(top)}개 (평가 완료 {len(scored)}개 중)", "",
         "| 순위 | 키워드 | 상품 ID | 자동 점수 | 수요 | 의도 | 경쟁 | 월 검색량 | 증감률(참고) |",
         "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in top:
        rk = f"{r['1차순위']}" + (" (공동)" if r["동점"] else "")
        vol = num(r["총검색량"])
        L.append(f"| {rk} | {r['키워드']} | {r['product_id'] or '-'} | {r['자동점수(/45)']} | {r['검색수요(/20)']} | "
                 f"{r['구매의도(/10)']} | {r['경쟁강도(/15)']} | {int(vol):,} | {r['검색량증감률(%)_참고']} |")
    L += ["", "## 평가 근거", ""]
    L += [f"- **{r['키워드']}** ({r['자동점수(/45)']}점): {r['근거']}" for r in top]
    if held:
        L += ["", f"## 평가 보류 {len(held)}개 (미확인 값이 있어 순위에서 뺌, 0점 처리하지 않음)", ""]
        L += [f"- {r['키워드']}: {r['근거']}" for r in held]
    L += ["", "## 다음 할 일", "",
          "`data/product_discovery/manual_input.csv` 에서 위 후보의 판매가·공급가·판매 가능 주 수·소싱·콘텐츠 체크를 채운 뒤 최종 단계를 실행합니다.", ""]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="상품 발굴 점수 계산")
    ap.add_argument("stage", choices=["first"], help="first = 1차 자동 점수 (final 은 작업 5에서 추가)")
    ap.add_argument("--date", default=date.today().isoformat(), help="수집 날짜 YYYY-MM-DD (기본: 오늘)")
    args = ap.parse_args()

    s = first(args.date)
    print(f"[1차 완료 — {args.date}] 평가 {s['scored']}개, 평가 보류 {s['held']}개, 상위 후보 {s['top']}개 (최종 순위 아님)")
    print(f"  보고서: {s['md'].relative_to(ROOT)}")
    print(f"  전체 점수표: {s['csv'].relative_to(ROOT)}")
    print(f"  수동 입력 양식: data/product_discovery/manual_input.csv (새 후보 {s['manual_added']}줄 추가, 기존 {s['manual_kept']}줄 그대로)")
    if s["missing_ids"]:
        print(f"  ※ 키워드 ID 없는 항목 {s['missing_ids']}개 — history.py 를 먼저 실행하면 ID가 붙습니다.")


if __name__ == "__main__":
    main()
