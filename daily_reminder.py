# -*- coding: utf-8 -*-
"""
调查任务每日提醒脚本
每天运行，提醒未来要做的三项调查任务
"""
import pandas as pd
from datetime import datetime, date
import os

os.chdir(r'D:\软件开发\21.调查任务提醒')

# 加载标准时间表
df = pd.read_excel('2026年农业调查任务标准时间表.xlsx', sheet_name='调查任务时间表')

# 解析日期并计算下一个任务
today = date.today()
today_str = today.strftime('%Y年%m月%d日')

print(f"农业调查任务每日提醒")
print(f"今天日期：{today_str}")
print("=" * 60)

# 月份-日期解析函数
def parse_date_cmp(date_str):
    """解析日期字符串用于比较"""
    if pd.isna(date_str) or date_str == '' or date_str == '—':
        return None, None
    date_str = str(date_str)
    
    # 处理"X月X日前"格式
    if '月' in date_str and '日' in date_str:
        parts = date_str.replace('前', '').replace('：', '').split('月')
        if len(parts) == 2:
            try:
                month = int(parts[0])
                day_str = parts[1].replace('日', '').replace(' ', '').strip()
                # 处理日期范围
                if '旬' in day_str or '中旬' in day_str or '下旬' in day_str:
                    return None, None
                if '、' in day_str:
                    day_str = day_str.split('、')[0]
                day = int(day_str)
                return month, day
            except:
                return None, None
    
    # 处理"12月底前"格式
    if '底' in date_str:
        try:
            month = int(date_str.replace('底前', '').replace('月底前', '').replace('', ''))
            return month, 31
        except:
            return None, None
    
    return None, None

# 收集有效任务
upcoming = []
for idx, row in df.iterrows():
    task_no = row['序号']
    if not isinstance(task_no, (int, float)) or pd.isna(task_no):
        continue
    
    date_str = row['日期']
    if pd.isna(date_str) or '免报' in str(date_str) or '年' == str(date_str)[:1]:
        continue
    
    month, day = parse_date_cmp(date_str)
    if month is None:
        continue
    
    # 构建2026年的日期
    try:
        task_date = date(2026, month, day)
        # 如果当天或之后（提前提醒）
        if task_date >= today:
            days_left = (task_date - today).days
            upcoming.append((days_left, task_date, row))
    except:
        continue

# 按时间排序
upcoming.sort(key=lambda x: x[0])

print(f"未来即将到来的调查任务：\n")

count = 0
for days_left, task_date, row in upcoming:
    if count >= 3:
        break
    count += 1
    
    date_str = row['日期']
    task_name = row['调查任务']
    content = row['调查内容']
    xian_time = row['县队（局）上报时间']
    shi_time = row['市队上报时间']
    zong_time = row['总队上报时间']
    method = row['上报方式']
    
    urgency = "[紧急]" if days_left <= 7 else "[待办]"
    
    print(f"{'=' * 60}")
    print(f"【任务{count}】{urgency}  |  距截止还有 {days_left} 天")
    print(f"  截止日期：{date_str}")
    print(f"  调查任务：{task_name}")
    print(f"  调查内容：{content}")
    print(f"  县队（局）上报时间：{xian_time}")
    print(f"  市队上报时间：{shi_time}")
    print(f"  总队上报时间：{zong_time}")
    print(f"  上报方式：{method}")

if count == 0:
    print("近期没有待办的调查任务。")

print("\n" + "=" * 60)
print("说明：7天内到期的任务标记为[紧急]")
