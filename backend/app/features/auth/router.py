from typing import Annotated


from fastapi import APIRouter, Cookie, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.responses import ok
from app.core.security import CurrentUser
from app.db.base import get_session
from app.features.auth import service
from app.features.auth.service import account_stats, change_password, set_avatar
from app.features.auth.schemas import (
    PasswordResetConfirm,
    VerifyEmailConfirm,
    PasswordResetRequest,
    AccountDeleteRequest,
    AvatarRequest,
    LoginRequest,
    PasswordChangeRequest,
    PasswordRequestInput,
    ProfileUpdateRequest,
    RegisterRequest,
    UserView,
)
from app.infrastructure.rate_limit import limit_login, limit_register

router = APIRouter(prefix="/auth", tags=["认证"])
DbSession = Annotated[AsyncSession, Depends(get_session)]



# 刷新令牌写进 HttpOnly Cookie：脚本读不到，降低 XSS 盗取风险
def set_refresh_cookie(response: Response, token: str, max_age: int | None = None) -> None:
    response.set_cookie(
        "refresh_token",
        token,
        httponly=True,
        # 仅生产环境加 Secure，本地 http 调试也能正常下发
        secure=settings.environment == "production",
        samesite=settings.cookie_samesite,
        domain=settings.cookie_domain,
        path=f"{settings.api_prefix}/auth",
        # 有效期与配置的天数对齐，登录态时长由后端统一控制
        max_age=max_age or settings.refresh_token_days * 86400,
    )


# 注册接口：接口级限流，挡掉批量刷号
@router.post("/register", status_code=201, dependencies=[Depends(limit_register)])
async def register(body: RegisterRequest, response: Response, session: DbSession) -> dict:
    # consent 默认 False，未勾选隐私政策直接 422，不留后门
    if not body.consent:
        raise AppError(422, "CONSENT_REQUIRED", "请先阅读并同意《隐私政策》再注册")
    # 建号与发令牌在同一事务完成，返回响应体与刷新令牌明文
    result, refresh = await service.register(
        session, body.email, body.password, body.display_name
    )
    # 刷新令牌只走 Cookie，不写进响应体
    set_refresh_cookie(response, refresh)
    return ok(result.model_dump(by_alias=True))


# 登录接口：限流依赖挂在路由上，降低撞库速率
@router.post("/login", dependencies=[Depends(limit_login)])
async def login(body: LoginRequest, response: Response, session: DbSession) -> dict:
    # 邮箱密码与账号状态统一校验，失败一律 401
    result, refresh = await service.login(session, body.email, body.password)
    # 登录成功即轮换下发新的刷新令牌
    set_refresh_cookie(response, refresh)
    return ok(result.model_dump(by_alias=True))



@router.get("/demo-accounts")
async def demo_accounts() -> dict:
    """登录页的演示账号：只在非生产环境返回，避免凭证打进前端产物。"""
    # 生产环境一律返回空列表，避免演示凭证随前端产物泄露
    if settings.environment == "production":
        return ok({"accounts": []})
    # 非生产环境给演示账号，方便本地与验收环境直接登录
    return ok({"accounts": [
        {"role": "学员", "email": "student@example.com", "password": "Student123!"},
        {"role": "管理员", "email": "admin@example.com", "password": "Admin123!"},
    ]})


@router.post("/refresh")
async def refresh(
    response: Response,
    session: DbSession,
    refresh_token: Annotated[str | None, Cookie()] = None,
) -> dict:
    # 没带 Cookie 说明从未登录或 Cookie 已被清，直接 401
    if not refresh_token:
        raise AppError(401, "REFRESH_MISSING", "缺少刷新令牌")
    # 旧刷新令牌立即作废并换新，并发重放只有一次能成功
    result, new_refresh = await service.rotate_refresh(session, refresh_token)
    # 新令牌写回 Cookie，属性与首次下发保持一致
    set_refresh_cookie(response, new_refresh)
    return ok(result.model_dump(by_alias=True))


@router.post("/logout")
async def logout(
    response: Response,
    session: DbSession,
    refresh_token: Annotated[str | None, Cookie()] = None,
) -> dict:
    # 先删库里的刷新令牌再清 Cookie，避免只清了浏览器
    await service.revoke_refresh(session, refresh_token)
    # 删除 Cookie 必须与写入时同 path/domain，否则清不掉
    response.delete_cookie(
        "refresh_token",
        path=f"{settings.api_prefix}/auth",
        domain=settings.cookie_domain,
        secure=settings.environment == "production",
        httponly=True,
        samesite=settings.cookie_samesite,
    )
    return ok(None)


@router.get("/me")
async def me(user: CurrentUser) -> dict:
    # 当前用户由鉴权依赖解析，直接映射成视图返回
    return ok(UserView.from_orm_user(user).model_dump(by_alias=True))


@router.post("/verify-email/request")
async def request_email_verification(user: CurrentUser) -> dict:
    """重发验证邮件；已配置 SMTP 才真的发送。"""
    from app.features.auth.email_verify import send_verification

    # 已验证就不必重复发信，直接告知前端
    if user.email_verified:
        return ok({"sent": False, "verified": True})
    # SMTP 未配置或发送失败都返回 False，不阻断请求
    sent = await send_verification(user)
    return ok({"sent": sent, "verified": False})


@router.post("/verify-email/confirm")
async def confirm_email(body: VerifyEmailConfirm, session: DbSession) -> dict:
    from app.features.auth.email_verify import confirm

    # 校验令牌用途、签名与有效期后写回邮箱已验证
    await confirm(session, body.token)
    return ok({"verified": True})


@router.post("/password-reset/request", dependencies=[Depends(limit_login)])
async def password_reset_request(body: PasswordResetRequest, session: DbSession) -> dict:
    """忘记密码：有邮件服务就发链接，没有就转管理员工单；总是返回成功。"""
    from app.features.auth.password_reset import request_reset

    # 内部吞掉「邮箱不存在」的情况，前端永远看到提交成功
    await request_reset(session, body.email)
    return ok({"submitted": True})


@router.post("/password-reset/confirm")
async def password_reset_confirm(body: PasswordResetConfirm, session: DbSession) -> dict:
    from app.features.auth.password_reset import confirm_reset

    # 校验令牌并改密，同时吊销该用户全部旧刷新令牌
    await confirm_reset(session, body.token, body.password)
    return ok({"reset": True})


@router.post("/password-request")
async def password_request(body: PasswordRequestInput, session: DbSession) -> dict:
    # 没有邮件服务时的兜底：落一条待处理的管理员工单
    await service.create_password_request(session, body.email)
    return ok({"submitted": True})


@router.delete("/me/delete")
async def delete_me(body: AccountDeleteRequest, user: CurrentUser, session: DbSession) -> dict:
    """注销账号：校验密码与确认词后删除个人数据与录像，不可恢复。"""
    from app.features.account.deletion import delete_account

    # 注销不可恢复，要求手打确认词防误触
    if body.confirm.strip() != "注销":
        raise AppError(400, "CONFIRM_REQUIRED", "请输入「注销」两个字确认")
    # 级联清理个人数据与录像，服务内部会再校验一次密码
    await delete_account(session, user, body.password)
    return ok({"deleted": True})


@router.patch("/me/password")
async def change_password_route(body: PasswordChangeRequest, user: CurrentUser, session: DbSession) -> dict:
    # 改密在服务内校验当前密码、新旧差异与密码强度
    await change_password(session, user, body.current_password, body.new_password)
    return ok({"changed": True})


@router.put("/me/avatar")
async def update_avatar(body: AvatarRequest, user: CurrentUser, session: DbSession) -> dict:
    # 头像以 data URL 存库，非图片前缀或过大都会被拒绝
    avatar = await set_avatar(session, user, body.data_url)
    return ok({"avatar": avatar})


@router.get("/me/export")
async def export_me(user: CurrentUser, session: DbSession) -> dict:
    """个人数据导出：账号、训练记录、评分、计划、话术、故事。"""
    from app.features.account.export import export_user_data

    # 汇总账号、训练、评分等数据导出，满足数据可携带权
    return ok(await export_user_data(session, user))


@router.get("/me/stats")
async def my_stats(user: CurrentUser, session: DbSession) -> dict:
    # 统计只算已完成训练与已评分记录
    return ok(await account_stats(session, user.id))


@router.patch("/me")
async def update_me(body: ProfileUpdateRequest, user: CurrentUser, session: DbSession) -> dict:
    # 资料更新直接改 ORM 对象，随后显式提交
    user.display_name = body.display_name
    user.bio = body.bio
    # 依赖注入的 session 不自动提交，这里必须显式 commit
    await session.commit()
    return ok(UserView.from_orm_user(user).model_dump(by_alias=True))

