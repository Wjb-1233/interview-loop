"""JD × 简历匹配分析：在提交岗位描述时与题目计划一起生成。

结果存在 training_sessions.job_match，用于：
1. 对练页展示「匹配度 + 缺口」，提示这轮重点考什么；
2. 报告页给出「岗位匹配」面板；
3. 生成训练计划时把缺口当作选题依据。
"""

from __future__ import annotations

import re

from app.db.models import ResumeContext, Scene, TrainingSession

# 简历里出现这些动词，说明有主动成事的经历。
POSITIVE = ["负责", "主导", "搭建", "优化", "提升", "降低", "上线", "落地", "设计", "解决"]
# 量化结果的识别模式，有量化说明表述更可信。
QUANTITY = re.compile(r"\d+(?:\.\d+)?\s*(?:%|ms|万|千|人|天|倍|qps|QPS)")


def fallback_match(jd_text: str, resume_text: str | None, scene: Scene | None) -> dict:
    """模型不可用时的规则估算：按关键词与量化程度粗算匹配度。"""
    # JD 与简历统一做 strip，空字符串与 None 等价处理。
    jd = (jd_text or "").strip()
    resume = (resume_text or "").strip()
    # 没有 JD 就没有匹配依据，返回空结果让调用方跳过展示。
    if not jd:
        return {}

    # 按句子切分 JD，只保留够长的要求，最多 6 条。
    requirements = [item for item in re.split(r"[；;。\n]", jd) if len(item.strip()) >= 4][:6]
    # 简历统一小写，后面做子串匹配。
    resume_lower = resume.lower()
    # 命中数决定基础分。
    hits = 0
    gaps: list[dict] = []
    for item in requirements:
        # 取该要求里的中文词组与英文单词作为匹配依据。
        keywords = [word for word in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{3,}", item)][:4]
        # 任一关键词出现在简历里就算这条要求有回应。
        matched = any(word.lower() in resume_lower for word in keywords) if keywords else False
        if matched:
            hits += 1
            # 没对上就记成缺口，并给出可直接执行的准备建议。
        else:
            gaps.append(
                {
                    "requirement": item.strip()[:40],
                    "why": "简历里没有对应经历的直接证据",
                    "drill": f"针对「{item.strip()[:20]}」准备一个具体例子：背景、做法、结果各一句",
                }
            )

    # 基础分按命中比例给，没有要求时给中间分。
    base = 45 + (35 * hits / max(1, len(requirements))) if requirements else 50
    # 简历有量化结果时小幅加分。
    if QUANTITY.search(resume):
        base += 8
    # 有主动动词时再小幅加分。
    if any(word in resume for word in POSITIVE):
    # 分数夹在 20~95，并标记 degraded 表示这是规则估算。
        base += 5

    return {
        "score": int(max(20, min(95, base))),
        # 命中数翻译成一句给人看的话。
        "strengths": [
            f"简历里有 {hits} 条要求能找到对应经历"
            if hits
            else "简历暂时没能对上 JD 的硬性要求"
        ],
        "gaps": gaps[:4],
        "followUps": [gap["requirement"] for gap in gaps[:3]],
        "degraded": True,
        "requirementCount": len(requirements),
    }


def normalize_match(raw: dict, fallback: dict) -> dict:
    """校验模型输出，缺失字段用规则结果补位。"""
    # 模型没给结果时直接退回规则结果。
    if not isinstance(raw, dict) or not raw:
        return fallback

    # 模型返回的分数可能是字符串或小数，转换失败回落到规则分。
    try:
        score = int(float(raw.get("score", fallback.get("score", 50))))
    except (TypeError, ValueError):
        score = int(fallback.get("score", 50))

    # 缺口逐条规整，兼容字典与纯字符串两种写法。
    # 截断长度并最多保留 3 条，防止模型输出过长。
    strengths = [str(item)[:80] for item in (raw.get("strengths") or []) if str(item).strip()][:3]
    gaps: list[dict] = []
    # 每条缺口补齐默认说明与演练建议。
    for item in (raw.get("gaps") or [])[:4]:
        if isinstance(item, dict):
            requirement = str(item.get("requirement") or "").strip()
            if not requirement:
                continue
            gaps.append(
                {
                    "requirement": requirement[:60],
                    "why": str(item.get("why") or "简历缺少对应证据")[:80],
                    "drill": str(item.get("drill") or f"准备一个关于「{requirement[:16]}」的具体例子")[:100],
                }
            )
        # 模型返回纯字符串时按最简格式收下。
        elif str(item).strip():
            gaps.append({"requirement": str(item)[:60], "why": "简历缺少对应证据", "drill": "准备一个具体例子"})

    # 分数夹到 0~100，缺失字段一律用规则结果补位。
    # 追问同样限制长度与条数。
    follow_ups = [str(item)[:60] for item in (raw.get("followUps") or []) if str(item).strip()][:3]

    return {
        "score": max(0, min(100, score)),
        "strengths": strengths or fallback.get("strengths", []),
        "gaps": gaps or fallback.get("gaps", []),
        "followUps": follow_ups or fallback.get("followUps", []),
        "degraded": bool(raw.get("degraded", False)),
        "requirementCount": int(raw.get("requirementCount") or fallback.get("requirementCount", 0)),
    }


# 先算规则结果作为兜底，再让模型结果覆盖。
def build_match(training: TrainingSession, scene: Scene | None, resume: ResumeContext | None, llm_match: dict | None) -> dict:
    # 规则结果始终先算，模型不可用时可直接返回。
    fallback = fallback_match(training.jd_text or "", resume.content if resume else None, scene)
    if not llm_match:
        return fallback
    # 合并后以模型自报的 degraded 为准。
    merged = normalize_match(llm_match, fallback)
    merged["degraded"] = bool(llm_match.get("degraded", False))
    return merged
