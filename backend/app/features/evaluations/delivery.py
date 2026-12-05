"""表达节奏分析：用 faster-whisper 拿到词级时间戳，算出语速与停顿。

只用本地模型，不产生额外 API 费用；GPU 可用时用 int8_float16，否则回退 CPU。
"""

from __future__ import annotations

import logging
import os
import re
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

FILLERS = ["然后", "就是", "那个", "其实", "反正", "所以说", "嗯", "额", "这个", "的话"]
PAUSE_THRESHOLD = 0.6  # 秒，超过即视为停顿
# 模型缓存固定在仓库内的 .models，避免污染用户主目录。
MODEL_DIR = Path(__file__).resolve().parents[3] / ".models"

# 默认走国内镜像下载模型；环境里已显式设置时不覆盖。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")


def warmup() -> bool:
    """预热语音模型；失败不影响主流程。"""
    try:
        # 触发一次加载；lru_cache 保证真正加载只发生一次。
        _model()
        return True
    # 预热失败属于可接受的降级：只影响首次分析耗时，不能阻断主流程。
    except Exception:  # noqa: BLE001
        return False


@lru_cache(maxsize=1)
def _model():
    """默认 CPU int8（稳定、无需 CUDA 运行时）；设置 WHISPER_DEVICE=cuda 可切 GPU。"""
    # 延迟导入：模型库较重，没用到表达分析时不必拖慢启动。
    from faster_whisper import WhisperModel

    # 模型规格与设备都可用环境变量覆盖，默认 small + CPU。
    size = os.environ.get("WHISPER_MODEL", "small")
    # 设备名小写化，兼容 WHISPER_DEVICE=CUDA 这类写法。
    device = os.environ.get("WHISPER_DEVICE", "cpu").lower()
    # download_root 指到仓库内目录；允许首次联网下载。
    settings = {"download_root": str(MODEL_DIR), "local_files_only": False}
    # GPU 分支：int8_float16 兼顾速度与显存。
    if device == "cuda":
        try:
            # 优先尝试 GPU。
            return WhisperModel(size, device="cuda", compute_type="int8_float16", **settings)
        # 模型降级：缺 CUDA 运行时等异常在这里吞掉并落回 CPU，绝不向外抛。
        except Exception as exc:  # pragma: no cover
            # 只记录异常类型名，避免日志里出现音频路径等隐私信息。
            logger.warning("delivery.cuda_unavailable error_type=%s", type(exc).__name__)
    # CPU int8 + 4 线程：慢但一定可用的兜底路径。
    return WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=4, **settings)


def analyze(audio_path: str | Path) -> dict:
    """返回语速、停顿、填充词等指标；失败时返回空字典而不是抛错。"""
    try:
        # 词级时间戳是算语速与停顿的前提；vad_filter 去静音，beam_size=1 换速度。
        segments, info = _model().transcribe(
            str(audio_path),
            language="zh",
            word_timestamps=True,
            vad_filter=True,
            beam_size=1,
        )
        # 拍平成 (词, 开始秒, 结束秒, 置信度) 列表，后续只依赖这个结构。
        words: list[tuple[str, float, float, float]] = []
        # 逐段收集词。
        for segment in segments:
            # 段内可能没有词（纯噪声段），按空列表处理。
            for word in segment.words or []:
                # 词两端空白必须裁掉，否则会污染填充词统计。
                text = (word.word or "").strip()
                # 空白词直接丢弃。
                if text:
                    words.append((text, float(word.start), float(word.end), float(getattr(word, "probability", 0.0) or 0.0)))
    # 外部模型调用失败的统一出口：本次不产出指标，也不向上抛错。
    except Exception as exc:  # pragma: no cover - 模型或音频问题
        logger.warning("delivery.analyze_failed error_type=%s", type(exc).__name__)
        # 空字典表示本次没有表达节奏数据，调用方按缺失处理。
        return {}

    # 没识别出任何词就没有统计意义，同样按缺失处理。
    if not words:
        return {}

    # 全文拼接，用于字数与填充词统计。
    text = "".join(word[0] for word in words)
    # 只统计汉字：英文与标点不计入语速，保证口径统一。
    hanzi = len(re.findall(r"[\u4e00-\u9fff]", text))
    # 首词开始到末词结束作为总时长。
    start, end = words[0][1], words[-1][2]
    # 下限 0.001 秒，防止后续除法除以零。
    duration = max(0.001, end - start)

    # 停顿列表：相邻词之间超过阈值的静音即记一条。
    pauses: list[dict] = []
    # 逐对比较相邻词。
    for index in range(1, len(words)):
        # 前一词结束到后一词开始之间的静音时长。
        gap = words[index][1] - words[index - 1][2]
        # 只有超过阈值才算停顿，避免把正常换气算进去。
        if gap >= PAUSE_THRESHOLD:
            pauses.append({"start": round(words[index - 1][2], 2), "end": round(words[index][1], 2), "seconds": round(gap, 2)})

    # 停顿总时长，用于扣除非发声时间。
    pause_total = sum(item["seconds"] for item in pauses)
    # 实际发声时长，下限防止除零。
    speaking = max(0.001, duration - pause_total)
    # 局部导入：填充词识别与表达分析解耦，避免模块加载时互相牵连。
    from app.features.evaluations.fillers import count_fillers
    # 与 fillers 模块共用同一套口头语判定口径。
    filler_hits = count_fillers(text, FILLERS)

    return {
        "durationSeconds": round(duration, 1),
        "charCount": hanzi,
        "speechRate": round(hanzi / duration * 60, 1),          # 字/分钟（含停顿）
        "articulationRate": round(hanzi / speaking * 60, 1),     # 字/分钟（不含停顿）
        "pauseCount": len(pauses),
        "pauseTotalSeconds": round(pause_total, 1),
        "longestPause": max((item["seconds"] for item in pauses), default=0.0),
        # 只回传前 10 个停顿与前 400 个词，避免响应体过大。
        "pauses": pauses[:10],
        "fillerTotal": sum(filler_hits.values()),
        "topFillers": sorted(
            ({"word": word, "count": count} for word, count in filler_hits.items()),
            key=lambda item: item["count"],
            reverse=True,
        )[:3],
        "text": text[:600],
        "words": [
            {"start": round(item[1], 2), "end": round(item[2], 2), "text": item[0], "p": round(item[3], 2)}
            for item in words
        ][:400],
    }
