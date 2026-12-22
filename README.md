# 农业调查任务提醒（GitHub Pages + Supabase + CNB + Brevo）

本项目已从“GitHub Actions + Excel + QQ SMTP/Server酱”改为数据库驱动：

- **GitHub Pages**：公网展示页、管理员后台、退订页；
- **Supabase**：PostgreSQL 数据库、管理员登录、RLS 权限；
- **CNB**：每天定时构建站点、调用 Brevo 发信；
- **Brevo**：每天最多 280 封免费邮件（免费额度 300 封/天）。

发送规则：

- 7 天内到期的任务：**每日提醒**；
- 8–90 天内到期的任务：**每周汇总一次**（按邮箱哈希分配到周一至周日，分摊发送量）；
- 每日发送量硬上限 **280 封**，超过后顺延，保证不超过 Brevo 免费额度；
- 退订通过邮件底部链接完成。

> Excel 已不再参与日常运行。旧版脚本、旧 Excel 和旧 GitHub Actions 仅保留在 `legacy/` 作为历史存档。

## 目录结构

```text
agri_reminder/
  config.py           # 环境变量、上海时区
  timeutil.py         # MM-DD 年度循环、跨年计算
  tasks.py            # 任务视图、紧急/周报分类
  render.py           # 邮件 HTML/文本模板
  brevo.py            # Brevo API
  supabase_client.py  # Supabase REST API
  reminder.py         # 每日提醒主任务（280 封配额）
  build_site.py       # 生成 docs 静态文件
  publish_pages.py    # 通过 GitHub API 发布到 zyp101.github.io
supabase/
  schema.sql          # 表、RLS、订阅/退订 RPC
  seed_anhui.sql      # 安徽 66 条任务初始数据（一次性导入）
web/
  index.html          # 展示 + 分省订阅
  admin.html          # 管理后台
  unsubscribe.html    # 退订页
docs/                 # 构建产物（index/admin/unsubscribe + config.js + data.json + data.js）
data/seed_anhui.json  # 无 Supabase 配置时的本地预览兜底
tools/export_legacy_excel.py  # 一次性从旧 Excel 导出种子，日常不用
tests/test_core.py    # 日期、提醒分类、渲染测试
legacy/               # 旧脚本、旧工作流、旧 docs 页面
```

## 一、Supabase 初始化（只做一次）

1. 新建一个 Supabase 项目（免费版即可）。
2. 打开 SQL Editor，依次执行：
   - `supabase/schema.sql`
   - `supabase/seed_anhui.sql`
3. 在 Authentication → Users 中创建管理员账号（邮箱 + 密码）；建议勾选 **Auto Confirm User**（或手动确认邮件），并关闭公开注册（Allow new users to sign up = off）。
4. 在 SQL Editor 中把管理员邮箱写入 `app_admins`：

```sql
insert into public.app_admins(email) values ('你的管理员邮箱@example.com');
```

5. 在 Project Settings → API 中记录：
   - `Project URL` → `SUPABASE_URL`
   - `anon public` key → `SUPABASE_ANON_KEY`
   - `service_role` key → `SUPABASE_SERVICE_ROLE_KEY`（只放 CNB 密钥，绝不能放进网页）

安全说明：

- 匿名访问只能读取启用的省份/任务/分省时间，订阅只能通过 `subscribe_task_reminder` RPC；
- 订阅者邮箱只有管理员可读，公开页面无法查询；
- 管理后台登录后也必须在 `app_admins` 中才能写入；
- 退订通过随机 UUID token 调用 `unsubscribe_by_token`。

## 二、Brevo 配置

1. 注册 Brevo 免费账号并验证发件邮箱（`BREVO_SENDER_EMAIL`）；
2. 创建 API Key（`BREVO_API_KEY`）；
3. 免费额度为 300 封/天，程序默认限制 280 封/天；不要给同一批新订阅者另发确认邮件，否则会占用当日额度。

## 三、环境变量

本地可复制 `.env.example` 为 `.env` 并填写；CNB 中把这些配置到仓库密钥/环境变量里。

必需：

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`（CNB 提醒任务和站点构建用）
- `SUPABASE_ANON_KEY`（构建 `docs/config.js` 用）
- `BREVO_API_KEY`
- `BREVO_SENDER_EMAIL`
- `GH_PAGES_TOKEN`（对 `zyp101/zyp101.github.io` 有 Contents 读写权限）

可选：

- `BREVO_SENDER_NAME`、`BREVO_REPLY_TO`
- `PUBLIC_SITE_URL`（默认 `https://zyp101.github.io`）
- `MAX_DAILY_EMAILS`（默认 `280`，上限 `300`）
- `REMINDER_DEADLINE_MODE`：`city_first`（默认，优先市县时间，没有则省级）或 `province_first`
- `PAGES_REPO`（默认 `zyp101/zyp101.github.io`）、`PAGES_BRANCH`（默认 `main`）

## 四、本地验证

```powershell
# 安装依赖
py -3 -m pip install -r requirements.txt

# 单元测试（不需要 Supabase）
py -3 -m unittest discover -s tests -v

# 用种子 JSON 生成本地预览 docs（无 Supabase 环境变量时）
py -3 -m agri_reminder.build_site

# 直接用浏览器打开 docs/index.html 即可查看本地预览
# （data.js 内嵌快照兜底，不依赖本地服务器；订阅/后台需要配置 Supabase 后才可用）

# 有 Supabase 环境变量时，先试算不发送
py -3 -m agri_reminder.reminder --dry-run
```

`--dry-run` 会读取 Supabase、计算当天候选邮件并打印摘要，但不调用 Brevo、不写 `send_log`；用于正式发信前的最后检查。

## 五、CNB 配置

仓库根目录的 `.cnb.yml` 定义了两条流水线：

- `push`：安装依赖 → 构建站点 → 发布到 GitHub Pages；
- `cron: "0 7 * * *"`：每天 07:00 执行同样构建发布，然后发送提醒。

在 CNB 仓库中新建独立仓库（不要改动原有 CNB 项目），配置上述密钥/环境变量。注意：

- 代码内部统一用 `Asia/Shanghai` 计算日期；
- 如果 CNB 控制台显示 cron 使用 UTC，请把 `0 7 * * *` 调整为 UTC 对应时间（北京时间 07:00 = UTC 前一天 23:00）；
- `publish_pages.py` 通过 GitHub Contents API 发布，不需要把 token 拼进 git 地址；
- 首次部署建议先只配 `GH_PAGES_TOKEN` 运行 push 流水线，确认站点可访问后再启用 cron。

需要停用的旧链路（避免重复发送）：

- GitHub Actions 旧工作流已移到 `legacy/github-workflows/`，不会自动运行；
- 腾讯云 SCF 中旧的 `daily_agri_reminder` / `daily_agri_reminder_A` 请停用；
- 本地 WorkBuddy 的两个农业调查自动化（A 系列、全部）请停用；
- 旧 `.env` 里的 QQ SMTP / Server酱配置不再被新代码读取。

## 六、管理后台使用

- 访问 `https://zyp101.github.io/admin.html`；
- 用 Supabase Auth 管理员邮箱/密码登录；
- **省份管理**：新增安徽省或其他省份、启用/停用；
- **任务库**：维护表号、任务名称、默认市县/省级月日（`MM-DD`）、免报、启用状态；
- **分省时间**：选择省份，覆盖市县/省级日期或免报状态；留空即继承默认；
- **订阅者**、**发送记录**：查看订阅状态和最近发送日志。

页面更新方式：

- 展示页会优先实时读取 Supabase，读取失败时使用 `docs/data.json` 快照兜底；
- 订阅者选择省份后直接写入 Supabase；新增省份保存后即可在页面下拉出现；
- 管理页保存后无需再改 Excel 或提交代码。

## 七、旧数据迁移

`supabase/seed_anhui.sql` 已由 `tools/export_legacy_excel.py` 从旧 Excel 的 `农业2` 生成，包含安徽省 66 条任务，日期已转为 `MM-DD`。只有需要重新生成种子时才需要安装 `openpyxl` 并运行该工具；日常运行不依赖 Excel。旧的 `2026年农业调查任务标准时间表.xlsx` 等原始资料仍保留在根目录，仅作历史档案。