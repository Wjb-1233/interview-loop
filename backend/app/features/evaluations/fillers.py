"""保守识别口头语；单字语气词须独立出现，避免命中“名额、金额”等正常词。"""
import re


def count_fillers(text: str, words) -> dict[str, int]:
    # 统计结果按“口头语 -> 出现次数”记录，只收录真正出现的词，避免 0 值噪声。
    counts = {}
    # 逐个口头语统计出现次数。
    for word in words:
        # 单字语气词必须独立出现，前后加词边界断言，避免命中“名额、金额”等正常词。
        if len(word) == 1:
            # 先 re.escape 再拼正则，允许同一语气词连续重复，如“嗯嗯”。
            matches = re.findall(r'(?<![\w])' + re.escape(word) + r'+(?![\w])', text)
            # 连续重复按字数累加，而不是按匹配段数只计一次。
            count = sum(len(match) for match in matches)
        else:
            # 多字口头语无歧义，直接按子串计数。
            count = text.count(word)
        # 只收录出现过的口头语。
        if count:
            counts[word] = count
    return counts
