"""Freeze the actual scoring instructions used by each new interview attempt."""
import copy
import hashlib

# 评分口径版本号：每调整一次评分 prompt 或维度定义都必须换新 id，历史报告才能追溯用哪套口径。
STANDARD_ID = "expression-2026-11-25-v1"
# 四维键名到中文展示名的映射，证据校验与前端标签都以此为准，避免各处自造文案。
DIMENSION_LABELS = {"logic": "内容与逻辑", "relevance": "贴合问题", "correctness": "信息完整", "concision": "表达干净"}


def current_standard() -> dict:
    # 延迟导入：scoring 模块反向依赖本模块，放在函数内可避免循环导入。
    from app.features.evaluations.scoring import SYSTEM_PROMPT

    # 冻结快照：hash 由 prompt 正文算出，prompt 一改，历史快照的 hash 就对不上，便于查处口径漂移。
    return {"id": STANDARD_ID, "scale": {"min": 1, "max": 5, "integer": True},
            "dimensions": dict(DIMENSION_LABELS),
            "scope": "中文面试表达；专业内容按场景考察点核查，不预测招聘结果。",
            "hash": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest(),
            "systemPrompt": SYSTEM_PROMPT,
            "humanCalibration": "PENDING", "effectiveFrom": "2026-11-25"}


def scoring_prompt(context: dict | None) -> str:
    # 取面试创建时冻结在会话上下文里的评分标准，历史数据可能为空。
    frozen = (context or {}).get("scoringStandard")
    # 只有快照完整（systemPrompt 是字符串）才复用，否则退回默认 prompt，避免半截数据把口径改坏。
    if isinstance(frozen, dict) and isinstance(frozen.get("systemPrompt"), str):
        return frozen["systemPrompt"]
    # 延迟导入避免循环依赖。
    from app.features.evaluations.scoring import SYSTEM_PROMPT
    # 无冻结快照（老会话）时用当前默认 prompt 兜底。
    return SYSTEM_PROMPT


def standard_metadata(context: dict | None) -> dict:
    # 同样取会话里冻结的标准快照。
    frozen = (context or {}).get("scoringStandard")
    # 缺失快照时明确标为未版本化，绝不冒充某个版本号。
    if not isinstance(frozen, dict):
        return {"id": "legacy-unversioned", "humanCalibration": "UNKNOWN"}
    # 深拷贝并剔除体积大的 systemPrompt，防止调用方改到冻结快照本身。
    return copy.deepcopy({key: value for key, value in frozen.items() if key != "systemPrompt"})
