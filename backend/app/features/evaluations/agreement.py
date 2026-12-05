"""评分一致性统计：模型分与人工标注的对照。

只依赖标准库：手写 Spearman 秩相关，避免为此引入 scipy。
"""

from __future__ import annotations

from statistics import fmean


def _rank(values: list[float]) -> list[float]:
    """平均秩（处理并列值）。"""
    # 先按值升序拿到下标顺序。
    order = sorted(range(len(values)), key=lambda index: values[index])
    # 秩按下标存放，返回时与输入顺序对齐。
    ranks = [0.0] * len(values)
    # 手动游标：逐段跳过并列值。
    index = 0
    # 每一轮处理一段连续相等的值。
    while index < len(order):
        # 从当前位置向后扩展并列段。
        end = index
        # 值相等即属同一并列段。
        while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
            end += 1
        # 平均秩 = 段内首尾下标的均值 + 1（秩从 1 起）。
        average = (index + end) / 2 + 1
        # 并列值共享同一个平均秩。
        for position in range(index, end + 1):
            ranks[order[position]] = average
        # 游标跳到下一段。
        index = end + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman 秩相关系数；样本不足或方差为 0 时返回 None。"""
    # 样本不足 3 个算不出有意义的秩相关，直接返回 None。
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    # 先转成秩，只看排序不看绝对分数。
    rx, ry = _rank(xs), _rank(ys)
    # 秩的均值，用于中心化。
    mx, my = fmean(rx), fmean(ry)
    # 协方差分子。
    numerator = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    # 分母为两个秩向量标准差的乘积。
    denominator = (
        sum((a - mx) ** 2 for a in rx) ** 0.5 * sum((b - my) ** 2 for b in ry) ** 0.5
    )
    # 方差为 0（分数全相同）时相关系数无定义，返回 None 而不是 1。
    if denominator == 0:
        return None
    # 保留三位小数，便于报告展示。
    return round(numerator / denominator, 3)


def weighted_kappa(pairs: list[tuple[float, float]]) -> float | None:
    """Linear weighted Cohen kappa for ordinal 1–5 ratings; no fake constant-case 1.0."""
    # 只接受 1–5 的序数评分；少于 2 对或越界一律返回 None。
    if len(pairs) < 2 or any(a not in range(1, 6) or b not in range(1, 6) for a, b in pairs):
        return None
    # 配对样本数。
    n = len(pairs)
    # 左（模型）侧各分数的边际频数。
    left = [sum(a == score for a, _ in pairs) for score in range(1, 6)]
    # 右（人工）侧各分数的边际频数。
    right = [sum(b == score for _, b in pairs) for score in range(1, 6)]
    # 观察到的加权不一致率：|a-b| 最大为 4，故除以 4n。
    observed = sum(abs(a - b) for a, b in pairs) / (4 * n)
    # 期望不一致率：按边际频数独立假设算出的加权期望。
    expected = sum(abs(a - b) * left[a - 1] * right[b - 1] for a in range(1, 6) for b in range(1, 6)) / (4 * n * n)
    # 期望为 0 时 kappa 无定义，返回 None，不伪造 1.0。
    return round(1 - observed / expected, 4) if expected else None


def summarize(pairs: list[tuple[float, float]]) -> dict:
    """pairs = [(模型分, 人工分)]，返回相关性、误差与一致率。"""
    # 没有对照数据时只返回样本数 0。
    if not pairs:
        return {"count": 0}
    # 拆出两侧分数，供各统计量复用。
    model = [pair[0] for pair in pairs]
    human = [pair[1] for pair in pairs]
    # 逐对绝对误差。
    diffs = [abs(a - b) for a, b in pairs]
    # 汇总相关性、误差、一致率与偏差。
    return {
        "count": len(pairs),
        "spearman": spearman(model, human),
        # MAE：平均绝对误差，衡量绝对偏差。
        "mae": round(fmean(diffs), 2),
        # 完全一致（差值 0）的比例。
        "exactAgreement": round(sum(1 for diff in diffs if diff == 0) / len(diffs), 3),
        # 相差一档以内的比例。
        "withinOne": round(sum(1 for diff in diffs if diff <= 1) / len(diffs), 3),
        "meanModel": round(fmean(model), 2),
        "meanHuman": round(fmean(human), 2),
        # 正值表示模型偏高（偏松），负值表示偏严。
        "bias": round(fmean(model) - fmean(human), 2),
        # 序数加权 kappa，把相邻档的差异也算作部分一致。
        "weightedKappa": weighted_kappa(pairs),
    }


def by_dimension(rows: list[dict]) -> dict[str, dict]:
    """按维度分组统计；rows 需含 dimension/model/human。"""
    # 按维度分桶，收集 (模型分, 人工分) 配对。
    buckets: dict[str, list[tuple[float, float]]] = {}
    # 逐行归桶；分数统一转 float，缺失值在此处就会暴露。
    for row in rows:
        # 维度名统一转字符串，避免 None 键。
        buckets.setdefault(str(row["dimension"]), []).append((float(row["model"]), float(row["human"])))
    # 每个维度独立算一套统计量。
    return {dimension: summarize(pairs) for dimension, pairs in buckets.items()}


def render_markdown(overall: dict, per_dimension: dict[str, dict], sample_size: int) -> str:
    # 报告正文：先总览，再分维度表格，最后写口径说明。
    lines = [
        "# 评分一致性实验报告",
        "",
        f"- 样本数：{sample_size} 条（人工标注与模型评分逐条对照）",
        f"- 总体 Spearman 秩相关：{overall['spearman']}",
        f"- 总体平均绝对误差：{overall['mae']} 分",
        f"- 完全一致率：{round(overall['exactAgreement'] * 100)}%",
        f"- 一档内一致率：{round(overall['withinOne'] * 100)}%",
        f"- 模型整体偏差：{overall['bias']} 分（正数表示模型偏高）",
        "",
        "## 分维度",
        "",
        "| 维度 | 样本 | Spearman | MAE | 完全一致 | 一档内 | 偏差 |",
        "|---|---|---|---|---|---|---|",
    ]
    # 维度按名称排序，保证报告输出稳定、可 diff。
    for dimension, stats in sorted(per_dimension.items()):
        # 每维度一行，百分比四舍五入为整数。
        lines.append(
            f"| {dimension} | {stats['count']} | {stats['spearman']} | {stats['mae']} | "
            f"{round(stats['exactAgreement'] * 100)}% | {round(stats['withinOne'] * 100)}% | {stats['bias']} |"
        )
    # 补充说明每个指标的口径，避免读者误读。
    lines += [
        "",
        "## 说明",
        "",
        "- Spearman 衡量排序一致性，对分数绝对值不敏感；MAE 衡量绝对偏差。",
        "- 一档内一致率指模型分与人工分相差不超过 1 分的比例。",
        "- 偏差为正说明模型倾向于给高分，为负说明偏严。",
    ]
    # 连成一份 Markdown 文本。
    return "\n".join(lines)
