"""处理待验证的新订阅：向刚提交订阅的邮箱发送验证邮件。"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from urllib.parse import quote

from .config import get_env, load_env, require_env
from .mailer import RateLimitError, RecipientError, create_mailer
from .render import render_verification_email
from .supabase_client import SupabaseClient


def _env_int(name: str, default: int, min_value: int, max_value: int) -> int:
    try:
        value = int(get_env(name, str(default)) or str(default))
    except ValueError:
        value = default
    return max(min_value, min(max_value, value))


def run(*, dry_run: bool = False, limit: int | None = None, verbose: bool = True) -> dict:
    load_env()
    supabase_url = require_env("SUPABASE_URL")
    service_key = require_env("SUPABASE_SERVICE_ROLE_KEY")
    sb = SupabaseClient(supabase_url, service_key)
    public_site = (
        get_env("PUBLIC_SITE_URL", "https://zyp101.github.io") or "https://zyp101.github.io"
    ).rstrip("/")

    provinces = sb.select(
        "provinces",
        "id,name,active",
        params={"order": "id.asc"},
    )
    survey_types = sb.select(
        "survey_types",
        "id,name,active",
        params={"order": "id.asc"},
    )
    province_by_id = {int(p["id"]): p for p in provinces}
    survey_by_id = {int(t["id"]): t for t in survey_types}

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    rows = sb.select(
        "subscribers",
        "id,email,province_id,pending_province_id,survey_type_id,status,confirm_token,confirm_expires_at,confirm_email_sent_at",
        params={
            "confirm_token": "not.is.null",
            "confirm_expires_at": f"gt.{now_iso}",
            "confirm_email_sent_at": "is.null",
            "order": "id.asc",
        },
    )
    if limit is not None:
        rows = rows[: max(0, int(limit))]

    batch_size = _env_int("SMTP_BATCH_SIZE", 15, 1, 100)
    batch_interval = _env_int("SMTP_BATCH_INTERVAL_SECONDS", 180, 0, 3600)
    mailer = None if dry_run or not rows else create_mailer()

    sent = 0
    failed = 0
    state_failed = 0
    rate_limited = False
    rate_limit_reason = ""
    stopped_at = len(rows)

    for idx, row in enumerate(rows):
        email = str(row.get("email") or "")
        token = row.get("confirm_token")
        pid = int(row.get("pending_province_id") or row.get("province_id") or 0)
        tid = int(row.get("survey_type_id") or 0)
        province = province_by_id.get(pid)
        survey_type = survey_by_id.get(tid)
        if not email or not token or not province or not survey_type:
            failed += 1
            print(f"❌ 验证邮件数据不完整，已跳过订阅记录 {row.get('id')}", file=sys.stderr)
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

        current_rate_limited = False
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
                    {"id": f"eq.{int(row['id'])}"},
                    {"confirm_email_sent_at": sent_at},
                )
            except Exception as exc:  # noqa: BLE001
                state_failed += 1
                print(f"⚠️ 更新验证邮件发送时间失败 {email}: {exc}", file=sys.stderr)
            if verbose:
                print(
                    f"✅ 验证邮件已发送 {email} | {province['name']}{survey_type['name']} | {message_id}"
                )
        except RateLimitError as exc:
            failed += 1
            rate_limited = True
            rate_limit_reason = str(exc)[:500]
            stopped_at = idx + 1
            current_rate_limited = True
            print(f"🛑 验证邮件触发限流，立即停止本次剩余发送：{exc}", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - 单封失败不中断整批
            failed += 1
            print(f"❌ 验证邮件发送失败 {email}: {exc}", file=sys.stderr)
            if isinstance(exc, RecipientError) and exc.permanent:
                try:
                    sb.patch(
                        "subscribers",
                        {"id": f"eq.{int(row['id'])}"},
                        {"confirm_token": None, "confirm_expires_at": None, "confirm_email_sent_at": None},
                    )
                except Exception as patch_exc:  # noqa: BLE001
                    print(f"⚠️ 清理无效邮箱验证令牌失败 {email}: {patch_exc}", file=sys.stderr)

        if current_rate_limited:
            break
        if (
            batch_interval > 0
            and batch_size > 0
            and (idx + 1) % batch_size == 0
            and (idx + 1) < len(rows)
        ):
            if mailer is not None and hasattr(mailer, "close"):
                try:
                    mailer.close()
                except Exception:  # noqa: BLE001
                    pass
            if verbose:
                print(f"⏳ 已处理 {idx + 1}/{len(rows)} 封验证邮件，休息 {batch_interval} 秒后继续")
            time.sleep(batch_interval)

    if mailer is not None and hasattr(mailer, "close"):
        try:
            mailer.close()
        except Exception:  # noqa: BLE001
            pass

    summary = {
        "due": len(rows),
        "sent": sent,
        "failed": failed,
        "state_failed": state_failed,
        "rate_limited": rate_limited,
        "due_after_run": max(0, len(rows) - sent),
        "dry_run": dry_run,
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
    if rate_limit_reason:
        summary["stopped_reason"] = rate_limit_reason
    if not dry_run:
        try:
            sb.upsert(
                "app_meta",
                [{"key": "last_verification_run", "value": summary}],
                "key",
            )
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️ 写入验证邮件心跳失败：{exc}", file=sys.stderr)
    if verbose:
        print(json.dumps(summary, ensure_ascii=False))
    if rate_limited:
        print("⚠️ 验证邮件触发限流，已停止本次发送，下次定时任务会继续。", file=sys.stderr)
    return summary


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
