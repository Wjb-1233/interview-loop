"""Bound provider work per process. Only one recovery probe may pass after cooldown."""

import asyncio
from contextlib import asynccontextmanager
from time import monotonic

import httpx

from app.core.metrics import incr_event


class ProviderBusy(RuntimeError):
    pass


class ModelGuard:
    def __init__(self, settings):
        self.slots = asyncio.Semaphore(settings.llm_max_concurrency)
        self.wait = settings.llm_queue_timeout_seconds
        self.limit = settings.llm_failure_threshold
        self.cooldown = settings.llm_cooldown_seconds
        self.failures = 0
        self.until = 0.0
        self.probing = False

    def check(self):
        if self.probing or monotonic() < self.until:
            incr_event("model_guard", "circuit_open")
            raise ProviderBusy("模型服务冷却中")

    @asynccontextmanager
    async def request(self):
        self.check()
        try:
            await asyncio.wait_for(self.slots.acquire(), timeout=self.wait)
        except TimeoutError as exc:
            incr_event("model_guard", "queue_timeout")
            raise ProviderBusy("模型请求排队超时") from exc
        probe = False
        try:
            self.check()
            probe = bool(self.until)
            self.probing = probe
            yield
        except (httpx.RequestError, httpx.HTTPStatusError) as exc:
            if (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code < 500
                and exc.response.status_code != 429
            ):
                raise
            self.failures += 1
            if self.failures >= self.limit:
                self.until = monotonic() + self.cooldown
                incr_event("model_guard", "tripped")
            raise
        else:
            if probe or not self.until:
                self.until = 0.0
                self.failures = 0
                if probe:
                    incr_event("model_guard", "recovered")
        finally:
            if probe:
                self.probing = False
            self.slots.release()
