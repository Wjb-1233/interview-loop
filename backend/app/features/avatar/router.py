"""面试官数字人视频：只下发短时令牌，API Key 永远不下发到浏览器。"""

from fastapi import APIRouter

from app.core.responses import ok
from app.core.security import CurrentUser
from app.features.avatar import service

router = APIRouter(prefix="/avatar", tags=["数字人"])


# 短时令牌接口：API Key 留在服务端，浏览器只拿临时令牌
@router.get("/simli-session")
async def simli_session(user: CurrentUser) -> dict:
    """返回 5 分钟有效的 Simli 会话令牌；未配置 503、上游失败 502，前端把错误码和 detail 直接显示给用户。"""

    # 未配置返回 503、上游失败返回 502，前端直接展示错误码与 detail
    return ok(await service.create_session_token())
