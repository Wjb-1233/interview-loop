"""视频面试的镜头表现分析。

用 MediaPipe FaceLandmarker（478 关键点，含虹膜）逐帧算客观指标：
出镜率、眼神稳定率、头部稳定度、表情活跃度、构图与光线。
只输出可复现的度量，不做「性格」或「外貌」评价。
"""

from __future__ import annotations

import statistics
from pathlib import Path

import cv2

MODEL_PATH = Path(__file__).resolve().parents[3] / ".models" / "face_landmarker.task"
SAMPLE_FPS = 2.0
MAX_FRAMES = 180

# FaceMesh 关键点索引
LEFT_EYE_OUTER, LEFT_EYE_INNER = 33, 133
RIGHT_EYE_OUTER, RIGHT_EYE_INNER = 263, 362
LEFT_IRIS = (468, 469, 470, 471, 472)
RIGHT_IRIS = (473, 474, 475, 476, 477)
NOSE_TIP = 1
CHIN = 152
MOUTH_LEFT, MOUTH_RIGHT = 61, 291
LIP_TOP, LIP_BOTTOM = 13, 14


def _import_mediapipe():
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    return mp, mp_python, vision


# 模块级缓存：模型加载约 17 秒，必须跨请求复用
_landmarker = None
# 复用同一个 landmarker 时，时间戳必须全局递增，否则 mediapipe 会报错
_ts_offset = 0


# 模型文件缺失时整体降级为「不可用」，而不是抛错中断主流程
def _enabled() -> bool:
    return MODEL_PATH.exists()


def _get_landmarker():
    """缓存 FaceLandmarker 实例，避免每次分析都重新加载模型（约 17 秒）。"""
    global _landmarker
    # 命中缓存直接返回；未命中才按 VIDEO 模式创建并缓存
    if _landmarker is not None:
        return _landmarker
    _mp, mp_python, vision = _import_mediapipe()
    options = vision.FaceLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
    )
    _landmarker = vision.FaceLandmarker.create_from_options(options)
    return _landmarker


def warmup() -> bool:
    """预热人脸模型；失败不影响主流程。"""
    # 预热失败只返回 False，不影响主流程
    if not _enabled():
        return False
    try:
        _get_landmarker()
        return True
    except Exception:  # noqa: BLE001
        return False


# 虹膜中心在「外眼角->内眼角」之间的归一化位置，用来判断视线是否落在镜头方向
def _iris_ratio(landmarks, iris_ids, outer: int, inner: int, axis: str) -> float | None:
    points = [landmarks[index] for index in iris_ids]
    center = (
        sum(point.x for point in points) / len(points),
        sum(point.y for point in points) / len(points),
    )
    a, b = landmarks[outer], landmarks[inner]
    # span 接近 0 说明两眼角重合无法归一，返回 None 让上层跳过该判定
    if axis == "x":
        span = b.x - a.x
        return (center[0] - a.x) / span if abs(span) > 1e-6 else None
    span = b.y - a.y
    return (center[1] - a.y) / span if abs(span) > 1e-6 else None


# 单帧几何指标：头部偏转、视线是否居中、嘴部开合与面部包围盒
def _frame_metrics(landmarks) -> dict:
    xs = [point.x for point in landmarks]
    ys = [point.y for point in landmarks]
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    # 尺寸兜底 1e-6，避免退化到零导致除零
    width, height = max(1e-6, right - left), max(1e-6, bottom - top)

    # 以双眼连线中点为参照，鼻尖相对偏移近似头部的水平(yaw)/垂直(pitch)转角
    eye_mid_x = (landmarks[LEFT_EYE_OUTER].x + landmarks[RIGHT_EYE_OUTER].x) / 2
    eye_mid_y = (landmarks[LEFT_EYE_OUTER].y + landmarks[RIGHT_EYE_OUTER].y) / 2
    yaw = (landmarks[NOSE_TIP].x - eye_mid_x) / width
    pitch = (landmarks[NOSE_TIP].y - eye_mid_y) / height

    left_ratio = _iris_ratio(landmarks, LEFT_IRIS, LEFT_EYE_OUTER, LEFT_EYE_INNER, "x")
    right_ratio = _iris_ratio(landmarks, RIGHT_IRIS, RIGHT_EYE_OUTER, RIGHT_EYE_INNER, "x")
    # 双眼虹膜都落在中间区间才算「看向镜头」，任一侧缺失即判为未对准
    eye_centered = (
        left_ratio is not None
        and right_ratio is not None
        and 0.25 <= left_ratio <= 0.75
        and 0.25 <= right_ratio <= 0.75
    )

    mouth_width = abs(landmarks[MOUTH_LEFT].x - landmarks[MOUTH_RIGHT].x) / width
    mouth_open = abs(landmarks[LIP_BOTTOM].y - landmarks[LIP_TOP].y) / height

    return {
        "yaw": yaw,
        "pitch": pitch,
        "eyeCentered": eye_centered,
        "mouth": mouth_width,
        "mouthOpen": mouth_open,
        "centerX": (left + right) / 2,
        "centerY": (top + bottom) / 2,
        "faceWidth": width,
    }


def _sample_frames(capture, fps: float, step: int, mp, landmarker) -> dict:
    """按间隔抽帧做人脸检测，累计各项逐帧指标。"""
    stats = {"frames": 0, "faces": 0, "centered": 0, "yaws": [], "pitches": [], "mouths": [],
             "centers_x": [], "centers_y": [], "brightness": []}
    index = 0
    # 采样帧数上限，防止长视频无限循环
    while stats["frames"] < MAX_FRAMES:
        ok, frame = capture.read()
        # 读到结尾或解码失败即停止，后续帧不再处理
        if not ok:
            break
        # 按步长跳帧，SAMPLE_FPS 决定实际分析密度
        if index % step == 0:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            stats["brightness"].append(float(rgb.mean()))
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            # 时间戳必须全局单调递增，否则复用的 landmarker 会直接报错
            timestamp_ms = _ts_offset + (int(index / fps * 1000) if fps else index * 40)
            result = landmarker.detect_for_video(mp_image, timestamp_ms)
            stats["frames"] += 1
            # 只有本帧检出人脸才累计姿态指标，否则只记帧数
            if result.face_landmarks:
                stats["faces"] += 1
                metrics = _frame_metrics(result.face_landmarks[0])
                stats["yaws"].append(metrics["yaw"])
                stats["pitches"].append(metrics["pitch"])
                stats["mouths"].append(metrics["mouth"])
                stats["centers_x"].append(metrics["centerX"])
                stats["centers_y"].append(metrics["centerY"])
                # 视线居中且头部偏转在小角度内，才记一次「看向镜头」
                if metrics["eyeCentered"] and abs(metrics["yaw"]) < 0.12 and abs(metrics["pitch"]) < 0.22:
                    stats["centered"] += 1
        index += 1
    return stats


# 把逐帧累计值折算成比率与波动，各分母为 0 时给安全默认值
def _summarize_frames(stats: dict) -> dict:
    frames, faces = stats["frames"], stats["faces"]
    yaws, pitches, mouths = stats["yaws"], stats["pitches"], stats["mouths"]
    # 样本不足两帧时标准差没有意义，直接给 0
    yaw_std = round(statistics.pstdev(yaws), 3) if len(yaws) > 1 else 0.0
    pitch_std = round(statistics.pstdev(pitches), 3) if len(pitches) > 1 else 0.0
    centers_x, centers_y, brightness = stats["centers_x"], stats["centers_y"], stats["brightness"]
    return {
        "faces": faces,
        "faceRatio": round(faces / frames, 3),
        # 无脸帧时按 0 处理，避免除零
        "eyeContactRatio": round(stats["centered"] / faces, 3) if faces else 0.0,
        "yawStd": yaw_std,
        "pitchStd": pitch_std,
        "headStability": round(max(0.0, 1 - min(1.0, (yaw_std + pitch_std) * 5)), 3),
        "mouthVariation": round(statistics.pstdev(mouths), 4) if len(mouths) > 1 else 0.0,
        "centerOffset": (
            round(((statistics.fmean(centers_x) - 0.5) ** 2 + (statistics.fmean(centers_y) - 0.5) ** 2) ** 0.5, 3)
            if centers_x else 0.5
        ),
        "brightness": round(statistics.fmean(brightness), 1) if brightness else 0.0,
    }


# 阈值化生成可执行的镜头建议，只针对可复现的度量、不评价外貌
def _camera_tips(summary: dict) -> list[str]:
    tips: list[str] = []
    face_ratio, eye_contact = summary["faceRatio"], summary["eyeContactRatio"]
    if face_ratio < 0.85:
        tips.append(f"出镜率 {round(face_ratio * 100)}%，有相当时间没对准镜头")
    if eye_contact < 0.6:
        tips.append(f"眼神在镜头上的时间只有 {round(eye_contact * 100)}%，看屏幕会让对方觉得没交流")
    if summary["headStability"] < 0.6:
        tips.append("头部晃动偏多，回答时尽量让脸保持在画面中间")
    if summary["centerOffset"] > 0.12:
        tips.append("面部偏离画面中心，建议把摄像头调到与眼睛平齐")
    if summary["brightness"] < 70:
        tips.append("画面偏暗，补光或面向窗户会更清楚")
    if summary["mouthVariation"] < 0.004 and summary["faces"] > 5:
        tips.append("表情几乎没变化，适当放松面部会更自然")
    return tips


def analyze_video(path: Path) -> dict:
    """逐帧采样分析，返回镜头指标与一句整体判断。"""
    global _ts_offset
    # 打不开属于常见输入问题，直接返回不可用而不是抛异常
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        return {"available": False, "reason": "视频无法打开或格式不支持", "tips": []}
    # 元数据可能缺失，各项都给回退值，保证后续计算不炸
    fps = capture.get(cv2.CAP_PROP_FPS) or 25.0
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    duration = total / fps if fps else 0

    # 由目标采样率反推跳帧步长，至少为 1
    step = max(1, int(round(fps / SAMPLE_FPS)))
    # 模型缺失时先释放句柄再返回，避免文件被占用
    if not _enabled():
        capture.release()
        return {
            "available": False,
            "reason": "未安装人脸模型（.models/face_landmarker.task）",
            "durationSeconds": round(duration, 1),
            "resolution": [width, height],
        }

    mp, mp_python, vision = _import_mediapipe()
    # 复用缓存的 landmarker，时间戳续接模块级偏移
    stats = _sample_frames(capture, fps, step, mp, _get_landmarker())
    # 分析结束立即释放句柄
    capture.release()
    # 为下一次分析抬高时间戳起点并留 1 秒余量
    _ts_offset += int(duration * 1000) + 1000

    # 一帧都没解出来说明源文件损坏，按不可用处理
    if stats["frames"] == 0:
        return {"available": False, "reason": "视频无法解码"}

    summary = _summarize_frames(stats)
    return {
        "available": True,
        "durationSeconds": round(duration, 1),
        "resolution": [width, height],
        "sampledFrames": stats["frames"],
        "faceRatio": summary["faceRatio"],
        "eyeContactRatio": summary["eyeContactRatio"],
        "headStability": summary["headStability"],
        "yawStd": summary["yawStd"],
        "pitchStd": summary["pitchStd"],
        "mouthVariation": summary["mouthVariation"],
        "centerOffset": summary["centerOffset"],
        "brightness": summary["brightness"],
        "tips": _camera_tips(summary),
    }
