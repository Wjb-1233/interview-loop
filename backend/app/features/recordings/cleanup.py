"""录制文件的保留策略：过期清理与孤儿文件回收。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import AnalysisTask, TrainingSession
from app.features.recordings import storage

logger = logging.getLogger(__name__)


async def purge_expired(session: AsyncSession, *, days: int | None = None) -> dict:
    """删除超过保留期的录制，并回收没有被任何会话引用的文件。"""
    # 未显式指定天数时沿用配置里的保留策略
    keep_days = days if days is not None else settings.recording_retention_days
    # 以当前时间为基准算出过期截止点
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=keep_days)

    # 取出开始早于截止点、且仍记着录制路径的会话
    rows = (
        await session.scalars(
            select(TrainingSession).where(
                TrainingSession.recording_path.is_not(None),
                TrainingSession.started_at < cutoff,
            )
        )
    ).all()

    # 累计已删除条数与释放的字节数
    removed = 0
    freed = 0
    for row in rows:
        # 定位磁盘文件；已被手工删掉的跳过但照常清空引用
        path = settings.recording_dir_path / row.recording_path
        if path.exists():
            freed += path.stat().st_size
            path.unlink(missing_ok=True)
        # 先清空引用再统一提交，避免会话继续指向已删文件
        row.recording_path = None
        removed += 1
    # 有实际删除才提交事务，减少无意义的写
    if removed:
        await session.commit()

    # 空库保护：一个训练会话都没有时，无法判断哪些文件是孤儿，直接跳过
    if (await session.scalar(select(func.count()).select_from(TrainingSession))) == 0:
        return {
            "removed": removed,
            "orphans": 0,
            "freedBytes": freed,
            "retentionDays": keep_days,
            "skipped": "no_sessions",
        }

    # 孤儿文件：目录里有、但没有任何会话引用
    # 收集仍被会话引用的文件名，其余视为孤儿
    referenced = set(
        (await session.scalars(select(TrainingSession.recording_path).where(TrainingSession.recording_path.is_not(None)))).all()
    )
    # Retired analysis results can still own a recording without a training row.
    for payload in (await session.scalars(select(AnalysisTask.payload).where(AnalysisTask.created_at >= cutoff))).all():
        if isinstance(payload, dict) and payload.get("recording"):
            referenced.add(payload["recording"])
    orphans = 0
    directory = settings.recording_dir_path
    # 目录不存在时没有可回收的文件
    if directory.exists():
        for path in directory.iterdir():
            # 只回收文件，且必须无人引用
            if path.is_file() and path.name not in referenced:
                freed += path.stat().st_size
                path.unlink(missing_ok=True)
                orphans += 1

    result = {
        "removed": removed,
        "orphans": orphans,
        "freedBytes": freed,
        "retentionDays": keep_days,
    }
    # 确有删除时才记录日志，方便后续核对回收量
    if removed or orphans:
        logger.info(
            "recordings.cleaned removed=%s orphans=%s freed_mb=%.1f",
            removed,
            orphans,
            freed / 1024 / 1024,
        )
    return result


async def usage() -> dict:
    """当前录制占用情况（后台面板用）。"""
    directory = settings.recording_dir_path
    # 目录不存在时按空目录处理
    files = [path for path in directory.iterdir() if path.is_file()] if directory.exists() else []
    # 汇总文件大小，同时给出字节与 MB 两种口径
    total = sum(path.stat().st_size for path in files)
    return {
        "count": len(files),
        "totalBytes": total,
        "totalMb": round(total / 1024 / 1024, 1),
        "retentionDays": settings.recording_retention_days,
    }
