import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import monotonic
from typing import Any

import httpx

from app.core.config import Settings, settings
from app.core.metrics import incr_event, observe_first_token
from app.infrastructure.model_guard import ModelGuard


def record_usage(usage) -> None:
    """Only provider-reported tokens; unavailable usage is not zero cost."""
    if not isinstance(usage, dict):
        incr_event('llm_usage', 'unreported')
        return
    reported = False
    for field, label in [('prompt_tokens', 'input'), ('completion_tokens', 'output')]:
        value = usage.get(field)
        if type(value) is int and value >= 0:
            incr_event('llm_tokens', label, value)
            reported = True
    incr_event('llm_usage', 'reported' if reported else 'unreported')


async def _with_retry(call, *, attempts: int = 3, base_delay: float = 0.6):
    """网络抖动重试：只对连接类错误与超时重试。"""
    last_error = None
    for index in range(attempts):
        try:
            return await call()
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            last_error = exc
            if index < attempts - 1:
                await asyncio.sleep(base_delay * (index + 1))
    raise last_error


class LlmGateway:
    def __init__(
        self,
        config: Settings = settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._guard = ModelGuard(config)
        self._transport = transport
        self._pool: httpx.AsyncClient | None = None
        self._health_lock = asyncio.Lock()
        self._health_status = "unconfigured" if not self.configured else "unknown"
        self._health_checked_at = 0.0

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.config.llm_base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {self.config.llm_api_key}"},
            timeout=httpx.Timeout(
                self.config.llm_timeout_seconds,
                connect=min(self.config.llm_connect_timeout_seconds, self.config.llm_timeout_seconds),
            ),
            transport=self._transport,
            trust_env=False,
        )

    @asynccontextmanager
    async def connection_pool(self) -> AsyncIterator[None]:
        """Own one connection pool for the ASGI application's lifetime."""
        if not self.config.llm_api_key:
            yield
            return
        async with self._new_client() as client:
            self._pool = client
            try:
                yield
            finally:
                self._pool = None

    @asynccontextmanager
    async def _client(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._pool is not None:
            yield self._pool
        else:
            # CLI tools and isolated tests run outside the ASGI lifespan.
            async with self._new_client() as client:
                yield client

    @property
    def configured(self) -> bool:
        return bool(self.config.llm_api_key)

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

        async with self._health_lock:
            now = monotonic()
            if (
                not force
                and self._health_checked_at
                and now - self._health_checked_at < self.config.llm_healthcheck_ttl_seconds
            ):
                return self._health_status

            status = "error"
            try:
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
                timeout = httpx.Timeout(
                    self.config.llm_healthcheck_timeout_seconds,
                    connect=min(self.config.llm_connect_timeout_seconds, self.config.llm_healthcheck_timeout_seconds),
                )
                async with self._client() as client:
                    response = await client.post("/chat/completions", json=payload, timeout=timeout)
                    response.raise_for_status()
                choices = response.json().get("choices")
                status = "ok" if isinstance(choices, list) and choices else "invalid_response"
            except httpx.HTTPStatusError as exc:
                status = "auth_error" if exc.response.status_code in (401, 403) else "upstream_error"
            except httpx.RequestError:
                status = "unreachable"
            except (TypeError, ValueError, json.JSONDecodeError):
                status = "invalid_response"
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
        retry: bool = True,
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
        if self.config.llm_json_mode:
            payload["response_format"] = {"type": "json_object"}
        async def request() -> httpx.Response:
            async with self._guard.request(), self._client() as client:
                incr_event('llm_attempts', 'json')
                response = await client.post("/chat/completions", json=payload)
                response.raise_for_status()
                return response

        response = await _with_retry(request) if retry else await request()
        body = response.json()
        record_usage(body.get('usage'))
        content = body["choices"][0]["message"]["content"]
        return self._parse_json(content)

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
        async with self._guard.request(), self._client() as client:
            started = monotonic()
            first = True
            incr_event('llm_attempts', 'stream')
            usage = None
            async with client.stream("POST", "/chat/completions", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw or raw == "[DONE]":
                        continue
                    event = json.loads(raw)
                    if isinstance(event.get('usage'), dict):
                        usage = event['usage']
                    choices = event.get("choices") or []
                    if choices:
                        text = (choices[0].get("delta") or {}).get("content")
                        if text:
                            if first:
                                observe_first_token(monotonic() - started)
                                first = False
                            yield text
            record_usage(usage)

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        cleaned = content.strip()
        # Some compatible providers encode the JSON object as a JSON string.
        # Decode that envelope before looking for prose/Markdown wrappers.
        if cleaned.startswith('"'):
            envelope = json.loads(cleaned)
            if isinstance(envelope, str):
                cleaned = envelope.strip()
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.S)
        if fenced:
            cleaned = fenced.group(1)
        if not cleaned.startswith("{"):
            match = re.search(r"\{.*\}", cleaned, re.S)
            if match:
                cleaned = match.group(0)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            if not re.match(r'^\{(?:\s|\\[nrt])*\\"', cleaned):
                raise
            # Decode exactly one extra escaping layer, preserving quoted words
            # and backslashes inside values. Never repair truncated JSON.
            envelope = '"' + cleaned.replace('\r', '\\r').replace('\n', '\\n').replace('\t', '\\t') + '"'
            parsed = json.loads(json.loads(envelope))
        if not isinstance(parsed, dict):
            raise ValueError("Expected a JSON object from the model")
        return parsed


llm_gateway = LlmGateway()

