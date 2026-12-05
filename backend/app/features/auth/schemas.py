from typing import Literal

from pydantic import EmailStr, Field

from app.core.schemas import ApiModel


# 注册入参：邮箱 + 密码 + 昵称，密码上限 72 与 bcrypt 的输入截断长度对齐
class RegisterRequest(ApiModel):
    email: EmailStr
    # 下限 8 位是基础强度要求，上限 72 防止密码被静默截断
    password: str = Field(min_length=8, max_length=72)
    # 前端传 displayName，用 alias 对齐 camelCase 命名
    display_name: str = Field(min_length=1, max_length=60, alias="displayName")
    # 注册必须显式勾选《隐私政策》，缺省视为未同意
    consent: bool = False


# 登录入参不设密码长度下限，避免把密码规则泄露给试探者
class LoginRequest(ApiModel):
    email: EmailStr
    password: str


# 资料更新只允许改昵称与简介，其余字段不开放
class ProfileUpdateRequest(ApiModel):
    display_name: str = Field(min_length=1, max_length=60, alias="displayName")
    bio: str | None = Field(default=None, max_length=500)


# 对外用户视图：不含密码哈希等敏感字段
class UserView(ApiModel):
    id: str
    email: str
    display_name: str
    role: str
    bio: str | None
    avatar: str | None = None
    # 老数据没有该列时按已验证处理，避免用户被永久锁在验证页
    email_verified: bool = True
    created_at: str | None = None

    # 从 ORM 对象映射成视图，字段缺失用 getattr 兜底以兼容旧表结构
    @classmethod
    def from_orm_user(cls, user: object) -> "UserView":
        return cls(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=user.role,
            bio=user.bio,
            avatar=getattr(user, "avatar", None),
            email_verified=getattr(user, "email_verified", True),
            # 时间统一输出 ISO 8601 字符串，前端自行本地化
            created_at=user.created_at.isoformat() if getattr(user, "created_at", None) else None,
        )


# 登录与刷新的统一响应体：访问令牌 + 有效期 + 用户视图
class AuthResponse(ApiModel):
    access_token: str
    expires_in: int
    user: UserView


# 改密入参：新密码要求更强，长度上限放宽到 128
class PasswordChangeRequest(ApiModel):
    current_password: str = Field(min_length=6, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordRequestInput(ApiModel):
    email: EmailStr


# 头像以 data URL 提交，长度上限防止把数据库撑爆
class AvatarRequest(ApiModel):
    data_url: str = Field(min_length=32, max_length=400000)


# 注销入参：密码 + 确认词，两者都在服务端再校验一次
class AccountDeleteRequest(ApiModel):
    password: str = Field(min_length=8, max_length=72)
    confirm: str = Field(max_length=10)


# 忘记密码只收邮箱，不用 EmailStr 以免格式报错泄露账号是否存在
class PasswordResetRequest(ApiModel):
    email: str = Field(min_length=3, max_length=254)


# 重置确认：token 来自邮件链接，密码走统一强度规则
class PasswordResetConfirm(ApiModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(min_length=8, max_length=72)


# 邮箱验证的 token 是 JWT，长度上限比随机串放宽
class VerifyEmailConfirm(ApiModel):
    token: str = Field(min_length=10, max_length=2000)
