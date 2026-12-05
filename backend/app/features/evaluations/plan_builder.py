"""Build and persist a plan from one report; preserve cumulative plan policy."""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import Course, Message, Scene, TrainingPlan, TrainingSession
from app.features.evaluations.schemas import EvaluationPayload
from app.features.plans.generation import fallback_plan, generate_plan


async def create_training_plan(
    session: AsyncSession,
    user_id: str,
    evaluation: EvaluationPayload,
    training: TrainingSession,
    user_messages: list[Message],
    *,
    allow_generation: bool = True,
    focus_override: str | None = None,
) -> str:
    # 维度键 -> 中文名，用于计划标题、课程检索与外部指定维度的反查。
    labels = {
        "logic": "内容与逻辑",
        "relevance": "贴合问题",
        "correctness": "信息完整",
        "concision": "表达干净",
    }
    # 取本次测评的四维分数，下面据此定位薄弱维度。
    score_values = evaluation.scores.model_dump()
    score_values.pop("appropriateness", None)  # 得体性已不再单独评分
    # 默认以分数最低的维度作为提升重点。
    weakest_key = min(score_values, key=score_values.get)
    # 调用方显式指定重点时以它为准，并反查回维度键。
    if focus_override:
        focus = focus_override
        # 中文名反查维度键，查不到就沿用刚刚的最低分维度。
        weakest_key = next((key for key, label in labels.items() if label == focus), weakest_key)
    else:
        # 有历史能力值时以能力值最低的维度为准，与场景推荐保持一致
        # 延迟导入，避免与个性化模块形成循环依赖。
        from app.features.plans.personalization import skill_snapshot

        # 历史能力快照：有数据时按累计能力值选薄弱项，而不是只看本场分数。
        snapshot = await skill_snapshot(session, user_id)
        # 快照为空说明是新用户，沿用本场最低分维度。
        if snapshot:
            # 能力值最低的维度才是真正需要练的。
            weakest_key = min(snapshot, key=snapshot.get)
        # 换成中文维度名，后续检索课程与生成计划都用它。
        focus = labels[weakest_key]
    # 取原场景，让计划沿用同一情境；缺失时后面兜底。
    original_scene = await session.get(Scene, training.scene_id)
    # 按维度取一门启用中的最早课程作为推荐微课。
    course = await session.scalar(
        select(Course)
        .where(Course.dimension == focus, Course.active.is_(True))
        .order_by(Course.created_at)
        .limit(1)
    )
    # 没有配置课程时用通用标题与通用要点兜底，保证计划一定可生成。
    course_title = course.title if course else f"{focus}沟通技巧"
    course_content = course.content if course else "结论先行；使用事实；明确下一步"
    # 允许生成时走模型；否则直接走规则兜底（模型不可用时的降级路径）。
    if allow_generation:
        # 把维度、分数、建议、学员原话与课程素材一起交给模型生成计划。
        draft = await generate_plan(
            focus=focus,
            scores=score_values,
            suggestions=evaluation.suggestions,
            user_lines=[message.content for message in user_messages],
            scene_title=original_scene.title if original_scene else "原场景",
            course_title=course_title,
            course_content=course_content,
        )
    # 降级分支：不调模型，用规则拼一份结构相同的计划。
    else:
        draft = fallback_plan(focus, course_title, course_content)
    # 微课内容按别名序列化，字段名与前端约定保持一致。
    lesson = draft.lesson.model_dump(by_alias=True)
    # 去掉标题里硬编码的“四步/三步”，避免与实际步骤数不一致。
    plan_title = draft.title.replace("四步", "").replace("三步", "").strip() or f"{focus}提升计划"
    # 固定两份本场任务：复盘原话证据 + 改写练习，都绑定本次会话。
    scene_tasks = [
        {"key": "session-review", "day": 1, "task": "查看原话证据和逐轮复盘，确认本场薄弱点", "actionType": "REPORT", "sourceSessionId": training.id, "completed": False},
        {"key": "rewrite", "day": 1, "task": "选一题，提交保留真实事实的改写并通过教练检查", "actionType": "REWRITE", "sourceSessionId": training.id, "completed": False},
    ]

    # 取该用户已有计划的最大序号，新计划递增排在其后。
    latest_sequence = await session.scalar(
        select(func.max(TrainingPlan.sequence)).where(TrainingPlan.user_id == user_id)
    )
    # 组装计划：本场任务 + 微课 + 复测，顺序即学员看到的执行顺序。
    plan = TrainingPlan(
        user_id=user_id,
        focus_dimension=focus,
        title=plan_title,
        # 序号递增，保证同一用户的计划顺序稳定。
        sequence=(latest_sequence or 0) + 1,
        tasks=scene_tasks + [
            {
                "key": "course",
                "day": 1,
                "task": f"学习微课与可选视频《{lesson['title']}》，学完再练",
                "actionType": "COURSE",
                "courseId": course.id if course else None,
                "sourceSessionId": training.id,
                "lesson": lesson,
                "completedSteps": [],
                "practiceAnswer": None,
                "practiceFeedback": None,
                "practicePassed": False,
                "practiceDegraded": False,
                "completed": False,
                "completedAt": None,
                "evidence": None,
            },
            {"key": "retest", "day": 2, "task": "按相同场景、方式和追问强度复测，对比四维变化", "actionType": "RETEST", "sceneId": training.scene_id, "sourceSessionId": training.id, "channel": training.channel or "TEXT", "depth": training.depth or "STANDARD", "completed": False},
        ],
    )
    # 先入库并 flush 拿到 plan.id，再处理归档，二者在同一事务内。
    session.add(plan)
    # flush 只发 SQL 不提交，此时 plan.id 已可用，但仍可整体回滚。
    await session.flush()

    # 未完成的计划保留，但最多同时进行 3 份；更早的自动归档，历史仍可查看
    # 查该用户当前进行中的计划，按序号倒序，最新在前。
    active_plans = list(
        (
            await session.scalars(
                select(TrainingPlan)
                .where(TrainingPlan.user_id == user_id, TrainingPlan.status == "ACTIVE")
                .order_by(TrainingPlan.sequence.desc())
            )
        ).all()
    )
    # 并发上限：只保留最新 3 份进行中，更早的自动归档。
    for stale in active_plans[3:]:
        # 归档而非删除，历史计划仍可查看。
        stale.status = "ARCHIVED"
    # 统一提交：新建计划与归档在同一事务边界内一起生效。
    await session.commit()
    return plan.id

