"""管理台操作留痕。

中间件在请求成功后调用，独立开会话写入；写失败只记日志，绝不影响业务请求。
"""

from __future__ import annotations

import logging

from app.db.base import session_factory
from app.db.models import AuditLog

logger = logging.getLogger(__name__)

# 只有写操作需要留痕：读操作量大且没有审计价值
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


async def record(
    *,
    actor_id: str | None,
    actor_email: str | None,
    method: str,
    route: str,
    status: int,
    target_id: str | None,
    ip: str | None,
    request_id: str | None,
) -> None:
    # 独立会话写入：审计不能与业务共享事务，否则业务回滚会把日志一起丢掉
    try:
        async with session_factory() as session:
            session.add(
                AuditLog(
                    actor_id=actor_id,
                    actor_email=actor_email,
                    method=method,
                    # 路由截断到列宽，超长路径不会写库失败
                    route=route[:160],
                    status=status,
                    # 空字符串归一成 NULL，便于按「无目标/无 IP」统计
                    target_id=(target_id or None),
                    ip=(ip or None),
                    request_id=request_id,
                )
            )
            await session.commit()
    # 留痕失败只记日志：审计绝不能反过来拖垮业务请求
    except Exception as exc:  # noqa: BLE001
        logger.warning("audit.write_failed error_type=%s", type(exc).__name__)
