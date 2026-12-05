from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.core.config import settings
from app.core.responses import ok
from app.db.base import session_factory
from app.infrastructure.llm import llm_gateway
from app.infrastructure.rate_limit import rate_limiter

router = APIRouter(tags=["系统状态"])


@router.get("/health")
async def health() -> dict:
    return ok({"status": "ok"})


@router.get("/ready")
async def ready(response: Response) -> dict:
    database = "ok"
    try:
        # 用独立会话跑一条最小查询探活，不经过业务逻辑
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        # 探活本身绝不抛出：任一依赖失败只降级上报，避免健康检查把实例打挂
        database = "error"
    # LLM 网关自报状态，模型降级或不可用时这里会是非 ok
    llm = await llm_gateway.health_status()
    # 三项依赖汇总；未启用 redis 时限流标记为 disabled 而非错误
    checks = {
        "database": database,
        "rateLimit": rate_limiter.mode if settings.redis_enabled else "disabled",
        "llm": llm,
    }
    # 数据库是硬门槛
    required_checks_ok = database == "ok"
    if settings.environment == "production":
        # 生产环境额外要求限流走 redis 且模型可用，才算真正就绪
        required_checks_ok = required_checks_ok and all(
            (
                checks["rateLimit"] == "redis",
                checks["llm"] == "ok",
            )
        )
    readiness = "ok" if required_checks_ok else "degraded"
    if readiness != "ok":
        # 返回 503 让负载均衡摘除实例，而不是 200 带降级标记交给调用方自行判断
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ok(
        {
            "status": readiness,
            "checks": checks,
        }
    )

