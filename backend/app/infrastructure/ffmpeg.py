import shutil
from pathlib import Path


def ffmpeg_binary() -> str:
    # 优先用仓库内置的 ffmpeg-static，保证离线与干净环境也有可执行文件
    project_root = Path(__file__).resolve().parents[3]
    bundled = project_root / "tools" / "ffmpeg" / "node_modules" / "ffmpeg-static" / "ffmpeg.exe"
    if bundled.is_file():
        return str(bundled)
    # 内置二进制缺失时回落到 PATH 里的 ffmpeg
    found = shutil.which("ffmpeg")
    # 都没有就抛错：调用方需要知道环境不完整，而不是静默降级成没有音频
    if not found:
        raise RuntimeError("找不到 ffmpeg")
    return found
