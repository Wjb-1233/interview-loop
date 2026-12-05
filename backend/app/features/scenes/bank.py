"""题库的版本化格式：导出/导入 YAML。

结构：

version: 1
exportedAt: 2026-11-03T...
scenes:
  - id: scene-interview-01
    category: HR 初面
    title: ...
    difficulty: 中级
    roleName: 招聘 HR
    background: ...
    goal: ...
    openingLine: ...
    tags: [标签]
    questions:
      - text: ...
        dimension: 贴合问题
        difficulty: 中级
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.db.models import Scene
from app.features.scenes.taxonomy import normalize_bank

# 导出格式版本号，导入端据此判断兼容性
BANK_VERSION = 1
# 合法维度白名单，导入时越界值一律置空
DIMENSIONS = {"内容与逻辑", "信息完整", "表达干净", "贴合问题"}
# 合法难度白名单，非法值回落到「中级」
DIFFICULTIES = {"入门", "中级", "进阶"}


# 把 ORM 场景转成导出用的 camelCase 结构
def scene_to_dict(scene: Scene) -> dict:
    return {
        "id": scene.id,
        "category": scene.category,
        "title": scene.title,
        "difficulty": scene.difficulty,
        "roleName": scene.role_name,
        "background": scene.background,
        "goal": scene.goal,
        "openingLine": scene.opening_line,
        # tags 可能为 None，转成列表避免导出空值
        "tags": list(scene.tags or []),
        # 题库先归一化，兼容历史字符串格式
        "questions": [
            {
                "text": item["text"],
                "dimension": item.get("dimension"),
                "difficulty": item.get("difficulty"),
            }
            for item in normalize_bank(scene.question_bank)
        ],
    }


# 打包成带版本、导出时间与条数的整体文件
def build_bank(scenes: list[Scene]) -> dict:
    return {
        "version": BANK_VERSION,
        # 用 UTC ISO 时间戳，方便跨时区核对导入批次
        "exportedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(scenes),
        "scenes": [scene_to_dict(scene) for scene in scenes],
    }


def validate_scene(raw: dict) -> tuple[dict | None, list[str]]:
    """校验导入条目，返回 (规整后的场景, 问题列表)。"""
    # 收集可读的跳过原因，随结果一起返回给管理员
    problems: list[str] = []
    # 标题是唯一硬性必填项，缺失直接放弃整条
    title = str(raw.get("title") or "").strip()
    if not title:
        return None, ["缺少 title"]
    # 分类缺失同样跳过，否则导入后无法归类
    category = str(raw.get("category") or "").strip()
    if not category:
        problems.append(f"{title} 缺少 category，已跳过")
        return None, problems

    # 难度非法时静默回落「中级」，不阻断整批导入
    difficulty = str(raw.get("difficulty") or "中级").strip()
    if difficulty not in DIFFICULTIES:
        difficulty = "中级"

    # 逐条清洗：非字符串非对象、空文本一律丢弃
    questions = []
    for item in raw.get("questions") or []:
        if isinstance(item, str):
            text = item.strip()
            dimension = None
        elif isinstance(item, dict):
            text = str(item.get("text") or "").strip()
            dimension = item.get("dimension")
        else:
            continue
        if not text:
            continue
        # 问题截断到 120 字，维度不在白名单就置空
        questions.append(
            {
                "text": text[:120],
                "dimension": dimension if dimension in DIMENSIONS else None,
                "difficulty": difficulty,
            }
        )
    # 没有可用问题的场景不导入，避免空壳场景
    if len(questions) < 1:
        problems.append(f"{title} 没有可用问题，已跳过")
        return None, problems

    # 字段统一截断长度，防止超长内容撑破展示
    return {
        "id": str(raw.get("id") or "").strip() or None,
        "category": category,
        "title": title[:100],
        "difficulty": difficulty,
        "role_name": str(raw.get("roleName") or "招聘 HR")[:80],
        "background": str(raw.get("background") or "")[:300],
        "goal": str(raw.get("goal") or "")[:120],
        "opening_line": str(raw.get("openingLine") or "")[:120],
        # 标签最多 3 个、每个 12 字，控制展示密度
        "tags": [str(tag)[:12] for tag in (raw.get("tags") or [])][:3],
        "question_bank": questions,
    }, problems
