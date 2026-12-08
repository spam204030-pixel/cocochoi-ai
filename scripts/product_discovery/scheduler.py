"""2단계 작업 2-4 — 예약 실행 관리 (Windows 작업 스케줄러가 매일 08:00 와 로그온 때 'auto' 로 부름)

사용법 (cocochoi-ai 폴더에서):
    ... python scripts/product_discovery/scheduler.py auto      # 예약 실행용: 오늘 해야 할 작업만 골라서 실행
    ... python scripts/product_discovery/scheduler.py 상태      # 오늘 작업 상태·최근 실행 기록·잠금 상태

작업 (한 번에 하나씩, 순서대로):
  1. 주간 상품 발굴   (월요일, 그 주에 아직 성공 못 했으면 그 주 안에서 보완)  run.py 1차 → weekly.py
  2. 검색 추이·판매 기간 (주간 작업 성공 뒤)                              datalab.py → season.py
  3. 일일 점검        (매일)                                              daily.py
  → 월요일엔 1·2 다음에 3 을 돌리므로 겹치지 않고, 데이터랩은 같은 날 저장본을 함께 써서 API 를 한 번만 부른다

안전장치:
  · 08:00 전에는 실행하지 않음 (로그온이 일러도 기다림)
  · 같은 날(주간은 같은 주) 이미 성공한 작업은 다시 하지 않음
  · 다른 실행이 돌고 있으면(잠금 파일) 실행하지 않음. 2시간 넘은 잠금은 비정상 종료로 보고 정리
  · 실패하면 단계·오류를 기록하고, 같은 날 최대 2번(처음 + 재시도 1번)까지만 시도 — 무한 재시도 없음
  · 예정보다 30분 넘게 늦게 시작하면 '보완 실행'으로 기록 (PC 가 꺼져 있었거나 절전이었던 경우)
  · 대표 입력 파일·보고서·이력은 이 파일이 직접 건드리지 않음 (각 단계 스크립트의 규칙 그대로)
  · 자동 사입·자동 상품 등록 없음

실행 기록: logs/product_discovery/run_history.csv (뒤에 붙이기만)
"""
import argparse
import csv
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CONFIG = ROOT / "config" / "product_scoring.yaml"
DATA = ROOT / "data" / "product_discovery"
REPORTS = ROOT / "reports" / "product_discovery"
LOGS = ROOT / "logs" / "product_discovery"

LOG_COLS = ["실행예정시간", "실제실행시간", "종료시간", "작업", "대상일", "결과", "재실행여부", "처리키워드수",
            "API호출수", "실패시도수", "실패단계", "오류내용", "보고서"]
JOB_WEEKLY, JOB_TREND, JOB_DAILY = "주간 상품 발굴", "검색 추이·판매 기간", "일일 점검"
AUTH_HINTS = ("키 확인 필요", "HTTP 401", "HTTP 403", ".env 에 NAVER", ".env 파일에 NAVER")


# ------------------------------------------------------------------ 바꿔 끼울 수 있는 부분 (검사용)
def _run_step(args: list[str]) -> tuple[int, str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def _notify(title: str, body: str, path: str | None = None) -> None:
    """Windows 알림 (PowerShell 기본 기능, 설치 필요 없음). 윈도우가 아니면 화면에만 출력."""
    print(f"[알림] {title} — {body}")
    if os.name != "nt":
        return
    from xml.sax.saxutils import escape
    launch = f' activationType="protocol" launch="{escape(Path(path).resolve().as_uri())}"' if path else ""
    xml = (f'<toast{launch}><visual><binding template="ToastGeneric"><text>{escape(title)}</text>'
           f'<text>{escape(body)}</text></binding></visual></toast>')
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
          "$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml($env:CC_TOAST_XML);"
          "$t = New-Object Windows.UI.Notifications.ToastNotification $x;"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
          "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)")
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", ps],
                       env={**os.environ, "CC_TOAST_XML": xml}, timeout=30, capture_output=True)
    except Exception as e:  # 알림 실패가 작업 실패가 되지 않게
        print(f"  (알림 표시 실패: {e})")


RUN_STEP = _run_step
NOTIFY = _notify
_OFFSET = timedelta(0)        # 검사에서 가짜 시각을 줄 때의 차이 (실제 실행에서는 0)


def clock() -> datetime:
    return datetime.now() + _OFFSET


# ------------------------------------------------------------------ 기록·잠금
def load_cfg() -> dict:
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)["scheduler"]


def read_log() -> list[dict]:
    p = LOGS / "run_history.csv"
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write_log(row: dict) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    p = LOGS / "run_history.csv"
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=LOG_COLS)
        if new:
            w.writeheader()
        w.writerow({c: row.get(c, "") for c in LOG_COLS})


def acquire_lock(now: datetime, cfg: dict) -> bool:
    LOGS.mkdir(parents=True, exist_ok=True)
    lock = LOGS / "scheduler.lock"
    if lock.exists():
        try:
            since = datetime.fromisoformat(lock.read_text(encoding="utf-8").strip())
        except ValueError:
            since = now - timedelta(days=1)
        if now - since < timedelta(minutes=cfg["lock_stale_minutes"]):
            return False
        print(f"  오래된 잠금 정리 ({since:%Y-%m-%d %H:%M} 시작 — 비정상 종료로 판단)")
    lock.write_text(now.isoformat(), encoding="utf-8")
    return True


def release_lock() -> None:
    (LOGS / "scheduler.lock").unlink(missing_ok=True)


# ------------------------------------------------------------------ 계획
def run_time(d: date, cfg: dict) -> datetime:
    h, m = map(int, cfg["run_time"].split(":"))
    return datetime(d.year, d.month, d.day, h, m)


def week_monday(d: date, cfg: dict) -> date:
    return d - timedelta(days=(d.weekday() - cfg["weekly_weekday"]) % 7)


def attempts(log: list[dict], job: str, target: str) -> tuple[bool, int, bool]:
    """(성공했나, 실패 횟수, 시도 한도 중단을 이미 기록했나)"""
    rows = [r for r in log if r["작업"] == job and r["대상일"] == target]
    return (any(r["결과"] == "성공" for r in rows), sum(r["결과"] == "실패" for r in rows),
            any(r["결과"] == "중단" for r in rows))


def count_files(*dirs: Path) -> int:
    return sum(1 for d in dirs if d.exists() for p in d.rglob("*.json"))


def error_lines() -> int:
    p = LOGS / "errors.log"
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def run_job(job: str, target: str, steps: list[list[str]], now: datetime, expected: datetime,
            kind: str, keywords_fn) -> dict:
    started = clock()                    # 작업마다 실제 시작 시각
    api0, err0 = count_files(DATA / "raw", DATA / "raw_trend"), error_lines()
    out_all, failed, rc = "", "", 0
    for args in steps:
        rc, out = RUN_STEP(args)
        out_all += out + "\n"
        if rc != 0:
            failed = Path(args[0]).name + (" " + args[1] if len(args) > 1 and not args[1].startswith("--") else "")
            break
    err = ""
    if failed:
        lines = [x.strip() for x in out_all.splitlines() if x.strip()]
        marked = [x for x in lines if x.startswith("[실패]") or x.startswith("[오류]")]
        err = (marked[-1] if marked else (lines[-1] if lines else f"종료 코드 {rc}"))[:300]
    rep = re.findall(r"보고서: (\S+)", out_all)
    row = {"실행예정시간": f"{expected:%Y-%m-%d %H:%M}", "실제실행시간": f"{started:%Y-%m-%d %H:%M:%S}",
           "종료시간": f"{clock():%Y-%m-%d %H:%M:%S}", "작업": job, "대상일": target,
           "결과": "실패" if failed else "성공", "재실행여부": kind, "처리키워드수": keywords_fn(out_all),
           "API호출수": count_files(DATA / "raw", DATA / "raw_trend") - api0, "실패시도수": error_lines() - err0,
           "실패단계": failed, "오류내용": err, "보고서": rep[-1] if rep else ""}
    write_log(row)
    return {**row, "output": out_all}


def auto(now: datetime | None = None) -> dict:
    global _OFFSET
    _OFFSET = (now - datetime.now()) if now else timedelta(0)
    now = now or datetime.now()
    cfg = load_cfg()
    today = now.date()
    if now < run_time(today, cfg):
        print(f"[예약 실행] 아직 실행 시각({cfg['run_time']}) 전이라 기다립니다.")
        return {"status": "시각 전"}
    if not acquire_lock(now, cfg):
        print("[예약 실행] 다른 실행이 진행 중이라 이번에는 건너뜁니다.")
        return {"status": "실행 중"}
    try:
        return _auto(now, cfg, today)
    finally:
        release_lock()


def _due(job: str, target: str, expected: datetime, now: datetime, cfg: dict) -> str | None:
    """실행해야 하면 재실행여부 문자열, 아니면 None. 시도 한도에 처음 닿으면 알림·기록."""
    done, fails, stopped = attempts(read_log(), job, target)
    if done:
        return None
    if fails >= cfg["max_attempts"]:
        if not stopped:
            write_log({"실행예정시간": f"{expected:%Y-%m-%d %H:%M}", "실제실행시간": f"{now:%Y-%m-%d %H:%M:%S}",
                       "작업": job, "대상일": target, "결과": "중단",
                       "오류내용": f"{fails}번 실패 — 자동 재시도 중단, 수동 확인 필요"})
            NOTIFY("자동 재시도 중단", f"{job}: {fails}번 실패 — 수동 확인 필요 (logs/product_discovery/run_history.csv)")
        return None
    if fails:
        return f"재시도({fails + 1}회차)"
    return "보완 실행" if now - expected > timedelta(minutes=cfg["late_minutes"]) else "정상"


def _auto(now: datetime, cfg: dict, today: date) -> dict:
    py = HERE
    ran = []
    monday = week_monday(today, cfg)
    w_expected = run_time(monday, cfg)

    # 1) 주간 상품 발굴 (그 주 월요일 기준, 같은 주 안에서만 보완)
    kind = _due(JOB_WEEKLY, monday.isoformat(), w_expected, now, cfg)
    if kind:
        d = today.isoformat()
        r = run_job(JOB_WEEKLY, monday.isoformat(), [[str(py / "run.py"), "1차"], [str(py / "weekly.py"), "--date", d]],
                    now, w_expected, kind, lambda o: _collected_count(d))
        ran.append(r)
        _after(r)

    # 2) 검색 추이·판매 기간 (그 주 주간 작업이 성공한 날짜 기준)
    log = read_log()
    w_ok = [x for x in log if x["작업"] == JOB_WEEKLY and x["대상일"] == monday.isoformat() and x["결과"] == "성공"]
    kind = _due(JOB_TREND, monday.isoformat(), w_expected, now, cfg)
    if kind and not w_ok:
        done, _, _ = attempts(log, JOB_TREND, monday.isoformat())
        if not any(x["작업"] == JOB_TREND and x["대상일"] == monday.isoformat() and x["결과"] == "건너뜀"
                   and x["실제실행시간"][:10] == today.isoformat() for x in log):
            write_log({"실행예정시간": f"{w_expected:%Y-%m-%d %H:%M}", "실제실행시간": f"{now:%Y-%m-%d %H:%M:%S}",
                       "작업": JOB_TREND, "대상일": monday.isoformat(), "결과": "건너뜀",
                       "오류내용": "선행 작업(주간 상품 발굴) 미완료"})
    elif kind:
        first_day = w_ok[-1]["실제실행시간"][:10]
        r = run_job(JOB_TREND, monday.isoformat(), [[str(py / "datalab.py"), "--date", first_day],
                                                     [str(py / "season.py"), "--date", first_day]],
                    now, w_expected, kind, lambda o: count_files(DATA / "raw_trend" / first_day))
        ran.append(r)
        _after(r)

    # 3) 일일 점검 (매일)
    d_expected = run_time(today, cfg)
    kind = _due(JOB_DAILY, today.isoformat(), d_expected, now, cfg)
    if kind:
        r = run_job(JOB_DAILY, today.isoformat(), [[str(py / "daily.py"), "--date", today.isoformat()]],
                    now, d_expected, kind, _daily_count)
        ran.append(r)
        _after(r)
    if not ran:
        print("[예약 실행] 오늘 할 작업이 없습니다 (이미 완료했거나 재시도 한도에 닿음).")
    return {"status": "완료", "ran": ran}


def _collected_count(d: str) -> int | str:
    p = DATA / f"collected_{d}.csv"
    if not p.exists():
        return ""
    with open(p, encoding="utf-8-sig") as f:
        return max(sum(1 for _ in f) - 1, 0)


def _daily_count(out: str) -> int | str:
    m = re.search(r"점검 대상 (\d+)개", out)
    return int(m.group(1)) if m else ""


def _after(r: dict) -> None:
    """작업 결과별 알림."""
    if r["결과"] == "실패":
        if any(h in r["오류내용"] or h in r["output"] for h in AUTH_HINTS):
            NOTIFY("API 인증 오류", f"{r['작업']}: 키를 확인해 주세요 — {r['오류내용'][:120]}")
        else:
            NOTIFY(f"실행 실패 — {r['작업']}", f"{r['실패단계']}: {r['오류내용'][:120]}")
        return
    if r["작업"] == JOB_WEEKLY:
        NOTIFY("주간 보고서 생성 완료", "상품 1차 평가와 주간 보고서가 준비됐습니다.", r["보고서"] or None)
    elif r["작업"] == JOB_DAILY:
        ups = re.findall(r"급상승 (\S+)\s+([+-][\d.]+%)", r["output"])
        downs = re.findall(r"급하락 (\S+)\s+([+-][\d.]+%)", r["output"])
        body = (f"급상승 {len(ups)}개 · 급하락 {len(downs)}개 (검색 관심도 변화)" if ups or downs
                else "오늘은 특이한 검색 추이 변화가 없습니다")
        NOTIFY("일일 점검 완료", body, r["보고서"] or None)
        if ups:
            NOTIFY("급상승 키워드 발견", ", ".join(f"{k} {v}" for k, v in ups[:5]), r["보고서"] or None)
        if downs:
            NOTIFY("급하락 키워드 발견", ", ".join(f"{k} {v}" for k, v in downs[:5]), r["보고서"] or None)


# ------------------------------------------------------------------ 상태
def status_text(now: datetime | None = None) -> str:
    now = now or datetime.now()
    cfg = load_cfg()
    today = now.date()
    monday = week_monday(today, cfg)
    log = read_log()
    L = [f"[예약 실행 상태 — {now:%Y-%m-%d %H:%M}]  매일 {cfg['run_time']} · 주간 작업은 월요일"]
    for job, target in [(JOB_WEEKLY, monday.isoformat()), (JOB_TREND, monday.isoformat()), (JOB_DAILY, today.isoformat())]:
        rows = [r for r in log if r["작업"] == job and r["대상일"] == target]
        last = rows[-1] if rows else None
        L.append(f"  {job:<12} 대상 {target}: " + (f"{last['결과']} ({last['실제실행시간']}) {last['오류내용']}".rstrip()
                                                   if last else "아직 실행 안 함"))
    lock = LOGS / "scheduler.lock"
    L.append("  잠금: " + (f"있음 ({lock.read_text(encoding='utf-8').strip()} 시작)" if lock.exists() else "없음"))
    L.append("  최근 실행 기록:")
    for r in log[-8:]:
        L.append(f"    {r['실제실행시간']} {r['작업']} {r['결과']} {r['재실행여부']} 키워드 {r['처리키워드수']} "
                 f"API {r['API호출수']} {r['오류내용']}".rstrip())
    if not log:
        L.append("    (기록 없음)")
    return "\n".join(L)


def main() -> None:
    for s_ in (sys.stdout, sys.stderr):
        try:
            s_.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="상품 발굴 예약 실행")
    ap.add_argument("mode", choices=["auto", "상태"])
    a = ap.parse_args()
    if a.mode == "상태":
        print(status_text())
        return
    res = auto()
    sys.exit(1 if any(r["결과"] == "실패" for r in res.get("ran", [])) else 0)


if __name__ == "__main__":
    main()
