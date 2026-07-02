#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A系列农业调查任务提醒 - 带邮件配置的启动脚本
此脚本设置环境变量后调用主脚本
"""

import os
import sys

# 设置邮件环境变量
os.environ["MAIL_USER"] = "827854962@qq.com"
os.environ["MAIL_PASS"] = "qhbtdyxprvxbbegd"
os.environ["MAIL_TO"] = "827854962@qq.com"
os.environ["MAIL_SMTP"] = "smtp.qq.com"
os.environ["MAIL_PORT"] = "465"

# 导入并运行主脚本
sys.path.insert(0, os.path.dirname(__file__))

from daily_reminder_A_series import generate_report, send_email

if __name__ == "__main__":
    report, urgent = generate_report()
    print(report)
    print()
    if urgent:
        print("⚠️  说明：7天内到期的任务标记为[紧急]")
    send_email(report)
