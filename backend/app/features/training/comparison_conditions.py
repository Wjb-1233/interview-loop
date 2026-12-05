"""Shared comparison conditions for reports and the growth dashboard."""
from app.db.models import ResumeContext, TrainingSession
from sqlalchemy import func

# 参与「同条件」判定的场次字段，只有全部一致才可横向比较。
CONDITION_FIELDS = ('scene_id', 'channel', 'depth', 'mode', 'language', 'jd_text')


# 生成同条件过滤条件列表，供报告与成长看板复用同一口径。
def condition_filters(training: TrainingSession, resume_text: str | None) -> list:
    # 评分标准版本不同则分数不可直接比较，缺省按 legacy 处理。
    version = (training.assessment_context or {}).get('rubricVersion', 'legacy')
    # 字段逐一相等 + 简历原文一致 + rubric 版本一致，三者同时满足才算同条件。
    return [*(getattr(TrainingSession, key) == getattr(training, key) for key in CONDITION_FIELDS), ResumeContext.content == resume_text,
            func.coalesce(TrainingSession.assessment_context['rubricVersion'].as_string(), 'legacy') == version]
