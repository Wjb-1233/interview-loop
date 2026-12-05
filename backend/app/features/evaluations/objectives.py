"""客观可复现的子指标：不依赖大模型，纯规则计算。

输出的 0–1 分数会与模型评分加权，并对模型给出「已算指标」提示，
让评分有可核查的锚点，而不是全凭模型主观判断。
"""

from __future__ import annotations

import re
from collections import Counter
from app.features.evaluations.fillers import count_fillers
from app.features.training.language import affirmative_occurrences, constructive_uncertainty

FILLERS = ["然后", "就是", "那个", "其实", "反正", "所以说", "嗯", "额", "这个", "的话"]
STRUCTURE_MARKERS = ["首先", "其次", "然后", "最后", "因此", "所以", "因为", "例如", "举个例子", "总结", "一是", "二是"]
NUMBERS = re.compile(r"\d+(?:\.\d+)?\s*(?:%|ms|s|万|千|个|人|天|小时|年|月|k|K)?")
# 常见「答非所问」信号：完全不给结论的回避词
EVASIVE = ["不知道", "没想过", "无所谓", "看情况", "都行", "随便"]


def _split_sentences(text: str) -> list[str]:
    # 按中英文句末标点与换行切句，空白片段丢弃。
    return [item for item in re.split(r"[。！？!?\n]", text) if item.strip()]


def _keywords(text: str) -> set[str]:
    """粗粒度关键词：2 字以上的中文片段与英文词。"""
    # 提取 2 字以上的中文片段作为候选关键词。
    words = set(re.findall(r"[\u4e00-\u9fff]{2,}", text))
    # 英文词统一小写后并入。
    words.update(word.lower() for word in re.findall(r"[A-Za-z]{3,}", text))
    # 停用词表：功能性词汇不参与贴合度计算，否则任何回答都会命中。
    stop = {"什么", "怎么", "这个", "那个", "可以", "我们", "你们", "他们", "因为", "所以", "如果", "就是"}
    # 去掉停用词后的关键词集合。
    return {word for word in words if word not in stop}


def _bigrams(text: str) -> set[str]:
    # 去掉空白与标点，避免切分窗口被符号占位。
    clean = re.sub(r"[\s，。！？、,.!?]", "", text)
    # 相邻二字组合，用于衡量表述重合度。
    return {clean[index:index + 2] for index in range(len(clean) - 1)}


QUESTION_SIGNALS = {
    "为什么": ["因为", "考虑到", "希望", "看重", "觉得"],
    "怎么": ["先", "然后", "首先", "其次", "通过", "用", "步骤"],
    "如何": ["先", "然后", "首先", "通过", "用", "方法"],
    "多少": ["k", "元", "万", "%", "左右", "期望"],
    "什么": ["是", "指", "包括", "意思是"],
    "能不能": ["可以", "能", "能够"],
}


def answer_relevance(question: str | None, answer: str) -> float:
    """问题与回答的贴合度：关键词/二元组重合 + 问句类型是否被回应。"""
    # 空回答直接判 0，不再往下算。
    if not answer.strip():
        return 0.0
    # 没有问题文本时给中性分，不惩罚学生。
    if not question:
        return 0.5

    # 问题侧的关键词集合。
    asked = _keywords(question)
    # 关键词命中率：问题里的词有多少出现在回答中。
    hit_keywords = sum(1 for word in asked if word in answer) / max(1, len(asked))
    # 二元组重合率，补充词面之外的表达相近度。
    question_grams, answer_grams = _bigrams(question), _bigrams(answer)
    # 分母兜底 1，避免空问题导致除零。
    overlap = len(question_grams & answer_grams) / max(1, len(question_grams))

    # 默认 0.5：识别不出的问句类型给中性分。
    type_score = 0.5
    # 命中第一类问句信号就按它的期望词评判，命中即停，避免多类信号叠加。
    for marker, expected in QUESTION_SIGNALS.items():
        # 只有该信号词出现在问题里才判定。
        if marker in question:
            # 有对应回应词给满分，答非所问给很低分。
            type_score = 1.0 if any(word in answer for word in expected) else 0.2
            break

    # 长度分封顶（约 40 字即满分），避免长回答无脑占优。
    length_score = min(1.0, len(answer) / 40)
    # 短回答里出现回避词再降权；长回答里的同类表述可能只是铺垫。
    if any(word in answer for word in EVASIVE) and len(answer) < 30:
        # 回避信号只扣长度分，不直接清零。
        length_score *= 0.4

    # 加权合成：关键词 0.3、二元组 0.2、问句类型 0.35、长度 0.15。
    score = 0.3 * hit_keywords + 0.2 * overlap + 0.35 * type_score + 0.15 * length_score
    # 截断到 0–1 并保留两位小数。
    return round(min(1.0, score), 2)


def structure_ratio(text: str) -> float:
    """连接词密度：每 100 字出现几个结构标记。"""
    # 先扣空白再计长度，避免换行虚增长度。
    length = max(1, len(re.sub(r"\s", "", text)))
    # 所有结构标记出现次数的总和。
    hits = sum(text.count(marker) for marker in STRUCTURE_MARKERS)
    # 每 100 字 3 个标记视为满分；不足 40 字的短文样本太小，不给分。
    return min(1.0, hits / (length / 100) / 3) if length >= 40 else 0.0


def redundancy_ratio(text: str) -> float:
    """重复度：重复 4-gram 占全部 4-gram 的比例（越高越啰嗦）。"""
    # 去掉空白，避免换行把重复片段切断。
    clean = re.sub(r"\s", "", text)
    # 不足 8 字切不出有意义的 4-gram。
    if len(clean) < 8:
        return 0.0
    # 滑窗切 4-gram。
    grams = [clean[index:index + 4] for index in range(len(clean) - 3)]
    # 统计每个 4-gram 出现次数。
    counts = Counter(grams)
    # 只累计出现超过一次的片段，作为冗余量。
    repeated = sum(count for gram, count in counts.items() if count > 1)
    # 冗余占比，越高越啰嗦。
    return round(repeated / len(grams), 2)


def filler_density(text: str) -> float:
    # 同样先扣空白再计长度。
    length = max(1, len(re.sub(r"\s", "", text)))
    # 复用口头语计数器，保证与前端展示口径一致。
    hits = sum(count_fillers(text, FILLERS).values())
    # 每 100 字的口头语命中数。
    return round(hits / length * 100, 2)


def number_consistency(answers: list[str], resume_text: str | None) -> float:
    """回答中的数字是否与简历中存在冲突（粗检）。无数字或无简历返回 0.5 中性。"""
    # 抽出所有回答里的数字及其单位。
    numbers = [match.group(0).strip() for match in NUMBERS.finditer(" ".join(answers))]
    # 去掉单字符数字，信息量太低容易误判。
    numbers = [item for item in numbers if len(item) >= 2]
    # 没有数字就没有可比对的冲突，给中性分。
    if not numbers:
        return 0.5
    # 无简历同样给中性分。
    if not resume_text:
        return 0.5
    # 简历侧的数字集合，作为比对基准。
    resume_numbers = {match.group(0).strip() for match in NUMBERS.finditer(resume_text)}
    # 简历里没有数字，无法比对。
    if not resume_numbers:
        return 0.5
    # 简历里完全找不到的数字算潜在冲突。
    conflicts = [item for item in set(numbers) if item not in resume_numbers]
    # 冲突占比越高，一致性分越低。
    return round(1 - min(1.0, len(conflicts) / len(set(numbers))), 2)


def evasive_ratio(answers: list[str]) -> float:
    # 只统计没有建设性不确定表述的回答，避免把谨慎表达当成逃避。
    hits = sum(affirmative_occurrences(answer, word) for answer in answers
               if not constructive_uncertainty(answer) for word in EVASIVE)
    # 平均每条回答的回避次数，封顶 1。
    return round(min(1.0, hits / max(1, len(answers))), 2)


def question_type(question: str) -> str:
    # 按关键词粗分题型，顺序即优先级：先判经历，再判方案与知识，兜底为动机。
    if re.search(r"(项目|经历|做过|实习|负责|举.*例|过去.*处理)", question):
        return "EXPERIENCE"
    # 方案题信号。
    if re.search(r"(设计|方案|取舍|优化|如何处理|怎么解决|故障|场景)", question):
        return "SOLUTION"
    # 知识题信号。
    if re.search(r"(原理|区别|是什么|解释|定义|索引|复杂度|协议|事务|算法)", question):
        return "KNOWLEDGE"
    return "MOTIVATION"


def completeness(answers: list[str], questions: list[str | None] | None = None) -> float:
    """按题型检查信息槽位，数字是可选证据，不作为所有问题的必选项。"""
    # 逐条回答的完整度，最后取均值。
    results = []
    # 按题型检查信息槽位。
    for index, answer in enumerate(answers):
        # 缺问题时按“项目经历”题型兜底，避免整段无法评估。
        question = (questions[index] or "") if questions and index < len(questions) else "项目经历"
        # 先定题型，再选对应槽位。
        kind = question_type(question)
        # 每种题型的四个信息槽位：背景、做法、取舍、结果。
        patterns = {
            "EXPERIENCE": [r"项目|实习|当时|背景|负责|参与", r"我|本人|主导|负责", r"通过|实现|设计|方案|采用|做了", r"结果|提升|降低|完成|上线|达到|减少|增长|解决"],
            "KNOWLEDGE": [r"是|指|用于|表示|本质", r"因为|通过|原理|实现|机制", r"例如|比如|场景|当|在", r"但是|不同|区别|限制|代价|不适用|需要|避免"],
            "SOLUTION": [r"目标|约束|需求|首先|问题", r"方案|设计|采用|使用|通过", r"取舍|代价|但是|相比|风险|成本|缺点", r"验证|监控|测试|指标|回滚|效果|边界"],
            "MOTIVATION": [r"我|个人|希望|选择|看重", r"因为|原因|考虑|匹配|适合", r"经验|能力|经历|了解|优势|岗位", r"计划|未来|期望|目标|愿意|贡献"],
        }[kind]
        # 命中槽位比例即该条回答的完整度。
        results.append(sum(bool(re.search(pattern, answer)) for pattern in patterns) / len(patterns))
    # 取均值；无回答时返回 0。
    return round(sum(results) / len(results), 2) if results else 0.0


def compute(questions: list[str | None], answers: list[str], resume_text: str | None = None) -> dict:
    """返回四个维度的客观分（0–1）与原始指标。"""
    # 没有回答就没有可算的指标。
    if not answers:
        # 空结果让上层按缺失处理。
        return {}
    # 全篇拼接，用于重复度、结构密度等整体指标。
    text = " ".join(answers)
    # 逐轮贴合度；没有问题文本时退化为中性 0.5。
    coverage = [answer_relevance(question, answer) for question, answer in zip(questions, answers)] or [0.5]
    # 内容分 = 结构 0.45 + 数字一致 0.35 + 非回避 0.2。
    content = round(0.45 * structure_ratio(text) + 0.35 * number_consistency(answers, resume_text) + 0.2 * (1 - evasive_ratio(answers)), 2)
    # 贴合度取逐轮均值。
    relevance = round(sum(coverage) / len(coverage), 2)
    # 清晰度：重复度与口头语密度扣分，下限为 0。
    clarity = round(max(0.0, 1 - redundancy_ratio(text) * 1.5 - filler_density(text) / 20), 2)
    # 完整度按题型槽位覆盖率计算。
    complete = completeness(answers, questions)
    # 返回四个维度的客观分与原始指标，供上层加权并作为可核查锚点。
    return {
        "content": content,
        "relevance": relevance,
        "clarity": clarity,
        "completeness": complete,
        "metrics": {
            "questionTypes": [question_type(question or "") for question in questions],
            "structure": structure_ratio(text),
            "redundancy": redundancy_ratio(text),
            "fillerDensity": filler_density(text),
            "keywordCoverage": relevance,
            "evasive": evasive_ratio(answers),
        },
    }
