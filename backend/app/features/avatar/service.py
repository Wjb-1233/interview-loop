"""Simli 会话令牌：服务端持有 API Key，浏览器只拿 5 分钟有效的 session_token。

接口约定（docs.simli.com/api-reference/compose-session-token）：
POST https://api.simli.ai/compose/token，请求头 x-simli-api-key，请求体 {faceId, ...}，
成功返回 {session_token, warnings?}；403 = 脸不属于本账号，422 = 参数非法，400 = 数据非法。
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from app.core.config import settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)

# Simli 令牌接口地址，超时与会话上限也集中放在模块顶部
SIMLI_TOKEN_URL = "https://api.simli.ai/compose/token"
TOKEN_TIMEOUT_SECONDS = 10.0
# 单次会话最长 10 分钟、空闲 3 分钟断开，控制上游计费
SESSION_MAX_SECONDS = 600
SESSION_IDLE_SECONDS = 180


def _proxy_url() -> str | None:
    """显式读取代理，绕开 httpx 解析 NO_PROXY（本机 NO_PROXY 含 [::1] 会让 httpx 抛 normalize_port）。"""
    # 按常见大小写顺序找第一个合法代理地址，供 httpx 显式使用
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = (os.environ.get(name) or "").strip()
        if value.startswith(("http://", "https://")):
            return value
    return None


# 构造一次性客户端：固定超时并关闭环境变量解析
def _client() -> httpx.AsyncClient:
    # 有代理就显式带上，没有就走直连
    proxy = _proxy_url()
    # trust_env=False：不让 httpx 再去解析 HTTP(S)_PROXY / NO_PROXY 环境变量
    if proxy:
        return httpx.AsyncClient(timeout=TOKEN_TIMEOUT_SECONDS, trust_env=False, proxy=proxy)
    return httpx.AsyncClient(timeout=TOKEN_TIMEOUT_SECONDS, trust_env=False)


# 只判断密钥是否配置，不做网络探测
def configured() -> bool:
    return bool(settings.simli_api_key.strip())


async def create_session_token() -> dict[str, Any]:
    """换一张短时令牌；密钥缺失返回 503，上游异常统一 502。

    错误码和 detail 会原样显示在面试页（不再有本地形象回退），所以文案要写清缺什么、哪一步失败。
    """

    # 先取密钥：缺失属于配置问题，返回 503 而不是 502
    api_key = settings.simli_api_key.strip()
    if not api_key:
        raise AppError(503, "SIMLI_NOT_CONFIGURED", "在线数字人未配置：服务端缺少 SIMLI_API_KEY")

    # 会话参数：版本、静音处理、时长上限与音频输入格式
    payload = {
        "faceId": settings.simli_face_id,
        "apiVersion": "v2",
        "handleSilence": True,
        "maxSessionLength": SESSION_MAX_SECONDS,
        "maxIdleTime": SESSION_IDLE_SECONDS,
        "audioInputFormat": "pcm16",
    }
    # 网络层异常与业务拒绝要给出不同文案，方便前端定位
    try:
        # 用 with 保证连接关闭，避免句柄泄漏
        async with _client() as client:
            response = await client.post(
                SIMLI_TOKEN_URL,
                json=payload,
                headers={"x-simli-api-key": api_key},
            )
    # 连不上上游统一 502，并说明失败发生在哪一步
    except httpx.HTTPError as exc:
        logger.warning("simli.token_request_failed error_type=%s", type(exc).__name__)
        raise AppError(502, "SIMLI_UNAVAILABLE", "在线数字人上游请求失败：无法连接 Simli 令牌服务") from exc

    # 非 200（403 脸不属于本账号、422 参数非法等）都按上游拒绝处理
    if response.status_code != 200:
        logger.warning("simli.token_rejected status_code=%s", response.status_code)
        raise AppError(502, "SIMLI_UNAVAILABLE", f"在线数字人上游拒绝请求：Simli 返回 HTTP {response.status_code}")

    # 上游返回非 JSON 时不能抛裸异常，转成 502
    try:
        body = response.json()
    except ValueError as exc:
        logger.warning("simli.token_bad_json")
        raise AppError(502, "SIMLI_UNAVAILABLE", "Simli 令牌响应不是合法 JSON") from exc

    # 成功响应必须带 session_token，缺失同样视为失败
    token = body.get("session_token") if isinstance(body, dict) else None
    if not token:
        logger.warning("simli.token_missing")
        raise AppError(502, "SIMLI_UNAVAILABLE", "Simli 令牌响应里没有 session_token")

    # 回给前端的结构：令牌、脸 id、时长上限与上游警告
    return {
        "sessionToken": token,
        "faceId": settings.simli_face_id,
        "maxSessionLength": SESSION_MAX_SECONDS,
        "warnings": body.get("warnings") or [],
    }
