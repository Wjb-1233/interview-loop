import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.infrastructure import model_guard


def guard():
    return model_guard.ModelGuard(
        SimpleNamespace(
            llm_max_concurrency=1,
            llm_queue_timeout_seconds=0.02,
            llm_failure_threshold=2,
            llm_cooldown_seconds=5,
        )
    )


async def test_queue_timeout_and_cancel_release_capacity():
    gate = guard()
    async with gate.request():
        with pytest.raises(model_guard.ProviderBusy):
            async with gate.request():
                pytest.fail("Exceeded concurrency limit")
    with pytest.raises(asyncio.CancelledError):
        async with gate.request():
            raise asyncio.CancelledError
    async with gate.request():
        assert gate.failures == 0


async def test_breaker_allows_only_one_probe_after_cooldown(monkeypatch):
    gate = guard()
    monkeypatch.setattr(model_guard, "monotonic", lambda: 10)
    for _ in range(2):
        with pytest.raises(httpx.ConnectTimeout):
            async with gate.request():
                raise httpx.ConnectTimeout("offline")
    with pytest.raises(model_guard.ProviderBusy):
        async with gate.request():
            pytest.fail("Should be cooling down")
    monkeypatch.setattr(model_guard, "monotonic", lambda: 16)
    async with gate.request():
        with pytest.raises(model_guard.ProviderBusy):
            gate.check()
    assert gate.failures == 0 and not gate.until
