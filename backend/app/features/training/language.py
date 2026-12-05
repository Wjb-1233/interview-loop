"""Conservative context checks for lightweight coaching labels."""
import re

# 识别「再说一遍」类请求的宽松模式，中英文表达都覆盖。
REPEAT_PATTERN = re.compile(r"(再说(一遍|一次)|没听清|没听懂|重复(一下|一遍)?|能再说|pardon|repeat|say that again|didn'?t catch)", re.IGNORECASE)


# 重复请求后面允许残留的语气词，留着它们仍算重复。
REPEAT_TAIL_FILLERS = "？?。.!！一下遍次吗呢可以好谢你了，,、 　"

# 判断这句话是不是在要求重复问题，而不是真实作答。
def is_repeat_request(text: str) -> bool:
    # 长句一律不算重复请求，避免误伤正常回答。
    value = (text or "").strip()
    # 超过阈值直接判否，后续的正则不再执行。
    if len(value) > 40:
        return False
    # 整句就是英文重复请求时直接命中。
    if re.fullmatch(r"(Could you )?(repeat that|pardon|say that again)[?.! ]*", value, re.IGNORECASE):
        return True
    # 逐个候选判断：像「没听清，能再说一遍吗？」这种，最左匹配「没听清」后面还挂着内容，
    # 只看最左匹配会漏判；只要有一处候选之后只剩语气词，就当重复请求。
    for match in REPEAT_PATTERN.finditer(value):
        # 匹配位置之后只剩语气词，才算纯重复请求。
        if not value[match.end():].strip(REPEAT_TAIL_FILLERS):
            return True
    return False


# 统计某个表达在文本里真正成立的出现次数。
def affirmative_occurrences(text: str, pattern) -> int:
    # 字符串模式统一编译成同一个接口，方便调用方传字符串或正则。
    compiled = re.compile(re.escape(pattern)) if isinstance(pattern, str) else pattern
    count = 0
    for match in compiled.finditer(text or ""):
        # 取前文用于判断是否被否定。
        prefix = text[max(0, match.start() - 14):match.start()]
        # 取后文用于判断是否被追问或否定。
        suffix = text[match.end():match.end() + 10]
        # 前文是否定词时说明在否认该表达，不计入命中。
        if re.search(r"(?:不(?:会|该|能|要|再|应该)?|没(?:有)?|并非|从不)[‘'\"“]?\s*$", prefix):
            continue
        # 前文是「避免/拒绝/不应该说」时说明在反对该表达。
        if re.search(r"(?:避免|拒绝|反对|不能说|不会说|不应该说).{0,6}$", prefix):
            continue
        # 后文接「是错误/不合适」说明是在批评它，不算命中。
        if re.search(r"^[’'\"”]?\s*(?:是错误|是不对|不合适|不应该)", suffix):
            continue
        if re.search(r"^[’'\"”]?\s*(?:吗|么)", suffix):
            # 疑问/确认语气（“这个话题不关我的事吗？”）是在提问，不是推卸责任
            continue
        # 排除否定与疑问之后，才计入一次真实命中。
        count += 1
    return count


# 承认不知道同时说明验证路径，才算建设性的不确定。
def constructive_uncertainty(text: str) -> bool:
    # 两个条件同时满足才成立：既坦白未知，又给出核实或验证的动作。
    return bool(re.search(r"不知道|不确定|不了解|未(?:实操|验证)|不能(?:直接)?(?:承诺|确定)", text)
                and re.search(r"(?:先|需要|会|可以).{0,12}(?:查|核实|确认|验证|测试)|验证步骤", text))
