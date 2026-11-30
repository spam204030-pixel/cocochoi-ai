"""MY MIRR 전용 DB 연결 (storage/mymirr/mymirr.db). factory DB 는 열지 않는다."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker

from app.core.db import make_engine  # SQLite 설정(외래키·WAL)은 factory 와 같은 방식 재사용

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
TABLES = ("blog_posts", "post_images", "videos", "video_scenes")


class MirrDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.url = f"sqlite:///{db_path.as_posix()}"
        self.engine = make_engine(self.url)
        self.session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def init(self) -> None:
        """DB 파일을 만들고 최신 구조로 맞춘다. 기존 데이터는 지우지 않는다."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", self.url)
        command.upgrade(cfg, "head")

    def is_ok(self) -> bool:
        try:
            names = set(inspect(self.engine).get_table_names())
            return all(t in names for t in TABLES)
        except Exception:
            return False
