"""Research materials and strict two-rater calibration; never invent human scores."""
import csv
import hashlib
import json
import random
from pathlib import Path

from app.features.evaluations.agreement import summarize
from app.features.evaluations.standards import current_standard, DIMENSION_LABELS
from app.features.training.question_catalog import QUESTIONS, CATALOG_VERSION, transfer_specs

# 评审表列顺序固定，改动会破坏已发出的表格与后续解析。
RATER_FIELDS = ["sample_id", "dimension", "conversation", "human_score", "note"]


# 统一写表工具：目录自建、BOM 兼容 Excel、列顺序可控。
def write_csv(path: Path, rows: list[dict], fields: list[str] | None = None):
    # 目标目录可能位于 private 子目录下，先建出来。
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig 写 BOM，避免 Excel 打开中文乱码；newline='' 交给 csv 自己处理行尾。
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        # 未显式给列时按首行键顺序生成，保证表头与数据一致。
        writer = csv.DictWriter(handle, fieldnames=fields or list(rows[0]))
        # 先写表头，再一次性写入全部数据行。
        writer.writeheader()
        writer.writerows(rows)


# 读表：utf-8-sig 自动吞掉 BOM，按表头映射成字典列表。
def read_csv(path: Path) -> list[dict]:
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


# 人工分解析：空白表示未填，填了就必须是 1–5 的整数，错误信息带位置便于定位表格。
def ordinal(value: str, location: str) -> int | None:
    # 空白/None 一律视为未填分，绝不当 0 处理。
    if value is None or not str(value).strip():
        return None
    # 先按浮点解析，兼容 Excel 写出的 5 或 5.0；非数字直接报错并结束异常链。
    try:
        number = float(value)
    except (ValueError, TypeError):
        raise ValueError(f'{location}: 分数必须是 1–5 整数') from None
    # 只接受 1–5 的整数值，越界或带小数都拒绝，防止人工分越界污染一致率。
    if number not in {1, 2, 3, 4, 5}:
        raise ValueError(f'{location}: 分数必须是 1–5 整数')
    return int(number)


# 按 sample_id 建索引：缺 id 或重复 id 直接报错，避免后续配对静默错位。
def indexed(rows: list[dict], name: str) -> dict[str, dict]:
    result = {}
    for row in rows:
        # 去掉首尾空白，Excel 常带不可见空格。
        identity = row.get('sample_id', '').strip()
        # 空 id 或重复 id 说明表格被改过，立即失败而不是猜测。
        if not identity or identity in result:
            raise ValueError(f'{name}: 缺少或重复 sample_id')
        result[identity] = row
    return result


# 双评审独立性校验：一致率的前提是两份表由不同的人独立填写。
def require_independent_raters(directory: Path):
    # 读匿名评审编号；文件缺失或格式坏掉会直接抛错，视为流程未走完。
    raters = json.loads((directory / 'raters.json').read_text(encoding='utf-8'))
    # 取两位评审编号并归一化，后续只比对大小写无关的字符串。
    a, b = (str(raters.get(name, '')).strip() for name in ('raterA', 'raterB'))
    # 任一为空或两者相同（忽略大小写）都拒绝：同一人填两份表算不出可信一致率。
    if not a or not b or a.casefold() == b.casefold():
        raise ValueError('raters.json 须记录两位不同评审的匿名编号，不能同一人填两份表')


# 读一份评审表并逐行核对：题目集合、维度、正文都必须与原样本完全一致，才承认其分数。
def load_rater(path: Path, expected: dict[str, dict]) -> dict[str, int | None]:
    # 读表并按 sample_id 索引（同时校验唯一性）。
    rows = indexed(read_csv(path), path.name)
    # 题目集合必须完全一致：删题等于挑分，会让一致率虚高。
    if set(rows) != set(expected):
        raise ValueError(f'{path.name}: 题目集合被改动，必须保留全部 sample_id')
    scores = {}
    for identity, row in rows.items():
        target = expected[identity]
        # 维度被换掉就无法与模型分对齐。
        if row.get('dimension') != target['dimension']:
            raise ValueError(f'{identity}: 维度不匹配')
        # 正文被改写过，分数就对应不到原样本，必须拒绝配对。
        if target.get('conversation') and row.get('conversation') != target['conversation']:
            raise ValueError(f'{identity}: 回答正文被改动，不能与原样本配对')
        # 解析人工分，空白保留 None 表示未填。
        scores[identity] = ordinal(row.get('human_score'), identity)
        # 有分却没有真实回答正文，属于凭空打分，直接拒绝。
        if scores[identity] is not None and not row.get('conversation', '').strip():
            raise ValueError(f'{identity}: 没有真实回答正文，不能填分')
    return scores


# 生成一套校准材料：公开样本、两份空白评审表、私有映射与冻结标准，全部落在同一目录。
def prepare_calibration(directory: Path) -> dict:
    # exist_ok=False：已存在的目录不允许覆盖，防止冲掉正在采集的人工分。
    directory.mkdir(parents=True, exist_ok=False)
    # 冻结当前评分标准，样本、私钥与清单共用同一个 hash，后续口径一改就能被发现。
    standard = current_standard()
    (directory / 'raters.json').write_text(json.dumps({'raterA': '', 'raterB': ''}, indent=2), encoding='utf-8')
    # 三份产物：样本正文（私有）、按维度展开的评审行、私钥映射（题号→维度/正文）。
    samples, labels, key = [], [], []
    for question in QUESTIONS:
        for case_type, answer in question['answers'].items():
            sample = {'id': question['id'] + '-' + case_type, 'familyId': question['id'],
                      'split': question['split'], 'competencyId': question['competencyId'],
                      'question': question['question'], 'answer': answer, 'caseType': case_type,
                      'source': 'AUTHORED_SYNTHETIC', 'standardHash': standard['hash']}
            samples.append(sample)
            # 用 id 哈希出分组号，评审表里不直接暴露题号，减少先验锚定带来的偏高一致。
            group = hashlib.sha256(sample['id'].encode()).hexdigest()[:12]
            # 评审只看到问答正文，不含维度与标准提示。
            conversation = f"问：{sample['question']}\n答：{answer}"
            for dimension, label in DIMENSION_LABELS.items():
                # 同一回答按四个维度各出一行，维度信息藏在私钥里，评审不可见。
                identity = group + '-' + dimension
                labels.append({'sample_id': identity, 'dimension': label, 'conversation': conversation,
                               'human_score': '', 'note': ''})
                key.append({'sample_id': identity, 'group_id': group, 'case_id': sample['id'],
                            'family_id': question['id'], 'split': sample['split'], 'dimension': label,
                            'dimension_key': dimension, 'case_type': case_type, 'model_score': '',
                            'standard_hash': standard['hash'], 'source': sample['source']})
    # 两位评审用不同的固定种子打乱顺序：彼此顺序不同，但同一份材料每次生成结果可复现。
    for rater, seed in [('a', 20261125), ('b', 20261126)]:
        # 复制后再打乱，避免第二轮拿到已被重排的列表。
        shuffled = list(labels)
        random.Random(seed).shuffle(shuffled)
        write_csv(directory / f'rater_{rater}.csv', shuffled)
    # 私钥映射单独放 private 目录，评审表与私钥分离，保证盲评。
    write_csv(directory / 'private/key.csv', key)
    private = directory / 'private'
    # 样本正文另存 jsonl：后续校验评审表正文是否被改动，全靠它还原。
    (private / 'samples.jsonl').write_text(''.join(json.dumps(item, ensure_ascii=False) + '\n' for item in samples), encoding='utf-8')
    # 冻结标准同时落机器可读版与可读版，评审按 md 阅读、程序按 json 校验。
    (directory / 'standard.json').write_text(json.dumps(standard, ensure_ascii=False, indent=2), encoding='utf-8')
    (directory / 'standard.md').write_text('# 冻结评分标准\n\n版本：' + standard['id'] + '\n\n'
        + standard['systemPrompt'] + '\n\n人工校准状态：待采集。\n', encoding='utf-8')
    # 导出题目目录时剔除答案，答案只留在私有样本里。
    catalog = [{key: value for key, value in question.items() if key != 'answers'} for question in QUESTIONS]
    (directory / 'questions.json').write_text(json.dumps({'version': CATALOG_VERSION, 'reviewStatus': 'AUTHOR_DRAFT',
        'questions': catalog, 'transferQuestions': [item for domain in ('project','transaction','cache','diagnosis') for item in transfer_specs(domain)]}, ensure_ascii=False, indent=2), encoding='utf-8')
    # 清单记录版本、hash 与样本统计，并如实标注「尚待人工评分」，不给任何训练有效性结论。
    manifest = {'schemaVersion': 1, 'standardId': standard['id'], 'standardHash': standard['hash'],
                'sampleCount': len(samples), 'questionFamilies': len(QUESTIONS),
                'developmentCases': sum(item['split'] == 'development' for item in samples),
                'holdoutCases': sum(item['split'] == 'holdout' for item in samples),
                'source': 'AUTHORED_SYNTHETIC', 'humanLabelsCollected': 0,
                'status': 'AWAITING_HUMAN_LABELS', 'reviewStatus': 'AUTHOR_DRAFT',
                'holdoutPolicy': '按题目整组划分；调参期间只使用 development。case_type 是编写意图，不是专家金标准。'}
    (directory / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    # 使用说明写清空白表只能得出「待采集」，防止把未采集的数据当成结论。
    (directory / 'README.md').write_text(
        '# 评分校准材料\n\n48 份人工编写的合成回答，不是真人数据。两位评审分别填写 rater_a.csv、rater_b.csv，只改 human_score 和 note。\n\n'
        '评分前阅读 standard.json 的四维行为锚点；每项填 1–5 整数。不得互看评分、模型分或 private 目录。\n\n'
        'private 目录由研究负责人保管。开发集与留出集按题目划分；留出集只在评分方案冻结后验收。\n\n'
        '所有人工分数留空。空白表只能得到“待采集”，不能生成一致率或训练有效性结论。题目难度与评分标准尚待真人审核。\n', encoding='utf-8')
    return manifest


def _expected_conversations(directory: Path, key: dict) -> dict:
    # Reconstruct immutable question text instead of trusting a modified rater A.
    samples = {row['id']: row for row in [json.loads(line) for line in (directory / 'private/samples.jsonl').read_text(encoding='utf-8').splitlines()]}
    expected = {}
    for identity, row in key.items():
        # case_id 指向私有样本，任何缺失都说明材料被改动，直接 KeyError 暴露问题。
        sample = samples[row['case_id']]
        expected[identity] = {'dimension': row['dimension'], 'conversation': f"问：{sample['question']}\n答：{sample['answer']}"}
    return expected


def _model_comparison(model_path: Path, selected: list, key: dict, a: dict, b: dict) -> dict | None:
    """模型分与两位评审的对照；模型结果不完整时返回 None。"""
    model = indexed(read_csv(model_path), 'model')
    if not set(selected) <= set(model):
        return None
    scores = {}
    for identity in selected:
        row = model[identity]
        if row.get('dimension') != key[identity]['dimension'] or row.get('standard_hash') != key[identity]['standard_hash']:
            raise ValueError(f'{identity}: 模型维度或评分标准版本不匹配')
        scores[identity] = ordinal(row.get('model_score'), identity)
    if any(value is None for value in scores.values()):
        return None
    return {dimension: {
        'vsRaterA': summarize([(scores[i], a[i]) for i in selected if key[i]['dimension'] == dimension]),
        'vsRaterB': summarize([(scores[i], b[i]) for i in selected if key[i]['dimension'] == dimension])}
        for dimension in DIMENSION_LABELS.values()}


def analyze_calibration(directory: Path, split: str = 'development', model_path: Path | None = None) -> dict:
    if split not in {'development', 'holdout'}:
        raise ValueError('只允许 development 或 holdout')
    key = indexed(read_csv(directory / 'private/key.csv'), 'key')
    expected = _expected_conversations(directory, key)
    a, b = load_rater(directory / 'rater_a.csv', expected), load_rater(directory / 'rater_b.csv', expected)
    selected = [identity for identity, row in key.items() if row['split'] == split]
    complete = all(a[identity] is not None and b[identity] is not None for identity in selected)
    output = {'status': 'HUMAN_LABELS_COMPLETE' if complete else 'AWAITING_HUMAN_LABELS', 'split': split,
              'answerCases': len({key[i]['group_id'] for i in selected}),
              'questionFamilies': len({key[i]['family_id'] for i in selected}),
              'expectedRatingsPerRater': len(selected),
              'raterACompleted': sum(a[i] is not None for i in selected),
              'raterBCompleted': sum(b[i] is not None for i in selected),
              'perDimension': {}, 'modelComparison': None,
              'note': '编写样本不等同真人样本；同题多种回答、同回答四维均不当作独立受试者。'}
    if not complete:
        return output
    require_independent_raters(directory)
    disagreements = []
    for dimension in DIMENSION_LABELS.values():
        ids = [i for i in selected if key[i]['dimension'] == dimension]
        output['perDimension'][dimension] = summarize([(a[i], b[i]) for i in ids])
        disagreements.extend(i for i in ids if a[i] != b[i])
    output['needsAdjudication'] = disagreements
    if model_path:
        comparison = _model_comparison(model_path, selected, key, a, b)
        if comparison is None:
            output['modelComparisonStatus'] = 'INCOMPLETE_MODEL_RESULTS'
        else:
            output['modelComparison'] = comparison
    return output
