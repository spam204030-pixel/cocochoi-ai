"""상품 발굴 — 단계 묶음 실행 (/상품발굴 명령이 부르는 파일)

사용법 (cocochoi-ai 폴더에서):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/run.py 1차
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/run.py 최종
    ... run.py 최종 --date 2026-12-08        # 특정 조사일로 최종 평가

1차  : ① 키워드 수집(collect) → ② 조사 이력 누적(history) → ③ 자동 45점 평가·1차 보고서(score first)
       → ④ 블로그 콘텐츠 후보(content, 상품 순위와 별개) → 요약
최종 : ① 1차 평가 확인 → ② manual_input.csv 입력 상태 확인 → ③ 최종 100점 평가(score final) → 요약
       · 네이버 API 를 다시 부르지 않는다 (이미 수집·기록된 데이터만 사용)

- 어느 단계에서 실패했는지 [실패] 줄로 알려 주고 거기서 멈춘다 (뒤 단계는 실행하지 않음)
- manual_input.csv 는 1차에서 '새 후보 줄 추가'만 하고, 최종에서는 읽기만 한다
- 보고서는 덮어쓰지 않는다 (같은 날 다시 만들면 _v2 …)
- 자동 사입·자동 상품 등록 없음. 구매·비용 집행은 대표 승인
"""
import argparse
import csv
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import score  # noqa: E402

DATA = ROOT / "data" / "product_discovery"
REPORTS = ROOT / "reports" / "product_discovery"


class StepFailed(Exception):
    pass


def step(no: int, total: int, name: str, args: list[str]) -> str:
    print(f"\n[{no}/{total}] {name} …", flush=True)
    # 윈도우는 기본 출력 인코딩이 cp949 라 한글이 깨지거나 읽다가 멈춘다 → 하위 단계는 UTF-8 로 출력하게 고정
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    out = (p.stdout or "") + (p.stderr or "")
    print(out.rstrip())
    if p.returncode != 0:
        last = [x for x in out.strip().splitlines() if x.strip()]
        raise StepFailed(f"{no}단계({name})에서 멈춤 — {last[-1] if last else f'종료 코드 {p.returncode}'}")
    return out


def read_csv(path: Path | None) -> list[dict]:
    if not path or not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def run_first() -> None:
    total = 4
    step(1, total, "네이버 키워드 수집", [str(HERE / "collect.py")])
    step(2, total, "조사 이력 누적", [str(HERE / "history.py")])
    out = step(3, total, "자동 45점 평가·1차 보고서", [str(HERE / "score.py"), "first"])
    day = re.search(r"1차 완료 — (\d{4}-\d{2}-\d{2})", out).group(1)
    # 4단계는 상품 순위와 별개. 상품 쪽 파일은 읽기만 한다
    step(4, total, "블로그 콘텐츠 후보 정리", [str(HERE / "content.py"), "--date", day])
    summary_first(day)


def summary_first(day: str) -> None:
    cfg = score.load_config()
    rows = read_csv(score.latest_report_csv(day, "1차"))
    scored = [r for r in rows if r["상태"] == "평가 완료"]
    for r in scored:
        r["1차순위"] = int(r["1차순위"])
    top = score.top_n(sorted(scored, key=lambda r: r["1차순위"]), cfg["first_round_top_n"])
    held = [r for r in rows if r["상태"] == score.HOLD]
    info = [r for r in rows if r["상태"] == score.INFO]
    print(f"\n========== 1차 요약 ({day}) — 최종 순위 아님 ==========")
    print(f"상위 후보 {len(top)}개 (자동 45점 기준)")
    for r in top:
        tie = " 공동" if r["동점"] else ""
        print(f"  {r['1차순위']}위{tie}  {r['키워드']:<14} {r['자동점수(/45)']}점  "
              f"(수요 {r['검색수요(/20)']} · 의도 {r['구매의도(/10)']} · 경쟁 {r['경쟁강도(/15)']}, 월 {int(float(r['총검색량'])):,}회)")
    print(f"평가 보류 {len(held)}개 (미확인 값 — 0점 처리 안 함)" + (":" if held else ""))
    for r in held:
        print(f"  - {r['키워드']}: {r['근거']}")
    if info:
        print(f"정보형 {len(info)}개는 상품 후보에서 제외 → 블로그 콘텐츠 후보로 정리 (reports/product_discovery/content/)")
    print("다음: data/product_discovery/manual_input.csv 에 상위 후보의 판매가·공급가·판매가능주수·소싱·콘텐츠 체크를 입력한 뒤 /상품발굴 최종")


def manual_status(day: str) -> tuple[list[dict], dict]:
    """최종 평가 전에 상위 후보별 수동 입력 상태를 점검한다 (파일은 읽기만)."""
    cfg = score.load_config()
    rows = read_csv(score.latest_report_csv(day, "1차"))
    scored = [r for r in rows if r["상태"] == "평가 완료"]
    for r in scored:
        r["1차순위"] = int(r["1차순위"])
    top = score.top_n(sorted(scored, key=lambda r: r["1차순위"]), cfg["first_round_top_n"])
    manual = {(m.get("keyword_id") or m.get("키워드")): m for m in read_csv(DATA / "manual_input.csv")}
    estimates = score.load_season_estimates(day)
    status = {}
    for r in top:
        k = r["keyword_id"] or r["키워드"]
        m = manual.get(k)
        status[r["키워드"]] = score.parse_manual(m, cfg, estimates.get(k))["missing"] if m else ["manual_input.csv 에 줄 없음"]
        # 비용 미확인 안내는 상품별 입력 문제가 아니므로 여기서는 뺀다
        status[r["키워드"]] = [x for x in status[r["키워드"]] if not x.startswith("비용 미확인")]
    return top, status


def latest_first_day() -> str | None:
    days = sorted({m.group(1) for p in REPORTS.glob("*_1차*.csv") if (m := re.match(r"(\d{4}-\d{2}-\d{2})_1차", p.name))})
    return days[-1] if days else None


def run_final(day: str | None) -> None:
    total = 3
    print(f"\n[1/{total}] 1차 평가 확인 …")
    day = day or latest_first_day()
    if not day or not score.latest_report_csv(day, "1차"):
        raise StepFailed(f"1단계(1차 평가 확인)에서 멈춤 — {'해당 날짜' if day else ''} 1차 결과가 없습니다. 먼저 /상품발굴 1차 를 실행하세요.")
    print(f"1차 결과 사용: {score.latest_report_csv(day, '1차').relative_to(ROOT)} (네이버 API 재호출 없음)")

    print(f"\n[2/{total}] manual_input.csv 입력 상태 확인 …")
    top, status = manual_status(day)
    done = [k for k, miss in status.items() if not miss]
    print(f"상위 후보 {len(top)}개 중 수동 입력 완료 {len(done)}개")
    for k, miss in status.items():
        if miss:
            print(f"  - {k}: {' / '.join(miss)}")

    step(3, total, "최종 100점 평가", [str(HERE / "score.py"), "final", "--date", day])
    summary_final(day)


def summary_final(day: str) -> None:
    cfg = score.load_config()
    rows = read_csv(score.latest_report_csv(day, "최종"))
    unknown = [k for k, v in cfg["costs"].items() if v is None]
    print(f"\n========== 최종 요약 ({day}) ==========")
    print("※ 자동 사입·자동 상품 등록 없음. '사입 검토 후보'는 승인이 아니며 구매·비용 집행은 대표 승인 후 진행")
    if unknown:
        print(f"※ 비용 미확인 {len(unknown)}개({', '.join(unknown)}) → 마진율·순이익 확정 안 함, 사입 판단 보류")
    for r in rows:
        print(f"  {r['키워드']:<14} 자동 {r['자동점수(/45)']} + 수동 {r['수동점수(/55)']} = 최종 {r['최종점수(/100)']} ({r['최종판정']})")
        print(f"      사입: {r['사입판정']} | 제휴: {r['제휴판정']}")
        if r["초도수량제안"].endswith("확정 아님"):
            print(f"      초도: {r['초도수량제안']}")
    buys = [r for r in rows if r["사입판정"].startswith("사입 검토 후보")]
    print(f"사입 검토 후보 {len(buys)}개 (승인 아님) · 제휴 콘텐츠 후보 "
          f"{sum(r['제휴판정'].startswith('제휴') and '약함' not in r['제휴판정'] for r in rows)}개")
    print(f"보고서: {score.latest_report_csv(day, '최종').with_suffix('.md').relative_to(ROOT)}")


def main() -> None:
    # 요약 출력도 윈도우 콘솔에서 한글이 깨지지 않게
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="/상품발굴 실행")
    ap.add_argument("mode", choices=["1차", "최종"])
    ap.add_argument("--date", help="최종 평가할 조사일 YYYY-MM-DD (기본: 1차 결과가 있는 가장 최근 날짜)")
    args = ap.parse_args()
    try:
        run_first() if args.mode == "1차" else run_final(args.date)
    except StepFailed as e:
        print(f"\n[실패] {e}")
        sys.exit(1)
    print("\n[완료]")


if __name__ == "__main__":
    main()
