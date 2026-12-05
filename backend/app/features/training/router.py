import csv
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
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
    complete_reply,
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

# 训练会话路由：统一前缀 /training-sessions，鉴权由 CurrentUser 依赖完成
router = APIRouter(prefix="/training-sessions", tags=["情景训练"])


# JD 更新入参：长度约束与前端保持一致（20~4000 字）
class JobDescriptionRequest(BaseModel):
    jd_text: str = Field(min_length=20, max_length=4000)
DbSession = Annotated[AsyncSession, Depends(get_session)]


# 错题本列表：按用户隔离，默认只返回未解决项
@router.get("/mistakes")
async def mistakes(
    user: CurrentUser, session: DbSession, page: int = 1, size: int = 8, include_resolved: bool = False
) -> dict:
    # 夹取分页参数，防止超大页码拖垮查询
    page = max(1, min(page, 500))
    # 单页最多 50 条，避免一次拉全量错题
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


# 错题状态变更入参；round_no=0 表示整场级别的维度问题
class MistakeStateRequest(ApiModel):
    session_id: str = Field(min_length=8, max_length=36)
    round_no: int = Field(ge=0, le=12)
    dimension: str = Field(min_length=1, max_length=20)
    status: str = Field(pattern="^(PENDING|RESOLVED)$")


# 标记错题已解决 / 未解决
@router.patch("/mistakes/state")
async def update_mistake_state(body: MistakeStateRequest, user: CurrentUser, session: DbSession) -> dict:
    result = await set_mistake_state(
        session, user.id, body.session_id, body.round_no, body.dimension, body.status
    )
    return ok(result)


# 新建训练会话（简版：只带场景与条件，不含简历/JD）
@router.post("", status_code=201)
async def create(body: CreateSessionRequest, user: CurrentUser, session: DbSession) -> dict:
    # 邮箱未验证的用户不能开练，避免刷模型额度
    require_verified(user)
    # 真正的建会话逻辑在 service，路由只做鉴权与序列化
    result = await create_training_session(
        session, user.id, body.scene_id, mode=body.mode, plan_id=body.plan_id, task_key=body.task_key,
        depth=body.depth,
        language=body.language,
        evidence_driven=body.evidence_driven,
    )
    return ok(result.model_dump(by_alias=True))


# 开始面试（multipart 表单）：一次提交渠道、深度、时长、简历文件与 JD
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
    # 解析结果先置空，未上传简历时保持 None
    filename = resume_text = None
    if file:
        # 多读 1 字节用于探测超限，否则长度校验永远不会触发
        try:
            filename, resume_text = parse_resume(file.filename or "", await file.read(MAX_RESUME_BYTES + 1))
        # 无论解析是否成功都要关闭上传流，避免句柄泄漏
        finally:
            await file.close()
    # JD 要么不填，要填至少 20 字，太短的描述撑不起追问
    if jd.strip() and len(jd.strip()) < 20:
        raise AppError(422, "JD_TOO_SHORT", "岗位描述至少需要 20 字")
    # 只有真正会触发模型调用的请求才计入限流
    if file or jd.strip():
        await limit_model_user(user.id)
    result = await create_training_session(session, user.id, scene_id, filename, resume_text, plan_id=plan_id, task_key=task_key, depth=depth, channel=channel, evidence_driven=evidence_driven)
    # 取回刚创建的实体，便于补写计划时长等 delivery 字段
    training = await session.get(TrainingSession, result.id)
    from app.db.models import TrainingPlan
    from app.features.plans.service import validated_plan_tasks
    # 计划可能已被删除：取不到实体时按“无任务”继续，不中断开场
    plan = await session.get(TrainingPlan, plan_id) if plan_id else None
    # 定位本场对应的计划任务，用于判断是否 RETEST
    task = next((item for item in await validated_plan_tasks(session, plan) if item.get("key") == task_key), {}) if plan else {}
    # 重测任务沿用原有 JD，不覆盖用户这次填写的描述
    if jd.strip() and task.get("actionType") != "RETEST":
        await set_job_description(session, user.id, training.id, jd.strip())
    # 计划时长塞进 delivery，前端据此显示倒计时
    training.delivery = {**(training.delivery or {}), "plannedDurationMinutes": duration}
    # 显式提交，保证随后读到的会话视图包含最新 delivery
    await session.commit()
    return ok((await get_training_session(session, user.id, training.id)).model_dump(by_alias=True))


# 开场上下文：面试官指令、开场白与最小轮数，前端拿它启动对话
@router.get("/{session_id}/interview-context")
async def interview_context(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    from app.features.training.preparation import interview_context_data
    return ok(await interview_context_data(session, user.id, session_id))


# 旧版“带简历建会话”入口，保留 language 参数兼容老客户端
@router.post("/with-resume", status_code=201)
async def create_with_resume(
    user: CurrentUser,
    session: DbSession,
    scene_id: Annotated[str, Form(alias="sceneId")],
    file: Annotated[UploadFile, File()],
    depth: Annotated[str, Form()] = "STANDARD",
    language: Annotated[str, Form()] = "zh",
) -> dict:
    # 先读完内容再关流；读取失败也必须 close
    try:
        content = await file.read(MAX_RESUME_BYTES + 1)
    finally:
        await file.close()
    # 解析通过后才做验证与限流，无效文件不消耗额度
    require_verified(user)
    filename, resume_text = parse_resume(file.filename or "", content)
    # 带简历的开场要调用模型，计入限流
    await limit_model_user(user.id)
    result = await create_training_session(
        session, user.id, scene_id, filename, resume_text,
        depth=depth if depth in {"STANDARD", "THREE_LAYER", "PRESSURE"} else "STANDARD",
        language="zh",
    )
    return ok(result.model_dump(by_alias=True))


# 历史列表：支持关键字、状态与归档筛选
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


# 导出 CSV 报告：一次最多 500 条，避免大结果集打满内存
@router.get("/export")
async def export_reports(user: CurrentUser, session: DbSession) -> StreamingResponse:
    # 会话+场景+评分三表联查；外连接保证尚未出报告的记录也能导出
    rows = (
        await session.execute(
            select(TrainingSession, Scene, Evaluation)
            .join(Scene, Scene.id == TrainingSession.scene_id)
            .outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id)
            .where(
                TrainingSession.user_id == user.id,
                # 过滤空壳会话：只导已结束或至少完成一轮的记录
                (TrainingSession.status != "ACTIVE") | (TrainingSession.current_round > 0),
            )
            .order_by(TrainingSession.started_at.desc())
            .limit(500)
        )
    ).all()
    # newline="" 交给 csv 模块处理换行，避免 Windows 下多出空行
    output = StringIO(newline="")
    # 写 UTF-8 BOM，Excel 双击打开不乱码
    output.write("\ufeff")
    # 标准 csv writer 负责转义逗号与引号
    writer = csv.writer(output)
    # 表头列顺序与前端展示一致
    writer.writerow([
        "场景", "状态", "开始时间", "完成时间", "训练轮次", "综合分",
        "内容与逻辑", "贴合问题", "信息完整", "表达干净", "评分摘要", "建议",
    ])
    # 逐行写数据；没有评分时留空并注明“尚未生成报告”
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
    # 一次性生成后流式返回，全程在内存不落盘
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="training_reports.csv"'},
    )


# 会话详情：含消息、问答对与考核上下文
@router.get("/{session_id}")
async def get_one(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    result = await get_training_session(session, user.id, session_id)
    return ok(result.model_dump(by_alias=True))


# 删除会话及其关联数据（简历、消息、评分）
@router.delete("/{session_id}", status_code=204)
async def delete_one(session_id: str, user: CurrentUser, session: DbSession) -> Response:
    await delete_training_session(session, user.id, session_id)
    return Response(status_code=204)


# 丢弃本次尝试：保留记录但不计入历史
@router.post("/{session_id}/discard", status_code=204)
async def discard(session_id: str, user: CurrentUser, session: DbSession) -> Response:
    await discard_training_session(session, user.id, session_id)
    return Response(status_code=204)


# 删除会话上的简历原文，属于隐私清理入口
@router.delete("/{session_id}/resume", status_code=204)
async def delete_resume(session_id: str, user: CurrentUser, session: DbSession) -> Response:
    await delete_resume_context(session, user.id, session_id)
    return Response(status_code=204)


# 流式作答：SSE 边生成边下发，前端不必等整轮结束
@router.post("/{session_id}/messages")
async def send_message(
    session_id: str, body: SendMessageRequest, user: StreamingUser
) -> StreamingResponse:
    # 建立流之前先限流，超限直接报错而不是返回半开连接
    await limit_model_user(user.id)
    return StreamingResponse(
        stream_reply(session_id, user.id, body.content, body.finish_after_reply),
        media_type="text/event-stream",
        # 关闭代理缓冲，否则 SSE 会被攒着一次性下发
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# 非流式版本：一次性返回完整一轮结果，供弱网或移动端使用
@router.post("/{session_id}/messages/complete")
async def send_message_complete(
    session_id: str, body: SendMessageRequest, user: CurrentUser
) -> dict:
    await limit_model_user(user.id)
    result = await complete_reply(session_id, user.id, body.content, body.finish_after_reply)
    return ok(result.model_dump(by_alias=True))


# 请求提示卡；hintUses 由 service 累加，评分时计入扣减
@router.post("/{session_id}/hint")
async def hint(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    """提示卡：回答结构 + 关键词，不给整段答案。"""
    return ok(await session_hint(session, user.id, session_id))


# 结束本场并生成报告；create_plan 控制是否联动训练计划
@router.post("/{session_id}/finish")
async def finish(
    session_id: str,
    user: CurrentUser,
    session: DbSession,
    create_plan: bool = True,
) -> dict:
    # 评分要走模型，先过限流
    await limit_model_user(user.id)
    evaluation = await end_training_attempt(session, user.id, session_id, create_plan=create_plan)
    return ok(evaluation.model_dump(by_alias=True))


# 再来一场：沿用原场景与条件，必要时复制简历与 JD
@router.post("/{session_id}/restart", status_code=201)
async def restart(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    # 先取原会话（内含归属校验），再按用途分流
    old = await get_training_session(session, user.id, session_id)
    # 迁移题场次重开走迁移流程，不复制原场
    if (old.assessment_context or {}).get("purpose") == "TRANSFER":
        from app.features.plans.transfer import start_transfer
        if not old.plan_id:
            raise AppError(409, "TRANSFER_SOURCE_UNAVAILABLE", "原计划不可用，无法开始新题迁移")
        # 由计划服务产出下一道迁移题会话
        transfer_id = await start_transfer(session, user.id, old.plan_id)
        result = await get_training_session(session, user.id, transfer_id)
        return ok(result.model_dump(by_alias=True))
    # 普通场次沿用原简历；没有简历就传 None，保持开场行为一致
    resume = await session.get(ResumeContext, session_id)
    # 有简历意味着开场要调模型，需要限流
    if resume:
        await limit_model_user(user.id)
    # 复制原场条件与考核模板，保证难度与评分口径一致
    result = await create_training_session(
        session, user.id, old.scene_id,
        resume.filename if resume else None,
        resume.content if resume else None,
        mode=old.mode, depth=old.depth, channel=old.channel,
        jd_text=old.jd_text, question_plan=old.question_plan, job_match=old.job_match,
        assessment_template=old.assessment_context or {},
    )
    return ok(result.model_dump(by_alias=True))


# 归档：只打时间戳，不删数据
@router.post("/{session_id}/archive")
async def archive(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    training = await set_session_archived(session, user.id, session_id, True)
    return ok({"id": training.id, "archivedAt": training.archived_at})


# 取消归档
@router.post("/{session_id}/restore")
async def restore(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    training = await set_session_archived(session, user.id, session_id, False)
    return ok({"id": training.id, "archivedAt": None})


# 生成回答改写建议（模型调用，先限流）
@router.post("/{session_id}/messages/{round_no}/rewrite")
async def rewrite_message(session_id: str, round_no: int, user: CurrentUser, session: DbSession) -> dict:
    await limit_model_user(user.id)
    result = await rewrite_flagged_message(session, user.id, session_id, round_no)
    return ok(result.model_dump(by_alias=True))


# 补填 / 更新 JD，同时重算岗位匹配
@router.post("/{session_id}/jd")
async def apply_job_description(
    session_id: str, body: JobDescriptionRequest, user: CurrentUser, session: DbSession
) -> dict:
    await limit_model_user(user.id)
    result = await set_job_description(session, user.id, session_id, body.jd_text.strip())
    return ok(result.model_dump(by_alias=True))


# 调整追问深度；是否允许改由服务层的条件锁判定
@router.patch("/{session_id}/depth")
async def update_depth(session_id: str, body: DepthRequest, user: CurrentUser, session: DbSession) -> dict:
    result = await set_session_depth(session, user.id, session_id, body.depth)
    return ok(result.model_dump(by_alias=True))


# 清除 JD 与匹配结果
@router.delete("/{session_id}/jd")
async def remove_job_description(session_id: str, user: CurrentUser, session: DbSession) -> dict:
    result = await clear_job_description(session, user.id, session_id)
    return ok(result.model_dump(by_alias=True))


# 保存视频面试的逐题自评清单到 delivery.selfReview
@router.put("/{session_id}/self-review")
async def save_self_review(
    session_id: str, body: SelfReviewRequest, user: CurrentUser, session: DbSession
) -> dict:
    """视频面试的逐题自评清单（V-06 的自评部分），存到会话 delivery 里。"""
    from sqlalchemy.orm.attributes import flag_modified

    training = await session.get(TrainingSession, session_id)
    # 不存在或不属于本人一律 404，不泄露会话是否存在
    if training is None or training.user_id != user.id:
        raise not_found("训练会话")
    # 复制一份再改：SQLAlchemy 感知不到 JSON 字段内部的可变修改
    delivery = dict(training.delivery or {})
    # 每次提交整体覆盖清单，前端传的是完整列表
    delivery["selfReview"] = [item.model_dump(by_alias=True) for item in body.items]
    training.delivery = delivery
    # JSON 列必须显式标脏，否则不会生成 UPDATE
    flag_modified(training, "delivery")
    await session.commit()
    return ok({"selfReview": delivery["selfReview"]})


# 人工修正某轮转写，并标记本场需要重新评分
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
    # 状态机约束：只有已结束的场次才有可编辑的逐字稿
    if training.status != "FINISHED":
        raise AppError(422, "TRANSCRIPT_NOT_READY", "训练结束后才能修正转写")
    # 不允许改成空串，否则重新评分时没有输入
    if not body.text.strip():
        raise AppError(422, "TRANSCRIPT_EMPTY", "修正后的转写不能为空")

    from app.features.training.message_order import dialogue_order
    from app.features.training.transcript import transcript_delivery

    # 按渠道对应的对话顺序取全部消息，作为重建逐字稿的骨架
    messages = (await session.scalars(select(Message).where(Message.session_id == session_id)
                                     .order_by(*dialogue_order(training.channel)))).all()
    # 复用与评分同一套规范化逻辑，保证逐字稿口径一致
    delivery = dict(transcript_delivery(training.delivery, messages, training.channel) or {})
    # 逐项拷贝，避免直接改动挂载在 ORM 上的 JSON 结构
    transcript = [dict(item) for item in (delivery.get("transcript") or [])]
    # 定位目标轮次；找不到直接 404，不新造轮次
    target = next((item for item in transcript if item.get("roundNo") == round_no), None)
    if target is None:
        raise not_found("该轮转写")

    # 仅在首次触发重评时冻结旧报告快照，后续编辑不再覆盖
    if not delivery.get("rescoreRequired"):
        from app.db.models import Evaluation
        from app.features.evaluations.service import evaluation_snapshot

        # 取旧评分作为重评前的对照基线
        evaluation = await session.scalar(select(Evaluation).where(Evaluation.session_id == session_id))
        if evaluation:
            # 快照存进 delivery，重评期间用户仍能看到上一份报告
            delivery["pendingEvaluationSnapshot"] = await evaluation_snapshot(session, evaluation, training)

    # 写入人工修正文本并打 edited 标记，评分时可区分人工转写
    target["text"] = body.text.strip()
    target["edited"] = True
    # 回写整份逐字稿并置重评标记，前端据此提示需要重新评分
    delivery["transcript"] = transcript
    delivery["rescoreRequired"] = True
    # 重新赋值 + 显式标脏，确保 JSON 列真正落库
    training.delivery = delivery
    flag_modified(training, "delivery")

    # 同步修正原始回答消息，让消息流与逐字稿保持一致
    message = next((item for item in messages if item.id == target.get("answerMessageId")), None)
    if message is not None:
        message.content = target["text"]

    # 一次提交：逐字稿与原始消息在同个事务内生效
    await session.commit()
    return ok({"transcript": transcript, "rescoreRequired": True})


# 同一道题的历史作答，用于横向对比结构差异
@router.get("/{session_id}/same-question/{round_no}")
async def same_question(
    session_id: str, round_no: int, user: CurrentUser, session: DbSession
) -> dict:
    """同一道题在不同场次的回答，用于横向对比结构差异。"""
    from app.features.training.comparison import same_question_attempts

    # 查询范围限定当前用户，避免跨用户串场
    attempts = await same_question_attempts(session, user.id, session_id, round_no)
    return ok({"attempts": attempts})
