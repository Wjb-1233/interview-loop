"""Small single-arm pre/post/transfer study. Planned slots are never observations."""
import hashlib
import json
import random
from pathlib import Path
from statistics import fmean, median

from app.features.evaluations.research import write_csv, read_csv, indexed, load_rater, RATER_FIELDS, require_independent_raters
from app.features.evaluations.standards import current_standard, DIMENSION_LABELS

FORMS = {
    'A': [
        ('project', '请说明一次你亲自完成的接口改动，区分团队贡献，解释选择与验证。'),
        ('transaction', '一次请求要同时更新订单和余额，你如何保持业务约束并验证失败处理？'),
        ('cache', '文章更新后读者仍看到旧缓存，如何明确允许延迟并设计更新与失败处理？'),
        ('diagnosis', '某查询接口从今天开始变慢，如何确认范围、定位、止损并验证修复？')],
    'B': [
        ('project', '请说明一次你亲自参与的性能优化，区分本人职责，解释方案取舍与验证。'),
        ('transaction', '退款需要同时更新退款单和账户余额，你如何保持约束并验证失败重试？'),
        ('cache', '课程信息调整后用户仍读到旧内容，如何明确一致性要求并处理失效失败？'),
        ('diagnosis', '发布后部分接口超时增加，如何核实范围、收集证据、止损并验证？')],
    'C': [
        ('project', '你负责消息任务的重试模块，同伴负责主流程，如何解释贡献、取舍和验证边界？'),
        ('transaction', '两个终端同时核销一张兑换码，如何约束数据、处理重试并验证结果？'),
        ('cache', '门店营业状态允许短暂延迟，但预约前必须确认，如何设计并验证缓存边界？'),
        ('diagnosis', '只有某一批文件的导出耗时上升，如何确定范围、定位、止损并验证？')],
}
# 三个测次：前测、后测、独立迁移测。
PHASES = ('pre', 'post', 'transfer')
# 跨测次必须保持一致的四个条件；任一项不同，前后测就不可比。
CONDITIONS = ('channel', 'difficulty', 'depth', 'standard_hash')


# 统一写 json 文件：中文不转义、缩进两格，便于人工核对冻结内容。
def dump(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def prepare_study(directory: Path, slots: int = 12) -> dict:
    # 槽位数必须是偶数才能 AB/BA 平衡；范围上下限防止把计划规模说大或做成无意义小样本。
    if not 4 <= slots <= 40 or slots % 2:
        raise ValueError('计划人数须为 4–40 的偶数，以平衡 AB/BA；这不是已招募人数')
    # 只允许新建目录：已有计划不允许被覆盖。
    directory.mkdir(parents=True, exist_ok=False)
    # 冻结当前评分标准，清单里记 hash 供后续校验。
    standard = current_standard()
    dump(directory / 'standard.json', standard)
    # 参与者与作答槽位分开两张表：参与者一行、每题一行。
    participants, observations = [], []
    for number in range(1, slots + 1):
        # 编号补零对齐，作为稳定唯一标识。
        identity = f'P{number:02}'
        # 奇偶交替 AB/BA，抵消做题顺序带来的练习效应。
        sequence = 'AB' if number % 2 else 'BA'
        participant = {'participant_id': identity, 'sequence': sequence, 'consent': '', 'disposition': '',
                       'training_minutes': '', 'training_notes': ''}
        for phase in PHASES:
            # 每个测次预留会话编号与四个条件字段，等真实发生后再填。
            participant[f'{phase}_session_id'] = ''
            for field in CONDITIONS:
                participant[f'{phase}_{field}'] = ''
            # 前测取序列第一套题、后测取第二套；迁移测统一用 C 套。
            form = sequence[0 if phase == 'pre' else 1] if phase != 'transfer' else 'C'
            # 每个考察点一个槽位；answer 留空表示尚未作答，计划槽位不等于观测值。
            for competency, question in FORMS[form]:
                observations.append({'sample_id': f'{identity}-{phase}-{competency}',
                    'participant_id': identity, 'phase': phase, 'form': form,
                    'competency_id': competency, 'question': question, 'answer': ''})
        participants.append(participant)
    # 参与者表：同意、处置、训练时长都由人填。
    write_csv(directory / 'participants.csv', participants)
    # 作答表：按槽位预置题面，防止事后换题。
    write_csv(directory / 'observations.csv', observations)
    # 题面同时冻结成 json，并如实标注作者草稿、等价性未验证。
    dump(directory / 'forms.json', {'reviewStatus': 'AUTHOR_DRAFT', 'equivalenceValidated': False, 'forms': FORMS})
    # 清单先声明「等待参与者」，分析单位是参与者本人，且不允许做因果结论。
    manifest = {'status': 'AWAITING_PARTICIPANTS', 'plannedSlots': slots, 'participantsCollected': 0,
                'standardHash': standard['hash'], 'design': 'SINGLE_ARM_COUNTERBALANCED_AB_BA',
                'formsHash': hashlib.sha256(json.dumps(FORMS, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                'trainingTargetMinutes': 15, 'recommendedConditions': {'channel': 'TEXT', 'difficulty': '中级', 'depth': 'STANDARD'},
                'primaryOutcome': '每位参与者后测四维均分减前测四维均分；两位独立评审均值；1–5 分',
                'secondaryOutcome': '独立迁移测均分及其相对前测的差值',
                'analysisUnit': 'participant', 'causalClaimAllowed': False,
                'source': 'EMPTY_PLANNED_SLOTS', 'equivalenceValidated': False}
    dump(directory / 'manifest.json', manifest)
    return manifest


# 是否已经出现任一测次的会话编号；用于卡住「已填会话但未同意/已撤回」的脏数据。
def _has_session(person: dict) -> bool:
    return any(person.get(f'{phase}_session_id') for phase in PHASES)


def _screen_participant(identity: str, person: dict, has_data: bool) -> tuple[bool, bool]:
    """校验处置与同意状态，返回 (是否排除, 是否缺少同意)。"""
    # 处置状态只允许这几种，其它值说明表格被改坏。
    disposition = person.get('disposition', '')
    if disposition not in {'', 'COMPLETE', 'NOT_ENROLLED', 'WITHDRAWN'}:
        raise ValueError(f'{identity}: disposition 不合法')
    # 未入组与撤回都从分析中排除。
    exclude = disposition in {'NOT_ENROLLED', 'WITHDRAWN'}
    # 条件锁：被排除者不得残留回答或会话编号，否则视为数据未清理干净。
    if exclude and (has_data or _has_session(person)):
        raise ValueError(f'{identity}: 未入组或撤回者须清空回答与会话编号，保留处置记录')
    # 同意只有明确写 YES 才算；空白一律按未同意处理。
    no_consent = person.get('consent') != 'YES'
    # 未同意却带着数据，直接拒绝分析与导出，隐私优先于样本量。
    if no_consent and (has_data or _has_session(person)):
        raise ValueError(f'{identity}: 未记录自愿同意，不能分析或导出个人回答')
    return exclude, no_consent


def _check_phase(identity: str, person: dict, phase: str, forms: dict, observations: dict, manifest: dict,
                 sessions: set, expected_ids: set) -> bool:
    """校验单个测次的会话条件与题面，返回该测次数据是否完整。"""
    # 默认视为完整，一旦发现缺项就置 False。
    complete = True
    sequence = person['sequence']
    session_id = person.get(f'{phase}_session_id', '').strip()
    if session_id:
        # session_id 全局唯一：同一场训练不能被记到两个参与者或两个测次上。
        if session_id in sessions:
            raise ValueError('同一 session_id 不能重复用作不同参与者或测次')
        sessions.add(session_id)
    # 以前测条件为基准，后测与迁移测都必须逐项相同。
    reference = tuple(person.get(f'pre_{field}') for field in CONDITIONS)
    actual = tuple(person.get(f'{phase}_{field}') for field in CONDITIONS)
    # 缺会话编号或条件不全，本测次记为不完整。
    if not session_id or not all(actual):
        complete = False
    # 条件锁：条件不一致或评分标准版本变了就直接失败——这种数据再做差值比较没有意义。
    elif actual != reference or actual[-1] != manifest['standardHash']:
        raise ValueError(f'{identity}: 前后测方式、难度、深度或评分版本不一致')
    # 复算该测次应使用的题面套号。
    form = sequence[0 if phase == 'pre' else 1] if phase != 'transfer' else 'C'
    for competency, question in forms[form]:
        sample_id = f'{identity}-{phase}-{competency}'
        expected_ids.add(sample_id)
        # 槽位必须存在，且题面/测次/配对任一被改都无法与计划对齐。
        row = observations.get(sample_id)
        if not row or any(row.get(key) != value for key, value in {
            'participant_id': identity, 'phase': phase, 'form': form,
            'competency_id': competency, 'question': question}.items()):
            raise ValueError(f'{sample_id}: 题目、测次或配对被改动')
        # 没有作答正文的槽位仍是计划，不计入观测。
        if not row.get('answer', '').strip():
            complete = False
    return complete


def _require_training_minutes(identity: str, person: dict) -> None:
    # 训练时长必须能解析成数字，空白或文字都不接受。
    try:
        minutes = float(person['training_minutes'])
    except (ValueError, TypeError):
        raise ValueError(f'{identity}: 须填写实际训练分钟数') from None
    # 上限 240 分钟用于挡住明显填错的数值；下界必须为正。
    if not 0 < minutes <= 240:
        raise ValueError(f'{identity}: 实际训练分钟数不合理')


def study_inputs(directory: Path):
    manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    forms = json.loads((directory / 'forms.json').read_text(encoding='utf-8'))['forms']
    # 重算题面 hash 与清单比对：题面被改过，前后测就不再是同一份材料。
    if hashlib.sha256(json.dumps(forms, sort_keys=True, ensure_ascii=False).encode()).hexdigest() != manifest['formsHash']:
        raise ValueError('题面正文与冻结版本不一致')
    standard = json.loads((directory / 'standard.json').read_text(encoding='utf-8'))
    # 评分 prompt 的 hash 同样要复核，口径漂移会让前后测分数不可比。
    if hashlib.sha256(standard['systemPrompt'].encode()).hexdigest() != manifest['standardHash']:
        raise ValueError('评分标准与冻结版本不一致')
    # 参与者表没有 sample_id，借用 participant_id 复用 indexed 的唯一性校验。
    participants = indexed([dict(row, sample_id=row['participant_id']) for row in read_csv(directory / 'participants.csv')], 'participants')
    observations = indexed(read_csv(directory / 'observations.csv'), 'observations')
    # expected_ids 收集应答槽位全集，sessions 收集已用会话编号用于查重。
    expected_ids, sessions = set(), set()
    complete = []
    incomplete, excluded = [], []
    for identity, person in participants.items():
        # 顺序只能是 AB 或 BA，其它值说明分配被改。
        if person.get('sequence') not in {'AB', 'BA'}:
            raise ValueError(f'{identity}: sequence 须为 AB/BA')
        # 该参与者是否已有任何作答正文。
        has_data = any(row.get('answer', '').strip() for row in observations.values() if row['participant_id'] == identity)
        exclude, no_consent = _screen_participant(identity, person, has_data)
        if exclude:
            # 排除者只留处置原因，不进入任何统计。
            excluded.append({'participantId': identity, 'reason': person['disposition']})
        if no_consent and not exclude:
            # 未同意者记为待补而不是排除：补齐同意后才可能进入分析。
            incomplete.append(identity)
        # 完成态且已同意，才是候选完整样本。
        valid = not no_consent and person.get('disposition', '') == 'COMPLETE'
        for phase in PHASES:
            # 三个测次都完整才算完整参与者，任一缺项即降级。
            if not _check_phase(identity, person, phase, forms, observations, manifest, sessions, expected_ids):
                valid = False
        if valid:
            # 完整者必须填写真实训练时长，否则无法描述干预强度。
            _require_training_minutes(identity, person)
            complete.append(identity)
        elif identity not in incomplete and not exclude:
            # 既非排除也没记过待补的，补进待补列表，避免静默丢人。
            incomplete.append(identity)
    # 计划槽位与作答集合必须与清单完全一致：空槽位也要保留，不能靠删行凑出结果。
    if set(observations) != expected_ids or len(participants) != manifest['plannedSlots']:
        raise ValueError('计划槽位或作答集合被改动；保留未参加者并标为空白')
    return manifest, participants, observations, complete, incomplete, excluded


# 生成盲评表与私钥：评审看到的是哈希后的编号，分析侧靠 key 还原参与者与测次。
def study_labels(observations: dict) -> tuple[list[dict], dict]:
    labels, key = [], {}
    for raw_id, row in observations.items():
        # 用哈希分组号代替槽位 id，盲评表里看不到参与者编号与测次。
        group = hashlib.sha256(raw_id.encode()).hexdigest()[:12]
        for dimension, label in DIMENSION_LABELS.items():
            identity = group + '-' + dimension
            conversation = f"问：{row['question']}\n答：{row['answer']}" if row['answer'].strip() else ''
            # 评审行只给正文与空分字段，等人填。
            labels.append(dict(sample_id=identity, dimension=label, conversation=conversation, human_score='', note=''))
            # 私钥保留原始行，分析时按参与者与测次聚合。
            key[identity] = dict(row, dimension=label, conversation=conversation)
    return labels, key


def blind_study(directory: Path, out: Path) -> dict:
    # 先跑完整校验：任何计划与数据的错配都会在这里抛出。
    _, _, observations, complete, incomplete, _ = study_inputs(directory)
    # 有人未完成或无人完成时不出盲评表，避免把空白槽位当观测。
    if incomplete or not complete:
        raise ValueError('尚有待完成槽位或没有完成者；先记录实际完成、未入组或撤回状态')
    # 只用完成者的作答生成盲评材料。
    observations = {key: row for key, row in observations.items() if row['participant_id'] in complete}
    labels, _ = study_labels(observations)
    # 输出目录不允许已存在，防止覆盖上一轮已发出的盲评表。
    out.mkdir(parents=True, exist_ok=False)
    # 生成空白的匿名评审编号模板，等两位评审各自填表。
    dump(out / 'raters.json', {'raterA': '', 'raterB': ''})
    # 两位评审用不同固定种子打乱：行序不同且可复现，避免互相参照。
    for rater, seed in [('a', 20261125), ('b', 20261126)]:
        shuffled = list(labels)
        random.Random(seed).shuffle(shuffled)
        write_csv(out / f'rater_{rater}.csv', shuffled, RATER_FIELDS)
    # 只声明等待人工分，不给出任何一致性或有效性结论。
    return {'status': 'AWAITING_HUMAN_LABELS', 'participants': len(complete), 'rowsPerRater': len(labels)}


def bootstrap_mean(values: list[float], seed: int = 20261125):
    # 样本太少不给区间，避免伪精确。
    if len(values) < 4:
        return None
    # 固定种子保证同一批数据每次重采样结果一致，可复核。
    rng = random.Random(seed)
    # 有放回重采样 2000 次并排序。
    draws = sorted(fmean(rng.choices(values, k=len(values))) for _ in range(2000))
    # 取 2.5% 与 97.5% 分位，近似 95% 置信区间。
    return [round(draws[50], 3), round(draws[1949], 3)]


def analyze_study(directory: Path, blind: Path | None = None) -> dict:
    # 先做全量校验，拿回完整、待补、排除三组名单。
    manifest, _, observations, complete, incomplete, excluded = study_inputs(directory)
    # 默认只给状态与局限说明，数据不足以出结果时就此返回。
    result = {'status': 'AWAITING_PARTICIPANTS' if incomplete or not complete else 'AWAITING_HUMAN_LABELS',
              'plannedSlots': manifest['plannedSlots'], 'completeParticipants': len(complete),
              'incompleteParticipants': incomplete, 'outcomes': None,
              'excludedParticipants': excluded,
              'limitations': ['单组前后测没有对照组，不能证明因果关系', 'A/B/C 题目尚未真人验证等难度',
                             '用户填写数据，工具未独立核验实际参与者或会话真实性', '小样本结果仅供探索；按参与者而非维度行重采样']}
    # 有人未完成、无人完成或没给盲评目录，都停在状态层面，不硬算指标。
    if incomplete or not complete or blind is None:
        return result
    observations = {key: row for key, row in observations.items() if row['participant_id'] in complete}
    # 重建私钥映射，用于按参与者与测次聚合分数。
    _, key = study_labels(observations)
    # 两份人工表都要先通过「题目集合/维度/正文未被改动」校验。
    a = load_rater(blind / 'rater_a.csv', key)
    b = load_rater(blind / 'rater_b.csv', key)
    # 还有空分就继续等人工标注，不拿部分标注出结论。
    if any(value is None for value in [*a.values(), *b.values()]):
        return result
    # 计算前再确认两位评审是不同的人。
    require_independent_raters(blind)
    changes, transfers, per_person = [], [], []
    for identity in complete:
        # 每测次先取两位评审均值、再对四维取平均：分析单位是参与者，不是维度行。
        scores = {phase: fmean((a[i] + b[i]) / 2 for i, row in key.items()
                             if row['participant_id'] == identity and row['phase'] == phase) for phase in PHASES}
        # 主结局：后测相对前测的变化。
        changes.append(scores['post'] - scores['pre'])
        # 次结局：独立迁移测相对前测的变化。
        transfers.append(scores['transfer'] - scores['pre'])
        per_person.append({'participantId': identity, **scores, 'change': changes[-1], 'transferChange': transfers[-1]})
    # 只标为探索性完成：单组前后测不能支持因果结论。
    result.update(status='EXPLORATORY_COMPLETE', outcomes={
        'scale': '1–5；如需 100 分展示可乘 20', 'participants': per_person,
        'meanChange': round(fmean(changes), 3), 'medianChange': round(median(changes), 3),
        'improvedFraction': round(sum(value > 0 for value in changes) / len(changes), 3),
        'meanTransferChange': round(fmean(transfers), 3), 'participantBootstrapMeanChange95CI': bootstrap_mean(changes),
        'bootstrapReplicates': 2000, 'bootstrapSeed': 20261125})
    return result
