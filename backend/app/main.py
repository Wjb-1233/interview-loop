from contextlib import asynccontextmanager
import logging
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core import audit, metrics
from app.core.config import settings
from app.core.errors import (
    AppError,
    app_error_handler,
    unexpected_error_handler,
    validation_error_handler,
)
from app.core.logging import configure_logging
from app.db.base import Base, engine, session_factory
from app.db.migrations import assert_database_is_current
from app.db.base import warmup_pool
from app.db.seed import seed_database
from app.features.admin.router import router as admin_router
from app.features.ability.router import router as ability_router
from app.features.auth.router import router as auth_router
from app.features.avatar.router import router as avatar_router
from app.features.courses.router import router as courses_router
from app.features.dashboard.router import router as dashboard_router
from app.features.evaluations.router import router as evaluations_router
from app.features.health.router import router as health_router
from app.features.plans.router import router as plans_router
from app.features.scenes.mine_router import router as mine_scenes_router
from app.features.scenes.router import router as scenes_router
from app.features.scripts.router import router as scripts_router
from app.features.training.router import router as training_router
from app.features.tasks.router import router as tasks_router
from app.features.telemetry.router import router as telemetry_router
from app.features.video.router import router as video_router
from app.features.voice.router import router as voice_router
from app.infrastructure.rate_limit import rate_limiter
from app.infrastructure.llm import llm_gateway

# 日志格式在导入期就定好，保证最早的一条启动日志也是 JSON
configure_logging(settings.log_level)
logger = logging.getLogger("app.http")


async def _recording_janitor() -> None:
    """每 6 小时清一次过期录制；测试环境不启动。"""
    import asyncio as _asyncio

    from app.db.base import session_factory
    from app.features.recordings.cleanup import purge_expired

    # 常驻循环：任何异常只记日志后继续，绝不让维护任务把进程带崩
    while True:
        try:
            async with session_factory() as db:
                await purge_expired(db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("recordings.janitor_failed error_type=%s", type(exc).__name__)
        # 6 小时一轮：清理是低优先级维护动作，不必频繁扫表
        await _asyncio.sleep(6 * 3600)


# 轮询间隔：任务表为空时也按这个节奏轻量查一次，延迟与压力的折中
LESSON_VIDEO_POLL_SECONDS = 3


async def _lesson_video_worker() -> None:
    """每 3 秒取一条待办微课视频任务渲染；单并发，异常不外抛。"""
    import asyncio as _asyncio

    from app.db.base import session_factory as _session_factory
    from app.features.plans.lesson_videos import fail_overdue_jobs, process_next_job, reset_stale_jobs

    # 启动时先复位上次进程遗留的 RUNNING：否则单并发队列会被永久堵死
    try:
        async with _session_factory() as db:
            await reset_stale_jobs(db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("lesson_video.reset_failed error_type=%s", type(exc).__name__)
    # 单 worker 串行消费：渲染是 CPU/内存重活，并发只会互相拖慢
    while True:
        try:
            async with _session_factory() as db:
                # 运行期看门狗：进程被杀/线程卡死留下的 RUNNING 不会永久堵住单并发队列
                await fail_overdue_jobs(db)
                await process_next_job(db)
        # 单个任务失败不能中断 worker，记下类型等下一轮再取
        except Exception as exc:  # noqa: BLE001
            logger.warning("lesson_video.worker_failed error_type=%s", type(exc).__name__)
        await _asyncio.sleep(LESSON_VIDEO_POLL_SECONDS)


async def warmup_models() -> None:
    """后台预热语音与人脸模型，避免第一个用户等 20 多秒。"""
    import asyncio as _asyncio

    from app.features.evaluations.delivery import warmup as voice_warmup
    from app.features.video.metrics import warmup as video_warmup

    # 串行预热：语音与人脸模型同时加载会互相抢 CPU/内存，慢上加慢
    try:
        await _asyncio.to_thread(voice_warmup)
        await _asyncio.to_thread(video_warmup)
        logger.info("models.warmed_up")
    # 预热失败不影响可用性：首个真实请求再加载模型即可
    except Exception as exc:  # noqa: BLE001
        logger.warning("models.warmup_failed error_type=%s", type(exc).__name__)


async def lifespan(_: FastAPI):
    # 生产环境强制校验迁移版本，防止代码与库结构不一致
    if settings.environment == "production":
        await assert_database_is_current()
    # 非生产环境允许自动建表，方便本地起步
    elif settings.auto_create_schema:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
    # 限流器探活：Redis 不可用时自动降级为内存模式，不阻断启动
    await rate_limiter.initialize()
    # 生产启动即探活模型：配置错误在启动阶段暴露，而不是等首个用户
    if settings.environment == "production":
        await llm_gateway.health_status(force=True)
    # 预热连接池，避免首批并发请求共同承担建连耗时
    await warmup_pool()
    # 种子数据幂等写入；演示账号只在非生产环境创建
    async with session_factory() as session:
        await seed_database(session, include_demo_users=settings.environment != "production")
    # 自动清理只在生产环境跑，开发/测试/演示环境用后台按钮手动触发
    # 模型预热只在开关打开且非测试环境时做一次，避免拖慢用例
    warmup_task = None
    if settings.environment != "test" and settings.model_warmup_enabled:
        import asyncio as _asyncio

        warmup_task = _asyncio.create_task(warmup_models())

    # 录像清理任务只在生产且开关打开时启动
    janitor_task = None
    if settings.environment == "production" and settings.recording_janitor_enabled:
        import asyncio as _asyncio

        janitor_task = _asyncio.create_task(_recording_janitor())

    # 微课视频 worker 在非测试环境常驻，串行消费后台渲染任务
    lesson_video_task = None
    if settings.environment != "test":
        import asyncio as _asyncio

        lesson_video_task = _asyncio.create_task(_lesson_video_worker())
    # yield 之前是启动流程，之后是关闭流程：先取消后台任务再释放共享资源
    yield
    if warmup_task is not None:
        warmup_task.cancel()
    if janitor_task is not None:
        janitor_task.cancel()
    if lesson_video_task is not None:
        lesson_video_task.cancel()
    # 取消完毕后关闭 Redis 与数据库连接池，避免退出时残留连接
    await rate_limiter.close()
    await engine.dispose()


# 静态目录必须在导入期就建好：StaticFiles 要求目录存在
MEDIA_ROOT = settings.lesson_video_dir_path
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

# 应用装配：生产环境关闭交互文档，减少暴露面
app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.environment == "production" else "/docs",
    redoc_url=None if settings.environment == "production" else "/redoc",
)
# CORS 只放行配置内的来源；允许携带凭证，因此不能用通配符
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-Id"],
    expose_headers=["X-Request-Id"],
)




def _token_subject(request: Request) -> str | None:
    """从 Bearer Token 里取用户 ID，仅用于留痕；无效 token 返回 None。"""
    # 只解析 Bearer 形式的 Authorization 头，其他鉴权方式不产出留痕身份
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    try:
        import jwt as pyjwt

        payload = pyjwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iss", "aud", "iat"]},
        )
        # 解析成功也只是留痕用；令牌失效或结构异常一律当匿名
        subject = payload.get("sub")
        return subject if isinstance(subject, str) else None
    except Exception:  # noqa: BLE001
        return None


def _first_path_param(request: Request) -> str | None:
    # 从路径参数里挑一个作为「操作对象」；顺序固定，取第一个命中的键
    params = request.scope.get("path_params") or {}
    for key in ("scene_id", "user_id", "course_id", "task_id", "request_id", "session_id"):
        value = params.get(key)
        if value:
            return str(value)
    return None

# 最外层 HTTP 中间件：请求 ID、安全头、指标、审计与访问日志都在这里串起来
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    # 沿用上游传入的 X-Request-Id，没有就新生成，便于跨服务追踪同一次请求
    request.state.request_id = request.headers.get("X-Request-Id") or str(uuid4())
    started = perf_counter()
    response = await call_next(request)
    response.headers["X-Request-Id"] = request.state.request_id
    # 安全响应头：禁止 MIME 嗅探、禁止被嵌入框架、收紧权限与默认 CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    # HSTS 只在生产下发：本地 http 调试不需要，也不能被缓存下来
    if settings.environment == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    elapsed = perf_counter() - started
    # 用路由模板做指标标签；未匹配的请求单独归一类，避免真实路径造成标签爆炸
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"
    # 抓取自身的请求不计数，否则指标会被抓取频率持续污染
    if request.url.path != "/metrics":
        metrics.observe_request(request.method, route, response.status_code, elapsed)
    # 审计范围：管理台写操作且请求成功；读操作与失败请求都不入库
    if (
        request.url.path.startswith(f"{settings.api_prefix}/admin")
        and request.method in audit.MUTATING
        and response.status_code < 400
    ):
        await audit.record(
            actor_id=_token_subject(request),
            actor_email=None,
            method=request.method,
            route=route,
            status=response.status_code,
            target_id=_first_path_param(request),
            ip=(request.client.host if request.client else None),
            request_id=request.state.request_id,
        )
    # 访问日志带全 method/path/route/状态/耗时，与 X-Request-Id 一一对应
    logger.info(
        "request.completed",
        extra={
            "request_id": request.state.request_id,
            "method": request.method,
            "path": request.url.path,
            "route": route,
            "status_code": response.status_code,
            "duration_ms": round(elapsed * 1000, 2),
        },
    )
    return response


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics() -> Response:
    """Prometheus 抓取端点；只暴露聚合指标，不含用户数据。"""
    # text/plain 后带版本号，抓取端按 Prometheus 文本协议解析
    return Response(content=metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8")


# 三层异常处理：业务异常 → 请求校验错误 → 兜底 500，顺序即优先级
app.add_exception_handler(AppError, app_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(Exception, unexpected_error_handler)

# 所有业务路由统一挂到 API 前缀下，路由模块内部只写相对路径
for api_router in (
    health_router,
    auth_router,
    scenes_router,
    mine_scenes_router,
    scripts_router,
    training_router,
    evaluations_router,
    ability_router,
    courses_router,
    plans_router,
    dashboard_router,
    admin_router,
    voice_router,
    video_router,
    tasks_router,
    telemetry_router,
    avatar_router,
):
    app.include_router(api_router, prefix=settings.api_prefix)




@app.get("/api/v1/voice/status", tags=["语音对话"])
async def _voice_status_root() -> dict:
    # 兼容旧前端的探活别名：只回 enabled，不暴露引擎细节
    from app.features.voice.router import realtime_configured

    return {"ok": True, "data": {"enabled": realtime_configured()}}


# 微课视频静态挂载：目录在导入期已创建，交给 StaticFiles 直接下发
app.mount("/media/lessons", StaticFiles(directory=str(MEDIA_ROOT)), name="lessons")

RECORDING_ROOT = settings.recording_dir_path
RECORDING_ROOT.mkdir(parents=True, exist_ok=True)

# 放到末尾导入：该模块依赖上面已建好的录像目录
from app.features.recordings.router import router as recordings_router  # noqa: E402

app.include_router(recordings_router)

# TTS 缓存目录挂载，前端可直接播放合成结果
TTS_ROOT = settings.tts_dir_path
TTS_ROOT.mkdir(parents=True, exist_ok=True)
# 语音合成结果按文件直接对外提供，避免每次请求都重新合成
app.mount("/media/tts", StaticFiles(directory=str(TTS_ROOT)), name="tts")

