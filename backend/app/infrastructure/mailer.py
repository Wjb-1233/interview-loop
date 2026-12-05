"""邮件发送：忘记密码链接。

未配置 SMTP 时不报错，只记日志；调用方会回退到管理员工单，
这样本地开发和没有邮件服务的部署都能用。
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)


def smtp_configured() -> bool:
    # host 与发件人必须都配上才算可用，缺一个就不尝试发送
    return bool(settings.smtp_host and settings.smtp_from)


def _send_sync(to: str, subject: str, body: str) -> None:
    # 同步 SMTP 发送，由调用方放进线程池，避免阻塞事件循环
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)

    # 15 秒超时：邮件服务不可达时尽快失败，不拖住上游请求
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        # 587 通常要求 STARTTLS 升级加密；无加密中继可在配置里关掉
        if settings.smtp_starttls:
            smtp.starttls()
        # 账号与密码都配了才登录，兼容匿名中继
        if settings.smtp_user and settings.smtp_password is not None:
            smtp.login(settings.smtp_user, settings.smtp_password.get_secret_value())
        smtp.send_message(message)


async def send_email(to: str, subject: str, body: str) -> bool:
    """通用发信；未配置 SMTP 时返回 False，由调用方决定回退策略。"""
    # 未配置按「没有发出」返回 False，而不是抛错：由调用方决定回退策略
    if not smtp_configured():
        logger.info("mail.skipped reason=smtp_not_configured to=%s", to)
        return False
    try:
        # 阻塞 IO 放线程池
        await asyncio.to_thread(_send_sync, to, subject, body)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("mail.send_failed error_type=%s", type(exc).__name__)
        return False


async def send_password_reset(to: str, link: str, minutes: int) -> bool:
    # 重置密码邮件：有效期由调用方传入，正文明确「非本人可忽略」降低误判
    if not smtp_configured():
        logger.info("mail.skipped reason=smtp_not_configured to=%s", to)
        return False
    # 正文带有效期与忽略提示：既是安全告知，也避免用户误当钓鱼邮件
    subject = "言阶 · 重置密码"
    body = (
        "你好，\n\n"
        f"我们收到了重置言阶账号密码的请求。请在 {minutes} 分钟内打开下面的链接设置新密码：\n\n"
        f"{link}\n\n"
        "如果这不是你本人操作，忽略这封邮件即可，原密码不会改变。\n\n"
        "— 言阶"
    )
    try:
        await asyncio.to_thread(_send_sync, to, subject, body)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("mail.send_failed error_type=%s", type(exc).__name__)
        return False
