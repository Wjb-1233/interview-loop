from pydantic import Field

from app.core.schemas import ApiModel


# 课程详情/列表的统一返回结构
class CourseView(ApiModel):
    id: str
    title: str
    dimension: str
    minutes: int
    description: str
    content: str
    progress: int = 0
    completed: bool = False


# 上报学习进度，范围约束在 0-100，越界直接 422
class ProgressRequest(ApiModel):
    progress: int = Field(ge=0, le=100)

