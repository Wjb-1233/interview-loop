import csv
from io import StringIO
from typing import Annotated

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, UploadFile
from pydantic import BaseModel, Field

from app.core.schemas import ApiModel
from fastapi import Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.responses import ok
from app.core.errors import AppError, not_found
from app.core.security import CurrentUser, StreamingUser
from app.db.base import get_session
from app.db.models import Evaluation, Message, Scene, TrainingSession
from app.features.training.schemas import (
    CreateSessionRequest,
    DepthRequest,
    SelfReviewRequest,
    SendMessageRequest,
    TranscriptEditRequest,
)
from app.features.auth.email_verify import require_verified
from app.features.training.service import (
    session_hint,
    create_training_session,
    delete_training_session,
    discard_training_session,
    delete_resume_context,
    get_training_session,
    list_training_sessions,
    stream_reply,
    rewrite_flagged_message,
    set_job_description,
    clear_job_description,
    set_session_depth,
    set_session_archived,
)
from app.features.evaluations.service import list_mistakes, set_mistake_state
from app.features.training.workflow import end_training_attempt
from app.infrastructure.rate_limit import limit_model_user
from app.features.training.resume import MAX_RESUME_BYTES, parse_resume
from app.db.models import ResumeContext

router = APIRouter(prefix="/training-sessions", tags=["情景训练"])


class JobDescriptionRequest(BaseModel):
    jd_text: str = Field(min_length=20, max_length=4000)
DbSession = Annotated[AsyncSession, Depends(get_session)]


@router.get("/mistakes")
async def mistakes(
    user: CurrentUser, session: DbSession, page: int = 1, size: int = 8, include_resolved: bool = False
) -> dict:
    page = max(1, min(page, 500))
    size = max(1, min(size, 50))
    return ok(
        await list_mistakes(
            session,
            user.id,
            limit=size,
            offset=(page - 1) * size,
            include_resolved=include_resolved,
        )
    )


class MistakeStateRequest(ApiModel):
    session_id: str = Field(min_length=8, max_length=36)
    round_no: int = Field(ge=0, le=12)
    dimension: str = Field(min_length=1, max_length=20)
    status: str = Field(pattern="^(PENDING|RESOLVED)$")


@router.patch("/mistakes/state")
async def update_mistake_state(body: MistakeStateRequest, user: CurrentUser, session: DbSession) -> dict:
    result = await set_mistake_state(
        session, user.id, body.session_id, body.round_no, body.dimension, body.status
    )
    return ok(result)


@router.post("", status_code=201)
async def create(body: CreateSessionRequest, user: CurrentUser, session: DbSession) -> dict:
    require_verified(user)
    result = await create_training_session(
        session, user.id, body.scene_id, mode=body.mode, plan_id=body.plan_id, task_key=body.task_key,
        depth=body.depth,
        language=body.language,
        evidence_driven=body.evidence_driven,
    )
    return ok(result.model_dump(by_alias=True))


@router.post("/prepare", status_code=201)
async def prepare_interview(
    user: CurrentUser,
    session: DbSession,
    scene_id: Annotated[str, Form(alias="sceneId")],
    channel: Annotated[str, Form(pattern="^(TEXT|VOICE|VIDEO)$")] = "TEXT",
    depth: Annotated[str, Form(pattern="^(STANDARD|THREE_LAYER|PRESSURE)$")] = "STANDARD",
    duration: Annotated[int, Form(ge=5, le=60)] = 10,
    jd: Annotated[str, Form(max_length=4000)] = "",
    plan_id: Annotated[str | None, Form(alias="planId")] = None,
    task_key: Annotated[str | None, Form(alias="taskKey")] = None,
    file: Annotated[UploadFile | None, File()] = None,
    evidence_driven: Annotated[bool, Form(alias="evidenceDriven")] = False,
) -> dict:
    require_verified(user)
    filename = resume_text = None
    if file:
        try:
            filename, resume_text = parse_resume(file.filename or "", await file.read(MAX_RESUME_BYTES + 1))
        finally:
            await file.close()
    if jd.strip() and len(jd.strip()) < 20:
        raise AppError(422, "JD_TOO_SHORT", "岗位描述至少需要 20 字")
    if file or jd.strip():
        await limit_model_user(user.id)
    result = await create_training_session(session, user.id, scene_id, filename, resume_text, plan_id=plan_id, task_key=task_key, depth=depth, channel=channel, evidence_driven=evidence_driven)
    training = await session.get(TrainingSession, result.id)
    from app.db.models import TrainingPlan
    from app.features.plans.service import validated_plan_tasks
    plan = await session.get(TrainingPlan, plan_id) if plan_id else None
    task = next((item for item in await validated_plan_tasks(session, plan) if item.get("key") == task_key), {}) if plan else {}
    if jd.strip() and task.get("actionType") != "RETEST":
        await set_job_description(session, user.id, training.id, jd.strip())
    training.delivery = {**(training.delivery or {}), "plannedDurationMinutes": duration}
    await session.commit()
    return ok((await get_training_session(session, user.id, training.id)).model_dump(by_alias=True))


@router.get("/{session_id}/interview-context")
async def interview_context(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    from app.features.training.preparation import interview_context_data
    return ok(await interview_context_data(session, user.id, session_id))


@router.post("/with-resume", status_code=201)
async def create_with_resume(
    user: CurrentUser,
    session: DbSession,
    scene_id: Annotated[str, Form(alias="sceneId")],
    file: Annotated[UploadFile, File()],
    depth: Annotated[str, Form()] = "STANDARD",
    language: Annotated[str, Form()] = "zh",
) -> dict:
    try:
        content = await file.read(MAX_RESUME_BYTES + 1)
    finally:
        await file.close()
    require_verified(user)
    filename, resume_text = parse_resume(file.filename or "", content)
    await limit_model_user(user.id)
    result = await create_training_session(
        session, user.id, scene_id, filename, resume_text,
        depth=depth if depth in {"STANDARD", "THREE_LAYER", "PRESSURE"} else "STANDARD",
        language="zh",
    )
    return ok(result.model_dump(by_alias=True))


@router.get("")
async def history(
    user: CurrentUser,
    session: DbSession,
    q: str | None = None,
    status: str | None = None,
    archived: bool = False,
) -> dict:
    items = await list_training_sessions(session, user.id, q, status, archived)
    return ok([item.model_dump(by_alias=True) for item in items])


@router.get("/export")
async def export_reports(user: CurrentUser, session: DbSession) -> StreamingResponse:
    rows = (
        await session.execute(
            select(TrainingSession, Scene, Evaluation)
            .join(Scene, Scene.id == TrainingSession.scene_id)
            .outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id)
            .where(
                TrainingSession.user_id == user.id,
                (TrainingSession.status != "ACTIVE") | (TrainingSession.current_round > 0),
            )
            .order_by(TrainingSession.started_at.desc())
            .limit(500)
        )
    ).all()
    output = StringIO(newline="")
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow([
        "场景", "状态", "开始时间", "完成时间", "训练轮次", "综合分",
        "内容与逻辑", "贴合问题", "信息完整", "表达干净", "评分摘要", "建议",
    ])
    for training, scene, evaluation in rows:
        writer.writerow([
            scene.title,
            "已完成" if training.status == "FINISHED" else "进行中",
            training.started_at.isoformat(),
            training.finished_at.isoformat() if training.finished_at else "",
            training.current_round,
            evaluation.overall_score if evaluation else "",
            evaluation.logic_score if evaluation else "",
            evaluation.relevance_score if evaluation else "",
            evaluation.correctness_score if evaluation else "",
            evaluation.concision_score if evaluation else "",
            evaluation.summary if evaluation else "尚未生成报告",
            "；".join(item.get("rewrite", "") for item in (evaluation.suggestions or [])) if evaluation else "",
        ])
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="training_reports.csv"'},
    )


@router.get("/{session_id}")
async def get_one(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    result = await get_training_session(session, user.id, session_id)
    return ok(result.model_dump(by_alias=True))


@router.delete("/{session_id}", status_code=204)
async def delete_one(session_id: str, user: CurrentUser, session: DbSession) -> Response:
    await delete_training_session(session, user.id, session_id)
    return Response(status_code=204)


@router.post("/{session_id}/discard", status_code=204)
async def discard(session_id: str, user: CurrentUser, session: DbSession) -> Response:
    await discard_training_session(session, user.id, session_id)
    return Response(status_code=204)


@router.delete("/{session_id}/resume", status_code=204)
async def delete_resume(session_id: str, user: CurrentUser, session: DbSession) -> Response:
    await delete_resume_context(session, user.id, session_id)
    return Response(status_code=204)


@router.post("/{session_id}/messages")
async def send_message(
    session_id: str, body: SendMessageRequest, user: StreamingUser
) -> StreamingResponse:
    await limit_model_user(user.id)
    return StreamingResponse(
        stream_reply(session_id, user.id, body.content, body.finish_after_reply),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{session_id}/messages/complete")
async def send_message_complete(
    session_id: str, body: SendMessageRequest, user: CurrentUser,
    idempotency_key: Annotated[UUID | None, Header()] = None,
) -> dict:
    from app.features.training.receipts import submit

    result = await submit(session_id, user.id, body, str(idempotency_key) if idempotency_key else None)
    return ok(result.model_dump(by_alias=True))


@router.post("/{session_id}/hint")
async def hint(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    """提示卡：回答结构 + 关键词，不给整段答案。"""
    return ok(await session_hint(session, user.id, session_id))


@router.post("/{session_id}/finish")
async def finish(
    session_id: str,
    user: CurrentUser,
    session: DbSession,
    create_plan: bool = True,
) -> dict:
    await limit_model_user(user.id)
    evaluation = await end_training_attempt(session, user.id, session_id, create_plan=create_plan)
    return ok(evaluation.model_dump(by_alias=True))


@router.post("/{session_id}/restart", status_code=201)
async def restart(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    old = await get_training_session(session, user.id, session_id)
    if (old.assessment_context or {}).get("purpose") == "TRANSFER":
        from app.features.plans.transfer import start_transfer
        if not old.plan_id:
            raise AppError(409, "TRANSFER_SOURCE_UNAVAILABLE", "原计划不可用，无法开始新题迁移")
        transfer_id = await start_transfer(session, user.id, old.plan_id)
        result = await get_training_session(session, user.id, transfer_id)
        return ok(result.model_dump(by_alias=True))
    resume = await session.get(ResumeContext, session_id)
    if resume:
        await limit_model_user(user.id)
    result = await create_training_session(
        session, user.id, old.scene_id,
        resume.filename if resume else None,
        resume.content if resume else None,
        mode=old.mode, depth=old.depth, channel=old.channel,
        jd_text=old.jd_text, question_plan=old.question_plan, job_match=old.job_match,
        assessment_template=old.assessment_context or {},
    )
    return ok(result.model_dump(by_alias=True))


@router.post("/{session_id}/archive")
async def archive(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    training = await set_session_archived(session, user.id, session_id, True)
    return ok({"id": training.id, "archivedAt": training.archived_at})


@router.post("/{session_id}/restore")
async def restore(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    training = await set_session_archived(session, user.id, session_id, False)
    return ok({"id": training.id, "archivedAt": None})


@router.post("/{session_id}/messages/{round_no}/rewrite")
async def rewrite_message(session_id: str, round_no: int, user: CurrentUser, session: DbSession) -> dict:
    await limit_model_user(user.id)
    result = await rewrite_flagged_message(session, user.id, session_id, round_no)
    return ok(result.model_dump(by_alias=True))


@router.post("/{session_id}/jd")
async def apply_job_description(
    session_id: str, body: JobDescriptionRequest, user: CurrentUser, session: DbSession
) -> dict:
    await limit_model_user(user.id)
    result = await set_job_description(session, user.id, session_id, body.jd_text.strip())
    return ok(result.model_dump(by_alias=True))


@router.patch("/{session_id}/depth")
async def update_depth(session_id: str, body: DepthRequest, user: CurrentUser, session: DbSession) -> dict:
    result = await set_session_depth(session, user.id, session_id, body.depth)
    return ok(result.model_dump(by_alias=True))
@router.delete("/{session_id}/jd")
async def remove_job_description(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    result = await clear_job_description(session, user.id, session_id)
    return ok(result.model_dump(by_alias=True))


@router.put("/{session_id}/self-review")
async def save_self_review(
    session_id: str, body: SelfReviewRequest, user: CurrentUser, session: DbSession
) -> dict:
    """视频面试的逐题自评清单（V-06 的自评部分），存到会话 delivery 里。"""
    from sqlalchemy.orm.attributes import flag_modified

    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user.id:
        raise not_found("训练会话")
    delivery = dict(training.delivery or {})
    delivery["selfReview"] = [item.model_dump(by_alias=True) for item in body.items]
    training.delivery = delivery
    flag_modified(training, "delivery")
    await session.commit()
    return ok({"selfReview": delivery["selfReview"]})


@router.patch("/{session_id}/transcript/{round_no}")
async def edit_transcript(
    session_id: str,
    round_no: int,
    body: TranscriptEditRequest,
    user: CurrentUser,
    session: DbSession,
) -> dict:
    """A-02：人工修正某一轮转写，标记需重新评分。"""
    from sqlalchemy.orm.attributes import flag_modified

    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user.id:
        raise not_found("训练会话")
    if training.status != "FINISHED":
        raise AppError(422, "TRANSCRIPT_NOT_READY", "训练结束后才能修正转写")
    if not body.text.strip():
        raise AppError(422, "TRANSCRIPT_EMPTY", "修正后的转写不能为空")

    from app.features.training.message_order import dialogue_order
    from app.features.training.transcript import transcript_delivery

    messages = (await session.scalars(select(Message).where(Message.session_id == session_id)
                                     .order_by(*dialogue_order(training.channel)))).all()
    delivery = dict(transcript_delivery(training.delivery, messages, training.channel) or {})
    transcript = [dict(item) for item in (delivery.get("transcript") or [])]
    target = next((item for item in transcript if item.get("roundNo") == round_no), None)
    if target is None:
        raise not_found("该轮转写")

    if not delivery.get("rescoreRequired"):
        from app.db.models import Evaluation
        from app.features.evaluations.service import evaluation_snapshot

        evaluation = await session.scalar(select(Evaluation).where(Evaluation.session_id == session_id))
        if evaluation:
            delivery["pendingEvaluationSnapshot"] = await evaluation_snapshot(session, evaluation, training)

    target["text"] = body.text.strip()
    target["edited"] = True
    delivery["transcript"] = transcript
    delivery["rescoreRequired"] = True
    training.delivery = delivery
    flag_modified(training, "delivery")

    message = next((item for item in messages if item.id == target.get("answerMessageId")), None)
    if message is not None:
        message.content = target["text"]

    await session.commit()
    return ok({"transcript": transcript, "rescoreRequired": True})


@router.get("/{session_id}/same-question/{round_no}")
async def same_question(
    session_id: str, round_no: int, user: CurrentUser, session: DbSession
) -> dict:
    """同一道题在不同场次的回答，用于横向对比结构差异。"""
    from app.features.training.comparison import same_question_attempts

    attempts = await same_question_attempts(session, user.id, session_id, round_no)
    return ok({"attempts": attempts})
