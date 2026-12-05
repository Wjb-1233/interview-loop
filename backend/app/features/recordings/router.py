"""录制回放：校验签名后返回文件（支持 Range，便于拖动进度条）。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.errors import AppError
from app.features.recordings.signing import verify

router = APIRouter(prefix="/media/recordings", tags=["回放"])

# 只接受白名单内的媒体类型，未知后缀按二进制流回
MIME = {
    ".webm": "video/webm",
    ".mp4": "video/mp4",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
}


@router.get("/{name}")
# 回放链路：先验文件名合法，再验签名，最后确认文件仍然存在
async def play_recording(name: str, token: str = "", expires: int = 0) -> FileResponse:
    # 拒绝路径穿越与隐藏文件，防止读到录制目录之外的内容
    if "/" in name or "\\" in name or name.startswith("."):
        raise AppError(400, "RECORDING_INVALID", "文件名不合法")
    # 签名里含过期时间，失效时提示刷新以换取新链接
    if not verify(name, token, expires):
        raise AppError(403, "RECORDING_FORBIDDEN", "回放链接已失效，请刷新页面")

    # 文件可能已被清理任务删除，这种情况返回 404 而不是 500
    path = settings.recording_dir_path / name
    if not path.is_file():
        raise AppError(404, "RECORDING_NOT_FOUND", "这段录像已被清理")

    # FileResponse 自动支持 Range，前端可拖动进度；私有缓存 10 分钟减少重复请求
    return FileResponse(
        path,
        media_type=MIME.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, max-age=600", "Content-Disposition": "inline"},
    )
