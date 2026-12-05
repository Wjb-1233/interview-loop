from datetime import datetime

from pydantic import Field

from app.core.schemas import ApiModel


# 生成脚本的入参：目标必填，其余为可选的场景与选题线索
class GenerateScriptsRequest(ApiModel):
    scene_id: str | None = None
    objective: str = Field(min_length=2, max_length=500)
    extra_context: str | None = Field(default=None, max_length=1000)
    original_text: str | None = Field(default=None, max_length=2000)
    dimension: str | None = Field(default=None, max_length=20)
    source_session_id: str | None = Field(default=None, max_length=36)
    source_round: int | None = Field(default=None, ge=0, le=12)


# 单个脚本版本，对外字段统一为 camelCase
class ScriptVersion(ApiModel):
    id: str
    scene_id: str | None = None
    created_at: datetime | None = None
    style: str
    original: str | None = None
    dimension: str | None = None
    source_session_id: str | None = None
    source_round: int | None = None
    content: str
    highlights: list[str] = Field(default_factory=list)
    favorite: bool = False


# 一次生成的完整结果，degraded 表示走了降级策略
class ScriptGeneration(ApiModel):
    versions: list[ScriptVersion]
    coach_note: str
    degraded: bool = False

