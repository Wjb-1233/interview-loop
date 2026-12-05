"""Read-only report projection and revision snapshots."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Evaluation, EvaluationEvidence, Message, ResumeContext, TrainingPlan, TrainingSession
from app.features.evaluations import objectives
from app.features.evaluations.schemas import DimensionScores, EvidenceView, EvaluationView
from app.features.evaluations.scoring import speech_statistics
from app.features.evaluations.quality import earlier_training, formal_filters, quality, training_order, verified_rows
from app.features.training.answer_turns import answer_turns
from app.features.training.message_order import dialogue_order
from app.features.training.comparison_conditions import condition_filters


# 专业核查与四维评分矛盾且未消解时的统一对外文案，前后端都以此为准。
SCORE_UNAVAILABLE_REASON = "本场专业核查与四维评分矛盾，分数暂不可用，请重新作答或重评"


def score_unavailable_reason(evaluation: Evaluation) -> str | None:
    """矛盾未消解时分数会误导：只在读取层置空，库里的历史值不动。"""
    # 需要人工复核（矛盾未消解）时返回原因，其余情况正常给分。
    return SCORE_UNAVAILABLE_REASON if evaluation.review_required else None


# 把库里的评分行投影成对外视图：证据正文、历史对比、语音统计都在读取时现拼，避免存冗余副本。
async def to_view(session: AsyncSession, evaluation: Evaluation) -> EvaluationView:
    # 先取训练会话：消息排序与比较条件都要用到它的通道、场景等信息。
    current_session = await session.get(TrainingSession, evaluation.session_id)
    # 取该报告的全部证据行，其中可能含消息已被改写的失效行，交给 verified_rows 统一过滤。
    evidence_rows = (await session.scalars(
        select(EvaluationEvidence).where(EvaluationEvidence.evaluation_id == evaluation.id)
    )).all()
    # 拉全量消息并按通道的对话顺序排序，证据里的问答正文由此回填。
    messages = (await session.scalars(
        select(Message).where(Message.session_id == evaluation.session_id).order_by(*dialogue_order(current_session.channel))
    )).all()
    # 建 id 索引，避免逐条证据再查库。
    by_id = {message.id: message for message in messages}
    # 只保留能配对到已核实问答的证据，正文以库里消息为准，不信任证据行里的副本。
    evidence = [
        EvidenceView(
            dimension=row.dimension,
            round_no=row.round_no,
            question_message_id=row.question_message_id,
            answer_message_id=row.answer_message_id,
            question=by_id[row.question_message_id].content,
            answer=by_id[row.answer_message_id].content,
            quote=row.quote,
            reason=row.reason,
            next_action=row.next_action,
            resume_quote=row.resume_quote,
        )
        for row in verified_rows(evidence_rows, messages, current_session)
    ]
    # 取该用户全部训练计划，用于反查本场被哪份计划引用。
    plans = (await session.scalars(
        select(TrainingPlan).where(TrainingPlan.user_id == evaluation.user_id)
    )).all()
    # 计划任务的 sourceSessionId 命中本场即视为归属该计划，取第一个命中项。
    plan = next((item for item in plans if any(
        task.get("sourceSessionId") == evaluation.session_id for task in (item.tasks or [])
    )), None)
    # 报告质量（降级、证据不足、样本不足、可成长对比）统一由 quality 判定，不在各分支里散落判断。
    report_quality = quality(evaluation, current_session, evidence)
    # 矛盾未消解时置空分数，只影响读取层。
    unavailable_reason = score_unavailable_reason(evaluation)
    # 简历上下文参与上一次训练的匹配条件（同简历/JD 才可比较）。
    current_resume = await session.get(ResumeContext, evaluation.session_id)
    # 逐轮识别题型，仅用于展示与统计，不影响分数。
    question_types = [{'roundNo': turn.round_no, 'type': objectives.question_type(turn.question.content)}
                      for turn in answer_turns(messages, current_session.channel)]
    # 比较场景、方式、强度、语言及相同简历/JD。
    # 找上一场可比的正式训练：同条件筛选 + 时间更早 + 只看正式场次，取最近一条。
    previous = await session.scalar(
        select(Evaluation)
        .join(TrainingSession, TrainingSession.id == Evaluation.session_id)
        .outerjoin(ResumeContext, ResumeContext.session_id == TrainingSession.id)
        .where(
            *condition_filters(current_session, current_resume.content if current_resume else None),
            Evaluation.user_id == evaluation.user_id,
            TrainingSession.user_id == evaluation.user_id,
            Evaluation.id != evaluation.id,
            earlier_training(current_session),
            *formal_filters(),
        )
        .order_by(*training_order())
        .limit(1)
    )
    # 组装对外视图；质量字段用 **report_quality 展开，避免与其它字段重复赋值。
    return EvaluationView(
        id=evaluation.id,
        session_id=evaluation.session_id,
        scores=DimensionScores(
            logic=evaluation.logic_score,
            appropriateness=evaluation.appropriateness_score,
            correctness=evaluation.correctness_score,
            relevance=evaluation.relevance_score,
            concision=evaluation.concision_score,
        ),
        # 矛盾未消解时即使库里有分也不对外给数字。
        overall_score=None if unavailable_reason else evaluation.overall_score,
        score_unavailable_reason=unavailable_reason,
        risk_flags=evaluation.risk_flags or [],
        summary=evaluation.summary,
        suggestions=evaluation.suggestions,
        style_tags=evaluation.style_tags,
        created_at=evaluation.created_at,
        degraded=evaluation.degraded,
        # 展开质量字段：降级标记、质量状态、缺失证据维度、成长对比资格等。
        **report_quality,
        # 修订号由历史快照条数推导，加 1 即当前版本，不额外存计数避免不一致。
        revision=len(evaluation.revision_history or []) + 1,
        revision_history=evaluation.revision_history or [],
        evidence=evidence,
        plan_id=current_session.plan_id or (plan.id if plan else None),
        # 库内统计与实时重算合并，实时值覆盖旧值，保证历史报告也能补全新算法指标。
        speech_stats={**(evaluation.speech_stats or {}), **speech_statistics(messages, current_session.channel)},
        assessment=evaluation.assessment,
        technical_checks=(evaluation.speech_stats or {}).get("technicalChecks", []),
        question_types=question_types,
        reference=evaluation.reference_text,
        upgrades=evaluation.upgrades or [],
        stability=evaluation.stability,
        # 只有具备成长对比资格才给出上一次分数，样本不足时宁可不给，避免误读为退步。
        previous_scores=DimensionScores(
            logic=previous.logic_score,
            appropriateness=previous.appropriateness_score,
            correctness=previous.correctness_score,
            relevance=previous.relevance_score,
            concision=previous.concision_score,
        ) if previous and report_quality["eligible_for_growth"] else None,
        previous_overall=previous.overall_score if previous and report_quality["eligible_for_growth"] else None,
    )



# 改稿或重评成功前冻结旧文本与证据：先序列化当前视图，再落库，保证任何时候都能回溯。
async def evaluation_snapshot(session: AsyncSession, evaluation: Evaluation, training: TrainingSession) -> dict:
    """Freeze the old text and evidence before transcript edits or a successful regrade."""
    # 以对外视图为快照来源，历史版本与当时用户看到的内容一致。
    view = await to_view(session, evaluation)
    # 排除逐版堆叠字段，防止快照自我嵌套导致体积膨胀。
    snapshot = view.model_dump(mode="json", by_alias=True, exclude={"revision_history", "previous_scores", "previous_overall"})
    # 历史版本冻结的是当时的库内分数，即使读取层把它标成不可用。
    snapshot["overallScore"] = evaluation.overall_score
    # 历史快照不保留「分数不可用」标记：它描述的是当下的核查状态，不是当时的分数事实。
    snapshot.pop("scoreUnavailableReason", None)
    return snapshot

