"""每日提醒任务：紧急任务每日、非紧急任务周报、每日 280 封上限。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from urllib.parse import quote

import requests

from .brevo import BrevoClient
from .config import get_env, load_env, require_env
from .render import render_email
from .supabase_client import SupabaseClient
from .tasks import build_task_views, choose_email_kind, sort_candidates, split_views
from .timeutil import today_shanghai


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
) -> list[dict]:
    """解析某省某业务的任务库：优先自有任务，否则沿继承链查找任务库。"""
    current = (province_id, survey_type_id)
    seen: set[tuple[int, int]] = set()
    while current not in seen:
        seen.add(current)
        own = tasks_by_pair.get(current)
        if own:
            return own
        nxt = inheritance_by_pair.get(current)
        if not nxt:
            return []
        current = nxt
    return []


def run(
    *,
    dry_run: bool = False,
    limit: int | None = None,
    today: date | None = None,
    verbose: bool = True,
) -> dict:
    load_env()
    supabase_url = require_env("SUPABASE_URL")
    service_key = require_env("SUPABASE_SERVICE_ROLE_KEY")
    sb = SupabaseClient(supabase_url, service_key)

    today = today or today_shanghai()
    deadline_mode = get_env("REMINDER_DEADLINE_MODE", "city_first") or "city_first"
    public_site = (get_env("PUBLIC_SITE_URL", "https://zyp101.github.io") or "https://zyp101.github.io").rstrip("/")
    try:
        max_daily = int(get_env("MAX_DAILY_EMAILS", "280") or "280")
    except ValueError:
        max_daily = 280
    max_daily = max(1, min(max_daily, 300))

    provinces, survey_types, tasks, inheritance, subscribers, logs = _load_data(sb, today)
    province_by_id = {int(p["id"]): p for p in provinces}
    survey_by_id = {int(t["id"]): t for t in survey_types}
    tasks_by_pair: dict[tuple[int, int], list[dict]] = {}
    for task in tasks:
        pid = int(task.get("province_id") or 0)
        tid = int(task.get("survey_type_id") or 0)
        if pid and tid:
            tasks_by_pair.setdefault((pid, tid), []).append(task)
    inheritance_by_pair = {
        (int(row["province_id"]), int(row["survey_type_id"])): (
            int(row["source_province_id"]),
            int(row["source_survey_type_id"]),
        )
        for row in inheritance
    }
    sent_today = {
        int(log["subscriber_id"])
        for log in logs
        if log.get("status") == "sent"
    }
    views_cache: dict[tuple[int, int], list[dict]] = {}
    candidates: list[dict] = []

    for subscriber in subscribers:
        sid = int(subscriber["id"])
        if sid in sent_today:
            continue
        pid = int(subscriber["province_id"])
        type_id = int(subscriber.get("survey_type_id") or 0)
        province = province_by_id.get(pid)
        survey_type = survey_by_id.get(type_id)
        if not province or not survey_type:
            continue
        cache_key = (pid, type_id)
        if cache_key not in views_cache:
            resolved_tasks = _resolve_tasks(pid, type_id, tasks_by_pair, inheritance_by_pair)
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
    available = max(0, max_daily - len(sent_today))
    if limit is not None:
        available = min(available, max(0, int(limit)))
    selected = candidates[:available]
    deferred = candidates[len(selected):]

    brevo: BrevoClient | None = None
    if not dry_run and selected:
        brevo = BrevoClient()

    sent_count = 0
    failed_count = 0
    log_failed_count = 0
    state_failed_count = 0

    for cand in selected:
        subscriber = cand["subscriber"]
        province = cand["province"]
        survey_type = cand["survey_type"]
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
            "send_date": today.isoformat(),
            "subscriber_id": int(subscriber["id"]),
            "email": email,
            "province_id": int(province["id"]),
            "survey_type_id": int(survey_type["id"]),
            "kind": cand["kind"],
            "status": "failed",
            "message_id": None,
            "error": None,
        }
        try:
            assert brevo is not None
            message_id = brevo.send(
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
                    {"id": f"eq.{int(subscriber['id'])}"},
                    {"last_sent_at": datetime.now(timezone.utc).isoformat()},
                )
            except Exception as exc:  # noqa: BLE001
                state_failed_count += 1
                print(f"⚠️ 更新最近发送时间失败 {email}: {exc}", file=sys.stderr)
            if verbose:
                print(f"✅ 已发送 {email} | {province['name']}{survey_type.get('name') or ''} | {cand['kind']} | {message_id}")
        except Exception as exc:  # noqa: BLE001 - 单封失败不能中断整批
            failed_count += 1
            log_row["status"] = "failed"
            log_row["error"] = str(exc)[:1000]
            print(f"❌ 发送失败 {email}: {exc}", file=sys.stderr)
            if _is_recipient_failure(exc):
                fail_count = int(subscriber.get("failure_count") or 0) + 1
                patch = {"failure_count": fail_count, "last_error": str(exc)[:500]}
                if fail_count >= 5:
                    patch["status"] = "bounced"
                try:
                    sb.patch("subscribers", {"id": f"eq.{int(subscriber['id'])}"}, patch)
                    if patch.get("status") == "bounced":
                        print(f"⚠️ 邮箱连续失败 {fail_count} 次，已暂停订阅：{email}", file=sys.stderr)
                except Exception as patch_exc:  # noqa: BLE001
                    state_failed_count += 1
                    print(f"⚠️ 更新订阅失败次数失败 {email}: {patch_exc}", file=sys.stderr)

        try:
            sb.upsert("send_log", [log_row], "send_date,subscriber_id")
        except Exception as exc:  # noqa: BLE001
            log_failed_count += 1
            print(f"❌ 写入发送日志失败 {email}: {exc}", file=sys.stderr)

    summary = {
        "date": today.isoformat(),
        "dry_run": dry_run,
        "active_subscribers": len(subscribers),
        "already_sent_today": len(sent_today),
        "candidates": len(candidates),
        "sent": sent_count,
        "failed": failed_count,
        "log_failed": log_failed_count,
        "state_failed": state_failed_count,
        "deferred": len(deferred),
        "daily_cap": max_daily,
    }
    if verbose:
        print(json.dumps(summary, ensure_ascii=False))
    if deferred:
        print(
            f"⚠️ 今日达到 {max_daily} 封上限，已延后 {len(deferred)} 封；"
            "如需完全免费，请保持每日实际发送量在 280 封以内。",
            file=sys.stderr,
        )
    if not dry_run:
        _write_heartbeat(sb, summary, verbose=verbose)
        _ping_healthcheck(summary, verbose=verbose)
    return summary


def _is_recipient_failure(exc: Exception) -> bool:
    """仅对明确的收件邮箱问题累计失败次数，避免把发件人或系统故障误判为所有邮箱异常。"""
    text = str(exc).lower()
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
    args = parser.parse_args(argv)

    today_arg = date.fromisoformat(args.today) if args.today else None
    try:
        summary = run(dry_run=args.dry_run, limit=args.limit, today=today_arg)
    except Exception as exc:
        print(f"❌ 任务失败：{exc}", file=sys.stderr)
        return 2
    if summary.get("failed") or summary.get("log_failed"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())