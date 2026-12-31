"""监控提醒任务心跳；发现异常时通过 QQ 邮箱 SMTP 通知管理员。

设计目的：
- 不依赖外部 Healthchecks.io 账号，也不额外占用订阅者额度；
- 由 GitHub Actions 定时运行（默认北京时间 09:35、12:35，cron-job.org 09:30、12:30 外部触发）；
- 读取 app_meta.last_reminder_run，判断是否超过 22 小时未运行、是否有发送失败、限流中止或达到每日上限产生延后；
- 读取 app_meta.last_verification_run 并检查待验证订阅积压，覆盖新订阅验证邮件链路；
- 异常时只给 app_admins 中 role=admin 的账号发送邮件，并按“日期 + 异常原因”去重，避免重复轰炸；
- 告警优先使用 QQ SMTP；当天已触发 app_meta.mail_daily_stop 时改用 Brevo 备用通道；
- QQ SMTP 在告警时遇到限流或致命错误，会自动切换 Brevo 重试同一管理员并继续发送；
- 没有 Brevo 备用配置且当天已限流时，不再发送告警并返回退出码 2。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import sys
from datetime import datetime, timezone

from . import mailstate
from .config import SHANGHAI_TZ, get_env, load_env, require_env
from .mailer import FatalMailError, RateLimitError, create_mailer
from .supabase_client import SupabaseClient

BEIJING = SHANGHAI_TZ
DEFAULT_STALE_HOURS = 22
DEFAULT_VERIFICATION_STALE_MINUTES = 30
DEFAULT_VERIFICATION_BACKLOG_MINUTES = 15


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def evaluate_heartbeat_details(
    row: dict | None, now_utc: datetime, stale_hours: float = DEFAULT_STALE_HOURS
) -> list[tuple[str, str]]:
    """返回 (稳定原因代码, 可读说明) 列表；原因代码用于同日去重，不包含动态数字。"""
    findings: list[tuple[str, str]] = []
    if not row:
        return [("heartbeat_missing", "尚未记录到任何提醒运行心跳，请检查 cron-job.org 和 GitHub Actions 是否正常触发。")]

    value = row.get("value") if isinstance(row.get("value"), dict) else {}
    finished_raw = value.get("finished_at") or row.get("updated_at")
    finished = _parse_dt(finished_raw)
    if finished is None:
        findings.append(("heartbeat_time_invalid", "提醒运行记录缺少有效时间，无法判断是否正常。"))
    else:
        age_hours = (now_utc - finished).total_seconds() / 3600
        if age_hours > stale_hours:
            findings.append(("heartbeat_stale", f"上次提醒运行距今 {age_hours:.1f} 小时，已超过 {stale_hours:g} 小时。"))

    if value.get("rate_limited"):
        extra = f"（{value.get('stopped_reason')}）" if value.get("stopped_reason") else ""
        findings.append(("rate_limited", f"上次提醒因邮箱限流提前停止{extra}。"))
    if value.get("fatal_error"):
        extra = f"（{value.get('fatal_reason')}）" if value.get("fatal_reason") else ""
        findings.append(("fatal_error", f"上次提醒因邮件通道致命错误中止{extra}。"))
    if int(value.get("failed") or 0) > 0:
        findings.append(("send_failed", f"上次提醒有 {int(value.get('failed') or 0)} 封邮件发送失败。"))
    if int(value.get("log_failed") or 0) > 0:
        findings.append(("log_failed", f"上次提醒有 {int(value.get('log_failed') or 0)} 条发送日志写入失败。"))
    if int(value.get("state_failed") or 0) > 0:
        findings.append(("state_failed", f"上次提醒有 {int(value.get('state_failed') or 0)} 次订阅状态更新失败。"))
    if int(value.get("deferred") or 0) > 0:
        if value.get("rate_limited"):
            reason = "因邮箱限流提前停止"
        elif value.get("fatal_error"):
            reason = "因邮件通道致命错误中止"
        else:
            reason = "达到每日上限"
        findings.append(("deferred", f"上次提醒{reason}，仍有 {int(value.get('deferred') or 0)} 封延后未发。"))
    return findings


def evaluate_verification_details(
    row: dict | None,
    now_utc: datetime,
    stale_minutes: float = DEFAULT_VERIFICATION_STALE_MINUTES,
) -> list[tuple[str, str]]:
    """检查订阅验证邮件任务的最近一次运行心跳。"""
    findings: list[tuple[str, str]] = []
    if not row:
        return [(
            "verification_heartbeat_missing",
            "尚未记录到订阅验证邮件运行心跳，请检查 verify-mailer 工作流是否已触发。",
        )]
    value = row.get("value") if isinstance(row.get("value"), dict) else {}
    finished_raw = value.get("finished_at") or row.get("updated_at")
    finished = _parse_dt(finished_raw)
    if finished is None:
        findings.append(("verification_heartbeat_time_invalid", "验证邮件运行记录缺少有效时间。"))
    else:
        age_minutes = (now_utc - finished).total_seconds() / 60
        if age_minutes > stale_minutes:
            findings.append((
                "verification_heartbeat_stale",
                f"上次验证邮件任务距今 {age_minutes:.0f} 分钟，已超过 {stale_minutes:g} 分钟。",
            ))
    if value.get("rate_limited"):
        extra = f"（{value.get('stopped_reason')}）" if value.get("stopped_reason") else ""
        findings.append(("verification_rate_limited", f"上次验证邮件因邮箱限流提前停止{extra}。"))
    if value.get("fatal_error"):
        extra = f"（{value.get('fatal_reason')}）" if value.get("fatal_reason") else ""
        findings.append(("verification_fatal_error", f"上次验证邮件因邮件通道致命错误中止{extra}。"))
    if int(value.get("failed") or 0) > 0:
        findings.append(("verification_send_failed", f"上次验证邮件有 {int(value.get('failed') or 0)} 封发送失败。"))
    if int(value.get("state_failed") or 0) > 0:
        findings.append(("verification_state_failed", f"上次验证邮件有 {int(value.get('state_failed') or 0)} 次状态更新失败。"))
    if int(value.get("invalid") or 0) > 0:
        findings.append(("verification_invalid", f"上次验证邮件有 {int(value.get('invalid') or 0)} 条订阅因省份/业务停用或数据不完整被取消验证。"))
    return findings


def evaluate_verification_backlog(
    rows: list[dict] | None,
    now_utc: datetime,
    overdue_minutes: float = DEFAULT_VERIFICATION_BACKLOG_MINUTES,
) -> list[tuple[str, str]]:
    """检查待验证订阅是否长时间未发出验证邮件（仅统计未超过重试上限的记录）。"""
    if not rows:
        return []
    times = []
    for row in rows:
        raw = row.get("last_subscribe_at") or row.get("created_at")
        parsed = _parse_dt(raw)
        if parsed is not None:
            times.append(parsed)
    if not times:
        return []
    oldest = min(times)
    age_minutes = (now_utc - oldest).total_seconds() / 60
    if age_minutes > overdue_minutes:
        return [(
            "verification_backlog",
            f"有 {len(rows)} 个待验证订阅超过 {age_minutes:.0f} 分钟仍未发出验证邮件（最早提交于 {oldest.isoformat()}）。",
        )]
    return []


def evaluate_heartbeat(row: dict | None, now_utc: datetime, stale_hours: float = DEFAULT_STALE_HOURS) -> list[str]:
    """返回异常原因文本列表；空列表表示运行正常。"""
    return [message for _, message in evaluate_heartbeat_details(row, now_utc, stale_hours)]


def reason_key_from_findings(findings: list[tuple[str, str]]) -> str:
    """按稳定的原因类别生成同日去重键，避免心跳小时数变化导致重复告警。"""
    codes = sorted({code for code, _ in findings})
    return hashlib.sha256("|".join(codes).encode("utf-8")).hexdigest()[:16]


def _alert_email(reasons: list[str], row: dict | None, now_utc: datetime, verification_row: dict | None = None) -> tuple[str, str, str]:
    base_url = (get_env("PUBLIC_SITE_URL") or "https://zyp101.github.io").rstrip("/")
    admin_url = f"{base_url}/admin.html"
    site_url = f"{base_url}/"
    when_text = now_utc.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M")
    value = (row or {}).get("value") if isinstance((row or {}).get("value"), dict) else {}
    finished_raw = value.get("finished_at") or (row or {}).get("updated_at") or "未知"
    summary = (
        f"上次运行：{finished_raw}；"
        f"发送 {value.get('sent', '—')} 封，失败 {value.get('failed', 0)} 封，"
        f"延后 {value.get('deferred', 0)} 封"
    )
    ver_value = (verification_row or {}).get("value") if isinstance((verification_row or {}).get("value"), dict) else {}
    ver_summary = (
        f"验证邮件：待验证 {ver_value.get('pending_unverified', '—')}，"
        f"发送 {ver_value.get('sent', '—')}，失败 {ver_value.get('failed', 0)}"
        if ver_value else "验证邮件：暂无运行记录"
    )
    subject = "【统计调查任务提醒】运行异常告警"
    lines = [
        f"检测时间：{when_text}（北京时间）",
        f"异常说明：{'；'.join(reasons)}",
        summary,
        ver_summary,
        "",
        f"请检查 cron-job.org 定时任务和 GitHub Actions：https://github.com/zyp101/agri-survey-reminder/actions",
        f"管理后台：{admin_url}",
        f"展示页面：{site_url}",
    ]
    text = "\n".join(lines)
    html_content = (
        "<div style='font-family:-apple-system,BlinkMacSystemFont,\"Segoe UI\",\"Microsoft YaHei\",sans-serif;"
        "font-size:14px;line-height:1.7;color:#1f2937'>"
        "<h2 style='margin:0 0 12px;font-size:18px;color:#b91c1c'>统计调查任务提醒：运行异常</h2>"
        f"<p><strong>检测时间：</strong>{html.escape(when_text)}（北京时间）</p>"
        f"<p><strong>异常说明：</strong>{html.escape('；'.join(reasons))}</p>"
        f"<p><strong>{html.escape(summary)}</strong></p>"
        f"<p>{html.escape(ver_summary)}</p>"
        "<p>请检查 cron-job.org 定时任务和 GitHub Actions 是否正常触发。</p>"
        f"<p><a href=\"{html.escape(admin_url)}\">打开管理后台</a> ｜ "
        f"<a href=\"{html.escape(site_url)}\">打开展示页面</a></p>"
        "</div>"
    )
    return subject, html_content, text


def _make_fallback_mailer():
    """创建 Brevo 备用告警通道；未配置或初始化失败时返回 None。"""
    try:
        if not (get_env("BREVO_API_KEY") or "").strip() or not (get_env("BREVO_SENDER_EMAIL") or "").strip():
            return None
        from .brevo import BrevoClient

        return BrevoClient()
    except Exception:  # noqa: BLE001
        return None


def _close_mailer(mailer) -> None:
    if mailer is not None and hasattr(mailer, "close"):
        try:
            mailer.close()
        except Exception:  # noqa: BLE001
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="监控提醒任务心跳并通知管理员")
    parser.add_argument("--dry-run", action="store_true", help="只检查并输出异常原因，不发邮件、不写去重记录")
    parser.add_argument("--stale-hours", type=float, default=None, help="超过多少小时未运行视为异常（默认 22）")
    parser.add_argument("--verification-stale-minutes", type=float, default=None, help="验证邮件任务超过多少分钟未运行视为异常（默认 30）")
    args = parser.parse_args(argv)
    load_env()

    stale_hours = args.stale_hours
    if stale_hours is None:
        try:
            stale_hours = float(get_env("MONITOR_STALE_HOURS") or DEFAULT_STALE_HOURS)
        except ValueError:
            stale_hours = DEFAULT_STALE_HOURS

    verification_stale_minutes = args.verification_stale_minutes
    if verification_stale_minutes is None:
        try:
            verification_stale_minutes = float(get_env("MONITOR_VERIFICATION_STALE_MINUTES") or DEFAULT_VERIFICATION_STALE_MINUTES)
        except ValueError:
            verification_stale_minutes = DEFAULT_VERIFICATION_STALE_MINUTES
    try:
        backlog_minutes = float(get_env("MONITOR_VERIFICATION_BACKLOG_MINUTES") or DEFAULT_VERIFICATION_BACKLOG_MINUTES)
    except ValueError:
        backlog_minutes = DEFAULT_VERIFICATION_BACKLOG_MINUTES
    try:
        verify_max_attempts = max(1, int(get_env("VERIFY_MAX_ATTEMPTS") or "5"))
    except ValueError:
        verify_max_attempts = 5

    sb = SupabaseClient(require_env("SUPABASE_URL"), require_env("SUPABASE_SERVICE_ROLE_KEY"))
    if not args.dry_run:
        try:
            mailstate.cleanup_rate_events(sb)
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️ 清理订阅频率限制事件失败：{exc}", file=sys.stderr)
    meta_rows = sb.select(
        "app_meta",
        "key,value,updated_at",
        params={"key": "in.(last_reminder_run,last_verification_run)"},
        paginate=False,
    )
    meta_by_key = {r.get("key"): r for r in meta_rows}
    row = meta_by_key.get("last_reminder_run")
    verification_row = meta_by_key.get("last_verification_run")
    now_utc = datetime.now(timezone.utc)
    findings = evaluate_heartbeat_details(row, now_utc, stale_hours)
    findings += evaluate_verification_details(verification_row, now_utc, verification_stale_minutes)
    try:
        backlog_rows = sb.select(
            "subscribers",
            "id,last_subscribe_at,created_at,confirm_send_count",
            params={
                "confirm_token": "not.is.null",
                "confirm_expires_at": f"gt.{now_utc.isoformat()}",
                "confirm_email_sent_at": "is.null",
                "confirm_send_count": f"lt.{verify_max_attempts}",
                "order": "id.asc",
            },
        )
        findings += evaluate_verification_backlog(backlog_rows, now_utc, backlog_minutes)
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ 检查待验证订阅积压失败：{exc}", file=sys.stderr)
    reasons = [message for _, message in findings]
    result = {
        "ok": not reasons,
        "checked_at": now_utc.isoformat(),
        "stale_hours": stale_hours,
        "verification_stale_minutes": verification_stale_minutes,
        "last_run": row.get("value") if row else None,
        "last_verification_run": verification_row.get("value") if verification_row else None,
        "reasons": reasons,
    }
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False))
        return 0 if not reasons else 3

    if not reasons:
        print(json.dumps({"ok": True, "checked_at": result["checked_at"]}, ensure_ascii=False))
        return 0

    date_str = now_utc.astimezone(BEIJING).strftime("%Y-%m-%d")
    try:
        stop = mailstate.get_daily_stop(sb, date_str)
    except Exception:  # noqa: BLE001
        stop = None
    provider = (get_env("EMAIL_PROVIDER") or "qq_smtp").strip().lower()
    switched_to_fallback = False
    if stop:
        fallback = _make_fallback_mailer()
        if fallback is None:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "mail_daily_stop 已触发，且未配置 Brevo 备用告警通道",
                        "reason": stop.get("reason"),
                        "provider": provider,
                        "switched_to_fallback": False,
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
        primary_mailer = None
        mailer = fallback
        provider = "brevo"
        switched_to_fallback = True
    else:
        primary_mailer = create_mailer()
        mailer = primary_mailer
    reason_key = reason_key_from_findings(findings)
    prev_rows = sb.select(
        "app_meta",
        "key,value",
        params={"key": "eq.last_monitor_alert"},
        paginate=False,
    )
    prev = prev_rows[0].get("value") if prev_rows and isinstance(prev_rows[0].get("value"), dict) else {}
    if prev.get("date") == date_str and prev.get("reason_key") == reason_key:
        print(json.dumps({"ok": True, "skipped": "already_alerted_today"}, ensure_ascii=False))
        return 0

    admins = sb.select("app_admins", "email", params={"role": "eq.admin"}, paginate=False)
    emails = sorted({(a.get("email") or "").strip().lower() for a in admins if (a.get("email") or "").strip()})
    if not emails:
        print("❌ app_admins 中没有 role=admin 的管理员邮箱，无法发送告警", file=sys.stderr)
        return 2

    subject, html_content, text = _alert_email(reasons, row, now_utc, verification_row)
    sent = 0
    failed = 0
    fallback_mailer = mailer if switched_to_fallback else None
    try:
        for email in emails:
            try:
                mailer.send(to_email=email, subject=subject, html_content=html_content, text_content=text)
                sent += 1
                continue
            except (RateLimitError, FatalMailError) as exc:
                if isinstance(exc, RateLimitError):
                    try:
                        mailstate.set_daily_stop(sb, date_str, str(exc)[:500], "monitor")
                    except Exception:  # noqa: BLE001
                        pass
                if not switched_to_fallback:
                    if fallback_mailer is None:
                        fallback_mailer = _make_fallback_mailer()
                    if fallback_mailer is not None:
                        switched_to_fallback = True
                        provider = "brevo"
                        _close_mailer(mailer)
                        mailer = fallback_mailer
                        try:
                            mailer.send(
                                to_email=email,
                                subject=subject,
                                html_content=html_content,
                                text_content=text,
                            )
                            sent += 1
                            print(
                                f"⚠️ QQ 告警通道异常，已切换 Brevo 备用通道重试成功 {email}: {exc}",
                                file=sys.stderr,
                            )
                            continue
                        except Exception as retry_exc:  # noqa: BLE001
                            failed += 1
                            print(f"❌ Brevo 备用告警发送失败 {email}: {retry_exc}", file=sys.stderr)
                            if isinstance(retry_exc, (RateLimitError, FatalMailError)):
                                break
                            continue
                failed += 1
                print(f"🛑 告警邮件触发致命错误或限流，停止继续发送 {email}: {exc}", file=sys.stderr)
                break
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"❌ 告警邮件发送失败 {email}: {exc}", file=sys.stderr)
    finally:
        _close_mailer(primary_mailer) if not switched_to_fallback else None
        _close_mailer(mailer)

    result = {
        "ok": failed == 0,
        "sent": sent,
        "failed": failed,
        "reasons": reasons,
        "provider": provider,
        "switched_to_fallback": switched_to_fallback,
    }
    if failed == 0:
        sb.upsert(
            "app_meta",
            [{
                "key": "last_monitor_alert",
                "value": {
                    "date": date_str,
                    "reason_key": reason_key,
                    "reasons": reasons,
                    "sent": sent,
                    "checked_at": now_utc.isoformat(),
                    "provider": provider,
                    "switched_to_fallback": switched_to_fallback,
                },
            }],
            "key",
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())