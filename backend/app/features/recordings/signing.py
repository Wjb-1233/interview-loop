"""录制回放的签名链接。

浏览器播放 <video>/<audio> 时无法带 Authorization 头，所以回放地址用
短期签名（HMAC + 过期时间）代替裸 UUID：链接不可猜、会过期，
拿到链接也只能在有效期内访问。
"""

from __future__ import annotations

import hashlib
import hmac
import time

from app.core.config import settings

# 签名链接默认有效期 30 分钟
DEFAULT_TTL_SECONDS = 30 * 60


def _key() -> bytes:
    # 回放签名用独立密钥：不再复用 JWT 密钥，避免 轮换 JWT 时旧录像链接全失效 / 或 JWT 泄露殃及录像。
    # 生产环境启动校验会强制要求配置 RECORDING_SIGNING_SECRET（见 config.validate_production_settings）。
    if settings.recording_signing_secret:
        return settings.recording_signing_secret.encode("utf-8")
    # 开发环境：从 JWT 密钥派生一把与签名用途绑定的独立密钥，不直接用原值
    derived = hmac.new(b"recording-signing", settings.jwt_secret.encode("utf-8"), hashlib.sha256).digest()
    return derived


def _digest(name: str, expires: int) -> str:
    # 签名原文固定为「文件名:过期时间」，两端必须一致才能校验通过
    message = f"{name}:{expires}".encode("utf-8")
    return hmac.new(_key(), message, hashlib.sha256).hexdigest()[:32]


def sign(name: str, ttl: int = DEFAULT_TTL_SECONDS) -> tuple[str, int]:
    # 返回摘要与过期时间戳，前端需把两者一起带回
    expires = int(time.time()) + ttl
    return _digest(name, expires), expires


def verify(name: str, token: str, expires: int) -> bool:
    # 参数缺失直接判为无效，避免拿空串算摘要
    if not token or not name:
        return False
    # 超过有效期的链接一律拒绝
    if expires < int(time.time()):
        return False
    # 常量时间比较，避免通过耗时差异逐位试探签名
    expected = _digest(name, expires)
    return hmac.compare_digest(expected, token)
