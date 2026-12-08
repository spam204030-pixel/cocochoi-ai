"""상품 발굴 — 점수 계산

사용법 (cocochoi-ai 폴더에서, collect.py → history.py 실행 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/score.py first
    ... score.py first --date 2026-12-08     # 특정 날짜 수집 결과로 계산

first (1차): 자동 45점(검색 수요 20 + 구매 의도 10 + 경쟁 강도 15)
  - 배점·구간은 config/product_scoring.yaml 그대로 사용
  - 값이 '미확인'인 항목은 0점으로 치지 않고 '평가 보류'로 따로 표시 (순위에서 제외)
  - 동점은 같은 순위(공동 n위). 10위가 동점이면 동점 후보를 모두 포함
  - 점수마다 근거를 함께 기록
  - 결과: reports/product_discovery/날짜_1차.md / .csv (같은 날 다시 만들면 _v2, _v3 … 로 새로 만들고 덮어쓰지 않음)
  - 수동 입력 양식: data/product_discovery/manual_input.csv
      · 처음이면 새로 만들고, 이미 있으면 대표가 적은 줄은 한 글자도 건드리지 않고 새 후보 줄만 뒤에 추가
  - 1차 순위는 '후보 순위'일 뿐 최종 순위가 아니다. 최종(수동 55점 포함)은 final 단계에서 계산.
  - 정보형 검색어(매는법·세탁·관리 등)는 상품 후보·수동 입력에서 빼고 '블로그 주제 후보'로 따로 보여준다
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
INFO = "블로그 주제(정보형)"

MANUAL_COLS = ["keyword_id", "product_id", "키워드", "추가일",
               "판매가(원)", "공급가(원)", "판매가능주수", "소싱(입고리오더가능/입고만가능/불확실)",
               "코디3가지이상(Y/N)", "쇼츠한편설명(Y/N)", "선물시즌연결(Y/N)", "메모"]
FIRST_COLS = ["1차순위", "동점", "keyword_id", "product_id", "키워드", "구분", "기준키워드", "자동점수(/45)",
              "검색수요(/20)", "구매의도(/10)", "경쟁강도(/15)", "총검색량", "경쟁정도", "모바일클릭률(%)",
              "검색량증감률(%)_참고", "근거", "상태", "검색의도"]


def new_report_paths(day: str, kind: str) -> tuple[Path, Path]:
    """보고서는 덮어쓰지 않는다. 같은 날 다시 만들면 날짜_1차_v2, _v3 … 로 새로 만든다."""
    REPORTS.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        stem = f"{day}_{kind}" + ("" if n == 1 else f"_v{n}")
        md, cs = REPORTS / f"{stem}.md", REPORTS / f"{stem}.csv"
        if not md.exists() and not cs.exists():
            return md, cs
        n += 1


def latest_report_csv(day: str, kind: str, reports: Path | None = None) -> Path | None:
    """그 날짜의 가장 최근 판(v 숫자가 가장 큰 것) CSV. 없으면 None."""
    base = reports or REPORTS
    found = [(1, base / f"{day}_{kind}.csv")] if (base / f"{day}_{kind}.csv").exists() else []
    for p in base.glob(f"{day}_{kind}_v*.csv"):
        v = p.stem.rsplit("_v", 1)[-1]
        if v.isdigit():
            found.append((int(v), p))
    return max(found)[1] if found else None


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


def strip_false(kw: str, word: str, false_matches: dict) -> str:
    """속성어가 다른 단어 안에 우연히 들어간 부분을 지운다 (겨울장갑에서 '울'을 찾을 때 '겨울'을 지움)."""
    for fm in false_matches.get(word, []):
        kw = kw.replace(fm, "")
    return kw


INTENT_INFO, INTENT_MIXED, INTENT_BUY = "정보형", "복합형", "구매형"


def classify_intent(kw: str, cfg: dict) -> tuple[str, list[str]]:
    """검색 의도 분류. (의도, 근거 단어들)
    - 정보형: 방법을 찾는 검색 (매는법·세탁·사이즈 …) → 상품 후보에서 빼고 콘텐츠 후보로
    - 복합형: 정보 단어 + 구매 문맥, 또는 추천·비교처럼 둘 다 가능한 단어 → 상품 후보에 남고 콘텐츠 후보에도 들어감
    - 구매형: 그 밖
    """
    ik = cfg.get("info_keywords") or {}
    fm = ik.get("false_matches") or {}
    strong = [w for w in ik.get("words", []) if w in strip_false(kw, w, fm)]
    strong = [w for w in strong if not any(w != o and w in o for o in strong)]   # 매는법·는법 → 매는법만
    amb = [w for w in ik.get("ambiguous", []) if w in kw]
    buy_ctx = [w for w in ik.get("purchase_context", []) if w in kw]
    info_ctx = [w for w in ik.get("info_context", []) if w in kw]
    if strong:
        return (INTENT_MIXED, strong + buy_ctx) if buy_ctx else (INTENT_INFO, strong)
    if amb:
        if info_ctx and not buy_ctx:
            return INTENT_INFO, amb + info_ctx
        return INTENT_MIXED, amb + buy_ctx
    return INTENT_BUY, []


def is_info(kw: str, cfg: dict) -> bool:
    """상품 후보에서 뺄 정보형 검색어인지."""
    return classify_intent(kw, cfg)[0] == INTENT_INFO


def score_intent(row: dict, cfg: dict):
    pi = cfg["purchase_intent"]
    kw = row["키워드"]
    hits = [w for words in pi["attribute_words"].values() for w in words
            if w in strip_false(kw, w, pi.get("false_matches") or {})]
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

    scored, held, info = [], [], []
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
        out["검색의도"] = classify_intent(kw, cfg)[0]
        if out["검색의도"] == INTENT_INFO:
            out["상태"], out["1차순위"], out["동점"] = INFO, INFO, ""
            info.append(out)
        else:
            (held if out["상태"] == HOLD else scored).append(out)

    rank(scored)
    top = top_n(scored, cfg["first_round_top_n"])
    for r in held:
        r["1차순위"], r["동점"] = HOLD, ""

    md_path, csv_path = new_report_paths(day, "1차")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIRST_COLS)
        w.writeheader()
        info.sort(key=lambda r: -(num(r["총검색량"]) or 0))
        w.writerows(scored + held + info)
    md_path.write_text(render_md(day, cfg, top, scored, held, info), encoding="utf-8")

    added, kept = update_manual(top, day)
    return {"scored": len(scored), "held": len(held), "info": len(info), "top": len(top), "csv": csv_path, "md": md_path,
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


def render_md(day: str, cfg: dict, top: list[dict], scored: list[dict], held: list[dict], info: list[dict]) -> str:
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
    if info:
        n = (cfg.get("info_keywords") or {}).get("blog_top_n", 10)
        L += ["", f"## 블로그 주제 후보 (정보형 {len(info)}개 — 상품 후보 순위에서는 제외)", "",
              "| 키워드 | 월 검색량 | 경쟁정도 | 기준 키워드 |", "| --- | --- | --- | --- |"]
        for r in info[:n]:
            v = num(r["총검색량"])
            L.append(f"| {r['키워드']} | {f'{int(v):,}' if v is not None else UNKNOWN} | {r['경쟁정도']} | {r['기준키워드']} |")
        if len(info) > n:
            L.append(f"- 나머지 {len(info) - n}개는 1차 CSV(상태 '{INFO}')에 있습니다.")
    L += ["", "## 다음 할 일", "",
          "`data/product_discovery/manual_input.csv` 에서 위 후보의 판매가·공급가·판매 가능 주 수·소싱·콘텐츠 체크를 채운 뒤 최종 단계를 실행합니다.", ""]
    return "\n".join(L)


# ================================================================== final (최종)
# 원칙
#  - 자동 45점 + 수동 55점(마진 20 · 판매 기간 10 · 소싱 10 · 콘텐츠 15) = 100점
#  - 수동 항목이 하나라도 비었거나 비용이 미확인이면 최종 점수·판정을 확정하지 않는다 ('미확정')
#  - 비용 미확인이면 마진율·순이익을 확정값으로 쓰지 않는다 (단순 차익률만 '참고'로 표시)
#  - 사입 판정과 제휴 판정은 따로 한다. 사입이 보류돼도 제휴 판정은 그대로 진행
#  - 초도 수량은 사입 검토 후보가 확정되고 공급가가 있을 때만 '제안'. 구매 승인은 언제나 대표
#  - manual_input.csv 는 읽기만 한다

FINAL_COLS = ["keyword_id", "product_id", "키워드", "1차순위", "자동점수(/45)",
              "마진(/20)", "판매기간(/10)", "소싱(/10)", "콘텐츠(/15)", "수동점수(/55)", "최종점수(/100)", "최종판정",
              "사입판정", "제휴판정", "초도수량제안", "판매가(원)", "공급가(원)", "실질마진율", "예상순이익(원/개)",
              "단순차익률_참고(비용미반영)", "누락·확인필요", "근거", "판매기간출처", "추정판매가능주수"]
PENDING = "미확정"
YES, NO = {"Y", "O", "예"}, {"N", "X", "아니오"}


def load_season_estimates(day: str) -> dict:
    """키워드 ID → 그 날짜까지의 가장 최근 판매 가능 주 수 추정 (season.py 결과, 읽기만)."""
    est = {}
    for e in read_csv(DATA / "season_estimates.csv"):
        if e["조사일"] <= day:
            k = e["keyword_id"] or e["키워드"]
            if k not in est or e["조사일"] >= est[k]["조사일"]:
                est[k] = e
    return est


def season_display(e: dict | None) -> str:
    if not e:
        return "추정 없음"
    v = e["추정판매가능주수"]
    if v == "상시":
        return f"상시 (점수는 {e['점수용구간']})"
    if v.isdigit():
        return f"{v}주 (준비 기간: {e['준비기간근거']})"
    return f"미확인 ({e['근거']})"


def parse_manual(m: dict | None, cfg: dict, est: dict | None = None) -> dict:
    """수동 입력 한 줄을 읽어 항목별 점수(또는 None)와 누락 목록을 만든다.
    판매 가능 주 수: 대표 입력값 우선 → 없으면 시스템 추정값(season.py) → 둘 다 없으면 입력 필요."""
    miss, why, out = [], [], {}
    m = m or {}

    def money(col):
        v = num(m.get(col))
        if v is None or v <= 0:
            miss.append(f"{col} 입력 필요")
            return None
        return v

    out["price"], out["cost"] = money("판매가(원)"), money("공급가(원)")

    weeks = num(m.get("판매가능주수"))
    out["season_est"] = season_display(est)
    est_w = num((est or {}).get("점수용주수"))
    if weeks is not None and weeks >= 0:
        b = band_score(weeks, cfg["season_bands"], "min_weeks")
        out["season"], out["season_src"] = b["score"], "대표 입력"
        why.append(f"판매 기간 {b['score']}점 ({weeks:g}주, 대표 입력)")
    elif est_w is not None:
        b = band_score(est_w, cfg["season_bands"], "min_weeks")
        always = est.get("추정판매가능주수") == "상시"
        out["season"] = b["score"]
        out["season_src"] = "추정 (" + ("상시 — 8주 이상 구간 적용" if always else est.get("준비기간근거", "")) + ")"
        why.append(f"판매 기간 {b['score']}점 (" + ("상시, 추정" if always else f"{est_w:g}주, 추정") + ")")
    else:
        miss.append("판매가능주수 입력 필요" + (" (추정 미확인)" if est else ""))
        out["season"], out["season_src"] = None, "없음"

    src_col = "소싱(입고리오더가능/입고만가능/불확실)"
    src = (m.get(src_col) or "").replace(" ", "")
    if src in cfg["sourcing_scores"]:
        out["sourcing"] = cfg["sourcing_scores"][src]
        why.append(f"소싱 {out['sourcing']}점 ({src})")
    else:
        out["sourcing"] = None
        miss.append("소싱 입력 필요(입고리오더가능/입고만가능/불확실)" if not src else f"소싱 값 확인 필요('{src}')")

    checks, bad = 0, []
    for col in ["코디3가지이상(Y/N)", "쇼츠한편설명(Y/N)", "선물시즌연결(Y/N)"]:
        v = (m.get(col) or "").strip().upper()
        if v in YES:
            checks += 1
        elif v not in NO:
            bad.append(col.split("(")[0])
    if bad:
        out["content"] = None
        miss.append(f"콘텐츠 체크 입력 필요({', '.join(bad)})")
    else:
        out["content"] = checks * cfg["content_checks"]["score_per_check"]
        why.append(f"콘텐츠 {out['content']}점 (체크 {checks}개)")

    # 마진: 비용 4개 + 판매가·공급가가 모두 있어야 계산
    costs = cfg["costs"]
    unknown_costs = [k for k, v in costs.items() if v is None]
    out["margin"] = out["margin_rate"] = out["profit"] = None
    out["gross_ref"] = None
    if out["price"] and out["cost"]:
        out["gross_ref"] = (out["price"] - out["cost"]) / out["price"]
    if unknown_costs:
        miss.append(f"비용 미확인 {len(unknown_costs)}개({', '.join(unknown_costs)}) → 마진 계산 불가")
    elif out["price"] and out["cost"]:
        p = out["price"]
        profit = (p - out["cost"] - p * costs["platform_fee_rate"] - costs["shipping_won"]
                  - costs["packaging_won"] - p * costs["return_defect_rate"])
        rate = profit / p
        out["profit"], out["margin_rate"] = round(profit), rate
        b = band_score(rate, cfg["margin_bands"]) if rate >= 0 else None
        out["margin"] = b["score"] if b else 0
        why.insert(0, f"마진 {out['margin']}점 (실질 마진율 {rate:.1%}{', 역마진' if rate < 0 else ''})")
    return {"scores": out, "missing": miss, "why": why}


def judge(auto: dict, man: dict, cfg: dict) -> dict:
    s, miss = man["scores"], man["missing"]
    manual_parts = [s["margin"], s["season"], s["sourcing"], s["content"]]
    complete = not miss and all(x is not None for x in manual_parts)
    manual_total = sum(manual_parts) if complete else None
    final = auto["auto"] + manual_total if complete else None

    verdict = next(b["label"] for b in cfg["verdict_bands"] if final >= b["min"]) if complete else "판정 보류"

    # 사입 판정 (대표 승인 전 단계까지만)
    rr = cfg["route_rules"]
    if s["margin"] is None or s["sourcing"] is None:
        buy = "사입 판단 보류 (" + ("비용·마진 미확인" if s["margin"] is None else "소싱 미입력") + ")"
    elif not complete:
        buy = "사입 판단 보류 (수동 입력 미완료)"
    elif s["margin"] + s["sourcing"] >= rr["buy_candidate"]["margin_plus_sourcing_min"] and final >= 70:
        buy = "사입 검토 후보 — 대표 승인 필요"
    else:
        buy = f"사입 비추천 (마진+소싱 {s['margin'] + s['sourcing']}점, 최종 {final}점)"

    # 제휴 판정: 사입과 별개. 마진을 몰라도 수요·의도로 판단 가능
    ac = rr["affiliate_candidate"]
    di = auto["demand"] + auto["intent"]
    weak_buy = (s["margin"] is not None and s["margin"] < ac["margin_below"]) or \
               (s["sourcing"] is not None and s["sourcing"] < ac["sourcing_below"])
    if di >= ac["demand_plus_intent_min"]:
        aff = "제휴 우선 후보 (사입 조건 약함)" if weak_buy else "제휴 콘텐츠 후보"
    else:
        aff = f"제휴 약함 (수요+의도 {di}점 < {ac['demand_plus_intent_min']})"
    return {"complete": complete, "manual": manual_total, "final": final, "verdict": verdict, "buy": buy, "aff": aff}


def final(day: str) -> dict:
    cfg = load_config()
    first_path = latest_report_csv(day, "1차")
    rows = read_csv(first_path) if first_path else []
    if not rows:
        sys.exit(f"[오류] reports/product_discovery/{day}_1차.csv 가 없습니다. 먼저 score.py first 를 실행하세요.")
    scored = [r for r in rows if r["상태"] == "평가 완료"]
    for r in scored:
        r["1차순위"], r["자동점수(/45)"] = int(r["1차순위"]), int(r["자동점수(/45)"])
    scored.sort(key=lambda r: r["1차순위"])
    cands = top_n(scored, cfg["first_round_top_n"])

    manual = {}
    for m in read_csv(DATA / "manual_input.csv"):
        manual[m.get("keyword_id") or m.get("키워드")] = m
    estimates = load_season_estimates(day)

    out = []
    for r in cands:
        auto = {"auto": r["자동점수(/45)"], "demand": int(r["검색수요(/20)"]), "intent": int(r["구매의도(/10)"])}
        m = manual.get(r["keyword_id"] or r["키워드"])
        man = parse_manual(m, cfg, estimates.get(r["keyword_id"] or r["키워드"]))
        if m is None:
            man["missing"].insert(0, "manual_input.csv 에 줄 없음")
        j = judge(auto, man, cfg)
        s = man["scores"]

        def show(v):
            return PENDING if v is None else v

        out.append({
            "keyword_id": r["keyword_id"], "product_id": r["product_id"], "키워드": r["키워드"], "1차순위": r["1차순위"],
            "자동점수(/45)": auto["auto"], "마진(/20)": show(s["margin"]), "판매기간(/10)": show(s["season"]),
            "소싱(/10)": show(s["sourcing"]), "콘텐츠(/15)": show(s["content"]), "수동점수(/55)": show(j["manual"]),
            "최종점수(/100)": show(j["final"]), "최종판정": j["verdict"], "사입판정": j["buy"], "제휴판정": j["aff"],
            "초도수량제안": "", "판매가(원)": show(s["price"]), "공급가(원)": show(s["cost"]),
            "실질마진율": PENDING if s["margin_rate"] is None else f"{s['margin_rate']:.1%}",
            "예상순이익(원/개)": show(s["profit"]),
            "단순차익률_참고(비용미반영)": "" if s["gross_ref"] is None else f"{s['gross_ref']:.1%} (참고)",
            "누락·확인필요": " / ".join(man["missing"]),
            "근거": " / ".join([f"자동 {auto['auto']}점 (1차 {r['1차순위']}위)"] + man["why"]),
            "판매기간출처": s["season_src"], "추정판매가능주수": s["season_est"],
        })

    # 초도 수량: 사입 검토 후보(최종 확정 + 조건 충족) 중 최종 점수 상위 N개만, 공급가로 나눠 '제안'
    buys = sorted([o for o in out if o["사입판정"].startswith("사입 검토 후보")], key=lambda o: -o["최종점수(/100)"])
    buys = buys[:cfg["weekly_report"]["buy_review_top_n"]]
    b = cfg["budget"]
    for o in out:
        if o in buys:
            each = b["test_won"] // len(buys)
            qty = int(each // o["공급가(원)"])
            o["초도수량제안"] = (f"{qty}장 제안 (테스트 예산 {each:,}원 ÷ 공급가 {int(o['공급가(원)']):,}원, "
                             f"컬러 최대 {b['max_colors_per_item']}개) — 대표 승인 전 확정 아님")
        else:
            o["초도수량제안"] = "제안 안 함 (" + ("사입 검토 상위 아님" if o["사입판정"].startswith("사입 검토 후보")
                                              else "사입 검토 후보 아님") + ")"

    order = sorted(out, key=lambda o: (o["최종점수(/100)"] == PENDING,
                                      -(o["최종점수(/100)"] if o["최종점수(/100)"] != PENDING else 0), o["1차순위"]))
    md_path, csv_path = new_report_paths(day, "최종")
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FINAL_COLS)
        w.writeheader()
        w.writerows(order)
    md_path.write_text(render_final_md(day, cfg, order), encoding="utf-8")
    confirmed = sum(o["최종점수(/100)"] != PENDING for o in out)
    return {"total": len(out), "confirmed": confirmed, "buy": len(buys),
            "aff": sum(o["제휴판정"].startswith("제휴") and "약함" not in o["제휴판정"] for o in out),
            "csv": csv_path, "md": md_path}


def render_final_md(day: str, cfg: dict, rows: list[dict]) -> str:
    unknown_costs = [k for k, v in cfg["costs"].items() if v is None]
    confirmed = [r for r in rows if r["최종점수(/100)"] != PENDING]
    L = [f"# 상품 발굴 최종 평가 — {day}", "",
         "- **자동 사입·자동 상품 등록 없음. 모든 구매와 비용 집행은 대표 승인 후 진행합니다.**",
         "- 점수가 높아도 '사입 검토 후보'일 뿐 구매 승인이 아닙니다.",
         f"- 최종 점수 확정 {len(confirmed)}개 / 전체 {len(rows)}개. 수동 입력이 비었거나 비용이 미확인인 상품은 '미확정'입니다.",
         f"- 비용 설정: " + (f"미확인 {len(unknown_costs)}개 ({', '.join(unknown_costs)}) → 실질 마진율·순이익 계산하지 않음"
                         if unknown_costs else "모두 입력됨"),
         "- 단순 차익률 = (판매가 − 공급가) ÷ 판매가. 수수료·배송·포장·반품을 빼지 않은 **참고값**입니다.", "",
         "## 상품별 결과", "",
         "| 키워드 | 상품 ID | 자동 | 수동 | 최종 | 판정 | 사입 | 제휴 |",
         "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        L.append(f"| {r['키워드']} | {r['product_id'] or '-'} | {r['자동점수(/45)']} | {r['수동점수(/55)']} | "
                 f"{r['최종점수(/100)']} | {r['최종판정']} | {r['사입판정']} | {r['제휴판정']} |")
    L += ["", "## 초도 수량 제안", ""]
    props = [r for r in rows if r["초도수량제안"].endswith("확정 아님")]
    L += [f"- **{r['키워드']}**: {r['초도수량제안']}" for r in props] or \
         ["- 제안 없음. 사입 검토 후보가 확정되면(수동 입력 완료 + 비용 확인) 테스트 예산과 공급가로 계산해 제안합니다."]
    L += ["", "## 상품별 근거와 입력 필요 항목", ""]
    for r in rows:
        L.append(f"- **{r['키워드']}** — {r['근거']}")
        if r["단순차익률_참고(비용미반영)"]:
            L.append(f"    - 단순 차익률 {r['단순차익률_참고(비용미반영)']}")
        if r["누락·확인필요"]:
            L.append(f"    - 입력 필요: {r['누락·확인필요']}")
    L.append("")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="상품 발굴 점수 계산")
    ap.add_argument("stage", choices=["first", "final"], help="first = 1차 자동 점수 / final = 수동 입력 반영 최종 평가")
    ap.add_argument("--date", default=date.today().isoformat(), help="수집 날짜 YYYY-MM-DD (기본: 오늘)")
    args = ap.parse_args()

    if args.stage == "final":
        s = final(args.date)
        print(f"[최종 평가 — {args.date}] 후보 {s['total']}개 중 최종 점수 확정 {s['confirmed']}개, "
              f"사입 검토 후보 {s['buy']}개, 제휴 콘텐츠 후보 {s['aff']}개")
        print(f"  보고서: {s['md'].relative_to(ROOT)}")
        print(f"  표: {s['csv'].relative_to(ROOT)}")
        print("  ※ 자동 사입 없음. 구매·비용 집행은 대표 승인 후 진행합니다.")
        return

    s = first(args.date)
    print(f"[1차 완료 — {args.date}] 평가 {s['scored']}개, 평가 보류 {s['held']}개, 블로그 주제(정보형) {s['info']}개, "
          f"상위 후보 {s['top']}개 (최종 순위 아님)")
    print(f"  보고서: {s['md'].relative_to(ROOT)}")
    print(f"  전체 점수표: {s['csv'].relative_to(ROOT)}")
    print(f"  수동 입력 양식: data/product_discovery/manual_input.csv (새 후보 {s['manual_added']}줄 추가, 기존 {s['manual_kept']}줄 그대로)")
    if s["missing_ids"]:
        print(f"  ※ 키워드 ID 없는 항목 {s['missing_ids']}개 — history.py 를 먼저 실행하면 ID가 붙습니다.")


if __name__ == "__main__":
    main()
