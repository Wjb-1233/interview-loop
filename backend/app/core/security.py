from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.db.base import get_session
from app.db.models import User

# argon2id 默认 64MiB/次，并发登录会把内存打满（实测出现过 HashingError: Memory allocation error）。
# 按 OWASP 最低推荐取 19MiB / 2 轮，安全性足够且能在低配机器上跑。
password_hasher = PasswordHash((Argon2Hasher(time_cost=2, memory_cost=19456, parallelism=1),))
# auto_error=False：鉴权失败由本模块抛 AppError，保证错误体形状统一
bearer = HTTPBearer(auto_error=False)

# 令牌用途（typ）：同一个签名密钥下按用途隔离，一种令牌不能当另一种用
ACCESS_TOKEN_TYPE = "access"
VOICE_TICKET_TYPE = "voice-ticket"
VOICE_TICKET_SECONDS = 60


def hash_password(password: str) -> str:
    # argon2 内存不足会抛 HashingError：转成 503 让前端提示稍后重试，而不是 500
    try:
        return password_hasher.hash(password)
    except Exception as exc:  # 内存不足时 argon2 会抛 HashingError
        raise AppError(503, "HASH_UNAVAILABLE", "服务器繁忙，请稍后重试") from exc


def verify_password(password: str, password_hash: str) -> bool:
    # 校验同样可能因内存不足失败，按服务不可用处理
    try:
        return password_hasher.verify(password, password_hash)
    except Exception as exc:
        raise AppError(503, "HASH_UNAVAILABLE", "服务器繁忙，请稍后重试") from exc


def create_access_token(user: User) -> tuple[str, int]:
    # 访问令牌只带身份与角色；是否仍可用仍以数据库为准
    expires_seconds = settings.access_token_minutes * 60
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_seconds)
    token = jwt.encode(
        {
            "sub": user.id,
            "typ": ACCESS_TOKEN_TYPE,
            "email": user.email,
            "role": user.role,
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": datetime.now(timezone.utc),
            "exp": expires_at,
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return token, expires_seconds


def create_voice_ticket(user: User) -> tuple[str, int]:
    """签发语音 WebSocket 票据：60 秒内一次性换连，避免把登录令牌拼进 URL。"""
    now = datetime.now(timezone.utc)
    ticket = jwt.encode(
        {
            "sub": user.id,
            "typ": VOICE_TICKET_TYPE,
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": now,
            "exp": now + timedelta(seconds=VOICE_TICKET_SECONDS),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    return ticket, VOICE_TICKET_SECONDS


def decode_voice_ticket(ticket: str | None) -> str | None:
    """校验语音票据，无效返回 None；WS 侧由调用方按 close code 处理。"""
    # 无票直接失败，调用方按关闭码处理，不在这里抛异常
    if not ticket:
        return None
    try:
        # require 强制校验必需声明，缺任意一个都算无效票
        payload = jwt.decode(
            ticket,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "typ", "exp", "iss", "aud", "iat"]},
        )
    except InvalidTokenError:
        return None
    # 用途校验：登录令牌、邮箱验证链接都不能拿来换语音连接
    if payload.get("typ") != VOICE_TICKET_TYPE:
        return None
    user_id = payload.get("sub")
    return user_id if isinstance(user_id, str) and user_id else None


# 登录态解析：任何异常都收敛成 401，避免把内部错误细节暴露给前端
def decode_user_id(
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    # 没有 Authorization 头（或不是 Bearer）按未登录处理
    if credentials is None:
        raise AppError(401, "UNAUTHORIZED", "请先登录")
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "exp", "iss", "aud", "iat"]},
        )
        user_id = payload.get("sub")
    # 签名不符、过期、受众/签发方不匹配统一视为登录态失效
    except InvalidTokenError as exc:
        raise AppError(401, "TOKEN_INVALID", "登录状态无效或已过期") from exc
    if payload.get("typ") != ACCESS_TOKEN_TYPE:
        # 邮箱验证链接、语音票据等一次性令牌不能当登录态用
        raise AppError(401, "TOKEN_INVALID", "登录状态无效或已过期")
    if not isinstance(user_id, str) or not user_id:
        raise AppError(401, "TOKEN_INVALID", "登录状态无效或已过期")
    return user_id


# 令牌只证明身份：账号是否仍存在、是否被停用一律以数据库为准
async def load_current_user(
    credentials: HTTPAuthorizationCredentials | None,
    session: AsyncSession,
) -> User:
    user_id = decode_user_id(credentials)
    user = await session.get(User, user_id)
    if user is None or not user.active:
        raise AppError(401, "USER_INVALID", "用户不存在或已停用")
    return user


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    return await load_current_user(credentials, session)


# scope=function：认证完成即释放连接，不随流式响应存活整个生命周期
async def get_streaming_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Annotated[AsyncSession, Depends(get_session, scope="function")],
) -> User:
    """Authenticate before streaming and release the DB connection immediately.

    Streaming endpoints must not keep the authentication session checked out for
    the lifetime of the response. Their generators open their own short sessions.
    """
    return await load_current_user(credentials, session)


CurrentUser = Annotated[User, Depends(get_current_user)]
StreamingUser = Annotated[User, Depends(get_streaming_user, scope="function")]


def require_admin(user: CurrentUser) -> User:
    # 管理台接口的统一入口锁：角色不是 ADMIN 直接 403
    if user.role != "ADMIN":
        raise AppError(403, "FORBIDDEN", "当前账号没有管理员权限")
    return user


AdminUser = Annotated[User, Depends(require_admin)]

