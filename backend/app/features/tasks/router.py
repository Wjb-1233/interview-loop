"""任务查询接口：前端轮询进度。"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.errors import not_found
from app.core.responses import ok
from app.core.security import CurrentUser
from app.features.tasks.service import get_task

router = APIRouter(prefix="/tasks", tags=["任务"])


@router.get("/{task_id}")
async def read_task(task_id: str, user: CurrentUser) -> dict:
    # 先按当前用户过滤，查不到与越权走同一分支
    task = await get_task(user.id, task_id)
    # 统一返回 404，不透露该任务是否存在或属于他人
    if task is None:
        raise not_found("任务")

    # result 可能为空（旧任务未写结果），逐字段用 or {} 兜底，避免轮询接口 500
    return ok(
        {
            "id": task.id,
            "kind": task.kind,
            "status": task.status,
            "progress": task.progress,
            "stage": task.stage,
            "error": task.error,
            "sessionId": (task.result or {}).get("sessionId"),
            "vision": (task.result or {}).get("vision"),
            "degraded": bool((task.result or {}).get("degraded")),
            "transcriptReason": (task.result or {}).get("transcriptReason"),
            "queue": {},
        }
    )
