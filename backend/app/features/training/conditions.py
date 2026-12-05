"""One edit policy shared by the API and the interview settings UI."""
from app.core.errors import AppError
from app.db.models import TrainingPlan


# 返回岗位与题目被锁定的原因，None 表示当前仍可修改。
async def conditions_locked_reason(session, training) -> str | None:
    # 训练已结束则计划已固定，只能开新训练调整。
    if training.status != "ACTIVE":
        return "本场面试已结束，岗位和题目已固定；如需调整，请开始新的训练。"
    # 新题迁移要求独立完成本组题目，不允许中途换岗位和题目。
    if (training.assessment_context or {}).get("purpose") == "TRANSFER":
        return "新题迁移需要独立完成本组题目，不能更换岗位和题目。"
    # 计划任务中的复测需要沿用原训练的岗位与题目，保证前后可比。
    if training.plan_id and training.task_key:
        plan = await session.get(TrainingPlan, training.plan_id)
        task = next((item for item in (plan.tasks if plan else []) or [] if item.get("key") == training.task_key), None)
        if task and task.get("actionType") == "RETEST":
            return "同条件复测沿用原训练的岗位和题目，不能在本场更换。"
    # 一旦开始作答就锁定条件，避免中途换题导致已有证据与题目错位。
    if training.current_round > 0:
        return "已开始作答，岗位和题目已固定；如需调整，请开始新的训练。"
    # 所有锁定条件都没命中，说明当前仍可编辑。
    return None


# 写操作前的守卫：把锁定原因转成 409，供接口层直接抛出。
async def require_editable_conditions(session, training):
    # 先算原因再抛错，保证错误码与前端判断文案同源。
    reason = await conditions_locked_reason(session, training)
    if reason:
        raise AppError(409, "TRAINING_CONDITIONS_LOCKED", reason)
