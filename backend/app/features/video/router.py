"""Compatibility tombstone for the retired recording-upload workflow."""
from fastapi import APIRouter
from app.core.errors import AppError
from app.core.security import CurrentUser

# 保留该前缀的挂载点，让旧客户端拿到明确的 410 而不是 404
router = APIRouter(prefix="/video-interviews", tags=["已停用接口"])

# 录像上传分析已下线，统一返回已停用错误码
@router.post("")
async def retired_video_upload(user: CurrentUser):
    raise AppError(410, "VIDEO_UPLOAD_RETIRED", "录像上传分析已停用，请使用实时视频面试；已有录像与报告仍可查看")
