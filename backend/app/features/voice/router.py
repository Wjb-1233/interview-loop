"""豆包端到端实时语音（Seeduplex / v3 duplex）代理。

浏览器只连本服务；密钥与鉴权头都在服务端补齐。
协议：全部为 JSON 文本帧，事件类型见官方文档。
"""

import asyncio
import logging
from uuid import uuid4

import json
import re
import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.errors import AppError
from app.core.responses import ok
from app.core.security import CurrentUser, create_voice_ticket, decode_voice_ticket
from app.features.auth.email_verify import require_verified
from app.db.base import get_session
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Annotated
from fastapi import Depends
from app.features.voice.session import create_voice_session
from app.infrastructure.llm import llm_gateway

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/voice", tags=["语音对话"])

REALTIME_URL = "wss://openspeech.bytedance.com/api/v3/duplex/realtime/dialogue"
RESOURCE_ID = "volc.speech.dialog"
APP_KEY = "PlgvMymc7f3tQnJ6"

# 同一时刻最多两条语音会话：豆包有会话数限制，本地管线也要占用 CPU
VOICE_SLOTS = asyncio.Semaphore(2)
BUSY_CLOSE_CODE = 4029
BUSY_REASON = "语音服务繁忙，请稍后重试"
# 没票或票失效：WS 无法用 Authorization 头，只能靠 ?ticket= 换连
UNAUTHORIZED_CLOSE_CODE = 4003
UNAUTHORIZED_REASON = "语音会话未授权"


PIPELINE_CLOSE_CODE = 4005
# 像密钥的长串（sk-… 或 32 位以上的乱码高熵串）：日志里一律抹掉
_KEY_LIKE = re.compile(r"sk-[A-Za-z0-9_\-]{6,}|[A-Za-z0-9_\-]{32,}")


def redact(message: str) -> str:
    """日志只留错误语义，凭据值不进日志文件。"""
    return _KEY_LIKE.sub("***", message)[:200]


def pipeline_failure_hint(exc: Exception) -> str:
    """把启动异常归到一个可读原因：一眼分清模型没配好还是依赖没装。"""
    detail = f"{type(exc).__name__} {exc}".lower()
    # 依赖缺失：ImportError 或包内自报「未安装」都归到这一类
    if isinstance(exc, ImportError) or "no module named" in detail or "not installed" in detail:
        return "管线依赖缺失"
    # 鉴权类失败：缺密钥、未配置、401 都说明「模型没配好」，与网络问题分开
    if (
        "api_key" in detail
        or "api key" in detail
        or "not configured" in detail
        or "authentication" in detail
        or "unauthorized" in detail
        or "401" in detail
    ):
        return "模型未配置"
    # 连接类失败单独一类：地址不通或超时，属于可达性问题而非配置问题
    if "connect" in detail or "timeout" in detail or "timed out" in detail:
        return "模型服务不可达"
    return ""


async def close_pipeline_failed(client: WebSocket, exc: Exception) -> None:
    """管线启动失败统一出口：日志带异常类型与原因，关闭码 reason 也带可读原因。"""
    # 先归一成可读原因，日志与关闭帧 reason 复用同一个结论
    hint = pipeline_failure_hint(exc)
    logger.warning(
        "voice.pipeline_failed error_type=%s hint=%s error_msg=%s",
        type(exc).__name__,
        hint or "unknown",
        redact(str(exc)),
    )
    reason = "语音管线启动失败" + (f"：{hint}" if hint else "")
    # 关闭连接本身也可能失败（对端已断），不能让它覆盖原始异常
    try:
        await client.close(code=PIPELINE_CLOSE_CODE, reason=reason)
    except Exception:  # noqa: BLE001 - 连接可能已断，关闭失败不影响退出
        pass


def realtime_configured() -> bool:
    # 豆包实时语音可用性：app_id 与 access_token 必须同时配置才算接通
    return bool(settings.doubao_realtime_app_id and settings.doubao_realtime_access_token)


@router.get("/status")
async def status() -> dict:
    # enabled 表示任一引擎可用；engine 为 auto 时按实际配置回落成具体引擎
    return ok(
        {
            "enabled": realtime_configured() or llm_gateway.configured,
            "engine": settings.voice_engine if settings.voice_engine != "auto" else ("doubao" if realtime_configured() else "pipeline"),
            "provider": "doubao-duplex",
            "voice": settings.doubao_realtime_voice,
            "sampleRate": {"input": 16000, "output": 24000},
        }
    )


async def authorize(client: WebSocket) -> str | None:
    """校验 query 里的票据；失败直接关闭连接并返回 None。"""
    # 票据走 query：浏览器 WebSocket 无法自定义 Authorization 头
    user_id = decode_voice_ticket(client.query_params.get("ticket"))
    if user_id:
        return user_id
    # 无票即拒：固定关闭码让前端区分「未授权」与「服务繁忙」
    await client.close(code=UNAUTHORIZED_CLOSE_CODE, reason=UNAUTHORIZED_REASON)
    return None


@router.post("/ws-ticket")
async def issue_ws_ticket(user: CurrentUser) -> dict:
    """登录后取一次性票据，供 /voice/ws 与 /voice/ws/pipeline 换连。"""
    ticket, expires_in = create_voice_ticket(user)
    return ok({"ticket": ticket, "expiresIn": expires_in})


@router.websocket("/ws")
async def voice_ws(client: WebSocket) -> None:
    # 必须先 accept 完成握手，之后才可能用关闭码把原因告诉前端
    await client.accept()
    # authorize 失败时已自行关闭连接，这里直接结束协程
    if await authorize(client) is None:
        return
    # 没有上游凭证就没有可连的地址，早失败并给明确原因
    if not realtime_configured():
        await client.close(code=4001, reason="语音服务未配置")
        return
    # 快速判忙：只在快路径上读信号量计数，忙就立刻回 4029，不排队占连接
    if VOICE_SLOTS.locked() and VOICE_SLOTS._value <= 0:  # noqa: SLF001
        await client.close(code=BUSY_CLOSE_CODE, reason=BUSY_REASON)
        return

    # websockets 是可选依赖，缺库时给可读关闭码而不是冒 500
    try:
        import websockets
        from websockets.exceptions import ConnectionClosed
    except ImportError:  # pragma: no cover
        await client.close(code=4002, reason="服务端缺少 websockets 依赖")
        return

    # 上游鉴权头全部在服务端补齐，浏览器全程拿不到任何凭证
    headers = {
        "X-Api-App-Key": APP_KEY,
        "X-Api-App-ID": settings.doubao_realtime_app_id,
        "X-Api-Access-Key": settings.doubao_realtime_access_token,
        "X-Api-Resource-Id": RESOURCE_ID,
        "X-Api-Connect-Id": str(uuid4()),
    }

    # 抢到槽位才连上游；finally 负责归还，连不上也不会泄漏并发额度
    await VOICE_SLOTS.acquire()
    try:
        # max_size=None 放开单帧上限（音频帧会超过默认 1MB）；握手超时 20s 防止长时间挂住
        async with websockets.connect(REALTIME_URL, additional_headers=headers, max_size=None, open_timeout=20) as upstream:

            # 双向泵：任一侧结束就整体收尾，避免半开连接长期占着槽位
            async def client_to_upstream() -> None:
                while True:
                    # 前端发来的 JSON 文本帧原样转发，协议细节不在本服务解析
                    message = await client.receive_text()
                    await upstream.send(message)

            async def upstream_to_client() -> None:
                async for message in upstream:
                    # 上游偶尔回二进制帧，统一解码成文本再下发，前端只需处理 JSON
                    if isinstance(message, bytes):
                        await client.send_text(message.decode("utf-8", "ignore"))
                    else:
                        await client.send_text(message)

            tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
            # FIRST_COMPLETED：一条边断掉立即收敛，另一条取消，不留僵尸任务
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            # 取出已完成任务的异常，避免 asyncio 报「exception was never retrieved」
            for task in done:
                task.exception()
    # 浏览器正常关闭，不算故障
    except WebSocketDisconnect:
        return
    # 上游主动断开：只记 info，并把原因转达给前端
    except ConnectionClosed as exc:
        logger.info("voice.upstream_closed code=%s", exc.code)
        await client.close(code=4003, reason="语音上游已断开")
    # 其他异常（握手被拒、DNS 失败等）：日志只留状态码与截断摘要，不透上游细节
    except Exception as exc:  # noqa: BLE001
        status = getattr(getattr(exc, "response", None), "status_code", None)
        logger.warning("voice.upstream_failed error_type=%s status=%s detail=%s", type(exc).__name__, status, str(exc)[:200])
        await client.close(code=4004, reason="语音上游不可用")
    # 无论走哪条退出路径都要归还语音槽位
    finally:
        VOICE_SLOTS.release()


def _turn_marks(turns: list["VoiceTurn"]) -> list[dict]:
    """把带时间窗的轮次转成切段标记；缺时间的轮次跳过。"""
    # 只保留时间窗有效的轮次：缺时间或窗长为 0 的无法切段，跳过
    return [
        {
            "text": turn.question or turn.answer[:40],
            "start": (turn.startMs or 0) / 1000,
            "end": (turn.endMs or 0) / 1000,
        }
        for turn in turns
        if turn.startMs is not None and turn.endMs is not None and turn.endMs > turn.startMs
    ]


class VoiceTurn(BaseModel):
    question: str = Field(default="")
    answer: str = Field(default="")
    # 实时房间会带上每轮的时间窗，用于把整段录像切成按题片段
    startMs: int | None = Field(default=None, ge=0)
    endMs: int | None = Field(default=None, ge=0)


async def _save_recording(upload: UploadFile, with_vision: bool) -> tuple[dict, dict, str]:
    """保存上传的音视频并做指标；镜头指标依赖 mediapipe/opencv，失败时只降级不能拖垮报告。"""
    from app.features.evaluations.delivery import analyze
    from app.features.recordings import storage

    # 后缀沿用上传文件名：ffmpeg 依扩展名判断容器格式，缺失时按 webm 兜底
    suffix = Path(upload.filename or "room.webm").suffix or ".webm"
    # delete=False 让 ffmpeg 子进程能按路径读取；实际删除交给 finally
    handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    try:
        # 流式拷贝，不把整段录像读进内存
        shutil.copyfileobj(upload.file, handle)
        handle.close()
        # 语速/停顿分析是 CPU 密集的同步库，放线程里跑，避免阻塞事件循环
        delivery = await asyncio.to_thread(analyze, handle.name) or {}
        # 只有视频房间才做人脸镜头指标，且内部已降级处理，失败不影响主流程
        vision = await _vision_metrics(handle.name) if with_vision else {}
        # 落盘后返回相对路径，由调用方拼签名 URL
        return delivery, vision, storage.save_file(Path(handle.name), suffix)
    finally:
        # 临时文件必须删，否则每次保存都多留一份原始录像。
        # Windows 上 OpenCV/MediaPipe 释放句柄可能滞后几百毫秒（文件仍被占用 -> WinError 32），
        # 清理失败只留一条告警：分析已经成功，不能让删临时文件把整次保存变成 500。
        for attempt in range(3):
            try:
                Path(handle.name).unlink(missing_ok=True)
                break
            except OSError:
                if attempt == 2:
                    logger.warning("voice.temp_cleanup_failed name=%s", Path(handle.name).name)
                else:
                    await asyncio.sleep(0.3)


async def _vision_metrics(path: str) -> dict:
    from app.features.video.metrics import analyze_video

    # mediapipe/opencv 缺失或解码失败都降级为 available=False，不能让报告 500
    try:
        return await asyncio.to_thread(analyze_video, path)
    except Exception as exc:
        logger.warning("voice.vision_failed error_type=%s", type(exc).__name__)
        return {"available": False}


async def _recording_segments(recording_path: str, marks: list[dict]) -> list[dict]:
    # 没有有效时间窗就不切段，省掉一次 ffmpeg 调用
    if not marks:
        return []
    from app.features.recordings import storage
    from app.features.video.segments import split_segments

    # 切段失败只丢片段信息：录像与对话已经保存，报告仍可生成
    try:
        return await asyncio.to_thread(
            split_segments,
            storage.path_of(recording_path),
            marks,
            settings.recording_dir_path,
            storage.signed_url,
        )
    except Exception as exc:
        logger.warning("voice.segments_failed error_type=%s", type(exc).__name__)
        return []


@router.post("/sessions", status_code=201)
async def save_voice_session(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_session)],
    sceneId: Annotated[str, Form()],
    turns: Annotated[str, Form()] = "[]",
    durationSeconds: Annotated[int | None, Form()] = None,
    engine: Annotated[str, Form()] = "doubao",
    preparedSessionId: Annotated[str | None, Form()] = None,
    channelHint: Annotated[str, Form(pattern="^(VOICE|VIDEO)$")] = "VOICE",
    audio: Annotated[UploadFile | None, File()] = None,
    video: Annotated[UploadFile | None, File()] = None,
) -> dict:
    """保存语音会话；若带音频，用本地模型分析语速与停顿。"""
    # turns 是前端序列化的 JSON 字符串，格式不正确按参数错误处理
    try:
        parsed = [VoiceTurn(**item) for item in json.loads(turns)]
    except Exception:
        raise AppError(422, "VOICE_TURNS_INVALID", "对话内容格式不正确")

    # 延迟导入：录像存储依赖配置目录，避免模块加载期就建目录
    from app.features.recordings import storage

    # 条件锁：开关打开且账号未验证时拒绝落库（本地开发可跳过验证）
    require_verified(user)
    # 预建会话分支：房间已建过会话，重复提交要能幂等返回
    if preparedSessionId:
        from app.db.models import TrainingSession
        prepared = await session.get(TrainingSession, preparedSessionId)
        # 归属与场景都要匹配，避免越权复用别人的会话
        if prepared is None or prepared.user_id != user.id or prepared.scene_id != sceneId:
            raise AppError(404, "SESSION_NOT_FOUND", "准备会话不存在")
        # 已有轮次说明保存过：交给 create_voice_session 判重，同一场对话直接返回既存 id
        if prepared.current_round:
            saved_id = await create_voice_session(session, user.id, sceneId, [turn.model_dump() for turn in parsed], channel="VIDEO" if video is not None else channelHint, prepared_session_id=preparedSessionId)
            return ok({"id": saved_id, "delivery": prepared.delivery, "recordingUrl": storage.url_of(prepared.recording_path)})
    delivery: dict | None = None
    recording_path: str | None = None
    channel = channelHint
    if video is not None:
        # 实时视频房间：浏览器同时录音与录像，这里保存整段视频并做人脸技术指标
        delivery, vision, recording_path = await _save_recording(video, with_vision=True)
        channel = "VIDEO"
        marks = _turn_marks(parsed)
        delivery = {**delivery, "vision": vision, "engine": engine, "marks": marks,
                    "segments": await _recording_segments(recording_path, marks)}
    # 纯语音房间只存音频，不做镜头指标
    elif audio is not None:
        delivery, _, recording_path = await _save_recording(audio, with_vision=False)

    # 落盘可能耗时较久，落库前再过一次条件锁，账号期间被停用也会被拦下
    require_verified(user)
    session_id = await create_voice_session(
        session,
        user.id,
        sceneId,
        [turn.model_dump() for turn in parsed],
        duration_seconds=durationSeconds,
        delivery=delivery or None,
        # 引擎名只接受已知值，脏数据回落到默认 doubao
        engine=engine if engine in {"doubao", "pipeline"} else "doubao",
        channel=channel,
        recording_path=recording_path,
        prepared_session_id=preparedSessionId,
    )
    return ok({"id": session_id, "delivery": delivery or None, "recordingUrl": storage.url_of(recording_path)})


@router.websocket("/ws/pipeline")
async def voice_pipeline_ws(client: WebSocket, sceneId: str | None = None, depth: str = "STANDARD", sessionId: str | None = None) -> None:
    """pipecat 引擎：本地 Whisper + DeepSeek + 系统语音。"""
    # 先完成握手，才能用关闭码回告「未授权」
    await client.accept()
    user_id = await authorize(client)
    if user_id is None:
        return

    # pipecat 是可选依赖，缺库时给可读原因，而不是断成一条没有理由的连接
    try:
        from pipecat.pipeline.runner import PipelineRunner

        from app.features.voice.pipeline import build_pipeline
    except ImportError as exc:
        # 依赖没装齐也要给出可读原因，而不是断成一条没有理由的连接
        await close_pipeline_failed(client, exc)
        return

    # 判忙口径与 /ws 一致：满槽直接回 4029，不在慢路径上排队
    if VOICE_SLOTS.locked() and VOICE_SLOTS._value <= 0:  # noqa: SLF001
        await client.close(code=BUSY_CLOSE_CODE, reason=BUSY_REASON)
        return
    # 基础人设：限长 + 禁自问自答，防止模型长篇独白
    instructions = (
        "你是一名中文面试官，正在做模拟面试。候选人说完后，先用一句话回应，再追问一个具体问题，"
        "每次不超过 60 字，不要自问自答，不要长篇独白。"
    )
    # 追问深度直接拼进提示词，与文本面试的三种模式保持一致
    if depth == "THREE_LAYER":
        instructions += " 本场启用三层追问：先确认基础知识与事实，再让候选人比较方案优劣，最后给出复杂或异常场景；每轮只推进一层。"
    elif depth == "PRESSURE":
        instructions += " 本场是压力面：节奏快、连续追问证据和数字，不接客套，但保持专业尊重。"
    # 默认开场白；有场景或预建会话时会按各自数据覆盖
    opening = "你好，我是今天的面试官，请先做个自我介绍。"
    if sceneId:
        from app.db.base import session_factory
        from app.features.scenes.service import get_scene

        # 单独开短会话读场景：长连接生命周期内不再持有请求级数据库连接
        async with session_factory() as session:
            # 场景不存在或无权访问时退回通用人设，不让连接失败
            try:
                scene = await get_scene(session, sceneId, user_id)
            except AppError:
                scene = None
            if scene is not None:
                instructions = (
                    f"{instructions}\n本场场景：{scene.title}（{scene.category}）。"
                    f"你的角色：{scene.role_name}。背景：{scene.background}。目标：{scene.goal}。"
                )
                opening = scene.opening_line or f"你好，我是{scene.role_name}，我们先简单聊一聊。"

    # 预建会话优先：沿用房间准备阶段的题目计划与开场白
    if sessionId:
        from app.features.training.preparation import interview_context_data
        from app.db.base import session_factory
        # 只读准备数据并在进入管线前关闭会话，避免长期占用连接池
        async with session_factory() as db:
            try:
                context = await interview_context_data(db, user_id, sessionId)
            # 准备会话不可用就直接关连接：继续下去会变成一场没有题目的面试
            except AppError:
                await client.close(code=4003, reason="准备会话不可用")
                return
        instructions, opening = context["instructions"], context["openingLine"]
    # 抢槽放在所有校验之后，早退路径不必归还槽位
    await VOICE_SLOTS.acquire()
    try:
        # 管线与 runner 都在 try 内构造，启动失败也能走到 finally 释放槽位
        task = build_pipeline(client, instructions, opening=opening)
        runner = PipelineRunner(handle_sigint=False, check_dangling_tasks=False)
        await runner.run(task)
    # 浏览器断开是正常路径，不算失败
    except WebSocketDisconnect:
        return
    # 启动或运行期异常统一出口：日志带可读原因，关闭帧也带原因
    except Exception as exc:  # noqa: BLE001
        await close_pipeline_failed(client, exc)
    # 无论哪条路径退出都归还语音槽位
    finally:
        VOICE_SLOTS.release()
