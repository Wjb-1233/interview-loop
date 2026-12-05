from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


class Base(DeclarativeBase):
    pass


# pool_pre_ping 先探活再借出：避免把连接池里的死连接交给请求
engine_options: dict[str, object] = {"pool_pre_ping": True}
# SQLite 没有连接池参数，只在 MySQL 这类真实池上设置
if not settings.database_url.startswith("sqlite"):
    engine_options.update(
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_recycle=settings.db_pool_recycle_seconds,
    )

# 全进程一个异步引擎，连接池由 SQLAlchemy 统一管理
engine = create_async_engine(settings.database_url, **engine_options)
# expire_on_commit=False：提交后对象属性仍可读，避免异步下触发隐式懒加载报错
session_factory = async_sessionmaker(engine, expire_on_commit=False)


# SQLite 默认不校验外键，这里按方言挂连接钩子，让级联删除与约束真正生效
if engine.dialect.name == "sqlite":

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _record) -> None:
        """SQLite 默认不校验外键：模型里 27 个 ondelete=CASCADE 只在 MySQL 上生效。"""
        cursor = dbapi_connection.cursor()
        # 每条新建连接都执行一次，PRAGMA 只对当前连接有效
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


async def get_session() -> AsyncIterator[AsyncSession]:
    # 请求级依赖：请求结束自动关闭会话；不自动提交，事务边界交给业务代码
    async with session_factory() as session:
        yield session



async def warmup_pool() -> None:
    """预热连接池，避免首批并发请求分担建连耗时。"""
    # SQLite 单文件没有连接池，无需预热
    if settings.database_url.startswith("sqlite"):
        return
    connections = []
    try:
        # 按池大小建满连接后立刻归还，把建连耗时前移到启动阶段
        for _ in range(max(1, settings.db_pool_size)):
            connections.append(await engine.connect())
    # 预热失败不影响启动：首个请求再懒建连即可
    except Exception:  # noqa: BLE001 - 预热失败不影响启动
        pass
    finally:
        # 全部归还连接池，连接对象本身不持有
        for connection in connections:
            await connection.close()
