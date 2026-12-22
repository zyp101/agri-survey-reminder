#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
腾讯云云函数（SCF）入口：农业调查任务每日提醒
适配 SCF 的 main_handler(event, context) 入口，由定时触发器调用。

部署与配置说明：
1. 将本文件与 daily_reminder_all.py / daily_reminder_A_series.py 一起打包上传为云函数。
2. 在云函数「环境变量」中配置（请勿写死在代码中）：
     MAIL_USER         发件邮箱，例如 1207057459@qq.com
     MAIL_PASS         邮箱授权码（非登录密码）
     MAIL_TO           收件人，多个用逗号分隔
     MAIL_SMTP         可选，默认 smtp.qq.com
     SERVERCHAN_SENDKEY  可选，Server 酱微信推送 key
     TASK_MODE         可选，all=全部任务（默认）/ a=仅 A 系列
3. 配置定时触发器（Timer），例如每天北京时间 07:05 对应 cron "5 23 * * *"（UTC）。
   注意：SCF 定时触发器使用 UTC 时间。
4. 本入口不依赖 .env 文件，凭证全部从云函数环境变量读取。
"""

import os


def _load_modules(mode):
    """根据任务模式导入对应脚本的 report / email / serverchan 函数。"""
    if mode == "a":
        from daily_reminder_A_series import (
            generate_report,
            send_email,
            send_serverchan,
        )
    else:
        from daily_reminder_all import (
            generate_report,
            send_email,
            send_serverchan,
        )
    return generate_report, send_email, send_serverchan


def main_handler(event, context):
    """
    SCF 入口函数。
    event: 触发器事件（定时触发器为包含 Type / TriggerName / Message 的 dict）
    context: 运行时上下文对象
    """
    mode = os.environ.get("TASK_MODE", "all").lower()
    generate_report, send_email, send_serverchan = _load_modules(mode)

    report, urgent = generate_report()
    print(report)
    if urgent:
        print("说明：7天内到期的任务标记为[紧急]")

    # 邮件推送：凭证来自云函数环境变量，未配置则自动跳过
    send_email(report)
    # 微信推送（Server 酱）：未配置则自动跳过
    send_serverchan(report, os.environ.get("SERVERCHAN_SENDKEY", ""))

    return {
        "status": "ok",
        "mode": mode,
        "urgent": bool(urgent),
    }


# 兼容本地直接运行（非 SCF 环境）调试
if __name__ == "__main__":
    result = main_handler({}, None)
    print("RESULT:", result)
