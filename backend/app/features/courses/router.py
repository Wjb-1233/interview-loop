from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import not_found
from app.core.responses import ok
from app.core.security import CurrentUser
from app.db.base import get_session
from app.db.models import Course, CourseProgress
from app.features.courses.schemas import CourseView, ProgressRequest

router = APIRouter(prefix="/courses", tags=["课程学习"])
DbSession = Annotated[AsyncSession, Depends(get_session)]


@router.get("")
async def list_courses(user: CurrentUser, session: DbSession) -> dict:
    # 左连接只匹配当前用户的进度行：没有进度时 progress 为 None，避免对每门课再查一次
    rows = (
        await session.execute(
            select(Course, CourseProgress)
            .outerjoin(
                CourseProgress,
                and_(CourseProgress.course_id == Course.id, CourseProgress.user_id == user.id),
            )
            .where(Course.active.is_(True))
            .order_by(Course.dimension)
        )
    ).all()
    data = []
    # 进度缺失时按 0 分、未完成兜底，前端不必再判空
    for course, progress in rows:
        view = CourseView.model_validate(course).model_copy(
            update={
                "progress": progress.progress if progress else 0,
                "completed": progress.completed if progress else False,
            }
        )
        data.append(view.model_dump(by_alias=True))
    return ok(data)


@router.post("/{course_id}/progress")
async def update_progress(
    course_id: str, body: ProgressRequest, user: CurrentUser, session: DbSession
) -> dict:
    # 先确认课程存在，否则会写出一条指向不存在课程的孤儿进度
    if await session.get(Course, course_id) is None:
        raise not_found("课程")
    key = {"user_id": user.id, "course_id": course_id}
    # 以 (用户, 课程) 联合主键做 upsert：已存在就更新，不存在才新建，避免同一用户重复进度行
    progress = await session.get(CourseProgress, key)
    if progress is None:
        progress = CourseProgress(**key)
        session.add(progress)
    progress.progress = body.progress
    # 完成态由进度派生，不采信客户端单独传的 completed，防止两者对不上
    progress.completed = body.progress == 100
    # 显式提交事务边界，返回前数据已落库
    await session.commit()
    return ok({"courseId": course_id, "progress": progress.progress, "completed": progress.completed})

