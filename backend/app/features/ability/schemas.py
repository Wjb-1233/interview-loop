from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.schemas import ApiModel


# 能力维度：逻辑性 / 相关性 / 正确性 / 简洁性
Dimension = Literal["logic", "relevance", "correctness", "concision"]


# 提交一次作答：answer 长度做上下限约束
class AbilityAttemptInput(ApiModel):
    evaluation_id: str
    answer: str = Field(min_length=12, max_length=3000)


# AI 生成的结构化反馈：分数、原文引用、优点、差距与下一步动作
class AbilityFeedback(ApiModel):
    score: int = Field(ge=1, le=5)
    answer_quote: str = Field(min_length=1, max_length=240)
    strength: str = Field(min_length=4, max_length=500)
    gap: str = Field(min_length=4, max_length=500)
    next_action: str = Field(min_length=4, max_length=300)


# 作答记录视图：在反馈基础上补充原文与时间
class AbilityAttemptView(AbilityFeedback):
    id: str
    answer: str
    created_at: datetime


# 复盘里的一轮问答
class AbilityReviewTurn(ApiModel):
    round_no: int
    question: str
    answer: str
    flags: list[str] = Field(default_factory=list)
    is_focus_evidence: bool = False


# 复盘给出的单句改写建议
class AbilityReviewSuggestion(ApiModel):
    round_no: int
    problem: str
    original: str
    rewrite: str


# 训练页聚合视图：报告、维度、证据、复盘与作答历史一次性返回
class AbilityPracticeView(ApiModel):
    evaluation_id: str
    session_id: str
    scene_id: str
    scene_title: str
    round_count: int
    overall_score: float
    report_summary: str
    dimension: Dimension
    dimension_label: str
    baseline_score: int
    report_degraded: bool
    question: str
    original_answer: str
    evidence_quote: str | None
    evidence_reason: str | None
    target_action: str
    review_turns: list[AbilityReviewTurn]
    report_suggestions: list[AbilityReviewSuggestion]
    attempts: list[AbilityAttemptView]
