"""상품 발굴 — 키워드 수집 (네이버 검색광고 API)

사용법 (cocochoi-ai 폴더에서):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/collect.py

하는 일:
  1. data/product_discovery/input_keywords.csv 의 키워드를 읽는다
  2. 키워드마다 검색광고 API 를 호출한다 (어느 키워드에서 나온 연관 키워드인지 알기 위해 1개씩 호출)
  3. 원본 응답을 data/product_discovery/raw/날짜/ 에 저장한다 (같은 날 다시 실행하면 저장본 사용 → 중복 호출 없음)
  4. 기준 키워드의 핵심 단어(예: 여성장갑 → 장갑)를 포함한 연관 키워드를 검색량 순으로 키워드당 최대 5개 추가 (전체 100개 상한, 설정 파일 값)
  5. 결과를 data/product_discovery/collected_날짜.csv 로 저장한다

- API 인증은 scripts/naver_keyword.py 를 그대로 불러다 쓴다 (그 파일은 수정하지 않음)
- 값을 받지 못한 키워드는 '미확인'으로 남긴다 (임의로 채우지 않음)
- 오류는 logs/product_discovery/errors.log 에 기록한다
"""
import csv
import hashlib
import json
import sys
import time
from datetime import date, datetime
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
import naver_keyword as nk  # noqa: E402  (기존 인증 모듈 재사용)

CONFIG = ROOT / "config" / "product_scoring.yaml"
DATA = ROOT / "data" / "product_discovery"
INPUT = DATA / "input_keywords.csv"
LOGS = ROOT / "logs" / "product_discovery"

COLUMNS = ["키워드", "구분", "기준키워드", "PC검색량", "모바일검색량", "총검색량",
           "모바일클릭률(%)", "경쟁정도", "평균노출광고수", "상태", "조회일"]
UNKNOWN = "미확인"


class AuthError(Exception):
    """키가 틀렸거나 권한이 없음 → 재시도해도 소용없으므로 바로 멈춘다."""


def log_error(msg: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / "errors.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} [collect] {msg}\n")


def load_config() -> dict:
    with open(CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)["collect"]


def norm(kw: str) -> str:
    return kw.replace(" ", "").strip()


def read_input() -> list[str]:
    if not INPUT.exists():
        sys.exit(f"[오류] {INPUT.relative_to(ROOT)} 파일이 없습니다. '키워드' 칸에 후보 키워드를 적어 주세요.")
    with open(INPUT, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if rows and "키워드" not in rows[0]:
        sys.exit("[오류] input_keywords.csv 첫 줄에 '키워드' 칸 이름이 필요합니다.")
    seen, out = set(), []
    for r in rows:
        k = norm(r.get("키워드") or "")
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    if not out:
        sys.exit("[오류] input_keywords.csv 에 키워드가 없습니다.")
    return out


def call_api(hints: list[str], cfg: dict) -> dict:
    """검색광고 API 1회 호출. 일시적 오류는 재시도, 인증 오류는 즉시 중단."""
    last = ""
    for attempt in range(1, cfg["max_retries"] + 1):
        try:
            r = requests.get(
                nk.BASE_URL + nk.URI,
                params={"hintKeywords": ",".join(hints), "showDetail": "1"},
                headers=nk.headers("GET", nk.URI),
                timeout=20,
            )
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code} {r.text[:200]}"
            if r.status_code in (401, 403):
                raise AuthError(last)
            if r.status_code == 400:  # 요청 자체가 잘못됨 (예: 지원하지 않는 키워드) → 재시도 안 함
                break
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
        log_error(f"{','.join(hints)} 시도 {attempt}/{cfg['max_retries']} 실패: {last}")
        if attempt < cfg["max_retries"]:
            time.sleep(cfg["sleep_seconds"] * 2 * attempt)
    raise RuntimeError(last)


def fetch_cached(hints: list[str], cfg: dict, raw_dir: Path) -> dict | None:
    """같은 날 같은 키워드로 받은 원본이 있으면 그걸 쓰고, 없으면 API 호출 후 저장."""
    key = hashlib.md5(",".join(hints).encode("utf-8")).hexdigest()[:10]
    path = raw_dir / f"{hints[0]}_{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        data = call_api(hints, cfg)
    except RuntimeError as e:  # 인증 오류(AuthError)는 여기서 잡지 않고 위로 올려 전체 중단
        print(f"  [건너뜀] {','.join(hints)} — {e}")
        return None
    raw_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    time.sleep(cfg["sleep_seconds"])
    return data


def to_float(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return UNKNOWN


def make_row(item: dict | None, kw: str, kind: str, seed: str, today: str, cfg: dict) -> dict:
    if item is None:
        return {"키워드": kw, "구분": kind, "기준키워드": seed, "PC검색량": UNKNOWN, "모바일검색량": UNKNOWN,
                "총검색량": UNKNOWN, "모바일클릭률(%)": UNKNOWN, "경쟁정도": UNKNOWN,
                "평균노출광고수": UNKNOWN, "상태": UNKNOWN, "조회일": today}

    def vol(v):
        return cfg["less_than_10_as"] if "<" in str(v) else nk.to_int(v)

    pc, mo = vol(item.get("monthlyPcQcCnt", 0)), vol(item.get("monthlyMobileQcCnt", 0))
    return {"키워드": kw, "구분": kind, "기준키워드": seed, "PC검색량": pc, "모바일검색량": mo,
            "총검색량": pc + mo, "모바일클릭률(%)": to_float(item.get("monthlyAveMobileCtr")),
            "경쟁정도": item.get("compIdx") or UNKNOWN, "평균노출광고수": to_float(item.get("plAvgDepth")),
            "상태": "정상", "조회일": today}


def core_word(seed: str, modifiers: list[str]) -> str:
    """기준 키워드에서 꾸밈말을 뺀 핵심 단어 (여성장갑 → 장갑). 다 빠지면 원래 키워드."""
    core = seed
    for m in modifiers:
        core = core.replace(m, "")
    return core or seed


def related_ok(kw: str, seed: str, cfg: dict) -> bool:
    core = core_word(seed, cfg.get("seed_modifiers", []))
    return core in kw and kw != seed and not any(w in kw for w in cfg.get("exclude_words", []))


def collect(seeds: list[str], cfg: dict, today: str) -> list[dict]:
    raw_dir = DATA / "raw" / today
    cap = cfg["max_total_keywords"]
    seeds = seeds[:cap]
    if len(seeds) == cap:
        print(f"  [알림] 입력 키워드가 {cap}개 이상이라 앞의 {cap}개만 사용, 연관 키워드는 추가하지 않습니다.")

    rows, used = [], set(seeds)
    related_by_seed = {}
    for i, seed in enumerate(seeds, 1):
        print(f"  ({i}/{len(seeds)}) {seed}")
        data = fetch_cached([seed], cfg, raw_dir)
        items = {norm(x["relKeyword"]): x for x in (data or {}).get("keywordList", [])}
        rows.append(make_row(items.get(seed), seed, "입력", seed, today, cfg))
        cands = [(k, it) for k, it in items.items() if related_ok(k, seed, cfg)]
        cands.sort(key=lambda x: -make_row(x[1], x[0], "", "", today, cfg)["총검색량"])
        related_by_seed[seed] = cands

    # 입력 키워드 순서대로 연관 키워드를 채운다 (키워드당 최대 N개, 전체 상한)
    for seed in seeds:
        added = 0
        for k, it in related_by_seed[seed]:
            if len(rows) >= cap or added >= cfg["related_per_keyword"]:
                break
            if k in used:
                continue
            used.add(k)
            rows.append(make_row(it, k, "연관", seed, today, cfg))
            added += 1
    return rows


def save(rows: list[dict], today: str) -> Path:
    out = DATA / f"collected_{today}.csv"
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return out


def main() -> None:
    if not (nk.API_KEY and nk.SECRET and nk.CUSTOMER_ID):
        sys.exit("[오류] .env 파일에 NAVER_AD_API_KEY / NAVER_AD_SECRET / NAVER_AD_CUSTOMER_ID 가 필요합니다.")
    cfg = load_config()
    seeds = read_input()
    today = date.today().isoformat()
    print(f"[수집 시작] 입력 키워드 {len(seeds)}개 (출처: 네이버 검색광고 키워드도구, 조회일 {today})")
    try:
        rows = collect(seeds, cfg, today)
    except AuthError as e:
        log_error(f"인증 오류로 중단: {e}")
        sys.exit(f"[오류] API 키 확인 필요 — {e}")
    out = save(rows, today)

    n_in = sum(r["구분"] == "입력" for r in rows)
    n_rel = len(rows) - n_in
    unknown = [r["키워드"] for r in rows if r["상태"] == UNKNOWN]
    print(f"\n[완료] 입력 {n_in}개 + 연관 {n_rel}개 = 전체 {len(rows)}개 → {out.relative_to(ROOT)}")
    if unknown:
        print(f"  ※ 검색량 미확인 {len(unknown)}개: {', '.join(unknown)}")


if __name__ == "__main__":
    main()
