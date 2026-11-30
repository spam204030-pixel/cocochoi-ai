"""MY MIRR 전용 DB 표 (storage/mymirr/mymirr.db). factory 표(app/core/models.py)와 완전히 분리.

설계서 §6. 표 구조는 app/mymirr/migrations 변경 기록으로만 만든다.
"""

from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class MirrBase(DeclarativeBase):
    """factory 의 Base 와 다른 별도 묶음 (같은 DB에 섞이지 않게)."""


class BlogPost(MirrBase):
    """가져온 블로그 글 1개 (RSS 또는 직접 넣기)."""

    __tablename__ = "blog_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str | None] = mapped_column(String(1000))
    blog_id: Mapped[str | None] = mapped_column(String(100))
    log_no: Mapped[str | None] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    body_json: Mapped[list | None] = mapped_column(JSON)  # 문단 목록 [{"text":..., "use": true}]
    source: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)  # rss / manual
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PostImage(MirrBase):
    """글의 사진. 파일은 storage/mymirr/images/ 에, DB에는 경로만."""

    __tablename__ = "post_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("blog_posts.id", ondelete="CASCADE"), index=True)
    order_no: Mapped[int] = mapped_column(Integer, nullable=False)  # 글에 나온 순서 / 대표가 바꾼 순서
    selected: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    path: Mapped[str] = mapped_column(String(1000), nullable=False)  # storage/mymirr 기준 상대 경로
    source_url: Mapped[str | None] = mapped_column(String(1000))  # 원본 사진 주소 (업로드면 비움)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    file_hash: Mapped[str | None] = mapped_column(String(64), index=True)


class Video(MirrBase):
    """영상 1개의 설정과 상태."""

    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("blog_posts.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(20), default="original", nullable=False)  # original / ai
    ratio: Mapped[str] = mapped_column(String(10), default="9:16", nullable=False)
    target_sec: Mapped[int | None] = mapped_column(Integer)  # None = 제한 없음
    voice_provider: Mapped[str | None] = mapped_column(String(40))  # edge_tts / own_voice / ...
    voice_id: Mapped[str | None] = mapped_column(String(100))
    speed: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    subtitle_style: Mapped[str] = mapped_column(String(30), default="basic", nullable=False)
    bgm_path: Mapped[str | None] = mapped_column(String(1000))
    bgm_volume: Mapped[float] = mapped_column(Float, default=0.15, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    preview_path: Mapped[str | None] = mapped_column(String(1000))
    final_path: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class VideoScene(MirrBase):
    """장면 1개 = 문장 + 사진. 시간(audio_sec)은 실제 음성 길이로 코드가 잰다."""

    __tablename__ = "video_scenes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    order_no: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    image_ids: Mapped[list | None] = mapped_column(JSON)  # post_images.id 목록
    audio_path: Mapped[str | None] = mapped_column(String(1000))
    audio_sec: Mapped[float | None] = mapped_column(Float)
    subtitle_json: Mapped[list | None] = mapped_column(JSON)
    dirty: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)  # 다시 만들 대상
