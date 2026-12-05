"""场景与四维能力的匹配度。

场景没有显式标注训练维度，这里用两条证据估计：
1. 标题 / 沟通目标 / 背景里的关键词；
2. 历史评分里，该场景上哪个维度平均分最低（真实行为证据）。
结果写回 scene_fit 字段，推荐时按「最弱维度 × 难度匹配」排序。
"""

from __future__ import annotations

import re
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Evaluation, Scene, TrainingSession
from app.features.evaluations.quality import formal_filters

# 四维能力的内部键，顺序与评分报告保持一致
DIMENSIONS = ["logic", "relevance", "correctness", "concision"]
# 维度键到中文名的映射，用于生成可读文案
LABELS = {
    "logic": "内容与逻辑",
    "relevance": "贴合问题",
    "correctness": "信息完整",
    "concision": "表达干净",
}

# 关键词 → 该场景最能练到的维度
KEYWORDS: dict[str, list[str]] = {
    "logic": ["逻辑", "结构", "顺序", "因果", "思路", "方案", "分析", "为什么", "取舍", "优先级"],
    "relevance": ["动机", "为什么选择", "追问", "质疑", "压力", "反问", "意向", "离职", "跳槽"],
    "correctness": ["薪资", "时间", "到岗", "数据", "业绩", "简历", "经历", "项目", "自我介绍", "信息"],
    "concision": ["自我介绍", "开场", "一分钟", "简洁", "概括", "总结", "汇报"],
}

# 关键词完全没命中时的均匀分布，避免出现全 0 或除零
DEFAULT_FIT = {"logic": 0.25, "relevance": 0.25, "correctness": 0.25, "concision": 0.25}


# 关键词启发式匹配度：命中次数归一化到 0.2~1.0，防止某维度彻底归零
def heuristic_fit(scene: Scene) -> dict[str, float]:
    # 标题、沟通目标、背景与标签一起参与关键词匹配
    text = f"{scene.title} {scene.goal} {scene.background} {' '.join(scene.tags or [])}"
    scores = {key: 0.0 for key in DIMENSIONS}
    # 统计各维度关键词出现次数，作为该场景能练到该维度的证据
    for key, words in KEYWORDS.items():
        hits = sum(text.count(word) for word in words)
        scores[key] += hits
    total = sum(scores.values())
    # 一次都没命中就退回均匀分布，避免除以 0
    if total == 0:
        return dict(DEFAULT_FIT)
    # 命中占比映射到 0.2~1.0，保证每个维度仍保有一定相关性
    return {key: round(0.2 + 0.8 * value / total, 2) for key, value in scores.items()}


async def historical_fit(session: AsyncSession) -> dict[str, dict[str, float]]:
    """按场景统计各维度平均分，越低说明该场景越能暴露这个维度。"""
    # 只统计正式评分，过滤掉降级或异常报告，避免污染匹配度
    rows = (
        await session.execute(
            select(
                TrainingSession.scene_id,
                Evaluation.logic_score,
                Evaluation.relevance_score,
                Evaluation.correctness_score,
                Evaluation.concision_score,
            ).join(Evaluation, Evaluation.session_id == TrainingSession.id).where(*formal_filters())
        )
    ).all()
    # 按场景把四个维度的分数分桶，便于后续算均值
    buckets: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    # 逐行把分数归集到所属场景的分桶
    for scene_id, logic, relevance, correctness, concision in rows:
        buckets[scene_id]["logic"].append(logic)
        buckets[scene_id]["relevance"].append(relevance)
        buckets[scene_id]["correctness"].append(correctness)
        buckets[scene_id]["concision"].append(concision)
    # 同一场景内把「分数越低越该练」转成权重占比
    result: dict[str, dict[str, float]] = {}
    # 每个场景单独归一化，使不同场景之间的匹配度可比
    for scene_id, dimensions in buckets.items():
        averages = {key: sum(values) / len(values) for key, values in dimensions.items()}
        # 分数低 → 这个场景更需要练该维度
        weakness = {key: max(0.0, 5 - value) for key, value in averages.items()}
        total = sum(weakness.values())
        result[scene_id] = (
            {key: round(value / total, 2) for key, value in weakness.items()} if total else {}
        )
    return result


# 融合关键词与历史两种证据：关键词 55%、历史评分 45%
def merge_fit(heuristic: dict[str, float], history: dict[str, float] | None) -> dict[str, float]:
    # 没有历史评分时只用关键词匹配度
    if not history:
        return heuristic
    merged = {
        key: round(0.55 * heuristic.get(key, 0.25) + 0.45 * history.get(key, 0.25), 2)
        for key in DIMENSIONS
    }
    return merged


async def refresh_scene_fit(session: AsyncSession) -> int:
    """重算所有场景的 fit 并落库，返回更新数量。"""
    # 一次性算出所有场景的历史证据，避免逐场景查库
    history = await historical_fit(session)
    scenes = (await session.scalars(select(Scene))).all()
    # 全量写回 scene_fit，最后统一提交保证推荐侧读到一致快照
    for scene in scenes:
        scene.scene_fit = merge_fit(heuristic_fit(scene), history.get(scene.id))
    await session.commit()
    return len(scenes)


# 场景对目标维度的亲和度：取目标维度匹配分的平均值
def affinity(scene: Scene, target_dimensions: list[str]) -> float:
    # 还没算过 scene_fit 的老数据现场按关键词估一次
    fit = scene.scene_fit or heuristic_fit(scene)
    # 没有目标维度时返回中性值，避免影响推荐排序
    if not target_dimensions:
        return 0.5
    return round(sum(fit.get(dimension, 0.25) for dimension in target_dimensions) / len(target_dimensions), 2)
