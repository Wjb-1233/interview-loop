"""基于 pipecat 的语音对练管线（本地 STT + DeepSeek + 系统 TTS）。

作为豆包端到端语音的**备用引擎**：火山服务不可用或需要完全本地化时使用。
浏览器协议保持与原有通话页一致（二进制 PCM 16k 输入，二进制 PCM 24k 输出）。
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
from pathlib import Path

from fastapi import WebSocket

from app.core.config import settings
from app.infrastructure.ffmpeg import ffmpeg_binary

SAMPLE_RATE_IN = 16000
SAMPLE_RATE_OUT = 24000


def _synth_wav(text: str, out_wav: Path, voice: str = "Microsoft Huihui Desktop") -> None:
    # 每次合成单独建临时目录：文本与脚本都落在里面，结束后整目录删除
    work = Path(tempfile.mkdtemp())
    txt = work / "t.txt"
    ps = work / "t.ps1"
    # 压平空白并截断 200 字：系统 TTS 读超长文本会明显卡顿，换行还会被读成长停顿
    txt.write_text(" ".join(text.split())[:200], encoding="utf-8")
    # 用 PowerShell 内联脚本驱动 System.Speech：音色与输出路径靠字符串注入，不引入额外依赖
    ps.write_text(
        "Add-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        f"$s.SelectVoice('{voice}')\n"
        f"$s.SetOutputToWaveFile('{out_wav.as_posix()}')\n"
        f"$text = Get-Content -Raw -Encoding UTF8 '{txt.as_posix()}'\n"
        "$s.Speak($text)\n$s.Dispose()\n",
        encoding="utf-8",
    )
    # check=True：合成失败直接抛给调用方处理；stdout/stderr 只捕获不上屏
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps)],
        check=True,
        capture_output=True,
    )
    # 无论合成成功与否都清掉工作目录，避免临时文件长期堆积
    shutil.rmtree(work, ignore_errors=True)


def _make_serializer():
    """自定义序列化：二进制帧 = 裸 PCM，文本帧 = JSON（用于字幕）。"""
    from pipecat.frames.frames import (
        Frame,
        InputAudioRawFrame,
        InterruptionFrame,
        OutputAudioRawFrame,
        TextFrame,
        TranscriptionFrame,
    )
    from pipecat.serializers.base_serializer import FrameSerializer

    class PcmJsonSerializer(FrameSerializer):
        async def serialize(self, frame: Frame) -> str | bytes | None:
            # 下行音频帧直接吐裸 PCM：前端按 24k 单声道播放，不再包容器
            if isinstance(frame, OutputAudioRawFrame):
                return frame.audio
            # 文本帧转 JSON 走字幕通道：前端靠二进制/文本类型区分音频与字幕
            if isinstance(frame, (TextFrame, TranscriptionFrame)):
                import json

                return json.dumps({"type": "text", "text": frame.text}, ensure_ascii=False)
            return None

        async def deserialize(self, data: str | bytes) -> Frame | None:
            # 二进制帧一律当 16k 单声道 PCM 输入；空帧是客户端「打断」的哨兵值
            if isinstance(data, (bytes, bytearray)):
                if len(data) == 0:  # 空帧 = 客户端打断
                    return InterruptionFrame()
                return InputAudioRawFrame(bytes(data), SAMPLE_RATE_IN, 1)
            return None

    return PcmJsonSerializer()


def _make_transcript_tap(websocket: WebSocket, role: str):
    """把 LLM / STT 的文本直接推给浏览器做字幕（TTS 会吞掉 TextFrame）。"""
    import json

    from pipecat.frames.frames import (
        Frame,
        LLMFullResponseEndFrame,
        TTSSpeakFrame,
        TextFrame,
        TranscriptionFrame,
    )
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    class TranscriptTap(FrameProcessor):
        # 先让父类按常规处理，再旁路出一份字幕；顺序颠倒会打乱帧时序
        async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
            await super().process_frame(frame, direction)
            # 只有需要转字幕的帧才生成 payload，其余帧原样向下传
            payload = None
            if role == "assistant":
                if isinstance(frame, TTSSpeakFrame):
                    # 开场白直接走 TTS，不会变成 TextFrame，这里补上字幕
                    payload = {"type": "assistant_delta", "text": frame.text}
                elif isinstance(frame, TextFrame):
                    payload = {"type": "assistant_delta", "text": frame.text}
                # 回复结束帧让前端收尾（关光标、结束本条气泡）
                elif isinstance(frame, LLMFullResponseEndFrame):
                    payload = {"type": "assistant_end"}
            # 用户侧只推 STT 的转写文本，回推原始音频没有意义
            elif isinstance(frame, TranscriptionFrame):
                payload = {"type": "user", "text": frame.text}
            # 浏览器可能已断开：发送失败绝不能打断管线，静默丢弃即可
            if payload:
                try:
                    await websocket.send_text(json.dumps(payload, ensure_ascii=False))
                except Exception:
                    pass
            # 务必继续下传：吞掉帧会让后面的聚合器和 LLM 收不到输入
            await self.push_frame(frame, direction)

    return TranscriptTap()


def build_pipeline(websocket: WebSocket, instructions: str, opening: str = ""):
    """构造 pipecat 管线；导入放在函数内，避免未安装时影响其他功能。"""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.processors.audio.vad_processor import VADProcessor
    from pipecat.frames.frames import TTSAudioRawFrame, TTSStartedFrame, TTSStoppedFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.task import PipelineParams, PipelineTask
    from pipecat.services.openai.llm import OpenAILLMService
    from pipecat.services.tts_service import TTSService
    from pipecat.services.whisper.stt import WhisperSTTService
    from pipecat.transports.websocket.fastapi import (
        FastAPIWebsocketParams,
        FastAPIWebsocketTransport,
    )
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair,
        LLMUserAggregatorParams,
    )

    class SystemTTSService(TTSService):
        """用 Windows 中文语音合成，输出 24k 单声道 PCM。"""

        # 主动推开始/结束帧：前端才知道何时开播、何时收尾，避免拼接出杂音
        def __init__(self) -> None:
            super().__init__(sample_rate=SAMPLE_RATE_OUT, push_stop_frames=True, push_start_frame=True)

        # 生成器实现：边合成边下发，不必等整段音频生成完才开始播
        async def run_tts(self, text: str, context_id: str):
            yield TTSStartedFrame()
            # 每次朗读一个临时 wav，finally 里连同临时目录一起删掉
            wav = Path(tempfile.mkdtemp()) / "out.wav"
            try:
                # 系统 TTS 是阻塞调用，放线程池执行，事件循环继续服务其他会话
                await asyncio.to_thread(_synth_wav, text, wav, "Microsoft Huihui Desktop")
                # ffmpeg 把系统合成出的 wav 重采样成 24k 单声道 s16le 裸流
                raw = await asyncio.to_thread(
                    subprocess.run,
                    [
                        ffmpeg_binary(), "-y", "-i", str(wav),
                        "-f", "s16le", "-acodec", "pcm_s16le",
                        "-ac", "1", "-ar", str(SAMPLE_RATE_OUT), "-",
                    ],
                    capture_output=True,
                    check=True,
                )
                # 这段裸 PCM 就是最终下发给浏览器的音频，不再做容器封装
                pcm = raw.stdout
                step = int(SAMPLE_RATE_OUT * 2 * 0.02)  # 20ms
                # 按 20ms 一帧切片：前端音频队列按帧节奏播放，抖动更小
                for offset in range(0, len(pcm), step):
                    chunk = pcm[offset:offset + step]
                    if chunk:
                        yield TTSAudioRawFrame(chunk, SAMPLE_RATE_OUT, 1)
            # 合成或转码抛异常也要清掉临时 wav 目录
            finally:
                shutil.rmtree(wav.parent, ignore_errors=True)
            yield TTSStoppedFrame()

    # 双向 WS 传输：入 16k、出 24k，序列化交给自定义 serializer 决定格式
    transport = FastAPIWebsocketTransport(
        websocket=websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=SAMPLE_RATE_IN,
            audio_out_sample_rate=SAMPLE_RATE_OUT,
            serializer=_make_serializer(),
        ),
    )

    # 本地 Whisper small + int8 量化：CPU 可跑、中文够用，且不产生外部调用费用
    stt = WhisperSTTService(model="small", device="cpu", compute_type="int8", language="zh")
    # DeepSeek 走 OpenAI 兼容协议，base_url 必须补 /v1；密钥只在服务端使用
    llm = OpenAILLMService(
        api_key=settings.llm_api_key,
        base_url=f"{settings.llm_base_url.rstrip('/')}/v1",
        model=settings.llm_model,
    )
    # 系统 TTS 作为兜底：不依赖豆包额度，火山不可用时仍能出声
    tts = SystemTTSService()

    # 人设提示词一次性进上下文，后续轮次只追加消息，保持角色一致
    context = LLMContext([{"role": "system", "content": instructions}])
    # 成对的用户/助手聚合器：把语音轮次拼成 LLM 消息，并把回复回写上下文
    context_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(),
    )

    # 列表顺序即帧处理顺序：输入→VAD→STT→字幕→LLM→字幕→TTS→输出→上下文回写
    pipeline = Pipeline(
        [
            transport.input(),
            # VAD 先切人声：静音与噪声不进 STT，模型不会被空白输入触发
            VADProcessor(vad_analyzer=SileroVADAnalyzer()),
            stt,
            _make_transcript_tap(websocket, "user"),
            context_aggregator.user(),
            llm,
            _make_transcript_tap(websocket, "assistant"),
            tts,
            transport.output(),
            context_aggregator.assistant(),
        ]
    )

    # allow_interruptions 允许用户随时插话打断播报；指标关闭，统一由本服务的 metrics 统计
    task = PipelineTask(pipeline, params=PipelineParams(allow_interruptions=True, enable_metrics=False))

    # 连接建立就主动开口：客户端不必等用户先说话，保证面试官先发问
    @transport.event_handler("on_client_connected")
    async def _on_connected(_transport, _client) -> None:
        # 开场白直接走 TTS，不依赖 LLM：模型慢或超时也能保证面试官先开口
        from pipecat.frames.frames import TTSSpeakFrame

        text = opening or "你好，我是今天的面试官，请先做个自我介绍。"
        # 开场白写进上下文：否则模型不知道自己已说过这句，容易重复自介
        context.add_message({"role": "assistant", "content": text})
        # 直接入队 TTS 帧：绕过 LLM 出字延迟，模型慢或超时也能先开口
        await task.queue_frames([TTSSpeakFrame(text)])

    @transport.event_handler("on_client_disconnected")
    # 浏览器断开必须停掉任务：否则管线继续跑，白白占用语音并发槽位
    async def _on_disconnected(_transport, _client) -> None:
        await task.cancel()

    return task
