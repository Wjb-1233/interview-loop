import hashlib
import secrets
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.infrastructure import mailer
from app.core.errors import AppError
from app.core.security import create_access_token, hash_password, verify_password
from app.db.models import RefreshToken, User
from app.features.auth.schemas import AuthResponse, UserView


# 刷新令牌也只存哈希，库被读走时无法直接复用
def refresh_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# 注册：先查重，再决定是否要求邮箱验证，最后签发令牌
async def register(
    session: AsyncSession, email: str, password: str, display_name: str
) -> tuple[AuthResponse, str]:
    # 邮箱统一小写去空格，作为账号唯一键
    normalized = email.lower().strip()
    # 先查是否已注册，重复注册直接 409
    exists = await session.scalar(select(User.id).where(User.email == normalized))
    if exists:
        raise AppError(409, "EMAIL_EXISTS", "该邮箱已注册")
    # 只有「要求验证」且邮件服务可用时才把账号标记为待验证，避免用户被永久锁死
    needs_verify = settings.require_email_verification and mailer.smtp_configured()
    # 显式写入 email_verified，与上面的 needs_verify 相反
    user = User(
        email=normalized,
        password_hash=hash_password(password),
        display_name=display_name,
        email_verified=not needs_verify,
    )
    # 先 flush 拿到自增 id，后续令牌与发信都要用到它
    session.add(user)
    await session.flush()
    # issue_tokens 内部提交，注册与登录态在同一事务里落定
    result = await issue_tokens(session, user)
    # 发信失败不影响注册结果，只在内部记日志
    if needs_verify:
        from app.features.auth.email_verify import send_verification

        await send_verification(user)
    return result


# 登录：账号不存在、密码错误、已停用统一 401，不区分原因
async def login(session: AsyncSession, email: str, password: str) -> tuple[AuthResponse, str]:
    # 按归一化邮箱取用户，再做统一校验
    user = await session.scalar(select(User).where(User.email == email.lower().strip()))
    # 密码比对与账号状态在同一步判定，不给攻击者区分信息
    if user is None or not verify_password(password, user.password_hash) or not user.active:
        raise AppError(401, "BAD_CREDENTIALS", "邮箱或密码不正确")
    return await issue_tokens(session, user)



async def prune_refresh_tokens(session: AsyncSession, user_id: str | None = None) -> int:
    """删除已过期或已撤销的刷新令牌，避免 token 表无限增长。"""
    # 以 UTC 为基准比较过期时间，避免本地时区偏差
    now = datetime.now(timezone.utc)
    # 一条语句删掉已撤销与已过期的令牌
    statement = delete(RefreshToken).where(
        or_(RefreshToken.revoked.is_(True), RefreshToken.expires_at < now)
    )
    # 可选按用户收敛范围：登录时只清自己的记录
    if user_id is not None:
        statement = statement.where(RefreshToken.user_id == user_id)
    result = await session.execute(statement)
    return result.rowcount or 0

async def cap_user_tokens(session: AsyncSession, user_id: str, keep: int = 5) -> int:
    """同一个用户只保留最近若干条有效刷新令牌，避免长期累积。"""
    # 按创建时间倒序，只看有效令牌
    rows = (
        await session.scalars(
            select(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked.is_(False))
            .order_by(RefreshToken.created_at.desc())
        )
    ).all()
    removed = 0
    # 多出来的旧令牌逐条删除，避免多端登录无限堆积
    for stale in rows[keep:]:
        await session.delete(stale)
        removed += 1
    return removed

# 签发令牌：访问令牌是短期 JWT，刷新令牌是随机串且只存哈希
async def issue_tokens(session: AsyncSession, user: User) -> tuple[AuthResponse, str]:
    access_token, expires_in = create_access_token(user)
    raw_refresh = secrets.token_urlsafe(48)
    # 先清掉过期与已撤销记录，控制表体积
    await prune_refresh_tokens(session, user.id)
    # 新刷新令牌只落哈希与过期时间，明文只回给客户端
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash(raw_refresh),
            expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days),
        )
    )
    # flush 之后本次新增记录才可见，便于下面的配额裁剪
    await session.flush()
    # 同一用户最多保留 5 条有效令牌，防止长期累积
    await cap_user_tokens(session, user.id)
    # 令牌写入与旧记录清理一次提交
    await session.commit()
    return (
        AuthResponse(
            access_token=access_token,
            expires_in=expires_in,
            user=UserView.from_orm_user(user),
        ),
        raw_refresh,
    )


# 刷新登录态：旧令牌立即作废，换发新的一对令牌（轮换）
async def rotate_refresh(session: AsyncSession, raw_token: str) -> tuple[AuthResponse, str]:
    # 按哈希查有效令牌，查不到说明已撤销或从未签发
    stored = await session.scalar(
        select(RefreshToken).where(
            RefreshToken.token_hash == refresh_hash(raw_token), RefreshToken.revoked.is_(False)
        )
    )
    # 无效令牌直接 401，让前端回登录页
    if stored is None:
        raise AppError(401, "REFRESH_INVALID", "登录状态已过期，请重新登录")
    # SQLite 会丢时区，比较前统一补成 UTC
    expires_at = stored.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    # 过期令牌顺手标记撤销并提交，避免反复命中同一条
    if expires_at <= datetime.now(timezone.utc):
        stored.revoked = True
        await session.commit()
        raise AppError(401, "REFRESH_EXPIRED", "登录状态已过期，请重新登录")
    # 先作废旧令牌再签发新的，防止同一令牌被并发重放
    stored.revoked = True
    # 用户被删除或停用后不再签发新令牌
    user = await session.get(User, stored.user_id)
    if user is None or not user.active:
        raise AppError(401, "USER_INVALID", "用户不存在或已停用")
    return await issue_tokens(session, user)


# 登出：删除该刷新令牌记录，Cookie 由路由层清理
async def revoke_refresh(session: AsyncSession, raw_token: str | None) -> None:
    # 没带令牌时静默成功，登出接口保持幂等
    if raw_token:
        await session.execute(
            delete(RefreshToken).where(RefreshToken.token_hash == refresh_hash(raw_token))
        )
        await session.commit()


# 密码强度规则：至少 8 位且同时包含字母和数字
PASSWORD_PATTERN = re.compile(r"^(?=.*[A-Za-z])(?=.*\d).{8,}$")


# 改密：依次校验当前密码、新旧是否相同、强度是否达标
async def change_password(
    session: AsyncSession, user: User, current_password: str, new_password: str
) -> None:
    # 当前密码不对直接 422，不透露其他信息
    if not verify_password(current_password, user.password_hash):
        raise AppError(422, "PASSWORD_MISMATCH", "当前密码不正确")
    # 新旧密码相同视为无效修改
    if current_password == new_password:
        raise AppError(422, "PASSWORD_UNCHANGED", "新密码不能和当前密码相同")
    # 强度不足直接拒绝，规则与注册、重置共用
    if not PASSWORD_PATTERN.match(new_password):
        raise AppError(422, "PASSWORD_TOO_WEAK", "新密码至少 8 位，且同时包含字母和数字")
    # 只更新密码哈希并提交，旧登录态是否吊销由调用方决定
    user.password_hash = hash_password(new_password)
    await session.commit()


# 白名单只放 PNG/JPEG/WebP 的 data URL，挡掉 SVG 等可执行格式
ALLOWED_AVATAR_PREFIXES = (
    "data:image/png;base64,",
    "data:image/jpeg;base64,",
    "data:image/webp;base64,",
)


# 设置头像：空串表示清除，其余按前缀白名单与大小校验
async def set_avatar(session: AsyncSession, user: User, data_url: str) -> str | None:
    # 空串是显式的清除语义，直接置空并返回
    if data_url == "":
        user.avatar = None
        await session.commit()
        return None
    # 前缀不在白名单就拒绝，避免任意文本被当图片存库
    if not any(data_url.startswith(prefix) for prefix in ALLOWED_AVATAR_PREFIXES):
        raise AppError(422, "AVATAR_FORMAT", "只支持 PNG / JPEG / WebP 图片")
    # 长度上限约 200KB，防止单条记录过大拖慢列表查询
    if len(data_url) > 300000:
        raise AppError(422, "AVATAR_TOO_LARGE", "图片太大，请控制在 200KB 以内")
    # 通过校验后整体存 data URL，前端可直接渲染
    user.avatar = data_url
    await session.commit()
    return data_url


# 个人统计：已完成训练数、平均分与最近一次评分时间
async def account_stats(session: AsyncSession, user_id: str) -> dict:
    # 延迟导入模型，避免模块级循环依赖
    from app.db.models import Evaluation, TrainingSession

    # 只统计已结束的训练会话
    sessions = await session.scalar(
        select(func.count()).select_from(TrainingSession).where(
            TrainingSession.user_id == user_id,
            TrainingSession.status == "FINISHED",
        )
    )
    # 平均分基于该用户的全部评分记录
    average = await session.scalar(
        select(func.avg(Evaluation.overall_score)).where(Evaluation.user_id == user_id)
    )
    # 最近评分时间用于展示「上次评估」
    last = await session.scalar(
        select(func.max(Evaluation.created_at)).where(Evaluation.user_id == user_id)
    )
    # 无数据时返回 None 而不是 0，前端可区分「没练过」与「0 分」
    return {
        "finishedSessions": sessions or 0,
        "averageScore": round(float(average), 1) if average is not None else None,
        "lastEvaluatedAt": last.isoformat() if last else None,
    }


async def create_password_request(session: AsyncSession, email: str) -> None:
    """学员忘记密码时提交申请；无论邮箱是否存在都返回成功，避免泄露账号。"""
    # 延迟导入，避免模块级循环引用
    from app.db.models import PasswordResetRequest

    # 按归一化邮箱查用户
    user = await session.scalar(select(User).where(User.email == email.lower().strip()))
    # 不存在、管理员或已停用都不落工单，静默成功防账号枚举
    if user is None or user.role == "ADMIN" or not user.active:
        return
    # 同一用户只保留一条待处理工单，避免重复提交
    pending = await session.scalar(
        select(PasswordResetRequest).where(
            PasswordResetRequest.user_id == user.id,
            PasswordResetRequest.status == "PENDING",
        )
    )
    # 已有待处理申请就直接返回，接口幂等
    if pending is not None:
        return
    # 落一条 PENDING 工单等管理员处理
    session.add(PasswordResetRequest(user_id=user.id, status="PENDING"))
    await session.commit()
