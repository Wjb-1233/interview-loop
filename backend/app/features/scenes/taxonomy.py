from typing import Literal


# 场景分类字面量，前端下拉与迁移脚本共用同一套取值
SceneCategory = Literal[
    "HR 初面", "技术一面", "技术二面 / 复面", "交叉面 / 总监面",
    "HRBP/HR 终面", "大老板 / 高管终面",
]
# 难度三档，与题库和评分维度保持一致
SceneDifficulty = Literal["入门", "中级", "进阶"]

# 旧分类到新分类的映射，读历史数据时按此归一
LEGACY_CATEGORIES: dict[str, SceneCategory] = {
    "行为面试": "HR 初面",
    "压力面试": "交叉面 / 总监面",
    "技术面试": "技术一面",
    "传统面试": "HR 初面",
    "通用沟通": "HR 初面",
    "薪资沟通": "HRBP/HR 终面",
}

# 评分维度展示名，顺序即前端展示顺序
DIMENSION_LABELS = ["内容与逻辑", "信息完整", "表达干净", "贴合问题"]


def normalize_bank(raw):
    """把历史字符串题库与新的对象题库统一成 [{text, dimension, difficulty}]。"""
    # 统一输出对象数组，老字符串数据补成完整结构
    result = []
    # raw 可能为 None，这里兜底成空列表
    for item in raw or []:
        # 老格式整条就是问题文本，维度与难度留空交给上层补
        if isinstance(item, str):
            text = item.strip()
            if text:
                result.append({"text": text, "dimension": None, "difficulty": None})
        # 新格式按字段取，缺字段时回落为 None
        elif isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            # 空文本直接丢弃，不留下空问题
            if text:
                result.append(
                    {
                        "text": text,
                        "dimension": item.get("dimension") or None,
                        "difficulty": item.get("difficulty") or None,
                        # rubric 是可选评分细则，只有对象形态才带上
                        **({"rubric": item["rubric"]} if isinstance(item.get("rubric"), dict) else {}),
                    }
                )
    return result
