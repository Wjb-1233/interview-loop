"""文字回复与录音转写的轮次含义不同，按业务顺序排列问答。"""
from sqlalchemy import and_, case, exists, or_, select
from sqlalchemy.orm import aliased

from app.db.models import Message


# 返回「对话顺序」排序键，用来把同一轮的问答排成真实发生的先后。
def dialogue_order(channel: str):
    # 文字：开场 AI(0)，回答 USER(n)，随后追问 AI(n)。
    # 语音/视频：一轮中先保存问题 AI(n)，再保存回答 USER(n)。
    first_speaker = 'USER' if channel == 'TEXT' else 'AI'
    # 先按轮号，再按渠道决定的发言人先后，最后用时间与 id 兜底保证稳定。
    return (Message.round_no, case((Message.speaker == first_speaker, 0), else_=1), Message.created_at, Message.id)


# SQL 侧判断「这一轮里该发言者的第一条消息」的谓词。
def first_message_in_round(message):
    """SQL predicate for the first same-speaker message in dialogue_order()."""
    # 自连接别名，用子查询排除同一轮里更早的同发言人消息。
    earlier = aliased(Message)
    # 控制消息不参与排序；存在更早的同轮同发言人消息时返回假。
    return and_(message.kind != "CONTROL", ~exists(select(1).where(
        earlier.kind != "CONTROL",
        earlier.session_id == message.session_id,
        earlier.speaker == message.speaker,
        earlier.round_no == message.round_no,
        or_(earlier.created_at < message.created_at,
            and_(earlier.created_at == message.created_at, earlier.id < message.id)),
    ).correlate(message)))
