from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.responses import ok
from app.core.security import CurrentUser
from app.db.base import get_session
from app.features.scenes import service
from app.features.scenes.schemas import SceneView
from app.features.scenes.service import _with_competency

router = APIRouter(prefix="/scenes", tags=["场景库"])
DbSession = Annotated[AsyncSession, Depends(get_session)]


@router.get("")
# 场景列表：按分类/行业/岗位/难度筛选，再叠加关键字模糊搜
async def list_scenes(
    user: CurrentUser,
    session: DbSession,
    category: str | None = None,
    industry: str | None = None,
    position: str | None = None,
    difficulty: str | None = None,
    q: str | None = None,
    # 页码从 0 开始，size 上限 100 防止一次拉全表
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    # 查询里已过滤启用状态与可见性，这里只做序列化
    scenes = await service.list_scenes(session, user.id, category, industry, position, difficulty, q, page, size)
    return ok([item.model_dump(by_alias=True) for item in scenes])


# 我的收藏：按收藏时间倒序返回，带 favorite 标记
@router.get("/favorites")
async def favorite_scenes(user: CurrentUser, session: DbSession) -> dict:
    scenes = await service.list_favorites(session, user.id)
    return ok([item.model_dump(by_alias=True) for item in scenes])


# 场景详情；无权限时服务层返回 404 而不是 403
@router.get("/{scene_id}")
async def get_scene(scene_id: str, session: DbSession, user: CurrentUser) -> dict:
    scene = await service.get_scene(session, scene_id, user.id)
    # 老数据缺 competency 时在这里兜底补上，保证前端标签不空
    return ok(SceneView.model_validate(_with_competency(scene)).model_dump(by_alias=True))


# 收藏切换：已收藏则取消，未收藏则新增
@router.post("/{scene_id}/favorite")
async def favorite(scene_id: str, user: CurrentUser, session: DbSession) -> dict:
    # 返回切换后的最终状态，前端据此更新按钮
    return ok({"favorite": await service.toggle_favorite(session, user.id, scene_id)})

