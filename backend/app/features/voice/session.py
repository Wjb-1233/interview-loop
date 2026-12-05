"""把一次语音对练的转写文本落成一个训练会话，接上现有评分链路。"""

from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError

from app.db.models import Message, Scene, TrainingSession
from app.features.scenes.service import get_scene
from app.features.scenes.taxonomy import normalize_bank
from app.features.training.transcript import transcript_delivery
from app.features.training.question_coverage import covered_question_indexes


def _coverage(scene: Scene, questions: list[str], bank_override: list[dict] | None = None) -> int:
    """Use the same actual-question rule as text interviews and reports."""
    # 题库可能来自场景默认值或会话快照，都先归一成标准结构再比对
    bank = normalize_bank(bank_override if bank_override is not None else scene.question_bank)
    return len(covered_question_indexes(bank, questions))


def _clean_turns(turns: list[dict]) -> tuple[list[tuple[str, str]], list[dict]]:
    """丢掉没有回答的轮次，返回 (问答对, 转写时间戳)。"""
    cleaned: list[tuple[str, str]] = []
    transcript = []
    # 逐轮清洗：用户没说话（答案为空）的轮次不参与评分
    for turn in turns:
        question = str(turn.get("question", "")).strip()
        answer = str(turn.get("answer", "")).strip()
        # 空答案直接丢弃，避免生成一对空问答污染评分
        if not answer:
            continue
        # 问题缺失时用占位文案补齐，保证消息结构始终成对
        cleaned.append((question or "请继续。", answer))
        # 轮次号按清洗后的顺序重排，前端时间轴才对得上
        transcript.append({"roundNo": len(cleaned), "startMs": turn.get("startMs"), "endMs": turn.get("endMs")})
    return cleaned, transcript


async def _same_dialogue_saved(session: AsyncSession, prepared: TrainingSession, cleaned: list[tuple[str, str]], channel: str) -> bool:
    """预建会话已有内容时，判断是否就是同一场对话的重复保存。"""
    # 按轮次与创建时间取已有消息，用于和本次提交逐条比对
    existing = (await session.scalars(select(Message).where(Message.session_id == prepared.id).order_by(Message.round_no, Message.created_at))).all()
    # 组装成 (问, 答) 序列：同一轮里 AI 与 USER 各一条
    old = [(next((m.content for m in existing if m.round_no == index and m.speaker == "AI"), ""), next((m.content for m in existing if m.round_no == index and m.speaker == "USER"), "")) for index in range(1, prepared.current_round + 1)]
    # 内容与渠道都一致，才算同一场对话的重复提交
    return old == cleaned and prepared.channel == channel


async def _adopt_prepared_session(
    session: AsyncSession, user_id: str, scene: Scene, prepared_session_id: str, training: TrainingSession,
    cleaned: list[tuple[str, str]], channel: str, duration_seconds: int | None, recording_path: str | None,
) -> tuple[TrainingSession, str | None]:
    """复用进房间时预建的会话。返回 (要落库的会话, 已保存时直接可返回的会话 id)。"""
    prepared = await session.get(TrainingSession, prepared_session_id)
    # 归属与场景都要对上，否则按「不存在」处理，避免越权复用他人会话
    if prepared is None or prepared.user_id != user_id or prepared.scene_id != scene.id:
        raise AppError(404, "SESSION_NOT_FOUND", "准备会话不存在")
    # 已有轮次说明保存过：同一场对话幂等返回，内容不同则按冲突拒绝
    if prepared.current_round:
        if await _same_dialogue_saved(session, prepared, cleaned, channel):
            return prepared, prepared.id
        raise AppError(409, "SESSION_ALREADY_SAVED", "本场面试已保存，请查看训练记录")
    # 非 ACTIVE（已结束/已评分）同样不允许再次写入
    if prepared.status != "ACTIVE":
        raise AppError(409, "SESSION_ALREADY_SAVED", "本场面试已保存，请查看训练记录")
    # 清掉准备阶段可能写入的占位消息，避免与本次真实对话重复
    await session.execute(delete(Message).where(Message.session_id == prepared.id))
    # 就地改写预建会话本身：id 不变，前端已拿到的会话号继续有效
    prepared.current_round = len(cleaned)
    prepared.covered_count = _coverage(scene, [question for question, _ in cleaned], prepared.question_plan)
    prepared.channel = channel
    prepared.duration_seconds = duration_seconds
    # 交付信息做浅合并：房间侧与本次分析的结果都保留
    prepared.delivery = {**(prepared.delivery or {}), **(training.delivery or {})}
    prepared.recording_path = recording_path
    return prepared, None


def _dialogue_messages(training_id: str, cleaned: list[tuple[str, str]]) -> list[Message]:
    # 把问答对展开成消息行：同一轮先 AI 后 USER，保证取消息时排序稳定
    messages = []
    for index, (question, answer) in enumerate(cleaned, start=1):
        messages.append(Message(session_id=training_id, round_no=index, speaker="AI", content=question))
        messages.append(Message(session_id=training_id, round_no=index, speaker="USER", content=answer))
    return messages


async def create_voice_session(
    session: AsyncSession,
    user_id: str,
    scene_id: str,
    turns: list[dict],
    duration_seconds: int | None = None,
    delivery: dict | None = None,
    engine: str = "doubao",
    channel: str = "VOICE",
    recording_path: str | None = None,
    prepared_session_id: str | None = None,
) -> str:
    # 先校验场景对当前用户可见，失败由 get_scene 抛 404
    scene = await get_scene(session, scene_id, user_id)
    # 空提交直接拒绝，不建空会话
    if not turns:
        raise AppError(422, "VOICE_SESSION_EMPTY", "这次通话没有可评分的对话内容")
    # 清洗后再判断一次：全是空答案同样没有可评分的内容
    cleaned, transcript = _clean_turns(turns)
    if not cleaned:
        raise AppError(422, "VOICE_SESSION_EMPTY", "这次通话没有可评分的回答")

    now = datetime.now(timezone.utc)
    # 语音通话结束时对话已完整，直接落成 ACTIVE/CLOSING，不经过逐轮追问状态机
    training = TrainingSession(
        user_id=user_id,
        scene_id=scene.id,
        status="ACTIVE",
        stage="CLOSING",
        current_round=len(cleaned),
        covered_count=_coverage(scene, [question for question, _ in cleaned]),
        question_plan=normalize_bank(scene.question_bank),
        channel=channel,
        duration_seconds=duration_seconds,
        delivery={**(delivery or {}), "engine": engine},
        recording_path=recording_path,
        started_at=now,
    )
    from app.features.training.rubrics import new_context
    # 评分上下文随会话固化，后续评分不再重新读取场景，历史结果也不会被改动影响
    training.assessment_context = new_context(scene, normalize_bank(scene.question_bank))
    # 有预建会话时复用原行；saved_id 非空表示重复提交，直接返回既存 id
    if prepared_session_id:
        training, saved_id = await _adopt_prepared_session(
            session, user_id, scene, prepared_session_id, training, cleaned, channel, duration_seconds, recording_path
        )
        if saved_id:
            return saved_id
    session.add(training)
    # 先 flush 拿到主键，后面的消息行要用它做外键
    await session.flush()

    messages = _dialogue_messages(training.id, cleaned)
    session.add_all(messages)
    # 消息也需要落库拿 id：转写交付信息要引用真实消息行
    await session.flush()
    # 转写交付信息依赖消息 id，因此必须在消息 flush 之后计算
    training.delivery = transcript_delivery({**(training.delivery or {}), "transcript": transcript}, messages, channel)
    # 唯一事务边界：会话与消息一起提交，任何一步失败整体回滚
    await session.commit()
    return training.id


async def latest_scene_title(session: AsyncSession, scene_id: str) -> str:
    title = await session.scalar(select(Scene.title).where(Scene.id == scene_id))
    # 场景被删除时回落到通用名称，前端标题不至于为空
    return title or "语音对练"
