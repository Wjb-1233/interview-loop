import asyncio
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.responses import ok
from app.core.errors import AppError, not_found
from app.core.security import CurrentUser
from app.db.base import get_session
from app.db.models import Script
from app.features.scripts.schemas import GenerateScriptsRequest, ScriptVersion
from app.features.scripts.service import generate, preview_speech
from app.infrastructure.rate_limit import limit_model_user

router = APIRouter(prefix="/scripts", tags=["话术生成"])
DbSession = Annotated[AsyncSession, Depends(get_session)]
logger = logging.getLogger(__name__)
PREVIEW_TIMEOUT_SECONDS = 25


@router.post("/generate", status_code=201)
async def generate_scripts(body: GenerateScriptsRequest, user: CurrentUser, session: DbSession) -> dict:
    # 生成请求成本最高，先按用户维度限流，超限直接拒绝
    await limit_model_user(user.id)
    # 交给 service 完成提示词拼装、模型调用与逐条落库
    result = await generate(session, user.id, body)
    return ok(result.model_dump(by_alias=True))


@router.get("")
async def history(user: CurrentUser, session: DbSession) -> dict:
    # 只取当前用户自己的版本，按创建时间倒序返回
    scripts = (
        await session.scalars(
            select(Script).where(Script.user_id == user.id).order_by(Script.created_at.desc())
        )
    ).all()
    return ok([ScriptVersion.model_validate(item).model_dump(by_alias=True) for item in scripts])


@router.get("/favorites")
async def favorite_scripts(user: CurrentUser, session: DbSession) -> dict:
    # 收藏列表同样按用户隔离，只多一个 favorite 条件
    scripts = (
        await session.scalars(
            select(Script).where(Script.user_id == user.id, Script.favorite.is_(True))
            .order_by(Script.created_at.desc())
        )
    ).all()
    return ok([ScriptVersion.model_validate(item).model_dump(by_alias=True) for item in scripts])


@router.post("/{script_id}/favorite")
async def favorite(script_id: str, user: CurrentUser, session: DbSession) -> dict:
    # 不存在与越权统一按 404 处理，不暴露他人资源是否存在
    script = await session.get(Script, script_id)
    if script is None or script.user_id != user.id:
        from app.core.errors import not_found

        raise not_found("话术版本")
    # 幂等切换：已收藏则取消，未收藏则收藏
    script.favorite = not script.favorite
    # 提交后返回值才反映真实落库状态
    await session.commit()
    return ok({"favorite": script.favorite})


@router.delete("/{script_id}", status_code=204)
async def delete_version(script_id: str, user: CurrentUser, session: DbSession) -> Response:
    # 删除前同样校验归属，防止猜 id 删除他人版本
    script = await session.get(Script, script_id)
    if script is None or script.user_id != user.id:
        raise not_found("话术版本")
    # 删除行与提交在同一事务内，保证响应与库状态一致
    await session.delete(script)
    await session.commit()
    return Response(status_code=204)


@router.post("/preview")
async def preview_script(body: dict, user: CurrentUser) -> dict:
    """把一段改写读成语音，返回可播放地址。"""
    # 入参是自由结构，这里只取 text 并在空文本时拦下
    text = str(body.get("text") or "")
    if not text.strip():
        raise not_found("文本")
    # TTS 是同步阻塞调用，放线程池并加超时，避免占住事件循环
    try:
        url = await asyncio.wait_for(asyncio.to_thread(preview_speech, text), timeout=PREVIEW_TIMEOUT_SECONDS)
    # 超时与其他失败给不同错误码，前端可区分「重试」与「暂不可用」
    except TimeoutError:
        raise AppError(504, "PREVIEW_TIMEOUT", "试听语音生成超时，请稍后重试。") from None
    # 降级为 503：只记异常类型，不把底层细节与路径写进日志
    except Exception as exc:
        logger.warning("scripts.preview_failed error_type=%s", type(exc).__name__)
        raise AppError(503, "PREVIEW_UNAVAILABLE", "试听语音暂不可用，请稍后重试。") from None
    return ok({"url": url})
