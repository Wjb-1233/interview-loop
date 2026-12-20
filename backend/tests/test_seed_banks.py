import json

import pytest

from app.db.question_banks import load_question_banks
from app.db.seed import SCENES, _BANK_FILE


def test_all_presets_have_questions():
    banks = load_question_banks(_BANK_FILE, SCENES)
    assert set(banks) == {scene["id"] for scene in SCENES}
    assert all(banks.values())
    assert banks["scene-interview-03"]


@pytest.mark.parametrize(
    "body", [None, "{", "[]", "{}", '{"a":[]}', '{"a":[{}]}', '{"a":[{"text":"  "}]}']
)
def test_incomplete_banks_fail_before_seeding(tmp_path, body):
    path = tmp_path / "question-banks.json"
    if body is not None:
        path.write_text(body, encoding="utf-8")
    with pytest.raises(RuntimeError, match="预设"):
        load_question_banks(path, [{"id": "a"}])


def test_inline_questions_take_priority(tmp_path):
    path = tmp_path / "question-banks.json"
    path.write_text(json.dumps({"a": [{"text": "external"}]}), encoding="utf-8")
    questions = [{"text": "inline"}]
    assert load_question_banks(path, [{"id": "a", "question_bank": questions}]) == {"a": questions}
