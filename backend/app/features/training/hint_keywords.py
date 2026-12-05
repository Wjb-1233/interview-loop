"""提示卡关键词：从当前问题切名词性片段，场景固定标签只做兜底。

项目没有分词依赖，切分只依赖标点与功能词边界，因此每个保留下来的片段都是完整的
语义单元：宁可少取一个词，也不把「增长和留存冲」这种被截断的残词放进提示卡。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

# 提示卡最多展示的关键词数。
MAX_KEYWORDS = 6
# 题目本身最多贡献的关键词数。
QUESTION_TERM_LIMIT = 4
# 场景固定标签最多补两个。
SCENE_TERM_LIMIT = 2
# 片段最短长度，用于过滤单字噪声。
MIN_LENGTH = 2
# 题目关键词不足这个数时，先补维度词，保证提示卡还贴着评分维度
MIN_KEYWORDS = 3

# 疑问词与功能词：出现的位置就是切分边界，本身不进关键词
_STOPWORDS = (
    "为什么", "怎么办", "怎么样", "什么", "怎么", "如何", "哪些", "哪个", "多少",
    "是否", "以及", "还是", "或者", "就是", "会不会", "能不能", "可不可以", "如果",
    "那么", "这个", "那个", "一个", "一下", "一些", "你们", "我们", "他们", "自己",
    "介绍", "说说", "谈谈", "讲讲", "请",
    "的", "了", "和", "与", "及", "在", "是", "吗", "呢", "吧", "啊", "你", "您",
    "我", "他", "她", "它", "们", "把", "被",
)
# 按长度倒序拼接，保证「为什么」先于「什么」匹配（最长优先）。
_STOPWORD_RE = re.compile("|".join(sorted((re.escape(item) for item in _STOPWORDS), key=len, reverse=True)))
# 片段首尾的虚词与时间/方位词：去掉它们才留下名词性子串（「留存冲突时」→「留存冲突」）
_EDGE_CHARS = "的了和与及在是时后前中上下里呢吗吧啊你您我他她它们个些更把被"
# 片段尾部的动词残留（「复盘出」→「复盘」）：只在片段还剩 3 字以上时削，避免削掉「产出」
_TRAILING_VERBS = "出掉起到说完做看想管去来"
# 中英文标点与空白都当作切分边界。
_SEGMENT_RE = re.compile(r"[，。！？；：、,.?!;:\s()（）\[\]【】《》“”\"'`‘’「」/\\|—~·]+")
# 英文词模式，保留 DAU/ARPU 这类缩写与 C++ 之类写法。
_EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#.]*")
# 英文虚词表，切分后直接丢弃。
_EN_STOPWORDS = frozenset(
    """
    a an the of to in on at for with about and or but is are was were be been being
    do does did you your me my we our i it its this that these those tell describe give
    can could would should will what how why when which who whom whose time times some any
    there here have has had not
    """.split()
)

# 维度兜底词：题目本身切不出足够关键词时，用评分维度对应的答题抓手补位
_DIMENSION_TERMS: dict[str, tuple[str, ...]] = {
    "内容与逻辑": ("结论", "依据"),
    "贴合问题": ("问题要点",),
    "信息完整": ("背景", "结果"),
    "表达干净": ("结论先行",),
}


def _subsumed(terms: Sequence[str], candidate: str) -> bool:
    """候选与已有词互为子串（增长 / 增长与留存）时只保留一个，避免同义堆叠。"""
    # 统一小写后再比，英文缩写不受大小写影响。
    lowered = candidate.lower()
    for term in terms:
        current = term.lower()
        if lowered in current or current in lowered:
            return True
    return False


# 去重后追加，返回是否真的加进去了。
def _append(terms: list[str], candidate: str) -> bool:
    # 已存在词或互为子串时不再追加，避免同义堆叠。
    if _subsumed(terms, candidate):
        return False
    terms.append(candidate)
    return True


# 从片段里取英文词并过滤虚词与过短词。
def _english_terms(segment: str) -> list[str]:
    terms = []
    # 逐个候选词处理，保留原大小写。
    for match in _EN_WORD_RE.findall(segment):
        word = match.strip(".")
        # DAU / ARPU 这类缩写保留原大小写，只丢掉不足两字符的噪声
        if len(word) < MIN_LENGTH or word.lower() in _EN_STOPWORDS:
            continue
        terms.append(word)
    return terms


# 按功能词切分，再削掉首尾虚词与残留动词。
def _chinese_terms(segment: str) -> list[str]:
    terms = []
    # 功能词即切分边界，本身不进关键词。
    for chunk in _STOPWORD_RE.split(segment):
        # 去掉首尾虚词，留下名词性子串。
        chunk = chunk.strip(_EDGE_CHARS)
        # 只剩三字以上时才削尾部动词残留，避免把「产出」削成「产」。
        while len(chunk) > MIN_LENGTH and chunk[-1] in _TRAILING_VERBS:
            chunk = chunk[:-1].strip(_EDGE_CHARS)
        chunk = chunk.strip()
        # 不含汉字的片段交给英文分支，这里直接跳过。
        if not re.search(r"[\u4e00-\u9fa5]", chunk):
            continue
        # 仍然过短的片段丢弃，宁可少取也不留残词。
        if len(chunk) < MIN_LENGTH:
            continue
        terms.append(chunk)
    return terms


def extract_terms(question: str, limit: int = QUESTION_TERM_LIMIT) -> list[str]:
    """按标点与功能词把问题切成片段，返回前 limit 个名词性片段。"""
    # 累加结果，命中上限即提前返回。
    terms: list[str] = []
    # 先按标点切大段，避免跨句拼出残词。
    for segment in _SEGMENT_RE.split(question or ""):
        if not segment.strip():
            continue
        # 英文词与中文词在同一片段内一起入列。
        for term in _english_terms(segment) + _chinese_terms(segment):
            # 够数就提前结束，后面的片段不再处理。
            if _append(terms, term) and len(terms) >= limit:
                return terms
    return terms


# 清洗场景标签：统一斜杠两侧空白并去掉首尾虚词。
def _clean_label(label: str | None) -> str:
    # 先消掉斜杠两侧的空格。
    text = re.sub(r"\s*/\s*", "/", (label or "").strip())
    text = re.sub(r"\s+", " ", text).strip(_EDGE_CHARS + " /")
    # 去掉标点后不足两字的标签直接作废。
    return text if len(re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5]", "", text)) >= MIN_LENGTH else ""


def build_hint_keywords(
    question: str,
    *,
    dimension: str = "",
    scene_terms: Sequence[str | None] = (),
) -> list[str]:
    """题目关键词优先（<=4），不足时补维度词，场景固定标签最后兜底且最多 2 个。"""
    # 先用题目关键词打底。
    keywords = extract_terms(question)
    # 不足三个时用评分维度对应的答题抓手补位。
    for term in _DIMENSION_TERMS.get(dimension or "", ()):
        if len(keywords) >= MIN_KEYWORDS:
            break
        _append(keywords, term)
    # 场景标签的配额，避免固定标签挤掉题目词。
    used = 0
    # 场景标签只做兜底，最多两个；重复或被包含的跳过。
    for label in scene_terms:
        if used >= SCENE_TERM_LIMIT or len(keywords) >= MAX_KEYWORDS:
            break
        cleaned = _clean_label(label)
        if not cleaned:
            continue
        if _append(keywords, cleaned):
            used += 1
    return keywords[:MAX_KEYWORDS]
