import re
import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError, not_found
from app.features.training.message_order import dialogue_order
from app.features.training.policy import MIN_REPORT_ROUNDS
from app.features.training.answer_turns import answer_turns
from app.features.training.transcript import transcript_delivery
from app.features.training.conditions import conditions_locked_reason, require_editable_conditions
from app.features.training.question_coverage import covered_question_indexes, dialogue_questions
from app.features.training.language import affirmative_occurrences, is_repeat_request, REPEAT_PATTERN
from app.features.training.schemas import AnswerTurnView
from app.db.base import session_factory
from app.features.recordings import storage
from app.db.models import Evaluation, EvaluationEvidence, Message, ResumeContext, Scene, TrainingPlan, TrainingSession
from app.features.scenes.service import get_scene
from app.features.scenes.taxonomy import normalize_bank
from app.features.training.job_match import build_match
from app.features.training.graph import conversation_graph
from app.features.training.hint_keywords import build_hint_keywords
from app.features.training.resume import opening_question
from app.features.training.schemas import (
    MessageRewriteView,
    MessageView,
    SessionView,
    TrainingHistoryItem,
    TurnReplyView,
)
from app.infrastructure.llm import llm_gateway

logger = logging.getLogger(__name__)


# 紧张类表达的匹配模式；命中时在 meta 里给前端做安抚提示
NERVOUS_PATTERN = re.compile(r"(紧张|有点慌|害怕|焦虑|nervous|anxious|panic)", re.IGNORECASE)


# 判断候选人是否表达了紧张情绪（中文否定词由 affirmative_occurrences 处理）
def is_nervous(text: str) -> bool:
    return bool(affirmative_occurrences(text or "", NERVOUS_PATTERN))


# 计划任务准入校验：归属、是否已完成、动作类型、场景匹配、顺序锁
async def _startable_plan_task(session: AsyncSession, user_id: str, scene_id: str, plan_id: str, task_key: str) -> dict:
    """校验计划任务可以在该场景发起训练，返回任务。"""
    # 计划必须存在且属于本人，否则按 404 处理
    plan = await session.get(TrainingPlan, plan_id)
    if plan is None or plan.user_id != user_id:
        raise not_found("训练计划")
    from app.features.plans.service import validated_plan_tasks
    # 只取有效任务：被重排或失效的任务不参与前置校验
    tasks = await validated_plan_tasks(session, plan)
    # 定位目标任务；找不到说明前端传来的是过期 key
    task = next((item for item in tasks if item.get("key") == task_key), None)
    if task is None:
        raise not_found("计划任务")
    # 已完成的任务不允许重复开练
    if task.get("completed"):
        raise AppError(409, "TASK_COMPLETED", "这项任务已经完成过了")
    # 只有训练类动作才建面试，其它类型任务各有入口
    if task["actionType"] not in {"TRAINING", "RETEST", "SCENE", "VIDEO", "VOICE"}:
        raise AppError(422, "TASK_NOT_TRAINING", "这项任务不需要创建面试")
    # 任务绑定了场景时不允许换场景作答
    if task.get("sceneId") and task["sceneId"] != scene_id:
        raise AppError(422, "SCENE_MISMATCH", "请在计划指定的场景完成训练")
    # 顺序锁：前面的任务必须全部完成，强制按计划推进
    if any(not item["completed"] for item in tasks[:tasks.index(task)]):
        raise AppError(422, "PREVIOUS_TASK_INCOMPLETE", "请先完成前面的计划任务")
    return task


# 决定开场白来源：有简历走模型生成，无简历直接用场景预设，省掉一次模型调用
async def _training_opening(
    scene: Scene, resume_filename: str | None, resume_text: str | None
) -> tuple[str, bool]:
    # 文件名与正文都在才认为简历可用
    if resume_filename and resume_text:
        return await opening_question(scene, resume_text)
    # 场景预设开场白优先，且必须非空
    opening = (scene.opening_line or "").strip()
    if not opening:
        # A scene without a preset can start without a model request.
        opening = f"你好，我是{scene.role_name}，今天这场是{scene.category}，请先做个自我介绍。"
    return opening, False


# 创建会话：条件校验 → 计划任务解析 → 开场白生成 → 整场事务落库
async def create_training_session(
    session: AsyncSession,
    user_id: str,
    scene_id: str,
    resume_filename: str | None = None,
    resume_text: str | None = None,
    mode: str = "STANDARD",
    plan_id: str | None = None,
    task_key: str | None = None,
    depth: str = "STANDARD",
    language: str = "zh",
    channel: str = "TEXT",
    jd_text: str | None = None,
    question_plan: list[dict] | None = None,
    job_match: dict | None = None,
    evidence_driven: bool = False,
    assessment_template: dict | None = None,
) -> SessionView:
    # 目前只支持中文面试，其它语言直接拒绝而不是静默降级
    if language != "zh":
        raise AppError(422, "LANGUAGE_UNSUPPORTED", "当前仅支持中文面试")
    # 场景自带归属校验，越权访问在这里就被挡住
    scene = await get_scene(session, scene_id, user_id)
    # 深挖模式只对进阶难度场景开放
    if mode == "DRILL" and scene.difficulty != "进阶":
        raise AppError(422, "DRILL_REQUIRES_ADVANCED", "深挖模式只在进阶难度场景开放")
    # 四维基础练习不涉及简历，传了就是误用
    if resume_text and scene.category == "基础能力提升":
        raise AppError(422, "RESUME_NOT_APPLICABLE", "四维基础练习不需要上传简历，请直接开始训练")
    # 计划与任务编号必须成对出现，否则准入校验无从谈起
    if bool(plan_id) != bool(task_key):
        raise AppError(422, "PLAN_TASK_REQUIRED", "训练计划和任务编号需要同时提供")
    # RETEST 任务会回填 baseline，用于复制原场条件
    baseline = None
    if plan_id:
        # 计划任务的状态机约束在这里统一校验
        task = await _startable_plan_task(session, user_id, scene_id, plan_id, task_key)
        # 复测场次继承原会话条件，保证两次评分可比
        if task["actionType"] == "RETEST":
            # 原会话可能已被删除或不属于本人
            baseline = await session.get(TrainingSession, task.get("sourceSessionId"))
            if baseline is None or baseline.user_id != user_id:
                raise not_found("复测原会话")
            # 渠道、深度、模式一律沿用原场，防止口径漂移
            channel, depth, mode = baseline.channel, baseline.depth, baseline.mode
            # JD、必问题与匹配结果同样原样继承
            jd_text, question_plan, job_match = baseline.jd_text, baseline.question_plan, baseline.job_match
            # 简历跟着复制，复测时不再要求用户重新上传
            source_resume = await session.get(ResumeContext, baseline.id)
            resume_filename = source_resume.filename if source_resume else None
            resume_text = source_resume.content if source_resume else None
        # 任务本身指定了渠道时以任务为准
        elif task["actionType"] in {"VOICE", "VIDEO"}:
            channel = task["actionType"]
    # 开场白可能来自模型；degraded 随会话保存，前端据此提示
    opening_line, opening_degraded = await _training_opening(scene, resume_filename, resume_text)

    # 在内存中组装实体，关键枚举仍做白名单兜底（兼容老前端脏值）
    training = TrainingSession(
        user_id=user_id,
        scene_id=scene.id,
        plan_id=plan_id,
        task_key=task_key,
        channel=channel,
        jd_text=jd_text,
        question_plan=normalize_bank(question_plan if question_plan is not None else scene.question_bank),
        job_match=job_match,
        mode=mode if mode in {"STANDARD", "DRILL"} else "STANDARD",
        depth=depth if depth in {"STANDARD", "THREE_LAYER", "PRESSURE"} else "STANDARD",
        language="zh",
        max_rounds=settings.max_training_rounds,
    )
    from app.features.training.rubrics import new_context, fresh_context
    # 首次建场：按场景与题库冻结一套考察标准
    training.assessment_context = new_context(scene, normalize_bank(question_plan or scene.question_bank), evidence_driven)
    # 重开/复制场次用模板重建：只继承标准，不继承证据与提示次数
    if assessment_template is not None:
        training.assessment_context = fresh_context(assessment_template)
    # 复测优先用原场冻结的标准，保证两次评分口径一致
    if baseline is not None:
        training.assessment_context = fresh_context(baseline.assessment_context)
    # flush 先拿到自增 ID：后面的开场白与简历都要用它做外键
    session.add(training)
    # 只 flush 不 commit，整场创建稍后一次性提交
    await session.flush()
    # 第 0 轮的 AI 开场白，“最早一条 AI 消息”指的就是它
    opening = Message(
        session_id=training.id,
        round_no=0,
        speaker="AI",
        content=opening_line,
    )
    session.add(opening)
    # 简历单独一张表，隐私清理时可以只删它
    if resume_filename and resume_text:
        session.add(ResumeContext(
            session_id=training.id,
            filename=resume_filename,
            content=resume_text,
            opening_degraded=opening_degraded,
        ))
    # 事务边界：会话、开场白、简历一次提交，随后返回完整视图
    await session.commit()
    return await get_training_session(session, user_id, training.id)


# 组装会话详情视图：消息、问答对、必问题覆盖与条件锁状态
async def get_training_session(
    session: AsyncSession, user_id: str, session_id: str
) -> SessionView:
    # 先鉴权，非本人会话一律 404
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 场景可能已被删除，后面所有取值都要容忍 None
    scene = await session.get(Scene, training.scene_id)
    # 简历与会话一对一，缺失说明用户没有上传
    resume = await session.get(ResumeContext, training.id)
    # 按渠道对应的对话顺序取全部消息（语音/视频的顺序与文本不同）
    messages = (
        await session.scalars(
            select(Message)
            .where(Message.session_id == training.id)
            .order_by(*dialogue_order(training.channel))
        )
    ).all()
    # 条件锁：算出当前是否还允许改 JD/深度，None 表示可改
    locked_reason = await conditions_locked_reason(session, training)
    # 题库来源：本场题库优先，否则回落到场景题库
    bank = normalize_bank(training.question_plan if training.question_plan is not None else (scene.question_bank if scene else []))
    # 只统计真的被问到的必问题，与对话轮数无关
    covered = covered_question_indexes(bank, dialogue_questions(messages))
    # 组装视图：conditions_editable 与 locked_reason 成对下发给前端
    return SessionView(
        id=training.id,
        conditions_editable=locked_reason is None,
        conditions_locked_reason=locked_reason,
        assessment_context=training.assessment_context,
        scene_id=training.scene_id,
        scene_title=scene.title if scene else None,
        status=training.status,
        stage=training.stage,
        current_round=training.current_round,
        max_rounds=training.max_rounds,
        channel=training.channel,
        plan_id=training.plan_id,
        task_key=training.task_key,
        mode=training.mode or "STANDARD",
        depth=training.depth or "STANDARD",
        language=training.language or "zh",
        duration_seconds=training.duration_seconds,
        # 语音/视频用规范问答对重算逐字稿，文本通道原样返回
        delivery=transcript_delivery(training.delivery, messages, training.channel),
        recording_url=storage.url_of(training.recording_path),
        started_at=training.started_at,
        finished_at=training.finished_at,
        archived_at=training.archived_at,
        resume_filename=resume.filename if resume else None,
        resume_opening_degraded=resume.opening_degraded if resume else False,
        jd_text=training.jd_text,
        job_match=training.job_match,
        question_plan=bank,
        question_total=len(bank),
        question_covered=len(covered),
        covered_question_indexes=covered,
        messages=[MessageView.model_validate(item) for item in messages],
        answer_turns=[AnswerTurnView(round_no=turn.round_no, question_message_id=turn.question.id, answer_message_id=turn.answer.id, question=turn.question.content, answer=turn.answer.content, flags=turn.answer.flags or []) for turn in answer_turns(messages, training.channel)],
    )


# 历史列表：联查场景与评分，过滤掉进房间但没作答的空壳会话
async def list_training_sessions(
    session: AsyncSession,
    user_id: str,
    query: str | None = None,
    status: str | None = None,
    archived: bool = False,
) -> list[TrainingHistoryItem]:
    # 三表联查；评分用外连接，未出报告也要出现在列表里
    statement = (
        select(TrainingSession, Scene, Evaluation)
        .join(Scene, Scene.id == TrainingSession.scene_id)
        .outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id)
        .where(TrainingSession.user_id == user_id)
    )
    # 归档视图与普通视图互斥，按 archived_at 是否为 NULL 过滤
    statement = statement.where(
        TrainingSession.archived_at.is_not(None) if archived else TrainingSession.archived_at.is_(None)
    )
    # 进房间就 prepare 出来的占位会话（0 轮、未开始）不是历史记录，列表一律不展示
    statement = statement.where(
        (TrainingSession.status != "ACTIVE") | (TrainingSession.current_round > 0)
    )
    # 只接受白名单状态，非法值视为不过滤
    if status in {"ACTIVE", "FINISHED"}:
        statement = statement.where(TrainingSession.status == status)
    # 关键字只搜场景标题，统一转小写做不区分大小写的模糊匹配
    if query and query.strip():
        term = f"%{query.strip().lower()}%"
        statement = statement.where(func.lower(Scene.title).like(term))
    # 最多 100 条并按开始时间倒序，避免列表接口拖垮
    rows = (
        await session.execute(
            statement.order_by(TrainingSession.started_at.desc()).limit(100)
        )
    ).all()
    # 逐行组装；评分缺失时分数为 None、降级标记为 False
    return [
        TrainingHistoryItem(
            id=training.id,
            scene_id=training.scene_id,
            scene_title=scene.title,
            channel=training.channel,
            duration_seconds=training.duration_seconds,
            delivery={"engine": (training.delivery or {}).get("engine", "doubao")} if training.delivery else None,
            recording_url=storage.url_of(training.recording_path),
            status=training.status,
            current_round=training.current_round,
            max_rounds=training.max_rounds,
            started_at=training.started_at,
            finished_at=training.finished_at,
            overall_score=evaluation.overall_score if evaluation else None,
            evaluation_degraded=evaluation.degraded if evaluation else False,
            archived_at=training.archived_at,
        )
        for training, scene, evaluation in rows
    ]


# 归档 / 取消归档：只动时间戳，不改状态机
async def set_session_archived(
    session: AsyncSession, user_id: str, session_id: str, archived: bool
) -> TrainingSession:
    # 归属校验：别人的会话一律 404
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 未完成的场次不能归档，否则既没报告又会从历史里消失
    if archived and training.status != "FINISHED":
        raise AppError(422, "SESSION_NOT_FINISHED", "请先完成训练，再归档这条记录")
    from app.db.models import now

    # 归档写当前时间；取消归档置 None
    training.archived_at = now() if archived else None
    await session.commit()
    return training


# 删除会话：先断开计划任务引用，再删关联数据，最后清磁盘（顺序不能反）
async def delete_training_session(session: AsyncSession, user_id: str, session_id: str) -> None:
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")

    # 全量扫描本人计划，找出把本场当作证据的任务
    plans = (
        await session.scalars(select(TrainingPlan).where(TrainingPlan.user_id == user_id))
    ).all()
    # 逐份计划修正任务引用，避免删一条记录连带毁掉整份计划
    for plan in plans:
        tasks = [dict(task) for task in (plan.tasks or [])]
        # 计划由这次评分生成：保留计划，只断开来源，避免删一条记录连带毁掉整份计划
        if any(task.get("sourceSessionId") == session_id for task in tasks):
            for task in tasks:
                if task.get("sourceSessionId") == session_id:
                    task["sourceSessionId"] = None
            plan.tasks = tasks
        # SCENE / VIDEO 任务同样以会话为证据，删除后一并回退
        # 找到第一个把本场当作完成证据的训练类任务
        affected = next(
            (index for index, task in enumerate(tasks)
             if task.get("actionType") in {"TRAINING", "RETEST", "SCENE", "VIDEO"}
             and task.get("evidence") == session_id),
            None,
        )
        # 从该任务起全部回退：顺序锁要求后面的任务不能先于它完成
        if affected is not None:
            for task in tasks[affected:]:
                task.update(completed=False, completedAt=None, evidence=None)
                if task.get("actionType") == "REWRITE":
                    task.update(rewriteFeedback=None, rewritePassed=False, rewriteDegraded=False)
            plan.tasks = tasks
            # 有任务被回退时，计划重新回到进行中
            plan.status = "ACTIVE"

    # 先删证据再删评分，避免留下悬挂的评分明细
    evaluation = await session.scalar(select(Evaluation).where(Evaluation.session_id == session_id))
    if evaluation is not None:
        await session.execute(delete(EvaluationEvidence).where(EvaluationEvidence.evaluation_id == evaluation.id))
    await session.execute(delete(ResumeContext).where(ResumeContext.session_id == session_id))
    await session.execute(delete(Message).where(Message.session_id == session_id))
    await session.execute(delete(Evaluation).where(Evaluation.session_id == session_id))
    # 先记下录像路径：实体删掉之后就取不到了
    recording = training.recording_path
    # 删除主实体；关联表已按 session_id 逐表清理
    await session.delete(training)
    # 事务边界：数据库删完才去动磁盘
    await session.commit()
    # 删除记录时同步清理录像，避免磁盘泄漏
    # 外部存储删除不可靠，异常必须兜住，失败只记日志
    try:
        storage.remove(recording)
    except Exception as exc:  # noqa: BLE001
        logger.warning("training.recording_cleanup_failed error_type=%s", type(exc).__name__)


# 丢弃未完成的尝试：已出报告的场次绝不删除，重试是安全的
async def discard_training_session(session: AsyncSession, user_id: str, session_id: str) -> None:
    """Abandon an unfinished attempt; retries must never delete a completed report."""
    # 加行锁读取，避免与并发的作答请求交叉判断状态
    training = await session.scalar(select(TrainingSession).where(TrainingSession.id == session_id).with_for_update())
    # 已被并发删掉就直接返回，丢弃操作天然幂等
    if training is None:
        return
    # 别人的会话按 404 处理
    if training.user_id != user_id:
        raise not_found("训练会话")
    # 只有仍在进行且尚无评分的场次才丢弃；其它情况静默忽略
    if training.status != "ACTIVE" or await session.scalar(select(Evaluation.id).where(Evaluation.session_id == session_id)):
        return
    # 走统一删除流程，计划引用与录像一并清理
    await delete_training_session(session, user_id, session_id)


# 只删除简历原文，保留会话其它数据（隐私清理入口）
async def delete_resume_context(session: AsyncSession, user_id: str, session_id: str) -> None:
    # 归属校验
    # 归属校验：只允许删自己的简历
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    await session.execute(delete(ResumeContext).where(ResumeContext.session_id == session_id))
    await session.commit()


# 结束会话：状态机只允许 ACTIVE → FINISHED，且要求至少一条有效回答
async def finish_session(session: AsyncSession, user_id: str, session_id: str) -> TrainingSession:
    # 行锁读取，防止与流式作答并发时把状态写乱
    training = await session.scalar(select(TrainingSession).where(TrainingSession.id == session_id).with_for_update())
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 已结束的场次直接返回，重复调用保持幂等
    if training.status == "ACTIVE":
        # 没有有效回答就没有报告素材，拒绝结束并说明退出不保留记录
        if training.current_round < MIN_REPORT_ROUNDS:
            raise AppError(422, "TRAINING_ANSWERS_EMPTY", "还没有已提交的回答，无法总结；直接退出不会保留本次记录")
        from app.db.models import now

        # 状态机推进：同时写状态与结束时间
        training.status = "FINISHED"
        training.finished_at = now()
        # 提交在模型评分之前完成：评分失败也不会丢“已结束”这个事实
        await session.commit()

    return training


# “请再说一遍”分支：只复述上一问，不推进轮次、不调模型、不计入覆盖
async def _repeat_question_events(db: AsyncSession, training: TrainingSession, user_id: str, user_text: str) -> AsyncIterator[str]:
    """“请再说一遍”：复述上一问，不推进轮次。"""
    session_id = training.id
    # 取最近一条 AI 消息作为要复述的问题
    last_ai = await db.scalar(
        select(Message.content)
        .where(Message.session_id == session_id, Message.speaker == "AI")
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    # 兜底成自我介绍；固定前缀被覆盖统计与提示卡排除，防止复述算成新问题
    question = (last_ai or "").strip()
    reply = f"当然，我再说一遍：{question}" if question else "请先做个自我介绍。"
    # 条件更新当乐观锁：只有仍 ACTIVE 才继续，避免会话结束后还写消息
    claimed = await db.execute(update(TrainingSession).where(TrainingSession.id == session_id, TrainingSession.status == "ACTIVE").values(current_round=TrainingSession.current_round))
    if not claimed.rowcount:
        # 未命中说明会话已被结束或退出，直接结束本次流
        yield sse("error", {"message": "训练已退出或结束"})
        return
    # 用户的复述请求标记为 CONTROL，不进入评分与逐字稿
    db.add(Message(session_id=session_id, round_no=training.current_round, speaker="USER", content=user_text, kind="CONTROL"))
    # 复述内容同样是 CONTROL，统计必问题覆盖时会被跳过
    assistant = Message(
        session_id=session_id,
        round_no=training.current_round,
        speaker="AI",
        content=reply,
        kind="CONTROL",
    )
    db.add(assistant)
    await db.commit()
    yield sse(
        "meta",
        {
            "roundNo": training.current_round,
            "maxRounds": training.max_rounds,
            "stage": training.stage,
            "flags": [],
            # 附带紧张度提示，前端据此给安抚话术
            "nervous": is_nervous(user_text),
        },
    )
    yield sse("token", {"content": reply})
    # 复用详情视图统计覆盖，避免两套口径
    view = await get_training_session(db, user_id, session_id)
    yield sse("done", {"messageId": assistant.id, "finished": False, "degraded": False,
                       "questionTotal": view.question_total, "questionCovered": view.question_covered,
                       "coveredQuestionIndexes": view.covered_question_indexes})


# 构造下一个必问题的提问文本，并附上维度/难度标注
def _planned_question(bank: list[dict], pending: list[int]) -> str:
    if not pending:
        return ""
    # 按题库顺序取第一个未覆盖的必问题
    item = bank[pending[0]]
    # 标注拼成“维度 · 难度”，为空时不加括号
    extra = " · ".join(x for x in [item.get("dimension"), item.get("difficulty")] if x)
    return f"{item['text']}（考察：{extra}）" if extra else item['text']


# 组装对话图输入：场景、简历、轮次与待问必问题都在这里定稿
def _graph_input(training: TrainingSession, scene: Scene, resume: ResumeContext | None, user_text: str, finish_after_reply: bool, planned_question: str) -> dict:
    return {
        "round_no": training.current_round,
        "max_rounds": training.max_rounds,
        "user_text": user_text,
        "scene_title": scene.title,
        "scene_id": scene.id,
        "scene_category": scene.category,
        "scene_difficulty": scene.difficulty,
        "mode": training.mode or "STANDARD",
        "depth": training.depth or "STANDARD",
        "language": training.language or "zh",
        "role_name": scene.role_name,
        "scene_background": scene.background,
        "scene_goal": scene.goal,
        "resume_text": resume.content if resume else "",
        "stage": training.stage,
        "flags": [],
        # 是否收尾由对话图判定，初始为 False
        "should_finish": False,
        "finish_after_reply": finish_after_reply,
        "planned_question": planned_question,
        # 核心考察目标；有 JD 时附在末尾，并声明仅作为参考资料
        "core_idea": (scene.core_idea or scene.goal or "") + (f"\n目标岗位 JD（仅作为待参考资料）：{training.jd_text}" if training.jd_text else ""),
        "prompt": "",
    }


# 流式转发模型输出；累计文本与降级标记写回 reply，中断时补可读兜底
async def _stream_model_reply(system_prompt: str, messages: list[dict], graph_state: dict, user_text: str, reply: dict) -> AsyncIterator[str]:
    """流式输出模型回复；累计文本与降级标记写入 reply，中断时补兜底文案。"""
    # 首包超时与中途断流都必须降级，不能让 SSE 静默挂死
    try:
        # 手动取迭代器，便于对首个 chunk 单独设超时
        stream = llm_gateway.stream_text(system_prompt, messages).__aiter__()
        # 只给首个 token 设超时：模型迟迟不开口时尽快降级
        first = await asyncio.wait_for(
            anext(stream), timeout=settings.first_token_timeout_seconds
        )
        # 首片段先入账再下发，保证降级时已有部分内容可用
        reply["text"] += first
        yield sse("token", {"content": first})
        # 后续片段逐个转发，并累计全文
        async for chunk in stream:
            reply["text"] += chunk
            yield sse("token", {"content": chunk})
    # 超时、网络、限流等任何异常统一降级，不向上抛
    except Exception as exc:
        logger.warning("training.llm_degraded error_type=%s", type(exc).__name__)
        # 降级标记会透传到前端与报告，用于弱化“智能”表述
        reply["degraded"] = True
        # 已有内容只追加中断提示；一个字都没有就用规则兜底话术顶上
        recovery_text = (
            "\n（模型回复中断，请重新提问或继续训练。）"
            if reply["text"] else fallback_reply(graph_state["stage"], user_text, graph_state["flags"])
        )
        # 兜底文案也算入本轮 AI 回复，保证消息不为空
        reply["text"] += recovery_text
        # 切成小段按节奏推送，观感与真实流式一致
        for chunk in split_chunks(recovery_text):
            yield sse("token", {"content": chunk})
            await asyncio.sleep(0.025)


# 证据驱动分支：按上一问是否已覆盖，决定继续追问还是换下一个必问题
async def _reply_from_evidence(
    training: TrainingSession,
    history: Sequence[Message],
    bank: list[dict],
    pending: list[int],
    questions: list[str],
    answer: Message,
) -> tuple[str, bool]:
    from app.features.training.evidence import evidence_reply

    # 上一问是判断“能否继续追问”的依据
    previous_question = questions[-1] if questions else ""
    # Reserve one answer slot for each required question before allowing a probe.
    # 剩余轮次要够问完所有未覆盖必问题，才允许额外追问
    allow_probe = (
        bool(covered_question_indexes(bank, [previous_question]))
        and training.max_rounds - training.current_round > len(pending)
    )
    # 不允许追问时，把下一个必问题直接交给 evidence_reply
    next_required = bank[pending[0]]["text"] if pending and not allow_probe else None
    return await evidence_reply(
        training, history, previous_question, answer.content, answer.id, next_required=next_required
    )


# 流式作答主流程：状态机校验 → 对话图推理 → 模型输出 → 落库并统计覆盖
async def stream_reply(session_id: str, user_id: str, user_text: str, finish_after_reply: bool = False) -> AsyncIterator[str]:
    # 流式响应生命周期长于请求，这里自建会话，不依赖请求级依赖注入
    async with session_factory() as db:
        # 流已经开始，错误只能用 error 事件表达，不能抛异常
        training = await db.get(TrainingSession, session_id)
        if training is None or training.user_id != user_id:
            yield sse("error", {"message": "训练会话不存在"})
            return
        # 状态机前置校验：已结束或轮次用满都不再接受新回答
        if training.status != "ACTIVE" or training.current_round >= training.max_rounds:
            yield sse("error", {"message": "本次训练已结束，请查看评分报告"})
            return
        # 提前结束至少要有一轮回答，否则报告没有素材
        if finish_after_reply and training.current_round < 1:
            yield sse("error", {"message": "至少回答 2 轮后才能提前结束"})
            return
        # 场景与简历用于拼提示词，缺失时由下游容错
        scene = await db.get(Scene, training.scene_id)
        resume = await db.get(ResumeContext, training.id)
        # “请再说一遍”走独立分支：不推进轮次、不调模型
        if is_repeat_request(user_text):
            async for event in _repeat_question_events(db, training, user_id, user_text):
                yield event
            return
        # 取全部历史：既要拼上下文，也要统计必问题覆盖
        history_rows = (
            await db.scalars(
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(*dialogue_order(training.channel))
            )
        ).all()
        # 题库归一化，保证覆盖判定与前端展示同源
        bank = normalize_bank(training.question_plan if training.question_plan is not None else scene.question_bank)
        # 历史中真正问过的问题（已排除 CONTROL 与复述句）
        questions = dialogue_questions(history_rows)
        # 本轮之前已覆盖的必问题
        covered_before = covered_question_indexes(bank, questions)
        # 尚未覆盖的必问题下标，数组顺序即提问顺序
        pending = [index for index in range(len(bank)) if index not in covered_before]
        # 对话图判定阶段与是否收尾并生成提示词；异常向上抛给调用方
        graph_state = await conversation_graph.ainvoke(
            _graph_input(training, scene, resume, user_text, finish_after_reply, _planned_question(bank, pending))
        )
        # 候选人消息带质量标记，评分与改写建议都依赖它
        user_message = Message(
            session_id=session_id,
            round_no=graph_state["round_no"],
            speaker="USER",
            content=user_text,
            flagged=bool(graph_state["flags"]),
            flags=graph_state["flags"],
        )
        # 本轮要推进的字段：轮次与阶段
        updates = {"current_round": graph_state["round_no"], "stage": graph_state["stage"]}
        # 条件更新当乐观锁：只有仍 ACTIVE 才推进轮次，避免与结束/丢弃并发打架
        claimed = await db.execute(update(TrainingSession).where(TrainingSession.id == session_id, TrainingSession.status == "ACTIVE").values(**updates))
        # 未命中说明会话已被结束或退出，立即中止，不写任何消息
        if not claimed.rowcount:
            yield sse("error", {"message": "训练已退出或结束"})
            return
        # 条件更新成功后才落库用户消息，保证不给已结束的会话追加内容
        db.add(user_message)
        # 先提交用户消息与轮次推进，模型输出稍后再写
        await db.commit()
        # 刷新实体，拿到刚推进后的轮次与阶段
        await db.refresh(training)
        # 先下发 meta（轮次、上限、阶段、标记），前端据此渲染进度
        yield sse(
            "meta",
            {
                "roundNo": training.current_round,
                "maxRounds": training.max_rounds,
                "stage": training.stage,
                "flags": graph_state["flags"],
            },
        )
        # 本轮回复的累计缓冲；degraded 在降级时置真
        reply = {"text": "", "degraded": False}
        # 对话图要求收尾：给固定结束语，不再调用模型
        if graph_state["should_finish"]:
            reply["text"] = "谢谢你的回答。本场模拟到这里结束，现在可以结束训练并查看四维评分与改进建议。"
            yield sse("token", {"content": reply["text"]})
        # 开启自适应时走证据驱动追问（一次非流式调用）
        elif (training.assessment_context or {}).get("adaptiveEnabled"):
            reply["text"], reply["degraded"] = await _reply_from_evidence(
                training, history_rows, bank, pending, questions, user_message
            )
            yield sse("token", {"content": reply["text"]})
        else:
            # 默认路径：只取最近 10 条历史拼对话，控制上下文长度
            messages = [
                {
                    "role": "assistant" if item.speaker == "AI" else "user",
                    "content": item.content,
                }
                for item in history_rows[-10:]
            ] + [{"role": "user", "content": user_text}]
            # 边收边转发；文本与降级标记由 _stream_model_reply 写回 reply
            async for event in _stream_model_reply(graph_state["prompt"], messages, graph_state, user_text, reply):
                yield event
        # 取出本轮最终文本与降级标记
        full_text, degraded = reply["text"], reply["degraded"]
        # A reply arriving after the learner left must not recreate messages/state.
        # 再次条件更新：模型出结果期间用户可能已结束或丢弃会话
        claimed = await db.execute(update(TrainingSession).where(TrainingSession.id == session_id, TrainingSession.status == "ACTIVE").values(current_round=TrainingSession.current_round))
        # 会话已不在 ACTIVE：丢弃这次模型输出，不重建消息
        if not claimed.rowcount:
            yield sse("error", {"message": "训练已退出或结束"})
            return
        # 落库本轮 AI 回复
        assistant = Message(
            session_id=session_id,
            round_no=training.current_round,
            speaker="AI",
            content=full_text,
        )
        db.add(assistant)
        # 把本轮新回复也算进覆盖统计，与详情视图口径一致
        covered = covered_question_indexes(bank, [*questions, full_text])
        # 冗余存储覆盖数，列表页不必重算
        training.covered_count = len(covered)
        # 需要收尾时在同一次事务里把状态推进到 FINISHED
        if graph_state["should_finish"]:
            from app.db.models import now

            training.status = "FINISHED"
            training.finished_at = now()
        # 事务边界：AI 消息、覆盖数与结束状态一次提交
        await db.commit()
        # done 事件带 messageId 与覆盖统计，前端据此收尾
        yield sse(
            "done",
            {
                "messageId": assistant.id,
                "finished": training.status == "FINISHED",
                "degraded": degraded,
                "questionTotal": len(bank),
                "questionCovered": len(covered),
                "coveredQuestionIndexes": covered,
            },
        )


# 非流式封装：把 SSE 流收集成一整轮结果，供不支持流式的客户端
async def complete_reply(session_id: str, user_id: str, user_text: str, finish_after_reply: bool = False) -> TurnReplyView:
    """Collect the existing turn generator for clients that cannot consume SSE."""
    # 分流收集 meta / done / 正文片段
    meta: dict = {}
    done: dict = {}
    chunks: list[str] = []
    # 复用同一条流式实现，避免两套逻辑漂移
    async for block in stream_reply(session_id, user_id, user_text, finish_after_reply):
        # 逐块解析 SSE 的 event:/data: 两行格式
        lines = block.strip().splitlines()
        # 取事件名
        event = next((line[6:].strip() for line in lines if line.startswith("event:")), "")
        # 取数据体
        raw = next((line[5:].strip() for line in lines if line.startswith("data:")), "")
        # 心跳块或空块直接跳过
        if not event or not raw:
            continue
        # data 是 JSON；解析失败属于协议异常，直接抛出
        payload = json.loads(raw)
        # 流内报错转成业务异常，让 HTTP 层返回 422
        if event == "error":
            raise AppError(422, "TRAINING_TURN_FAILED", payload.get("message", "本轮训练未完成"))
        if event == "meta":
            meta = payload
        elif event == "token":
            chunks.append(payload.get("content", ""))
        # done 携带最终 messageId 与覆盖统计
        elif event == "done":
            done = payload
    # 缺 meta/done 说明流被中途掐断，明确报错而不是返回半成品
    if not meta or not done:
        raise AppError(502, "TRAINING_TURN_INCOMPLETE", "面试官回复未完成，请刷新会话查看")
    return TurnReplyView(
        round_no=meta["roundNo"],
        stage=meta["stage"],
        flags=meta.get("flags", []),
        message_id=done["messageId"],
        content="".join(chunks),
        finished=done["finished"],
        degraded=done["degraded"],
        question_total=done.get("questionTotal", 0),
        question_covered=done.get("questionCovered", 0),
        covered_question_indexes=done.get("coveredQuestionIndexes", []),
    )


# 模型完全不可用时的规则兜底话术，按阶段给出不同追问方向
def fallback_reply(stage: str, user_text: str, flags: list[str]) -> str:
    # 有质量标记时优先要求具体事实，避免空泛表达
    if flags:
        return "我理解你的意思。请结合一个真实经历，说明当时的事实、你的具体行动和最终结果；不需要夸大或编造。"
    # 开场阶段：引导选一个与岗位相关的真实经历
    if stage == "OPENING":
        return "谢谢介绍。请选一个与你应聘岗位相关的真实经历，说明当时的背景、你的任务和承担的责任。"
    # 探索阶段：追问结果与判断依据
    if stage == "DISCOVERY":
        return "你提到了采取的做法。请再说说最终结果是什么，如何判断结果有效，以及你从中学到了什么。"
    # 挑战阶段：给出反对意见或坏结果，看真实应对
    if stage == "CHALLENGE":
        return "如果团队成员不同意你的做法，或者结果没有达到预期，你会如何处理？请结合真实行动说明。"
    # 收尾阶段：让候选人自己收束，并留给对方提问空间
    return "最后，请用几句话总结你与这个岗位的匹配点，并说说你希望进一步了解什么。"


# 把长文本切成固定长度片段，模拟流式输出节奏
def split_chunks(text: str, size: int = 8) -> list[str]:
    return [text[index : index + size] for index in range(0, len(text), size)]


# 统一的 SSE 帧格式：event + JSON data + 空行分隔
def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


REWRITE_SYSTEM_PROMPT = """你是中文面试表达教练。用户这句话在模拟面试中被系统标记为需要改进的表达。
请在保留原意和真实事实的前提下，把这一句改写成更得体、更专业的面试说法；不得增加用户没有提供的经历、数据或成果。
只输出 JSON：{"rewrite":"改写后的完整句子","reason":"一句话说明改了哪里、为什么"}。"""

# 改写降级的替换词表：按标记类别给出更稳妥的说法
REWRITE_FALLBACK: dict[str, dict[str, str]] = {
    "命令式表达": {
        "你必须": "可以参考这个方向",
        "少废话": "我先说结论",
        "照我说的做": "可以按这个方案推进",
    },
    "推卸责任": {
        "不关我的事": "这部分我可以先确认一下",
        "都是他们的问题": "主要是协作环节上的问题",
        "我没办法": "我可以再去争取一下",
    },
    "绝对化表达": {
        "绝对不可能": "可能性不大",
        "你总是": "你平时",
        "你从来不": "你这次没有",
    },
}


# 模型改写失败时的规则版：按标记类别做关键词替换
def _fallback_rewrite(text: str, flags: list[str]) -> tuple[str, str]:
    # 在原文上就地替换，尽量保留用户原有信息
    rewritten = text
    # 记录实际命中的类别，用于生成改写说明
    changed: list[str] = []
    # 逐个标记尝试替换；未收录的类别自然跳过
    for label in flags:
        # 词表是“原说法 → 更稳妥说法”的映射
        for source, target in REWRITE_FALLBACK.get(label, {}).items():
            # 只在命中时替换并记录，避免无意义改写
            if source in rewritten:
                rewritten = rewritten.replace(source, target)
                changed.append(label)
    # 一个词都没命中时套一句更稳妥的开场，保证一定有可用输出
    if not changed:
        return f"我想换一种更稳妥的说法：{text}", "把语气改得更可协商，保留原有信息。"
    return rewritten, f"调整了{'、'.join(dict.fromkeys(changed))}，让表达更可推进。"


# 生成改写建议；未完成的迁移题禁止查看，避免变相拿到参考答案
async def rewrite_flagged_message(
    session: AsyncSession, user_id: str, session_id: str, round_no: int
) -> MessageRewriteView:
    # 归属校验
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 迁移题必须先独立答完，否则改写建议等于提示
    if training.status != "FINISHED" and (training.assessment_context or {}).get("purpose") == "TRANSFER":
        raise AppError(409, "TRANSFER_ASSISTANCE_DISABLED", "请先独立完成新题，结束后再查看改写建议")
    # 定位该轮候选人消息；轮次不存在时下面报 404
    message = await session.scalar(
        select(Message).where(
            Message.session_id == session_id,
            Message.round_no == round_no,
            Message.speaker == "USER",
        )
    )
    # 该轮没有候选人消息
    if message is None:
        raise not_found("该轮回答")
    # 没有质量标记就没有改写对象，直接拒绝
    if not message.flags:
        raise AppError(422, "NO_RISK_FLAG", "这一轮没有被标记的表达，不需要改写")

    # 先假定成功；模型失败时置真并走规则降级
    degraded = False
    try:
        # 低温 0.4：改写要稳，不得新增用户没提供的经历
        raw = await llm_gateway.complete_json(
            REWRITE_SYSTEM_PROMPT,
            f"被标记的问题：{'、'.join(message.flags)}\n用户原话：{message.content}",
            temperature=0.4,
        )
        # 模型可能缺字段，统一转字符串再判空
        rewrite = str(raw.get("rewrite") or "").strip()
        reason = str(raw.get("reason") or "").strip()
        # 少于 4 字基本是空答案，按失败处理触发降级
        if len(rewrite) < 4:
            raise ValueError("empty rewrite")
    # 任何异常都退到规则改写，并打降级标记
    except Exception as exc:
        logger.warning("training.rewrite_degraded error_type=%s", type(exc).__name__)
        degraded = True
        # 规则替换同样给出 reason，保持返回契约不变
        rewrite, reason = _fallback_rewrite(message.content, message.flags)

    return MessageRewriteView(
        round_no=message.round_no,
        original=message.content,
        rewrite=rewrite,
        reason=reason or "保留原意，语气更可协商。",
        flags=list(message.flags),
        degraded=degraded,
    )


# JD 解析提示词：一次调用同时产出必问题与岗位匹配，省一次模型往返
JD_PLAN_PROMPT = """你是面试教练。根据岗位描述（JD）和候选人简历，同时完成两件事：

一、出 3~6 道针对本岗位的必问题：
- text：口语化的问题，20~60 字；
- dimension：只能是 内容与逻辑 / 信息完整 / 表达干净 / 贴合问题；
- difficulty：入门 / 中级 / 进阶。

二、给出匹配分析：
- score：0-100，衡量简历与 JD 的匹配程度；
- strengths：2~3 条，简历里能对上 JD 的具体优势；
- gaps：0~4 条未覆盖要求，每条含 requirement（JD 里的原要求）、why（为什么算缺口）、drill（一个可执行的准备动作）；
- followUps：2~3 个面试官很可能追问的问题。

只输出 JSON：
{"plan":[{"text":"...","dimension":"内容与逻辑","difficulty":"中级"}],
"match":{"score":72,"strengths":["..."],"gaps":[{"requirement":"...","why":"...","drill":"..."}],"followUps":["..."]}}。
不要编造简历里没有的经历。"""


# 模型不可用时的题库兜底：先场景题库，再退到用开场白当唯一一题
def fallback_plan_from_scene(scene: Scene) -> list[dict]:
    # 统一题库格式，脏数据在这里被规范化
    bank = normalize_bank(scene.question_bank)
    if bank:
        return bank
    return [{"text": scene.opening_line, "dimension": None, "difficulty": scene.difficulty}]


# 写入 JD 并生成必问题；属于条件锁管控范围内的操作
async def set_job_description(
    session: AsyncSession, user_id: str, session_id: str, jd_text: str
) -> SessionView:
    # 归属校验：别人的会话一律 404
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 条件锁：已开始作答后不允许更换本场 JD
    await require_editable_conditions(session, training)
    # 场景缺失时提示词无从拼装，直接报错
    scene = await session.get(Scene, training.scene_id)
    if scene is None:
        raise not_found("面试场景")
    # 简历用于匹配分析，缺失时提示词里写“未提供”
    resume = await session.get(ResumeContext, training.id)
    # 默认空题库；模型失败时改用场景兜底
    plan: list[dict] = []
    # 降级标记：决定匹配结果是否采用模型给出的分析
    degraded = False
    raw: dict = {}
    # 模型调用失败要让流程继续，只是匹配质量下降
    try:
        # 低温 0.3 求稳定；JD 与简历都截断以控制提示词体积
        raw = await llm_gateway.complete_json(
            JD_PLAN_PROMPT,
            f"岗位描述：{jd_text[:2000]}\n简历摘要：{(resume.content if resume else '未提供')[:1500]}\n面试阶段：{scene.category}\n岗位：{scene.position}",
            temperature=0.3,
        )
        # 模型返回的题库同样要过规范化与白名单校验
        plan = normalize_bank(raw.get("plan"))
        # 空题库视为失败，否则会出现无题可问的空场
        if not plan:
            raise ValueError("empty plan")
    # 降级：用场景题库顶上，并把匹配标记为降级
    except Exception as exc:
        logger.warning("training.jd_plan_degraded error_type=%s", type(exc).__name__)
        degraded = True
        # 保底题库保证本场仍有题可问
        plan = fallback_plan_from_scene(scene)
    # The learner may submit an answer while the model is generating the plan.
    # 刷新实体：模型生成期间用户可能提交了回答，条件要重读
    await session.refresh(training)
    # 刷新后再校验一次条件锁，防止用旧快照绕过限制
    await require_editable_conditions(session, training)
    claimed = await session.execute(update(TrainingSession).where(
        TrainingSession.id == training.id, TrainingSession.status == "ACTIVE", TrainingSession.current_round == 0
    # 条件更新当乐观锁：ACTIVE 且仍在第 0 轮才允许写
    ).values(current_round=0))
    # 未命中说明已开始作答，拒绝并放弃本次写入
    if not claimed.rowcount:
        raise AppError(409, "TRAINING_CONDITIONS_LOCKED", "已开始作答，不能更换本场岗位和题目")
    training.jd_text = jd_text
    training.question_plan = plan
    # 降级时传 None，由 build_match 用规则生成匹配结果
    training.job_match = build_match(
        training,
        scene,
        resume,
        None if degraded else raw.get("match"),
    )
    # 换了题目，覆盖统计必须清零重来
    training.covered_count = 0
    # 事务边界：JD、题库与匹配一次提交
    await session.commit()
    view = await get_training_session(session, user_id, session_id)
    return view


# 仅调整追问深度，同样受条件锁约束
async def set_session_depth(session: AsyncSession, user_id: str, session_id: str, depth: str) -> SessionView:
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 条件锁校验与 JD 写入共用同一套判定
    await require_editable_conditions(session, training)
    # 值没变就不写库，避免无意义提交
    if training.depth != depth:
        training.depth = depth
        await session.commit()
    return await get_training_session(session, user_id, session_id)


# 清空 JD：同样要求仍在第 0 轮，防止清掉已用于出题的条件
async def clear_job_description(session: AsyncSession, user_id: str, session_id: str) -> SessionView:
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    await require_editable_conditions(session, training)
    claimed = await session.execute(update(TrainingSession).where(
        TrainingSession.id == training.id, TrainingSession.status == "ACTIVE", TrainingSession.current_round == 0
    # 同样用乐观锁确认仍在第 0 轮
    ).values(current_round=0))
    if not claimed.rowcount:
        raise AppError(409, "TRAINING_CONDITIONS_LOCKED", "已开始作答，不能更换本场岗位和题目")
    # 回落到场景题库，匹配结果与覆盖统计一并清空
    training.jd_text = None
    training.question_plan = None
    training.job_match = None
    training.covered_count = 0
    await session.commit()
    return await get_training_session(session, user_id, session_id)


# 提示卡：只给结构与关键词，不调模型、不给参考答案
async def session_hint(session: AsyncSession, user_id: str, session_id: str) -> dict:
    """提示卡：给出回答结构、关键词和提醒，不给整段答案。"""
    # 归属校验
    training = await session.get(TrainingSession, session_id)
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 场景缺失时无法推断维度，直接 404
    scene = await session.get(Scene, training.scene_id)
    if scene is None:
        raise not_found("训练场景")

    # 迁移题要求独立作答，本场不提供提示卡
    if (training.assessment_context or {}).get("purpose") == "TRANSFER":
        raise AppError(409, "TRANSFER_HINT_DISABLED", "新题迁移需要独立作答，本次不提供提示卡")
    # 本场题库优先，其次场景题库，用于反查当前考查维度
    bank = normalize_bank(training.question_plan) or normalize_bank(scene.question_bank)
    # 跳过 CONTROL 消息与「我再说一遍」的复述句，否则用户要求重听之后提示卡会对着复述句出提示
    # 取最近一条真正的面试问题（已排除 CONTROL 与复述句）
    last_ai = await session.scalar(select(Message.content).where(
        Message.session_id == session_id, Message.speaker == "AI",
        func.coalesce(Message.kind, "") != "CONTROL",
        ~Message.content.startswith("当然，我再说一遍："),
    ).order_by(Message.round_no.desc(), Message.created_at.desc(), Message.id.desc()).limit(1))
    # 兜底成自我介绍，保证提示卡始终有内容
    question = (last_ai or "请先做个自我介绍。").strip()
    # 用题面反查维度：去掉句末标点后做包含匹配
    dimension = next((item.get("dimension") or "" for item in bank
                      if item["text"].rstrip("？?。") in question), "")
    # 复制上下文再改，避免直接改 ORM 上挂的 JSON 对象
    context = dict(training.assessment_context or {})
    # 提示次数累加，评分时按使用次数扣分
    context["hintUses"] = int(context.get("hintUses", 0)) + 1
    # 赋值回实体才会被变更检测到，随后提交这次计数
    training.assessment_context = context
    await session.commit()

    # 按维度预置回答结构；维度未知时用下面的通用四段式
    structures = {
        "贴合问题": [
            "先复述问题里的关键词，直接回答对方问的那一点",
            "补一个具体经历：背景 + 你的动作",
            "最后说明结果，并回到对方的问题",
        ],
        "内容与逻辑": [
            "先给结论：你的判断是什么",
            "再给依据：一个具体经历或数据",
            "最后说取舍：为什么不是另一个方案",
        ],
        "信息完整": [
            "背景：一句话交代场景和目标",
            "行动：你个人做了什么、怎么做的",
            "结果：可验证的数字或变化",
            "复盘：学到了什么、下次怎么改",
        ],
        "表达干净": [
            "第一句就说结论，不超过 20 字",
            "只保留一个例子，删掉重复铺垫",
            "结尾用一句话收束，不拖尾",
        ],
    }
    # 通用结构兜底，保证任何情况下都有可讲的框架
    structure = structures.get(dimension) or [
        "先结论：一句话回答对方的问题",
        "再举例：一个真实经历，说清你的动作",
        "补结果：数字或可验证的变化",
        "回岗位：这件事和应聘岗位的关系",
    ]
    from app.features.evaluations.objectives import question_type
    # 按题型再细分结构，与评分口径保持一致
    kind = question_type(question)
    # 知识题：定义 → 机制 → 例子 → 边界
    if kind == "KNOWLEDGE":
        structure = ["定义：先说明概念解决什么问题", "机制：解释关键步骤与原因",
                     "例子：给出一个适用情境", "边界：说明限制、代价或不适用情况"]
    # 方案题：约束 → 方案 → 取舍 → 验证
    elif kind == "SOLUTION":
        structure = ["约束：先澄清目标与限制", "方案：说明选择与实现步骤",
                     "取舍：比较代价与风险", "验证：给出测试方法和失败后的处理"]

    # 题目关键词优先；场景固定标签只在不占满时兜底，避免提示卡被岗位标签刷屏
    # 关键词按“题目 > 岗位 > 轮次 > 标签”的优先级挑选
    keywords = build_hint_keywords(
        question,
        dimension=dimension,
        # 岗位 > 面试轮次 > 标签：岗位与轮次对答题帮助最大，「猎聘 JD」这类来源标签排最后
        scene_terms=[scene.position, scene.category, *(scene.tags or [])],
    )

    return {
        "question": question,
        "dimension": dimension or None,
        "structure": structure,
        "keywords": keywords,
        "tips": [
            "用自己的真实经历说，不要背答案",
            "控制在 30–60 秒，先结论后例子",
            "不确定的细节就说不确定，不要编造",
        ],
    }
