#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
A系列农业调查任务提醒 - 启动脚本
从 .env 文件读取配置后调用主脚本
"""

import os
import sys

# 导入并运行主脚本
sys.path.insert(0, os.path.dirname(__file__))

from daily_reminder_A_series import generate_report, send_email, send_serverchan, load_env

if __name__ == "__main__":
    # 从 .env 文件加载环境变量（GitHub Actions 会写入）
    load_env()
    
    report, urgent = generate_report()
    print(report)
    print()
    if urgent:
        print("⚠️  说明：7天内到期的任务标记为[紧急]")
    # 邮件推送
    send_email(report)
    # 微信推送（Server 酱）
    sendkey = os.environ.get("SERVERCHAN_SENDKEY", "")
    send_serverchan(report, sendkey)
