#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
农业调查任务提醒 - 腾讯云 SCF 部署版（全部任务）
硬编码66项任务（含5项免报），年份无关设计，无需Excel文件
"""

from datetime import date
import smtplib
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr, formatdate
import os

# 全部任务数据（与 daily_reminder_all.py 一致）
TASKS_ALL = [
    # ── A系列表(农业调查) ──
    (1, 10, "A202、A402表", "秋冬播面积调查（遥感测量和对地调查）", "总队上报", False, ""),
    (1, 10, "A204表",        "夏收粮食作物秋冬播面积预计",              "总队上报", False, ""),
    (1, 25, "A202表",        "秋冬播面积（县队上报）",                   "县队上报", False, ""),
    (1, 25, "A204表",        "秋冬播面积预计（县队上报）",               "县队上报", False, ""),
    (2, 28, "A203表",        "样本点所在村基本情况表（年报）",           "县队上报", False, ""),
    (2, 28, "A401表",        "全年种植意向调查",                         "县队上报", False, ""),
    (3, 10, "A203表",        "样本点所在村基本情况表（总队汇总）",     "总队上报", False, ""),
    (3, 10, "A401表",        "全年种植意向调查（总队汇总）",             "总队上报", False, ""),
    (3, 25, "A413表",        "夏粮长势测量（3月中旬冬小麦长势+空间分布测量结果）", "总队上报", False, ""),
    (4, 25, "A413表",        "夏粮长势测量（4月中旬冬小麦长势测量结果）", "总队上报", False, ""),
    (4, 30, "A202表",        "春播面积（县队上报）",                     "县队上报", False, ""),
    (4, 30, "A204表",        "春播面积预计（县队上报）",                 "县队上报", False, ""),
    (5, 15, "A202、A402表",  "早稻播种面积调查（总队）",                 "总队上报", False, ""),
    (5, 15, "A204表",        "夏收粮食预计+早稻面积预计（县队→总队汇总）", "总队上报", False, ""),
    (5, 15, "A205表",        "夏收粮食产量预计（县队上报）",               "县队上报", False, ""),
    (5, 25, "A204、A402表",  "夏收粮食产量预计（总队）",                 "总队上报", False, ""),
    (5, 30, "A413表",        "冬小麦空间分布测量结果",                     "总队上报", False, ""),
    (6, 10, "A205、A207、A402表", "夏收粮食产量实产（县队上报）",       "县队上报", False, ""),
    (6, 20, "A205、A207、A402表", "夏收粮食产量实产（总队汇总）",       "总队上报", False, ""),
    (7, 10, "A204、A402表",  "早稻产量预计（县队上报）",                   "县队上报", False, ""),
    (7, 20, "A204表",        "早稻产量预计（总队汇总）",                   "总队上报", False, ""),
    (7, 25, "A413表",        "秋粮长势测量（7月中旬中稻/一季晚稻/玉米长势）", "总队上报", False, ""),
    (8, 10, "A205、A207、A402表", "早稻产量实产（县队上报→总队汇总）", "总队上报", False, ""),
    (8, 10, "A202、A402表",      "全部秋收粮食作物面积（县队上报）",       "县队上报", False, ""),
    (8, 25, "A202、A402表",      "春播、夏播面积调查+秋收作物面积（总队）", "总队上报", False, ""),
    (8, 25, "A413表",            "秋粮长势测量（8月中旬中稻/一季晚稻/玉米长势）", "总队上报", False, ""),
    (9, 10, "A204、A402表",  "秋收粮食产量预计（县队上报）",               "县队上报", False, ""),
    (9, 20, "A204、A402表",  "秋收粮食产量预计（总队汇总）",               "总队上报", False, ""),
    (9, 20, "A401表",        "秋冬播种植意向（县队上报）",                 "县队上报", False, ""),
    (9, 25, "A413表",        "中稻/一季晚稻/玉米空间分布测量结果",         "总队上报", False, ""),
    (9, 30, "A401表",        "秋冬播种植意向（总队汇总）",                 "总队上报", False, ""),
    (10, 20, "A201表",        "农作物遥感测量样方自然地块登记表",           "总队上报", False, ""),
    (10, 20, "A413表",        "全年测量用栅格数据（专人送达）",             "总队上报", False, ""),
    (11, 5,  "A205、A207、A402表", "秋收粮食产量实产（县队上报→总队汇总）", "总队上报", False, ""),
    (12, 31, "A405表",        "产粮大县粮食作物生产情况（全年数据）",       "总队上报", False, ""),
    # ── M系列表(畜牧、价格调查) ──
    (1, 20,  "M202表", "主要农产品中间消耗基层表（年报·畜牧业、茶叶）",   "总队上报", False, ""),
    (1, 25,  "M403表", "主要农产品中间消耗（年报·畜牧业、茶叶）",       "总队上报", False, ""),
    (1, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (2, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (3, 10,  "A401表", "农户种植意向调查表",                               "县队上报", False, ""),
    (3, 25,  "M201表", "农产品生产者价格基层表（一季度）",               "有关市县队", False, ""),
    (3, 25,  "M402表", "农产品生产者价格指数（一季度）",                 "总队上报", False, ""),
    (3, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (4, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (4, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (5, 15,  "A202表", "农作物遥感测量和对地调查样方自然地块调查表",           "总队上报", False, ""),
    (5, 25,  "A204表", "农作物预计产量卡片",                               "总队上报", False, ""),
    (5, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (5, 30,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (6, 20,  "A205、A207、A402表", "农产量抽样调查放样实测作物卡片+农作物非放样实测卡片+粮食作物生产情况季节报表", "县队上报", False, ""),
    (6, 25,  "M201表", "农产品生产者价格基层表（二季度）",               "有关市县队", False, ""),
    (6, 25,  "M402表", "农产品生产者价格指数（二季度）",                 "总队上报", False, ""),
    (6, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (7, 10,  "M202表", "主要农产品中间消耗基层表（夏粮、夏油+半年报）", "县队上报", False, ""),
    (7, 10,  "M101表", "样本单位基本情况表（年报·夏粮、夏油、畜牧业）", "县队上报", False, ""),
    (7, 15,  "M403表", "主要农产品中间消耗（夏粮、夏油+半年报）",       "总队上报", False, ""),
    (7, 20,  "A204表", "农作物预计产量卡片",                               "总队上报", False, ""),
    (7, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (7, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (8, 10,  "A205、A402表", "农产量抽样调查放样实测作物卡片+粮食作物生产情况季节报表", "县队上报", False, ""),
    (8, 15,  "M202表", "主要农产品中间消耗基层表（早稻）",               "县队上报", False, ""),
    (8, 20,  "M403表", "主要农产品中间消耗（早稻）",                     "总队上报", False, ""),
    (8, 25,  "A202表", "农作物遥感测量和对地调查样方自然地块调查表",           "总队上报", False, ""),
    (8, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (8, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (9, 20,  "A204表", "农作物预计产量卡片",                               "总队上报", False, ""),
    (9, 25,  "M201表", "农产品生产者价格基层表（三季度）",               "有关市县队", False, ""),
    (9, 25,  "M402表", "农产品生产者价格指数（三季度）",                 "总队上报", False, ""),
    (9, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (9, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (9, 30,  "A401表", "农户种植意向调查表",                               "总队上报", False, ""),
    (10, 20, "A201表", "农作物遥感测量和对地调查样方自然地块登记表",                   "总队上报", False, ""),
    (10, 20, "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (10, 26, "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (11, 20, "A205、A207、A402表", "农产量抽样调查放样实测作物卡片+农作物非放样实测卡片+粮食作物生产情况季节报表", "县队上报", False, ""),
    (11, 25, "M202表", "主要农产品中间消耗基层表（棉花、秋粮）",         "县队上报", False, ""),
    (11, 26, "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (11, 30, "M403表", "主要农产品中间消耗（棉花、秋粮）",               "总队上报", False, ""),
    (12, 25, "M201表", "农产品生产者价格基层表（四季度）",               "有关市县队", False, ""),
    (12, 25, "M402表", "农产品生产者价格指数（四季度/年报）",             "总队上报", False, ""),
    (12, 26, "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (12, 30, "A405表", "产粮大县粮食作物生产情况",                       "总队上报", False, ""),
    # ── 免报任务（备注显示） ──
    (None, None, "A101表", "农户耕地流转情况调查表",               "免报", True, "免报"),
    (None, None, "A213表", "样本村（网格）主要农作物种植情况遥感测量表", "免报", True, "免报"),
    (None, None, "A302表", "粮食作物生产情况",                     "免报", True, "免报"),
    (None, None, "A404表", "农业生产经营单位农作物播种面积情况",     "免报", True, "免报"),
    (None, None, "A414表", "农作物种植用地更新测量表",               "免报", True, "免报"),
]


def compute_task_date(month, day, today):
    try:
        d = date(today.year, month, day)
        return d if d >= today else date(today.year + 1, month, day)
    except ValueError:
        return None


def main_handler(event, context):
    today = date.today()
    
    normal_tasks = [t for t in TASKS_ALL if not t[5]]
    exempt_tasks = [t for t in TASKS_ALL if t[5]]
    
    upcoming = []
    for m, d, tno, content, note, is_exempt, exempt_reason in normal_tasks:
        deadline = compute_task_date(m, d, today)
        if deadline is None:
            continue
        days_left = (deadline - today).days
        if 0 <= days_left <= 90:
            upcoming.append((deadline, days_left, m, d, tno, content, note))
    
    upcoming.sort(key=lambda x: x[0])
    
    lines = []
    lines.append("=" * 60)
    lines.append(f"  全部农业调查任务提醒  ({today.strftime('%Y年%m月%d日')})")
    lines.append("=" * 60)
    lines.append("")
    lines.append("  ℹ️  本提醒包含A系列表（农业调查）+ M系列表（畜牧/价格）")
    lines.append("")
    
    if not upcoming:
        lines.append("  ✅ 未来90天内没有即将到期的调查任务。")
        return "\n".join(lines)
    
    urgent_count = sum(1 for _, dl, *_ in upcoming if dl <= 7)
    if urgent_count > 0:
        lines.append(f"  ⚠️  发现 {urgent_count} 项7天内到期的紧急任务！")
        lines.append("")
    
    lines.append("  【未来到期任务（最近3项）】")
    lines.append("  " + "-" * 54)
    for deadline, days_left, m, d, tno, content, note in upcoming[:3]:
        if days_left == 0:
            tag = "🔴 今天截止"
        elif days_left <= 7:
            tag = f"🟠 {days_left}天后到期[紧急]"
        elif days_left <= 30:
            tag = f"🟡 {days_left}天后到期"
        else:
            tag = f"🟢 {days_left}天后到期"
        lines.append(f"  {tag}")
        lines.append(f"   截止: {deadline.strftime('%Y年%m月%d日')}")
        lines.append(f"   任务: {tno}")
        lines.append(f"   内容: {content}")
        lines.append(f"   上报: {note}")
        lines.append("")
    
    lines.append("  " + "-" * 54)
    lines.append(f"  共 {len(upcoming)} 项任务在未来90天内到期。")
    
    if exempt_tasks:
        lines.append("")
        lines.append("  【免报任务备注】")
        lines.append("  " + "-" * 54)
        for _, _, tno, content, note, _, _ in exempt_tasks:
            lines.append(f"  ⚪ {tno} {content} → {note}")
    
    lines.append("=" * 60)
    
    report = "\n".join(lines)
    
    # 发送邮件
    mail_user = os.environ.get("MAIL_USER", "")
    mail_pass = os.environ.get("MAIL_PASS", "")
    mail_to_str = os.environ.get("MAIL_TO", "")
    
    # 支持多个收件人（逗号分隔）
    if mail_to_str:
        mail_to_list = [x.strip() for x in mail_to_str.split(",") if x.strip()]
    else:
        mail_to_list = []
    
    if mail_user and mail_pass and mail_to_list:
        html_content = f"""<html>
<body style="font-family:SimSun,sans-serif;line-height:1.6">
<h2>全部农业调查任务提醒</h2>
<pre style="font-size:14px;white-space:pre-wrap">{report}</pre>
<hr>
<p style="color:#888;font-size:12px">此邮件由农业调查任务提醒脚本自动发送</p>
</body></html>"""
        
        msg = MIMEText(html_content, "html", "utf-8")
        msg["Subject"] = Header("全部农业调查任务提醒", "utf-8")
        msg["From"] = formataddr((str(Header("全部农业调查提醒", "utf-8")), mail_user))
        # 多个收件人时，To头显示"多位收件人"
        if len(mail_to_list) == 1:
            msg["To"] = formataddr((str(Header("用户", "utf-8")), mail_to_list[0]))
        else:
            msg["To"] = str(Header(f"共{len(mail_to_list)}位收件人", "utf-8"))
        msg["Date"] = formatdate(localtime=True)
        
        # 详细的邮件发送错误处理
        smtp_server = "smtp.qq.com"  # 普通QQ邮箱
        smtp_port = 465
        
        print(f"正在连接到SMTP服务器: {smtp_server}:{smtp_port}")
        print(f"发件人: {mail_user}")
        print(f"收件人: {', '.join(mail_to_list)}")
        print(f"收件人数: {len(mail_to_list)}")
        
        try:
            # 尝试SSL连接（465端口）
            server = smtplib.SMTP_SSL(smtp_server, smtp_port, timeout=30)
            print("✅ SMTP SSL连接成功")
            
            # 尝试登录
            print("正在登录...")
            server.login(mail_user, mail_pass)
            print("✅ SMTP登录成功")
            
            # 发送给所有收件人
            print(f"正在发送邮件给 {len(mail_to_list)} 位收件人...")
            server.sendmail(mail_user, mail_to_list, msg.as_string())
            print(f"✅ 邮件发送成功（共 {len(mail_to_list)} 位收件人）")
            
            server.quit()
            
        except smtplib.SMTPAuthenticationError as e:
            error_msg = f"❌ SMTP认证失败: {e}"
            print(error_msg)
            print("可能原因: 1) 授权码错误 2) 未开启SMTP服务 3) 授权码过期")
            
        except smtplib.SMTPException as e:
            error_msg = f"❌ SMTP协议错误: {e}"
            print(error_msg)
            
        except Exception as e:
            error_msg = f"❌ 邮件发送失败: {type(e).__name__}: {e}"
            print(error_msg)
            import traceback
            traceback.print_exc()  # 打印详细错误堆栈
    
    return report


if __name__ == "__main__":
    result = main_handler(None, None)
    print(result)
