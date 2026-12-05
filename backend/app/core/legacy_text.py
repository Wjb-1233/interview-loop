"""兼容历史数据：把旧维度名称统一成当前叫法。

数据库里 rename 之前生成的评分摘要、建议、微课仍会带「感染力」，
在读取并再次喂给模型前统一替换，避免旧文案扩散到新内容里。
"""

from __future__ import annotations

LEGACY_LABELS = {
    # 最初叫「感染力」，后来并入「正确性」，最终并入「信息完整」
    "感染力": "信息完整",
    "逻辑性": "内容与逻辑",
    "针对性": "贴合问题",
    "正确性": "信息完整",
    "简洁度": "表达干净",
    "得体性": "表达干净",
    "五维": "四维",
    "impact": "correctness",
}


def modernize(value):
    """递归替换字符串里的旧维度名称。"""
    # 字符串：逐个把命中的旧名称替换成新名称
    if isinstance(value, str):
        for old, new in LEGACY_LABELS.items():
            if old in value:
                value = value.replace(old, new)
        return value
    # 列表：逐个元素递归处理
    if isinstance(value, list):
        return [modernize(item) for item in value]
    # 字典：键名也按映射表改写，值递归处理
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            # 未登记为旧名称的键保持原样
            new_key = LEGACY_LABELS.get(key, key)
            result[new_key] = modernize(item)
        return result
    return value
