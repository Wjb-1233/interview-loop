"""Coverage means a required question actually appeared, independent of turn count."""
import re
from difflib import SequenceMatcher


# 归一化题面：题库与对话两侧必须用同一口径，才能比较是否命中
def normalized_question(text: str) -> str:
    # 先剥离“(考察：…)”这类标注，否则同一道题换个考标注记就被判为不同题
    text = re.sub(r"[（(]考察[：:].*?[）)]", "", text)
    return re.sub(r"[^\w\u4e00-\u9fff]", "", text).casefold()


# 返回题库中已被实际问到的题目下标；是否覆盖与对话轮数无关，只看题目真的出现过
def covered_question_indexes(bank: list[dict], questions: list[str]) -> list[int]:
    # 预先把题库题面归一化，避免在内层循环里重复计算
    targets = [normalized_question(item.get("text", "")) for item in bank]
    # 用集合去重：同一道必问题被多轮追问也只算一次覆盖
    covered = set()
    # 逐条比对 AI 实际提出的问题，识别命中必问题的那些
    for raw in questions:
        # 与题库同一套归一化规则，保证两端比较口径一致
        question = normalized_question(raw)
        if not question:
            continue
        # One focused question must not tick several similar required questions.
        exact = next((i for i, target in enumerate(targets) if target and target == question), None)
        if exact is not None:
            covered.add(exact)
            continue
        # 相似度打分：长题面用子串包含判定更稳，否则退回序列相似度
        candidates = [(i, 1.0 if len(target) >= 8 and target in question
                       else SequenceMatcher(None, target, question).ratio())
                      for i, target in enumerate(targets) if target]
        if candidates:
            # 本题最多只勾中一个必问题，且相似度需达 0.9 阈值，避免一题勾掉多道相似题
            index, similarity = max(candidates, key=lambda item: item[1])
            if similarity >= 0.9:
                covered.add(index)
    return sorted(covered)


# 从消息流里挑出真正的面试问题，过滤掉控制系统消息与重复播报
def dialogue_questions(messages) -> list[str]:
    # 只保留 AI 发言、非 CONTROL 类、且不是“我再说一遍”重复播报的内容
    return [message.content for message in messages if message.speaker == "AI"
            and getattr(message, "kind", None) != "CONTROL"
            and not message.content.startswith("当然，我再说一遍：")]
