"""面试录像与语音的留存：用于报告页回放。"""

from __future__ import annotations

import shutil
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from app.core.config import settings

MAX_BYTES = 200 * 1024 * 1024
ALLOWED = {".webm", ".mp4", ".m4a", ".wav", ".ogg", ".opus", ".mp3"}


def save_upload(upload: UploadFile) -> str:
    """把上传的音频/视频存到录制目录，返回相对文件名。"""
    # 白名单外的后缀一律按 webm 存，避免写出可执行的危险扩展名
    suffix = Path(upload.filename or "recording.webm").suffix.lower()
    if suffix not in ALLOWED:
        suffix = ".webm"
    # 用随机名落盘，避免原始文件名带来的路径穿越与相互覆盖
    name = f"{uuid4().hex}{suffix}"
    directory = settings.recording_dir_path
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    size = 0
    with target.open("wb") as handle:
        # 分块读取，避免把大文件整体读进内存
        while chunk := upload.file.read(1024 * 1024):
            size += len(chunk)
            # 超限立即删掉半成品文件，防止磁盘被大上传占满
            if size > MAX_BYTES:
                handle.close()
                target.unlink(missing_ok=True)
                raise ValueError("recording_too_large")
            handle.write(chunk)
    return name


def save_file(src: Path, suffix: str) -> str:
    """把本地文件复制进录制目录，返回相对文件名。"""
    # 与上传路径一致：同样做后缀白名单校验
    if suffix.lower() not in ALLOWED:
        suffix = ".webm"
    name = f"{uuid4().hex}{suffix.lower()}"
    directory = settings.recording_dir_path
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, directory / name)
    return name


# 统一从配置推导目录，便于测试替换根路径
def path_of(name: str) -> Path:
    return settings.recording_dir_path / name


# 必须非空且确实是文件，防止目录名冒充有效录制
def exists(name: str | None) -> bool:
    return bool(name) and (settings.recording_dir_path / name).is_file()


def signed_url(name: str | None, ttl: int | None = None) -> str | None:
    """带过期签名的回放地址；文件不存在时返回 None。"""
    from app.features.recordings.signing import DEFAULT_TTL_SECONDS, sign

    # 文件不存在就不签发 token，避免给出必然 404 的链接
    if not exists(name):
        return None
    # token 与过期时间成对下发，由签名模块校验一致性
    token, expires = sign(name, ttl or DEFAULT_TTL_SECONDS)
    return f"/media/recordings/{name}?token={token}&expires={expires}"


# 对外统一走带签名的地址，不暴露可猜测的裸路径
def url_of(name: str | None) -> str | None:
    return signed_url(name)


# 幂等删除：文件已不存在也算成功，调用方无需先做存在性判断
def remove(name: str | None) -> None:
    if name:
        (settings.recording_dir_path / name).unlink(missing_ok=True)


def copy_into(src: Path, name: str) -> None:
    """把已有文件放入录制目录（用于先分析后留存的场景）。"""
    # 目录按需创建，兼容首次部署
    directory = settings.recording_dir_path
    directory.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, directory / name)
