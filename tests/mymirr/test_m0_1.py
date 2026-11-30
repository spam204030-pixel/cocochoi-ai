"""작업 M0-1: MY MIRR 전용 DB, 실행 명령, 기본 화면."""

import sqlite3
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.mymirr.config import MyMirrSettings
from app.mymirr.db import TABLES
from app.mymirr.main import create_app

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def mirr_settings(tmp_path):
    return MyMirrSettings(_env_file=None, storage_dir=tmp_path / "storage", my_blog_ids="cocochoi2, other")


@pytest.fixture
def mirr_client(mirr_settings):
    return TestClient(create_app(mirr_settings), raise_server_exceptions=False)


def _tables(db: Path) -> set[str]:
    with sqlite3.connect(db) as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_own_db_created_with_four_tables(mirr_client, mirr_settings):
    db = mirr_settings.mymirr_db_path
    assert db == mirr_settings.storage_dir / "mymirr" / "mymirr.db"
    assert db.exists()
    assert set(TABLES) <= _tables(db)


def test_factory_db_not_touched(mirr_client, mirr_settings):
    # 조건 1: MY MIRR 를 켜도 factory DB(storage/cocochoi.db)는 만들거나 열지 않는다
    assert not (mirr_settings.storage_dir / "cocochoi.db").exists()
    # MY MIRR DB 안에 factory 표가 섞이지 않는다
    assert not {"products", "projects", "assets", "jobs"} & _tables(mirr_settings.mymirr_db_path)


def test_existing_factory_db_unchanged(tmp_path):
    # factory DB가 이미 있어도 MY MIRR 실행 전후로 파일 내용이 그대로다
    storage = tmp_path / "storage"
    storage.mkdir()
    factory_db = storage / "cocochoi.db"
    with sqlite3.connect(factory_db) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO products (name) VALUES ('기존 상품')")
    before = factory_db.read_bytes()
    create_app(MyMirrSettings(_env_file=None, storage_dir=storage))
    assert factory_db.read_bytes() == before


def test_restart_keeps_data(mirr_settings):
    create_app(mirr_settings)
    with sqlite3.connect(mirr_settings.mymirr_db_path) as conn:
        conn.execute(
            "INSERT INTO blog_posts (title, source, fetched_at) VALUES ('시험 글', 'manual', '2026-11-30')"
        )
    create_app(mirr_settings)  # 껐다 다시 켜기
    with sqlite3.connect(mirr_settings.mymirr_db_path) as conn:
        assert conn.execute("SELECT title FROM blog_posts").fetchall() == [("시험 글",)]


def test_health_api(mirr_client):
    body = mirr_client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["checks"]["db"] == "정상"
    assert body["checks"]["storage"] == "정상"
    assert body["checks"]["blog_ids"] == "cocochoi2, other"


def test_home_page(mirr_client):
    res = mirr_client.get("/")
    assert res.status_code == 200
    assert "MY MIRR" in res.text
    assert "프로그램 정상" in res.text
    # 규칙 9: 아직 없는 기능 버튼은 보이지 않는다
    assert "<button" not in res.text and "<form" not in res.text


def test_blog_ids_missing_shows_guide(tmp_path):
    client = TestClient(create_app(MyMirrSettings(_env_file=None, storage_dir=tmp_path / "s")))
    assert "MY_BLOG_IDS" in client.get("/api/health").json()["checks"]["blog_ids"]


def test_unknown_page_korean_error(mirr_client):
    res = mirr_client.get("/없는-화면")
    assert res.status_code == 404
    assert "처음 화면으로" in res.text
    assert mirr_client.get("/api/없음").json()["error"]["code"] == "NOT_FOUND"


def test_run_command_and_port():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["mymirr"] == "app.mymirr.main:run"
    assert scripts["factory"] == "app.main:run"  # 기존 명령 유지
    assert MyMirrSettings(_env_file=None).mymirr_port == 8100


def test_mymirr_does_not_import_factory_app():
    # factory 시작점(app/main.py)을 불러오면 factory DB가 열리므로 금지
    src = (ROOT / "app" / "mymirr" / "main.py").read_text(encoding="utf-8")
    assert "from app.main" not in src and "import app.main" not in src
