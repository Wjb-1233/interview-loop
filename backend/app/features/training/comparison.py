"""同题横向对比：同一道题在不同场次里的回答并排看。"""

from __future__ import annotations

from difflib import SequenceMatcher
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import not_found
from app.db.models import Evaluation, Message, TrainingSession
from app.features.training.answer_turns import answer_turns

# 题目相似度阈值，低于它就不算同一道题。
SIMILARITY = 0.55
# 归一化时要剔除的标点与空白字符。
PUNCT = re.compile(r"[\s，。！？、；：""''（）()《》〈〉…—·.!?;:'\"()\[\]{}-]")


def _normalize(text: str) -> str:
    # 题目里可能带「（考察：信息完整）」这样的后缀，比对前去掉
    cleaned = re.sub(r"（考察：[^）]*）", "", text or "")
    # 去掉标点空白后再比对，只在文字层面判断相似度。
    return PUNCT.sub("", cleaned)


# 两道题的文字相似度（0~1），用来跨场次对齐同一道题。
def _similar(left: str, right: str) -> float:
    # 先各自归一化，空文本的相似度按 0 处理。
    a, b = _normalize(left), _normalize(right)
    # 任一侧归一化后为空就没有可比性，直接判为不相似。
    if not a or not b:
        return 0.0
    # 用 difflib 的公共子序列比例作为相似度。
    return SequenceMatcher(None, a, b).ratio()


async def same_question_attempts(
    session: AsyncSession,
    user_id: str,
    session_id: str,
    round_no: int,
    limit: int = 5,
) -> list[dict]:
    # 先取当前场次并校验归属，避免越权查看他人的对比结果。
    current = await session.get(TrainingSession, session_id)
    # 场次不存在或不属于当前用户时统一按 404 处理。
    if current is None or current.user_id != user_id:
        raise not_found("训练会话")
    # 新题迁移场次要求独立作答，不参与横向对比。
    if (current.assessment_context or {}).get("purpose") == "TRANSFER":
        return []

    # 按对话顺序取本场消息，用于定位指定轮次的问答对。
    current_messages = (
        await session.scalars(
            select(Message).where(Message.session_id == session_id).order_by(Message.round_no, Message.created_at)
        )
    ).all()
    # 在本次作答里找到目标轮次的问答对，找不到就按题目缺失处理。
    current_turn = next((turn for turn in answer_turns(current_messages, current.channel) if turn.round_no == round_no), None)
    # 拿不到题目就没有对比基准，统一走下面的 404 分支。
    question = current_turn.question.content if current_turn else ""
    # 题目为空同样视为不存在，不返回空列表以免前端误判为「没有历史」。
    if not question:
        raise not_found("这一轮的题目")

    # 候选是同场景、已结束以外的历史场次，取最近 40 场控制查询量。
    candidates = (
        await session.scalars(
            select(TrainingSession)
            .where(
                TrainingSession.user_id == user_id,
                TrainingSession.scene_id == current.scene_id,
                TrainingSession.status == "FINISHED",
            )
            .order_by(TrainingSession.started_at.desc())
            .limit(40)
        )
    ).all()

    # 逐场比对后汇总的作答列表，达到 limit 即停止。
    attempts: list[dict] = []
    for item in candidates:
        # 迁移场次同样排除在外。
        if (item.assessment_context or {}).get("purpose") == "TRANSFER":
            continue
        if item.id == session_id:
            continue  # 当前这次不算「历史作答」
        # 取该场次消息并配出问答对，查询量已被上面的 40 场限制住。
        messages = (
            await session.scalars(
                select(Message).where(Message.session_id == item.id).order_by(Message.round_no, Message.created_at)
            )
        ).all()
        # 同一场次里只取与当前题目最相似的一条回答。
        for turn in answer_turns(messages, item.channel):
            # 相似度不足就不是同一道题，跳过以免错配。
            if _similar(question, turn.question.content) < SIMILARITY:
                continue
            # 空白回答没有对比价值，直接跳过。
            answer = turn.answer.content
            if not answer.strip():
                continue
            # 评分是可选数据，查不到时各分数留空而不是报错。
            evaluation = await session.scalar(select(Evaluation).where(Evaluation.session_id == item.id))
            # 组装一条对比记录，带上评分、轮次与渠道。
            attempts.append(
                {
                    "sessionId": item.id,
                    "startedAt": item.started_at.isoformat(),
                    "isCurrent": item.id == session_id,
                    "question": turn.question.content,
                    "answer": answer,
                    "roundNo": turn.round_no,
                    "overallScore": evaluation.overall_score if evaluation else None,
                    "scores": {
                        "logic": evaluation.logic_score,
                        "relevance": evaluation.relevance_score,
                        "correctness": evaluation.correctness_score,
                        "concision": evaluation.concision_score,
                    }
                    if evaluation
                    else None,
                    "channel": item.channel,
                }
            )
            break
        # 数量够了就停止扫描，避免在历史场次上做无谓查询。
        if len(attempts) >= limit:
            break

    # 按开始时间倒序，最近一次作答排在最前面。
    attempts.sort(key=lambda item: item["startedAt"], reverse=True)
    return attempts
