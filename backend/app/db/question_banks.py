"""Validate all preset questions before the first database write."""

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.features.scenes.schemas import QuestionItem

_questions = TypeAdapter(list[QuestionItem])


def load_question_banks(
    path: Path, scenes: Iterable[Mapping[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    try:
        external = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"无法读取预设题库 {path}: {exc}") from exc
    if not isinstance(external, dict):
        raise RuntimeError(f"预设题库必须是场景 ID 到题目列表的映射: {path}")

    result = {}
    for scene in scenes:
        key = scene["id"]
        if key in result:
            raise RuntimeError(f"预设场景 ID 重复: {key}")
        items = scene.get("question_bank") or external.get(key)
        if not items:
            raise RuntimeError(f"预设场景缺少题目: {key}")
        try:
            questions = _questions.validate_python(items)
        except ValidationError as exc:
            raise RuntimeError(f"预设题目格式错误: {key}") from exc
        if any(not item.text.strip() for item in questions):
            raise RuntimeError(f"预设题目为空: {key}")
        result[key] = items
    return result
