"""两次训练的可视化对比：同一场景做四维逐轮全方位对比，不同场景只比通用指标。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import not_found
from app.db.models import Evaluation, Message, Scene, TrainingSession
from app.features.evaluations.quality import earlier_training, formal_filters, training_order
from app.features.evaluations.scoring import speech_statistics
from app.features.training.answer_turns import answer_turns

DIMENSIONS = [
    ("logic", "内容与逻辑"),
    ("relevance", "贴合问题"),
    ("correctness", "信息完整"),
    ("concision", "表达干净"),
]

# 通用指标：与场景无关，换场景也能横向对照
METRIC_LABELS = {
    "avgRoundLength": ("平均每题字数", "字", False),
    "avgSentenceLength": ("平均句长", "字", False),
    "fillerRate": ("口头语占比", "%", True),
    "flagCount": ("表达提醒次数", "次", True),
}

SCORE_STEP = 1  # 维度分差达到 1 分才算明显变化
RATE_STEP = 0.005  # 口头语占比变化 0.5 个百分点以上才算变化


async def _round_flags(session: AsyncSession, session_id: str, channel: str) -> dict[int, tuple[int, int]]:
    """按轮统计回答字数与表达提醒条数。"""
    # 一次取本会话全部消息，按轮次与创建时间排序，保证同轮内顺序稳定。
    messages = (
        await session.scalars(
            select(Message).where(Message.session_id == session_id).order_by(Message.round_no, Message.created_at)
        )
    ).all()
    # 轮次 -> (回答字数, 提醒条数)，只记录真正的问答轮。
    result: dict[int, tuple[int, int]] = {}
    # 只看问答配对后的回答轮，非问答消息不计入。
    for turn in answer_turns(messages, channel):
        # flags 可能为空，统一按空列表处理。
        result[turn.round_no] = (len(turn.answer.content or ""), len(turn.answer.flags or []))
    return result


async def _snapshot(session: AsyncSession, evaluation: Evaluation) -> dict:
    # 取所属训练会话；缺失时下面各字段统一走兜底。
    training = await session.get(TrainingSession, evaluation.session_id)
    # 场景可能已被删除，取不到不报错。
    scene = await session.get(Scene, training.scene_id) if training else None
    # 该会话全部消息，用于表达指标统计。
    messages = (
        await session.scalars(select(Message).where(Message.session_id == evaluation.session_id))
    ).all()
    # 语速、句长、口头语等指标复用评分模块，避免两处口径不一致。
    speech = speech_statistics(messages, training.channel if training else None)
    # 逐轮字数与提醒数；通道缺失时按文字会话处理。
    # 快照结构固定：前端只依赖这些字段，缺失值用空串或 0 兜底，避免渲染中断。
    rounds = await _round_flags(session, evaluation.session_id, training.channel if training else "TEXT")
    return {
        "sessionId": evaluation.session_id,
        # 场景 id 用于判断两次对比是否同场景。
        "sceneId": training.scene_id if training else "",
        "sceneTitle": scene.title if scene else "",
        "channel": training.channel if training else "TEXT",
        "startedAt": training.started_at.isoformat() if training else evaluation.created_at.isoformat(),
        "durationSeconds": training.duration_seconds if training else None,
        # 综合分与四维分都取已落库的报告值，这里不重算。
        "overallScore": evaluation.overall_score,
        "scores": {
            "logic": evaluation.logic_score,
            "relevance": evaluation.relevance_score,
            "correctness": evaluation.correctness_score,
            "concision": evaluation.concision_score,
        },
        # 实际作答轮数。
        "answeredRounds": speech.get("rounds", 0),
        "speech": {
            "avgRoundLength": speech.get("avgRoundLength", 0),
            "avgSentenceLength": speech.get("avgSentenceLength", 0),
            "fillerRate": speech.get("fillerRate", 0),
            "fillerTotal": speech.get("fillerTotal", 0),
            # 提醒总数由逐轮统计汇总，与 rounds 保持一致。
            "flagCount": sum(item[1] for item in rounds.values()),
        },
        "rounds": rounds,
    }


async def _previous_evaluation(
    session: AsyncSession, current: Evaluation, current_training: TrainingSession
) -> Evaluation | None:
    """优先找同一场景的上一场，找不到再退回最近一次任意场景。"""
    # 候选集：同一用户的其它正式测评，且时间早于当前这场。
    base = (
        select(Evaluation)
        .join(TrainingSession, TrainingSession.id == Evaluation.session_id)
        .where(
            Evaluation.user_id == current.user_id,
            TrainingSession.user_id == current.user_id,
            Evaluation.id != current.id,
            # 用稳定的字典序比较时间，同一秒的多场训练也能排出先后。
            earlier_training(current_training),
            # 只用正式样本：试跑、规则降级、需复核的报告不参与对比。
            *formal_filters(),
        )
    )
    # 优先同场景：找上一场同场景的正式报告。
    same_scene = await session.scalar(
        base.where(TrainingSession.scene_id == current_training.scene_id).order_by(*training_order()).limit(1)
    )
    # 找到就直接用，这样四维分数才可比。
    if same_scene is not None:
        return same_scene
    # 退回最近一场任意场景，此时上层只比通用指标。
    return await session.scalar(base.order_by(*training_order()).limit(1))


def _delta(current: float, previous: float) -> float:
    # 保留三位小数，避免浮点尾差被前端原样展示。
    return round(current - previous, 3)


def _dimension_rows(current: dict, previous: dict) -> list[dict]:
    # 四个维度逐一对比。
    rows = []
    # 逐维度取两次报告的分数并算差。
    for key, label in DIMENSIONS:
        # 当前与上次的对应维度分。
        now = current["scores"][key]
        before = previous["scores"][key]
        # delta 为正表示进步，为负表示退步。
        rows.append({"key": key, "label": label, "current": now, "previous": before, "delta": now - before})
    return rows


def _metric_rows(current: dict, previous: dict) -> list[dict]:
    # 通用指标逐项对比，这些指标跨场景仍可横向看。
    rows = []
    # lower_better 决定前端箭头与配色方向：口头语、提醒次数越低越好。
    for key, (label, unit, lower_better) in METRIC_LABELS.items():
        now = current["speech"][key]
        before = previous["speech"][key]
        # 比率统一换算成百分数，保留一位小数。
        if unit == "%":
            now = round(now * 100, 1)
            before = round(before * 100, 1)
        # 同时给出是否越低越好与是否为中性指标，前端据此决定展示强调。
        rows.append(
            {
                "key": key,
                "label": label,
                "unit": unit,
                "current": now,
                "previous": before,
                "delta": _delta(now, before),
                "lowerIsBetter": lower_better,
                # 字数与句长只作参考，不计入进步或退步。
                "neutral": key in {"avgRoundLength", "avgSentenceLength"},
            }
        )
    return rows


def _highlights(scope: str, dimensions: list[dict], metrics: list[dict], current: dict, previous: dict) -> tuple[list, list]:
    # 进步与不足各最多 4 条，避免前端列表过长。
    improved: list[dict] = []
    shortfalls: list[dict] = []

    # 只有同场景才比较四维分数；换场景题目不同，比分数没有意义。
    if scope == "SAME_SCENE":
        # 逐维度判断升降。
        for row in dimensions:
            # 分差达到阈值才算明显变化，阈值内的波动不计。
            if row["delta"] >= SCORE_STEP:
                improved.append({"label": row["label"], "detail": f"{row['previous']} → {row['current']} 分"})
            # 反向超过阈值记入不足。
            elif row["delta"] <= -SCORE_STEP:
                shortfalls.append({"label": row["label"], "detail": f"{row['previous']} → {row['current']} 分"})

    # 通用指标在任何场景下都参与对比。
    for row in metrics:
        # 口头语占比越低越好，方向与分数相反。
        if row["key"] == "fillerRate":
            # delta 已是百分数，下降超过半个百分点才算进步。
            if row["delta"] <= -RATE_STEP * 100:
                improved.append({"label": "口头语更少", "detail": f"{row['previous']}% → {row['current']}%"})
            elif row["delta"] >= RATE_STEP * 100:
                shortfalls.append({"label": "口头语变多", "detail": f"{row['previous']}% → {row['current']}%"})
        # 提醒次数同样越低越好。
        if row["key"] == "flagCount":
            # 次数严格减少才算改进。
            if row["current"] < row["previous"]:
                improved.append({"label": "表达提醒减少", "detail": f"{row['previous']} → {row['current']} 次"})
            elif row["current"] > row["previous"]:
                shortfalls.append({"label": "表达提醒变多", "detail": f"{row['previous']} → {row['current']} 次"})

    # 综合分缺失按 0 处理，避免 None 参与比较报错。
    now_total = current.get("overallScore") or 0
    before_total = previous.get("overallScore") or 0
    # 换场景时四维不可比，改用综合分给一条总结信号。
    if scope != "SAME_SCENE":
        # 只报 1 分以上的变化，滤掉评分噪声。
        if now_total - before_total >= 1:
            improved.append({"label": "综合评分", "detail": f"{before_total} → {now_total} 分"})
        elif before_total - now_total >= 1:
            shortfalls.append({"label": "综合评分", "detail": f"{before_total} → {now_total} 分"})

    # 各自截断到 4 条后返回。
    return improved[:4], shortfalls[:4]


def _summary(scope: str, current: dict, previous: dict, dimensions: list[dict], metrics: list[dict]) -> str:
    # 两次综合分，用于开头与结尾的文案。
    now_total = current.get("overallScore")
    before_total = previous.get("overallScore")
    # 同场景：说明四维谁升谁降。
    if scope == "SAME_SCENE":
        head = f"本次与上一次同为「{current['sceneTitle']}」场景，综合评分{before_total} → {now_total}。"
        # 汇总提升与下降的维度，用于拼一句自然语言。
        ups = [f"{row['label']}提高 {row['delta']} 分" for row in dimensions if row["delta"] >= SCORE_STEP]
        downs = [f"{row['label']}下降 {abs(row['delta'])} 分" for row in dimensions if row["delta"] <= -SCORE_STEP]
        middle = "四维中" + ("、".join(ups) + "；" if ups else "") + ("、".join(downs) + "。" if downs else "")
        # 都没有明显变化时给一句“正常波动”，避免文案空着。
        if not ups and not downs:
            middle = "四维分数变化都在 1 分以内，属于正常波动。"
    # 换场景：先交代题目不同，只能比通用指标。
    else:
        # 明确说明场景变化，避免用户误读分数差异。
        head = (
            f"本次场景为「{current['sceneTitle']}」，上一次为「{previous['sceneTitle']}」，"
            f"题目与难度不同，只比较可以横向对照的通用指标。综合评分{before_total} → {now_total}。"
        )
        middle = ""
    # 口头语占比是能跨场景讲的表达指标，单独提一句。
    filler = next((row for row in metrics if row["key"] == "fillerRate"), None)
    tail = ""
    # 指标缺失时 tail 留空，不硬造数字。
    if filler:
        tail = f"口头语占比从 {filler['previous']}% 变为 {filler['current']}%，平均每题 {current['speech']['avgRoundLength']:.0f} 字（上次 {previous['speech']['avgRoundLength']:.0f} 字）。"
    # 按“头 + 四维 + 口头语”拼成完整一句话。
    return head + middle + tail


async def build_comparison(session: AsyncSession, user_id: str, session_id: str) -> dict:
    # 先取会话并校验归属，越权访问一律按不存在处理。
    training = await session.get(TrainingSession, session_id)
    # 归属不符返回 404 而非 403，避免泄露会话是否存在。
    if training is None or training.user_id != user_id:
        raise not_found("训练会话")
    # 一场会话对应一份报告，取已落库的那份。
    evaluation = await session.scalar(select(Evaluation).where(Evaluation.session_id == session_id))
    # 没有报告就没有可对比的数据。
    if evaluation is None:
        raise not_found("评分报告")

    # 先建本次快照。
    current = await _snapshot(session, evaluation)
    # 再找上一场：优先同场景，退而取最近一次任意场景。
    previous_evaluation = await _previous_evaluation(session, evaluation, training)
    # 首场训练的退化路径：返回 NONE 而不是报错，由前端提示。
    if previous_evaluation is None:
        return {
            "scope": "NONE",
            "current": current,
            "previous": None,
            "dimensions": [],
            "metrics": [],
            "improvements": [],
            "shortfalls": [],
            "summary": "这是该场景的第一次训练，暂时没有可对比的上一场。下一场结束后会在这里给出进步与不足的分析。",
            "rounds": [],
        }

    # 上一场快照，字段结构与本次一致，便于逐项对比。
    previous = await _snapshot(session, previous_evaluation)
    # 场景 id 相同才允许四维对比，否则降级为通用指标对比。
    scope = "SAME_SCENE" if previous["sceneId"] == current["sceneId"] else "DIFFERENT_SCENE"
    # 换场景时四维列表留空，前端自然不会渲染。
    dimensions = _dimension_rows(current, previous) if scope == "SAME_SCENE" else []
    # 通用指标任何时候都算。
    metrics = _metric_rows(current, previous)
    # 进步与不足由统一规则产出，保证文案与数值不打架。
    improved, shortfalls = _highlights(scope, dimensions, metrics, current, previous)

    # 逐轮对比只在同场景下有意义。
    rounds: list[dict] = []
    # 只对齐两次都有的轮次：缺轮不补 0，避免制造假退步。
    if scope == "SAME_SCENE":
        # 取轮次交集并按轮号升序，展示顺序稳定。
        for round_no in sorted(set(current["rounds"]) & set(previous["rounds"])):
            # 解出当前与上次该轮的字数与提醒数。
            now_chars, now_flags = current["rounds"][round_no]
            before_chars, before_flags = previous["rounds"][round_no]
            # 每轮一条对比记录。
            rounds.append(
                {
                    "roundNo": round_no,
                    "currentChars": now_chars,
                    "previousChars": before_chars,
                    "currentFlags": now_flags,
                    "previousFlags": before_flags,
                }
            )

    # 最终响应：去掉快照里内部用的 rounds 明细，改由顶层 rounds 提供逐轮对比。
    return {
        "scope": scope,
        "current": {key: value for key, value in current.items() if key != "rounds"},
        "previous": {key: value for key, value in previous.items() if key != "rounds"},
        "dimensions": dimensions,
        "metrics": metrics,
        "improvements": improved,
        "shortfalls": shortfalls,
        "summary": _summary(scope, current, previous, dimensions, metrics),
        "rounds": rounds,
    }
