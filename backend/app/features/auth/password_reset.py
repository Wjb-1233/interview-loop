"""忘记密码：邮件链接重置，SMTP 未配置时回退为管理员工单。"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import hash_password
from app.db.models import PasswordResetToken, RefreshToken, User
from app.features.auth.service import PASSWORD_PATTERN, create_password_request
from app.infrastructure import mailer

# 兜底的有效期常量，实际以配置项 password_reset_minutes 为准
RESET_TTL_MINUTES = 30


# 只存令牌的 SHA-256，库被读走也无法直接拿来重置
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


async def request_reset(session: AsyncSession, email: str) -> None:
    """无论邮箱是否存在都返回成功，避免账号枚举。"""
    # 邮箱归一化后再查，避免大小写或空格造成重复账号
    normalized = email.lower().strip()
    user = await session.scalar(select(User).where(User.email == normalized))
    # 不存在、已停用或管理员账号都静默返回，避免账号枚举与越权重置
    if user is None or not user.active or user.role == "ADMIN":
        return

    # 没有邮件服务时降级成管理员工单，至少让用户有路可走
    if not mailer.smtp_configured():
        # 没有邮件服务：沿用管理员工单，至少让用户有路可走
        await create_password_request(session, normalized)
        return

    # 一次性随机令牌，明文只出现在邮件链接里
    token = secrets.token_urlsafe(32)
    # 落库只存哈希与过期时间，不存明文
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_hash(token),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.password_reset_minutes),
        )
    )
    # 先提交令牌再发信，发信失败仍能靠工单兜底
    await session.commit()

    link = f"{settings.app_public_url.rstrip('/')}/reset-password?token={token}"
    # 外部发信失败在这里表现为 False，不抛异常
    sent = await mailer.send_password_reset(user.email, link, settings.password_reset_minutes)
    if not sent:
        # 发送失败不能把用户晾着，退回工单
        await create_password_request(session, normalized)


async def confirm_reset(session: AsyncSession, token: str, new_password: str) -> None:
    # 复用统一密码规则，和注册、改密保持一致
    if not PASSWORD_PATTERN.match(new_password):
        raise AppError(422, "PASSWORD_TOO_WEAK", "新密码至少 8 位，且同时包含字母和数字")

    # 按令牌哈希查找，明文不落库
    row = await session.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == _hash(token)))
    now = datetime.now(timezone.utc)
    # SQLite 会丢掉时区，比较前补上
    expires_aware = row.expires_at if row and row.expires_at.tzinfo else (
        row.expires_at.replace(tzinfo=timezone.utc) if row else None
    )
    # 令牌不存在、已使用或已过期返回同一个错误，不区分原因
    if row is None or row.used_at is not None or expires_aware is None or expires_aware < now:
        raise AppError(422, "RESET_TOKEN_INVALID", "链接无效或已过期，请重新申请")

    # 用户被停用后旧令牌也立即失效
    user = await session.get(User, row.user_id)
    if user is None or not user.active:
        raise AppError(422, "RESET_TOKEN_INVALID", "链接无效或已过期，请重新申请")

    # 改密、标记令牌已用、吊销旧登录态放在同一个事务里
    user.password_hash = hash_password(new_password)
    row.used_at = now
    # 重置密码后让所有旧登录态失效
    # 批量吊销该用户全部有效刷新令牌，强制所有设备重新登录
    await session.execute(
        RefreshToken.__table__.update()
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked.is_(False))
        .values(revoked=True)
    )
    await session.commit()
