import asyncio
import json
import re
from collections.abc import AsyncIterator
from time import monotonic
from typing import Any

import httpx

from app.core.config import Settings, settings
from app.core.metrics import incr_event


def record_usage(usage) -> None:
    """Only provider-reported tokens; unavailable usage is not zero cost."""
    if not isinstance(usage, dict):
        incr_event('llm_usage', 'unreported')
        return
    # 只有供应商真的报了 token 数才计入用量，缺字段按「未上报」单独计数
    reported = False
    for field, label in [('prompt_tokens', 'input'), ('completion_tokens', 'output')]:
        value = usage.get(field)
        if type(value) is int and value >= 0:
            incr_event('llm_tokens', label, value)
            reported = True
    incr_event('llm_usage', 'reported' if reported else 'unreported')


async def _with_retry(call, *, attempts: int = 3, base_delay: float = 0.6):
    # 每次尝试都重新调 call()：连接可能已损坏，不能复用同一次请求对象
    """网络抖动重试：只对连接类错误与超时重试。"""
    last_error = None
    for index in range(attempts):
        try:
            return await call()
        # 只重试连接类与传输层错误：4xx/5xx 属于业务失败，重试没有意义
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            last_error = exc
            # 线性退避；最后一次失败不再等，直接抛出
            if index < attempts - 1:
                await asyncio.sleep(base_delay * (index + 1))
    raise last_error


# 进程内单例网关：统一超时、重试、用量打点与健康状态缓存
class LlmGateway:
    def __init__(
        self,
        config: Settings = settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        # 健康状态带 TTL 缓存 + 锁：并发探活只会真正打到上游一次
        self._health_lock = asyncio.Lock()
        self._health_status = "unconfigured" if not self.configured else "unknown"
        self._health_checked_at = 0.0

    # 只看密钥是否配置，实际连通性由 health_status 判断
    @property
    def configured(self) -> bool:
        return bool(self.config.llm_api_key)

    # 三段式：未配置直接返回、TTL 内复用缓存、否则持锁真正探活
    async def health_status(self, *, force: bool = False) -> str:
        if not self.configured:
            return "unconfigured"

        now = monotonic()
        if (
            not force
            and self._health_checked_at
            and now - self._health_checked_at < self.config.llm_healthcheck_ttl_seconds
        ):
            return self._health_status

        # 拿到锁后重新判断 TTL：等锁期间别的协程可能已经刷新过状态
        async with self._health_lock:
            now = monotonic()
            if (
                not force
                and self._health_checked_at
                and now - self._health_checked_at < self.config.llm_healthcheck_ttl_seconds
            ):
                return self._health_status

            # 默认按失败处理，下面的分支只负责给出更具体的原因
            status = "error"
            try:
                # 探活请求压到最小：1 token、温度 0，只要上游能回 choices 就算通
                payload = {
                    "model": self.config.llm_model,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Reply with OK only. This is a service health check.",
                        }
                    ],
                    "temperature": 0,
                    "max_tokens": 1,
                    "stream": False,
                }
                # 建连超时取两者较小值：探活不能被慢连接拖死
                timeout = httpx.Timeout(
                    self.config.llm_healthcheck_timeout_seconds,
                    connect=min(self.config.llm_connect_timeout_seconds, self.config.llm_healthcheck_timeout_seconds),
                )
                # trust_env=False：忽略系统代理变量，探活必须直连配置的地址
                async with httpx.AsyncClient(
                    base_url=self.config.llm_base_url.rstrip("/"),
                    headers={"Authorization": f"Bearer {self.config.llm_api_key}"},
                    timeout=timeout,
                    transport=self._transport,
                    trust_env=False,
                ) as client:
                    response = await client.post("/chat/completions", json=payload)
                    response.raise_for_status()
                # 结构不对（例如被中间网关改写成错误 JSON）同样算不可用
                choices = response.json().get("choices")
                status = "ok" if isinstance(choices, list) and choices else "invalid_response"
            # 401/403 指向密钥问题，其他状态码归为上游故障
            except httpx.HTTPStatusError as exc:
                status = "auth_error" if exc.response.status_code in (401, 403) else "upstream_error"
            # 连接失败、DNS 失败、超时统一归为不可达
            except httpx.RequestError:
                status = "unreachable"
            # 响应不是 JSON 或结构不符
            except (TypeError, ValueError, json.JSONDecodeError):
                status = "invalid_response"
            # 无论成功失败都写回缓存，故障期间不会反复打上游
            finally:
                self._health_status = status
                self._health_checked_at = monotonic()
            return status

    async def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = 1600,
    ) -> dict[str, Any]:
        if not self.configured:
            raise RuntimeError("LLM_API_KEY is not configured")
        payload: dict[str, Any] = {
            "model": self.config.llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        # 让上游直接返回 JSON 对象，减少解析失败与多余解释文字
        if self.config.llm_json_mode:
            payload["response_format"] = {"type": "json_object"}
        # 每次尝试都新建客户端：重试时不复用可能已损坏的连接
        async def request() -> httpx.Response:
            incr_event('llm_attempts', 'json')
            async with httpx.AsyncClient(
                base_url=self.config.llm_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {self.config.llm_api_key}"},
                timeout=self.config.llm_timeout_seconds,
                transport=self._transport,
                trust_env=False,  # 本机环境变量会干扰连接，直接忽略系统代理与证书设置
            ) as client:
                # raise_for_status 把 4xx/5xx 变成异常，由调用方按状态分类处理
                response = await client.post("/chat/completions", json=payload)
                response.raise_for_status()
                return response

        # 只有网络类错误会重试；业务错误在这里立即抛出
        response = await _with_retry(request)
        body = response.json()
        # 用量打点放在解析之前：即使后面的 JSON 解析失败也不漏计费
        record_usage(body.get('usage'))
        content = body["choices"][0]["message"]["content"]
        return self._parse_json(content)

    # 流式出字：首字延迟直接影响面试体验，因此单独一条链路
    async def stream_text(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 350,
    ) -> AsyncIterator[str]:
        if not self.configured:
            raise RuntimeError("LLM_API_KEY is not configured")
        payload = {
            "model": self.config.llm_model,
            "messages": [{"role": "system", "content": system_prompt}, *messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        # 读超时给足模型思考时间，建连超时保持短，避免连不上时长时间挂住
        timeout = httpx.Timeout(
            self.config.llm_timeout_seconds,
            connect=min(self.config.llm_connect_timeout_seconds, self.config.llm_timeout_seconds),
        )
        # 流式必须用 client.stream：普通 post 会把整段响应缓冲完才返回
        async with httpx.AsyncClient(
            base_url=self.config.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {self.config.llm_api_key}"},
            timeout=timeout,
            transport=self._transport,
            trust_env=False,
        ) as client:
            incr_event('llm_attempts', 'stream')
            # 用量通常在最后一个 chunk 才给，先占位、流结束统一打点
            usage = None
            async with client.stream("POST", "/chat/completions", json=payload) as response:
                response.raise_for_status()
                # SSE 逐行解析：非 data: 行是心跳或注释，直接跳过
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    # [DONE] 是结束标记而不是 JSON，不能送进解析器
                    if not raw or raw == "[DONE]":
                        continue
                    event = json.loads(raw)
                    # 有的供应商只在末尾 chunk 带 usage，抓到就记住
                    if isinstance(event.get('usage'), dict):
                        usage = event['usage']
                    choices = event.get("choices") or []
                    # 首帧只有 role、没有 delta.content：空片段不产出，避免空字幕
                    if choices:
                        text = (choices[0].get("delta") or {}).get("content")
                        if text:
                            yield text
            # 流结束后统一打点一次，不按 token 逐次计数
            record_usage(usage)

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        # 容错解析：真实上游会加代码块、前后说明文字，甚至整体再套一层字符串转义
        cleaned = content.strip()
        # Some compatible providers encode the JSON object as a JSON string.
        # Decode that envelope before looking for prose/Markdown wrappers.
        if cleaned.startswith('"'):
            envelope = json.loads(cleaned)
            if isinstance(envelope, str):
                cleaned = envelope.strip()
        # 优先剥离 Markdown 代码块，块内才是真正的 JSON
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.S)
        if fenced:
            cleaned = fenced.group(1)
        # 没有代码块时退化为抓取第一个 { 到最后一个 } 的片段
        if not cleaned.startswith("{"):
            match = re.search(r"\{.*\}", cleaned, re.S)
            if match:
                cleaned = match.group(0)
        try:
            parsed = json.loads(cleaned)
        # 个别供应商把整个对象再转义一层，这里只解一层，绝不修补被截断的 JSON
        except json.JSONDecodeError:
            if not re.match(r'^\{(?:\s|\\[nrt])*\\"', cleaned):
                raise
            # Decode exactly one extra escaping layer, preserving quoted words
            # and backslashes inside values. Never repair truncated JSON.
            envelope = '"' + cleaned.replace('\r', '\\r').replace('\n', '\\n').replace('\t', '\\t') + '"'
            parsed = json.loads(json.loads(envelope))
        # 只接受对象：拿到数组或标量说明模型跑偏，直接失败让上层降级
        if not isinstance(parsed, dict):
            raise ValueError("Expected a JSON object from the model")
        return parsed


# 模块级单例：健康状态缓存与配置在进程内共享，避免每次调用都重新探活
llm_gateway = LlmGateway()

