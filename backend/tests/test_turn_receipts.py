from uuid import uuid4

from tests.support.factories import client, register


def test_replay_has_no_duplicate_answer_and_cannot_cross_users(client):
    headers = register(client)
    created = client.post(
        "/api/v1/training-sessions", headers=headers, json={"sceneId": "scene-interview-03"}
    )
    path = "/api/v1/training-sessions/" + created.json()["data"]["id"]
    key = {"Idempotency-Key": str(uuid4())}

    def send(auth, text="我负责设计订单接口。"):
        return client.post(path + "/messages/complete", headers=auth | key, json={"content": text})

    original = send(headers)
    assert original.status_code == 200
    assert send(headers).json()["data"] == original.json()["data"]
    assert send(headers, "另一份答案").status_code == 409
    assert send(register(client)).status_code == 404
    assert client.get(path, headers=headers).json()["data"]["currentRound"] == 1
    assert client.delete(path, headers=headers).status_code == 204
    assert send(headers).status_code == 404
