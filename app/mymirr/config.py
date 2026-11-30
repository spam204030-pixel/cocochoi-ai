"""MY MIRR 설정. factory 설정(.env 읽기, FFmpeg 위치 등)을 물려받고 MY MIRR 전용 값만 더한다.

- 데이터는 storage/mymirr/ 아래에만 저장한다. factory DB(storage/cocochoi.db)는 열지 않는다.
- .env 에 넣을 수 있는 값: MYMIRR_PORT (기본 8100), MY_BLOG_IDS (본인 네이버 블로그 아이디, 쉼표로 구분)
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator

from app.core.settings import Settings


class MyMirrSettings(Settings):
    mymirr_port: int = 8100
    my_blog_ids: str = ""  # 예: "cocochoi2" 또는 "id1,id2"

    @field_validator("my_blog_ids", mode="before")
    @classmethod
    def _none_is_empty(cls, value):
        return "" if value is None else value

    @property
    def blog_ids(self) -> list[str]:
        return [v.strip() for v in self.my_blog_ids.split(",") if v.strip()]

    @property
    def mymirr_dir(self) -> Path:
        return self.storage_dir / "mymirr"

    @property
    def mymirr_db_path(self) -> Path:
        return self.mymirr_dir / "mymirr.db"

    @property
    def mymirr_logs_dir(self) -> Path:
        return self.mymirr_dir / "logs"

    def ensure_mymirr_storage(self) -> None:
        """storage/mymirr/ 와 하위 폴더(사진·음성·영상·로그)를 만든다."""
        for sub in ("", "logs", "images", "audio", "videos", "tmp"):
            (self.mymirr_dir / sub).mkdir(parents=True, exist_ok=True)

    def mymirr_writable(self) -> bool:
        probe = self.mymirr_dir / ".write_test"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return True
        except OSError:
            return False


@lru_cache
def get_mymirr_settings() -> MyMirrSettings:
    return MyMirrSettings()
