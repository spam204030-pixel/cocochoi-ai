"""2단계 작업 2-2 — 판매 가능 주 수 자동 추정 (데이터랩 주별 추이 기반)

사용법 (cocochoi-ai 폴더에서, datalab.py 실행 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/season.py
    ... season.py --date 2026-12-08

규칙 (2026-12-08 대표 승인, 값은 config/product_scoring.yaml 의 season_estimate):
  · 과거 시즌 분석: 앞뒤 1주를 쓰는 3주 중앙 이동평균 / 올해 최신 추세: 최근 3주 후행 이동평균
  · 진행 중인 주는 제외, 이동평균을 낼 수 없는 경계 주는 미확인
  · 정점: 작년 같은 날짜 기준 -12 ~ +26주 구간의 이동평균 최고 주
  · 시작: 정점의 50% 이상이 2주 연속인 첫 주 / 종료: 정점 이후 40% 미만이 3주 연속인 첫 주
  · 남은 주 수 = 작년 종료 주 − 작년 같은 날짜 주 (0 미만이면 0)
  · 판매 가능 주 수 = 남은 주 수 − 준비 기간
      준비 기간: sourcing_plan.csv (대표 입력) — 국내도매 1주 / 중국도매·주문제작은 입력값 필요(없으면 미확인)
                 소싱 방식이 없으면 기본값 1주를 쓰고 '기본값 사용'을 표시
  · 작년 이맘때가 비시즌(구간 정점 < 연중 최고의 50%) → 0주
  · 작년 이맘때 시즌 중인데 올해 최근 3주 후행평균이 작년 정점의 40% 미만 → 0주 + '올해 하락 빠름'
  · 1년 이동평균 최저/최고 ≥ 60% → '상시' (점수 계산에만 8주 이상 구간 적용, 8주로 확정 표시하지 않음)
  · 완료 주 52주 미만 또는 0인 주 30% 이상 → 미확인

쓰는 파일:
  data/product_discovery/season_estimates.csv   추정 결과 이력 (뒤에 붙이기만, 같은 날짜·키워드 한 번)
  reports/product_discovery/trend/날짜_판매기간.csv (같은 날 다시 만들면 _v2 …)
  data/product_discovery/sourcing_plan.csv      대표 입력용 빈 양식 (없을 때만 생성, 있으면 절대 건드리지 않음)
manual_input.csv 는 읽지도 쓰지도 않는다. 대표 입력 우선 적용은 score.py final 에서 한다.
"""
import argparse
import csv
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import datalab as dl  # noqa: E402
import score as s  # noqa: E402

ROOT = HERE.parent.parent
UNKNOWN = "미확인"
PLAN_COLS = ["keyword_id", "product_id", "키워드", "소싱방식(국내도매/중국도매/주문제작)", "준비기간(주)", "메모"]
EST_COLS = ["조사일", "keyword_id", "product_id", "키워드", "계절성", "작년시작(주)", "작년정점(주)", "작년종료(주)",
            "작년정점주", "남은주수", "올해최근3주평균", "소싱방식", "준비기간", "준비기간근거",
            "추정판매가능주수", "점수용주수", "점수용구간", "일시하락가능", "상태", "근거"]
METHOD_COL = "소싱방식(국내도매/중국도매/주문제작)"


def centered_ma(vals: list[float]) -> list[float | None]:
    """앞뒤 1주를 쓰는 3주 이동평균. 양 끝은 계산할 수 없어 None(미확인)."""
    return [None if i == 0 or i == len(vals) - 1 else round((vals[i - 1] + vals[i] + vals[i + 1]) / 3, 2)
            for i in range(len(vals))]


def trailing_ma(vals: list[float]) -> list[float | None]:
    """최근 3주 후행 이동평균. 앞 2주는 None(미확인)."""
    return [None if i < 2 else round((vals[i - 2] + vals[i - 1] + vals[i]) / 3, 2) for i in range(len(vals))]


def prep_for(kid: str, pid: str, plans: list[dict], cfg: dict) -> tuple[int | None, str, str]:
    """(준비 기간 주, 소싱 방식, 근거). 키워드 ID 로 먼저 찾고 없으면 상품 ID 로 찾는다."""
    row = next((p for p in plans if kid and p.get("keyword_id") == kid), None) or \
        next((p for p in plans if pid and p.get("product_id") == pid and not p.get("keyword_id")), None)
    method = (row or {}).get(METHOD_COL, "").replace(" ", "")
    given = s.num((row or {}).get("준비기간(주)"))
    if not method:
        return cfg["prep_weeks_default"], UNKNOWN, f"기본값 {cfg['prep_weeks_default']}주 적용 — 소싱 방식 미확인 (sourcing_plan.csv 입력 시 반영)"
    if method == "국내도매":
        if given is not None and given >= 0:
            return int(given), method, f"국내 도매 · 대표 입력 {int(given)}주"
        return cfg["prep_weeks_domestic"], method, f"국내 도매 즉시 출고 기본 {cfg['prep_weeks_domestic']}주"
    if method in cfg["prep_input_required"]:
        if given is not None and given >= 0:
            return int(given), method, f"{method} · 대표 입력 {int(given)}주"
        return None, method, f"{method} — 준비 기간 입력 필요 (sourcing_plan.csv)"
    return cfg["prep_weeks_default"], method, f"소싱 방식 값 확인 필요('{method}') — 기본값 {cfg['prep_weeks_default']}주 적용"


def estimate(weeks: list[tuple[date, float]], ly_week: date, cfg: dict) -> dict:
    """완료 주 시리즈 하나로 계절성·정점·종료·남은 주 수를 판단한다 (준비 기간 반영 전)."""
    out = {"계절성": UNKNOWN, "작년시작(주)": UNKNOWN, "작년정점(주)": UNKNOWN, "작년종료(주)": UNKNOWN,
           "작년정점주": UNKNOWN, "남은주수": UNKNOWN, "올해최근3주평균": UNKNOWN, "일시하락가능": "",
           "상태": UNKNOWN, "근거": "", "_kind": "unknown"}
    n = len(weeks)
    if n < cfg["min_completed_weeks"]:
        out["근거"] = f"완료 주 {n}주 — {cfg['min_completed_weeks']}주 미만이라 추정하지 않음"
        return out
    vals = [v for _, v in weeks]
    zeros = sum(v == 0 for v in vals) / n
    if zeros >= cfg["max_zero_share"]:
        out["근거"] = f"값이 0인 주 {zeros:.0%} — {cfg['max_zero_share']:.0%} 이상이라 추정하지 않음"
        return out
    offs = [(p - ly_week).days // 7 for p, _ in weeks]
    ma, tma = centered_ma(vals), trailing_ma(vals)
    out["올해최근3주평균"] = tma[-1]
    valid = [m for m in ma if m is not None]
    top = max(valid)

    # 일시 하락 가능: 올해 최근 4주가 직전 4주보다 줄었는데, 작년 같은 시기는 늘었음
    def avg(sel):
        xs = [v for o, v in zip(offs, vals) if sel(o)]
        return sum(xs) / len(xs) if len(xs) == 4 else None
    now, prev = sum(vals[-4:]) / 4, sum(vals[-8:-4]) / 4
    ly_now, ly_prev = avg(lambda o: -4 <= o <= -1), avg(lambda o: -8 <= o <= -5)
    if prev and now < prev and ly_now and ly_prev and ly_now > ly_prev:
        out["일시하락가능"] = "예 (올해 최근 4주 감소, 작년 같은 시기는 증가)"

    if min(valid) / top >= cfg["non_seasonal_ratio"]:
        out.update({"계절성": "상시", "상태": "정상", "_kind": "always",
                    "근거": f"1년 이동평균 최저/최고 {min(valid) / top:.0%} ≥ {cfg['non_seasonal_ratio']:.0%} → 상시"})
        return out

    lo, hi = cfg["peak_window_weeks"]
    region = [i for i, o in enumerate(offs) if lo <= o <= hi and ma[i] is not None]
    pi = max(region, key=lambda i: (ma[i], vals[i]))     # 이동평균이 같으면 그 주의 실제 값이 큰 주
    peak = ma[pi]
    out.update({"계절성": "계절", "작년정점(주)": offs[pi], "작년정점주": weeks[pi][0].isoformat()})
    if peak < cfg["off_season_ratio"] * top:
        out.update({"남은주수": 0, "상태": "정상", "_kind": "off",
                    "근거": f"작년 이맘때 비시즌 (구간 정점 {peak:g} < 연중 최고 {top:g}의 {cfg['off_season_ratio']:.0%}) → 0주"})
        return out

    st = next((i for i in region if i < pi and all(
        j < len(ma) and ma[j] is not None and ma[j] >= cfg["start_ratio"] * peak
        for j in range(i, i + cfg["start_consecutive"]))), pi)
    out["작년시작(주)"] = offs[st]
    end = None
    for i in range(pi + 1, len(ma)):
        win = ma[i:i + cfg["end_consecutive"]]
        if len(win) < cfg["end_consecutive"] or any(m is None for m in win):
            break
        if all(m < cfg["end_ratio"] * peak for m in win):
            end = i
            break
    if end is None:
        out["근거"] = "작년 데이터 안에서 종료 시점(40% 미만 3주 연속)을 확인할 수 없음 → 미확인"
        return out
    out["작년종료(주)"] = offs[end]
    remaining = max(offs[end], 0)
    out.update({"남은주수": remaining, "상태": "정상", "_kind": "seasonal",
                "근거": f"정점 작년 {offs[pi]:+d}주, 종료 작년 {offs[end]:+d}주 (40% 미만 3주 연속) → 남은 {remaining}주"})
    if offs[st] <= 0 < offs[end] and tma[-1] is not None and tma[-1] < cfg["end_ratio"] * peak:
        out.update({"남은주수": 0, "근거": f"작년 이맘때는 시즌 중이었지만 올해 최근 3주 평균 {tma[-1]:g} < 작년 정점의 "
                                       f"{cfg['end_ratio']:.0%} → 올해 하락 빠름, 0주"})
    elif offs[st] > 0:
        out["근거"] += f" · 작년 기준 {offs[st]}주 뒤 시즌 시작"
    return out


def run(day_s: str) -> dict:
    full = s.load_config()
    cfg = full["season_estimate"]
    day = date.fromisoformat(day_s)
    _, end, ly = dl.window(day, full["datalab"])
    ly_week = ly - timedelta(days=ly.weekday())
    hist = [h for h in s.read_csv(s.DATA / "trend_history.csv") if h["수집일"] == day_s]
    if not hist:
        sys.exit(f"[오류] {day_s} 데이터랩 추이(trend_history.csv)가 없습니다. 먼저 datalab.py 를 실행하세요.")
    plan_path = s.DATA / "sourcing_plan.csv"
    if not plan_path.exists():                       # 대표 입력용 빈 양식 (있으면 절대 건드리지 않음)
        with open(plan_path, "w", newline="", encoding="utf-8-sig") as f:
            csv.DictWriter(f, fieldnames=PLAN_COLS).writeheader()
    plans = s.read_csv(plan_path)
    owner = {}
    for p in s.read_csv(s.DATA / "products.csv"):
        for k in filter(None, p["연결키워드ID"].split(";")):
            owner[k] = p["product_id"]

    by_kw = {}
    for h in hist:
        by_kw.setdefault((h["keyword_id"], h["키워드"]), []).append(h)
    rows = []
    for (kid, kw), hs in by_kw.items():
        weeks = sorted((date.fromisoformat(h["주시작일"]), float(h["비율"])) for h in hs if h["완료주"] == "Y")
        e = estimate(weeks, ly_week, cfg)
        pid = owner.get(kid, "")
        prep, method, prep_why = prep_for(kid, pid, plans, cfg)
        kind = e.pop("_kind")
        if kind == "always":
            sales, score_w, band = "상시", cfg["non_seasonal_score_weeks"], f"{cfg['non_seasonal_score_weeks']}주 이상 구간 적용"
        elif kind == "off":
            sales, score_w, band = 0, 0, "0주"
        elif kind == "seasonal" and prep is not None:
            sales = max(e["남은주수"] - prep, 0)
            score_w, band = sales, f"{sales}주"
        else:
            sales, score_w, band = UNKNOWN, "", UNKNOWN
            if kind == "seasonal":
                e["근거"] += " · 준비 기간 미확인이라 판매 가능 주 수 확정 안 함"
                e["상태"] = UNKNOWN
        rows.append({"조사일": day_s, "keyword_id": kid, "product_id": pid, "키워드": kw, **e,
                     "소싱방식": method, "준비기간": prep if prep is not None else UNKNOWN, "준비기간근거": prep_why,
                     "추정판매가능주수": sales, "점수용주수": score_w, "점수용구간": band})

    path_hist = s.DATA / "season_estimates.csv"
    done = {(x["조사일"], x["keyword_id"] or x["키워드"]) for x in s.read_csv(path_hist)}
    new = [r for r in rows if (day_s, r["keyword_id"] or r["키워드"]) not in done]
    if new:
        is_new = not path_hist.exists()
        with open(path_hist, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=EST_COLS)
            if is_new:
                w.writeheader()
            w.writerows(new)
    out_dir = s.REPORTS / "trend"
    out_dir.mkdir(parents=True, exist_ok=True)
    path, n = out_dir / f"{day_s}_판매기간.csv", 1
    while path.exists():
        n += 1
        path = out_dir / f"{day_s}_판매기간_v{n}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=EST_COLS)
        w.writeheader()
        w.writerows(rows)
    return {"rows": rows, "added": len(new), "path": path}


def main() -> None:
    ap = argparse.ArgumentParser(description="판매 가능 주 수 추정")
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    r = run(args.date)
    print(f"[판매 가능 주 수 추정 — {args.date}] {len(r['rows'])}개 · 이력 {r['added']}줄 추가 (참고: 대표 입력값이 있으면 그 값이 우선)")
    for x in r["rows"]:
        print(f"  {x['키워드']:<14} {x['추정판매가능주수']}{'주' if isinstance(x['추정판매가능주수'], int) else ''}"
              f" ({x['계절성']}) · 준비 {x['준비기간']} — {x['근거']}")
    print(f"  결과: {r['path'].relative_to(ROOT)} · 누적: data/product_discovery/season_estimates.csv")


if __name__ == "__main__":
    main()
