"""Deduplicate the browser's complete-turn POST before spending model quota."""

from hashlib import sha256

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.core.errors import AppError, not_found
from app.core.metrics import incr_event
from app.db.base import session_factory
from app.db.models import TrainingSession, TurnReceipt
from app.infrastructure.rate_limit import limit_model_user

from .schemas import SendMessageRequest, TurnReplyView
from .service import complete_reply


async def reserve(session_id: str, user_id: str, key: str, digest: str) -> TurnReplyView | None:
    async with session_factory() as db:
        owned = select(TrainingSession.id).where(
            TrainingSession.id == session_id, TrainingSession.user_id == user_id
        )
        if not await db.scalar(owned):
            raise not_found("训练会话")
        db.add(TurnReceipt(session_id=session_id, request_id=key, digest=digest))
        try:
            await db.commit()
            return None
        except IntegrityError:
            await db.rollback()
        prior = await db.get(TurnReceipt, (session_id, key))
        if not prior:
            raise not_found("训练会话")
        if prior.digest != digest:
            raise AppError(409, "TURN_KEY_CONFLICT", "同一请求编号不能提交不同回答")
        if not prior.response:
            raise AppError(409, "TURN_PENDING", "本轮已提交，请刷新会话确认进度")
        incr_event("turn_receipt", "replayed")
        return TurnReplyView.model_validate(prior.response)


async def submit(session_id: str, user_id: str, body: SendMessageRequest, key: str | None):
    if key:
        digest = sha256(body.model_dump_json().encode()).hexdigest()
        prior = await reserve(session_id, user_id, key, digest)
        if prior:
            return prior
    try:
        await limit_model_user(user_id)
        result = await complete_reply(session_id, user_id, body.content, body.finish_after_reply)
    except AppError:
        if key:
            async with session_factory() as db, db.begin():
                await db.execute(
                    delete(TurnReceipt).where(
                        TurnReceipt.session_id == session_id, TurnReceipt.request_id == key
                    )
                )
        raise
    if key:
        async with session_factory() as db, db.begin():
            await db.execute(
                update(TurnReceipt)
                .where(TurnReceipt.session_id == session_id, TurnReceipt.request_id == key)
                .values(response=result.model_dump(mode="json"))
            )
    return result
