#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
农业调查任务提醒脚本 - 全部任务版（A系列 + M系列）
硬编码66项任务（含5项免报），年份无关设计
"""

from datetime import date
import smtplib
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr, formatdate
import os
import urllib.request
import json

# 全部任务数据（年份无关 + 完整版 + 免报备注）
# 格式: (month, day, table_no, content, note, is_exempt, exempt_reason)
TASKS_ALL = [
    # ── A系列表(农业调查) ──
    # 1月
    (1, 10, "A202、A402表", "秋冬播面积调查（遥感测量和对地调查）", "总队上报", False, ""),
    (1, 10, "A204表",        "夏收粮食作物秋冬播面积预计",              "总队上报", False, ""),
    (1, 25, "A202表",        "秋冬播面积（县队上报）",                   "县队上报", False, ""),
    (1, 25, "A204表",        "秋冬播面积预计（县队上报）",               "县队上报", False, ""),
    
    # 2月
    (2, 28, "A203表",        "样本点所在村基本情况表（年报）",           "县队上报", False, ""),
    (2, 28, "A401表",        "全年种植意向调查",                         "县队上报", False, ""),
    
    # 3月
    (3, 10, "A203表",        "样本点所在村基本情况表（总队汇总）",     "总队上报", False, ""),
    (3, 10, "A401表",        "全年种植意向调查（总队汇总）",             "总队上报", False, ""),
    (3, 25, "A413表",        "夏粮长势测量（3月中旬冬小麦长势+空间分布测量结果）", "总队上报", False, ""),
    
    # 4月
    (4, 25, "A413表",        "夏粮长势测量（4月中旬冬小麦长势测量结果）", "总队上报", False, ""),
    (4, 30, "A202表",        "春播面积（县队上报）",                     "县队上报", False, ""),
    (4, 30, "A204表",        "春播面积预计（县队上报）",                 "县队上报", False, ""),
    
    # 5月
    (5, 15, "A202、A402表",  "早稻播种面积调查（总队）",                 "总队上报", False, ""),
    (5, 15, "A204表",        "夏收粮食预计+早稻面积预计（县队→总队汇总）", "总队上报", False, ""),
    (5, 15, "A205表",        "夏收粮食产量预计（县队上报）",               "县队上报", False, ""),
    (5, 25, "A204、A402表",  "夏收粮食产量预计（总队）",                 "总队上报", False, ""),
    (5, 30, "A413表",        "冬小麦空间分布测量结果",                     "总队上报", False, ""),
    
    # 6月
    (6, 10, "A205、A207、A402表", "夏收粮食产量实产（县队上报）",       "县队上报", False, ""),
    (6, 20, "A205、A207、A402表", "夏收粮食产量实产（总队汇总）",       "总队上报", False, ""),
    
    # 7月
    (7, 10, "A204、A402表",  "早稻产量预计（县队上报）",                   "县队上报", False, ""),
    (7, 20, "A204表",        "早稻产量预计（总队汇总）",                   "总队上报", False, ""),
    (7, 25, "A413表",        "秋粮长势测量（7月中旬中稻/一季晚稻/玉米长势）", "总队上报", False, ""),
    
    # 8月
    (8, 10, "A205、A207、A402表", "早稻产量实产（县队上报→总队汇总）", "总队上报", False, ""),
    (8, 10, "A202、A402表",      "全部秋收粮食作物面积（县队上报）",       "县队上报", False, ""),
    (8, 25, "A202、A402表",      "春播、夏播面积调查+秋收作物面积（总队）", "总队上报", False, ""),
    (8, 25, "A413表",            "秋粮长势测量（8月中旬中稻/一季晚稻/玉米长势）", "总队上报", False, ""),
    
    # 9月
    (9, 10, "A204、A402表",  "秋收粮食产量预计（县队上报）",               "县队上报", False, ""),
    (9, 20, "A204、A402表",  "秋收粮食产量预计（总队汇总）",               "总队上报", False, ""),
    (9, 20, "A401表",        "秋冬播种植意向（县队上报）",                 "县队上报", False, ""),
    (9, 25, "A413表",        "中稻/一季晚稻/玉米空间分布测量结果",         "总队上报", False, ""),
    (9, 30, "A401表",        "秋冬播种植意向（总队汇总）",                 "总队上报", False, ""),
    
    # 10月
    (10, 20, "A201表",        "农作物遥感测量样方自然地块登记表",           "总队上报", False, ""),
    (10, 20, "A413表",        "全年测量用栅格数据（专人送达）",             "总队上报", False, ""),
    
    # 11月
    (11, 5,  "A205、A207、A402表", "秋收粮食产量实产（县队上报→总队汇总）", "总队上报", False, ""),
    
    # 12月
    (12, 31, "A405表",        "产粮大县粮食作物生产情况（全年数据）",       "总队上报", False, ""),
    
    # ── M系列表(畜牧、价格调查) ──
    # 1月
    (1, 20,  "M202表", "主要农产品中间消耗基层表（年报·畜牧业、茶叶）",   "总队上报", False, ""),
    (1, 25,  "M403表", "主要农产品中间消耗（年报·畜牧业、茶叶）",       "总队上报", False, ""),
    (1, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 2月
    (2, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 3月
    (3, 10,  "A401表", "农户种植意向调查表",                               "县队上报", False, ""),
    (3, 25,  "M201表", "农产品生产者价格基层表（一季度）",               "有关市县队", False, ""),
    (3, 25,  "M402表", "农产品生产者价格指数（一季度）",                 "总队上报", False, ""),
    (3, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 4月
    (4, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (4, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 5月
    (5, 15,  "A202表", "农作物遥感测量和对地调查样方自然地块调查表",           "总队上报", False, ""),
    (5, 25,  "A204表", "农作物预计产量卡片",                               "总队上报", False, ""),
    (5, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (5, 30,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    
    # 6月
    (6, 20,  "A205、A207、A402表", "农产量抽样调查放样实测作物卡片+农作物非放样实测卡片+粮食作物生产情况季节报表", "县队上报", False, ""),
    (6, 25,  "M201表", "农产品生产者价格基层表（二季度）",               "有关市县队", False, ""),
    (6, 25,  "M402表", "农产品生产者价格指数（二季度）",                 "总队上报", False, ""),
    (6, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 7月
    (7, 10,  "M202表", "主要农产品中间消耗基层表（夏粮、夏油+半年报）", "县队上报", False, ""),
    (7, 10,  "M101表", "样本单位基本情况表（年报·夏粮、夏油、畜牧业）", "县队上报", False, ""),
    (7, 15,  "M403表", "主要农产品中间消耗（夏粮、夏油+半年报）",       "总队上报", False, ""),
    (7, 20,  "A204表", "农作物预计产量卡片",                               "总队上报", False, ""),
    (7, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (7, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 8月
    (8, 10,  "A205、A402表", "农产量抽样调查放样实测作物卡片+粮食作物生产情况季节报表", "县队上报", False, ""),
    (8, 15,  "M202表", "主要农产品中间消耗基层表（早稻）",               "县队上报", False, ""),
    (8, 20,  "M403表", "主要农产品中间消耗（早稻）",                     "总队上报", False, ""),
    (8, 25,  "A202表", "农作物遥感测量和对地调查样方自然地块调查表",           "总队上报", False, ""),
    (8, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (8, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 9月
    (9, 20,  "A204表", "农作物预计产量卡片",                               "总队上报", False, ""),
    (9, 25,  "M201表", "农产品生产者价格基层表（三季度）",               "有关市县队", False, ""),
    (9, 25,  "M402表", "农产品生产者价格指数（三季度）",                 "总队上报", False, ""),
    (9, 25,  "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (9, 26,  "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (9, 30,  "A401表", "农户种植意向调查表",                               "总队上报", False, ""),
    
    # 10月
    (10, 20, "A201表", "农作物遥感测量和对地调查样方自然地块登记表",                   "总队上报", False, ""),
    (10, 20, "A413表", "主要农作物种植空间分布和长势测量表",                 "总队上报", False, ""),
    (10, 26, "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    
    # 11月
    (11, 20, "A205、A207、A402表", "农产量抽样调查放样实测作物卡片+农作物非放样实测卡片+粮食作物生产情况季节报表", "县队上报", False, ""),
    (11, 25, "M202表", "主要农产品中间消耗基层表（棉花、秋粮）",         "县队上报", False, ""),
    (11, 26, "M405表", "农产品集贸市场价格（月报）",                     "抽中县队", False, ""),
    (11, 30, "M403表", "主要农产品中间消耗（棉花、秋粮）",               "总队上报", False, ""),
    
    # 12月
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
    """年份无关：自动匹配最近的一个该月该日"""
    try:
        d = date(today.year, month, day)
        return d if d >= today else date(today.year + 1, month, day)
    except ValueError:
        return None


def generate_report():
    """生成全部任务提醒报告"""
    today = date.today()
    
    # 分离正常任务和免报任务
    normal_tasks = [t for t in TASKS_ALL if not t[5]]  # is_exempt=False
    exempt_tasks = [t for t in TASKS_ALL if t[5]]    # is_exempt=True
    
    # 计算正常任务的截止日期
    upcoming = []
    for m, d, tno, content, note, is_exempt, exempt_reason in normal_tasks:
        deadline = compute_task_date(m, d, today)
        if deadline is None:
            continue
        days_left = (deadline - today).days
        if 0 <= days_left <= 90:  # 未来90天内的任务
            upcoming.append((deadline, days_left, m, d, tno, content, note))
    
    upcoming.sort(key=lambda x: x[0])
    
    # 生成报告
    lines = []
    lines.append("=" * 60)
    lines.append(f"  全部农业调查任务提醒  ({today.strftime('%Y年%m月%d日')})")
    lines.append("=" * 60)
    lines.append("")
    lines.append("  ℹ️  本提醒包含A系列表（农业调查）+ M系列表（畜牧/价格）")
    lines.append("")
    
    if not upcoming:
        lines.append("  ✅ 未来90天内没有即将到期的调查任务。")
        return "\n".join(lines), False
    
    # 统计紧急任务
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
    
    # 添加免报任务备注
    if exempt_tasks:
        lines.append("")
        lines.append("  【免报任务备注】")
        lines.append("  " + "-" * 54)
        for _, _, tno, content, note, _, _ in exempt_tasks:
            lines.append(f"  ⚪ {tno} {content} → {note}")
    
    lines.append("=" * 60)
    
    return "\n".join(lines), urgent_count > 0


def load_env():
    """从 .env 文件加载环境变量"""
    env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    key = key.strip()
                    value = value.strip().strip("'\"")
                    if key and key not in os.environ:
                        os.environ[key] = value


def send_serverchan(report_text, sendkey):
    """通过 Server 酱发送微信通知"""
    if not sendkey:
        print("⚠️  未配置 SERVERCHAN_SENDKEY，跳过微信推送")
        return False
    url = f"https://sctapi.ftqq.com/{sendkey}.send"
    # 取第一行作为标题
    title = "农业调查任务提醒"
    desp = report_text.replace("=", "").replace("-", "").strip()
    data = json.dumps({"title": title, "desp": desp}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            if result.get("code") == 0:
                print("✅ 微信推送成功（Server 酱）")
                return True
            else:
                print(f"❌ 微信推送失败: {result.get('message', '未知错误')}")
                return False
    except Exception as e:
        print(f"❌ 微信推送失败: {e}")
        return False


def send_email(report_text, subject="全部农业调查任务提醒"):
    """发送邮件"""
    load_env()  # 优先从 .env 文件加载

    mail_user = os.environ.get("MAIL_USER", "")
    mail_pass = os.environ.get("MAIL_PASS", "")
    mail_to = os.environ.get("MAIL_TO", "")
    smtp_server = os.environ.get("MAIL_SMTP", "smtp.qq.com")

    if not (mail_user and mail_pass and mail_to):
        print("⚠️  未配置邮件环境变量，跳过邮件发送")
        return False

    html_content = f"""<html>
<body style="font-family:SimSun,sans-serif;line-height:1.6">
<h2>全部农业调查任务提醒</h2>
<pre style="font-size:14px;white-space:pre-wrap">{report_text}</pre>
<hr>
<p style="color:#888;font-size:12px">此邮件由农业调查任务提醒脚本自动发送</p>
</body></html>"""

    msg = MIMEText(html_content, "html", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header("全部农业调查提醒", "utf-8")), mail_user))
    msg["To"] = formataddr((str(Header("用户", "utf-8")), mail_to))
    msg["Date"] = formatdate(localtime=True)

    try:
        server = smtplib.SMTP_SSL(smtp_server, 465, timeout=10)
        server.login(mail_user, mail_pass)
        # 支持多个收件人（逗号分隔），逐封发送
        to_addrs = [addr.strip() for addr in mail_to.split(",") if addr.strip()]
        success_count = 0
        for addr in to_addrs:
            msg_single = MIMEText(html_content, "html", "utf-8")
            msg_single["Subject"] = Header(subject, "utf-8")
            msg_single["From"] = formataddr((str(Header("全部农业调查提醒", "utf-8")), mail_user))
            msg_single["To"] = addr
            msg_single["Date"] = formatdate(localtime=True)
            try:
                server.sendmail(mail_user, [addr], msg_single.as_string())
                print(f"✅ 邮件发送成功: {addr}")
                success_count += 1
            except Exception as e:
                print(f"❌ 邮件发送失败 {addr}: {e}")
        server.quit()
        print(f"✅ 共发送 {success_count}/{len(to_addrs)} 封邮件")
        return success_count > 0
    except Exception as e:
        print(f"❌ 邮件发送失败: {e}")
        return False


if __name__ == "__main__":
    report, urgent = generate_report()
    print(report)
    print()
    if urgent:
        print("⚠️  说明：7天内到期的任务标记为[紧急]")
    # 邮件推送
    send_email(report)
    # 微信推送（Server 酱）
    sendkey = os.environ.get("SERVERCHAN_SENDKEY", "")
    if not sendkey:
        # 兼容旧配置：从 .env 读取 SERVERCHAN_SENDKEY
        load_env()
        sendkey = os.environ.get("SERVERCHAN_SENDKEY", "")
    send_serverchan(report, sendkey)
