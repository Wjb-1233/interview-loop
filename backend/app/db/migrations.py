from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import engine


BACKEND_ROOT = Path(__file__).resolve().parents[2]


async def assert_database_is_current() -> None:
    # 从 alembic 脚本目录读出代码侧期望的 head 版本集合
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    expected_heads = set(ScriptDirectory.from_config(config).get_heads())
    # 再查数据库里已应用到的版本，用于一致性比对
    try:
        async with engine.connect() as connection:
            current = await connection.scalar(text("SELECT version_num FROM alembic_version"))
    except SQLAlchemyError as exc:
        raise RuntimeError(
            "数据库尚未完成迁移，请先在 backend 目录运行：alembic upgrade head"
        ) from exc
    # 版本对不上直接抛错，避免用旧表结构启动服务
    if current not in expected_heads:
        raise RuntimeError(
            f"数据库迁移版本落后（current={current!r}, expected={sorted(expected_heads)}），"
            "请先运行：alembic upgrade head"
        )
