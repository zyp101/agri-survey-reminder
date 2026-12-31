"""邮件发送客户端：默认使用 QQ 邮箱 SMTP，也支持切换回 Brevo。"""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from .config import get_env, load_env


class MailError(RuntimeError):
    """邮件发送失败。"""


class RateLimitError(MailError):
    """触发邮件服务限流或群发拒绝，调用方应立即停止当天剩余发送。"""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


class RecipientError(MailError):
    """收件邮箱被拒绝；permanent=True 表示明确无效，可直接停止发送。"""

    def __init__(self, message: str, code: int | None = None, *, permanent: bool = False):
        super().__init__(message)
        self.code = code
        self.permanent = permanent


class FatalMailError(MailError):
    """发信通道本身不可用（认证失败、连接中断等），继续重试没有意义。"""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


_RATE_TOKENS = (
    "frequency limited",
    "sender frequency",
    "ip frequency",
    "domain frequency",
    "connection frequency",
    "connection denied",
    "mail content denied",
    "too many",
    "rate limit",
    "throttl",
    "try again later",
    "发信频率",
    "发送频率",
)

_PERMANENT_RECIPIENT_TOKENS = (
    "user unknown",
    "user not found",
    "no such user",
    "user not exist",
    "invalid user",
    "mailbox not found",
    "mailbox not exist",
    "mailbox unavailable",
    "recipient not found",
    "recipient address rejected",
    "invalid recipient",
    "invalid email",
    "invalid address",
    "account does not exist",
    "账户不存在",
    "用户不存在",
    "收件人不存在",
    "无效的用户",
)


def _smtp_text(code, message) -> str:
    if isinstance(message, bytes):
        message = message.decode("utf-8", "replace")
    return f"{code} {message}".strip()


def classify_smtp_error(code: int, message) -> MailError:
    """把 SMTP 错误分成限流、永久无效收件箱和普通发送错误。"""
    raw = _smtp_text(code, message)
    text = raw.lower()
    if code in (530, 535):
        return FatalMailError(f"SMTP 认证或账号被拒绝（{raw}）", code)
    if code in (421, 429) or any(tok in text for tok in _RATE_TOKENS):
        return RateLimitError(f"邮件服务限流或拒绝群发（{raw}）", code)
    permanent = code in (550, 551, 552, 553, 554) and any(
        tok in text for tok in _PERMANENT_RECIPIENT_TOKENS
    )
    if permanent:
        return RecipientError(f"收件邮箱无效（{raw}）", code, permanent=True)
    if code in (550, 551, 553) and any(
        tok in text for tok in ("recipient", "mailbox", "user", "address", "收件", "邮箱")
    ):
        return RecipientError(f"收件邮箱被拒（{raw}）", code, permanent=False)
    return MailError(f"SMTP 错误（{raw}）")


class QQSMTPMailer:
    """通过腾讯 QQ 邮箱 SMTP 发信，支持复用连接与显式关闭。"""

    def __init__(self, timeout: int = 30):
        load_env()
        self.user = (
            get_env("SMTP_USER")
            or get_env("QQ_SMTP_USER")
            or get_env("BREVO_SENDER_EMAIL")
            or ""
        ).strip()
        self.password = (
            get_env("SMTP_PASS")
            or get_env("SMTP_PASSWORD")
            or get_env("QQ_SMTP_PASS")
            or ""
        ).strip()
        self.sender_email = (get_env("SMTP_FROM") or self.user).strip()
        self.sender_name = (
            get_env("SMTP_SENDER_NAME")
            or get_env("BREVO_SENDER_NAME")
            or "统计调查任务提醒"
        ).strip()
        self.host = (get_env("SMTP_HOST") or "smtp.qq.com").strip()
        try:
            self.port = int(get_env("SMTP_PORT") or "465")
        except ValueError:
            self.port = 465
        ssl_flag = get_env("SMTP_USE_SSL")
        if ssl_flag is None:
            self.use_ssl = self.port == 465
        else:
            self.use_ssl = ssl_flag.strip().lower() in ("1", "true", "yes", "on")
        try:
            self.timeout = int(get_env("SMTP_TIMEOUT") or str(timeout))
        except ValueError:
            self.timeout = timeout
        if not self.user:
            raise MailError("缺少环境变量：SMTP_USER（QQ 邮箱地址）")
        if not self.password:
            raise MailError("缺少环境变量：SMTP_PASS（QQ 邮箱授权码）")
        if not self.sender_email:
            raise MailError("缺少环境变量：SMTP_FROM / SMTP_USER")
        self._smtp: smtplib.SMTP | None = None

    def _connect(self) -> smtplib.SMTP:
        if self._smtp is not None:
            return self._smtp
        context = ssl.create_default_context()
        if self.use_ssl:
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                self.host, self.port, timeout=self.timeout, context=context
            )
        else:
            server = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
        server.login(self.user, self.password)
        self._smtp = server
        return server

    def close(self) -> None:
        server = self._smtp
        self._smtp = None
        if server is None:
            return
        try:
            server.quit()
        except Exception:  # noqa: BLE001
            try:
                server.close()
            except Exception:  # noqa: BLE001
                pass

    def send(
        self,
        *,
        to_email: str,
        subject: str,
        html_content: str,
        text_content: str | None = None,
        headers: dict[str, str] | None = None,
        reply_to: str | None = None,
    ) -> str:
        msg = EmailMessage()
        msg["From"] = formataddr((self.sender_name, self.sender_email))
        msg["To"] = to_email
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=True)
        domain = self.sender_email.rsplit("@", 1)[-1] if "@" in self.sender_email else None
        msg["Message-ID"] = make_msgid(domain=domain)
        if headers:
            for key, value in headers.items():
                if value:
                    msg[key] = value
        reply = reply_to or get_env("SMTP_REPLY_TO") or get_env("BREVO_REPLY_TO")
        if reply:
            msg["Reply-To"] = reply
        msg.set_content(text_content or "请使用支持 HTML 的邮件客户端查看本邮件。")
        if html_content:
            msg.add_alternative(html_content, subtype="html")

        try:
            server = self._connect()
            server.send_message(msg, from_addr=self.sender_email, to_addrs=[to_email])
            return str(msg.get("Message-ID", "")).strip("<>")
        except smtplib.SMTPRecipientsRefused as exc:
            self.close()
            classified: MailError | None = None
            for code, response in exc.recipients.values():
                classified = classify_smtp_error(code, response)
                break
            raise classified or MailError(f"收件邮箱被拒绝：{exc}") from exc
        except smtplib.SMTPAuthenticationError as exc:
            self.close()
            raise FatalMailError(
                f"SMTP 认证失败（{_smtp_text(exc.smtp_code, exc.smtp_error)}）", exc.smtp_code
            ) from exc
        except smtplib.SMTPDataError as exc:
            self.close()
            raise classify_smtp_error(exc.smtp_code, exc.smtp_error) from exc
        except smtplib.SMTPResponseException as exc:
            self.close()
            raise classify_smtp_error(exc.smtp_code, exc.smtp_error) from exc
        except smtplib.SMTPConnectError as exc:
            self.close()
            raise FatalMailError(f"SMTP 连接失败：{exc}") from exc
        except smtplib.SMTPServerDisconnected as exc:
            self.close()
            raise FatalMailError(f"SMTP 连接已断开：{exc}") from exc
        except smtplib.SMTPException as exc:
            self.close()
            raise FatalMailError(f"QQ SMTP 发送失败：{exc}") from exc
        except Exception as exc:  # noqa: BLE001
            self.close()
            raise FatalMailError(f"QQ SMTP 网络错误：{exc}") from exc


def create_mailer():
    """按 EMAIL_PROVIDER 创建发信客户端，默认 qq_smtp。"""
    load_env()
    provider = (get_env("EMAIL_PROVIDER") or "qq_smtp").strip().lower()
    if provider == "brevo":
        from .brevo import BrevoClient

        return BrevoClient()
    return QQSMTPMailer()