"""我的场景：学员自建私有场景的创建、编辑、删除与查询。"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, not_found
from app.db.models import Scene, TrainingSession
from app.features.scenes.schemas import SceneView
from app.features.scenes.service import _with_competency

CATEGORIES = {
    "HR 初面",
    "技术一面",
    "技术二面/复面",
    "交叉面/总监面",
    "HRBP/HR 终面",
    "大老板/高管终面",
    "基础能力提升",
    "自定义",
}
DIFFICULTIES = {"入门", "中级", "进阶"}
DIMENSIONS = {"内容与逻辑", "贴合问题", "信息完整", "表达干净"}
MAX_SCENES = 50
# 只保留汉字、字母与数字，标点全部忽略后再比相似度
PUNCT = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]")


# 去掉标点后算相似度，避免标点差异把重复问题判成不同
def _similar(left: str, right: str) -> float:
    a, b = PUNCT.sub("", left), PUNCT.sub("", right)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


# 清洗自建题库：校验长度、去重、兜底维度与难度
def _clean_questions(raw: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    # 逐题校验，任一题长度越界直接整单拒绝
    for item in raw:
        text = str(item.get("text") or "").strip()
        # 长度约束来自模板渲染与单场训练时长
        if len(text) < 2 or len(text) > 120:
            raise AppError(422, "QUESTION_INVALID", "每道问题需要在 2–120 字之间")
        # 相似度超过 0.85 视为重复题，静默丢弃而不是报错
        if any(_similar(text, existing["text"]) > 0.85 for existing in cleaned):
            continue
        # 非法维度与难度置空，由评分环节走默认值
        dimension = item.get("dimension") or None
        difficulty = item.get("difficulty") or None
        if dimension and dimension not in DIMENSIONS:
            dimension = None
        if difficulty and difficulty not in DIFFICULTIES:
            difficulty = None
        cleaned.append({"text": text, "dimension": dimension, "difficulty": difficulty})
    # 至少两题才构成一场面试
    if len(cleaned) < 2:
        raise AppError(422, "QUESTIONS_TOO_FEW", "一场面试至少要有两个不同的问题")
    # 最多 8 题，避免单场训练过长
    if len(cleaned) > 8:
        raise AppError(422, "QUESTIONS_TOO_MANY", "最多 8 个问题，太多会让单场训练过长")
    return cleaned


# 把请求体规整成落库字段，非法枚举值回落默认值
def _payload_fields(body) -> dict:
    # 分类不在白名单时统一归到「自定义」
    category = body.category if body.category in CATEGORIES else "自定义"
    difficulty = body.difficulty if body.difficulty in DIFFICULTIES else "中级"
    # 背景与目标先取原始值，太短时再补默认文案
    background = (body.background or "").strip()
    goal = (body.goal or "").strip()
    # 背景太短时用岗位与行业自动补一句，保证开场有上下文
    if len(background) < 20:
        background = f"你正在应聘{body.position}（{body.industry}），这场是{category}。"
    # 考察目标同理，给一个通用说法
    if len(goal) < 10:
        goal = f"围绕{body.position}的核心要求做一次完整表达。"
    # 题库清洗失败会抛 422，整个创建/编辑请求一起失败
    questions = _clean_questions(body.questions)
    return {
        "category": category,
        "title": body.title.strip(),
        "industry": body.industry.strip(),
        "position": body.position.strip(),
        "role_name": body.role_name.strip(),
        "difficulty": difficulty,
        # 各字段按上限截断，防止超长内容影响前端渲染
        "background": background[:500],
        "goal": goal[:300],
        "opening_line": (body.opening_line or "").strip()[:200],
        "question_bank": questions,
        "competency": (body.competency or "").strip()[:30] or None,
        "tags": [item.strip()[:20] for item in (body.tags or []) if item.strip()][:6],
    }


# 新建私有场景：先校验数量上限与重名，再落库
async def create_scene(session: AsyncSession, user_id: str, body) -> SceneView:
    existing = (
        await session.scalars(
            select(Scene).where(Scene.owner_id == user_id, Scene.active.is_(True))
        )
    ).all()
    # 数量上限防滥用，提示语同时给出下一步动作
    if len(existing) >= MAX_SCENES:
        raise AppError(422, "SCENE_LIMIT", f"自建场景最多 {MAX_SCENES} 个，请先删除不再使用的")
    # 重名只比对本人启用中的场景
    if any(item.title == body.title.strip() for item in existing):
        raise AppError(422, "SCENE_TITLE_DUPLICATE", "你已经有一个同名场景了，换个标题或直接编辑它")

    # 先规整字段，开场白单独取出来以便生成默认值
    fields = _payload_fields(body)
    # 没填开场白就按角色与面试阶段拼一句
    opening = fields.pop("opening_line") or f"你好，我是{fields['role_name']}，今天这场是{fields['category']}。"
    # 自建场景固定 private + user 来源，只有 owner 可见
    scene = Scene(
        owner_id=user_id,
        visibility="private",
        source="user",
        active=True,
        opening_line=opening,
        **fields,
    )
    # 提交后可拿到 id 与时间戳，直接返回视图
    session.add(scene)
    await session.commit()
    return SceneView.model_validate(_with_competency(scene))


# 我的场景列表：只取本人、启用中的，按创建时间倒序
async def list_my_scenes(session: AsyncSession, user_id: str) -> list[SceneView]:
    scenes = (
        await session.scalars(
            select(Scene)
            .where(Scene.owner_id == user_id, Scene.active.is_(True))
            .order_by(Scene.created_at.desc())
        )
    ).all()
    return [SceneView.model_validate(_with_competency(scene)) for scene in scenes]


# 取本人场景的统一入口：非本人或已删除一律 404
async def _own_scene(session: AsyncSession, user_id: str, scene_id: str) -> Scene:
    # 按主键取，再逐条校验归属与启用状态
    scene = await session.get(Scene, scene_id)
    if scene is None or scene.owner_id != user_id or not scene.active:
        raise not_found("场景")
    return scene


# 编辑场景：先确认归属，再用新字段整体覆盖
async def update_scene(session: AsyncSession, user_id: str, scene_id: str, body) -> SceneView:
    scene = await _own_scene(session, user_id, scene_id)
    fields = _payload_fields(body)
    # 全量覆盖可编辑字段，允许把可选字段改回空
    for key, value in fields.items():
        setattr(scene, key, value)
    # 开场白被清空时补默认值，避免面试页没有开场
    if not scene.opening_line:
        scene.opening_line = f"你好，我是{scene.role_name}，今天这场是{scene.category}。"
    await session.commit()
    return SceneView.model_validate(_with_competency(scene))


# 删除场景：有训练记录时只能软删除，保留历史与外键
async def delete_scene(session: AsyncSession, user_id: str, scene_id: str) -> None:
    scene = await _own_scene(session, user_id, scene_id)
    # 探测是否已有训练会话引用该场景（当前统一走软删除）
    used = await session.scalar(
        select(TrainingSession.id).where(TrainingSession.scene_id == scene_id).limit(1)
    )
    # 已有训练记录时软删除，保留历史与会话外键
    scene.active = False
    await session.commit()
    return None


# 用量统计：返回已用数量与上限，供前端展示剩余额度
async def scene_usage(session: AsyncSession, user_id: str) -> dict:
    rows = (
        await session.scalars(
            select(Scene).where(Scene.owner_id == user_id, Scene.active.is_(True))
        )
    ).all()
    return {"count": len(rows), "limit": MAX_SCENES}
