"""Project editable media transcripts from the same canonical pairs as scoring."""
from app.features.training.answer_turns import answer_turns


# 生成可编辑逐字稿：语音/视频按规范问答对重算，其余通道原样透传
def transcript_delivery(delivery, messages, channel: str) -> dict | None:
    # 只有语音/视频需要逐字稿，其他通道直接返回，避免多余加工
    if channel not in {"VOICE", "VIDEO"}:
        return delivery
    # 浅拷贝，避免就地修改调用方持有的 delivery 对象
    result = dict(delivery or {})
    # 按轮次索引已保存的逐字稿，用来保留人工修改与时间轴等媒体字段
    saved = {item.get("roundNo"): item for item in result.get("transcript", []) if isinstance(item, dict)}
    # 以规范问答对为骨架重建逐字稿；媒体字段从已保存数据回填，缺失即置空
    result["transcript"] = [
        {**saved.get(turn.round_no, {}), "roundNo": turn.round_no,
         "question": turn.question.content, "text": turn.answer.content,
         "questionMessageId": turn.question.id, "answerMessageId": turn.answer.id,
         "startMs": saved.get(turn.round_no, {}).get("startMs"),
         "endMs": saved.get(turn.round_no, {}).get("endMs"),
         "confidence": saved.get(turn.round_no, {}).get("confidence"),
         "edited": bool(saved.get(turn.round_no, {}).get("edited", False))}
        for turn in answer_turns(messages, channel)
    ]
    return result
