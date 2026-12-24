"""每日提醒任务：紧急任务每日、非紧急任务周报、每日 280 封上限。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from urllib.parse import quote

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
    schedules = sb.select(
        "province_schedules",
        "province_id,task_id,city_md,province_md,exempt_override,note",
        params={"order": "province_id.asc,task_id.asc"},
    )
    subscribers = sb.select(
        "subscribers",
        "id,email,province_id,survey_type_id,status,unsubscribe_token,digest_weekday,confirmed_at",
        params={"status": "eq.active", "confirmed_at": "not.is.null", "order": "id.asc"},
    )
    logs = sb.select(
        "send_log",
        "subscriber_id,status",
        params={"send_date": f"eq.{today.isoformat()}"},
    )
    return provinces, survey_types, tasks, inheritance, schedules, subscribers, logs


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

    provinces, survey_types, tasks, inheritance, schedules, subscribers, logs = _load_data(sb, today)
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
    schedules_by_province: dict[int, dict[int, dict]] = {}
    for row in schedules:
        pid = int(row["province_id"])
        schedules_by_province.setdefault(pid, {})[int(row["task_id"])] = row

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
                schedules_by_province.get(pid, {}),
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
            if verbose:
                print(f"✅ 已发送 {email} | {province['name']}{survey_type.get('name') or ''} | {cand['kind']} | {message_id}")
        except Exception as exc:  # noqa: BLE001 - 单封失败不能中断整批
            failed_count += 1
            log_row["status"] = "failed"
            log_row["error"] = str(exc)[:1000]
            print(f"❌ 发送失败 {email}: {exc}", file=sys.stderr)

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
    return summary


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