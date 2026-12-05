"""能力建模与个性化排程。

- Elo：每次评分后更新「学员 × 维度」能力值，场景难度由难度标签与历史得分估计
- 复习：错题带 due 日期，按 1/3/7 天递增
- 推荐：按能力值挑选难度匹配的场景，与到期错题、最弱维度微课一起组成计划
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Evaluation, MistakeState, Scene, SkillState, TrainingSession
from app.features.evaluations.quality import formal_filters

# 四维能力键，顺序与评分报告一致
DIMENSIONS = ["logic", "relevance", "correctness", "concision"]
# 难度标签对应的 Elo 基准分，未知难度回落到 1000
DIFFICULTY_BASE = {"入门": 920.0, "中级": 1000.0, "进阶": 1080.0}
# Elo 更新步长：24 分，避免单次评分把能力值拉爆
K_FACTOR = 24.0
# 复习间隔天数：连续答对依次拉长到 15 天
INTERVALS = [1, 3, 7, 15]


# 场景难度分：难度标签打底，再按该场景历史均分上下浮动 40
def scene_rating(scene: Scene, average: float | None) -> float:
    # 先用难度标签给出基准分
    base = DIFFICULTY_BASE.get(scene.difficulty, 1000.0)
    # 没有历史成绩就只用基准分，不做调整
    if average is None:
        return base
    if average >= 4:
        return base + 40
    if average <= 2.5:
        return base - 40
    return base


# 场景历史平均分（0~5 分制），没有数据时返回 None
async def scene_average(session: AsyncSession, scene_id: str) -> float | None:
    # 只统计正式评分，降级报告不参与难度估计
    value = await session.scalar(
        select(func.avg(Evaluation.overall_score))
        .join(TrainingSession, TrainingSession.id == Evaluation.session_id)
        .where(TrainingSession.scene_id == scene_id, *formal_filters())
    )
    return round((value or 0) / 20, 2) if value else None


# 取某维度的能力状态，首次访问时初始化成 1000 分
async def _skill(session: AsyncSession, user_id: str, dimension: str) -> SkillState:
    state = await session.scalar(
        select(SkillState).where(SkillState.user_id == user_id, SkillState.dimension == dimension)
    )
    # 首次训练该维度：建一条记录并 flush 拿到可用对象
    if state is None:
        state = SkillState(user_id=user_id, dimension=dimension, rating=1000.0, attempts=0)
        session.add(state)
        await session.flush()
    return state


async def update_skills(
    session: AsyncSession,
    user_id: str,
    scene: Scene | None,
    scores: dict[str, int],
) -> dict[str, float]:
    """按 Elo 更新四个维度的能力值，返回更新后的分值。"""
    # 先估出本次场景的难度分，它决定期望胜率
    average = await scene_average(session, scene.id) if scene else None
    difficulty = scene_rating(scene, average) if scene else 1000.0
    updated: dict[str, float] = {}
    # 四个维度各自独立更新，互不影响
    for dimension in DIMENSIONS:
        score = int(scores.get(dimension, 3))
        state = await _skill(session, user_id, dimension)
        # Elo 期望胜率：场景相对当前水平越难，期望值越低
        expected = 1 / (1 + 10 ** ((difficulty - state.rating) / 400))
        # 把 1~5 分映射到 0~1 的实际胜率
        actual = max(0.0, min(1.0, (score - 1) / 4))
        # 按「实际 - 期望」的偏差缩放后更新能力值
        state.rating = round(state.rating + K_FACTOR * (actual - expected), 2)
        state.attempts += 1
        state.updated_at = datetime.now(timezone.utc)
        updated[dimension] = state.rating
    await session.flush()
    return updated


# 该用户当前四维能力值快照：{维度: 分值}
async def skill_snapshot(session: AsyncSession, user_id: str) -> dict[str, float]:
    rows = (await session.scalars(select(SkillState).where(SkillState.user_id == user_id))).all()
    return {row.dimension: row.rating for row in rows}


async def next_due(session: AsyncSession, user_id: str) -> list[dict]:
    """到期该复习的错题（含场景与维度）。"""
    # 以当前时间为界判定错题是否到期
    now = datetime.now(timezone.utc)
    rows = (
        await session.scalars(
            select(MistakeState)
            .where(
                MistakeState.user_id == user_id,
                MistakeState.due_at.is_not(None),
                MistakeState.due_at <= now,
            )
            .order_by(MistakeState.due_at)
            .limit(5)
        )
    ).all()
    return [
        {
            "sessionId": row.session_id,
            "roundNo": row.round_no,
            "dimension": row.dimension,
            "dueAt": row.due_at,
            "review": row.status == "RESOLVED",
        }
        for row in rows
    ]


def schedule_review(state: MistakeState, now: datetime | None = None) -> None:
    """标记复习成功：间隔按 1/3/7/15 天递增。"""
    # 允许调用方传入时间，便于测试与补算
    now = now or datetime.now(timezone.utc)
    # 连续复习成功次数决定下一次间隔，并封顶到最长间隔
    streak = int(state.streak or 0)
    index = min(len(INTERVALS) - 1, max(0, streak))
    state.streak = min(len(INTERVALS) - 1, streak + 1)
    state.due_at = now + timedelta(days=INTERVALS[index])


async def target_dimensions(session: AsyncSession, user_id: str, limit: int = 2) -> list[str]:
    """能力值最低的一到两个维度。"""
    ratings = await skill_snapshot(session, user_id)
    # 没有任何能力记录时返回空，由调用方按中性值处理
    if not ratings:
        return []
    # 按能力值升序取最弱的几个维度
    ordered = sorted(ratings.items(), key=lambda item: item[1])
    return [dimension for dimension, _ in ordered[:limit]]


async def recommend_scenes(
    session: AsyncSession, user_id: str, limit: int = 2
) -> list[tuple[Scene, str]]:
    """按「最弱维度匹配度 × 难度接近度」挑场景，返回 (场景, 针对维度)。"""
    from app.features.plans.scene_fit import affinity

    # 先取能力快照与最弱维度，作为场景排序的目标
    ratings = await skill_snapshot(session, user_id)
    targets = await target_dimensions(session, user_id, limit=2)
    # 最弱分决定期望难度：尽量挑与当前水平接近的场景
    weakest = min(ratings.values()) if ratings else 1000.0
    # 最近练过的 3 个场景本轮跳过，避免连续重复
    recent = (
        await session.scalars(
            select(TrainingSession.scene_id)
            .where(TrainingSession.user_id == user_id)
            .order_by(TrainingSession.started_at.desc())
            .limit(3)
        )
    ).all()
    # 只在启用且可见（公开或本人创建）的场景里推荐
    scenes = (
        await session.scalars(
            select(Scene).where(
                Scene.active.is_(True),
                or_(Scene.visibility == 'public', Scene.owner_id == user_id),
            )
        )
    ).all()
    # 老数据还没算 scene_fit 时先全量重算一次，再重新读取
    if scenes and all(scene.scene_fit is None for scene in scenes):
        from app.features.plans.scene_fit import refresh_scene_fit

        await refresh_scene_fit(session)
        scenes = (
            await session.scalars(
                select(Scene).where(
                    Scene.active.is_(True),
                    or_(Scene.visibility == 'public', Scene.owner_id == user_id),
                )
            )
        ).all()
    # 综合分 = 维度匹配 55% + 难度接近 45%
    scored: list[tuple[float, Scene, str]] = []
    for scene in scenes:
        if scene.id in recent:
            continue
        # 逐场景估难度差，差距越大难度接近度越低
        average = await scene_average(session, scene.id)
        gap = abs(scene_rating(scene, average) - weakest)
        difficulty_fit = max(0.0, 1 - gap / 300)
        # 没有目标维度时用中性匹配度参与打分
        match = affinity(scene, targets) if targets else 0.5
        # 该场景最能练到的目标维度，供后面的去重使用
        dimension = max(
            targets or ["logic"],
            key=lambda item: (scene.scene_fit or {}).get(item, 0.25),
        )
        scored.append((0.55 * match + 0.45 * difficulty_fit, scene, dimension))
    # 按综合分从高到低排序，优先高分场景
    scored.sort(key=lambda item: item[0], reverse=True)
    # 两场尽量针对不同维度
    picked: list[tuple[Scene, str]] = []
    used: set[str] = set()
    # 目标维度还没覆盖全时，先跳过重复维度的场景
    for _, scene, dimension in scored:
        if dimension in used and len(picked) < len(targets):
            continue
        picked.append((scene, dimension))
        used.add(dimension)
        if len(picked) >= limit:
            break
    # 维度去重后数量不足时放宽限制，用剩余场景补满
    if len(picked) < limit:
        for _, scene, dimension in scored:
            if all(scene.id != item[0].id for item in picked):
                picked.append((scene, dimension))
            if len(picked) >= limit:
                break
    # 最弱维度排最前
    # 按最弱维度顺序重排，最该练的维度排最前
    order = {dimension: index for index, dimension in enumerate(targets)}
    picked.sort(key=lambda item: order.get(item[1], 99))
    return picked[:limit]
