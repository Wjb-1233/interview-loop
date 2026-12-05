"""Shared evidence requirements for reports and formal growth comparisons."""
from sqlalchemy import LargeBinary, and_, case, cast, exists, func, select
from sqlalchemy.orm import aliased

from app.db.models import Evaluation, EvaluationEvidence, Message, TrainingSession
from app.features.training.answer_turns import answer_turns, question_offset
from app.features.training.message_order import first_message_in_round
from app.features.training.policy import MIN_GROWTH_ROUNDS

DIMENSIONS = ("logic", "relevance", "correctness", "concision")


def verified_rows(rows, messages, training):
    # 消息 id 索引：证据行只存 id，需要据此找回原文核对。
    by_id = {message.id: message for message in messages}
    # 轮次 -> 问答配对；问答匹配规则随通道（文字/语音）不同。
    turns = {turn.round_no: turn for turn in answer_turns(messages, training.channel)}
    # 逐条校验证据：维度合法、问答消息角色正确、引用逐字出现、理由与下一步动作非空，全满足才采信。
    return [row for row in rows if (
        row.dimension in DIMENSIONS
        and (question := by_id.get(row.question_message_id)) is not None
        and (answer := by_id.get(row.answer_message_id)) is not None
        and question.speaker == "AI" and answer.speaker == "USER"
        and (turn := turns.get(row.round_no)) is not None
        and turn.question.id == question.id and turn.answer.id == answer.id
        and answer.round_no == row.round_no
        and row.quote and row.quote.strip() and row.quote in answer.content
        and row.reason.strip() and row.next_action.strip()
    )]


def quality(evaluation, training, evidence):
    # 缺失维度 = 四个维度中没有任何一条通过校验证据的那些。
    missing = [key for key in DIMENSIONS if key not in {row.dimension for row in evidence}]
    # 状态机按优先级判断：需重算 > 需复核 > 规则降级 > 样本不足 > 证据不足 > 已验证。
    if (training.delivery or {}).get("rescoreRequired"):
        status = "PENDING_RESCORE"
    # 人工复核标记优先于降级与样本量判断。
    elif evaluation.review_required:
        status = "REVIEW_REQUIRED"
    # 模型调用失败降级成规则评分，状态标 RULE_BASED，不参与成长对比。
    elif evaluation.degraded:
        status = "RULE_BASED"
    # 轮次未达成长对比的最低要求。
    elif training.current_round < MIN_GROWTH_ROUNDS:
        status = "LIMITED_SAMPLE"
    # 仍有维度缺证据，结论不完整。
    elif missing:
        status = "INSUFFICIENT_EVIDENCE"
    # 以上条件都不成立才算已验证。
    else:
        status = "VERIFIED"
    # 只有已验证 + 已结束 + 中文 + 非迁移测评才允许进入成长对比。
    eligible = status == "VERIFIED" and training.status == "FINISHED" and training.language == "zh" and (training.assessment_context or {}).get("purpose") != "TRANSFER"
    # 汇总状态、缺失维度与是否可参与成长对比。
    return {"quality_status": status, "missing_evidence_dimensions": missing, "eligible_for_growth": eligible, "answered_rounds": training.current_round}


def formal_filters():
    """SQL equivalent of quality(), including exact, case-sensitive quote matching."""
    # 与 quality() 等价的 SQL 条件；任一条不满足即不算正式样本。
    filters = [Evaluation.degraded.is_(False), TrainingSession.status == "FINISHED",
               Evaluation.review_required.is_(False),
               func.coalesce(TrainingSession.assessment_context["purpose"].as_string(), "PRACTICE") != "TRANSFER",
               TrainingSession.current_round >= MIN_GROWTH_ROUNDS,
               TrainingSession.language == "zh",
               TrainingSession.delivery["rescoreRequired"].as_boolean().is_not(True)]
    # 四个维度各自要求存在一条逐字可核对的证据行。
    for dimension in DIMENSIONS:
        # 别名出问题/回答两条消息表，供相关子查询使用。
        question, answer = aliased(Message), aliased(Message)
        # 用相关子查询判断该维度是否有合格证据，避免把全量数据拉到 Python 侧。
        filters.append(exists(select(1).select_from(EvaluationEvidence)
            .join(question, question.id == EvaluationEvidence.question_message_id)
            .join(answer, answer.id == EvaluationEvidence.answer_message_id)
            .where(
                EvaluationEvidence.evaluation_id == Evaluation.id,
                EvaluationEvidence.dimension == dimension,
                question.session_id == TrainingSession.id, answer.session_id == TrainingSession.id,
                question.speaker == "AI", answer.speaker == "USER",
                first_message_in_round(question), first_message_in_round(answer),
                answer.round_no == EvaluationEvidence.round_no,
                question.round_no == EvaluationEvidence.round_no - case((TrainingSession.channel == "TEXT", question_offset("TEXT")), else_=question_offset("VOICE")),
                # 引用、理由、下一步动作去掉空白后都必须非空。
                func.length(func.trim(EvaluationEvidence.quote)) > 0,
                func.length(func.trim(EvaluationEvidence.reason)) > 0,
                func.length(func.trim(EvaluationEvidence.next_action)) > 0,
                # 逐字且区分大小写的引用匹配：用字节级 instr，避免 LIKE 的模糊命中。
                func.instr(cast(answer.content, LargeBinary), cast(EvaluationEvidence.quote, LargeBinary)) > 0,
            ).correlate(Evaluation, TrainingSession)))
    return filters


def training_order():
    # 统一排序键：结束时间（缺失退化为开始时间）优先，再按开始时间与 id，保证分页稳定。
    return (func.coalesce(TrainingSession.finished_at, TrainingSession.started_at).desc(),
            TrainingSession.started_at.desc(), TrainingSession.id.desc())


def earlier_training(training):
    # A stable lexicographic order independent of when a report was (re)graded.
    # 局部导入，避免模块顶层引入无关依赖。
    from sqlalchemy import or_
    # 结束时间缺失时退化为开始时间，保证每条训练都有可比时间点。
    ended = func.coalesce(TrainingSession.finished_at, TrainingSession.started_at)
    # 当前这条训练的时间点，作为比较基准。
    current_end = training.finished_at or training.started_at
    # 时间更早，或时间相同但开始更早 / id 更小；与报告重算时间无关，顺序稳定。
    return or_(ended < current_end,
               and_(ended == current_end, TrainingSession.started_at < training.started_at),
               and_(ended == current_end, TrainingSession.started_at == training.started_at,
                    TrainingSession.id < training.id))
