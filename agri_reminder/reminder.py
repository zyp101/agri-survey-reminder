"""每日提醒任务：紧急任务每日、非紧急任务周报、小批次发送并在限流时停止当天发送。"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import date, datetime, timezone
from urllib.parse import quote

import requests

from .config import get_env, load_env, require_env
from . import mailstate
from .mailer import FatalMailError, RateLimitError, RecipientError, create_mailer
from .render import render_email
from .supabase_client import SupabaseClient
from .tasks import build_task_views, choose_email_kind, resolve_effective_pair, sort_candidates, split_views
from .timeutil import today_shanghai


def _env_int(name: str, default: int, min_value: int, max_value: int) -> int:
    try:
        value = int(get_env(name, str(default)) or str(default))
    except ValueError:
        value = default
    return max(min_value, min(max_value, value))


def _load_data(sb: SupabaseClient, today: date):
    provinces = sb.select(
        "provinces",
        "id,name,code,active,sort_order",
        params={"active": "eq.true", "order": "sort_order.asc,id.asc"},
    )
    survey_types = sb.select(
        "survey_types",
        "id,name,code,active,sort_order",
        params={"active": "eq.true", "order": "sort_order.asc,id.asc"},
    )
    tasks = sb.select(
        "tasks",
        "id,province_id,survey_type_id,table_no,name,content,period,table_type,unit,exempt,default_city_md,default_province_md,sort_order,active",
        params={"active": "eq.true", "order": "sort_order.asc,id.asc"},
    )
    inheritance = sb.select(
        "task_inheritance",
        "province_id,survey_type_id,source_province_id,source_survey_type_id",
        params={"order": "province_id.asc,survey_type_id.asc"},
    )
    subscribers = sb.select(
        "subscribers",
        "id,email,province_id,survey_type_id,status,unsubscribe_token,digest_weekday,confirmed_at,failure_count,last_sent_at",
        params={"status": "eq.active", "confirmed_at": "not.is.null", "order": "id.asc"},
    )
    logs = sb.select(
        "send_log",
        "subscriber_id,status",
        params={"send_date": f"eq.{today.isoformat()}"},
    )
    return provinces, survey_types, tasks, inheritance, subscribers, logs


def _resolve_tasks(
    province_id: int,
    survey_type_id: int,
    tasks_by_pair: dict[tuple[int, int], list[dict]],
    inheritance_by_pair: dict[tuple[int, int], tuple[int, int]],
    active_provinces: set[int] | None = None,
    active_types: set[int] | None = None,
) -> list[dict]:
    """解析某省某业务的任务库：优先自有任务，否则沿同业务继承链查找任务库。

    与数据库 resolve_task_library_source 保持一致：每一级来源省份、业务都必须启用，
    否则停止继承，不能借道已停用的中间省份继续拿到更上游的任务。
    """
    pair = resolve_effective_pair(
        province_id,
        survey_type_id,
        tasks_by_pair.keys(),
        inheritance_by_pair,
        active_provinces,
        active_types,
    )
    return tasks_by_pair.get(pair, []) if pair else []


def run(
    *,
    dry_run: bool = False,
    limit: int | None = None,
    today: date | None = None,
    verbose: bool = True,
    force: bool = False,
) -> dict:
    load_env()
    supabase_url = require_env("SUPABASE_URL")
    service_key = require_env("SUPABASE_SERVICE_ROLE_KEY")
    sb = SupabaseClient(supabase_url, service_key)

    today = today or today_shanghai()
    today_str = today.isoformat()
    deadline_mode = get_env("REMINDER_DEADLINE_MODE", "city_first") or "city_first"
    public_site = (get_env("PUBLIC_SITE_URL", "https://zyp101.github.io") or "https://zyp101.github.io").rstrip("/")
    try:
        max_daily = int(get_env("MAX_DAILY_EMAILS", "280") or "280")
    except ValueError:
        max_daily = 280
    max_daily = max(1, min(max_daily, 300))
    try:
        max_verification = int(get_env("MAX_VERIFICATION_EMAILS_PER_DAY", "50") or "50")
    except ValueError:
        max_verification = 50
    max_verification = max(0, min(max_verification, max_daily))
    try:
        max_reminder_daily = int(
            get_env("MAX_REMINDER_EMAILS_PER_DAY", str(max_daily - max_verification))
            or str(max_daily - max_verification)
        )
    except ValueError:
        max_reminder_daily = max_daily - max_verification
    # 提醒上限不超过每日总上限；扣除给验证邮件预留的额度，避免提醒在早上占满全部额度。
    max_reminder_daily = max(0, min(max_reminder_daily, max_daily))
    reminder_reserve = max(0, max_daily - max_reminder_daily)
    batch_size = _env_int("SMTP_BATCH_SIZE", 15, 1, 100)
    batch_interval = _env_int("SMTP_BATCH_INTERVAL_SECONDS", 180, 0, 3600)
    lock_wait_seconds = _env_int("REMINDER_LOCK_WAIT_SECONDS", 600, 0, 1800)
    lock_poll_seconds = _env_int("REMINDER_LOCK_POLL_SECONDS", 10, 1, 60)

    def _skipped_summary(**extra) -> dict:
        summary = {
            "date": today_str,
            "dry_run": dry_run,
            "active_subscribers": 0,
            "already_sent_today": 0,
            "candidates": 0,
            "sent": 0,
            "failed": 0,
            "log_failed": 0,
            "state_failed": 0,
            "deferred": 0,
            "daily_cap": max_daily,
            "reminder_daily_cap": max_reminder_daily,
            "verification_reserve": reminder_reserve,
            "rate_limited": False,
            "fatal_error": False,
            "forced": bool(force),
            "skipped_due_to_stop": False,
            "skipped_locked": False,
            "verification_sent_today": 0,
            "batch_size": batch_size,
            "batch_interval_seconds": batch_interval,
            "lock_wait_seconds": lock_wait_seconds,
        }
        summary.update(extra)
        return summary

    lock_acquired = False
    lock_owner = f"reminder-{uuid.uuid4().hex[:12]}"
    verification_sent_today = 0
    if not dry_run:
        if force:
            try:
                mailstate.clear_daily_stop(sb)
            except Exception as exc:  # noqa: BLE001
                if verbose:
                    print(f"⚠️ 清除今日限流停止标记失败：{exc}", file=sys.stderr)
        else:
            stop = mailstate.get_daily_stop(sb, today_str)
            if stop:
                summary = _skipped_summary(
                    rate_limited=True,
                    skipped_due_to_stop=True,
                    stopped_reason=str(stop.get("reason") or "今日邮件服务已限流停止"),
                )
                if verbose:
                    print(json.dumps(summary, ensure_ascii=False))
                _write_heartbeat(sb, summary, verbose=verbose)
                _ping_healthcheck(summary, verbose=verbose)
                return summary

        locked, holder = mailstate.acquire_lock_with_retry(
            sb,
            lock_owner,
            ttl_minutes=190,
            wait_seconds=lock_wait_seconds,
            poll_seconds=lock_poll_seconds,
        )
        if not locked:
            summary = _skipped_summary(
                skipped_locked=True,
                lock_holder=str((holder or {}).get("owner") or ""),
            )
            if verbose:
                print(json.dumps(summary, ensure_ascii=False))
            _write_heartbeat(sb, summary, verbose=verbose)
            _ping_healthcheck(summary, verbose=verbose)
            return summary
        lock_acquired = True
        try:
            verification_sent_today = mailstate.get_verification_sent_today(sb, today_str)
        except Exception as exc:  # noqa: BLE001
            if verbose:
                print(f"⚠️ 读取验证邮件当日计数失败，按 0 处理：{exc}", file=sys.stderr)

    mailer = None
    try:
        provinces, survey_types, tasks, inheritance, subscribers, logs = _load_data(sb, today)
        province_by_id = {int(p["id"]): p for p in provinces}
        survey_by_id = {int(t["id"]): t for t in survey_types}
        tasks_by_pair: dict[tuple[int, int], list[dict]] = {}
        for task in tasks:
            pid = int(task.get("province_id") or 0)
            tid = int(task.get("survey_type_id") or 0)
            if pid and tid and pid in province_by_id and tid in survey_by_id:
                tasks_by_pair.setdefault((pid, tid), []).append(task)
        inheritance_by_pair = {
            (int(row["province_id"]), int(row["survey_type_id"])): (
                int(row["source_province_id"]),
                int(row["source_survey_type_id"]),
            )
            for row in inheritance
        }
        previous_logs = {
            int(log["subscriber_id"]): log.get("status")
            for log in logs
        }
        # 历史遗留的 sending 说明上一次运行在发送前后异常退出：
        # 无法确认邮件是否已被 SMTP 接受，按“今日已尝试”处理，宁可当天漏发也不重复轰炸；
        # 如需补发可由管理员手动触发 force。
        sent_today = {sid for sid, status in previous_logs.items() if status in ("sent", "sending")}
        views_cache: dict[tuple[int, int], list[dict]] = {}
        candidates: list[dict] = []

        for subscriber in subscribers:
            sid = int(subscriber["id"])
            if not force and sid in sent_today:
                continue
            pid = int(subscriber["province_id"])
            type_id = int(subscriber.get("survey_type_id") or 0)
            province = province_by_id.get(pid)
            survey_type = survey_by_id.get(type_id)
            if not province or not survey_type:
                continue
            cache_key = (pid, type_id)
            if cache_key not in views_cache:
                resolved_tasks = _resolve_tasks(
                    pid,
                    type_id,
                    tasks_by_pair,
                    inheritance_by_pair,
                    set(province_by_id),
                    set(survey_by_id),
                )
                if not resolved_tasks:
                    continue
                views_cache[cache_key] = build_task_views(
                    resolved_tasks,
                    {},
                    today,
                    deadline_mode=deadline_mode,
                )
            urgent, nonurgent, exempt = split_views(views_cache[cache_key])
            digest_weekday = int(subscriber.get("digest_weekday") or 1)
            kind = choose_email_kind(urgent, nonurgent, today, digest_weekday)
            if not kind:
                continue
            candidates.append(
                {
                    "subscriber": subscriber,
                    "province": province,
                    "survey_type": survey_type,
                    "kind": kind,
                    "urgent": urgent,
                    "nonurgent": nonurgent,
                    "exempt": exempt,
                }
            )

        candidates = sort_candidates(candidates)
        # 同时受“提醒日上限（已给验证预留额度）”和“当日总上限”约束。
        available = max(
            0,
            min(
                max_reminder_daily - len(sent_today),
                max_daily - len(sent_today) - verification_sent_today,
            ),
        )
        if limit is not None:
            available = min(available, max(0, int(limit)))
        selected = candidates[:available]
        deferred = candidates[len(selected):]

        if not dry_run and selected:
            mailer = create_mailer()

        sent_count = 0
        failed_count = 0
        log_failed_count = 0
        state_failed_count = 0
        rate_limited = False
        rate_limit_reason = ""
        fatal_error = False
        fatal_reason = ""
        stopped_at = len(selected)

        for idx, cand in enumerate(selected):
            subscriber = cand["subscriber"]
            province = cand["province"]
            survey_type = cand["survey_type"]
            sid = int(subscriber["id"])
            token = subscriber.get("unsubscribe_token") or ""
            unsubscribe_url = f"{public_site}/unsubscribe.html?token={quote(str(token))}" if token else None
            subject, html, text = render_email(
                province_name=province["name"],
                today=today,
                kind=cand["kind"],
                urgent=cand["urgent"],
                nonurgent=cand["nonurgent"],
                exempt=cand["exempt"],
                unsubscribe_url=unsubscribe_url,
                survey_type_name=survey_type.get("name") or "农业调查",
            )
            email = subscriber["email"]
            if dry_run:
                if verbose:
                    print(
                        f"[dry-run] {email} | {province['name']}{survey_type.get('name') or ''} | {cand['kind']} | "
                        f"urgent={len(cand['urgent'])} weekly={len(cand['nonurgent'])}"
                    )
                sent_count += 1
                continue

            log_row = {
                "send_date": today_str,
                "subscriber_id": sid,
                "email": email,
                "province_id": int(province["id"]),
                "survey_type_id": int(survey_type["id"]),
                "kind": cand["kind"],
                "status": "sending",
                "message_id": None,
                "error": None,
            }
            force_resend_sent = bool(force and previous_logs.get(sid) in ("sent", "sending"))
            if not force_resend_sent:
                # 发送前先占位写入日志：写入失败就不发信；若进程在发送期间异常退出，
                # 下一次运行会把遗留的 sending 记录视为今日已尝试，不再自动重发。
                try:
                    sb.upsert("send_log", [dict(log_row)], "send_date,subscriber_id")
                except Exception as exc:  # noqa: BLE001
                    log_failed_count += 1
                    print(f"❌ 发送前占位写入日志失败，跳过 {email}: {exc}", file=sys.stderr)
                    continue

            current_rate_limited = False
            current_fatal_error = False
            try:
                assert mailer is not None
                message_id = mailer.send(
                    to_email=email,
                    subject=subject,
                    html_content=html,
                    text_content=text,
                    headers={"List-Unsubscribe": f"<{unsubscribe_url}>"} if unsubscribe_url else None,
                )
                log_row["status"] = "sent"
                log_row["message_id"] = message_id or None
                sent_count += 1
                try:
                    sb.patch(
                        "subscribers",
                        {"id": f"eq.{sid}"},
                        {"last_sent_at": datetime.now(timezone.utc).isoformat()},
                    )
                except Exception as exc:  # noqa: BLE001
                    state_failed_count += 1
                    print(f"⚠️ 更新最近发送时间失败 {email}: {exc}", file=sys.stderr)
                if verbose:
                    print(f"✅ 已发送 {email} | {province['name']}{survey_type.get('name') or ''} | {cand['kind']} | {message_id}")
            except RateLimitError as exc:
                # 限流/群发拒绝：记录当前失败，写入当天停止标记并立即停止；不重试、不计入订阅者失败次数。
                failed_count += 1
                log_row["status"] = "failed"
                log_row["error"] = str(exc)[:1000]
                rate_limited = True
                rate_limit_reason = str(exc)[:500]
                stopped_at = idx + 1
                current_rate_limited = True
                print(f"🛑 触发邮件服务限流，立即停止今日剩余发送 {email}: {exc}", file=sys.stderr)
                try:
                    mailstate.set_daily_stop(sb, today_str, rate_limit_reason, "reminder")
                except Exception as stop_exc:  # noqa: BLE001
                    state_failed_count += 1
                    print(f"⚠️ 写入今日限流停止标记失败：{stop_exc}", file=sys.stderr)
            except FatalMailError as exc:
                # SMTP 认证失败/全局网络故障：对全部收件人都会失败，立即中止整轮，不计入订阅者失败次数。
                failed_count += 1
                log_row["status"] = "failed"
                log_row["error"] = str(exc)[:1000]
                fatal_error = True
                fatal_reason = str(exc)[:500]
                stopped_at = idx + 1
                current_fatal_error = True
                print(f"🛑 邮件服务致命错误，立即停止本轮发送 {email}: {exc}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 - 单封失败不能中断整批
                failed_count += 1
                log_row["status"] = "failed"
                log_row["error"] = str(exc)[:1000]
                print(f"❌ 发送失败 {email}: {exc}", file=sys.stderr)
                permanent = isinstance(exc, RecipientError) and exc.permanent
                if permanent or _is_recipient_failure(exc):
                    fail_count = int(subscriber.get("failure_count") or 0) + 1
                    patch = {"failure_count": fail_count, "last_error": str(exc)[:500]}
                    if permanent or fail_count >= 5:
                        patch["status"] = "bounced"
                    try:
                        sb.patch("subscribers", {"id": f"eq.{sid}"}, patch)
                        if patch.get("status") == "bounced":
                            reason = "邮箱地址无效" if permanent else f"连续失败 {fail_count} 次"
                            print(f"⚠️ {reason}，已暂停订阅：{email}", file=sys.stderr)
                    except Exception as patch_exc:  # noqa: BLE001
                        state_failed_count += 1
                        print(f"⚠️ 更新订阅失败次数失败 {email}: {patch_exc}", file=sys.stderr)

            # 强制重发已成功订阅者且本次失败时，保留当天原有的 sent 记录，不降级为 failed。
            if not (force_resend_sent and log_row["status"] == "failed"):
                try:
                    sb.upsert("send_log", [log_row], "send_date,subscriber_id")
                except Exception as exc:  # noqa: BLE001
                    log_failed_count += 1
                    print(f"❌ 写入发送日志失败 {email}: {exc}", file=sys.stderr)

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
                remaining = len(selected) - (idx + 1)
                if verbose:
                    print(
                        f"⏳ 已处理 {idx + 1}/{len(selected)} 封，休息 {batch_interval} 秒后继续"
                        f"（剩余 {remaining} 封）"
                    )
                time.sleep(batch_interval)

        remaining_after_stop = max(0, len(selected) - stopped_at) if (rate_limited or fatal_error) else 0
        deferred_total = len(deferred) + remaining_after_stop
        summary = {
            "date": today_str,
            "dry_run": dry_run,
            "active_subscribers": len(subscribers),
            "already_sent_today": len(sent_today),
            "candidates": len(candidates),
            "sent": sent_count,
            "failed": failed_count,
            "log_failed": log_failed_count,
            "state_failed": state_failed_count,
            "deferred": deferred_total,
            "daily_cap": max_daily,
            "reminder_daily_cap": max_reminder_daily,
            "verification_reserve": reminder_reserve,
            "rate_limited": rate_limited,
            "fatal_error": fatal_error,
            "forced": bool(force),
            "skipped_due_to_stop": False,
            "skipped_locked": False,
            "verification_sent_today": verification_sent_today,
            "batch_size": batch_size,
            "batch_interval_seconds": batch_interval,
            "lock_wait_seconds": lock_wait_seconds,
        }
        if rate_limit_reason:
            summary["stopped_reason"] = rate_limit_reason
        if fatal_reason:
            summary["fatal_reason"] = fatal_reason
        if verbose:
            print(json.dumps(summary, ensure_ascii=False))
        if rate_limited:
            print(
                f"⚠️ 邮件服务限流，今日剩余 {remaining_after_stop} 封已延后，"
                "今日自动任务不再重试（手动 force 才覆盖）。",
                file=sys.stderr,
            )
        if deferred:
            print(
                f"⚠️ 今日达到 {max_daily} 封上限，已延后 {len(deferred)} 封；"
                "请保持每日实际发送量在上限以内。",
                file=sys.stderr,
            )
        if not dry_run:
            _write_heartbeat(sb, summary, verbose=verbose)
            _ping_healthcheck(summary, verbose=verbose)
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


def _is_recipient_failure(exc: Exception) -> bool:
    """仅对明确的收件邮箱问题累计失败次数，避免把限流、发件人或系统故障误判为邮箱异常。"""
    if isinstance(exc, RateLimitError):
        return False
    if isinstance(exc, RecipientError):
        return True
    text = str(exc).lower()
    if any(
        token in text
        for token in (
            "frequency limited",
            "sender frequency",
            "ip frequency",
            "rate limit",
            "限流",
        )
    ):
        return False
    if "brevo 返回 400" not in text and "brevo 返回 422" not in text:
        return False
    if "sender" in text:
        return False
    return any(token in text for token in ("invalid email", "invalid_email", "recipient", "email address"))


def _write_heartbeat(sb: SupabaseClient, summary: dict, *, verbose: bool = True) -> None:
    """把最近一次提醒运行结果写入 app_meta，供管理后台检查定时任务是否正常。"""
    payload = dict(summary)
    payload["finished_at"] = datetime.now(timezone.utc).isoformat()
    try:
        sb.upsert(
            "app_meta",
            [{"key": "last_reminder_run", "value": payload}],
            "key",
        )
    except Exception as exc:  # noqa: BLE001
        if verbose:
            print(f"⚠️ 写入提醒心跳失败：{exc}", file=sys.stderr)


def _ping_healthcheck(summary: dict, *, verbose: bool = True) -> None:
    """可选：配置 HEALTHCHECK_PING_URL 后，向 Healthchecks.io 发送成功/失败心跳。"""
    url = (get_env("HEALTHCHECK_PING_URL") or "").strip()
    if not url:
        return
    ok = not (
        summary.get("failed")
        or summary.get("log_failed")
        or summary.get("state_failed")
        or summary.get("deferred")
        or summary.get("rate_limited")
        or summary.get("fatal_error")
        or summary.get("skipped_locked")
    )
    target = url.rstrip("/") + ("" if ok else "/fail")
    params = {
        "sent": summary.get("sent", 0),
        "failed": summary.get("failed", 0),
        "deferred": summary.get("deferred", 0),
    }
    try:
        requests.get(target, params=params, timeout=10)
    except Exception as exc:  # noqa: BLE001
        if verbose:
            print(f"⚠️ Healthcheck 心跳发送失败：{exc}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发送农业调查任务每日提醒")
    parser.add_argument("--dry-run", action="store_true", help="只计算不发送，不写日志")
    parser.add_argument("--limit", type=int, default=None, help="本次最多发送封数")
    parser.add_argument("--today", default=None, help="模拟日期 YYYY-MM-DD（调试用）")
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略今日已发送记录与限流停止标记，强制重新发送一遍（同一天会重复发信，谨慎使用）",
    )
    args = parser.parse_args(argv)

    today_arg = date.fromisoformat(args.today) if args.today else None
    force = args.force or (get_env("FORCE_SEND") or "").strip().lower() in ("1", "true", "yes", "on")
    try:
        summary = run(dry_run=args.dry_run, limit=args.limit, today=today_arg, force=force)
    except Exception as exc:
        print(f"❌ 任务失败：{exc}", file=sys.stderr)
        return 2
    if summary.get("failed") or summary.get("log_failed") or summary.get("skipped_locked"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())