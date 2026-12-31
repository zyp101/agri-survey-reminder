"""处理待验证的新订阅：向刚提交订阅的邮箱发送验证邮件。

约束：
- 与提醒任务共用每日总发送上限，并设置验证邮件每日子上限；
- 与提醒任务通过 app_meta 中的 mail_lock 互斥，避免同时占用同一个 QQ SMTP 账号；
- 遇到限流写入当天停止标记，当日自动任务不再重试；
- 每封验证邮件限制重试次数与重试间隔，避免对无效地址反复发信；
- 自动清理已过期的待验证记录或待切换省份字段。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import quote

from . import mailstate
from .config import get_env, load_env, require_env
from .mailer import FatalMailError, RateLimitError, RecipientError, create_mailer
from .render import render_verification_email
from .supabase_client import SupabaseClient
from .timeutil import today_shanghai


def _env_int(name: str, default: int, min_value: int, max_value: int) -> int:
    try:
        value = int(get_env(name, str(default)) or str(default))
    except ValueError:
        value = default
    return max(min_value, min(max_value, value))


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


def _write_heartbeat(sb: SupabaseClient, summary: dict, *, verbose: bool = True) -> None:
    try:
        sb.upsert(
            "app_meta",
            [{"key": "last_verification_run", "value": summary}],
            "key",
        )
    except Exception as exc:  # noqa: BLE001
        if verbose:
            print(f"⚠️ 写入验证邮件心跳失败：{exc}", file=sys.stderr)


def run(*, dry_run: bool = False, limit: int | None = None, verbose: bool = True) -> dict:
    load_env()
    supabase_url = require_env("SUPABASE_URL")
    service_key = require_env("SUPABASE_SERVICE_ROLE_KEY")
    sb = SupabaseClient(supabase_url, service_key)
    public_site = (
        get_env("PUBLIC_SITE_URL", "https://zyp101.github.io") or "https://zyp101.github.io"
    ).rstrip("/")

    today_str = today_shanghai().isoformat()
    max_daily = _env_int("MAX_DAILY_EMAILS", 200, 1, 300)
    max_verification_per_day = _env_int("MAX_VERIFICATION_EMAILS_PER_DAY", 50, 0, 300)
    max_attempts = _env_int("VERIFY_MAX_ATTEMPTS", 5, 1, 20)
    cooldown_minutes = _env_int("VERIFY_RETRY_COOLDOWN_MINUTES", 15, 1, 1440)
    batch_size = _env_int("SMTP_BATCH_SIZE", 15, 1, 100)
    batch_interval = _env_int("SMTP_BATCH_INTERVAL_SECONDS", 180, 0, 3600)

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    provinces = sb.select("provinces", "id,name,active", params={"order": "id.asc"})
    survey_types = sb.select("survey_types", "id,name,active", params={"order": "id.asc"})
    province_by_id = {int(p["id"]): p for p in provinces}
    survey_by_id = {int(t["id"]): t for t in survey_types}

    rows = sb.select(
        "subscribers",
        "id,email,province_id,pending_province_id,survey_type_id,status,confirmed_at,confirm_token,confirm_expires_at,"
        "confirm_email_sent_at,confirm_send_count,confirm_last_attempt_at,last_subscribe_at,created_at",
        params={
            "confirm_token": "not.is.null",
            "confirm_expires_at": f"gt.{now_iso}",
            "confirm_email_sent_at": "is.null",
            "order": "last_subscribe_at.asc,id.asc",
        },
    )

    # 未超过重试上限的待验证记录，用于心跳/监控显示积压情况。
    pending_rows: list[dict] = []
    for row in rows:
        attempts = int(row.get("confirm_send_count") or 0)
        if attempts < max_attempts:
            pending_rows.append(row)

    due_rows: list[dict] = []
    for row in pending_rows:
        attempts = int(row.get("confirm_send_count") or 0)
        last_attempt = _parse_dt(row.get("confirm_last_attempt_at"))
        if attempts > 0 and last_attempt is not None:
            elapsed = (now - last_attempt).total_seconds()
            if elapsed < cooldown_minutes * 60:
                continue
        due_rows.append(row)

    oldest_pending_at = None
    if pending_rows:
        times = [
            str(row.get("last_subscribe_at") or row.get("created_at") or "")
            for row in pending_rows
        ]
        times = [t for t in times if t]
        if times:
            oldest_pending_at = min(times)

    def _base_summary(**extra) -> dict:
        summary = {
            "date": today_str,
            "due": len(due_rows),
            "pending_unverified": len(pending_rows),
            "oldest_pending_at": oldest_pending_at,
            "sent": 0,
            "failed": 0,
            "invalid": 0,
            "state_failed": 0,
            "rate_limited": False,
            "skipped_due_to_stop": False,
            "skipped_locked": False,
            "skipped_due_to_cap": False,
            "cleaned_deleted": 0,
            "cleaned_reset": 0,
            "fatal_error": False,
            "fatal_reason": "",
            "dry_run": dry_run,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        summary.update(extra)
        return summary

    lock_acquired = False
    verification_sent_today = 0
    if not dry_run:
        stop = mailstate.get_daily_stop(sb, today_str)
        if stop:
            summary = _base_summary(
                rate_limited=True,
                skipped_due_to_stop=True,
                stopped_reason=str(stop.get("reason") or "今日邮件服务已限流停止"),
            )
            _write_heartbeat(sb, summary, verbose=verbose)
            if verbose:
                print(json.dumps(summary, ensure_ascii=False))
            return summary

        lock_owner = f"verification-{uuid.uuid4().hex[:12]}"
        locked, holder = mailstate.acquire_lock(sb, lock_owner, ttl_minutes=35)
        if not locked:
            summary = _base_summary(
                skipped_locked=True,
                lock_holder=str((holder or {}).get("owner") or ""),
            )
            _write_heartbeat(sb, summary, verbose=verbose)
            if verbose:
                print(json.dumps(summary, ensure_ascii=False))
            return summary
        lock_acquired = True
        try:
            verification_sent_today = mailstate.get_verification_sent_today(sb, today_str)
        except Exception as exc:  # noqa: BLE001
            if verbose:
                print(f"⚠️ 读取验证邮件当日计数失败，按 0 处理：{exc}", file=sys.stderr)

    mailer = None
    try:
        # 统一每日发送额度：提醒已发 + 验证已发共用 MAX_DAILY_EMAILS，验证另有每日子上限。
        reminder_sent_today = len(
            sb.select(
                "send_log",
                "subscriber_id",
                params={"send_date": f"eq.{today_str}", "status": "eq.sent"},
            )
        )
        capacity = max(
            0,
            min(
                max_daily - reminder_sent_today - verification_sent_today,
                max_verification_per_day - verification_sent_today,
            ),
        )
        if limit is not None:
            capacity = min(capacity, max(0, int(limit)))

        skipped_due_to_cap = bool(due_rows) and capacity <= 0
        selected = due_rows[:capacity]
        if not dry_run and selected:
            mailer = create_mailer()

        sent = 0
        failed = 0
        invalid = 0
        state_failed = 0
        rate_limited = False
        rate_limit_reason = ""
        fatal_error = False
        fatal_reason = ""

        for idx, row in enumerate(selected):
            email = str(row.get("email") or "")
            token = row.get("confirm_token")
            pid = int(row.get("pending_province_id") or row.get("province_id") or 0)
            tid = int(row.get("survey_type_id") or 0)
            province = province_by_id.get(pid)
            survey_type = survey_by_id.get(tid)
            row_id = int(row["id"])
            if (
                not email
                or not token
                or not province
                or not survey_type
                or not province.get("active")
                or not survey_type.get("active")
            ):
                invalid += 1
                print(f"❌ 验证邮件数据无效或省份/业务已停用，已取消验证：订阅 {row_id}", file=sys.stderr)
                if not dry_run:
                    try:
                        if row.get("status") == "pending" and not row.get("confirmed_at"):
                            sb.delete("subscribers", {"id": f"eq.{row_id}"})
                        else:
                            restore_active = row.get("status") == "pending" and bool(row.get("confirmed_at"))
                            patch = {
                                "confirm_token": None,
                                "confirm_expires_at": None,
                                "confirm_email_sent_at": None,
                                "pending_province_id": None,
                                "confirm_send_count": 0,
                                "confirm_last_attempt_at": None,
                                "confirm_last_error": "省份或业务已停用，验证已取消",
                            }
                            if restore_active:
                                patch["status"] = "active"
                            sb.patch("subscribers", {"id": f"eq.{row_id}"}, patch)
                    except Exception as exc:  # noqa: BLE001
                        state_failed += 1
                        print(f"⚠️ 清理无效验证记录失败 {email}: {exc}", file=sys.stderr)
                continue

            confirm_url = f"{public_site}/verify.html?token={quote(str(token))}"
            subject, html, text = render_verification_email(
                province_name=province["name"],
                survey_type_name=survey_type["name"],
                confirm_url=confirm_url,
            )
            if dry_run:
                if verbose:
                    print(
                        f"[dry-run] 验证邮件 -> {email} | {province['name']}{survey_type['name']} | id={row.get('id')}"
                    )
                sent += 1
                continue

            attempts = int(row.get("confirm_send_count") or 0)
            current_stop = False
            try:
                assert mailer is not None
                message_id = mailer.send(
                    to_email=email,
                    subject=subject,
                    html_content=html,
                    text_content=text,
                )
                sent += 1
                sent_at = datetime.now(timezone.utc).isoformat()
                try:
                    sb.patch(
                        "subscribers",
                        {"id": f"eq.{row_id}"},
                        {
                            "confirm_email_sent_at": sent_at,
                            "confirm_send_count": attempts + 1,
                            "confirm_last_attempt_at": sent_at,
                            "confirm_last_error": None,
                        },
                    )
                except Exception as exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 更新验证邮件发送时间失败 {email}: {exc}", file=sys.stderr)
                verification_sent_today += 1
                try:
                    mailstate.set_verification_sent_today(sb, today_str, verification_sent_today)
                except Exception as exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 更新验证邮件当日计数失败：{exc}", file=sys.stderr)
                if verbose:
                    print(
                        f"✅ 验证邮件已发送 {email} | {province['name']}{survey_type['name']} | {message_id}"
                    )
            except RateLimitError as exc:
                failed += 1
                rate_limited = True
                rate_limit_reason = str(exc)[:500]
                print(f"🛑 验证邮件触发限流，立即停止今日剩余发送：{exc}", file=sys.stderr)
                try:
                    mailstate.set_daily_stop(sb, today_str, rate_limit_reason, "verification")
                except Exception as stop_exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 写入今日限流停止标记失败：{stop_exc}", file=sys.stderr)
                current_stop = True
            except FatalMailError as exc:
                # 发信通道故障：停止整轮，不更新当前订阅者的重试状态。
                failed += 1
                fatal_error = True
                fatal_reason = str(exc)[:500]
                current_stop = True
                print(f"🛑 验证邮件通道致命错误，立即停止本轮发送：{exc}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 - 单封失败不中断整批
                failed += 1
                print(f"❌ 验证邮件发送失败 {email}: {exc}", file=sys.stderr)
                attempt_at = datetime.now(timezone.utc).isoformat()
                patch: dict = {
                    "confirm_send_count": attempts + 1,
                    "confirm_last_attempt_at": attempt_at,
                    "confirm_last_error": str(exc)[:500],
                }
                permanent = isinstance(exc, RecipientError) and exc.permanent
                if permanent:
                    patch["confirm_token"] = None
                    patch["confirm_expires_at"] = None
                    patch["confirm_email_sent_at"] = None
                try:
                    sb.patch("subscribers", {"id": f"eq.{row_id}"}, patch)
                except Exception as patch_exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 更新验证邮件失败记录失败 {email}: {patch_exc}", file=sys.stderr)

            if current_stop:
                break
            if (
                batch_interval > 0
                and batch_size > 0
                and (idx + 1) % batch_size == 0
                and (idx + 1) < len(selected)
            ):
                if mailer is not None and hasattr(mailer, "close"):
                    try:
                        mailer.close()
                    except Exception:  # noqa: BLE001
                        pass
                if verbose:
                    print(f"⏳ 已处理 {idx + 1}/{len(selected)} 封验证邮件，休息 {batch_interval} 秒后继续")
                time.sleep(batch_interval)

        # 清理已过期的待验证记录：未验证成功的 pending 行直接删除；active 行的过期待切换省份字段清空。
        cleaned_deleted = 0
        cleaned_reset = 0
        if not dry_run:
            try:
                expired_rows = sb.select(
                    "subscribers",
                    "id,status,confirmed_at,confirm_expires_at",
                    params={
                        "confirm_token": "not.is.null",
                        "confirm_expires_at": f"lt.{now_iso}",
                        "order": "id.asc",
                    },
                )
                for row in expired_rows[:500]:
                    row_id = int(row["id"])
                    if row.get("status") == "pending" and not row.get("confirmed_at"):
                        try:
                            sb.delete("subscribers", {"id": f"eq.{row_id}"})
                            cleaned_deleted += 1
                        except Exception as exc:  # noqa: BLE001
                            print(f"⚠️ 清理过期待验证订阅失败 id={row_id}: {exc}", file=sys.stderr)
                    else:
                        try:
                            patch = {
                                "confirm_token": None,
                                "confirm_expires_at": None,
                                "confirm_email_sent_at": None,
                                "pending_province_id": None,
                                "confirm_send_count": 0,
                                "confirm_last_attempt_at": None,
                                "confirm_last_error": None,
                            }
                            if row.get("status") == "pending" and row.get("confirmed_at"):
                                patch["status"] = "active"
                            sb.patch("subscribers", {"id": f"eq.{row_id}"}, patch)
                            cleaned_reset += 1
                        except Exception as exc:  # noqa: BLE001
                            print(f"⚠️ 清理过期待切换省份失败 id={row_id}: {exc}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001
                print(f"⚠️ 查询过期待验证记录失败：{exc}", file=sys.stderr)

        summary = _base_summary(
            due=len(due_rows),
            selected=len(selected),
            sent=sent,
            failed=failed,
            invalid=invalid,
            state_failed=state_failed,
            rate_limited=rate_limited,
            fatal_error=fatal_error,
            fatal_reason=fatal_reason,
            skipped_due_to_cap=skipped_due_to_cap,
            due_after_run=max(0, len(due_rows) - sent),
            cleaned_deleted=cleaned_deleted,
            cleaned_reset=cleaned_reset,
            daily_cap=max_daily,
            verification_cap=max_verification_per_day,
            verification_sent_today=verification_sent_today,
            reminder_sent_today=reminder_sent_today,
        )
        if rate_limit_reason:
            summary["stopped_reason"] = rate_limit_reason
        if not dry_run:
            _write_heartbeat(sb, summary, verbose=verbose)
        if verbose:
            print(json.dumps(summary, ensure_ascii=False))
        if rate_limited:
            print("⚠️ 验证邮件触发限流，已写入今日停止标记，今日自动任务不再重试。", file=sys.stderr)
        if skipped_due_to_cap:
            print("⚠️ 今日邮件发送额度已用完，验证邮件顺延到次日。", file=sys.stderr)
        return summary
    finally:
        if mailer is not None and hasattr(mailer, "close"):
            try:
                mailer.close()
            except Exception:  # noqa: BLE001
                pass
        if lock_acquired:
            try:
                mailstate.release_lock(sb, lock_owner)
            except Exception:  # noqa: BLE001
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发送订阅邮箱验证邮件")
    parser.add_argument("--dry-run", action="store_true", help="只列出待发送对象，不发送、不写状态")
    parser.add_argument("--limit", type=int, default=None, help="本次最多处理封数")
    args = parser.parse_args(argv)
    try:
        summary = run(dry_run=args.dry_run, limit=args.limit)
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 验证邮件任务失败：{exc}", file=sys.stderr)
        return 2
    if summary.get("failed") or summary.get("rate_limited") or summary.get("fatal_error"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
