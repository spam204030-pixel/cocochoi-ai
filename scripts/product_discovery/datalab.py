"""2단계 — 네이버 데이터랩 검색 추이 수집 (NAVER API HUB 검색어 트렌드)

사용법 (cocochoi-ai 폴더에서, /상품발굴 1차 를 한 번 실행한 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/datalab.py
    ... datalab.py --date 2026-12-08     # 그 날짜 1차 결과의 후보로 조회

필요한 키 (.env, Git 에 올리지 않음): NAVER_HUB_CLIENT_ID, NAVER_HUB_CLIENT_SECRET
  · 네이버 클라우드 콘솔 → NAVER API HUB → Application 등록 시 '검색어 트렌드'를 선택해야 함

하는 일:
  1. 조회 대상: 입력 키워드 + 그 날짜 1차 상위 후보 (정보형 제외, 최대 30개)
  2. 키워드마다 1번씩 조회 (데이터랩 값은 '조회 안에서 가장 큰 값 = 100'인 상대값이라,
     키워드를 따로 조회해야 그 키워드의 올해·작년 흐름을 같은 잣대로 비교할 수 있음)
  3. 기간: 작년 같은 날짜 8주 전 ~ 어제, 주 단위 → '최근 1년'과 '작년 같은 시기'를 한 번에 받음
  4. 원본은 data/product_discovery/raw_trend/날짜/ 에 저장, 같은 날 다시 실행하면 저장본 사용 (API 재호출 없음)
  5. 주별 값은 data/product_discovery/trend_history.csv 에 누적 (같은 수집일·키워드·주는 한 번만)
  6. 요약(최근 4주 vs 직전 4주, 최근 4주 vs 작년 같은 4주)은 reports/product_discovery/trend/날짜_추이.csv
     → 참고용. 상품 점수·배점에는 넣지 않는다

- 값을 못 받은 키워드는 '미확인' (0으로 채우지 않음)
- 이번 주처럼 아직 끝나지 않은 주는 비교에서 뺀다 (값이 작게 나와 하락으로 오해할 수 있음)
- 401/403(키 문제)·429(하루 허용량 초과)는 재시도하지 않고 멈춘다
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import score as s  # noqa: E402

ROOT = HERE.parent.parent
load_dotenv(ROOT / ".env")
UNKNOWN = "미확인"
LOGS = ROOT / "logs" / "product_discovery"

HIST_COLS = ["수집일", "keyword_id", "키워드", "주시작일", "비율", "구간", "완료주"]
SUM_COLS = ["수집일", "keyword_id", "product_id", "키워드", "최근4주평균", "직전4주평균", "최근4주변화(%)",
            "작년같은4주평균", "작년대비(%)", "작년최고주", "데이터주수", "상태", "참고"]


class StopError(Exception):
    """재시도해도 소용없는 오류 (키 문제, 하루 허용량 초과)."""


def keys():
    return os.getenv("NAVER_HUB_CLIENT_ID"), os.getenv("NAVER_HUB_CLIENT_SECRET")


def log_error(msg: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / "errors.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} [datalab] {msg}\n")


def window(day: date, cfg: dict) -> tuple[date, date, date]:
    """(시작일, 종료일, 작년 같은 날짜). 시작은 작년 같은 날짜보다 8주 앞의 월요일."""
    last_year = day - timedelta(days=364)                # 52주 전 = 같은 요일
    start = last_year - timedelta(weeks=cfg["extra_weeks_before_last_year"])
    start -= timedelta(days=start.weekday())             # 주 시작(월요일)에 맞춤
    return start, day - timedelta(days=1), last_year


def targets(day: str, cfg: dict) -> list[dict]:
    """입력 키워드 + 1차 상위 후보 (정보형 제외)."""
    first_csv = s.latest_report_csv(day, "1차")
    if not first_csv:
        sys.exit(f"[오류] reports/product_discovery/{day}_1차.csv 가 없습니다. 먼저 /상품발굴 1차 를 실행하세요.")
    rows = s.read_csv(first_csv)
    full = s.load_config()
    scored = [r for r in rows if r["상태"] == "평가 완료"]
    for r in scored:
        r["1차순위"] = int(r["1차순위"])
    top = s.top_n(sorted(scored, key=lambda r: r["1차순위"]), full["first_round_top_n"])
    inputs = [r for r in rows if r.get("구분") == "입력" and r["상태"] != s.INFO]
    out, seen = [], set()
    for r in inputs + top:
        if r["키워드"] not in seen:
            seen.add(r["키워드"])
            out.append(r)
    return out[:cfg["max_keywords"]]


def call(kw: str, start: date, end: date, cfg: dict) -> dict:
    cid, secret = keys()
    body = {"startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": cfg["time_unit"],
            "keywordGroups": [{"groupName": kw, "keywords": [kw]}]}
    last = ""
    for attempt in range(1, cfg["max_retries"] + 1):
        try:
            r = requests.post(cfg["endpoint"], json=body, timeout=20, headers={
                "X-NCP-APIGW-API-KEY-ID": cid, "X-NCP-APIGW-API-KEY": secret, "Content-Type": "application/json"})
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code} {r.text[:200]}"
            if r.status_code in (401, 403):
                raise StopError(f"키 확인 필요 (검색어 트렌드 사용 설정 포함) — {last}")
            if r.status_code == 429:
                raise StopError(f"오늘 허용량 초과 — 내일 다시 실행하세요 ({last})")
            if r.status_code == 400:
                break
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
        log_error(f"{kw} 시도 {attempt}/{cfg['max_retries']} 실패: {last}")
        if attempt < cfg["max_retries"]:
            time.sleep(cfg["sleep_seconds"] * 2 * attempt)
    raise RuntimeError(last)


def fetch_cached(kw: str, start: date, end: date, cfg: dict, raw_dir: Path):
    key = hashlib.md5(f"{kw}|{start}|{end}|{cfg['time_unit']}".encode()).hexdigest()[:10]
    path = raw_dir / f"{kw}_{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        data = call(kw, start, end, cfg)
    except RuntimeError as e:
        print(f"  [건너뜀] {kw} — {e}")
        return None
    raw_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    time.sleep(cfg["sleep_seconds"])
    return data


def series(data) -> list[tuple[date, float]]:
    if not data or not data.get("results"):
        return []
    return [(date.fromisoformat(d["period"]), float(d["ratio"])) for d in data["results"][0].get("data", [])]


def mean(xs):
    return round(sum(xs) / len(xs), 2) if xs else None


def pct(a, b):
    return round((a - b) / b * 100, 1) if a is not None and b else None


def summarize(ser: list[tuple[date, float]], end: date, last_year: date, cfg: dict) -> dict:
    """완료된 주만으로 최근 4주·직전 4주·작년 같은 4주 비교. 데이터 부족이면 None."""
    n = cfg["compare_weeks"]
    done = [(p, v) for p, v in ser if p + timedelta(days=6) <= end]
    recent, before = [v for _, v in done[-n:]], [v for _, v in done[-2 * n:-n]]
    ly_end = last_year
    ly = [v for p, v in done if ly_end - timedelta(weeks=n) <= p < ly_end]
    ly_part = [(p, v) for p, v in done if p < last_year + timedelta(weeks=26)]
    peak = max(ly_part, key=lambda x: x[1])[0].isoformat() if ly_part else UNKNOWN
    r, b, l = mean(recent) if len(recent) == n else None, mean(before) if len(before) == n else None, \
        mean(ly) if len(ly) == n else None
    return {"최근4주평균": r, "직전4주평균": b, "최근4주변화(%)": pct(r, b), "작년같은4주평균": l,
            "작년대비(%)": pct(r, l), "작년최고주": peak, "데이터주수": len(done)}


def require_keys() -> None:
    cid, secret = keys()
    if not (cid and secret):
        sys.exit("[오류] .env 에 NAVER_HUB_CLIENT_ID / NAVER_HUB_CLIENT_SECRET 가 필요합니다 "
                 "(네이버 클라우드 콘솔 → NAVER API HUB → 검색어 트렌드).")


def collect(day_s: str, tg: list[dict], cfg: dict) -> dict:
    """키워드 목록을 조회해 주별 이력에 누적하고 {키워드: 시리즈} 를 돌려준다.
    같은 날 같은 기간이면 저장본을 쓰므로 datalab.py·daily.py 가 하루에 같이 돌아도 API 는 한 번만 부른다."""
    require_keys()
    day = date.fromisoformat(day_s)
    start, end, last_year = window(day, cfg)
    raw_dir = s.DATA / "raw_trend" / day_s
    print(f"[데이터랩] {len(tg)}개 키워드 · 기간 {start} ~ {end} (주 단위, 작년 같은 날짜 {last_year})")
    hist_path = s.DATA / "trend_history.csv"
    done = {(h["수집일"], h["keyword_id"] or h["키워드"], h["주시작일"]) for h in s.read_csv(hist_path)}
    new_rows, out = [], {}
    for i, r in enumerate(tg, 1):
        kw = r["키워드"]
        print(f"  ({i}/{len(tg)}) {kw}")
        try:
            ser = series(fetch_cached(kw, start, end, cfg, raw_dir))
        except StopError as e:
            log_error(f"중단: {e}")
            sys.exit(f"[오류] 데이터랩 {e}")
        out[kw] = ser
        key = r.get("keyword_id") or kw
        for p, v in ser:
            k = (day_s, key, p.isoformat())
            if k in done:
                continue
            done.add(k)
            new_rows.append({"수집일": day_s, "keyword_id": r.get("keyword_id", ""), "키워드": kw, "주시작일": p.isoformat(),
                             "비율": v, "구간": "최근1년" if p >= day - timedelta(days=364) else "작년같은시기이전",
                             "완료주": "Y" if p + timedelta(days=6) <= end else "N(진행 중)"})
    if new_rows:
        is_new = not hist_path.exists()
        with open(hist_path, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=HIST_COLS)
            if is_new:
                w.writeheader()
            w.writerows(new_rows)
    return {"series": out, "added": len(new_rows), "start": start, "end": end, "last_year": last_year}


def run(day_s: str) -> dict:
    full = s.load_config()
    cfg = full["datalab"]
    require_keys()
    tg = targets(day_s, cfg)
    col = collect(day_s, tg, cfg)
    end, last_year = col["end"], col["last_year"]
    summary = []
    for r in tg:
        kw = r["키워드"]
        ser = col["series"].get(kw, [])
        sm = summarize(ser, end, last_year, cfg) if ser else {}
        ok = bool(ser) and sm.get("최근4주평균") is not None
        summary.append({"수집일": day_s, "keyword_id": r.get("keyword_id", ""), "product_id": r.get("product_id", ""),
                        "키워드": kw, **{c: (sm.get(c) if sm.get(c) is not None else UNKNOWN) for c in SUM_COLS[4:11]},
                        "상태": "정상" if ok else UNKNOWN,
                        "참고": "검색 추이는 참고용 — 상품 점수에 미반영" if ok else "데이터랩 값 없음 또는 기간 부족"})

    out_dir = s.REPORTS / "trend"
    out_dir.mkdir(parents=True, exist_ok=True)
    path, n = out_dir / f"{day_s}_추이.csv", 1
    while path.exists():                                     # 덮어쓰지 않음
        n += 1
        path = out_dir / f"{day_s}_추이_v{n}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=SUM_COLS)
        w.writeheader()
        w.writerows(summary)
    return {"targets": len(tg), "added": col["added"], "summary": summary, "path": path}


def main() -> None:
    ap = argparse.ArgumentParser(description="데이터랩 검색 추이 수집")
    ap.add_argument("--date", default=date.today().isoformat())
    args = ap.parse_args()
    res = run(args.date)
    print(f"\n[완료] {res['targets']}개 키워드 · 주별 이력 {res['added']}줄 추가 → data/product_discovery/trend_history.csv")
    def f(v):
        return f"{v:+}%" if isinstance(v, (int, float)) else UNKNOWN

    for x in res["summary"]:
        if x["상태"] == "정상":
            print(f"  {x['키워드']:<14} 최근 4주 {f(x['최근4주변화(%)'])} (직전 대비) · 작년 대비 {f(x['작년대비(%)'])}"
                  f" · 작년 최고 주 {x['작년최고주']}")
        else:
            print(f"  {x['키워드']:<14} 미확인 ({x['참고']})")
    print(f"  요약: {res['path'].relative_to(ROOT)} (참고용, 점수 미반영)")


if __name__ == "__main__":
    main()
