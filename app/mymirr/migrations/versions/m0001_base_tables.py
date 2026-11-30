"""MY MIRR 기본 표 4개 (작업 M0-1)

Revision ID: m0001
Revises:
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "m0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "blog_posts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("url", sa.String(1000)),
        sa.Column("blog_id", sa.String(100)),
        sa.Column("log_no", sa.String(40)),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("body_json", sa.JSON()),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "post_images",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "post_id", sa.Integer(), sa.ForeignKey("blog_posts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("order_no", sa.Integer(), nullable=False),
        sa.Column("selected", sa.Boolean(), nullable=False),
        sa.Column("path", sa.String(1000), nullable=False),
        sa.Column("source_url", sa.String(1000)),
        sa.Column("width", sa.Integer()),
        sa.Column("height", sa.Integer()),
        sa.Column("file_hash", sa.String(64)),
    )
    op.create_index("ix_post_images_post_id", "post_images", ["post_id"])
    op.create_index("ix_post_images_file_hash", "post_images", ["file_hash"])
    op.create_table(
        "videos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "post_id", sa.Integer(), sa.ForeignKey("blog_posts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("ratio", sa.String(10), nullable=False),
        sa.Column("target_sec", sa.Integer()),
        sa.Column("voice_provider", sa.String(40)),
        sa.Column("voice_id", sa.String(100)),
        sa.Column("speed", sa.Float(), nullable=False),
        sa.Column("subtitle_style", sa.String(30), nullable=False),
        sa.Column("bgm_path", sa.String(1000)),
        sa.Column("bgm_volume", sa.Float(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("preview_path", sa.String(1000)),
        sa.Column("final_path", sa.String(1000)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_videos_post_id", "videos", ["post_id"])
    op.create_table(
        "video_scenes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("video_id", sa.Integer(), sa.ForeignKey("videos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_no", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("image_ids", sa.JSON()),
        sa.Column("audio_path", sa.String(1000)),
        sa.Column("audio_sec", sa.Float()),
        sa.Column("subtitle_json", sa.JSON()),
        sa.Column("dirty", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_video_scenes_video_id", "video_scenes", ["video_id"])


def downgrade() -> None:
    raise RuntimeError("기본 표를 지우는 되돌리기는 막아 두었습니다 (데이터 보호).")
