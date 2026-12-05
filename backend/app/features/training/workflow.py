"""Application use case for ending a training attempt.

The finished attempt is committed before model I/O. Report retries retain its ID;
plan creation and first-result skill updates remain conditional in evaluation.
"""
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.errors import AppError
from app.features.training.service import finish_session
from app.features.evaluations.service import evaluate_session
from app.features.evaluations.schemas import EvaluationView


async def end_training_attempt(
    db: AsyncSession, user_id: str, session_id: str, create_plan: bool = True
) -> EvaluationView:
    # 先提交本次尝试的结束状态（事务边界在 finish_session 内）；后续模型调用失败也不丢已完成的尝试
    training = await finish_session(db, user_id, session_id)
    # 评分与报告在事务提交之后进行，重试时沿用同一会话 ID，不会重复开新场
    report = await evaluate_session(db, user_id, session_id, create_plan=create_plan)
    # 仅当存在计划任务、且目的不是 TRANSFER 时才回写计划完成状态
    if training.plan_id and training.task_key and (training.assessment_context or {}).get("purpose") != "TRANSFER":
        from app.features.plans.service import complete_training_task
        # 计划回写属于附加动作，失败不能让已生成的报告一起失败
        try:
            # 触发计划任务完成联动，把本场报告挂到对应计划任务上
            await complete_training_task(db, user_id, training.plan_id, training.task_key, training.id)
        # 部分完成的面试可能有报告但任务尚未达成，这里容忍 AppError 并照常返回报告
        except AppError:
            # A partial interview can have a report without completing its plan task.
            pass
    return report
