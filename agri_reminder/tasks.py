"""任务日期计算与提醒类型选择（纯函数，便于测试）。"""
from __future__ import annotations

from datetime import date

from .timeutil import (
    effective_dates,
    is_exempt,
    next_deadline,
)

WINDOW_DAYS = 90
URGENT_DAYS = 7


def resolve_effective_pair(
    province_id: int,
    survey_type_id: int,
    active_pairs,
    inheritance_by_pair: dict[tuple[int, int], tuple[int, int]],
    active_provinces: set[int] | None = None,
    active_types: set[int] | None = None,
) -> tuple[int, int] | None:
    """沿同业务继承链查找有效任务库来源；每一级来源省份/业务必须启用，防循环。"""
    current = (int(province_id), int(survey_type_id))
    seen: set[tuple[int, int]] = set()
    active_pair_set = set(active_pairs)
    while current not in seen:
        seen.add(current)
        pid, tid = current
        if active_provinces is not None and pid not in active_provinces:
            return None
        if active_types is not None and tid not in active_types:
            return None
        if current in active_pair_set:
            return current
        nxt = inheritance_by_pair.get(current)
        if not nxt:
            return None
        current = (int(nxt[0]), int(nxt[1]))
    return None


def build_task_views(
    tasks: list[dict],
    schedules_by_task: dict[int, dict],
    today: date,
    *,
    deadline_mode: str = "city_first",
    window_days: int = WINDOW_DAYS,
) -> list[dict]:
    """计算某省未来 90 天任务；免报任务单独保留。"""
    views: list[dict] = []
    for task in tasks:
        if not task.get("active", True):
            continue
        task_id = int(task["id"])
        schedule = schedules_by_task.get(task_id)
        city_md, province_md = effective_dates(task, schedule, deadline_mode)
        item = {
            "task": task,
            "schedule": schedule,
            "city_md": city_md,
            "province_md": province_md,
            "exempt": is_exempt(task, schedule),
            "deadline": None,
            "deadline_stage": None,
            "days_left": None,
            "urgent": False,
        }
        if item["exempt"]:
            item["kind"] = "exempt"
            views.append(item)
            continue

        deadline, deadline_stage = next_deadline(task, schedule, today, deadline_mode)
        if not deadline:
            continue
        days_left = (deadline - today).days
        if 0 <= days_left <= window_days:
            item["deadline"] = deadline
            item["deadline_stage"] = deadline_stage
            item["days_left"] = days_left
            item["urgent"] = days_left <= URGENT_DAYS
            item["kind"] = "urgent" if item["urgent"] else "upcoming"
            views.append(item)

    views.sort(
        key=lambda v: (
            v["deadline"] is None,
            v["deadline"] or date.max,
            int(v["task"].get("sort_order") or 0),
            int(v["task"]["id"]),
        )
    )
    return views


def split_views(views: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    urgent = [v for v in views if v.get("kind") == "urgent"]
    nonurgent = [v for v in views if v.get("kind") == "upcoming"]
    exempt = [v for v in views if v.get("kind") == "exempt"]
    return urgent, nonurgent, exempt


def choose_email_kind(
    urgent: list[dict],
    nonurgent: list[dict],
    today: date,
    digest_weekday: int,
) -> str | None:
    """紧急任务每日发；非紧急任务只在订阅者分配的周报日发。"""
    is_digest_day = today.isoweekday() == int(digest_weekday or 1)
    if urgent and is_digest_day and nonurgent:
        return "urgent_weekly"
    if urgent:
        return "urgent"
    if is_digest_day and nonurgent:
        return "weekly"
    return None


def sort_candidates(candidates: list[dict]) -> list[dict]:
    def key(candidate: dict):
        urgent = candidate["kind"] in ("urgent", "urgent_weekly")
        urgent_days = [
            v["days_left"]
            for v in (candidate["urgent"] + candidate["nonurgent"])
            if v.get("days_left") is not None
        ]
        min_days = min(urgent_days) if urgent_days else 9999
        last_sent = candidate["subscriber"].get("last_sent_at") or ""
        # 同一紧急程度/截止天数下，优先发给最久没有成功收到邮件的人（从未发送者最优先），
        # 避免每日 280 封上限时固定偏向低 ID 订阅者、导致高 ID 长期饥饿。
        return (
            0 if urgent else 1,
            min_days,
            0 if not last_sent else 1,
            last_sent,
            int(candidate["subscriber"].get("id") or 0),
        )

    return sorted(candidates, key=key)