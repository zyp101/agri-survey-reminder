"""Brevo 邮件发送客户端。"""
from __future__ import annotations

import time
from typing import Any

import requests

from .config import get_env, load_env
from .mailer import FatalMailError, RateLimitError


class BrevoError(RuntimeError):
    pass


class BrevoClient:
    def __init__(
        self,
        api_key: str | None = None,
        sender_email: str | None = None,
        sender_name: str | None = None,
        base_url: str | None = None,
        timeout: int = 20,
        max_retries: int = 2,
    ):
        load_env()
        self.api_key = api_key or get_env("BREVO_API_KEY")
        self.sender_email = sender_email or get_env("BREVO_SENDER_EMAIL")
        self.sender_name = sender_name or get_env("BREVO_SENDER_NAME", "农业调查任务提醒")
        self.base_url = (base_url or get_env("BREVO_API_BASE", "https://api.brevo.com/v3")).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        if not self.api_key:
            raise BrevoError("缺少环境变量：BREVO_API_KEY")
        if not self.sender_email:
            raise BrevoError("缺少环境变量：BREVO_SENDER_EMAIL")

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
        payload: dict[str, Any] = {
            "sender": {"email": self.sender_email, "name": self.sender_name},
            "to": [{"email": to_email}],
            "subject": subject,
            "htmlContent": html_content,
        }
        if text_content:
            payload["textContent"] = text_content
        if headers:
            payload["headers"] = headers
        reply = reply_to or get_env("BREVO_REPLY_TO")
        if reply:
            payload["replyTo"] = {"email": reply}

        url = f"{self.base_url}/smtp/email"
        request_headers = {
            "api-key": self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    headers=request_headers,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_error = FatalMailError(f"Brevo 网络错误：{exc}")
                if attempt < self.max_retries:
                    time.sleep(2 ** attempt)
                    continue
                raise last_error from exc

            if resp.status_code in (200, 201, 202):
                data = resp.json() if resp.content else {}
                return str(data.get("messageId") or "")

            message = f"Brevo 返回 {resp.status_code}: {resp.text[:800]}"
            if resp.status_code == 429:
                # 429 表示 API 限流：立即交给上层停止当天剩余发送，不重试。
                raise RateLimitError(message, resp.status_code)
            if resp.status_code in (401, 403):
                raise FatalMailError(message, resp.status_code)
            if resp.status_code in (500, 502, 503, 504):
                if attempt < self.max_retries:
                    retry_after = resp.headers.get("Retry-After")
                    try:
                        wait = float(retry_after) if retry_after else float(2 ** attempt)
                    except ValueError:
                        wait = float(2 ** attempt)
                    time.sleep(min(wait, 10))
                    last_error = FatalMailError(message, resp.status_code)
                    continue
                raise FatalMailError(message, resp.status_code)
            raise BrevoError(message)

        raise last_error or BrevoError("Brevo 发送失败")