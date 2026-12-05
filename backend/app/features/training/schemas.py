from datetime import datetime

from pydantic import Field

from app.core.schemas import ApiModel


# 新建训练会话的入参：场景、模式、追问深度与可选的训练计划任务绑定
class CreateSessionRequest(ApiModel):
    scene_id: str
    # 模式只允许标准/专项练习，非法枚举在入口就被 pydantic 拒绝
    mode: str = Field(default="STANDARD", pattern="^(STANDARD|DRILL)$")
    # 追问深度：标准 / 三层追问 / 压力追问
    depth: str = Field(default="STANDARD", pattern="^(STANDARD|THREE_LAYER|PRESSURE)$")
    language: str = Field(default="zh", pattern="^zh$")
    plan_id: str | None = None
    task_key: str | None = None
    # 是否启用证据驱动追问（按回答里的缺口继续问）
    evidence_driven: bool = False


# 训练中途调整追问深度的入参
class DepthRequest(ApiModel):
    depth: str = Field(pattern="^(STANDARD|THREE_LAYER|PRESSURE)$")


# 候选人发言入参：长度上限 2000 字，含“回复后结束本场”的快捷开关
class SendMessageRequest(ApiModel):
    content: str = Field(min_length=1, max_length=2000)
    finish_after_reply: bool = False


# 单条消息视图；flagged/flags 承载质量标记，供前端提示
class MessageView(ApiModel):
    id: str
    round_no: int
    speaker: str
    content: str
    flagged: bool
    flags: list[str]
    created_at: datetime


# 规范问答对视图：把提问消息与对应回答绑定成一轮，评分与逐字稿都以它为准
class AnswerTurnView(ApiModel):
    round_no: int
    question_message_id: str
    answer_message_id: str
    question: str
    answer: str
    flags: list[str] = Field(default_factory=list)


# 回答改写建议；degraded 表示模型不可用时走了规则降级
class MessageRewriteView(ApiModel):
    round_no: int
    original: str
    rewrite: str
    reason: str
    flags: list[str] = Field(default_factory=list)
    degraded: bool = False


# 一轮问答的返回结果：下一问、标记、是否结束与必问题覆盖情况
class TurnReplyView(ApiModel):
    round_no: int
    stage: str
    flags: list[str]
    message_id: str
    content: str
    finished: bool
    # 降级标记：模型调用失败过，前端据此弱化“智能追问”的表达
    degraded: bool
    question_total: int = 0
    question_covered: int = 0
    covered_question_indexes: list[int] = Field(default_factory=list)


# 会话详情视图（含消息、问答对与考核上下文），是前端主数据
class SessionView(ApiModel):
    id: str
    scene_id: str
    scene_title: str | None = None
    status: str
    stage: str
    current_round: int
    max_rounds: int
    channel: str = "TEXT"
    plan_id: str | None = None
    task_key: str | None = None
    mode: str = "STANDARD"
    depth: str = "STANDARD"
    language: str = "zh"
    duration_seconds: int | None = None
    delivery: dict | None = None
    recording_url: str | None = None
    started_at: datetime
    finished_at: datetime | None
    archived_at: datetime | None = None
    resume_filename: str | None = None
    resume_opening_degraded: bool = False
    jd_text: str | None = None
    job_match: dict | None = None
    question_plan: list[dict] = Field(default_factory=list)
    question_total: int = 0
    question_covered: int = 0
    covered_question_indexes: list[int] = Field(default_factory=list)
    # 条件锁：仅未开始/未产生有效问答时允许改深度等条件
    conditions_editable: bool = False
    # 锁定时给出人话原因，前端直接展示，避免用户反复试错
    conditions_locked_reason: str | None = None
    messages: list[MessageView] = Field(default_factory=list)
    answer_turns: list[AnswerTurnView] = Field(default_factory=list)
    assessment_context: dict | None = None


# 历史列表条目；不含消息正文，避免列表接口变重
class TrainingHistoryItem(ApiModel):
    id: str
    channel: str = "TEXT"
    delivery: dict | None = None
    recording_url: str | None = None
    duration_seconds: int | None = None
    scene_id: str
    scene_title: str
    status: str
    current_round: int
    max_rounds: int
    started_at: datetime
    finished_at: datetime | None
    overall_score: float | None = None
    evaluation_degraded: bool = False
    archived_at: datetime | None = None


# 自评项：轮次限定 1~12，与单场最大轮数保持一致
class SelfReviewItem(ApiModel):
    round_no: int = Field(ge=1, le=12)
    camera: bool = False
    structure: bool = False
    opening: bool = False
    note: str | None = Field(default=None, max_length=200)


# 批量自评入参，最多 12 条与轮次上限对齐
class SelfReviewRequest(ApiModel):
    items: list[SelfReviewItem] = Field(default_factory=list, max_length=12)


# 逐字稿人工修订入参：单条文本长度与用户发言上限一致
class TranscriptEditRequest(ApiModel):
    text: str = Field(min_length=1, max_length=2000)
