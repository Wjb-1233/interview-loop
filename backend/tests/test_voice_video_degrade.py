"""录像上传的降级行为：镜头指标失败不能拖垮整场报告。"""
import json

from tests.support.factories import client, register


def test_vision_failure_keeps_report_and_marks_delivery(client, monkeypatch):
    headers = register(client)
    prepared = client.post(
        '/api/v1/training-sessions/prepare', headers=headers,
        data={'sceneId': 'scene-interview-03', 'channel': 'VIDEO', 'depth': 'STANDARD'},
    ).json()['data']

    import app.features.video.metrics as metrics

    def boom(_path):
        raise RuntimeError('mediapipe missing')

    monkeypatch.setattr(metrics, 'analyze_video', boom)
    turns = json.dumps([{'question': '请做个自我介绍', 'answer': '后端三年。'}])
    response = client.post(
        '/api/v1/voice/sessions', headers=headers,
        data={'sceneId': 'scene-interview-03', 'preparedSessionId': prepared['id'], 'turns': turns,
              'engine': 'doubao', 'channelHint': 'VIDEO', 'durationSeconds': '60'},
        files={'video': ('room.webm', b'not-a-real-webm', 'video/webm')},
    )

    assert response.status_code == 201, response.text
    assert response.json()['data']['delivery']['vision'] == {'available': False}
