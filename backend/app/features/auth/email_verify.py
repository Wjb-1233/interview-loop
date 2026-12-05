"""邮箱验证：注册后发链接，未验证时限制开始训练。

令牌用短期 JWT（用途字段 typ=verify），不需要额外表；验证成功写回 users.email_verified。
"""

from __future__ import annotations

import logging

import jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.db.models import User
from app.infrastructure import mailer

logger = logging.getLogger(__name__)


# 生成用途为 verify 的短期 JWT，sub 存用户 id，不额外建表
def _sign(user: User) -> str:
    from datetime import datetime, timedelta, timezone

    # 声明签发方、受众与时间戳，与 decode 时的校验项一一对应
    payload = {
        "sub": user.id,
        "typ": "verify",
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": datetime.now(timezone.utc),
        # 有效期由配置控制，过期后必须重新发信
        "exp": datetime.now(timezone.utc) + timedelta(hours=settings.email_verification_hours),
    }
    # 用统一密钥与配置算法签名，防止令牌被伪造
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


# 发送验证邮件；SMTP 未配置直接返回 False，由调用方决定怎么提示
async def send_verification(user: User) -> bool:
    # 没有邮件服务就不要假装发过信
    if not mailer.smtp_configured():
        return False
    # 链接里带令牌，前端验证页直接读 query 参数
    link = f"{settings.app_public_url.rstrip('/')}/verify-email?token={_sign(user)}"
    # 发信是外部调用，任何异常都不能打断注册流程
    try:
        await mailer.send_email(
            user.email,
            "言阶 · 验证邮箱",
            f"你好，\n\n请打开下面的链接验证邮箱，完成后再开始训练：\n\n{link}\n\n"
            f"链接 {settings.email_verification_hours} 小时内有效。\n\n— 言阶",
        )
        return True
    # 只记错误类型不记内容，避免日志里出现邮箱与令牌
    except Exception as exc:  # noqa: BLE001
        logger.warning("mail.verify_failed error_type=%s", type(exc).__name__)
        return False


async def confirm(session: AsyncSession, token: str) -> None:
    # 解码时同时校验签名、受众、签发方与必需声明
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iss", "aud", "iat"]},
        )
    # 过期、被篡改、签名不符统一返回 422，不暴露具体原因
    except Exception as exc:  # noqa: BLE001
        raise AppError(422, "VERIFY_TOKEN_INVALID", "链接无效或已过期，请重新发送验证邮件") from exc

    # 用途字段必须匹配，防止拿访问令牌冒充验证令牌
    if payload.get("typ") != "verify":
        raise AppError(422, "VERIFY_TOKEN_INVALID", "链接无效或已过期，请重新发送验证邮件")

    # sub 即用户 id；查不到或账号已停用同样按无效处理
    user = await session.get(User, str(payload.get("sub")))
    if user is None or not user.active:
        raise AppError(422, "VERIFY_TOKEN_INVALID", "链接无效或已过期，请重新发送验证邮件")

    # 写回标记后提交，同一事务内完成，失败不会留下半状态
    user.email_verified = True
    await session.commit()


# 训练入口的前置条件锁：开关打开且未验证时拒绝开始训练
def require_verified(user: User) -> None:
    # 用配置开关而非硬编码，方便本地开发跳过验证
    if settings.require_email_verification and not user.email_verified:
        raise AppError(403, "EMAIL_NOT_VERIFIED", "请先验证邮箱，验证后即可开始训练")
