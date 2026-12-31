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

import requests

from . import mailstate
from .config import get_env, load_env, require_env
from .mailer import FatalMailError, RateLimitError, RecipientError, create_mailer
from .render import render_verification_email
from .supabase_client import SupabaseClient
from .tasks import resolve_effective_pair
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


def _ping_healthcheck(summary: dict, *, verbose: bool = True) -> None:
    """可选：配置 HEALTHCHECK_VERIFY_PING_URL 后向 Healthchecks.io 发送验证任务心跳。"""
    url = (get_env("HEALTHCHECK_VERIFY_PING_URL") or "").strip()
    if not url:
        return
    ok = not (
        summary.get("failed")
        or summary.get("state_failed")
        or summary.get("rate_limited")
        or summary.get("fatal_error")
    )
    target = url.rstrip("/") + ("" if ok else "/fail")
    params = {"sent": summary.get("sent", 0), "failed": summary.get("failed", 0)}
    try:
        requests.get(target, params=params, timeout=10)
    except Exception as exc:  # noqa: BLE001
        if verbose:
            print(f"⚠️ 验证任务 Healthcheck 心跳发送失败：{exc}", file=sys.stderr)


def _cleanup_expired(sb: SupabaseClient, now_iso: str) -> tuple[int, int]:
    """清理已过期的待验证记录；带条件过滤，避免把刚刚确认成功的订阅误删/误重置。"""
    cleaned_deleted = 0
    cleaned_reset = 0
    try:
        expired_rows = sb.select(
            "subscribers",
            "id,status,confirmed_at,confirm_expires_at",
            params={
                "status": "eq.pending",
                "confirm_token": "not.is.null",
                "confirm_expires_at": f"lt.{now_iso}",
                "order": "id.asc",
            },
        )
        for row in expired_rows[:500]:
            row_id = int(row["id"])
            if not row.get("confirmed_at"):
                sb.delete(
                    "subscribers",
                    {
                        "id": f"eq.{row_id}",
                        "status": "eq.pending",
                        "confirmed_at": "is.null",
                        "confirm_token": "not.is.null",
                        "confirm_expires_at": f"lt.{now_iso}",
                    },
                )
                cleaned_deleted += 1
            else:
                patch_expired = {
                    "status": "active",
                    "confirm_token": None,
                    "confirm_expires_at": None,
                    "confirm_email_sent_at": None,
                    "pending_province_id": None,
                    "confirm_send_count": 0,
                    "confirm_last_attempt_at": None,
                    "confirm_last_error": None,
                }
                sb.patch(
                    "subscribers",
                    {
                        "id": f"eq.{row_id}",
                        "status": "eq.pending",
                        "confirmed_at": "not.is.null",
                        "confirm_token": "not.is.null",
                        "confirm_expires_at": f"lt.{now_iso}",
                    },
                    patch_expired,
                )
                cleaned_reset += 1
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ 清理过期待验证记录失败：{exc}", file=sys.stderr)
    return cleaned_deleted, cleaned_reset


def run(*, dry_run: bool = False, limit: int | None = None, verbose: bool = True) -> dict:
    load_env()
    supabase_url = require_env("SUPABASE_URL")
    service_key = require_env("SUPABASE_SERVICE_ROLE_KEY")
    sb = SupabaseClient(supabase_url, service_key)
    public_site = (
        get_env("PUBLIC_SITE_URL", "https://zyp101.github.io") or "https://zyp101.github.io"
    ).rstrip("/")

    today_str = today_shanghai().isoformat()
    max_daily = _env_int("MAX_DAILY_EMAILS", 280, 1, 300)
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

    # 校验每个待验证订阅是否仍有有效任务库（含继承）；避免任务库被清空/来源停用后仍发出验证邮件。
    active_task_rows = sb.select("tasks", "province_id,survey_type_id", params={"active": "eq.true"})
    inheritance_rows = sb.select(
        "task_inheritance",
        "province_id,survey_type_id,source_province_id,source_survey_type_id",
    )
    active_task_pairs = {
        (int(r["province_id"]), int(r["survey_type_id"]))
        for r in active_task_rows
        if r.get("province_id") and r.get("survey_type_id")
    }
    inheritance_by_pair = {
        (int(r["province_id"]), int(r["survey_type_id"])): (
            int(r["source_province_id"]),
            int(r["source_survey_type_id"]),
        )
        for r in inheritance_rows
    }
    active_province_ids = {int(p["id"]) for p in provinces if p.get("active")}
    active_survey_type_ids = {int(t["id"]) for t in survey_types if t.get("active")}

    def _has_effective_library(province_id: int, survey_type_id: int) -> bool:
        return (
            resolve_effective_pair(
                province_id,
                survey_type_id,
                active_task_pairs,
                inheritance_by_pair,
                active_province_ids,
                active_survey_type_ids,
            )
            is not None
        )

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
            "fatal_error": False,
            "skipped_due_to_stop": False,
            "skipped_locked": False,
            "skipped_due_to_cap": False,
            "yielded_lock": False,
            "cleaned_deleted": 0,
            "cleaned_reset": 0,
            "dry_run": dry_run,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        }
        summary.update(extra)
        return summary

    lock_acquired = False
    lock_owner = f"verification-{uuid.uuid4().hex[:12]}"
    verification_sent_today = 0
    cleaned_deleted = 0
    cleaned_reset = 0
    if not dry_run:
        # 清理过期记录只改数据库、不发信，不需要占用发信锁；带条件更新避免误伤刚确认的订阅。
        cleaned_deleted, cleaned_reset = _cleanup_expired(sb, now_iso)

        stop = mailstate.get_daily_stop(sb, today_str)
        if stop:
            summary = _base_summary(
                rate_limited=True,
                skipped_due_to_stop=True,
                stopped_reason=str(stop.get("reason") or "今日邮件服务已限流停止"),
                cleaned_deleted=cleaned_deleted,
                cleaned_reset=cleaned_reset,
            )
            _write_heartbeat(sb, summary, verbose=verbose)
            _ping_healthcheck(summary, verbose=verbose)
            if verbose:
                print(json.dumps(summary, ensure_ascii=False))
            return summary

        # 没有到期的验证邮件时不申请发信锁，避免每 5 分钟占用锁并与 07:00 提醒任务冲突。
        if not due_rows:
            try:
                verification_sent_today = mailstate.get_verification_sent_today(sb, today_str)
            except Exception:
                verification_sent_today = 0
            summary = _base_summary(
                skipped_due_to_cap=False,
                idle_no_due=True,
                cleaned_deleted=cleaned_deleted,
                cleaned_reset=cleaned_reset,
                verification_sent_today=verification_sent_today,
            )
            _write_heartbeat(sb, summary, verbose=verbose)
            _ping_healthcheck(summary, verbose=verbose)
            if verbose:
                print(json.dumps(summary, ensure_ascii=False))
            return summary

        locked, holder = mailstate.acquire_lock(sb, lock_owner, ttl_minutes=35)
        if not locked:
            summary = _base_summary(
                skipped_locked=True,
                lock_holder=str((holder or {}).get("owner") or ""),
                cleaned_deleted=cleaned_deleted,
                cleaned_reset=cleaned_reset,
            )
            _write_heartbeat(sb, summary, verbose=verbose)
            _ping_healthcheck(summary, verbose=verbose)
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
        yielded_lock = False

        for idx, row in enumerate(selected):
            # 发送前确认发信锁仍属于本任务；若锁已丢失则立即让出，避免并发占用同一个 SMTP 账号。
            if not dry_run and not mailstate.lock_owned_by(sb, lock_owner):
                yielded_lock = True
                print("⚠️ 发信锁已不再属于本任务，验证任务提前让出剩余发送，等待下一轮验证触发。", file=sys.stderr)
                break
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
                or not _has_effective_library(pid, tid)
            ):
                invalid += 1
                print(f"❌ 验证邮件数据无效、省份/业务已停用或暂无任务库，已取消验证：订阅 {row_id}", file=sys.stderr)
                if not dry_run:
                    try:
                        if row.get("status") == "pending" and not row.get("confirmed_at"):
                            sb.delete("subscribers", {"id": f"eq.{row_id}"})
                        else:
                            patch_invalid = {
                                "confirm_token": None,
                                "confirm_expires_at": None,
                                "confirm_email_sent_at": None,
                                "pending_province_id": None,
                                "confirm_send_count": 0,
                                "confirm_last_attempt_at": None,
                                "confirm_last_error": "省份/业务已停用或暂无可用任务库，验证已取消",
                            }
                            if row.get("status") == "pending" and row.get("confirmed_at"):
                                patch_invalid["status"] = "active"
                            sb.patch("subscribers", {"id": f"eq.{row_id}"}, patch_invalid)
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
            previous_attempt_at = row.get("confirm_last_attempt_at")
            current_rate_limited = False
            current_fatal_error = False

            # 发送前先落库本轮尝试次数与时间：即使发信后状态更新失败，下一轮也会先等待冷却时间，
            # 避免每 5 分钟重复发送同一封验证邮件。
            attempt_at = datetime.now(timezone.utc).isoformat()
            try:
                sb.patch(
                    "subscribers",
                    {"id": f"eq.{row_id}"},
                    {
                        "confirm_send_count": attempts + 1,
                        "confirm_last_attempt_at": attempt_at,
                        "confirm_last_error": None,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                state_failed += 1
                print(f"⚠️ 发送前写入验证尝试记录失败，跳过 {email}: {exc}", file=sys.stderr)
                continue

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
                    sb.patch(
                        "subscribers",
                        {"id": f"eq.{row_id}"},
                        {
                            "confirm_send_count": attempts,
                            "confirm_last_attempt_at": previous_attempt_at,
                            "confirm_last_error": rate_limit_reason,
                        },
                    )
                except Exception as patch_exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 回退验证尝试次数失败 {email}: {patch_exc}", file=sys.stderr)
                try:
                    mailstate.set_daily_stop(sb, today_str, rate_limit_reason, "verification")
                except Exception as stop_exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 写入今日限流停止标记失败：{stop_exc}", file=sys.stderr)
                current_rate_limited = True
            except FatalMailError as exc:
                # 认证失败/全局故障：立即停止整轮，回退订阅者重试次数或错误。
                failed += 1
                fatal_error = True
                fatal_reason = str(exc)[:500]
                current_fatal_error = True
                print(f"🛑 验证邮件服务致命错误，立即停止本轮：{exc}", file=sys.stderr)
                try:
                    sb.patch(
                        "subscribers",
                        {"id": f"eq.{row_id}"},
                        {
                            "confirm_send_count": attempts,
                            "confirm_last_attempt_at": previous_attempt_at,
                            "confirm_last_error": fatal_reason,
                        },
                    )
                except Exception as patch_exc:  # noqa: BLE001
                    state_failed += 1
                    print(f"⚠️ 回退验证尝试次数失败 {email}: {patch_exc}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 - 单封失败不中断整批
                failed += 1
                error_text = str(exc)[:500]
                print(f"❌ 验证邮件发送失败 {email}: {exc}", file=sys.stderr)
                permanent = isinstance(exc, RecipientError) and exc.permanent
                if permanent:
                    if row.get("status") == "pending" and not row.get("confirmed_at"):
                        # 新订阅邮箱永久无效：直接删除 pending 行，避免永久卡在“等待发送”。
                        try:
                            sb.delete("subscribers", {"id": f"eq.{row_id}"})
                        except Exception as patch_exc:  # noqa: BLE001
                            state_failed += 1
                            print(f"⚠️ 删除无效待验证订阅失败 {email}: {patch_exc}", file=sys.stderr)
                            try:
                                sb.patch(
                                    "subscribers",
                                    {"id": f"eq.{row_id}"},
                                    {
                                        "confirm_token": None,
                                        "confirm_expires_at": None,
                                        "confirm_email_sent_at": None,
                                        "confirm_last_error": error_text,
                                    },
                                )
                            except Exception:
                                pass
                    else:
                        # 老订阅重新提交/切换省份时验证失败：恢复原生效订阅，避免永久停在 pending。
                        try:
                            sb.patch(
                                "subscribers",
                                {"id": f"eq.{row_id}"},
                                {
                                    "status": "active",
                                    "pending_province_id": None,
                                    "confirm_token": None,
                                    "confirm_expires_at": None,
                                    "confirm_email_sent_at": None,
                                    "confirm_send_count": 0,
                                    "confirm_last_attempt_at": None,
                                    "confirm_last_error": error_text,
                                },
                            )
                        except Exception as patch_exc:  # noqa: BLE001
                            state_failed += 1
                            print(f"⚠️ 恢复原生效订阅失败 {email}: {patch_exc}", file=sys.stderr)
                else:
                    try:
                        sb.patch(
                            "subscribers",
                            {"id": f"eq.{row_id}"},
                            {"confirm_last_error": error_text},
                        )
                    except Exception as patch_exc:  # noqa: BLE001
                        state_failed += 1
                        print(f"⚠️ 更新验证邮件失败记录失败 {email}: {patch_exc}", file=sys.stderr)

            if current_rate_limited or current_fatal_error:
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

        summary = _base_summary(
            due=len(due_rows),
            selected=len(selected),
            sent=sent,
            failed=failed,
            invalid=invalid,
            state_failed=state_failed,
            rate_limited=rate_limited,
            fatal_error=fatal_error,
            skipped_due_to_cap=skipped_due_to_cap,
            yielded_lock=yielded_lock,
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
        if fatal_reason:
            summary["fatal_reason"] = fatal_reason
        if not dry_run:
            _write_heartbeat(sb, summary, verbose=verbose)
            _ping_healthcheck(summary, verbose=verbose)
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
    if summary.get("failed") or summary.get("rate_limited"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
