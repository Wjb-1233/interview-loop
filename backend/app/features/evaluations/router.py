from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.responses import ok
from app.core.security import CurrentUser
from app.db.base import get_session
from app.features.evaluations.comparison_view import build_comparison
from app.features.evaluations.service import evaluate_session, get_evaluation

# 评分路由统一前缀，OpenAPI 文档里归到「智能评分」分组。
router = APIRouter(prefix="/evaluations", tags=["智能评分"])
# 每个请求注入独立会话，事务边界交给依赖结束时的提交/回滚。
DbSession = Annotated[AsyncSession, Depends(get_session)]


# 生成评分：幂等入口，重复调用由服务层按报告状态与 force 决定是复用还是重建。
@router.post("/{session_id}", status_code=201)
async def evaluate(
    session_id: str, user: CurrentUser, session: DbSession, force: bool = False
) -> dict:
    """生成评分；force=true 可修复降级、待重评及证据不足的报告。"""
    # 服务层负责所有权校验、证据校验与降级判定，路由只做参数透传。
    result = await evaluate_session(session, user.id, session_id, force=force)
    # 按别名序列化，保证对外字段名稳定。
    return ok(result.model_dump(by_alias=True))


@router.get("/{session_id}")
# 只读接口：返回已存报告，不触发重新评分。
async def get_one(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    # 读路径同样校验归属，避免越权读到他人报告。
    result = await get_evaluation(session, user.id, session_id)
    return ok(result.model_dump(by_alias=True))


@router.get("/{session_id}/comparison")
async def compare_with_previous(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    """两次训练的对比：同场景比四维与逐轮，不同场景只比通用指标。"""
    # 对比逻辑（同场景/跨场景分流）在 comparison_view 内实现，这里只包一层响应。
    return ok(await build_comparison(session, user.id, session_id))

