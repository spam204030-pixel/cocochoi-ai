"""상품 발굴 — 고유 ID와 조사 이력 관리

사용법 (cocochoi-ai 폴더에서, collect.py 실행 뒤):
    uv run --no-project --with-requirements scripts/product_discovery/requirements.txt python scripts/product_discovery/history.py
    ... history.py --date 2026-12-08     # 특정 날짜 수집 결과만 기록
    ... history.py --all                 # 남아 있는 수집 결과(collected_*.csv)를 날짜 순서대로 모두 기록

ID 두 종류 (서로 섞이지 않게 접두어로 구분):
  - 키워드 ID  K-0001 : 검색어 하나 (띄어쓰기 뺀 글자 기준). 한 번 붙으면 바뀌지 않는다.
  - 상품 ID    P-0001 : 사입을 검토하는 상품 후보. 입력 키워드마다 처음 한 번 만들어진다.
                        상품명은 products.csv 에서 자유롭게 바꿔도 되고, 연결은 키워드 ID로 하므로 상품 ID는 유지된다.

파일:
  data/product_discovery/keywords.csv  키워드 ID 목록
  data/product_discovery/products.csv  상품 ID 목록 (상품명·연결 키워드 ID)
  data/product_discovery/history.csv   조사 날짜별 검색량 이력 (추가만 함, 지난 줄은 고치지 않음)

원칙:
  - 검색량을 받지 못한 키워드는 0이 아니라 '미확인'으로 기록
  - 같은 날짜·같은 키워드는 한 번만 기록 (다시 실행해도 중복 없음)
  - 증감률은 그 키워드의 바로 앞 '정상' 조사와 비교. 앞 조사가 없거나 이번 값이 미확인이면 '비교 불가'
  - 사입·상품 등록 기능 없음
"""
import argparse
import csv
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DATA = ROOT / "data" / "product_discovery"
UNKNOWN = "미확인"
NO_COMPARE = "비교 불가"

KEYWORD_COLS = ["keyword_id", "키워드", "최초조사일"]
PRODUCT_COLS = ["product_id", "상품명", "대표키워드ID", "연결키워드ID", "생성일", "메모"]
HISTORY_COLS = ["조사일", "keyword_id", "키워드", "product_id", "구분", "총검색량", "PC검색량", "모바일검색량",
                "경쟁정도", "모바일클릭률(%)", "상태", "이전조사일", "이전총검색량", "증감률(%)"]


def paths():
    return DATA / "keywords.csv", DATA / "products.csv", DATA / "history.csv"


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    """목록 파일(keywords/products)용: 임시 파일에 쓴 뒤 바꿔 끼워 중간에 꺼져도 원본이 깨지지 않게 한다."""
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def append_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    """이력 파일용: 뒤에 붙이기만 한다."""
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        if new:
            w.writeheader()
        w.writerows(rows)


def next_id(prefix: str, existing: list[str]) -> str:
    nums = [int(m.group(1)) for x in existing if (m := re.fullmatch(rf"{prefix}-(\d+)", x or ""))]
    return f"{prefix}-{(max(nums) + 1 if nums else 1):04d}"


def norm(kw: str) -> str:
    return (kw or "").replace(" ", "").strip()


def is_number(v) -> bool:
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def record(collected_path: Path, day: str) -> dict:
    kw_path, pr_path, hi_path = paths()
    keywords, products, history = read_csv(kw_path), read_csv(pr_path), read_csv(hi_path)
    rows = read_csv(collected_path)

    # 1) 키워드 ID: 이미 있으면 그대로, 없으면 새로
    kid = {norm(k["키워드"]): k["keyword_id"] for k in keywords}
    new_kw = 0
    for r in rows:
        k = norm(r["키워드"])
        if k and k not in kid:
            kid[k] = next_id("K", [x["keyword_id"] for x in keywords])
            keywords.append({"keyword_id": kid[k], "키워드": k, "최초조사일": day})
            new_kw += 1

    # 2) 상품 ID: 입력 키워드가 아직 어느 상품에도 연결되지 않았으면 상품을 하나 만든다.
    #    연관 키워드는 기준 키워드의 상품에 연결한다. 연결은 키워드 ID로 하므로 상품명 변경과 무관.
    def linked(p):
        return set(filter(None, p["연결키워드ID"].split(";")))

    owner = {k: p["product_id"] for p in products for k in linked(p)}
    new_pr = 0
    for r in rows:
        if r.get("구분") == "입력":
            k = kid[norm(r["키워드"])]
            if k not in owner:
                pid = next_id("P", [p["product_id"] for p in products])
                products.append({"product_id": pid, "상품명": norm(r["키워드"]), "대표키워드ID": k,
                                 "연결키워드ID": k, "생성일": day, "메모": ""})
                owner[k] = pid
                new_pr += 1
    by_pid = {p["product_id"]: p for p in products}
    for r in rows:
        k = kid[norm(r["키워드"])]
        seed_k = kid.get(norm(r.get("기준키워드", "")))
        if k not in owner and seed_k in owner:
            p = by_pid[owner[seed_k]]
            p["연결키워드ID"] = ";".join(sorted(linked(p) | {k}))
            owner[k] = p["product_id"]

    # 3) 이력: 같은 날짜·같은 키워드 ID는 건너뜀. 증감률은 앞선 '정상' 조사와 비교.
    done = {(h["조사일"], h["keyword_id"]) for h in history}
    new_hist, skipped = [], 0
    for r in rows:
        k = kid[norm(r["키워드"])]
        if (day, k) in done:
            skipped += 1
            continue
        ok = r.get("상태") == "정상" and is_number(r.get("총검색량"))
        prev = [h for h in history if h["keyword_id"] == k and h["조사일"] < day
                and h["상태"] == "정상" and is_number(h["총검색량"])]
        prev = max(prev, key=lambda h: h["조사일"]) if prev else None
        if ok and prev and float(prev["총검색량"]) > 0:
            change = round((float(r["총검색량"]) - float(prev["총검색량"])) / float(prev["총검색량"]) * 100, 1)
        else:
            change = NO_COMPARE

        def val(name):
            v = r.get(name, "")
            return v if v not in ("", None) else UNKNOWN

        new_hist.append({
            "조사일": day, "keyword_id": k, "키워드": norm(r["키워드"]), "product_id": owner.get(k, ""),
            "구분": r.get("구분", ""), "총검색량": val("총검색량"), "PC검색량": val("PC검색량"),
            "모바일검색량": val("모바일검색량"), "경쟁정도": val("경쟁정도"), "모바일클릭률(%)": val("모바일클릭률(%)"),
            "상태": r.get("상태") or UNKNOWN,
            "이전조사일": prev["조사일"] if prev else NO_COMPARE,
            "이전총검색량": prev["총검색량"] if prev else NO_COMPARE,
            "증감률(%)": change,
        })
        done.add((day, k))

    write_csv(kw_path, KEYWORD_COLS, keywords)
    write_csv(pr_path, PRODUCT_COLS, products)
    if new_hist:
        append_csv(hi_path, HISTORY_COLS, new_hist)
    return {"new_keywords": new_kw, "new_products": new_pr, "added": len(new_hist), "skipped": skipped}


def main() -> None:
    ap = argparse.ArgumentParser(description="상품 발굴 조사 이력 기록")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--date", help="기록할 수집 날짜 (YYYY-MM-DD), 기본은 오늘")
    g.add_argument("--all", action="store_true", help="남아 있는 수집 결과를 날짜 순서대로 모두 기록")
    args = ap.parse_args()

    if args.all:
        files = sorted(DATA.glob("collected_*.csv"))
    else:
        day = args.date or date.today().isoformat()
        files = [DATA / f"collected_{day}.csv"]
    files = [f for f in files if f.exists()]
    if not files:
        sys.exit("[오류] 기록할 수집 결과(collected_날짜.csv)가 없습니다. 먼저 collect.py 를 실행하세요.")

    for f in files:
        day = f.stem.replace("collected_", "")
        s = record(f, day)
        print(f"[{day}] 이력 {s['added']}줄 추가, 이미 있어서 건너뜀 {s['skipped']}줄 "
              f"(새 키워드 ID {s['new_keywords']}개, 새 상품 ID {s['new_products']}개)")
    print("→ data/product_discovery/history.csv, keywords.csv, products.csv")


if __name__ == "__main__":
    main()
