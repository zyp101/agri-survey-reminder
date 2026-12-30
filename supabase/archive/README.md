# 已归档的历史脚本（不要重跑）

本目录保存统计调查任务提醒项目的旧版建表、种子和增量迁移脚本，仅用于追溯历史变更。

- **不要重跑本目录中的任何 SQL。** 部分旧迁移（尤其是 `migrate_audit_fixes.sql`、`migrate_direct_subscribe.sql`）会重建旧权限策略或覆盖订阅逻辑，导致越权或功能回退。
- **现行唯一初始化 / 结构收敛脚本：** [`../init_current.sql`](../init_current.sql)
- 已有项目需要对齐当前结构时，也只执行 `init_current.sql`（幂等，可重复执行）。
- 安徽省农业调查/农村调查任务数据在数据库中在线维护，历史种子 `seed_anhui.sql` 仅作记录。
