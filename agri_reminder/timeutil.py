"""只存 MM-DD 的年度任务日期计算。"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime

from .config import SHANGHAI_TZ

MD_RE = re.compile(r"^\s*(\d{1,2})-(\d{1,2})\s*$")
CN_DATE_RE = re.compile(r"(?:(\d{4})年)?\s*(\d{1,2})月\s*(\d{1,2})日")


def parse_md(value: str | None) -> tuple[int, int] | None:
    """解析 MM-DD，或兼容旧文本中的 M月D日。"""
    if not value:
        return None
    text = str(value).strip()
    m = MD_RE.match(text)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
    else:
        m = CN_DATE_RE.search(text)
        if not m:
            return None
        month, day = int(m.group(2)), int(m.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    # 用闰年校验月日是否真实存在（允许 02-29，拒绝 02-30、04-31 等）。
    if _safe_date(2024, month, day) is None:
        return None
    return month, day


def _safe_date(year: int, month: int, day: int) -> date | None:
    last_day = calendar.monthrange(year, month)[1]
    if day > last_day:
        # 2 月 29 日在平年按 2 月 28 日提醒；其它非法日期忽略。
        if month == 2 and day == 29:
            day = last_day
        else:
            return None
    return date(year, month, day)


def next_occurrence(md: str | None, today: date) -> date | None:
    """返回今天或未来的最近一次 MM-DD；跨年自动滚到次年。"""
    parsed = parse_md(md)
    if not parsed:
        return None
    month, day = parsed
    for year in (today.year, today.year + 1):
        candidate = _safe_date(year, month, day)
        if candidate and candidate >= today:
            return candidate
    return None


def today_shanghai(now: datetime | None = None) -> date:
    if now is None:
        now = datetime.now(SHANGHAI_TZ)
    elif now.tzinfo is not None:
        now = now.astimezone(SHANGHAI_TZ)
    return now.date()


def format_date_cn(value: date | None) -> str:
    if not value:
        return "——"
    return f"{value.year}年{value.month:02d}月{value.day:02d}日"


def format_md_cn(value: str | None) -> str:
    parsed = parse_md(value)
    if not parsed:
        return "——"
    return f"{parsed[0]}月{parsed[1]}日"


def effective_dates(
    task: dict, schedule: dict | None, mode: str = "city_first"
) -> tuple[str | None, str | None]:
    """返回该省/任务实际使用的 (市县月日, 省级月日)。"""
    schedule = schedule or {}
    city_md = schedule.get("city_md") or task.get("default_city_md")
    province_md = schedule.get("province_md") or task.get("default_province_md")
    return city_md, province_md


def effective_deadline_md(
    task: dict, schedule: dict | None, mode: str = "city_first"
) -> str | None:
    city_md, province_md = effective_dates(task, schedule, mode)
    if mode == "province_first":
        return province_md or city_md
    return city_md or province_md


def is_exempt(task: dict, schedule: dict | None) -> bool:
    schedule = schedule or {}
    override = schedule.get("exempt_override")
    if override is not None:
        return bool(override)
    return bool(task.get("exempt"))