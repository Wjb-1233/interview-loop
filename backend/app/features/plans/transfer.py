"""Independent transfer questions inside a completed plan; no model generation."""
import copy
import hashlib
import re

from sqlalchemy import select
from app.core.errors import AppError, not_found
from app.db.models import Evaluation, Message, ResumeContext, Scene, TrainingPlan, TrainingSession
from app.features.training.rubrics import new_context
from app.features.scenes.taxonomy import normalize_bank

# 各考察点的兜底迁移题：场景未配置迁移题规格时使用
QUESTIONS = {
    "transaction": [
        "优惠券只能核销一次。两个终端同时核销同一张券时，如何约束数据、处理重试并验证结果？",
        "预约系统只剩一个名额，同一用户还可能重复提交。请说明并发处理、幂等边界和验证方法。",
        "账户余额同时发生两笔扣款，业务要求余额不得为负。你如何实现并验证失败重试后的结果？",
    ],
    "cache": [
        "商品价格允许短暂延迟，但结算必须使用正确价格。你会如何设计缓存读取、更新与失败处理，并验证边界？",
        "活动信息有缓存，后台可能同时修改和下架活动。你如何明确一致性要求，并验证失效失败时的处理？",
        "用户权限发生变更后缓存仍未过期。如何根据风险选择一致性方案，并验证失效与并发边界？",
    ],
    "diagnosis": [
        "文件上传接口的 P95 延迟突然升高，但错误率未变。你会先核实什么，再如何定位、止损和验证？",
        "只有一个地区的查询变慢，数据库总体监控正常。你如何定位影响范围、收集证据并验证修复？",
        "发布后请求量没有明显变化，但超时增加。请说明排查证据、止损决策及修复验证步骤。",
    ],
}


# 定位计划来源会话、场景与题库快照，三者缺一即视为来源不可用
async def source_context(db, user_id, tasks):
    # 计划任务上记录的第一个来源会话即基线会话
    source_id = next((item.get("sourceSessionId") for item in tasks if item.get("sourceSessionId")), None)
    baseline = await db.get(TrainingSession, source_id) if source_id else None
    # 基线会话不存在或不属于本人时按不可用处理，避免越权读取
    if not baseline or baseline.user_id != user_id:
        return None, None, None
    # 场景被删除同样视为来源不可用
    scene = await db.get(Scene, baseline.scene_id)
    if not scene:
        return None, None, None
    # 优先用训练时固化的题库快照，没有则按场景重建一份
    context = copy.deepcopy(baseline.assessment_context) or new_context(scene, normalize_bank(baseline.question_plan or scene.question_bank))
    return baseline, scene, context


# 展开各考察点下的迁移题：新数据按难度过滤规格题，旧数据退回原题目列表
def candidate_questions(context, difficulty=None):
    candidates = []
    for criterion in context.get('criteria', []):
        # 有难度标注的新题按场景难度筛选，保证迁移难度一致
        if 'transferQuestionSpecs' in criterion:
            questions = [item['text'] for item in criterion['transferQuestionSpecs']
                         if difficulty is None or item['difficulty'] == difficulty]
        else:
            # Old snapshots and administrator-authored banks keep their original questions.
            questions = criterion.get('transferQuestions', QUESTIONS.get(criterion['id'], []))
        candidates.extend((criterion, question) for question in questions)
    return candidates


# 迁移练习入口状态：是否可用、不可用原因、以及最近 10 次尝试
async def transfer_overview(db, plan, tasks) -> dict:
    # 只有原计划全部完成才具备迁移资格，否则连来源都不查
    finished = plan.status == "COMPLETED" and bool(tasks) and all(item["completed"] for item in tasks)
    baseline, scene, context = await source_context(db, plan.user_id, tasks) if finished else (None, None, None)
    # 场景启用且可用的新题至少 2 道，才算入口开放
    available = bool(baseline and scene.active and len(candidate_questions(context, scene.difficulty)) >= 2)
    # 一次查出该计划的历史迁移会话及其评分，避免逐条查询
    rows = (await db.execute(select(TrainingSession, Evaluation).outerjoin(Evaluation, Evaluation.session_id == TrainingSession.id)
        .where(TrainingSession.user_id == plan.user_id, TrainingSession.plan_id == plan.id,
               TrainingSession.task_key == "transfer").order_by(TrainingSession.started_at.desc()).limit(10))).all()
    return {"available": available, "reason": "完成原计划后，可用新情境独立检查方法是否能迁移。" if not finished else
            "本次更换题面与约束，不提供提示或参考回答，也不计入同题趋势。" if available else "当前岗位尚未配置迁移题，或原训练已删除。",
            "attempts": [{"sessionId": training.id, "status": training.status,
                          "createdAt": training.started_at.isoformat(),
                          "result": ((evaluation.assessment or {}).get("transfer") or {}).get("result") if evaluation else None}
                         for training, evaluation in rows]}


def _pick_transfer_questions(candidates: list, history: list[str]) -> list:
    """优先每个考察点各取一道没问过的新题，不够再放宽到同考察点；凑够 2 道，否则报错。"""
    # 去掉空白与标点后再比对，避免同题不同排版被当成新题
    normalize = lambda text: re.sub(r"[\s，。！？、,.!?]", "", text)
    seen = [normalize(question) for question in history]

    # 题面或它的原型题出现在历史问句里就算已经问过
    def was_seen(criterion, question):
        base = next((item.get('baseText', question) for item in criterion.get('transferQuestionSpecs', [])
                     if item['text'] == question), question)
        return any(normalize(base) in old for old in seen)

    # 第一轮：每个考察点只取一道没问过的新题
    selected = []
    chosen_criteria = set()
    for criterion, question in candidates:
        if was_seen(criterion, question) or criterion["id"] in chosen_criteria:
            continue
        selected.append((criterion, question))
        chosen_criteria.add(criterion["id"])
        if len(selected) == 2:
            break
    # 第一轮不够时放宽限制，允许同一考察点继续补充
    if len(selected) < 2:
        for criterion, question in candidates:
            if any(question == value for _, value in selected) or was_seen(criterion, question):
                continue
            selected.append((criterion, question))
            if len(selected) == 2:
                break
    # 仍凑不满 2 道则报错，提示管理员补充迁移题
    if len(selected) < 2:
        raise AppError(409, "TRANSFER_QUESTIONS_EXHAUSTED", "现有新题不足，请管理员在场景考察标准中补充迁移题")
    return selected


# 构造迁移会话的题库上下文：关闭自适应与提示，只保留迁移专用字段
def _transfer_context(context: dict, plan, baseline, scene, selected: list, questions: list[dict]) -> dict:
    # 迁移练习不做自适应、不记证据链，也不提供任何提示
    context.update(purpose="TRANSFER", adaptiveEnabled=False, evidenceTrace=[], coverage={}, hintUses=0)
    # 记录计划、基线会话与考察点，供后续对比与审计
    context["transfer"] = {"planId": plan.id, "baselineSessionId": baseline.id,
        "competencies": [criterion["id"] for criterion, _ in selected], "difficulty": scene.difficulty,
        "questionSetId": hashlib.sha256(str(questions).encode()).hexdigest()[:16],
        "notice": "按平台已有作答记录筛选的新题面；与原题分开查看，不推断招聘通过率。"}
    # 题面规格复制成快照，场景题库后续变更不影响本次判分
    context['transfer']['questionSpecs'] = [copy.deepcopy(spec) for criterion, question in selected
        for spec in criterion.get('transferQuestionSpecs', []) if spec['text'] == question]
    # 明确标注题目只按作者标注的难度取用，未做过等值校验
    context['transfer']['equivalenceValidated'] = False
    context['transfer']['difficultyBasis'] = 'AUTHOR_TAGGED_NOT_EMPIRICALLY_EQUATED'
    return context


# 开始迁移练习：先锁计划行，避免并发点击创建出两个会话
async def start_transfer(db, user_id: str, plan_id: str) -> str:
    # 行锁：同一计划的并发请求只有一次能真正创建会话
    plan = await db.scalar(select(TrainingPlan).where(TrainingPlan.id == plan_id).with_for_update())
    if plan is None or plan.user_id != user_id:
        raise not_found("训练计划")
    tasks = plan.tasks or []
    # 原计划未全部完成不允许开始迁移
    if plan.status != "COMPLETED" or not tasks or not all(item.get("completed") for item in tasks):
        raise AppError(409, "TRANSFER_PLAN_INCOMPLETE", "请先完成原计划，再进行新题迁移")
    # 已有进行中的迁移会话就复用，天然幂等
    existing = await db.scalar(select(TrainingSession).where(TrainingSession.user_id == user_id,
        TrainingSession.plan_id == plan_id, TrainingSession.task_key == "transfer", TrainingSession.status == "ACTIVE"))
    if existing:
        return existing.id
    # 重新确认来源会话与场景可用，再取候选题
    baseline, scene, context = await source_context(db, user_id, tasks)
    if not baseline or not scene.active:
        raise AppError(409, "TRANSFER_SOURCE_UNAVAILABLE", "原训练或场景不可用，无法开始迁移")
    # 按场景难度筛出候选题，并结合历史问句去重
    candidates = candidate_questions(context, scene.difficulty)
    # 取出该用户全部 AI 提问历史，用于判断哪些题面已经问过
    history = (await db.scalars(select(Message.content).join(TrainingSession, TrainingSession.id == Message.session_id)
        .where(TrainingSession.user_id == user_id, Message.speaker == "AI"))).all()
    # 选出 2 道新题；题目不足时抛 409 而不是降级重复出题
    selected = _pick_transfer_questions(candidates, history)
    # 组装本次迁移训练的题目计划
    questions = [{"text": question, "dimension": plan.focus_dimension, "difficulty": scene.difficulty} for _, question in selected]
    context = _transfer_context(context, plan, baseline, scene, selected, questions)
    # 固定 2 轮文本对话，不继承原会话的自适应设置
    training = TrainingSession(user_id=user_id, scene_id=scene.id, channel="TEXT", status="ACTIVE",
        max_rounds=2, covered_count=1, question_plan=questions, jd_text=baseline.jd_text,
        depth="STANDARD", mode="STANDARD", plan_id=plan.id, task_key="transfer", assessment_context=context)
    # flush 拿到会话 id 后立刻写入第一道题，学员进来就有题面
    db.add(training)
    await db.flush()
    db.add(Message(session_id=training.id, round_no=0, speaker="AI", content=questions[0]["text"]))
    # 原简历背景随迁移会话一起复制，保证情境一致
    resume = await db.get(ResumeContext, baseline.id)
    if resume:
        db.add(ResumeContext(session_id=training.id, filename=resume.filename, content=resume.content))
    # 统一提交：会话、首题与简历快照要么全成要么全失败
    await db.commit()
    return training.id
