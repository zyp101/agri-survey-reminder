#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性导出旧版 Excel 的安徽任务到 Supabase 种子文件和页面兜底 JSON。

以后运行不再依赖 Excel；本脚本只用于历史数据迁移。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
EXCEL = ROOT / "2026年农业调查任务标准时间表.xlsx"
SQL_OUT = ROOT / "supabase" / "seed_anhui.sql"
JSON_OUT = ROOT / "data" / "seed_anhui.json"


def parse_md(value) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.search(r"(?:(\d{4})年)?\s*(\d{1,2})月\s*(\d{1,2})日", value)
    if not m:
        return None
    month, day = int(m.group(2)), int(m.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return f"{month:02d}-{day:02d}"


def sql_str(value) -> str:
    if value is None:
        return "null"
    return "'" + str(value).replace("'", "''") + "'"


def main() -> None:
    wb = openpyxl.load_workbook(EXCEL, data_only=True)
    ws = wb["农业2"]

    tasks = []
    for idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=1):
        if not row or not row[0]:
            continue
        city_raw = row[1]
        province_raw = row[2]
        city_md = parse_md(city_raw)
        province_md = parse_md(province_raw)
        exempt = "免报" in str(province_raw or "")
        tasks.append(
            {
                "id": idx,
                "table_no": str(row[4] or "").strip(),
                "name": str(row[5] or "").strip(),
                "content": str(row[7] or "").strip(),
                "period": str(row[6] or "").strip(),
                "table_type": str(row[3] or "").strip(),
                "unit": str(row[8] or "").strip(),
                "exempt": bool(exempt),
                "default_city_md": city_md,
                "default_province_md": province_md,
                "sort_order": int(row[0]),
                "active": True,
            }
        )

    provinces = [
        {"id": 1, "name": "安徽省", "code": "AH", "active": True, "sort_order": 1}
    ]
    seed_json = {
        "provinces": provinces,
        "tasks": tasks,
        "province_schedules": [],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
    JSON_OUT.write_text(
        json.dumps(seed_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "-- 由 tools/export_legacy_excel.py 从 2026年农业调查任务标准时间表.xlsx 的「农业2」导出",
        "-- 安徽 2026 年度任务，日期转为 MM-DD；只用于初始化 Supabase。",
        "",
        "insert into public.provinces (id, name, code, active, sort_order) values",
        "  (1, '安徽省', 'AH', true, 1)",
        "on conflict (id) do nothing;",
        "select setval(pg_get_serial_sequence('public.provinces', 'id'), greatest((select max(id) from public.provinces), 1), true);",
        "",
        "insert into public.tasks (id, table_no, name, content, period, table_type, unit, exempt, default_city_md, default_province_md, sort_order, active) values",
    ]
    values = []
    for t in tasks:
        values.append(
            "  ("
            + ", ".join(
                [
                    str(t["id"]),
                    sql_str(t["table_no"]),
                    sql_str(t["name"]),
                    sql_str(t["content"]),
                    sql_str(t["period"]),
                    sql_str(t["table_type"]),
                    sql_str(t["unit"]),
                    "true" if t["exempt"] else "false",
                    sql_str(t["default_city_md"]),
                    sql_str(t["default_province_md"]),
                    str(t["sort_order"]),
                    "true",
                ]
            )
            + ")"
        )
    lines.append(",\n".join(values))
    lines.append("on conflict (id) do nothing;")
    lines.append(
        "select setval(pg_get_serial_sequence('public.tasks', 'id'), greatest((select max(id) from public.tasks), 1), true);"
    )
    lines.append("")
    lines.append("-- 安徽暂不写覆盖记录，默认继承 tasks 的默认时间；管理员可在管理页为任意省份新增覆盖。")
    lines.append("")
    SQL_OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"tasks={len(tasks)} -> {JSON_OUT}")
    print(f"seed sql -> {SQL_OUT}")


if __name__ == "__main__":
    main()