"""Validate public model checks and detect score/check contradictions."""


def validated_technical_checks(checks, turns) -> list[dict]:
    # 建立轮次 -> 回答原文的索引，用于逐字校验引用是否真实存在。
    answers = {turn.round_no: turn.answer.content for turn in turns}
    # 汇总通过校验的核查项。
    result = []
    # 逐条校验模型返回的公开核查结果，任何不合法项一律丢弃。
    for item in checks:
        # 结论值必须是三种枚举之一，否则整条不可信。
        if not isinstance(item, dict) or item.get("verdict") not in {"CORRECT", "ERROR", "UNCERTAIN"}:
            continue
        # 引用与理由都来自模型输出，后续要求二者都是非空字符串才采用。
        quote, reason = item.get("quote"), item.get("reason")
        # 引用必须逐字出现在对应轮次的回答里，否则视为模型臆造并整条丢弃。
        if isinstance(quote, str) and quote.strip() and isinstance(reason, str) and reason.strip() and quote in answers.get(item.get("roundNo"), ""):
            # 只保留白名单字段并截断长度，防止超长文本进入测评快照。
            result.append({"roundNo": item["roundNo"], "quote": quote[:500],
                           "verdict": item["verdict"], "reason": reason[:1000]})
    # 单场最多 4 条，避免核查项撑爆快照。
    return result[:4]


def score_conflicts(scores: dict, checks: list[dict]) -> list[dict]:
    # 条件锁：仅当内容与逻辑为满档时才检查矛盾；低分时错误与低分自洽，无需核对。
    if scores.get("logic", 0) < 5:
        # 空列表表示无需人工核对。
        return []
    # 每条 ERROR 结论生成一条冲突提示，交人工核对该错误的重要性与评分依据。
    return [{"roundNo": item["roundNo"], "quote": item["quote"],
             "reason": "专业核查标记为错误，但内容与逻辑为最高档，需要核对该错误的重要性与评分依据。"}
            for item in checks if item["verdict"] == "ERROR"]
