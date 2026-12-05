"""个人数据导出：给学员一份可带走的 JSON（合规与信任）。

包含：账号资料、训练会话与逐轮原文、评分与证据、训练计划、话术、故事。
不包含：他人数据、内部管理字段、模型提示词。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Evaluation,
    EvaluationEvidence,
    Message,
    Scene,
    Script,
    TrainingPlan,
    TrainingSession,
    User,
)

SCHEMA_VERSION = 1


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


# 汇总该用户全量数据成一份可带走的 JSON；全程只读，不写库
async def export_user_data(session: AsyncSession, user: User) -> dict:
    # 以训练会话为主干，其余关联数据按需批量补齐，避免 N+1
    sessions = (
        await session.scalars(
            select(TrainingSession)
            .where(TrainingSession.user_id == user.id)
            .order_by(TrainingSession.started_at)
        )
    ).all()
    # 场景一次性批量取出，去重后按 id 建索引
    scene_ids = {item.scene_id for item in sessions}
    scenes = {}
    if scene_ids:
        rows = (await session.scalars(select(Scene).where(Scene.id.in_(scene_ids)))).all()
        scenes = {row.id: row for row in rows}

    # 评分按 session_id 建索引，拼装时 O(1) 命中；未评分会话就没有对应行
    evaluation_rows = (
        await session.scalars(select(Evaluation).where(Evaluation.user_id == user.id))
    ).all()
    evaluations = {row.session_id: row for row in evaluation_rows}

    evidence_rows = (
        await session.scalars(
            select(EvaluationEvidence).where(
                # 空列表时用 [""] 占位，避免 in_([]) 生成非法 SQL
                EvaluationEvidence.evaluation_id.in_([row.id for row in evaluation_rows] or [""])
            )
        )
    ).all()
    # 证据按 evaluation_id 分组，随后随评分一起输出
    evidence_by_eval: dict[str, list[EvaluationEvidence]] = {}
    for row in evidence_rows:
        evidence_by_eval.setdefault(row.evaluation_id, []).append(row)

    messages = (
        await session.scalars(
            select(Message)
            # 同样用占位值兜底空会话列表
            .where(Message.session_id.in_([item.id for item in sessions] or [""]))
            .order_by(Message.round_no, Message.created_at)
        )
    ).all()
    # 逐轮消息按会话分组，保持 round_no 稳定顺序
    messages_by_session: dict[str, list[Message]] = {}
    for row in messages:
        messages_by_session.setdefault(row.session_id, []).append(row)

    # 组装对外契约结构（camelCase），schemaVersion 供下游判断兼容性
    payload_sessions = []
    for item in sessions:
        # 评分可缺失，缺失时整段输出 null
        evaluation = evaluations.get(item.id)
        payload_sessions.append(
            {
                "id": item.id,
                "sceneTitle": scenes[item.scene_id].title if item.scene_id in scenes else None,
                "channel": item.channel,
                "status": item.status,
                "startedAt": _iso(item.started_at),
                "finishedAt": _iso(item.finished_at),
                "durationSeconds": item.duration_seconds,
                "rounds": [
                    {"round": row.round_no, "speaker": row.speaker, "content": row.content, "at": _iso(row.created_at)}
                    for row in messages_by_session.get(item.id, [])
                ],
                "evaluation": (
                    {
                        "overallScore": evaluation.overall_score,
                        "scores": {
                            "logic": evaluation.logic_score,
                            "relevance": evaluation.relevance_score,
                            "correctness": evaluation.correctness_score,
                            "concision": evaluation.concision_score,
                        },
                        "summary": evaluation.summary,
                        "suggestions": evaluation.suggestions,
                        "degraded": evaluation.degraded,
                        "reviewRequired": evaluation.review_required,
                        "assessment": evaluation.assessment,
                        "revisionHistory": evaluation.revision_history or [],
                        "evidence": [
                            {
                                "round": evidence.round_no,
                                "dimension": evidence.dimension,
                                "quote": evidence.quote,
                                "reason": evidence.reason,
                            }
                            for evidence in evidence_by_eval.get(evaluation.id, [])
                        ],
                    }
                    if evaluation
                    else None
                ),
            }
        )

    # 计划与话术只需用户直属行，各自单独查询
    plans = (
        await session.scalars(
            select(TrainingPlan)
            .where(TrainingPlan.user_id == user.id)
            .order_by(TrainingPlan.sequence)
        )
    ).all()
    scripts = (
        await session.scalars(
            select(Script).where(Script.user_id == user.id).order_by(Script.created_at)
        )
    ).all()

    # 导出时间统一用 UTC，避免跨时区解释歧义
    return {
        "schemaVersion": SCHEMA_VERSION,
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "account": {
            "id": user.id,
            "email": user.email,
            "displayName": user.display_name,
            "bio": user.bio,
            "createdAt": _iso(user.created_at),
        },
        "sessions": payload_sessions,
        "plans": [
            {
                "id": plan.id,
                "sequence": plan.sequence,
                "status": plan.status,
                "createdAt": _iso(plan.created_at),
                "tasks": plan.tasks,
            }
            for plan in plans
        ],
        "scripts": [
            {
                "id": item.id,
                "sceneId": item.scene_id,
                "style": item.style,
                "original": item.original,
                "content": item.content,
                "createdAt": _iso(item.created_at),
            }
            for item in scripts
        ],
    }
