import csv
from datetime import datetime, timedelta, timezone
from io import StringIO
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, not_found
from app.core.responses import ok
from app.core.security import AdminUser, hash_password
from app.db.base import get_session
from app.db.models import (
    AuditLog,
    ModelUsageDaily,
    PasswordResetRequest,
    Course,
    Evaluation,
    RefreshToken,
    Scene,
    TrainingSession,
    User,
)
from app.features.account.deletion import purge_user_rows
from app.features.admin.schemas import CourseAdminInput, SceneAdminInput, UserAdminUpdate
from app.features.scenes.taxonomy import normalize_bank

DEFAULT_RESET_PASSWORD = "123456789"

# 自动化测试与验收脚本注册账号时使用的邮箱前缀
TEST_EMAIL_PREFIXES = (
    "simli-", "imm-", "e2e-", "a11y-", "hint-", "nav-", "probe-", "repro-",
    "self-review-", "api-", "bench-", "load-", "test-",
    "bank-", "group-", "resume-", "coding-", "smoke-", "latency-", "en-", "py-",
    "seg-", "jdcheck-", "room-", "jd-", "vs-", "vt-", "pv2-", "pv-", "v2-",
    "loop2-", "loop-",
)
DEMO_EMAILS = {"student@example.com", "admin@example.com"}

router = APIRouter(prefix="/admin", tags=["后台管理"])
DbSession = Annotated[AsyncSession, Depends(get_session)]


@router.get("/overview")
async def overview(_: AdminUser, session: DbSession) -> dict:
    # 通用计数闭包：scalar 可能返回 None，统一转 int 归零
    async def count(model: type) -> int:
        return int((await session.scalar(select(func.count()).select_from(model))) or 0)

    # 全平台综合分均值，无评分时为 None，输出时归零
    average = await session.scalar(select(func.avg(Evaluation.overall_score)))
    return ok({
        "users": int((await session.scalar(
            select(func.count()).select_from(User).where(User.role == "STUDENT")
        )) or 0),
        "activeUsers": int((await session.scalar(
            select(func.count()).select_from(User).where(User.active.is_(True), User.role == "STUDENT")
        )) or 0),
        "scenes": await count(Scene),
        "activeScenes": int((await session.scalar(select(func.count()).select_from(Scene).where(Scene.active.is_(True)))) or 0),
        "courses": await count(Course),
        "activeCourses": int((await session.scalar(select(func.count()).select_from(Course).where(Course.active.is_(True)))) or 0),
        # 0 轮的占位会话（进房间时 prepare 建的）不算训练场次，否则看板会虚高
        "sessions": int((await session.scalar(
            select(func.count()).select_from(TrainingSession).where(
                or_(TrainingSession.status != "ACTIVE", TrainingSession.current_round > 0)
            )
        )) or 0),
        "averageScore": round(float(average or 0), 1),
    })


@router.get("/users")
async def users(
    _: AdminUser,
    session: DbSession,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    q: str | None = None,
) -> dict:
    # 默认按注册时间倒序，管理台新账号优先展示
    statement = select(User).order_by(User.created_at.desc())
    if q and q.strip():
        term = f"%{q.strip().lower()}%"
        # 关键词同时模糊匹配邮箱与昵称，两边统一转小写保证大小写不敏感
        statement = statement.where(func.lower(User.email).like(term) | func.lower(User.display_name).like(term))
    # 分页下推到数据库，避免把全量用户拉进内存
    rows = (await session.scalars(statement.offset(page * size).limit(size))).all()
    return ok([{
        "id": item.id, "email": item.email, "displayName": item.display_name,
        "role": item.role, "active": item.active, "bio": item.bio,
        "createdAt": item.created_at.isoformat(),
    } for item in rows])


@router.post("/users/cleanup-test")
async def cleanup_test_users(body: dict, _: AdminUser, session: DbSession) -> dict:
    """按邮箱前缀清理测试脚本留下的账号：dryRun 只统计，正式执行会连同会话与报告一起删除。"""
    # 缺省按 dryRun 处理：先看命中数量再决定是否真删，防止误删生产账号
    dry_run = bool(body.get("dryRun", True))
    rows = (await session.scalars(select(User).where(User.role != "ADMIN"))).all()
    # 只清理非管理员的测试前缀账号，演示账号即使命中前缀也排除
    targets = [
        item for item in rows
        if item.email.lower().startswith(TEST_EMAIL_PREFIXES) and item.email not in DEMO_EMAILS
    ]
    # 演练模式只回数量与样例，不触碰任何行
    if dry_run:
        return ok({"count": len(targets), "sample": [item.email for item in targets[:5]]})

    deleted = 0
    # 循环内只累积挂起操作，末尾统一提交：中途失败整体回滚，不留下半删账号
    for user in targets:
        session_ids = list((await session.scalars(
            select(TrainingSession.id).where(TrainingSession.user_id == user.id)
        )).all())
        await purge_user_rows(session, user, session_ids)
        await session.delete(user)
        deleted += 1
    # 全部清理完再一次性提交，保证事务原子性
    await session.commit()
    return ok({"count": deleted})


@router.post("/users/{user_id}/reset-password")
async def reset_password(user_id: str, _: AdminUser, session: DbSession) -> dict:
    # 重置为固定临时口令；仅限普通学员，管理员须本人到个人资料页修改
    user = await session.get(User, user_id)
    if user is None:
        raise not_found("用户")
    if user.role == "ADMIN":
        raise AppError(422, "CANNOT_RESET_ADMIN", "管理员密码请在本人的个人资料页修改")
    temporary = DEFAULT_RESET_PASSWORD
    user.password_hash = hash_password(temporary)
    # 改密后吊销全部 refresh token，逼旧会话立即下线，避免旧凭证继续可用
    await session.execute(
        RefreshToken.__table__.delete().where(RefreshToken.user_id == user.id)
    )
    await session.commit()
    return ok({"temporaryPassword": temporary})


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserAdminUpdate, admin: AdminUser, session: DbSession) -> dict:
    user = await session.get(User, user_id)
    if user is None:
        raise not_found("用户")
    # 只取显式提交的字段，未传的字段保持原值，避免误清空
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise AppError(422, "EMPTY_UPDATE", "请至少提交一个要修改的字段")
    # 禁止管理员停用自己，否则可能把自己锁在后台之外
    if user.id == admin.id and changes.get("active") is False:
        raise AppError(422, "CANNOT_DISABLE_SELF", "不能停用当前管理员账号")
    # 最后一名启用管理员不可停用：先统计再判断，并发下仍存在极小窗口
    if user.role == "ADMIN" and changes.get("active") is False:
        admins = await session.scalar(select(func.count()).select_from(User).where(User.role == "ADMIN", User.active.is_(True)))
        if admins <= 1:
            raise AppError(422, "LAST_ADMIN", "系统至少需要保留一个启用的管理员")
    for key, value in changes.items():
        setattr(user, key, value)
    # 停用即刻吊销 refresh token，让已签发凭证随账号一起失效
    if changes.get("active") is False:
        await session.execute(
            RefreshToken.__table__.delete().where(RefreshToken.user_id == user.id)
        )
    await session.commit()
    return ok({"id": user.id, "role": user.role, "active": user.active})


async def scene_coverage_stats(session: DbSession) -> dict[str, tuple[int, int]]:
    # 一次拉全量 (场景, 已覆盖题数) 在内存聚合，避免按场景逐条查询造成 N+1
    rows = (
        await session.execute(
            select(TrainingSession.scene_id, TrainingSession.covered_count)
        )
    ).all()
    # 结果为 (总场次, 有覆盖的场次)；covered 为空按 0 处理
    stats: dict[str, tuple[int, int]] = {}
    for scene_id, covered in rows:
        total, with_cover = stats.get(scene_id, (0, 0))
        stats[scene_id] = (total + 1, with_cover + (1 if (covered or 0) > 0 else 0))
    return stats


@router.get("/scenes")
async def scenes(_: AdminUser, session: DbSession) -> dict:
    rows = (await session.scalars(select(Scene).order_by(Scene.created_at.desc()))).all()
    stats = await scene_coverage_stats(session)
    return ok([{
        "id": item.id, "category": item.category, "title": item.title,
        "industry": item.industry, "position": item.position, "roleName": item.role_name,
        "difficulty": item.difficulty, "background": item.background, "goal": item.goal,
        "tags": item.tags, "openingLine": item.opening_line,
        "coreIdea": item.core_idea or "", "questionBank": normalize_bank(item.question_bank), "active": item.active,
        "sessionCount": stats.get(item.id, (0, 0))[0],
        "coveredSessionCount": stats.get(item.id, (0, 0))[1],
    } for item in rows])


@router.post("/scenes", status_code=201)
async def create_scene(body: SceneAdminInput, _: AdminUser, session: DbSession) -> dict:
    payload = body.model_dump()
    # 题库按别名序列化成纯 dict 落库，exclude_none 去掉未填字段
    payload["question_bank"] = [item.model_dump(by_alias=True, exclude_none=True) for item in body.question_bank]
    scene = Scene(**payload)
    session.add(scene)
    await session.commit()
    return ok({"id": scene.id})


@router.patch("/scenes/{scene_id}")
async def update_scene(scene_id: str, body: SceneAdminInput, _: AdminUser, session: DbSession) -> dict:
    scene = await session.get(Scene, scene_id)
    if scene is None:
        raise not_found("面试场景")
    payload = body.model_dump()
    payload["question_bank"] = [item.model_dump(by_alias=True, exclude_none=True) for item in body.question_bank]
    for key, value in payload.items():
        setattr(scene, key, value)
    await session.commit()
    return ok({"id": scene.id, "active": scene.active})


@router.delete("/scenes/{scene_id}")
async def deactivate_scene(scene_id: str, _: AdminUser, session: DbSession) -> dict:
    scene = await session.get(Scene, scene_id)
    if scene is None:
        raise not_found("面试场景")
    # 软删除：只置 active=False，保留历史会话对场景的引用
    scene.active = False
    await session.commit()
    return ok({"id": scene.id, "active": False})


@router.get("/courses")
async def courses(_: AdminUser, session: DbSession) -> dict:
    rows = (await session.scalars(select(Course).order_by(Course.created_at.desc()))).all()
    return ok([{
        "id": item.id, "title": item.title, "dimension": item.dimension,
        "minutes": item.minutes, "description": item.description,
        "content": item.content, "active": item.active,
    } for item in rows])


@router.post("/courses", status_code=201)
async def create_course(body: CourseAdminInput, _: AdminUser, session: DbSession) -> dict:
    course = Course(**body.model_dump())
    session.add(course)
    await session.commit()
    return ok({"id": course.id})


@router.patch("/courses/{course_id}")
async def update_course(course_id: str, body: CourseAdminInput, _: AdminUser, session: DbSession) -> dict:
    course = await session.get(Course, course_id)
    if course is None:
        raise not_found("微课")
    for key, value in body.model_dump().items():
        setattr(course, key, value)
    await session.commit()
    return ok({"id": course.id, "active": course.active})


@router.get("/sessions")
async def sessions(
    _: AdminUser, session: DbSession,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: str | None = None,
) -> dict:
    # 一次 join 场景/用户/评分，避免逐行回查；评分可能尚未生成，用外连接保留会话
    statement = select(TrainingSession, Scene, User, Evaluation).join(Scene, Scene.id == TrainingSession.scene_id).join(User, User.id == TrainingSession.user_id).outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id)
    # 只接受白名单状态值，非法参数忽略而非报错，避免脏参数打断列表
    if status in {"ACTIVE", "FINISHED"}:
        statement = statement.where(TrainingSession.status == status)
    rows = (await session.execute(statement.order_by(TrainingSession.started_at.desc()).offset(page * size).limit(size))).all()
    return ok([{
        "id": training.id, "userId": user.id, "sceneTitle": scene.title, "userName": user.display_name,
        "email": user.email, "status": training.status, "rounds": training.current_round,
        "startedAt": training.started_at.isoformat(),
        "overallScore": evaluation.overall_score if evaluation else None,
    } for training, scene, user, evaluation in rows])


@router.get("/reports/export")
async def export_reports(_: AdminUser, session: DbSession) -> StreamingResponse:
    # 导出上限 5000 行，防止一次性把全库拉进内存
    rows = (await session.execute(
        select(TrainingSession, Scene, User, Evaluation)
        .join(Scene, Scene.id == TrainingSession.scene_id)
        .join(User, User.id == TrainingSession.user_id)
        .outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id)
        .order_by(TrainingSession.started_at.desc()).limit(5000)
    )).all()
    output = StringIO(newline="")
    # 写 UTF-8 BOM，让 Excel 正确识别中文而不是显示乱码
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(["学员", "邮箱", "场景", "状态", "轮次", "综合分", "内容与逻辑", "贴合问题", "信息完整", "表达干净", "评分摘要", "开始时间"])
    # 没有评分记录时各分数列留空，摘要给出明确提示
    for training, scene, user, evaluation in rows:
        writer.writerow([
            user.display_name, user.email, scene.title, training.status,
            training.current_round, evaluation.overall_score if evaluation else "",
            evaluation.logic_score if evaluation else "",
            evaluation.relevance_score if evaluation else "",
            evaluation.correctness_score if evaluation else "",
            evaluation.concision_score if evaluation else "",
            evaluation.summary if evaluation else "尚未生成评分",
            training.started_at.isoformat(),
        ])
    # 内容已全部在内存生成，用单次迭代的 StreamingResponse 返回并带上下载文件名
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="learner_training_reports.csv"'})


@router.get("/learners/{user_id}/report")
async def learner_report(user_id: str, _: AdminUser, session: DbSession) -> dict:
    learner = await session.get(User, user_id)
    if learner is None:
        raise not_found("学员")
    # 只取最近 100 次评分，均值与趋势都基于这份样本，避免全量扫描
    evaluations = (await session.scalars(select(Evaluation).where(Evaluation.user_id == user_id).order_by(Evaluation.created_at.desc()).limit(100))).all()
    keys = ("logic", "relevance", "correctness", "concision")
    # 四个维度分别求均值；无评分时给空 dict，避免除零
    dimensions = {key: round(sum(getattr(item, f"{key}_score") for item in evaluations) / len(evaluations), 2) for key in keys} if evaluations else {}
    return ok({
        "learner": {
            "id": learner.id,
            "name": learner.display_name,
            "email": learner.email,
            "active": learner.active,
            "bio": learner.bio or "",
            "avatar": learner.avatar,
            "createdAt": learner.created_at.isoformat() if learner.created_at else None,
        },
        # 训练量只统计已进入首轮的会话，跳过进房间时建的 0 轮占位
        "trainingCount": int((await session.scalar(
            select(func.count()).select_from(TrainingSession).where(
                TrainingSession.user_id == user_id, TrainingSession.current_round > 0
            )
        )) or 0),
        "evaluationCount": len(evaluations), "averageScore": round(sum(item.overall_score for item in evaluations) / len(evaluations), 1) if evaluations else 0,
        "dimensions": dimensions,
        # 最弱维度供前端给出针对性补练建议
        "weakestDimension": min(dimensions, key=dimensions.get) if dimensions else None,
        "styleTags": [tag for item in evaluations for tag in (item.style_tags or [])],
        # evaluations 是倒序取的，这里 reversed 还原成时间正序，趋势图才从左到右
        "trends": [{"date": item.created_at.date().isoformat(), "score": item.overall_score, "dimensions": {key: getattr(item, f"{key}_score") for key in keys}} for item in reversed(evaluations)],
    })


@router.get("/learners/{user_id}/report/export")
async def export_learner_report(user_id: str, _: AdminUser, session: DbSession) -> StreamingResponse:
    learner = await session.get(User, user_id)
    if learner is None:
        raise not_found("学员")
    # 单个学员的全部场次；评分缺失时靠外连接保留该行，导出不丢训练记录
    rows = (await session.execute(select(TrainingSession, Scene, Evaluation).join(Scene, Scene.id == TrainingSession.scene_id).outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id).where(TrainingSession.user_id == user_id).order_by(TrainingSession.started_at.desc()))).all()
    output = StringIO(newline="")
    # 同样写 BOM，保证导出的单学员报表在 Excel 里中文正常
    output.write("\ufeff")
    writer = csv.writer(output)
    writer.writerow(["学员", "场景", "轮次", "综合分", "内容与逻辑", "贴合问题", "信息完整", "表达干净", "评分摘要", "时间"])
    for training, scene, evaluation in rows:
        writer.writerow([learner.display_name, scene.title, training.current_round, evaluation.overall_score if evaluation else "", evaluation.logic_score if evaluation else "", evaluation.relevance_score if evaluation else "", evaluation.correctness_score if evaluation else "", evaluation.concision_score if evaluation else "", evaluation.summary if evaluation else "尚未生成评分", training.started_at.isoformat()])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="learner_{user_id}_report.csv"'})

@router.get("/question-coverage")
async def question_coverage(_: AdminUser, session: DbSession) -> dict:
    # 题库先按统一口径归一化再统计，避免新旧结构混算导致题量偏差
    rows = (await session.scalars(select(Scene))).all()
    stats = await scene_coverage_stats(session)
    items = []
    for scene in rows:
        bank = normalize_bank(scene.question_bank)
        total, with_cover = stats.get(scene.id, (0, 0))
        items.append({
            "sceneId": scene.id,
            "title": scene.title,
            "category": scene.category,
            "questions": len(bank),
            "sessions": total,
            "coveredSessions": with_cover,
        })
    # 有题库/无题库场景数是题库建设进度的核心指标
    with_bank = [item for item in items if item["questions"] > 0]
    return ok({
        "totalScenes": len(items),
        "scenesWithBank": len(with_bank),
        "scenesWithoutBank": len(items) - len(with_bank),
        "totalQuestions": sum(item["questions"] for item in items),
        "neverTrained": len([item for item in items if item["sessions"] == 0]),
        # 训练量少的排前面、同量级题量多的优先，方便优先补齐冷门场景
        "items": sorted(items, key=lambda x: (x["sessions"], -x["questions"])),
    })

@router.get("/password-requests")
async def password_requests(_: AdminUser, session: DbSession) -> dict:
    # 只列待处理申请，按提交时间倒序，先来先处理
    rows = (
        await session.scalars(
            select(PasswordResetRequest)
            .where(PasswordResetRequest.status == "PENDING")
            .order_by(PasswordResetRequest.created_at.desc())
        )
    ).all()
    if not rows:
        return ok([])
    # 批量取申请对应的用户，避免逐条查询；用户已注销时下面用占位文案降级
    users = {
        user.id: user
        for user in (
            await session.scalars(select(User).where(User.id.in_([row.user_id for row in rows])))
        ).all()
    }
    return ok([
        {
            "id": row.id,
            "userId": row.user_id,
            # 学员已注销时降级展示，既不报错也不丢这条申请记录
            "name": users[row.user_id].display_name if row.user_id in users else "已删除学员",
            "email": users[row.user_id].email if row.user_id in users else "",
            "createdAt": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ])


@router.post("/password-requests/{request_id}/resolve")
async def resolve_password_request(request_id: str, _: AdminUser, session: DbSession) -> dict:
    row = await session.get(PasswordResetRequest, request_id)
    if row is None:
        raise not_found("重置申请")
    user = await session.get(User, row.user_id)
    # 学员已注销：先把申请置为忽略并提交，否则它会永远卡在待处理列表里
    if user is None:
        row.status = "DISMISSED"
        await session.commit()
        raise not_found("学员")
    temporary = DEFAULT_RESET_PASSWORD
    user.password_hash = hash_password(temporary)
    # 重置口令同时吊销 refresh token，强制该学员的旧会话下线
    await session.execute(
        RefreshToken.__table__.delete().where(RefreshToken.user_id == user.id)
    )
    # 处理状态与处理时间同事务提交，保证审计可追溯
    row.status = "DONE"
    row.handled_at = datetime.now(timezone.utc)
    await session.commit()
    return ok({"temporaryPassword": temporary, "name": user.display_name})


@router.post("/password-requests/{request_id}/dismiss")
async def dismiss_password_request(request_id: str, _: AdminUser, session: DbSession) -> dict:
    row = await session.get(PasswordResetRequest, request_id)
    if row is None:
        raise not_found("重置申请")
    # 忽略也要留痕：记录状态与处理时间，便于事后审计
    row.status = "DISMISSED"
    row.handled_at = datetime.now(timezone.utc)
    await session.commit()
    return ok({"ok": True})


@router.get("/learners")
async def learners(_: AdminUser, session: DbSession) -> dict:
    users = (await session.scalars(select(User).where(User.role == "STUDENT"))).all()
    sessions = (
        await session.execute(
            select(
                TrainingSession.user_id,
                TrainingSession.status,
                TrainingSession.current_round,
                TrainingSession.started_at,
                TrainingSession.finished_at,
            )
        )
    ).all()
    evaluations = (
        await session.execute(
            select(Evaluation.user_id, Evaluation.overall_score, Evaluation.created_at)
        )
    ).all()

    # 按学员聚合场次：跳过 0 轮占位会话，否则列表里的训练量会虚高
    stat: dict[str, dict] = {}
    for user_id, status, rounds, started_at, finished_at in sessions:
        if not rounds:
            continue
        item = stat.setdefault(user_id, {"sessions": 0, "finished": 0, "last": None})
        item["sessions"] += 1
        if status == "FINISHED":
            item["finished"] += 1
        # 上次训练时间优先取结束时间，未结束则退回开始时间
        moment = finished_at or started_at
        if moment and (item["last"] is None or moment > item["last"]):
            item["last"] = moment

    # 收集每个学员的全部评分用于求均值，同时记录最近一次评分时间作为兜底
    scores: dict[str, list[float]] = {}
    scored_at: dict[str, object] = {}
    for user_id, overall, created_at in evaluations:
        scores.setdefault(user_id, []).append(overall)
        moment = scored_at.get(user_id)
        if moment is None or (created_at and created_at > moment):
            scored_at[user_id] = created_at

    rows = []
    for user in users:
        item = stat.get(user.id, {"sessions": 0, "finished": 0, "last": None})
        values = scores.get(user.id, [])
        rows.append(
            {
                "userId": user.id,
                "name": user.display_name,
                "email": user.email,
                "active": user.active,
                "sessions": item["sessions"],
                "finished": item["finished"],
                # 无评分的学员返回 null，前端据此显示“暂无数据”而不是 0 分
                "averageScore": round(sum(values) / len(values), 1) if values else None,
                "lastTrainedAt": (
                    (item["last"] or scored_at.get(user.id)).isoformat()
                    if (item["last"] or scored_at.get(user.id))
                    else None
                ),
            }
        )
    # 按最近活跃倒序：排在后面的就是流失风险学员
    rows.sort(key=lambda row: row["lastTrainedAt"] or "", reverse=True)
    return ok(rows)


@router.get("/recordings")
async def recording_usage(_: AdminUser) -> dict:
    """录制文件占用与保留策略。"""
    # 函数内导入，避免后台模块在启动期与录制模块形成循环依赖
    from app.features.recordings.cleanup import usage

    return ok(await usage())


@router.post("/recordings/purge")
async def purge_recordings(_: AdminUser, session: DbSession, days: int | None = Query(default=None, ge=1, le=365)) -> dict:
    """手动清理过期录制（默认按配置的保留天数）。"""
    # 同样延迟导入，保持启动期依赖图干净
    from app.features.recordings.cleanup import purge_expired

    return ok(await purge_expired(session, days=days))


@router.get("/tasks")
async def list_tasks(
    _: AdminUser,
    session: DbSession,
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    """后台任务列表（视频分析等长任务）。"""
    # 延迟导入任务模型，避免模块级循环依赖
    from app.db.models import AnalysisTask, User

    # 内连接用户表取邮箱；用户已注销的任务不会出现在列表里
    query = (
        select(AnalysisTask, User.email)
        .join(User, User.id == AnalysisTask.user_id)
        .order_by(AnalysisTask.created_at.desc())
        .limit(limit)
    )
    # 状态过滤在分页前生效，返回的是该状态最近的若干条
    if status:
        query = query.where(AnalysisTask.status == status)
    rows = (await session.execute(query)).all()
    return ok(
        [
            {
                "id": task.id,
                "kind": task.kind,
                "status": task.status,
                "progress": task.progress,
                "stage": task.stage,
                "error": task.error,
                "email": email,
                "createdAt": task.created_at.isoformat(),
                "updatedAt": task.updated_at.isoformat(),
            }
            for task, email in rows
        ]
    )


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: str, _: AdminUser, session: DbSession) -> dict:
    # 分析 worker 已下线，重试统一返回 410，前端据此提示该能力已停止
    raise AppError(410, "VIDEO_UPLOAD_RETIRED", "旧录像分析已停用，历史结果仅供查看")


@router.get("/metrics")
async def runtime_metrics(_: AdminUser, session: DbSession) -> dict:
    """运行指标：评分耗时、兜底比例、任务状态、训练量。"""
    # 指标计算所需模块在函数内导入，避免与顶部导入互相牵连
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func

    from app.db.models import AnalysisTask, Evaluation, TrainingSession

    # 评分总量与降级次数：降级比例是模型兜底率的核心信号
    total_evaluations = await session.scalar(select(func.count()).select_from(Evaluation)) or 0
    degraded = await session.scalar(
        select(func.count()).select_from(Evaluation).where(Evaluation.degraded.is_(True))
    ) or 0
    # 只对已记录耗时的样本求均值，空值不参与，避免把均值拉低
    avg_duration = await session.scalar(
        select(func.avg(Evaluation.duration_ms)).where(Evaluation.duration_ms.is_not(None))
    )
    avg_score = await session.scalar(select(func.avg(Evaluation.overall_score)))

    # 任务状态分布：一次分组查询拿到各状态计数
    task_rows = (
        await session.execute(
            select(AnalysisTask.status, func.count()).group_by(AnalysisTask.status)
        )
    ).all()
    task_stats = {status: count for status, count in task_rows}

    # 近 14 天（含今天）的训练量按天分组，供看板画柱状图
    since = datetime.now(timezone.utc) - timedelta(days=13)
    daily_rows = (
        await session.execute(
            select(func.date(TrainingSession.started_at), func.count())
            .where(TrainingSession.started_at >= since)
            .group_by(func.date(TrainingSession.started_at))
            .order_by(func.date(TrainingSession.started_at))
        )
    ).all()
    daily = [{"date": str(day), "count": count} for day, count in daily_rows]

    # 综合分是 20 分制，先折算成 5 分制再分桶，便于看分数分布形态
    buckets = {"1-2": 0, "3": 0, "4": 0, "5": 0}
    for (value,) in (await session.execute(select(Evaluation.overall_score))).all():
        score = (value or 0) / 20
        if score < 3:
            buckets["1-2"] += 1
        elif score < 4:
            buckets["3"] += 1
        elif score < 4.5:
            buckets["4"] += 1
        else:
            buckets["5"] += 1

    # 兜底比例与失败比例都做了除零保护，样本为空时返回 0
    return ok(
        {
            "evaluations": {
                "total": total_evaluations,
                "degraded": degraded,
                "degradedRatio": round(degraded / total_evaluations, 3) if total_evaluations else 0,
                "avgDurationMs": int(avg_duration) if avg_duration else None,
                "avgScore": round(avg_score, 1) if avg_score else None,
                "scoreBuckets": buckets,
            },
            "tasks": {
                "total": sum(task_stats.values()),
                "byStatus": task_stats,
                "failedRatio": round(task_stats.get("FAILED", 0) / max(1, sum(task_stats.values())), 3),
            },
            "daily": daily,
        }
    )


@router.get("/audit-logs")
async def audit_logs(
    _: AdminUser,
    session: DbSession,
    page: int = Query(0, ge=0),
    size: int = Query(50, ge=1, le=200),
    route: str | None = Query(None, max_length=160),
    actor: str | None = Query(None, max_length=36),
) -> dict:
    """管理台操作留痕，按时间倒序。"""
    # 列表与总数共用同一组过滤条件，避免分页总数与实际内容对不上
    statement = select(AuditLog)
    count_statement = select(func.count()).select_from(AuditLog)
    # 路由模糊匹配、操作人精确匹配，两个条件必须同时作用于列表与计数
    if route:
        statement = statement.where(AuditLog.route.like(f"%{route}%"))
        count_statement = count_statement.where(AuditLog.route.like(f"%{route}%"))
    if actor:
        statement = statement.where(AuditLog.actor_id == actor)
        count_statement = count_statement.where(AuditLog.actor_id == actor)

    total = int((await session.scalar(count_statement)) or 0)
    rows = (
        await session.scalars(
            statement.order_by(AuditLog.created_at.desc()).offset(page * size).limit(size)
        )
    ).all()
    return ok(
        {
            "items": [
                {
                    "id": item.id,
                    "actorId": item.actor_id,
                    "method": item.method,
                    "route": item.route,
                    "status": item.status,
                    "targetId": item.target_id,
                    "ip": item.ip,
                    "requestId": item.request_id,
                    "createdAt": item.created_at.isoformat(),
                }
                for item in rows
            ],
            "total": total,
            "page": page,
            "size": size,
        }
    )


@router.get("/model-usage")
async def model_usage(
    _: AdminUser,
    session: DbSession,
    days: int = Query(7, ge=1, le=90),
    limit: int = Query(20, ge=1, le=100),
) -> dict:
    """按学员汇总最近 N 天的模型调用次数，用于成本治理。"""
    from datetime import datetime, timezone

    # 统计窗口含今天在内共 days 天，换算成 day 字符串以便直接走索引比较
    today = datetime.now(timezone.utc).date()
    since = (today - timedelta(days=days - 1)).isoformat()

    # 按学员聚合计费期内的调用次数，只取 Top N 控制响应体大小
    rows = (
        await session.execute(
            select(ModelUsageDaily.user_id, func.sum(ModelUsageDaily.calls).label("calls"))
            .where(ModelUsageDaily.day >= since)
            .group_by(ModelUsageDaily.user_id)
            .order_by(func.sum(ModelUsageDaily.calls).desc())
            .limit(limit)
        )
    ).all()
    # 批量补用户信息，避免逐行回查造成 N+1；用户已注销则返回 None
    user_ids = [row[0] for row in rows]
    users = {}
    if user_ids:
        user_rows = (await session.scalars(select(User).where(User.id.in_(user_ids)))).all()
        users = {user.id: user for user in user_rows}

    # 总调用量单独聚合，不受上面的 limit 截断影响
    total = int((await session.scalar(
        select(func.coalesce(func.sum(ModelUsageDaily.calls), 0)).where(ModelUsageDaily.day >= since)
    )) or 0)

    return ok(
        {
            "days": days,
            "since": since,
            "totalCalls": total,
            "items": [
                {
                    "userId": user_id,
                    "email": users[user_id].email if user_id in users else None,
                    "displayName": users[user_id].display_name if user_id in users else None,
                    "calls": int(calls),
                }
                for user_id, calls in rows
            ],
        }
    )
