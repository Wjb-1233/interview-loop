"""V-03：把整段录像按题目时间窗切成独立的答题片段。

用 imageio-ffmpeg 自带的 ffmpeg 二进制，避免依赖系统 PATH。
切分失败只记日志，不影响主流程（报告仍可用整段录像回放）。
"""

from __future__ import annotations

import logging
import subprocess
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

MIN_SEGMENT_SECONDS = 1.0


# 延迟取二进制路径：依赖缺失时在调用点暴露，而不是导入期就失败
def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def split_segments(
    source: Path,
    marks: list[dict],
    dest_dir: Path,
    url_for,
) -> list[dict]:
    """按 marks 的 start/end 切段，返回 [{roundNo,startMs,endMs,file,url}]。"""
    # 源文件缺失或没有分段时间标记时无事可做
    if not source.is_file() or not marks:
        return []
    # ffmpeg 不可用就整体放弃，报告仍可用整段录像回放
    try:
        binary = _ffmpeg()
    except Exception as exc:  # noqa: BLE001
        logger.warning("segments.ffmpeg_missing error_type=%s", type(exc).__name__)
        return []

    # 目录可能与并发写入共享，exist_ok 保证幂等
    dest_dir.mkdir(parents=True, exist_ok=True)
    segments: list[dict] = []
    # 段号按 marks 顺序生成，与题目轮次对齐
    for index, mark in enumerate(marks):
        start = float(mark.get("start") or 0)
        end = float(mark.get("end") or 0)
        # 过短的片段（噪声或空答）不切，避免产出无意义文件
        if end - start < MIN_SEGMENT_SECONDS:
            continue
        # 随机文件名避免重名覆盖，也不暴露原始文件名
        name = f"seg-{uuid.uuid4().hex[:12]}.mp4"
        target = dest_dir / name
        # 只做一次转码：快速预设 + 较大 CRF，换取切片速度与体积
        command = [
            binary,
            "-y",
            "-loglevel",
            "error",
            "-ss",
            f"{start:.2f}",
            "-to",
            f"{end:.2f}",
            "-i",
            str(source),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(target),
        ]
        # 单段限时 180 秒；异常只跳过本段，不影响其余段
        try:
            completed = subprocess.run(command, capture_output=True, timeout=180)
        except Exception as exc:  # noqa: BLE001
            logger.warning("segments.split_failed error_type=%s", type(exc).__name__)
            continue
        # 非零退出或产出异常小的文件都视为失败，删除残留后继续下一段
        if completed.returncode != 0 or not target.is_file() or target.stat().st_size < 1024:
            logger.warning("segments.split_nonzero code=%s", completed.returncode)
            target.unlink(missing_ok=True)
            continue
        # 只记录成功的段，供前端按轮次回放
        segments.append(
            {
                "roundNo": index + 1,
                "question": str(mark.get("text") or ""),
                "startMs": int(start * 1000),
                "endMs": int(end * 1000),
                "file": name,
                "url": url_for(name),
            }
        )
    return segments
