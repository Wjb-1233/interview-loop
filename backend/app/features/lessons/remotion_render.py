"""用 Remotion 渲染动态微课视频：幻灯片动画 + 中文旁白。

流程：
1. 每个分镜合成一段旁白（系统语音），量出时长
2. 把旁白拼成一条音轨（带小停顿）
3. 调用 remotion CLI 渲染 mp4，时长与音轨对齐
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import wave
from pathlib import Path

from app.infrastructure.narration import synthesize_slide
from app.features.lessons.video import WIDTH, _speak

logger = logging.getLogger(__name__)

# 仓库根目录；video/ 是 Remotion 工程所在位置
ROOT = Path(__file__).resolve().parents[4]
# Remotion 工程目录，执行 npx 时 cwd 会切到这里
VIDEO_DIR = ROOT / "video"
# Remotion 只能引用 public 下的静态资源，旁白必须复制到此
PUBLIC_DIR = VIDEO_DIR / "public"
# 段间停顿（秒），会累加进每屏停留时间
GAP_SECONDS = 0.45


def _wav_seconds(path: Path) -> float:
    # 帧数 ÷ 采样率 = 时长（秒）
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def _concat_wavs(parts: list[Path], gap: float, out_path: Path) -> float:
    """把多段 wav 用静音分隔拼成一条，返回总时长。"""
    # 采样参数取自第一段，后面用它换算静音帧数并写出输出
    params = None
    frames: list[bytes] = []
    gap_frames = 0
    # 逐段读入 PCM 数据，非末段后面补固定长度静音
    for index, part in enumerate(parts):
        with wave.open(str(part), "rb") as handle:
            # 以第一段的格式作为整轨基准，停顿按采样率换算成帧数
            if params is None:
                params = handle.getparams()
                gap_frames = int(params.framerate * gap)
            frames.append(handle.readframes(handle.getnframes()))
        # 末段之后不留静音；静音字节数 = 帧数 × 位宽 × 声道数
        if index != len(parts) - 1:
            frames.append(b"\x00" * (gap_frames * params.sampwidth * params.nchannels))
    # parts 为空时 params 仍是 None，这里直接失败，避免写出坏文件
    assert params is not None
    # 沿用第一段的参数写出，保证整轨格式一致
    with wave.open(str(out_path), "wb") as out:
        out.setparams(params)
        for chunk in frames:
            out.writeframes(chunk)
    return _wav_seconds(out_path)


def step_text(step: dict) -> str:
    """课程步骤的讲解文字：历史数据里字段名叫 detail，新数据叫 explanation。"""
    return (step.get("explanation") or step.get("detail") or "").strip()


def render_lesson(lesson: dict, out_path: Path, key: str, dimension: str = "") -> Path:
    # 统一成绝对路径：子进程的 cwd 会切到 video/，相对路径会失效
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 每堂课一个临时工作目录，存放旁白与 props.json
    work = out_path.parent / f".remotion-{key}"
    work.mkdir(parents=True, exist_ok=True)

    # 幻灯片序列：第一张是封面，之后每个步骤一张
    slides: list[tuple[str, str]] = [
        (lesson.get("title", "微课"), lesson.get("intro", "")),
    ]
    # 步骤正文截断到 110 字，避免单屏排版溢出
    for index, step in enumerate(lesson.get("steps", []), start=1):
        slides.append((step.get("title", ""), step_text(step)[:110]))

    # Remotion 只能读取 public 下的静态资源，先确保目录存在
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    # 逐张累积：音频文件名、带停顿的时长（写进 props 控制停留）、实际使用的引擎
    audio_names: list[str] = []
    durations: list[float] = []
    engines: list[str] = []

    # 逐张合成旁白：先走自定义合成，失败再退回系统语音
    for index, (title, text) in enumerate(slides):
        # 标题与正文合成一句朗读文本，限制长度以控制音频时长
        narration_text = f"{title}。{text}"[:170]
        # 封面用更轻快的情绪；任何合成异常都落到下面的降级分支
        try:
            emotion = "happy" if index == 0 else "serious"
            audio, seconds, engine = synthesize_slide(
                narration_text, work, index, style="tutor", emotion=emotion
            )
        except Exception:  # noqa: BLE001
            # 合成失败时用 Windows 系统语音兜底，保证整片仍能渲染
            audio = work / f"voice-{index}.wav"
            _speak(narration_text, audio)
            seconds = _wav_seconds(audio)
            engine = "system"

        # 复制到 public 并用相对文件名引用，Remotion 才能加载
        name = f"narration-{key}-{index}{audio.suffix}"
        shutil.copyfile(audio, PUBLIC_DIR / name)
        # 时长额外加一个段间停顿，与音轨里的静音间隔对齐
        audio_names.append(name)
        durations.append(round(seconds + GAP_SECONDS, 2))
        engines.append(engine)

    # 传给 Remotion 的渲染参数：文案、每屏时长与音频文件名
    props = {
        "title": lesson.get("title", "微课"),
        "dimension": dimension or lesson.get("dimension") or "",
        "intro": lesson.get("intro", ""),
        "steps": [
            {
                "title": step.get("title", ""),
                "detail": step_text(step),
                "example": step.get("example", ""),
            }
            for step in lesson.get("steps", [])
        ],
        # 每屏时长与音频一一对应；audioSrc 是单音轨兜底
        "slideDurations": durations,
        "audioSources": audio_names,
        "audioSrc": audio_names[0] if audio_names else None,
    }
    # props 落成临时 json，通过 --props 传给 CLI，避开命令行长度与转义问题
    props_file = work / "props.json"
    props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")

    # 找不到 npx 时仍按名字调用，让子进程报错把环境问题暴露出来
    npx = shutil.which("npx") or "npx"
    # 渲染命令：工程在 video/ 下，输出用绝对路径
    command = [
        npx,
        "remotion",
        "render",
        "src/index.tsx",
        "LessonVideo",
        str(out_path),
        f"--props={props_file}",
        "--log=error",
    ]
    # 记录关键参数，渲染异常时便于定位
    logger.info("remotion.render_start key=%s slides=%s", key, len(durations))
    # 同步调用 remotion CLI：900 秒上限防止进程挂死，捕获输出供失败诊断
    result = subprocess.run(
        command,
        cwd=str(VIDEO_DIR),
        capture_output=True,
        text=True,
        timeout=900,
        shell=False,
    )
    # 非零退出即视为失败：只截取 stderr 尾部，避免超长日志刷屏
    if result.returncode != 0:
        logger.warning("remotion.render_failed stderr=%s", (result.stderr or "")[-400:])
        raise RuntimeError("Remotion 渲染失败")

    # 按各段累计时长生成章节标记
    chapters = []
    cursor = 0.0
    # 每段起始时间 = 之前所有段时长之和
    for index, duration in enumerate(durations):
        title = lesson.get("title", "微课") if index == 0 else lesson.get("steps", [{}])[index - 1].get("title", "")
        chapters.append({"title": title, "start": round(cursor, 2), "duration": duration})
        cursor += duration
    # 章节 json 与视频同名落盘，供前端做进度定位
    (out_path.with_suffix(".json")).write_text(
        json.dumps({"chapters": chapters, "duration": round(cursor, 2)}, ensure_ascii=False),
        encoding="utf-8",
    )

    # 清理临时目录；失败也不影响已生成的产物
    shutil.rmtree(work, ignore_errors=True)
    return out_path
