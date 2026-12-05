"""把微课视频与计划中的固定课程关联，并兼容已有视频文件。"""

import asyncio
import copy
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.errors import AppError, not_found
from app.db.models import LessonVideoJob, TrainingPlan
from app.features.lessons import video as renderer
from app.features.plans.service import personalized_lesson

logger = logging.getLogger(__name__)

# 任务阶段文案，前端直接展示，改动需要同步前端
QUEUED_STAGE = "排队"
DRAFT_STAGE = "备稿"
NARRATION_STAGE = "旁白合成"
RENDER_STAGE = "渲染"
DONE_STAGE = "完成"
FAILED_STAGE = "失败"
# 契约里没有 force 列：入队时把「本次强制重渲染」写进 stage，worker 认领时读出来再改回排队态
FORCE_STAGE = "重新生成"
# 前端轮询渲染进度的间隔（秒）
JOB_POLL_SECONDS = 3
# 卡死判定阈值：超过 10 分钟没有进展就放回队列
JOB_STALE_SECONDS = 600
# 看门狗阈值比渲染硬超时多一点余量，避免和正在跑的任务抢判
STALE_GRACE_SECONDS = 60

# 进度回调签名：(阶段文案, 百分比)
Progress = Callable[[str, int], Awaitable[None]]


# 统一用带时区 UTC 时间，避免与库里的无时区时间比较出错
def _now() -> datetime:
    return datetime.now(timezone.utc)


# 取计划中的课程任务，顺带校验计划归属
async def _course_task(session: AsyncSession, user_id: str, plan_id: str, task_key: str) -> tuple[TrainingPlan, dict]:
    plan = await session.get(TrainingPlan, plan_id)
    # 非本人计划按不存在处理，避免越权读取
    if plan is None or plan.user_id != user_id:
        raise not_found("训练计划")
    task = next((item for item in plan.tasks or [] if item.get("key") == task_key and item.get("actionType") == "COURSE"), None)
    # 只有课程类任务才有微课视频
    if task is None:
        raise not_found("微课任务")
    return plan, task


# 判断成片是否真的可用：文件存在且非空，防止半写的空文件被当成成片
def _available(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    # 路径不可读一律当作没有成片
    except OSError:
        return False


# 组装视频描述：有章节 sidecar 就一起带上，供前端做分段导航
def _describe(key: str, engine: str) -> dict:
    chapters = []
    sidecar = settings.lesson_video_dir_path / f"{key}.json"
    # sidecar 缺失或格式不对都不算错误，章节留空即可
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and isinstance(payload.get("chapters"), list):
            chapters = payload["chapters"]
    except (OSError, ValueError):
        pass
    return {"url": f"/media/lessons/{key}.mp4", "key": key, "engine": engine, "chapters": chapters}


# 找可复用的成片：先按请求的引擎找，auto 时退回所有已知命名
def _cached_video(task: dict, lesson: dict, engine: str) -> dict | None:
    # 课程内容指纹决定文件名：内容变了自然不会再复用旧片子
    prefix = renderer.lesson_key(lesson)
    known = {
        f"{prefix}-remotion": "remotion",
        f"{prefix}-remotion-python": "python-fallback",
        f"{prefix}-python": "python",
        prefix: "legacy",
    }
    # auto 时按配置解析引擎，配置值非法则兜底 python
    resolved = engine
    if resolved == "auto":
        resolved = settings.lesson_video_engine if settings.lesson_video_engine in {"python", "remotion"} else "python"
    # remotion 也接受 python 回退产物，避免重复渲染一份
    candidates = [f"{prefix}-{resolved}"]
    if resolved == "remotion":
        candidates.append(f"{prefix}-remotion-python")
    # auto 模式下优先用计划里记录过的片子，其次是历史命名
    if engine == "auto":
        saved = task.get("lessonVideo")
        if isinstance(saved, dict) and saved.get("lessonKey") == prefix and saved.get("key") in known:
            candidates.insert(0, saved["key"])
        candidates.extend(known)
    # 去重后逐个探测文件，命中第一个可用的就返回
    for key in dict.fromkeys(candidates):
        if key in known and _available(settings.lesson_video_dir_path / f"{key}.mp4"):
            return _describe(key, known[key])
    return None


# 取该计划与任务组合下最新的一条渲染任务
async def _find_job(session: AsyncSession, plan_id: str, task_key: str) -> LessonVideoJob | None:
    return await session.scalar(
        select(LessonVideoJob)
        .where(LessonVideoJob.plan_id == plan_id, LessonVideoJob.task_key == task_key)
        .order_by(LessonVideoJob.updated_at.desc())
        .limit(1)
    )


# 只有渲染成功的任务才有可访问的成片地址
def _job_url(job: LessonVideoJob) -> str | None:
    return f"/media/lessons/{job.video_key}.mp4" if job.video_key else None


# 把任务行转成前端轮询用的状态结构
def _job_state(job: LessonVideoJob) -> dict:
    return {
        "jobId": job.id,
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "url": _job_url(job) if job.status == "DONE" else None,
        "chapters": job.chapters or [],
        "error": job.error,
    }


async def enqueue_lesson_video_job(
    session: AsyncSession, plan_id: str, task_key: str = "course", engine: str = "auto", force: bool = False
) -> LessonVideoJob:
    """建一条待渲染任务；已有 DONE 或同键 PENDING/RUNNING 时不重复排队（幂等）。"""
    # 先查已有任务：非强制且已排队/已完成时直接复用，保证重复点击幂等
    job = await _find_job(session, plan_id, task_key)
    if job is not None and not force and job.status in {"DONE", "PENDING", "RUNNING"}:
        return job
    # 首次渲染才建行，之后都在同一行上更新，前端轮询地址不变
    if job is None:
        job = LessonVideoJob(plan_id=plan_id, task_key=task_key, status="PENDING", progress=0)
        session.add(job)
    job.status = "PENDING"
    job.progress = 0
    # 强制重渲染的信号藏在 stage 里，worker 认领时读走再改回排队态
    job.stage = FORCE_STAGE if force else QUEUED_STAGE
    job.engine = engine
    # 强制重渲染先清掉旧成片信息，避免前端拿到过期地址
    if force:
        job.video_key = None
        job.chapters = None
    job.error = None
    job.updated_at = _now()
    await session.commit()
    return job


async def start_lesson_video(
    session: AsyncSession, user_id: str, plan_id: str, task_key: str = "course", engine: str = "auto", force: bool = False
) -> dict:
    """秒回：已有成片直接给结果，否则入队并返回当前任务进度。"""
    # 先校验计划与任务归属，再做缓存探测
    _plan, task = await _course_task(session, user_id, plan_id, task_key)
    lesson = task.get("lesson")
    if not force and isinstance(lesson, dict) and lesson.get("steps"):
        found = _cached_video(task, lesson, engine)
        if found is not None:
            return {
                "jobId": None,
                "status": "DONE",
                "progress": 100,
                "stage": DONE_STAGE,
                "url": found["url"],
                "chapters": found["chapters"],
                "key": found["key"],
                "engine": found["engine"],
                "error": None,
            }
    # 没有可复用成片才入队，并立刻返回当前任务状态，接口保持秒回
    job = await enqueue_lesson_video_job(session, plan_id, task_key, engine, force)
    return _job_state(job)


async def get_job_state(session: AsyncSession, user_id: str, plan_id: str, task_key: str = "course", engine: str = "auto") -> dict:
    """轮询接口：任务进度优先；没有任务时回落为无副作用的缓存探测。"""
    _plan, task = await _course_task(session, user_id, plan_id, task_key)
    # 有任务时按任务进度返回，进度与成片信息都来自任务行
    job = await _find_job(session, plan_id, task_key)
    if job is None:
    # 没有任务时只做只读缓存探测：不建行、不触发渲染
        lesson = task.get("lesson")
        found = _cached_video(task, lesson, engine) if isinstance(lesson, dict) and lesson.get("steps") else None
        return {
            "jobId": None,
            "status": "DONE" if found else "NONE",
            "progress": 100 if found else 0,
            "stage": DONE_STAGE if found else "",
            "url": found["url"] if found else None,
            "chapters": found["chapters"] if found else [],
            "error": None,
        }
    return _job_state(job)


async def reset_stale_jobs(session: AsyncSession, *, timeout_seconds: int = JOB_STALE_SECONDS) -> int:
    """把卡死的 RUNNING 放回队列，避免进程被杀后任务永远占位。"""
    # 早于该时间仍未更新的 RUNNING 视为持有进程已死
    cutoff = _now() - timedelta(seconds=timeout_seconds)
    rows = (
        await session.scalars(
            select(LessonVideoJob).where(
                LessonVideoJob.status == "RUNNING", LessonVideoJob.updated_at < cutoff
            )
        )
    ).all()
    # 放回排队态并清零进度，让队列重新认领
    for job in rows:
        job.status = "PENDING"
        job.progress = 0
        job.stage = QUEUED_STAGE
        job.error = None
        job.updated_at = _now()
    # 只有真的改动了行才提交，避免空事务
    if rows:
        await session.commit()
        logger.warning("lesson_video.jobs_requeued count=%s", len(rows))
    return len(rows)


async def fail_overdue_jobs(session: AsyncSession, *, seconds: float | None = None) -> int:
    """运行期看门狗：超过阈值还停在 RUNNING 的任务直接判失败，别让它堵死单并发队列。"""
    # 阈值 = 渲染硬超时 + 余量，避免误判正在正常渲染的任务
    limit = float(settings.lesson_video_timeout_seconds if seconds is None else seconds) + STALE_GRACE_SECONDS
    cutoff = _now() - timedelta(seconds=limit)
    rows = (
        await session.scalars(
            select(LessonVideoJob).where(
                LessonVideoJob.status == "RUNNING", LessonVideoJob.updated_at < cutoff
            )
        )
    ).all()
    # 超时任务直接判失败并写明原因，释放单并发队列
    for job in rows:
        job.status = "FAILED"
        job.stage = FAILED_STAGE
        job.error = f"任务超过 {int(limit)} 秒无进展，已判定失败，请重试"
        job.updated_at = _now()
    if rows:
        await session.commit()
        logger.warning("lesson_video.jobs_overdue count=%s", len(rows))
    return len(rows)


# 认领最老的一条排队任务，返回任务行与是否强制重渲染
async def _claim_next_job(session: AsyncSession) -> tuple[LessonVideoJob, bool] | None:
    job = await session.scalar(
        select(LessonVideoJob)
        .where(LessonVideoJob.status == "PENDING")
        .order_by(LessonVideoJob.updated_at.asc())
        .limit(1)
    )
    if job is None:
        return None
    # 入队时写进 stage 的强制标记在这里读出，随后把 stage 改回排队态
    force = job.stage == FORCE_STAGE
    job.status = "RUNNING"
    job.progress = 0
    job.stage = QUEUED_STAGE
    # 先提交认领状态再执行，避免并发 worker 抢到同一行
    job.updated_at = _now()
    await session.commit()
    return job, force


# 每次进度上报都立刻落库，前端轮询才能看到阶段变化
def _progress_reporter(session: AsyncSession, job: LessonVideoJob) -> Progress:
    async def report(stage: str, progress: int) -> None:
        job.stage = stage
        job.progress = progress
        job.updated_at = _now()
        await session.commit()

    return report


async def process_next_job(session: AsyncSession | None = None) -> dict | None:
    """worker 单次 tick：认领最老的一条 PENDING 并执行；没有任务时返回 None。"""
    # 没传会话时自己开一个，方便 worker 直接调用
    if session is None:
        from app.db.base import session_factory

        async with session_factory() as opened:
            return await process_next_job(opened)
    # 认领任务；队列为空时返回 None，让 worker 空转即可
    claimed = await _claim_next_job(session)
    if claimed is None:
        return None
    job, force = claimed
    # 计划可能已被删除，这种任务没有渲染意义，直接判失败
    plan = await session.get(TrainingPlan, job.plan_id)
    if plan is None:
        job.status = "FAILED"
        job.stage = FAILED_STAGE
        job.error = "训练计划已删除"
        job.updated_at = _now()
        await session.commit()
        return _job_state(job)
    # 渲染失败只落库不回抛：一次失败不能打断 worker 循环
    try:
        result = await create_lesson_video(
            session,
            plan.user_id,
            job.plan_id,
            job.task_key,
            job.engine or "auto",
            force=force,
            progress=_progress_reporter(session, job),
        )
    except Exception as exc:  # noqa: BLE001 - 任务失败只落库，不打断 worker 循环
        job.status = "FAILED"
        job.stage = FAILED_STAGE
        # AppError 是 dataclass，str() 出来是元组样式，取 detail 才是给用户看的一句话
        job.error = (exc.detail if isinstance(exc, AppError) else str(exc) or type(exc).__name__)[:480]
        job.updated_at = _now()
        await session.commit()
        logger.warning("lesson_video.job_failed job=%s error_type=%s", job.id, type(exc).__name__)
        return _job_state(job)
    # 成功后写回引擎、文件名与章节，前端可立即播放
    job.status = "DONE"
    job.progress = 100
    job.stage = DONE_STAGE
    job.engine = result.get("engine") or job.engine
    job.video_key = result.get("key")
    job.chapters = result.get("chapters") or []
    job.error = None
    job.updated_at = _now()
    await session.commit()
    logger.info("lesson_video.job_done job=%s engine=%s", job.id, job.engine)
    return _job_state(job)


async def get_lesson_video(session: AsyncSession, user_id: str, plan_id: str, task_key: str, engine: str = "auto") -> dict:
    """查询只读已有课程，不调用模型、渲染或改写学习记录。"""
    _plan, task = await _course_task(session, user_id, plan_id, task_key)
    # 有课程内容才探测成片，避免无意义的文件 IO
    lesson = task.get("lesson")
    if isinstance(lesson, dict) and lesson.get("steps"):
        found = _cached_video(task, lesson, engine)
        if found:
            return found
    return {"url": None, "chapters": []}


async def create_lesson_video(
    session: AsyncSession,
    user_id: str,
    plan_id: str,
    task_key: str,
    engine: str = "auto",
    force: bool = False,
    *,
    progress: Progress | None = None,
) -> dict:
    # 进度回调允许为空（同步调用场景），空则静默跳过
    async def report(stage: str, value: int) -> None:
        if progress is not None:
            await progress(stage, value)

    # 先备稿：生成或读取已有微课内容，这是渲染的前置条件
    await report(DRAFT_STAGE, 15)
    result = await personalized_lesson(session, user_id, plan_id, task_key, force=force)
    lesson = result.get("lesson") or {}
    # 没有课程分镜就没有可渲染的内容，直接报错给前端
    if not lesson.get("steps"):
        raise AppError(422, "LESSON_EMPTY", "这门微课还没有可渲染的内容")
    plan, task = await _course_task(session, user_id, plan_id, task_key)
    # 已有成片就跳过渲染，只把视频信息关联回计划
    found = _cached_video(task, lesson, engine)
    if found is None:
        # auto 按配置解析成具体引擎，非法值兜底 python
        resolved = engine
        if resolved == "auto":
            resolved = settings.lesson_video_engine if settings.lesson_video_engine in {"python", "remotion"} else "python"
        # 文件名带上内容指纹与引擎，便于按内容复用与排查问题
        key = f"{renderer.lesson_key(lesson)}-{resolved}"
        target = settings.lesson_video_dir_path / f"{key}.mp4"
        # 渲染是阻塞工作，丢到线程里跑，避免拖住事件循环
        await report(NARRATION_STAGE, 45)
        rendering = asyncio.create_task(
            asyncio.to_thread(
                renderer.render_video_with_fallback, resolved, lesson, target, key, plan.focus_dimension
            )
        )
        # 渲染在子线程里跑，先落 75 让前端看到「渲染中」，再等结果
        await report(RENDER_STAGE, 75)
        timeout = float(settings.lesson_video_timeout_seconds)
        # 硬超时兜底：超时立刻抛 504，让 worker 立刻脱身
        try:
            actual_engine, target, key = await asyncio.wait_for(rendering, timeout=timeout)
        except asyncio.TimeoutError as exc:
            # to_thread 里的线程无法真正取消（渲染子进程可能还在），这里只保证 worker 立刻脱身，
            # 残留任务由运行期看门狗与启动重置兜底。
            raise AppError(504, "LESSON_VIDEO_TIMEOUT", f"渲染超时（超过 {int(timeout)} 秒），请重试") from exc
        # 渲染进程可能只留下空文件，这里再验一次产物
        if not _available(target):
            raise AppError(503, "LESSON_VIDEO_EMPTY", "课程视频未生成成功，请稍后重试")
        found = _describe(key, actual_engine)

    # 渲染期间可能更新了学习进度；重新读取后只追加视频信息。
    await session.refresh(plan, attribute_names=["tasks"])
    # 在副本上改 JSON 列，避免原地修改不触发 UPDATE
    tasks = copy.deepcopy(plan.tasks or [])
    current = next((item for item in tasks if item.get("key") == task_key and item.get("actionType") == "COURSE"), None)
    prefix = renderer.lesson_key(lesson)
    # 渲染期间课程被重新生成时丢弃结果，防止旧视频挂到新课程上
    if current is None or renderer.lesson_key(current.get("lesson") or {}) != prefix:
        raise AppError(409, "LESSON_CHANGED", "课程内容已更新，请重新打开课程")
    record = {"lessonKey": prefix, "key": found["key"], "engine": found["engine"]}
    # 视频信息没变就不写库，减少无意义的提交
    if current.get("lessonVideo") != record:
        current["lessonVideo"] = record
        plan.tasks = tasks
        flag_modified(plan, "tasks")
        await session.commit()
    return found
