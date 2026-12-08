"""2단계 작업 2-3 — 일일 점검: 검색 관심도 변화 (데이터랩, 전주 대비)

사용법 (cocochoi-ai 폴더에서):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/daily.py
    ... daily.py --date 2026-12-09
    ... daily.py --새로           # 같은 날 보고서가 있어도 _v2 로 새로 만들기 (기본은 다시 만들지 않음)

점검 대상:
  · 상품형: 가장 최근 1차 결과의 입력 키워드 + 상위 후보 (datalab.py 와 같은 목록)
  · 정보형·복합형: 가장 최근 블로그 콘텐츠 후보 (콘텐츠 주제·연결 상품 ID 함께 표시)

판단:
  · 비교 = 마지막 완료 주 vs 그 앞 주 (진행 중인 주 제외)
  · +30% 이상 '급상승', -30% 이하 '급하락' (설정 daily_check). 그 사이는 보고서에서 뺀다
  · 값이 없거나 이전 주가 0이면 '미확인' (0으로 계산하지 않음, 급변 목록에서 제외)
  · 두 주 모두 관심도가 아주 낮으면(5 미만) '신뢰 주의' — 급변 목록에서 빼고 개수만 표시
  · 데이터랩 값은 '검색 관심도'(상대값)이지 판매량이 아니다

쓰는 파일:
  reports/product_discovery/daily/날짜_일일점검.md / .csv
  · 같은 날 다시 실행하면 새로 만들지 않고 기존 보고서를 보여 준다 (API 호출 없음)
  · 과거 보고서는 덮어쓰지 않는다
  · 변동이 없으면 보고서는 '오늘은 특이한 검색 추이 변화가 없습니다' 한 줄
상품·콘텐츠 데이터(1차·수동 입력·이력·ID·콘텐츠 후보)는 읽기만 한다.
"""
import argparse
import csv
import re
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import datalab as dl  # noqa: E402
import score as s  # noqa: E402

ROOT = HERE.parent.parent
UNKNOWN = "미확인"
NO_CHANGE_LINE = "오늘은 특이한 검색 추이 변화가 없습니다"
COLS = ["조사날짜", "구분", "키워드", "keyword_id", "유형", "검색관심도_전주대비(%)", "전주(관심도)", "전전주(관심도)",
        "비교주", "연결상품ID", "콘텐츠주제", "데이터신뢰상태"]
TYPE = {s.INTENT_BUY: "상품형", s.INTENT_INFO: "정보형", s.INTENT_MIXED: "복합형"}


def latest_first_day(day: str) -> str | None:
    days = sorted({m.group(1) for p in s.REPORTS.glob("*_1차*.csv")
                   if (m := re.match(r"(\d{4}-\d{2}-\d{2})_1차", p.name)) and m.group(1) <= day})
    return days[-1] if days else None


def content_rows(day: str, limit: int) -> list[dict]:
    """가장 최근 조사일의 콘텐츠 후보 (정보형·복합형), 우선순위 순서 그대로."""
    rows = [r for r in s.read_csv(s.DATA / "content_candidates.csv") if r["조사일"] <= day]
    if not rows:
        return []
    last = max(r["조사일"] for r in rows)
    return [r for r in rows if r["조사일"] == last][:limit]


def build_targets(day: str, cfg: dict) -> tuple[list[dict], str]:
    first_day = latest_first_day(day)
    if not first_day:
        sys.exit("[오류] 1차 결과가 없습니다. 먼저 /상품발굴 1차 를 실행하세요.")
    tg, seen = [], {}
    for r in dl.targets(first_day, cfg["datalab"]):
        item = {"키워드": r["키워드"], "keyword_id": r.get("keyword_id", ""), "product_id": r.get("product_id", ""),
                "유형": TYPE.get(r.get("검색의도") or s.INTENT_BUY, "상품형"), "콘텐츠주제": "-"}
        seen[r["키워드"]] = item
        tg.append(item)
    for c in content_rows(day, cfg["daily_check"]["max_content_keywords"]):
        kw = c["원본검색어"].replace(" ", "")
        if kw in seen:                                   # 복합형처럼 양쪽에 있으면 한 줄로 합침
            seen[kw]["콘텐츠주제"] = c["추천블로그주제"]
            seen[kw]["유형"] = TYPE.get(c["검색의도"], seen[kw]["유형"])
            continue
        item = {"키워드": kw, "keyword_id": c.get("keyword_id", ""), "product_id": c.get("연결상품ID", ""),
                "유형": TYPE.get(c["검색의도"], "정보형"), "콘텐츠주제": c["추천블로그주제"]}
        seen[kw] = item
        tg.append(item)
    return tg, first_day


def judge(ser: list[tuple[date, float]], end: date, dc: dict) -> dict:
    done = [(p, v) for p, v in ser if p + timedelta(days=6) <= end]        # 진행 중인 주 제외
    if len(done) < 2:
        return {"chg": UNKNOWN, "last": UNKNOWN, "prev": UNKNOWN, "week": UNKNOWN, "trust": "미확인(데이터 없음)", "kind": None}
    (pw, pv), (lw, lv) = done[-2], done[-1]
    base = {"last": lv, "prev": pv, "week": f"{pw.isoformat()} → {lw.isoformat()}"}
    if pv == 0:
        return {**base, "chg": UNKNOWN, "trust": "미확인(전전주 관심도 0)", "kind": None}
    chg = round((lv - pv) / pv * 100, 1)
    if pv < dc["low_signal_ratio"] and lv < dc["low_signal_ratio"]:
        return {**base, "chg": chg, "trust": "주의(관심도 낮음)", "kind": None}
    kind = "급상승" if chg >= dc["surge_pct"] else "급하락" if chg <= dc["drop_pct"] else None
    return {**base, "chg": chg, "trust": "정상", "kind": kind}


def build(day: str, force_new: bool = False) -> dict:
    cfg = s.load_config()
    dc = cfg["daily_check"]
    out_dir = s.REPORTS / "daily"
    md0 = out_dir / f"{day}_일일점검.md"
    if md0.exists() and not force_new:                   # 같은 날 재실행: 새로 만들지 않음 (API 호출 없음)
        return {"md": md0, "csv": md0.with_suffix(".csv"), "existing": True, "rows": [], "all": []}

    tg, first_day = build_targets(day, cfg)
    col = dl.collect(day, tg, cfg["datalab"])
    all_rows = []
    for t in tg:
        j = judge(col["series"].get(t["키워드"], []), col["end"], dc)
        all_rows.append({"조사날짜": day, "구분": j["kind"] or ("변화 없음" if j["trust"] == "정상" else "제외"),
                         "키워드": t["키워드"], "keyword_id": t["keyword_id"], "유형": t["유형"],
                         "검색관심도_전주대비(%)": j["chg"], "전주(관심도)": j["last"], "전전주(관심도)": j["prev"],
                         "비교주": j["week"], "연결상품ID": t["product_id"] or "없음", "콘텐츠주제": t["콘텐츠주제"],
                         "데이터신뢰상태": j["trust"]})
    changed = [r for r in all_rows if r["구분"] in ("급상승", "급하락")]
    changed.sort(key=lambda r: (r["구분"] != "급상승", -abs(r["검색관심도_전주대비(%)"])))

    out_dir.mkdir(parents=True, exist_ok=True)
    md, n = md0, 1
    while md.exists() or md.with_suffix(".csv").exists():  # 과거 보고서 덮어쓰지 않음
        n += 1
        md = out_dir / f"{day}_일일점검_v{n}.md"
    with open(md.with_suffix(".csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(changed)
    md.write_text(render(day, first_day, changed, all_rows), encoding="utf-8")
    return {"md": md, "csv": md.with_suffix(".csv"), "existing": False, "rows": changed, "all": all_rows,
            "first_day": first_day}


def render(day: str, first_day: str, changed: list[dict], all_rows: list[dict]) -> str:
    if not changed:
        return NO_CHANGE_LINE + "\n"
    low = [r for r in all_rows if r["데이터신뢰상태"].startswith("주의")]
    unk = [r for r in all_rows if r["데이터신뢰상태"].startswith("미확인")]
    L = [f"# 일일 점검 — 검색 관심도 변화 ({day})", "",
         "> 네이버 데이터랩 검색 관심도(상대값)의 **전주 대비 변화**입니다. 실제 판매량이 아닙니다.",
         f"> 비교: 마지막 완료 주 vs 그 앞 주 (진행 중인 주 제외) · 점검 {len(all_rows)}개 (상품 후보 기준일 {first_day})", ""]
    for kind in ("급상승", "급하락"):
        rs = [r for r in changed if r["구분"] == kind]
        L += [f"## {kind} {len(rs)}개", ""]
        if not rs:
            L += ["- 없음", ""]
            continue
        L += ["| 키워드 | 검색 관심도 변화 | 유형 | 연결 상품 | 콘텐츠 주제 | 신뢰 |", "| --- | --- | --- | --- | --- | --- |"]
        L += [f"| {r['키워드']} | {r['검색관심도_전주대비(%)']:+.1f}% | {r['유형']} | {r['연결상품ID']} | "
              f"{r['콘텐츠주제']} | {r['데이터신뢰상태']} |" for r in rs]
        L.append("")
    if low or unk:
        L.append(f"- 참고: 관심도 낮음(신뢰 주의) {len(low)}개 · 데이터 미확인 {len(unk)}개는 급변 목록에서 뺐습니다.")
    L.append("")
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="일일 점검 — 검색 관심도 변화")
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--새로", dest="force_new", action="store_true", help="같은 날 보고서가 있어도 _v2 로 새로 만들기")
    args = ap.parse_args()
    r = build(args.date, args.force_new)
    if r["existing"]:
        print(f"[일일 점검 — {args.date}] 오늘 보고서가 이미 있어 새로 만들지 않았습니다 (API 호출 없음)")
    else:
        print(f"[일일 점검 — {args.date}] 검색 관심도 변화 (판매량 아님)")
        print(f"  점검 대상 {len(r['all'])}개")
        if not r["rows"]:
            print(f"  {NO_CHANGE_LINE}")
        for x in r["rows"]:
            print(f"  {x['구분']} {x['키워드']:<14} {x['검색관심도_전주대비(%)']:+.1f}% · {x['유형']} · {x['연결상품ID']}"
                  + (f" · {x['콘텐츠주제']}" if x["콘텐츠주제"] != "-" else ""))
    print(f"  보고서: {r['md'].relative_to(ROOT)}")


if __name__ == "__main__":
    main()
