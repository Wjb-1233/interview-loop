"""微课旁白合成。

优先级：豆包 seed-tts-2.0（支持情绪，国内网络稳定）→ edge-tts 神经声线 → 系统语音。
后者用 SSML 调语速与停顿，避免念稿感。任何一层失败都不影响整门课。
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# 讲课时用的声线：晓晓偏自然口语，云希偏沉稳男声
VOICE_MAP = {
    "tutor": ("zh-CN-XiaoxiaoNeural", "+6%", "+2Hz"),
    "coach": ("zh-CN-YunxiNeural", "+4%", "+0Hz"),
    "female": ("zh-CN-XiaoyiNeural", "+4%", "+2Hz"),
}

# 边缘合成失败后的最大尝试次数
ATTEMPTS = 4

# 豆包音色：kangkang 之外都是角色音色，适合讲课的是「天才同桌 / 爽朗少年」
DOUBAO_SPEAKERS = {
    "tutor": "saturn_zh_male_tiancaitongzhuo_tob",
    "coach": "saturn_zh_male_tiancaitongzhuo_tob",
    "female": "saturn_zh_female_bingjiaojiejie_tob",
}

# 每个角色对应的豆包情绪参数
DOUBAO_EMOTION = {
    "tutor": "gentle",
    "coach": "serious",
    "female": "gentle",
}

DOUBAO_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"


def _split_sentences(text: str, limit: int = 90) -> list[str]:
    """按标点切句，过短的片段并入上一句，让合成有自然停顿。"""
    # 先压缩连续空白，避免合成时出现长停顿
    cleaned = " ".join(str(text or "").split())
    # 空文本没有可切分的内容
    if not cleaned:
        return []

    # 第一轮：按句末标点把文本切成原始片段
    raw: list[str] = []
    buffer = ""
    for char in cleaned:
        buffer += char
        if char in "。！？；!?;":
            raw.append(buffer)
            buffer = ""
    # 结尾没有标点的残余部分也单独成句
    if buffer.strip():
        raw.append(buffer)

    # 第二轮：过短的片段并入上一句，让停顿更自然
    merged: list[str] = []
    for piece in (item.strip() for item in raw):
        if not piece:
            continue
        # 少于 6 字的碎片粘到前一句，避免碎句念起来跳
        if merged and len(piece) < 6:
            merged[-1] += piece
        else:
            merged.append(piece)

    # 第三轮：超长句子按上限硬切，控制单次合成时长
    chunks: list[str] = []
    for piece in merged:
        while len(piece) > limit:
            chunks.append(piece[:limit])
            piece = piece[limit:]
        if piece:
            chunks.append(piece)
    return chunks


def _doubao_tts(text: str, out_wav: Path, style: str, emotion: str | None = None) -> None:
    """豆包大模型语音合成：一次请求返回若干段 mp3，拼接后转 wav。"""
    import base64
    import json
    import uuid

    import httpx

    from app.core.config import settings

    # 凭证：TTS 专用配置优先，未配置时回落到实时语音的配置
    app_id = settings.doubao_tts_app_id or settings.doubao_realtime_app_id
    token = settings.doubao_tts_access_token or settings.doubao_realtime_access_token
    # 缺少凭证直接失败，由上层降级到下一个引擎
    if not app_id or not token:
        raise RuntimeError("doubao tts not configured")

    # 音色与情绪都是配置项优先，其次按角色映射，最后给默认值
    speaker = settings.doubao_tts_speaker or DOUBAO_SPEAKERS.get(style, DOUBAO_SPEAKERS["tutor"])
    emotion = emotion or settings.doubao_tts_emotion or DOUBAO_EMOTION.get(style, "gentle")

    # 请求体：待合成文本、音色、情绪与音频参数
    payload = {
        "user": {"uid": "yanjie"},
        "req_params": {
            "text": text,
            "speaker": speaker,
            "emotion": emotion,
            "audio_params": {"format": "mp3", "sample_rate": 24000, "speech_rate": 0},
        },
    }
    # 资源 ID 固定为 seed-tts-2.0，请求 ID 每次都要唯一
    headers = {
        "X-Api-App-Id": app_id,
        "X-Api-Access-Key": token,
        "X-Api-Resource-Id": "seed-tts-2.0",
        "X-Api-Request-Id": str(uuid.uuid4()),
        "Content-Type": "application/json",
    }

    # 先写明临时文件，成功后再改名交付
    mp3 = out_wav.with_suffix(".mp3")
    # 分块响应逐段累积成完整音频
    audio = bytearray()
    last_error: str | None = None
    # trust_env=False：不读取系统代理变量，保证直连稳定
    with httpx.Client(timeout=60, trust_env=False) as client:
        response = client.post(DOUBAO_URL, json=payload, headers=headers)
        # 接口按行流式返回，每行是一个独立的 JSON 片段
        for line in response.text.splitlines():
            line = line.strip()
            if not line:
                continue
            # 无法解析的行直接跳过，不影响已收到的音频
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            # data 字段是 base64 编码的 mp3 分片
            if chunk.get("data"):
                audio.extend(base64.b64decode(chunk["data"]))
            code = chunk.get("code")
            # 记录服务端返回的错误码，失败时用于定位
            if code not in (None, 0):
                last_error = str(chunk.get("message") or code)

    # 音频过短视为合成失败，交给上层降级
    if len(audio) < 2048:
        raise RuntimeError(f"doubao tts empty: {last_error or response.status_code}")

    mp3.write_bytes(bytes(audio))
    # 直接交付 mp3：浏览器与 Remotion 都能播，省掉 ffmpeg 依赖
    mp3.replace(out_wav.with_suffix(".mp3"))


def _edge_tts(text: str, out_wav: Path, style: str) -> None:
    """用 edge-tts 命令行合成，避免在长驻进程里嵌套事件循环。"""
    import sys

    # 取角色对应声线，未登记的角色回落到讲师声线
    voice, rate, pitch = VOICE_MAP.get(style, VOICE_MAP["tutor"])
    mp3 = out_wav.with_suffix(".mp3")

    # 保留最后一次异常，耗尽重试后据此报错
    last: Exception | None = None
    for attempt in range(ATTEMPTS):
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "edge_tts",
                    "--voice",
                    voice,
                    f"--rate={rate}",
                    f"--pitch={pitch}",
                    "--text",
                    text,
                    "--write-media",
                    str(mp3),
                ],
                capture_output=True,
                timeout=90,
            )
            # 退出码非 0 或产物过小都算失败，触发重试
            if result.returncode != 0 or not mp3.is_file() or mp3.stat().st_size < 2048:
                raise RuntimeError(f"edge-tts exit={result.returncode}")
            return
        # 失败时清掉半成品文件，并按次数线性退避
        except Exception as exc:  # noqa: BLE001
            last = exc
            mp3.unlink(missing_ok=True)
            logger.warning("narration.edge_retry attempt=%s error_type=%s", attempt + 1, type(exc).__name__)
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"edge-tts failed: {type(last).__name__}")


def _system_tts(text: str, out_wav: Path, style: str = "tutor") -> None:
    """系统语音兜底：用 SSML 调语速、停顿和重音，避免念稿式的平铺直叙。"""
    # 先切句；切不出句子时把整段当作一句
    sentences = _split_sentences(text) or [text]
    voice = "Microsoft Huihui Desktop"
    # 逐句构造 SSML 片段
    body: list[str] = []
    for index, sentence in enumerate(sentences):
        # 短句放慢、长句略快；相邻句子在音高上做一点起伏
        rate = "+8%" if len(sentence) <= 12 else "+2%" if len(sentence) <= 26 else "-2%"
        pitch = "+4%" if index % 2 == 0 else "+1%"
        # 短句加适度重音，长句只靠语速与音高区分
        emphasis = ' level="moderate"' if len(sentence) <= 18 else ""
        body.append(
            f'<prosody rate="{rate}" pitch="{pitch}">'
            f"<emphasis{emphasis}>{_escape(sentence)}</emphasis>"
            "</prosody><break time=\"220ms\"/>"
        )
    # 拼成完整 SSML 文档，语言固定中文
    ssml = (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-CN">'
        f'<voice name="{voice}">' + "".join(body) + "</voice></speak>"
    )

    # 用独立临时目录存放 SSML 与 PowerShell 脚本，避免相互覆盖
    workdir = Path(tempfile.mkdtemp())
    ssml_file = workdir / "ssml.xml"
    ssml_file.write_text(ssml, encoding="utf-8")
    # 脚本内容：加载 System.Speech，把 SSML 直接合成到目标 wav
    script = workdir / "tts.ps1"
    script.write_text(
        "Add-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        f"$s.SetOutputToWaveFile('{out_wav.as_posix()}')\n"
        f"$xml = Get-Content -Raw -Encoding UTF8 '{ssml_file.as_posix()}'\n"
        "$s.SpeakSsml($xml)\n"
        "$s.Dispose()\n",
        encoding="utf-8",
    )
    # 同步执行并等待音频文件落盘，失败会抛错
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        check=True,
        capture_output=True,
    )


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


def audio_duration(path: Path) -> float:
    """读取音频时长（mp3 或 wav）。"""
    from mutagen import File as MutagenFile

    # 交给 mutagen 读元信息，不依赖 ffmpeg
    audio = MutagenFile(str(path))
    # 读不到元信息就抛错，由调用方决定如何处理
    if audio is None or audio.info is None:
        raise RuntimeError(f"cannot read duration: {path.name}")
    return float(audio.info.length)


def synthesize_slide(
    text: str, workdir: Path, index: int, style: str = "tutor", emotion: str | None = None,
    *, split_text: bool = True,
) -> tuple[Path, float, str]:
    """合成一幕旁白，返回（音频文件, 秒数, 引擎）。"""
    # 是否分句合成由入参控制，分句能让停顿更自然
    sentences = (_split_sentences(text) or [text]) if split_text else [text]
    # 各句产物按顺序缓存，最后直接二进制拼接
    pieces: list[Path] = []
    engine = "doubao"

    for position, sentence in enumerate(sentences):
        base = workdir / f"slide-{index}-part{position}"
        piece: Path | None = None
        # 单句内按优先级依次降级：豆包 → edge-tts → 系统语音
        for provider, label in (("doubao", "doubao"), ("edge", "edge"), ("system", "system")):
            try:
                if provider == "doubao":
                    target = base.with_suffix(".mp3")
                    _doubao_tts(sentence, target, style, emotion)
                elif provider == "edge":
                    target = base.with_suffix(".mp3")
                    _edge_tts(sentence, target, style)
                else:
                    target = base.with_suffix(".wav")
                    _system_tts(sentence, target, style)
                # 产物太小视为无效，继续尝试下一个引擎
                if target.is_file() and target.stat().st_size > 512:
                    piece = target
                    # 只有第一句成功的引擎才作为整体引擎标记
                    engine = label if not pieces else engine
                    break
            # 单个引擎失败只记日志，不影响后续引擎
            except Exception as exc:  # noqa: BLE001
                logger.warning("narration.%s_failed error_type=%s", provider, type(exc).__name__)
        if piece:
            pieces.append(piece)

    # 所有分句都没产出音频才算整体失败
    if not pieces:
        raise RuntimeError("no narration audio produced")

    # 同格式可直接拼接；拼完删除分句临时文件
    merged = workdir / f"slide-{index}{pieces[0].suffix}"
    merged.write_bytes(b"".join(piece.read_bytes() for piece in pieces))
    for piece in pieces:
        piece.unlink(missing_ok=True)
    return merged, audio_duration(merged), engine
