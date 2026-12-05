from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    # 从仓库根目录的 .env 读配置；未知变量忽略，便于多环境共用同一份代码
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "InterviewLoop · 言阶"
    environment: Literal["development", "test", "staging", "production"] = "development"
    api_prefix: str = "/api/v1"
    # NoDecode 关掉 pydantic-settings 的 JSON 解析，改由 parse_origins 支持逗号分隔
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    database_url: str = "sqlite+aiosqlite:///./career_coach.db"
    auto_create_schema: bool = True
    db_pool_size: int = Field(default=10, ge=1, le=50)
    db_max_overflow: int = Field(default=20, ge=0, le=100)
    db_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400)
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_enabled: bool = False
    redis_password: SecretStr | None = None
    # 反向代理层数：0=不信任任何代理头（限流键取 TCP 对端地址）；N=只从 X-Forwarded-For
    # 右侧数第 N 跳取客户端地址，避免客户端伪造 XFF 自选限流键
    trusted_proxy_count: int = Field(default=0, ge=0, le=10)

    # 至少 32 字符：HS256 的密钥强度下限，生产环境还会单独校验是否改过默认值
    jwt_secret: str = Field(
        default="development-secret-change-me-at-least-32-characters",
        min_length=32,
    )
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "career-coach-api"
    jwt_audience: str = "career-coach-web"
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    cookie_domain: str | None = None
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    llm_provider: str = "deepseek"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    # 三级超时：总时长 / 建连 / 首字，分别应对慢模型、网络抖动与流式首包延迟
    llm_timeout_seconds: float = Field(default=60.0, ge=5.0, le=180.0)
    llm_connect_timeout_seconds: float = Field(default=3.0, ge=1.0, le=30.0)
    first_token_timeout_seconds: float = Field(default=18.0, ge=1.0, le=60.0)
    llm_healthcheck_timeout_seconds: float = Field(default=15.0, ge=1.0, le=15.0)
    llm_healthcheck_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    # 开启后请求体带 response_format=json_object，评分类结构化输出更稳
    llm_json_mode: bool = True
    lesson_video_dir: str = "static/lessons"
    recording_dir: str = "static/recordings"
    tts_dir: str = "static/tts"
    # 录像保留天数：超过由 janitor 任务清理，避免磁盘无限增长
    recording_retention_days: int = Field(default=30, ge=1, le=365)
    recording_janitor_enabled: bool = True
    # 录像签名密钥：为空时回落到 JWT 密钥，生产环境要求单独配置
    recording_signing_secret: str = ""
    # 邮件：配置后忘记密码走邮件链接；不配则回退为管理员工单
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: SecretStr | None = None
    smtp_from: str = ""
    smtp_starttls: bool = True
    app_public_url: str = "http://localhost:5173"
    password_reset_minutes: int = Field(default=30, ge=5, le=120)
    # 生产建议开启：未验证邮箱的账号不能开始训练
    require_email_verification: bool = False
    email_verification_hours: int = Field(default=48, ge=1, le=168)
    model_warmup_enabled: bool = True
    # 成本治理：每个学员每天允许的模型调用次数（评分、追问、起草各算一次）
    model_daily_quota: int = Field(default=400, ge=10, le=100000)
    # remotion 在本机多进程渲染会卡死（详见交付说明），默认走纯 Python 引擎，演示更可靠
    lesson_video_engine: str = "python"
    # 单次渲染硬超时：超时即判定失败并让 worker 继续下一个任务
    lesson_video_timeout_seconds: float = Field(default=480.0, ge=1.0, le=3600.0)
    evaluation_samples: int = Field(default=3, ge=1, le=3)
    voice_engine: str = Field(default="auto", pattern="^(auto|doubao|pipeline)$")
    doubao_realtime_app_id: str = ""
    doubao_realtime_access_token: str = ""
    doubao_realtime_ws_url: str = "wss://openspeech.bytedance.com/api/v3/realtime/dialogue"
    doubao_realtime_voice: str = "zh_female_cancan_mars_bigtts"

    # 语音合成（seed-tts-2.0）：与实时对话共用应用凭证，可单独覆盖
    doubao_tts_app_id: str = ""
    doubao_tts_access_token: str = ""
    doubao_tts_speaker: str = "saturn_zh_female_keainvsheng_tob"
    doubao_tts_emotion: str = "gentle"

    # 在线数字人（Simli）：密钥只在服务端换 5 分钟会话令牌，为空则前端回退本地 3D 形象
    simli_api_key: str = ""
    simli_face_id: str = "14c60d62-6ebf-424d-b626-1f4f91c33b04"

    max_training_rounds: int = Field(default=12, ge=1, le=12)

    # 兼容 CORS_ORIGINS="/a,/b" 这种逗号写法；以 [ 开头则交给默认 JSON 解析
    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_origins(cls, value: object) -> object:
        if isinstance(value, str) and not value.startswith("["):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    # 空字符串视为未配置：避免下发 Domain= 这种非法 Cookie 属性
    @field_validator("cookie_domain", mode="before")
    @classmethod
    def empty_cookie_domain(cls, value: object) -> object:
        return None if value == "" else value

    # 生产启动即校验：任一条不满足直接拒绝启动，避免带着开发默认值上线
    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.environment != "production":
            return self
        # 先收集全部问题再一次性抛出，部署时能一次改完而不是逐个试
        problems: list[str] = []
        if self.jwt_secret == "development-secret-change-me-at-least-32-characters":
            problems.append("JWT_SECRET 不能使用开发默认值")
        if self.database_url.startswith("sqlite"):
            problems.append("DATABASE_URL 必须指向生产 MySQL")
        if self.auto_create_schema:
            problems.append("AUTO_CREATE_SCHEMA 必须为 false，生产库应使用 Alembic 迁移")
        if not self.llm_api_key:
            problems.append("LLM_API_KEY 不能为空")
        if not self.redis_enabled:
            problems.append("REDIS_ENABLED 必须为 true")
        if not self.recording_signing_secret:
            problems.append("RECORDING_SIGNING_SECRET 生产必须单独配置，不能回落到 JWT 密钥")
        if self.redis_password is None or len(self.redis_password.get_secret_value()) < 24:
            problems.append("REDIS_PASSWORD 必须至少包含 24 个字符")
        if not self.cors_origins or any(not origin.startswith("https://") for origin in self.cors_origins):
            problems.append("CORS_ORIGINS 必须全部使用 https://")
        # SameSite=None 需要 HTTPS：这一条已由上面的 CORS_ORIGINS 强制 https 覆盖，不重复检查
        if problems:
            raise ValueError("生产配置不安全：" + "；".join(problems))
        return self


    # 相对路径一律按后端目录解析，保证从任意工作目录启动都能找到静态文件
    @property
    def tts_dir_path(self):
        from pathlib import Path

        path = Path(self.tts_dir)
        return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path

    # 同上：录像目录的相对路径按后端目录解析
    @property
    def recording_dir_path(self):
        from pathlib import Path

        path = Path(self.recording_dir)
        return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path

    # 同上：微课视频目录的相对路径按后端目录解析
    @property
    def lesson_video_dir_path(self):
        from pathlib import Path

        path = Path(self.lesson_video_dir)
        return path if path.is_absolute() else Path(__file__).resolve().parents[2] / path


# 进程内只构造一次：环境变量在启动后视为不可变
@lru_cache
def get_settings() -> Settings:
    return Settings()


# 模块级单例：导入即完成 .env 读取与生产环境校验
settings = get_settings()

