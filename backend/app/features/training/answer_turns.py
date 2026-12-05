"""Pair by answer round; the first message in dialogue_order wins duplicates."""
from dataclasses import dataclass
from app.db.models import Message
from app.features.training.language import is_repeat_request


@dataclass(frozen=True)
class AnswerTurn:
    round_no: int
    question: Message
    answer: Message


# 把回答所在轮次换算成对应的提问轮次，文字与语音的偏移规则不同。
def question_round(answer_round: int, channel: str) -> int:
    # 回答轮号减去渠道偏移，即该回答对应的提问轮号。
    return answer_round - question_offset(channel)


# 文字面试里提问与回答同轮号（题目在上一轮回复里），故文字偏移为 1。
def question_offset(channel: str) -> int:
    return 1 if channel == "TEXT" else 0


# 把一堆消息按轮次配对成「提问 + 回答」，是报告与对比功能的最小单元。
def answer_turns(messages, channel: str) -> list[AnswerTurn]:
    # 按轮号收集 AI 提问，setdefault 保证同一轮只留最早一条。
    questions = {}
    for message in messages:
        # 只认真正的提问：AI 发出、非控制消息、且不是重述题的固定开场白。
        if message.speaker == "AI" and getattr(message, "kind", None) != "CONTROL" and not message.content.startswith("当然，我再说一遍："):
            # 同轮出现多条提问时保留第一条，避免后面的重复提问覆盖原题。
            questions.setdefault(message.round_no, message)
    # 按轮号收集配对结果，同一轮有多条回答时同样只留第一条。
    turns = {}
    for answer in messages:
        # 跳过用户重述题请求、控制消息和非法轮次，它们不是有效作答。
        if answer.speaker != "USER" or answer.round_no < 1 or getattr(answer, "kind", None) == "CONTROL" or is_repeat_request(answer.content):
            continue
        # 按渠道偏移找到该回答对应的提问。
        question = questions.get(question_round(answer.round_no, channel))
        if question is not None:
            # Non-counting "repeat the question" messages must not replace an answer.
            # 同一轮重复作答只保留第一次，保证轮次与回答一一对应。
            turns.setdefault(answer.round_no, AnswerTurn(answer.round_no, question, answer))
    # 按轮号升序输出，维持对话发生的先后顺序。
    return [turns[number] for number in sorted(turns)]
