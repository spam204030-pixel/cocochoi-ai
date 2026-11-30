"""MY MIRR 전용 Alembic 실행 환경. DB 주소는 app/mymirr/db.py 가 넘겨준다."""

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.mymirr.models import MirrBase

config = context.config
target_metadata = MirrBase.metadata


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
