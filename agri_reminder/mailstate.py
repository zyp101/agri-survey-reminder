"""发信状态协调：当天限流停止标记、验证邮件每日计数、发信互斥锁（存于 app_meta）。

目标：
- 遇到限流后当天不再由任何自动任务重试（只有手动 force 才覆盖）；
- 提醒与验证邮件共用每日总发送上限，避免超出 QQ 邮箱额度；
- 提醒与验证工作流互斥，避免同时占用同一个 QQ SMTP 账号。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

DAILY_STOP_KEY = "mail_daily_stop"
VERIFICATION_COUNTER_KEY = "verification_daily_counter"
LOCK_KEY = "mail_lock"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _get_meta(sb, key: str) -> dict | None:
    rows = sb.select(
        "app_meta",
        "key,value,updated_at",
        params={"key": f"eq.{key}"},
        paginate=False,
    )
    return rows[0] if rows else None


def _set_meta(sb, key: str, value: dict) -> None:
    sb.upsert("app_meta", [{"key": key, "value": value}], "key")


def _delete_meta(sb, key: str) -> None:
    sb.delete("app_meta", {"key": f"eq.{key}"})


def get_daily_stop(sb, today_str: str) -> dict | None:
    """返回当天的限流停止标记；不是当天则返回 None。"""
    row = _get_meta(sb, DAILY_STOP_KEY)
    value = (row or {}).get("value") if isinstance((row or {}).get("value"), dict) else {}
    if value.get("date") == today_str:
        return value
    return None


def set_daily_stop(sb, today_str: str, reason: str, source: str) -> None:
    _set_meta(
        sb,
        DAILY_STOP_KEY,
        {
            "date": today_str,
            "reason": str(reason or "")[:500],
            "source": source,
            "stopped_at": _now().isoformat(),
        },
    )


def clear_daily_stop(sb) -> None:
    _delete_meta(sb, DAILY_STOP_KEY)


def get_verification_sent_today(sb, today_str: str) -> int:
    row = _get_meta(sb, VERIFICATION_COUNTER_KEY)
    value = (row or {}).get("value") if isinstance((row or {}).get("value"), dict) else {}
    if value.get("date") != today_str:
        return 0
    try:
        return max(0, int(value.get("sent") or 0))
    except (TypeError, ValueError):
        return 0


def set_verification_sent_today(sb, today_str: str, sent: int) -> None:
    _set_meta(
        sb,
        VERIFICATION_COUNTER_KEY,
        {"date": today_str, "sent": max(0, int(sent)), "updated_at": _now().isoformat()},
    )


def peek_fresh_lock(sb) -> dict | None:
    """返回尚未过期的发信锁（包含 owner/expires_at），过期或不存在返回 None。"""
    row = _get_meta(sb, LOCK_KEY)
    value = (row or {}).get("value") if isinstance((row or {}).get("value"), dict) else {}
    expires = _parse_dt(value.get("expires_at"))
    if expires and expires > _now():
        return value
    return None


def lock_owned_by(sb, owner: str) -> bool:
    """检查当前未过期的发信锁是否仍属于指定任务。"""
    holder = peek_fresh_lock(sb)
    return bool(holder and str(holder.get("owner") or "") == str(owner))


def acquire_lock(
    sb,
    owner: str,
    ttl_minutes: int,
) -> tuple[bool, dict | None]:
    """原子获取发信互斥锁，不抢占任何未过期的锁（包括验证任务）。

    获取逻辑在数据库函数 acquire_mail_lock 中通过行锁完成，避免多个任务同时读到“无锁”后
    同时写入造成重复发信。调用方应传入带随机后缀的唯一 owner。
    """
    result = sb.rpc(
        "acquire_mail_lock",
        {
            "p_owner": str(owner),
            "p_ttl_minutes": max(1, int(ttl_minutes)),
        },
    )
    if isinstance(result, list):
        result = result[0] if result else {}
    if not isinstance(result, dict):
        return False, None
    holder = result.get("holder") if isinstance(result.get("holder"), dict) else None
    return bool(result.get("acquired")), holder


def acquire_lock_with_retry(
    sb,
    owner: str,
    ttl_minutes: int,
    *,
    wait_seconds: int = 0,
    poll_seconds: int = 10,
) -> tuple[bool, dict | None]:
    """在 wait_seconds 内轮询获取发信锁；不抢占任何未过期的锁。

    用于提醒任务：验证任务可能短暂持锁，提醒任务等待其释放后再发送，避免整轮跳过。
    """
    deadline = time.monotonic() + max(0, int(wait_seconds))
    poll = max(1, int(poll_seconds))
    holder = None
    while True:
        locked, holder = acquire_lock(sb, owner, ttl_minutes=ttl_minutes)
        if locked:
            return True, None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False, holder
        time.sleep(min(poll, remaining))


def release_lock(sb, owner: str) -> None:
    """仅释放属于当前 owner 的锁，避免过期任务误删新任务的锁。"""
    sb.rpc("release_mail_lock", {"p_owner": str(owner)})


def cleanup_rate_events(sb, days: int = 2) -> int:
    """清理过期的订阅频控哈希记录，返回清理条数（失败不影响主流程）。"""
    result = sb.rpc("cleanup_subscribe_rate_events", {"p_days": max(1, int(days))})
    if isinstance(result, list):
        result = result[0] if result else 0
    try:
        return int(result or 0)
    except (TypeError, ValueError):
        return 0
