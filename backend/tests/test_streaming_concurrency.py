import asyncio
from uuid import uuid4

import httpx
import pytest

from app.main import app


@pytest.mark.asyncio
async def test_streaming_auth_does_not_exhaust_database_pool() -> None:
    """16 streams exceeded SQLite's 15-connection pool before function-scope auth."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            registered = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"stream-{uuid4().hex[:8]}@example.com",
                    "password": "InterviewLoop123!",
                    "displayName": "并发测试学员",
                    "consent": True,
                },
            )
            assert registered.status_code == 201
            token = registered.json()["data"]["accessToken"]
            headers = {"Authorization": f"Bearer {token}"}
            scenes = (await client.get("/api/v1/scenes", headers=headers)).json()["data"]

            async def complete_one_turn() -> httpx.Response:
                created = await client.post(
                    "/api/v1/training-sessions",
                    headers=headers,
                    json={"sceneId": scenes[0]["id"]},
                )
                assert created.status_code == 201
                session_id = created.json()["data"]["id"]
                return await client.post(
                    f"/api/v1/training-sessions/{session_id}/messages",
                    headers=headers,
                    json={"content": "我会先说明事实和影响，再提出明确的协作请求。"},
                    timeout=10,
                )

            responses = await asyncio.wait_for(
                asyncio.gather(*(complete_one_turn() for _ in range(16))),
                timeout=15,
            )

    assert all(response.status_code == 200 for response in responses)
    assert all("event: token" in response.text for response in responses)
    assert all("event: done" in response.text for response in responses)


@pytest.mark.asyncio
async def test_model_stream_releases_turn_connection_and_rejects_stale_write(monkeypatch):
    from sqlalchemy import update

    from app.db.base import session_factory
    from app.db.models import TrainingSession
    from app.features.training import service

    sessions = []

    def track_session():
        session = session_factory()
        sessions.append(session)
        return session

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            registered = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": f"stale-{uuid4().hex[:8]}@example.com",
                    "password": "InterviewLoop123!",
                    "displayName": "回归测试",
                    "consent": True,
                },
            )
            headers = {"Authorization": "Bearer " + registered.json()["data"]["accessToken"]}
            created = await client.post(
                "/api/v1/training-sessions", headers=headers, json={"sceneId": "scene-interview-03"}
            )
            session_id = created.json()["data"]["id"]
            observed = []

            async def stream(*args, **kwargs):
                observed.append(sessions[-1].in_transaction())
                async with session_factory() as other:
                    await other.execute(
                        update(TrainingSession)
                        .where(TrainingSession.id == session_id)
                        .values(current_round=2)
                    )
                    await other.commit()
                yield "迟到的追问"

            monkeypatch.setattr(service, "session_factory", track_session)
            monkeypatch.setattr(service.llm_gateway, "stream_text", stream)
            path = f"/api/v1/training-sessions/{session_id}"
            response = await client.post(
                path + "/messages", headers=headers, json={"content": "我负责接口设计。"}
            )
            assert observed == [False]
            assert "event: error" in response.text and "event: done" not in response.text
            saved = (await client.get(path, headers=headers)).json()["data"]
            assert saved["currentRound"] == 2
            assert all(message["content"] != "迟到的追问" for message in saved["messages"])
