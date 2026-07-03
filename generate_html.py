#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成农业调查任务展示页面（用于 GitHub Pages）
"""
import openpyxl
from datetime import date, datetime
import os
import json

def load_tasks_from_excel(excel_path="2026年农业调查任务标准时间表.xlsx"):
    """从 Excel 加载任务数据"""
    wb = openpyxl.load_workbook(excel_path)
    ws = wb.active
    
    tasks = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        
        # 解析日期
        city_date = row[1]  # 市县上报时间
        province_date = row[2]  # 省级上报时间
        
        # 尝试提取日期
        task_date = None
        for date_str in [city_date, province_date]:
            if date_str and isinstance(date_str, str):
                # 尝试解析 "2026年X月X日" 格式
                try:
                    import re
                    match = re.search(r'2026年(\d+)月(\d+)日', date_str)
                    if match:
                        month, day = int(match.group(1)), int(match.group(2))
                        task_date = date(2026, month, day)
                        break
                except:
                    pass
        
        tasks.append({
            'id': row[0],
            'city_date': city_date,
            'province_date': province_date,
            'table_type': row[3],
            'table_no': row[4],
            'table_name': row[5],
            'period': row[6],
            'content': row[7],
            'unit': row[8],
            'date': task_date
        })
    
    return tasks

def generate_html(tasks, output_path="docs/index.html"):
    """生成 HTML 页面"""
    
    # 按月份分组
    months = {}
    for task in tasks:
        if not task['date']:
            continue
        month = task['date'].month
        if month not in months:
            months[month] = []
        months[month].append(task)
    
    # 生成任务卡片 HTML
    tasks_html = ""
    today = date.today()
    
    for month in sorted(months.keys()):
        tasks_html += f'\n                <div class="month-section">\n'
        tasks_html += f'                    <h2 class="month-title">📅 {month}月</h2>\n'
        tasks_html += f'                    <div class="tasks-grid">\n'
        
        for task in months[month]:
            # 判断紧急程度
            if task['date']:
                days_left = (task['date'] - today).days
                if 0 < days_left <= 7:
                    card_class = "task-card urgent"
                    badge = '<span class="badge urgent">紧急</span>'
                elif 0 < days_left <= 30:
                    card_class = "task-card warning"
                    badge = '<span class="badge warning">即将到期</span>'
                else:
                    card_class = "task-card"
                    badge = ''
            else:
                card_class = "task-card"
                badge = ''
            
            # 免报任务
            if '免报' in str(task.get('content', '')):
                card_class += " exempt"
                badge = '<span class="badge exempt">免报</span>'
            
            tasks_html += f'''                        <div class="{card_class}">
                            <div class="card-header">
                                <span class="table-no">{task['table_no'] or ''}</span>
                                {badge}
                            </div>
                            <div class="card-body">
                                <h3 class="task-title">{task['table_name'] or ''}</h3>
                                <p class="task-content">{task['content'] or ''}</p>
                                <div class="task-meta">
                                    <span class="meta-item">📊 {task['period'] or ''}</span>
                                    <span class="meta-item">🏢 {task['unit'] or ''}</span>
                                </div>
                            </div>
                            <div class="card-footer">
                                <span class="date-item">📅 市县: {task['city_date'] or '——'}</span>
                                <span class="date-item">📅 省级: {task['province_date'] or '——'}</span>
                            </div>
                        </div>\n'''
        
        tasks_html += f'                    </div>\n'
        tasks_html += f'                </div>\n'
    
    # 完整 HTML
    html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>2026年农业调查任务时间表</title>
    <style>
        * {{
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }}
        
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }}
        
        .container {{
            max-width: 1200px;
            margin: 0 auto;
        }}
        
        .header {{
            text-align: center;
            color: white;
            margin-bottom: 40px;
            padding: 40px 20px;
        }}
        
        .header h1 {{
            font-size: 2.5em;
            margin-bottom: 10px;
            text-shadow: 2px 2px 4px rgba(0,0,0,0.2);
        }}
        
        .header p {{
            font-size: 1.2em;
            opacity: 0.9;
        }}
        
        .update-time {{
            background: rgba(255,255,255,0.2);
            display: inline-block;
            padding: 8px 20px;
            border-radius: 20px;
            margin-top: 15px;
            font-size: 0.9em;
        }}
        
        .month-section {{
            margin-bottom: 40px;
        }}
        
        .month-title {{
            color: white;
            font-size: 1.8em;
            margin-bottom: 20px;
            padding-bottom: 10px;
            border-bottom: 3px solid rgba(255,255,255,0.3);
        }}
        
        .tasks-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(350px, 1fr));
            gap: 20px;
        }}
        
        .task-card {{
            background: white;
            border-radius: 12px;
            overflow: hidden;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            transition: transform 0.3s, box-shadow 0.3s;
        }}
        
        .task-card:hover {{
            transform: translateY(-5px);
            box-shadow: 0 8px 15px rgba(0,0,0,0.2);
        }}
        
        .task-card.urgent {{
            border-left: 5px solid #e74c3c;
        }}
        
        .task-card.warning {{
            border-left: 5px solid #f39c12;
        }}
        
        .task-card.exempt {{
            opacity: 0.6;
        }}
        
        .card-header {{
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 15px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        
        .table-no {{
            font-size: 1.2em;
            font-weight: bold;
        }}
        
        .badge {{
            padding: 4px 12px;
            border-radius: 12px;
            font-size: 0.85em;
            font-weight: bold;
        }}
        
        .badge.urgent {{
            background: #e74c3c;
            color: white;
        }}
        
        .badge.warning {{
            background: #f39c12;
            color: white;
        }}
        
        .badge.exempt {{
            background: #95a5a6;
            color: white;
        }}
        
        .card-body {{
            padding: 20px;
        }}
        
        .task-title {{
            font-size: 1.3em;
            color: #2c3e50;
            margin-bottom: 10px;
        }}
        
        .task-content {{
            color: #7f8c8d;
            margin-bottom: 15px;
            line-height: 1.6;
        }}
        
        .task-meta {{
            display: flex;
            gap: 15px;
            flex-wrap: wrap;
        }}
        
        .meta-item {{
            background: #ecf0f1;
            padding: 5px 12px;
            border-radius: 15px;
            font-size: 0.9em;
            color: #34495e;
        }}
        
        .card-footer {{
            background: #f8f9fa;
            padding: 15px 20px;
            border-top: 1px solid #ecf0f1;
            display: flex;
            flex-direction: column;
            gap: 8px;
        }}
        
        .date-item {{
            font-size: 0.9em;
            color: #7f8c8d;
        }}
        
        .footer {{
            text-align: center;
            color: white;
            margin-top: 60px;
            padding: 30px;
            opacity: 0.8;
        }}
        
        @media (max-width: 768px) {{
            .tasks-grid {{
                grid-template-columns: 1fr;
            }}
            
            .header h1 {{
                font-size: 1.8em;
            }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🌾 2026年农业调查任务时间表</h1>
            <p>国家统计局安徽调查总队</p>
            <div class="update-time">
                📅 最后更新: {datetime.now().strftime('%Y年%m月%d日 %H:%M')}
            </div>
        </div>
        
        <div class="tasks-container">
{tasks_html}
        </div>
        
        <div class="footer">
            <p>🌱 数据来源: 2026年农业调查任务标准时间表</p>
            <p>💡 提示: 红色标记为7天内紧急任务，黄色为30天内即将到期任务</p>
            <p>🔗 GitHub: <a href="https://github.com/zyp101/agri-survey-reminder" style="color: white;">agri-survey-reminder</a></p>
        </div>
    </div>
</body>
</html>'''
    
    # 写入文件
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)
    
    print(f"✅ HTML 页面已生成: {output_path}")

if __name__ == "__main__":
    tasks = load_tasks_from_excel()
    generate_html(tasks)
    print(f"📊 共生成 {len(tasks)} 个任务卡片")
