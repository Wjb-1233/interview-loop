from tests.support.factories import client, register


def prepare(client, headers, depth: str = 'STANDARD') -> dict:
    response = client.post('/api/v1/training-sessions/prepare', headers=headers, data={'sceneId': 'scene-interview-03', 'depth': depth})
    assert response.status_code == 201
    return response.json()['data']


def test_depth_can_change_before_first_answer(client):
    headers = register(client)
    prepared = prepare(client, headers)

    updated = client.patch(f"/api/v1/training-sessions/{prepared['id']}/depth", headers=headers, json={'depth': 'PRESSURE'})

    assert updated.status_code == 200
    assert updated.json()['data']['depth'] == 'PRESSURE'
    assert client.get(f"/api/v1/training-sessions/{prepared['id']}", headers=headers).json()['data']['depth'] == 'PRESSURE'


def test_depth_is_locked_after_first_answer(client):
    headers = register(client)
    prepared = prepare(client, headers)
    assert client.post(f"/api/v1/training-sessions/{prepared['id']}/messages", headers=headers, json={'content': '我先做个自我介绍，讲一下最近的接口开发经历。'}).status_code == 200

    locked = client.patch(f"/api/v1/training-sessions/{prepared['id']}/depth", headers=headers, json={'depth': 'THREE_LAYER'})

    assert locked.status_code == 409
    assert locked.json()['title'] == 'TRAINING_CONDITIONS_LOCKED'


def test_depth_update_rejects_unknown_value_and_other_users(client):
    headers = register(client)
    prepared = prepare(client, headers)

    assert client.patch(f"/api/v1/training-sessions/{prepared['id']}/depth", headers=headers, json={'depth': 'DEEPEST'}).status_code == 422
    assert client.patch(f"/api/v1/training-sessions/{prepared['id']}/depth", headers=register(client), json={'depth': 'PRESSURE'}).status_code == 404
    assert client.get(f"/api/v1/training-sessions/{prepared['id']}", headers=headers).json()['data']['depth'] == 'STANDARD'
