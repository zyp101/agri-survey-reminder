"""监控提醒任务心跳；发现异常时通过 QQ 邮箱 SMTP 通知管理员。

设计目的：
- 不依赖外部 Healthchecks.io 账号，也不额外占用订阅者额度；
- 由 GitHub Actions 定时运行（默认北京时间 09:35、12:35，cron-job.org 09:30、12:30 外部触发）；
- 读取 app_meta.last_reminder_run，判断是否超过 22 小时未运行、是否有发送失败、限流中止或达到每日上限产生延后；
- 异常时只给 app_admins 中 role=admin 的账号发送邮件，并按“日期 + 异常原因”去重，避免重复轰炸。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import sys
from datetime import datetime, timezone

from .config import SHANGHAI_TZ, get_env, load_env, require_env
from .mailer import RateLimitError, create_mailer
from .supabase_client import SupabaseClient

BEIJING = SHANGHAI_TZ
DEFAULT_STALE_HOURS = 22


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
    if int(value.get("failed") or 0) > 0:
        findings.append(("send_failed", f"上次提醒有 {int(value.get('failed') or 0)} 封邮件发送失败。"))
    if int(value.get("log_failed") or 0) > 0:
        findings.append(("log_failed", f"上次提醒有 {int(value.get('log_failed') or 0)} 条发送日志写入失败。"))
    if int(value.get("state_failed") or 0) > 0:
        findings.append(("state_failed", f"上次提醒有 {int(value.get('state_failed') or 0)} 次订阅状态更新失败。"))
    if int(value.get("deferred") or 0) > 0:
        reason = "因邮箱限流提前停止" if value.get("rate_limited") else "达到每日上限"
        findings.append(("deferred", f"上次提醒{reason}，仍有 {int(value.get('deferred') or 0)} 封延后未发。"))
    return findings


def evaluate_heartbeat(row: dict | None, now_utc: datetime, stale_hours: float = DEFAULT_STALE_HOURS) -> list[str]:
    """返回异常原因文本列表；空列表表示运行正常。"""
    return [message for _, message in evaluate_heartbeat_details(row, now_utc, stale_hours)]


def reason_key_from_findings(findings: list[tuple[str, str]]) -> str:
    """按稳定的原因类别生成同日去重键，避免心跳小时数变化导致重复告警。"""
    codes = sorted({code for code, _ in findings})
    return hashlib.sha256("|".join(codes).encode("utf-8")).hexdigest()[:16]


def _alert_email(reasons: list[str], row: dict | None, now_utc: datetime) -> tuple[str, str, str]:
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
    subject = "【统计调查任务提醒】运行异常告警"
    lines = [
        f"检测时间：{when_text}（北京时间）",
        f"异常说明：{'；'.join(reasons)}",
        summary,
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
        "<p>请检查 cron-job.org 定时任务和 GitHub Actions 是否正常触发。</p>"
        f"<p><a href=\"{html.escape(admin_url)}\">打开管理后台</a> ｜ "
        f"<a href=\"{html.escape(site_url)}\">打开展示页面</a></p>"
        "</div>"
    )
    return subject, html_content, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="监控提醒任务心跳并通知管理员")
    parser.add_argument("--dry-run", action="store_true", help="只检查并输出异常原因，不发邮件、不写去重记录")
    parser.add_argument("--stale-hours", type=float, default=None, help="超过多少小时未运行视为异常（默认 22）")
    args = parser.parse_args(argv)
    load_env()

    stale_hours = args.stale_hours
    if stale_hours is None:
        try:
            stale_hours = float(get_env("MONITOR_STALE_HOURS") or DEFAULT_STALE_HOURS)
        except ValueError:
            stale_hours = DEFAULT_STALE_HOURS

    sb = SupabaseClient(require_env("SUPABASE_URL"), require_env("SUPABASE_SERVICE_ROLE_KEY"))
    rows = sb.select(
        "app_meta",
        "key,value,updated_at",
        params={"key": "eq.last_reminder_run"},
        paginate=False,
    )
    row = rows[0] if rows else None
    now_utc = datetime.now(timezone.utc)
    findings = evaluate_heartbeat_details(row, now_utc, stale_hours)
    reasons = [message for _, message in findings]
    result = {
        "ok": not reasons,
        "checked_at": now_utc.isoformat(),
        "stale_hours": stale_hours,
        "last_run": row.get("value") if row else None,
        "reasons": reasons,
    }
    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False))
        return 0 if not reasons else 3

    if not reasons:
        print(json.dumps({"ok": True, "checked_at": result["checked_at"]}, ensure_ascii=False))
        return 0

    date_str = now_utc.astimezone(BEIJING).strftime("%Y-%m-%d")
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

    subject, html_content, text = _alert_email(reasons, row, now_utc)
    mailer = create_mailer()
    sent = 0
    failed = 0
    try:
        for email in emails:
            try:
                mailer.send(to_email=email, subject=subject, html_content=html_content, text_content=text)
                sent += 1
            except RateLimitError as exc:
                failed += 1
                print(f"🛑 告警邮件触发限流，停止继续发送 {email}: {exc}", file=sys.stderr)
                break
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"❌ 告警邮件发送失败 {email}: {exc}", file=sys.stderr)
    finally:
        if hasattr(mailer, "close"):
            try:
                mailer.close()
            except Exception:  # noqa: BLE001
                pass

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
                },
            }],
            "key",
        )
    print(json.dumps({"ok": failed == 0, "sent": sent, "failed": failed, "reasons": reasons}, ensure_ascii=False))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())