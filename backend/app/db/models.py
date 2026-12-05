from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from sqlalchemy.dialects.mysql import DATETIME as MySQLDateTime

from app.db.base import Base

# Preserve event order when a learner completes several actions in one second.
UTC_DATETIME = DateTime(timezone=True).with_variant(MySQLDateTime(fsp=6), "mysql")


def uid() -> str:
    # 主键统一用 uuid4 字符串：客户端可预先生成，跨库迁移不依赖自增序列
    return str(uuid4())


def now() -> datetime:
    # 统一存 UTC：多时区部署下时间比较才不会错位
    return datetime.now(timezone.utc)


# 创建/更新时间由 ORM 维护，onupdate 在每次 UPDATE 时自动刷新
class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, onupdate=now, nullable=False)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(60))
    role: Mapped[str] = mapped_column(String(20), default="STUDENT", index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    bio: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # 生产环境开启邮箱验证后，新注册用户先为 false
    email_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    avatar: Mapped[str | None] = mapped_column(Text, nullable=True)


# 刷新令牌只存哈希：即使库泄露也拿不到可用令牌
class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTC_DATETIME)
    # 撤销用标记而不是删除，保留令牌轮换的审计痕迹
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now)


class Scene(TimestampMixin, Base):
    __tablename__ = "scenes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    category: Mapped[str] = mapped_column(String(30), index=True)
    title: Mapped[str] = mapped_column(String(100))
    industry: Mapped[str] = mapped_column(String(60), default="综合行业")
    position: Mapped[str] = mapped_column(String(80), default="通用岗位")
    role_name: Mapped[str] = mapped_column(String(80))
    difficulty: Mapped[str] = mapped_column(String(20))
    background: Mapped[str] = mapped_column(Text)
    goal: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    opening_line: Mapped[str] = mapped_column(Text)
    core_idea: Mapped[str | None] = mapped_column(Text, nullable=True)
    question_bank: Mapped[list[str] | None] = mapped_column(JSON, nullable=True, default=list)
    scene_fit: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 岗位能力标签（技术深度 / 沟通表达 / 协作与影响力…），用于把题库挂到能力模型
    competency: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    # 用户自建场景：owner_id 为空表示内置/公共场景
    owner_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    visibility: Mapped[str] = mapped_column(String(16), default='public', index=True)
    source: Mapped[str] = mapped_column(String(16), default='builtin')
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    # 分类 + 启用状态是列表页固定的过滤组合，走复合索引
    __table_args__ = (Index("idx_scenes_category_active", "category", "active"),)


class Favorite(Base):
    __tablename__ = "favorites"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now)


class Script(Base):
    __tablename__ = "scripts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    scene_id: Mapped[str | None] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"), nullable=True, index=True)
    style: Mapped[str] = mapped_column(String(20))
    original: Mapped[str | None] = mapped_column(Text, nullable=True)
    dimension: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 记录改写来源的会话与轮次，便于从稿件回跳到原对话
    source_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    source_round: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content: Mapped[str] = mapped_column(Text)
    highlights: Mapped[list[str]] = mapped_column(JSON, default=list)
    favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, index=True)


# 管理员工单式找回密码：SMTP 未配置时的回退路径
class PasswordResetRequest(TimestampMixin, Base):
    __tablename__ = "password_reset_requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    handled_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME, nullable=True)



class SkillState(TimestampMixin, Base):
    """学员 × 维度的能力值（Elo）。"""

    __tablename__ = "skill_states"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    dimension: Mapped[str] = mapped_column(String(32), index=True)
    # Elo 初始 1000，按维度独立演进
    rating: Mapped[float] = mapped_column(Float, default=1000.0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # 一个学员一个维度只有一行：更新走 upsert，避免并发插入重复行
    __table_args__ = (UniqueConstraint("user_id", "dimension", name="uq_skill_user_dimension"),)


# 错题复习状态：streak 记连续答对次数，due_at 决定何时到期重练
class MistakeState(TimestampMixin, Base):
    __tablename__ = "mistake_states"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    round_no: Mapped[int] = mapped_column(Integer)
    dimension: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    streak: Mapped[int] = mapped_column(Integer, default=0)
    # 到期时间用于生成复习队列，空值表示暂不安排
    due_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME, nullable=True, index=True)
    __table_args__ = (
        UniqueConstraint("user_id", "session_id", "round_no", "dimension"),
    )


class AnalysisTask(TimestampMixin, Base):
    """后台长任务（视频分析等），状态落库以便重启恢复。"""

    __tablename__ = "analysis_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str | None] = mapped_column(String(60), nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


# 训练会话主表：status 走 ACTIVE→FINISHED 状态机，stage 记录当前环节
class TrainingSession(Base):
    __tablename__ = "training_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # RESTRICT：被会话引用的场景不允许删除，避免历史记录失去归属
    scene_id: Mapped[str] = mapped_column(ForeignKey("scenes.id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    stage: Mapped[str] = mapped_column(String(20), default="OPENING")
    current_round: Mapped[int] = mapped_column(Integer, default=0)
    max_rounds: Mapped[int] = mapped_column(Integer, default=12)
    started_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME, nullable=True, index=True)
    covered_count: Mapped[int] = mapped_column(Integer, default=0)
    channel: Mapped[str] = mapped_column(String(10), default="TEXT", index=True)
    mode: Mapped[str] = mapped_column(String(12), default="STANDARD")
    # 追问强度：STANDARD / THREE_LAYER / PRESSURE
    depth: Mapped[str] = mapped_column(String(16), default="STANDARD", server_default="STANDARD")
    # 面试语言：zh / en
    language: Mapped[str] = mapped_column(String(8), default="zh", server_default="zh")
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    delivery: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    recording_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    jd_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_match: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 开场时固化的题目计划快照：之后换题库也不影响进行中的会话
    question_plan: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    assessment_context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 从计划任务发起的训练：记录来源，便于结束时自动完成任务并校验轮次
    plan_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    task_key: Mapped[str | None] = mapped_column(String(20), nullable=True)


# 简历解析结果按会话存一份，评分时可回溯当时的原始上下文
class ResumeContext(Base):
    __tablename__ = "resume_contexts"
    session_id: Mapped[str] = mapped_column(
        ForeignKey("training_sessions.id", ondelete="CASCADE"), primary_key=True
    )
    filename: Mapped[str] = mapped_column(String(180), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # 开场白降级标记：模型不可用时用模板开场，报告里要说明
    opening_degraded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, nullable=False)


# 对话消息：round_no + speaker 组成一轮问答，是评分与转写的共同数据源
class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    session_id: Mapped[str] = mapped_column(ForeignKey("training_sessions.id", ondelete="CASCADE"), index=True)
    round_no: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    # kind 区分对白与系统提示等类型，前端按它过滤要展示的内容
    kind: Mapped[str] = mapped_column(String(12), default="DIALOGUE", server_default="DIALOGUE", nullable=False)
    flagged: Mapped[bool] = mapped_column(Boolean, default=False)
    flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now)
    # 按会话 + 轮次取消息是最热查询，索引顺序与排序一致
    __table_args__ = (Index("idx_messages_session_round", "session_id", "round_no", "created_at"),)


# 一次训练的评分快照：五维分 + 总分 + 建议，落库后作为报告的唯一来源
class Evaluation(Base):
    __tablename__ = "evaluations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    # 一个会话只能有一份评分；重新评走修订历史，不新增行
    session_id: Mapped[str] = mapped_column(ForeignKey("training_sessions.id", ondelete="CASCADE"), unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    logic_score: Mapped[int] = mapped_column(Integer)
    appropriateness_score: Mapped[int] = mapped_column(Integer)
    correctness_score: Mapped[int] = mapped_column(Integer)
    relevance_score: Mapped[int] = mapped_column(Integer)
    concision_score: Mapped[int] = mapped_column(Integer)
    overall_score: Mapped[float] = mapped_column(Float)
    summary: Mapped[str] = mapped_column(Text)
    suggestions: Mapped[list[dict]] = mapped_column(JSON, default=list)
    style_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    speech_stats: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reference_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    upgrades: Mapped[list | None] = mapped_column(JSON, nullable=True)
    stability: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 低置信度评分进人工复核队列
    review_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    assessment: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    revision_history: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    risk_flags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # 模型降级时置位：报告上要提示结果可靠性，前端据此展示降级说明
    degraded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, index=True)


# 评分证据：每个维度引用具体轮次原话，支撑「为什么扣分」的可解释性
class EvaluationEvidence(Base):
    __tablename__ = "evaluation_evidence"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    evaluation_id: Mapped[str] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), index=True)
    dimension: Mapped[str] = mapped_column(String(20), nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    question_message_id: Mapped[str] = mapped_column(String(36), nullable=False)
    answer_message_id: Mapped[str] = mapped_column(String(36), nullable=False)
    quote: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    next_action: Mapped[str] = mapped_column(Text, nullable=False)
    resume_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 每个维度只保留一条证据，避免前端展示时出现歧义
    __table_args__ = (UniqueConstraint("evaluation_id", "dimension"),)


# 能力专项作答记录：用于能力模型的成长追踪
class AbilityAttempt(Base):
    __tablename__ = "ability_attempts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    evaluation_id: Mapped[str] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), index=True)
    dimension: Mapped[str] = mapped_column(String(20), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    answer_quote: Mapped[str] = mapped_column(Text, nullable=False)
    strength: Mapped[str] = mapped_column(Text, nullable=False)
    gap: Mapped[str] = mapped_column(Text, nullable=False)
    next_action: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, index=True)


class Course(Base):
    __tablename__ = "courses"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(120))
    dimension: Mapped[str] = mapped_column(String(30), index=True)
    minutes: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now)


# 课程进度：复合主键保证「学员 × 课程」只有一行
class CourseProgress(Base):
    __tablename__ = "course_progress"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    course_id: Mapped[str] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, onupdate=now)


# 训练计划：tasks 存任务清单快照，tasks_version 用于兼容旧结构
class TrainingPlan(Base):
    __tablename__ = "training_plans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    focus_dimension: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(120))
    tasks: Mapped[list[dict]] = mapped_column(JSON, default=list)
    tasks_version: Mapped[int] = mapped_column(Integer, default=2, server_default="2", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    # 每位学员的计划序号（#1、#2…），未完成的计划会累积保留
    sequence: Mapped[int] = mapped_column(Integer, default=1, index=True)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now)


class LessonVideoJob(Base):
    """微课视频后台生成任务：admin 进程内的 worker 单并发消费，前端轮询进度。"""

    __tablename__ = "lesson_video_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    plan_id: Mapped[str] = mapped_column(ForeignKey("training_plans.id", ondelete="CASCADE"))
    task_key: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str] = mapped_column(String(20), default="排队")
    # PENDING/RUNNING 时存请求引擎（auto/python/remotion），DONE 后换成实际引擎
    engine: Mapped[str | None] = mapped_column(String(20), nullable=True)
    video_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    chapters: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, onupdate=now, nullable=False)
    # 按计划 + 任务键查重与轮询进度是主要访问路径
    __table_args__ = (Index("idx_lesson_video_jobs_plan_task", "plan_id", "task_key"),)


class AuditLog(Base):
    """管理台操作留痕：谁、在什么时候、对什么资源做了什么。"""

    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    actor_email: Mapped[str | None] = mapped_column(String(120), nullable=True)
    method: Mapped[str] = mapped_column(String(10))
    route: Mapped[str] = mapped_column(String(160), index=True)
    status: Mapped[int] = mapped_column(Integer)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, index=True)


class ModelUsageDaily(Base):
    """每人每天的模型调用计数，用于成本治理与用量看板。"""

    __tablename__ = "model_usage_daily"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # 按 UTC 日期分区：跨天自然切换新行，历史用量保留
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now, onupdate=now)


class PasswordResetToken(Base):
    """邮箱重置密码令牌：只存哈希，单次使用，30 分钟过期。"""

    __tablename__ = "password_reset_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTC_DATETIME, nullable=False)
    # 使用后写时间戳：单次有效，重放同一令牌会被拒
    used_at: Mapped[datetime | None] = mapped_column(UTC_DATETIME, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTC_DATETIME, default=now)
