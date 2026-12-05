"""把一门微课渲染成带中文配音的 mp4（幻灯片 + TTS + ffmpeg 合成）。

用法：
    python -m app.features.lessons.video <lesson.json>
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.infrastructure.ffmpeg import ffmpeg_binary as _ffmpeg

logger = logging.getLogger(__name__)

# 幻灯片画布尺寸（16:9），所有绘制坐标都基于它
WIDTH, HEIGHT = 1600, 900
# 候选中文字体，按顺序取第一个存在的（Windows 自带字体）
FONT_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
]
# 找不到字体时留 None，交给 _font 退回 Pillow 内置字体
FONT_BOLD = next((path for path in FONT_CANDIDATES if Path(path).exists()), None)

# 配色：米白渐变底、墨色正文、赭石强调、浅灰分隔线
BG_TOP = (250, 248, 243)
BG_BOTTOM = (240, 236, 227)
INK = (28, 27, 24)
INK_SOFT = (92, 87, 79)
ACCENT = (178, 92, 44)
LINE = (214, 208, 197)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    # 粗体优先用加粗字体文件，否则固定用第一个候选
    path = FONT_BOLD if bold else FONT_CANDIDATES[0]
    # 没有可用字体时退回内置位图字体，避免缺字体直接崩溃
    if path is None:
        return ImageFont.load_default()
    return ImageFont.truetype(path, size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    # 按像素宽度逐字累加折行，中英文混排都能正确断行
    lines: list[str] = []
    # 先按显式换行拆段，段内再按宽度折行
    for paragraph in text.split("\n"):
        # 空段落保留为空行，维持原有版面间距
        if not paragraph.strip():
            lines.append("")
            continue
        # 当前行的缓冲区
        current = ""
        for char in paragraph:
            candidate = current + char
            # 超出宽度就收行，当前字符作为新行开头
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = char
        # 循环结束后缓冲区里剩下的字不能丢
        if current:
            lines.append(current)
    return lines


def _background() -> Image.Image:
    # 先铺纯色底，再逐行覆盖出纵向渐变
    image = Image.new("RGB", (WIDTH, HEIGHT), BG_TOP)
    draw = ImageDraw.Draw(image)
    # 每一行按纵向比例在三通道上做线性插值
    for y in range(HEIGHT):
        ratio = y / HEIGHT
        color = tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * ratio) for i in range(3))
        # 用 1px 横线逐行拼出渐变背景
        draw.line([(0, y), (WIDTH, y)], fill=color)
    return image


def _slide(kind: str, title: str, subtitle: str, body: list[str], footer: str) -> Image.Image:
    # 先铺底图，再逐层绘制页眉、正文与页脚
    image = _background()
    draw = ImageDraw.Draw(image)

    # 页眉：品牌名与分隔线
    draw.text((96, 74), "言阶 · 微课", font=_font(26), fill=INK_SOFT)
    draw.line([(96, 132), (WIDTH - 96, 132)], fill=LINE, width=2)

    # 封面版式：大标题最多两行，下接介绍文字
    if kind == "cover":
        y = 236
        # 标题折行后只取前两行，防止溢出画布
        for part in _wrap(draw, title, _font(70, True), WIDTH - 200)[:2]:
            draw.text((96, y), part, font=_font(70, True), fill=INK)
            y += 96
        # 介绍文字逐行排版，超宽再折行
        y += 26
        for line in body:
            for part in _wrap(draw, line, _font(32), WIDTH - 200):
                draw.text((96, y), part, font=_font(32), fill=INK_SOFT)
                y += 50
        draw.text((96, HEIGHT - 120), footer, font=_font(26), fill=INK_SOFT)
        return image

    # 步骤序号：右上角浅色大号
    draw.text((WIDTH - 96, 170), title, font=_font(128, True), fill=(231, 225, 214), anchor="ra")
    # 步骤标题
    draw.text((96, 246), subtitle, font=_font(50, True), fill=INK)

    # 正文按行排版：「」包裹的示例单独画成色块，其余按普通段落
    y = 360
    for line in body:
        # 示例文案放进浅色圆角框，最多三行
        if line.startswith("「"):
            wrapped = _wrap(draw, line, _font(30), WIDTH - 260)
            # 超长示例截断，末行补省略号
            if len(wrapped) > 3:
                wrapped = wrapped[:3]
                wrapped[-1] = wrapped[-1][:-1] + "…"
            # 先算底框高度再画框，行高固定 44
            box_height = len(wrapped) * 44 + 36
            draw.rounded_rectangle([(96, y - 10), (WIDTH - 96, y + box_height)], radius=16, fill=(238, 233, 224))
            for index, part in enumerate(wrapped):
                draw.text((124, y + 6 + index * 44), part, font=_font(30), fill=INK_SOFT)
            y += box_height + 30
            continue
        # 要点行用更浅的颜色与其他正文区分
        for part in _wrap(draw, line, _font(32), WIDTH - 200):
            draw.text((96, y), part, font=_font(32), fill=INK_SOFT if part.startswith("要点") else INK)
            y += 50
        y += 22

    # 页脚固定在最底部
    draw.text((96, HEIGHT - 96), footer, font=_font(24), fill=INK_SOFT)
    return image


def _speak(text: str, out_wav: Path) -> None:
    """用系统中文语音合成，离线可用。

    文本单独写成 UTF-8 文件，由 PowerShell 读入，避免中文进入脚本引号导致解析失败。
    """
    # 每次合成用独立临时目录，避免脚本与文本互相覆盖
    workdir = Path(tempfile.mkdtemp())
    # 文本单独落盘再由 PowerShell 以 UTF-8 读入，规避命令行引号转义问题
    text_file = workdir / "text.txt"
    text_file.write_text(" ".join(text.split()), encoding="utf-8")
    # 生成一次性脚本调用 System.Speech，离线可用
    script = workdir / "tts.ps1"
    script.write_text(
        "Add-Type -AssemblyName System.Speech\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        "$s.SelectVoice('Microsoft Huihui Desktop')\n"
        "$s.Rate = 0\n"
        f"$s.SetOutputToWaveFile('{out_wav.as_posix()}')\n"
        f"$text = Get-Content -Raw -Encoding UTF8 '{text_file.as_posix()}'\n"
        "$s.Speak($text)\n"
        "$s.Dispose()\n",
        encoding="utf-8",
    )
    # check=True：合成失败立即抛错，由调用方决定是否降级
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        check=True,
        capture_output=True,
    )


def _media_duration(path: Path) -> float:
    """读取媒体时长（秒）：优先 ffprobe，没有就用 ffmpeg -i 解析，失败返回 0。"""
    import re

    # 优先用 ffprobe 取精确时长，没有 ffprobe 就解析 ffmpeg -i 的日志
    try:
        # ffprobe 通常与 ffmpeg 同目录，找不到再退回 PATH 查找
        ffmpeg = _ffmpeg()
        probe = Path(ffmpeg).with_name("ffprobe.exe" if ffmpeg.endswith(".exe") else "ffprobe")
        if probe.exists() or shutil.which("ffprobe"):
            binary = str(probe) if probe.exists() else "ffprobe"
            # ffprobe 直接输出秒数，比解析日志可靠
            result = subprocess.run(
                [binary, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                capture_output=True,
                text=True,
                check=True,
            )
            return float(result.stdout.strip() or 0)
        # ffmpeg 没有直接输出时长的选项，只能从 stderr 里正则抠 Duration
        result = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True, text=True)
        match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", result.stderr)
        # 时:分:秒 换算成秒
        if match:
            hours, minutes, seconds = match.groups()
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    # 任何异常都不上抛，统一返回 0，由调用方兜底
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def build_video(lesson: dict, out_path: Path) -> Path:
    # 中间产物（png/wav/mp4/清单）全放临时目录，结束时统一清理
    out_path.parent.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp())
    # 解析 ffmpeg 可执行文件路径（可能来自项目内置二进制）
    ffmpeg = _ffmpeg()
    # 记录每段 mp4，供无损拼接与章节计算
    segments: list[Path] = []

    # 第一幕固定是封面：标题 + 简介
    scenes: list[dict] = [
        {
            "kind": "cover",
            "title": lesson.get("title", "微课"),
            "subtitle": "",
            "body": [lesson.get("intro", "")[:120]],
            "say": f"{lesson.get('title', '')}。{lesson.get('intro', '')}",
        }
    ]
    # 每个步骤一幕：讲解做正文，示例与练习各占一行
    for index, step in enumerate(lesson.get("steps", []), start=1):
        # 兼容历史字段名 detail 与新的 explanation
        lines = [step.get("explanation") or step.get("detail") or ""]
        # 示例用「」包起来，渲染时会被画成色块
        if step.get("example"):
            lines.append(f"「{step['example']}」")
        # 练习要点以「要点」开头，渲染时用浅色区分
        if step.get("practice"):
            lines.append(f"要点：{step['practice']}")
        scenes.append(
            {
                "kind": "step",
                "title": f"0{index}",
                "subtitle": step.get("title", ""),
                "body": lines,
                "say": f"第{index}步，{step.get('title', '')}。{step.get('explanation') or step.get('detail') or ''}",
            }
        )

    # 逐幕渲染：画图 → 合成旁白 → 静帧音频合成为一段 mp4
    for index, scene in enumerate(scenes):
        # 生成当前幕的幻灯片图片
        image = _slide(scene["kind"], scene["title"], scene["subtitle"], scene["body"], "言阶 · 面试沟通训练")
        png = workdir / f"slide-{index}.png"
        image.save(png, "PNG")
        # 旁白截断到 220 字，避免单段音频过长拖慢整体
        wav = workdir / f"voice-{index}.wav"
        _speak(scene["say"][:220], wav)
        segment = workdir / f"seg-{index}.mp4"
        # -loop 1 + -shortest：画面长度跟随音频；check=True 失败即抛错，不产出坏片段
        subprocess.run(
            [
                ffmpeg, "-y", "-loop", "1", "-i", str(png), "-i", str(wav),
                "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac",
                "-pix_fmt", "yuv420p", "-shortest", "-vf", f"scale={WIDTH}:{HEIGHT}",
                str(segment),
            ],
            check=True,
            capture_output=True,
        )
        segments.append(segment)

    # 用 concat 清单把各段按顺序无损拼接成整片
    listing = workdir / "concat.txt"
    listing.write_text("\n".join(f"file '{segment.as_posix()}'" for segment in segments), encoding="utf-8")
    # -c copy 不重新编码，速度快且避免二次压缩损失
    subprocess.run(
        [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(out_path)],
        check=True,
        capture_output=True,
    )
    # 逐段读取真实时长累加，生成章节信息
    chapters = []
    cursor = 0.0
    # 封面用课程标题，其余用对应步骤标题
    for index, segment in enumerate(segments):
        duration = _media_duration(segment)
        title = lesson.get("title", "微课") if index == 0 else lesson.get("steps", [{}])[index - 1].get("title", "")
        chapters.append({"title": title, "start": round(cursor, 2), "duration": round(duration, 2)})
        cursor += duration
    # 章节 json 与视频同名落盘，供前端定位播放进度
    out_path.with_suffix(".json").write_text(
        json.dumps({"chapters": chapters, "duration": round(cursor, 2)}, ensure_ascii=False),
        encoding="utf-8",
    )
    # 清理临时目录；失败也不影响已生成的产物
    shutil.rmtree(workdir, ignore_errors=True)
    return out_path


def lesson_key(lesson: dict) -> str:
    # 稳定序列化（字段排序）后取 sha256 前 16 位，作为内容级缓存键
    raw = json.dumps(lesson, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


if __name__ == "__main__":
    import sys

    from app.core.config import settings

    # 从命令行给出的 json 文件读取课程内容
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    # 输出到配置目录，文件名用内容哈希保证同内容不重复渲染
    target = settings.lesson_video_dir_path / f"{lesson_key(payload)}.mp4"
    # 直接跑 Python/ffmpeg 引擎
    build_video(payload, target)
    print(target)


def render_video_with_fallback(
    engine: str, lesson: dict, target: Path, key: str, dimension: str = ""
) -> tuple[str, Path, str]:
    """渲染微课；remotion 失败（没装 Node / 渲染报错）时回退到 Python 引擎。

    返回 (实际引擎, 实际文件, 实际 key)。
    """
    # 只有显式选 remotion 才走 Node 渲染链
    if engine == "remotion":
        try:
            from app.features.lessons.remotion_render import render_lesson

            # 渲染成功即直接返回 remotion 产物
            render_lesson(lesson, target, key, dimension)
            return "remotion", target, key
        except Exception as exc:  # noqa: BLE001
            # 没装 Node、CLI 超时或非零退出，都统一降级到 Python 引擎
            logger.warning("lesson.remotion_failed error_type=%s", type(exc).__name__)
            # 换一个带后缀的 key，避免覆盖失败时留下的半成品
            fallback_key = f"{key}-python"
            fallback_target = target.with_name(f"{fallback_key}.mp4")
            build_video(lesson, fallback_target)
            return "python-fallback", fallback_target, fallback_key

    # 非 remotion 引擎直接走 Python/ffmpeg 实现
    build_video(lesson, target)
    return "python", target, key
