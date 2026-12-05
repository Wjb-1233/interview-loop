"""Prepare blind session-level labels; never synthesize human judgments."""
import hashlib
import random
from sqlalchemy import select
from app.db.models import Evaluation, Message, TrainingSession, User
from app.features.evaluations.quality import formal_filters
from app.features.training.answer_turns import answer_turns
from app.features.training.message_order import dialogue_order

LABELS = {'logic': '内容与逻辑', 'relevance': '贴合问题', 'correctness': '信息完整', 'concision': '表达干净'}


async def collect_blind(db, size: int, email: str | None = None) -> tuple[list[dict], list[dict]]:
    # 联表评测与所属训练会话，先取全量候选。
    query = select(Evaluation, TrainingSession).join(TrainingSession, TrainingSession.id == Evaluation.session_id)
    # 关联用户，并套用正式评测过滤条件（排除试跑、演示等非正式数据）。
    query = query.join(User, User.id == Evaluation.user_id).where(*formal_filters())
    # 指定邮箱时只抽该用户的样本。
    if email:
        query = query.where(User.email == email)
    # 一次性取出全部候选行，打乱在内存里做。
    candidates = (await db.execute(query.order_by(Evaluation.id))).all()
    # 固定随机种子，保证同一数据集每次抽样顺序一致，盲评集可复现。
    random.Random(20261117).shuffle(candidates)
    # annotations 交给标注者（不含模型分）；key 单独留存模型分，用于事后一致性统计。
    annotations, key = [], []
    # 只取前 size 条进入盲评集。
    for evaluation, training in candidates[:size]:
        # 按通道对应的对话顺序取出本会话全部消息，保证问答配对正确。
        messages = (await db.scalars(select(Message).where(Message.session_id == training.id)
            .order_by(*dialogue_order(training.channel)))).all()
        # 拼成纯文本对话；盲评材料里不出现模型分与模型版本等会泄露判断的信息。
        conversation = '\n\n'.join(f'第 {turn.round_no} 轮\n问：{turn.question.content}\n答：{turn.answer.content}'
                                    for turn in answer_turns(messages, training.channel))
        # 用评测 id 与修订次数做哈希分组：同一条评测的多次修订会落到不同组，防止跨版本对照。
        group = hashlib.sha256(f'{evaluation.id}:{len(evaluation.revision_history or [])}'.encode()).hexdigest()[:12]
        # 每个会话按四个维度各生成一条标注任务。
        for dimension, label in LABELS.items():
            # 组内维度唯一 id，标注表与密钥表靠它对齐。
            sample_id = f'{group}-{dimension}'
            # 人类分与备注留空由标注者填写；程序绝不合成人工判断。
            annotations.append({'sample_id': sample_id, 'dimension': label, 'conversation': conversation,
                                'human_score': '', 'note': ''})
            # 密钥行保留模型分、模型版本与 rubric 版本，供事后算一致性。
            key.append({'sample_id': sample_id, 'group_id': group, 'dimension': label,
                        'model_score': getattr(evaluation, f'{dimension}_score'),
                        'model_version': (evaluation.assessment or {}).get('model', 'historical-unknown'),
                        'rubric_version': (evaluation.assessment or {}).get('rubricVersion', 'legacy'),
                        'session_id': training.id})
    return annotations, key
