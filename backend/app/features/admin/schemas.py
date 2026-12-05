from pydantic import Field

from app.core.schemas import ApiModel
from app.features.scenes.schemas import QuestionItem
from app.features.scenes.taxonomy import SceneCategory, SceneDifficulty


class UserAdminUpdate(ApiModel):
    """管理员只能启停学员账号；角色由系统固定，学员注册即学员。"""

    active: bool | None = None


# 管理端录入的完整场景定义；各字段长度上限用于挡住超大请求体
class SceneAdminInput(ApiModel):
    category: SceneCategory
    title: str = Field(min_length=2, max_length=100)
    industry: str = Field(min_length=2, max_length=60)
    position: str = Field(min_length=2, max_length=80)
    role_name: str = Field(min_length=2, max_length=80)
    difficulty: SceneDifficulty
    background: str = Field(min_length=10, max_length=3000)
    goal: str = Field(min_length=5, max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    opening_line: str = Field(default="", max_length=1000)
    core_idea: str = Field(default="", max_length=500)
    # 题库每次整体覆盖提交，限 20 条防止单场景题量失控
    question_bank: list[QuestionItem] = Field(default_factory=list, max_length=20)
    # 新建默认上架，无需再单独调启用接口
    active: bool = True


class CourseAdminInput(ApiModel):
    title: str = Field(min_length=2, max_length=120)
    dimension: str = Field(min_length=2, max_length=30)
    # 微课时长限定在 1-240 分钟，避免录入明显不合理的课程
    minutes: int = Field(ge=1, le=240)
    description: str = Field(min_length=5, max_length=1000)
    content: str = Field(min_length=20, max_length=10000)
    active: bool = True
