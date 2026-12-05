"""Read-only access to results produced by the retired video analysis worker."""
from app.db.base import session_factory
from app.db.models import AnalysisTask

async def get_task(user_id: str, task_id: str) -> AnalysisTask | None:
    # 每次查询用独立会话，只读操作不参与请求侧事务，避免长事务占住连接
    async with session_factory() as session:
        task = await session.get(AnalysisTask, task_id)
        # 归属校验合并进返回值：非本人任务按“不存在”处理，防止越权读到他人任务状态
        return task if task is not None and task.user_id == user_id else None
