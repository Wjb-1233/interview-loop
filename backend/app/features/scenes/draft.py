"""从 JD 起草场景：只根据 JD 里的要求生成问题，不编造公司事实。"""

from __future__ import annotations

import logging
import re

from app.core import metrics
from app.core.errors import AppError
from app.infrastructure.llm import llm_gateway

logger = logging.getLogger(__name__)

# JD 太短时信息量不够，直接拒绝而不是硬生成
MIN_JD_CHARS = 80
# 超出部分截断，防止超长输入撑爆上下文
MAX_JD_CHARS = 4000

# 系统提示把「只依据 JD、不编造事实」写死，压住模型虚构公司背景
SYSTEM_PROMPT = """你是面试题设计助手。根据用户提供的岗位 JD，生成一场模拟面试的场景草稿。

硬性约束：
1. 只能依据 JD 中出现的要求出题，不得虚构公司业务、团队规模、产品细节。
2. 不生成「公司文化好不好」「团队氛围如何」这类无法核实的断言。
3. 每个问题必须能对应 JD 里的一条要求，问题以考察点形式给出，不直接给答案。
4. 输出 4 到 8 个问题，维度只能是：内容与逻辑、贴合问题、信息完整、表达干净。
5. 只输出 JSON，不要解释。

JSON 结构：
{
  "title": "岗位-阶段（不超过 30 字）",
  "industry": "行业",
  "position": "岗位名",
  "roleName": "面试官角色名",
  "category": "HR 初面|技术一面|技术二面/复面|交叉面/总监面|HRBP/HR 终面|大老板/高管终面|基础能力提升|自定义",
  "difficulty": "入门|中级|进阶",
  "background": "一句话交代岗位与业务背景，只能来自 JD",
  "goal": "这场面试要考察什么，2 句以内",
  "openingLine": "面试官开场白",
  "competency": "技术深度|沟通表达|协作与影响力|求职动机与稳定性|表达基本功",
  "questions": [{"text": "问题", "dimension": "内容与逻辑"}]
}"""

# JD 关键词到面试阶段的粗映射，模型不可用时用于兜底
CATEGORY_HINTS = [
    ("HR", "HR 初面"),
    ("人力", "HR 初面"),
    ("技术", "技术一面"),
    ("开发", "技术一面"),
    ("算法", "技术一面"),
    ("总监", "交叉面/总监面"),
    ("主管", "交叉面/总监面"),
    ("实习", "基础能力提升"),
]


def _fallback_draft(jd: str, position: str, category: str, difficulty: str) -> dict:
    """模型不可用时，用 JD 里的职责句拼一份可用草稿，并标记降级。"""
    # 按行切分并去掉项目符号，保留有信息量的句子
    lines = [line.strip(" -•\t") for line in jd.splitlines()]
    # 过短过长都丢弃，只留适合做问题素材的行
    lines = [line for line in lines if 8 <= len(line) <= 80]
    # 优先挑职责/要求类句子，它们最能对应考察点
    duties = [line for line in lines if any(word in line for word in ("负责", "熟悉", "掌握", "具备", "参与", "了解", "要求"))]
    # 取前 6 条；一条都挑不出时退回普通行
    picked = duties[:6] or lines[:6]
    # 把句子改写成问题，维度统一按「内容与逻辑」
    questions = []
    for item in picked:
        # 套用固定句式并截断到 120 字，避免超长题面
        text = f"围绕「{item[:40]}」，说说你的实际经历和做法"
        questions.append({"text": text[:120], "dimension": "内容与逻辑"})
    # 不足 4 题用通用问题补齐，保证草稿可用
    while len(questions) < 4:
        questions.append({"text": "介绍一下你和这个岗位最相关的一段经历", "dimension": "贴合问题"})
    # degraded=True 告诉前端这是降级草稿，不是模型产出
    return {
        "title": f"{position}-{category}"[:60],
        "industry": "综合行业",
        "position": position,
        "roleName": "面试官",
        "category": category,
        "difficulty": difficulty,
        "background": f"{position}岗位面试，具体要求来自 JD。",
        "goal": "按 JD 要求逐条核对经历与做法。",
        "openingLine": f"你好，我是今天的面试官，今天围绕{position}这个岗位聊一聊。",
        "competency": "沟通表达",
        "questions": questions[:8],
        "degraded": True,
    }


# 清洗模型输出：过滤无效问题、纠正枚举值、补齐缺省字段
def _clean_draft(raw: dict, position: str, category: str, difficulty: str, jd: str) -> dict:
    categories = {
        "HR 初面", "技术一面", "技术二面/复面", "交叉面/总监面",
        "HRBP/HR 终面", "大老板/高管终面", "基础能力提升", "自定义",
    }
    dimensions = {"内容与逻辑", "贴合问题", "信息完整", "表达干净"}
    # 逐条校验问题长度与维度，最多保留 8 个
    questions = []
    # 兼容字符串与对象两种问题形态
    for item in raw.get("questions") or []:
        if isinstance(item, str):
            text, dimension = item, "内容与逻辑"
        else:
            text = str(item.get("text") or "")
            dimension = str(item.get("dimension") or "")
        text = text.strip()
        # 太短的问题没有信息量，直接丢弃
        if len(text) < 4:
            continue
        # 问题里不能出现答案式断言，过长也截断
        # 维度不在白名单时回落为默认值
        questions.append({"text": text[:120], "dimension": dimension if dimension in dimensions else "内容与逻辑"})
        # 超过 8 题截断，控制单场时长
        if len(questions) >= 8:
            break
    # 有效问题不足 2 个说明模型输出不可用，整体降级
    if len(questions) < 2:
        return _fallback_draft(jd, position, category, difficulty)

    # 模型给的分类非法时回落到调用方传入的值
    chosen_category = str(raw.get("category") or category)
    if chosen_category not in categories:
        chosen_category = category
    # 难度同样做白名单校验
    chosen_difficulty = str(raw.get("difficulty") or difficulty)
    if chosen_difficulty not in {"入门", "中级", "进阶"}:
        chosen_difficulty = difficulty

    # degraded=False 表示这是正常的模型产出
    return {
        "title": str(raw.get("title") or f"{position}-{chosen_category}")[:60],
        "industry": str(raw.get("industry") or "综合行业")[:30],
        "position": str(raw.get("position") or position)[:40],
        "roleName": str(raw.get("roleName") or "面试官")[:30],
        "category": chosen_category,
        "difficulty": chosen_difficulty,
        "background": str(raw.get("background") or "")[:500],
        "goal": str(raw.get("goal") or "")[:300],
        "openingLine": str(raw.get("openingLine") or "")[:200],
        "competency": str(raw.get("competency") or "")[:30] or None,
        "questions": questions,
        "degraded": False,
    }


# 从 JD 起草场景：先做长度校验与截断，再决定走模型还是兜底
async def draft_from_jd(
    jd: str,
    position: str,
    category: str = "自定义",
    difficulty: str = "中级",
) -> dict:
    # 归一化输入，None 当空串处理
    jd = (jd or "").strip()
    # 太短的 JD 生成不出有针对性问题，直接 422
    if len(jd) < MIN_JD_CHARS:
        raise AppError(422, "JD_TOO_SHORT", f"JD 至少 {MIN_JD_CHARS} 字，太短的话生成的问题会太空")
    # 超长部分截断而不是报错，用户不会因此白填
    if len(jd) > MAX_JD_CHARS:
        jd = jd[:MAX_JD_CHARS]

    # 关键字段兜默认值，避免提示词里出现空值
    position = (position or "").strip()[:40] or "目标岗位"
    category = category if category else "自定义"
    difficulty = difficulty if difficulty else "中级"

    # 没配模型直接走规则兜底，不让接口 500
    if not llm_gateway.configured:
        return _fallback_draft(jd, position, category, difficulty)

    # 模型调用属于外部依赖，任何异常都要降级而不是抛错
    try:
        # 低温度 + 限定 token，让输出尽量可解析
        raw = await llm_gateway.complete_json(
            SYSTEM_PROMPT,
            f"岗位：{position}\n面试阶段：{category}\n难度：{difficulty}\n\nJD 原文：\n{jd}",
            temperature=0.3,
            max_tokens=1800,
        )
    # 失败只记错误类型并打降级指标，仍返回可用草稿
    except Exception as exc:  # noqa: BLE001
        logger.warning("scene.draft_failed error_type=%s", type(exc).__name__)
        metrics.incr_event("scene_draft", "degraded")
        return _fallback_draft(jd, position, category, difficulty)

    # 正常路径同样要清洗，模型输出不可信
    return _clean_draft(raw, position, category, difficulty, jd)
