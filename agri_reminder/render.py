"""邮件内容渲染。"""
from __future__ import annotations

from html import escape
from datetime import date

from .timeutil import format_date_cn, format_md_cn


def _badge_class(days_left: int) -> str:
    if days_left == 0:
        return "urgent"
    if days_left <= 7:
        return "urgent"
    if days_left <= 30:
        return "warning"
    return "normal"


def _days_label(days_left: int) -> str:
    if days_left == 0:
        return "今天截止"
    if days_left <= 7:
        return f"{days_left} 天后截止（紧急）"
    if days_left <= 30:
        return f"{days_left} 天后截止"
    return f"{days_left} 天后截止"


def _view_html(view: dict) -> str:
    task = view["task"]
    days_left = view["days_left"]
    table_no_raw = str(task.get("table_no") or "")
    name = escape(str(task.get("name") or ""))
    content = escape(str(task.get("content") or ""))
    period = escape(str(task.get("period") or ""))
    unit = escape(str(task.get("unit") or ""))
    note = escape(str((view.get("schedule") or {}).get("note") or ""))
    date_text = format_date_cn(view.get("deadline"))
    city_text = format_md_cn(view.get("city_md"))
    province_text = format_md_cn(view.get("province_md"))
    stage_label = "省级" if view.get("deadline_stage") == "province" else "市县"
    badge = _badge_class(days_left)
    color = "#d93025" if badge == "urgent" else ("#e37400" if badge == "warning" else "#1a73e8")
    meta = " · ".join(x for x in [period, unit] if x)
    return f"""
    <div style="border:1px solid #e5e7eb;border-left:4px solid {color};border-radius:8px;padding:14px 16px;margin:0 0 12px;background:#ffffff">
      <div style="font-size:13px;color:{color};font-weight:700;margin-bottom:4px">{escape(table_no_raw)} · {_days_label(days_left)}</div>
      <div style="font-size:16px;font-weight:700;color:#111827;margin-bottom:4px">{name}</div>
      {f'<div style="font-size:14px;color:#374151;margin-bottom:6px">{content}</div>' if content else ''}
      <div style="font-size:13px;color:#4b5563;line-height:1.7">
        截止日期：{escape(date_text)}（最近节点：{stage_label}）<br>
        市县上报：{escape(city_text)}　省级上报：{escape(province_text)}
        {f'<br>{escape(meta)}' if meta else ''}
        {f'<br>备注：{note}' if note else ''}
      </div>
    </div>"""


def _exempt_html(exempt: list[dict]) -> str:
    if not exempt:
        return ""
    items = []
    for view in exempt:
        task = view["task"]
        label = f"{task.get('table_no') or ''} {task.get('name') or ''}".strip()
        items.append(f"<li>{escape(label)}</li>")
    return (
        '<div style="margin-top:18px;padding-top:12px;border-top:1px dashed #d1d5db">'
        '<div style="font-size:13px;color:#6b7280;font-weight:700;margin-bottom:6px">免报任务</div>'
        f'<ul style="margin:0;padding-left:18px;color:#6b7280;font-size:13px;line-height:1.8">{"".join(items)}</ul>'
        "</div>"
    )


def render_email(
    *,
    province_name: str,
    today: date,
    kind: str,
    urgent: list[dict],
    nonurgent: list[dict],
    exempt: list[dict],
    unsubscribe_url: str | None = None,
    survey_type_name: str = "农业调查",
) -> tuple[str, str, str]:
    label = f"{province_name}{survey_type_name}任务提醒"
    if kind == "urgent":
        subject = f"【紧急】{label}（{format_date_cn(today)}）"
        intro = "以下是有 7 天内到期的调查任务，请优先处理。"
    elif kind == "weekly":
        subject = f"{province_name}{survey_type_name}任务周报（{format_date_cn(today)}）"
        intro = "以下是未来 8 至 90 天内到期的调查任务周报。"
    else:
        subject = f"【紧急】{label} + 周报（{format_date_cn(today)}）"
        intro = "以下包含 7 天内紧急任务，以及未来 8 至 90 天任务周报。"

    parts = [
        '<div style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'Microsoft YaHei\',sans-serif;'
        'line-height:1.6;color:#111827;max-width:720px;margin:0 auto;background:#f3f4f6;padding:20px">',
        '<div style="background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;border-radius:10px;padding:18px 20px;margin-bottom:18px">',
        f'<div style="font-size:20px;font-weight:700;margin-bottom:4px">{escape(province_name)}{escape(survey_type_name)}任务提醒</div>',
        f'<div style="font-size:13px;opacity:.92">{escape(format_date_cn(today))}</div>',
        "</div>",
        '<div style="background:#ffffff;border-radius:10px;padding:18px 20px">',
        f'<p style="margin:0 0 14px;color:#374151;font-size:14px">{intro}</p>',
    ]
    if urgent:
        parts.append(
            '<h3 style="font-size:16px;color:#b91c1c;margin:10px 0 10px">'
            f"7 天内紧急任务（{len(urgent)} 项）</h3>"
        )
        parts.extend(_view_html(v) for v in urgent)
    if nonurgent:
        heading = "非紧急任务周报（未来 8–90 天）" if kind != "weekly" else "未来 8–90 天任务"
        parts.append(
            f'<h3 style="font-size:16px;color:#1d4ed8;margin:18px 0 10px">{heading}（{len(nonurgent)} 项）</h3>'
        )
        parts.extend(_view_html(v) for v in nonurgent)
    if kind in ("weekly", "urgent_weekly"):
        parts.append(_exempt_html(exempt))
    parts.append("</div>")
    if unsubscribe_url:
        parts.append(
            '<p style="font-size:12px;color:#6b7280;text-align:center;margin:18px 0 0;line-height:1.9">'
            "此邮件由统计调查任务提醒系统自动发送。<br>"
            f'<a href="{escape(unsubscribe_url)}" style="color:#4f46e5;text-decoration:underline;font-weight:600">取消订阅</a>'
            "　·　点击即可随时取消，无需登录"
            "</p>"
        )
    else:
        parts.append(
            '<p style="font-size:12px;color:#6b7280;text-align:center;margin:18px 0 0">'
            "此邮件由统计调查任务提醒系统自动发送</p>"
        )
    parts.append("</div>")
    html = "\n".join(parts)

    text_lines = [
        f"{province_name}{survey_type_name}任务提醒",
        format_date_cn(today),
        intro,
        "",
    ]
    for title, items in [
        ("7 天内紧急任务", urgent),
        ("非紧急任务", nonurgent),
    ]:
        if not items:
            continue
        text_lines.append(f"【{title}】")
        for view in items:
            task = view["task"]
            text_lines.append(
                f"- {task.get('table_no') or ''} {task.get('name') or ''}："
                f"{format_date_cn(view.get('deadline'))}"
                f"（{('省级' if view.get('deadline_stage') == 'province' else '市县')}节点，{_days_label(view['days_left'])}）"
            )
        text_lines.append("")
    if kind in ("weekly", "urgent_weekly") and exempt:
        text_lines.append("【免报任务】")
        for view in exempt:
            task = view["task"]
            text_lines.append(f"- {task.get('table_no') or ''} {task.get('name') or ''}")
    if unsubscribe_url:
        text_lines.extend(["", f"取消订阅：{unsubscribe_url}"])
    return subject, html, "\n".join(text_lines)