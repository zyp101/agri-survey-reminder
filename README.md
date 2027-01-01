# 统计调查任务提醒（GitHub Pages + Supabase + GitHub Actions + QQ 邮箱 SMTP）

公网展示与邮件提醒系统，完全使用免费额度：

- **GitHub Pages**：任务展示页、管理员后台、退订页；
- **Supabase**：PostgreSQL 数据库、管理员登录与 RLS 权限；
- **GitHub Actions**：独立公开代码仓库 `zyp101/agri-survey-reminder` 中的提醒工作流，由 cron-job.org 每天北京时间 07:00 触发；GitHub schedule（每日 07:30、09:00）仅作兜底，实测该仓库 GitHub 定时任务经常延迟或不触发，因此补发也建议由 cron-job.org 触发；验证邮件工作流由 cron-job.org 每 5 分钟触发 `workflow_dispatch`，GitHub schedule 仅作兜底；
- **QQ 邮箱 SMTP**：通过 QQ 邮箱授权码直发，默认每批 15 封、批次间隔 180 秒，每日总上限 280 封（其中提醒每日上限 230 封，为验证邮件预留 50 封；`MAX_DAILY_EMAILS`/`MAX_REMINDER_EMAILS_PER_DAY`/`MAX_VERIFICATION_EMAILS_PER_DAY` 可调，总上限最高 300）；遇到 `550 Sender frequency limited`、`550 IP frequency limited` 等限流错误立即写入当天停止标记并停止当天所有自动发送（含验证邮件），不连续重试；`BREVO_*` 目前仅作为**监控告警**在 QQ 限流/故障时的备用通道，提醒与验证邮件工作流固定使用 QQ SMTP，不自动切换 Brevo（如需切换需设置 `EMAIL_PROVIDER=brevo` 并调整工作流配置）。

发送规则：

- 系统当前保留两套主任务库：**安徽省 · 农业调查**（66 条任务）和 **安徽省 · 农村调查**（26 条任务）；其他省份对应业务可按“任务继承”配置继承使用；
- 任务库可按“省份 + 业务”切换维护；某个组合有启用中的自有任务时优先使用本库，否则按“同业务跨省继承”查找来源任务库；
- “任务继承”只允许某省 A 业务继承另一个省的 A 业务（不能继承自己），例如江苏省农业调查继承安徽省农业调查；系统支持多级继承并自动防循环；
- 在任务库选择已被继承的省份和业务时，可直接看到继承来的任务；首次在本省编辑、启用/停用或删除时，系统会把继承任务复制为本省独立任务库并解除该条继承关系（不影响来源省），之后可像自有任务一样维护；
- 不维护分省时间覆盖，展示和提醒统一使用任务库中的默认时间；
- 从市县上报日期前 10 天起至省级上报日期截止的任务：**每日提醒**（无市县日期时从省级日期前 10 天起）；
- 其余未来 90 天内到期的非紧急任务：**每周汇总一次**（只在订阅者自己的周报日发送，按邮箱哈希分配到周一至周日，分摊发送量）；
- 每日发送量硬上限默认 **280 封**（`MAX_DAILY_EMAILS` 可调，最高 300）；提醒默认每日最多 **230 封**，为验证邮件预留 **50 封**，避免早上提醒占满额度导致新订阅收不到验证邮件；超过后顺延；同一紧急程度和截止天数下，优先发送给最久未收到邮件的订阅者，避免固定偏向低 ID；
- 默认每 **15 封为一批**，批次之间休息 **180 秒**（可通过 `SMTP_BATCH_SIZE`、`SMTP_BATCH_INTERVAL_SECONDS` 调整）；遇到 QQ 邮箱返回的频率限制错误时立即停止当天剩余发送、不连续重试，已发送记录保留，其余顺延到次日；提醒与验证任务通过 `app_meta.mail_lock` 互斥发信，任何任务都不抢占未过期的锁；提醒任务遇到验证锁时最多轮询等待 600 秒（`REMINDER_LOCK_WAIT_SECONDS`），等待后仍无法获取锁才跳过并写入心跳告警；没有待发验证邮件时验证任务不申请发信锁；发送前先写入 `send_log` 状态 `sending` 占位，若进程在发送期间异常退出，下一次运行会把遗留 `sending` 视为“今日已尝试”不再自动重发，避免重复发送（需要补发可由管理员手动 `force`）；手动勾选 `force` 重发可清除当天限流停止标记，且失败时不会把当天已 `sent` 的记录降级为失败；
- 新订阅提交后先进入 `pending`，系统发送验证邮件；用户打开验证链接（`verify.html?token=...`）后需在页面点击“确认验证订阅”按钮才变为 `active` 并开始接收提醒（防邮件安全网关自动预取链接误确认）；已生效订阅重新提交（切换省份或重新订阅原业务）后状态为 `pending`，**验证通过前原提醒暂停**，验证成功后切换到新配置，链接过期未确认则自动恢复原订阅；验证邮件发送前先记录本轮尝试次数与时间，发送后状态更新失败也受 15 分钟冷却约束，避免每 5 分钟重复发信；永久无效的邮箱会删除新订阅 pending 行或恢复老订阅原状态；验证邮件最多尝试 5 次、两次至少间隔 15 分钟、每日最多 50 封，超过上限或过期未确认的待验证记录会自动清理；同一邮箱可按业务分别订阅；公开订阅接口另有全站每小时 20 次、每 24 小时 60 次的频控，并优先取 `X-Forwarded-For` 最后一段作为客户端 IP；
- 每封提醒邮件底部都带“取消订阅”链接，同时附带 `List-Unsubscribe` 邮件头；打开页面并点击“确认取消订阅”后仅退订该业务，页面提示“已取消该业务订阅，其他业务订阅仍保留”；
- 只向 `status=active` 且已提交订阅的有效订阅者发信；明确无效的收件邮箱（如 550 Invalid User / User not found / Mailbox not found）第一次即标记为 `bounced` 停止重试，其他可恢复的收件人错误连续失败 5 次后标记为 `bounced`；
- 发送失败/达到上限延后/触发限流/被发信锁跳过时，如配置 `HEALTHCHECK_PING_URL`，会向 Healthchecks.io 发送失败心跳（可选，与项目内自动监控并存）；验证任务可选配置 `HEALTHCHECK_VERIFY_PING_URL` 单独上报心跳；
- 项目自带心跳监控：cron-job.org 每 30 分钟触发一次（北京时间每小时 00 分、30 分），GitHub Actions 每小时 45 分兜底运行一次，检查提醒与验证邮件是否正常完成（验证心跳超过 30 分钟未更新、待验证积压超过 15 分钟视为异常；提醒心跳超过 22 小时未更新，但北京时间 09:30 前 22~26 小时的隔夜时长不误报，超过 26 小时或 09:30 后仍超 22 小时才告警），异常时优先通过 QQ 邮箱通知管理员；若当天已有 QQ 发信限流停止标记或 QQ 告警本身失败/被限流，则自动切换 Brevo 向同一管理员重试，避免继续触发 QQ 限流；
- 后台角色分为 **管理员（admin）** 和 **录入员（clerk）**：管理员邮箱登录，管理全部数据；录入员用户名 = 省份代码（如安徽 34），每个省份一个账号，初始密码由管理员创建账号时设置，管理员也可在后台重置录入员密码；录入员只能维护本省任务和本省任务继承，不能管理业务/省份、订阅者、发送日志；- 管理员可在“账号管理”中按省份创建录入员账号（前端调用 Supabase Edge Function `admin-clerk`，由函数携带服务端密钥调用 Auth Admin API 创建/重置/删除登录用户并同步 `app_admins`，不再通过数据库函数直接写 `auth.users` / `auth.identities`）；

## 目录结构

```text
agri_reminder/
  config.py           # 环境变量、上海时区
  timeutil.py         # MM-DD 年度循环、跨年计算
  tasks.py            # 任务视图、紧急/周报分类
  render.py           # 邮件 HTML/文本模板（含订阅验证邮件）
  mailer.py           # QQ 邮箱 SMTP 发信客户端（含限流/无效邮箱错误分类）
  brevo.py            # Brevo API（可选备用通道，429 映射为 RateLimitError 限流即停）
  supabase_client.py  # Supabase REST API
  mailstate.py        # app_meta 中的共享状态：限流停止标记、发信互斥锁、验证邮件日计数
  reminder.py         # 每日提醒主任务（默认 230 封提醒配额并预留 50 封验证额度、分批间隔、限流即停、发送前占位、锁等待重试）
  verification.py     # 待验证新订阅的验证邮件任务（重试上限/冷却、每日验证上限、过期清理）
  monitor.py          # 提醒与验证邮件心跳监控（异常时优先 QQ 邮箱通知管理员，必要时切换 Brevo 备用）
  build_site.py       # 生成 docs 静态文件
  publish_pages.py    # 通过 GitHub API 发布到 zyp101.github.io
supabase/
  init_current.sql    # 唯一现行初始化/结构收敛脚本（幂等，可重复执行）
  functions/
    admin-clerk/
      index.ts        # Edge Function：校验管理员身份后调用 Auth Admin API 创建/重置/删除录入员账号
  archive/            # 已归档的历史迁移/种子，仅作记录，标注“不要重跑”
web/
  index.html          # 展示 + 分省订阅（无有效任务库时禁用订阅按钮）
  admin.html          # 管理后台
  unsubscribe.html    # 取消订阅页（点击确认后仅退订本业务）
  verify.html         # 新订阅邮箱验证页
docs/                 # 构建产物（首页/后台/退订/验证 + config.js + data.json + data.js）
data/seed_anhui.json  # 无 Supabase 配置时的本地预览兜底
tests/test_core.py    # 日期、提醒分类、渲染测试
tests/test_mailer_and_pacing.py # QQ SMTP 错误分类、分批间隔、限流即停、发送占位、mailstate 锁/停止标记/计数测试
```

## 一、Supabase 初始化（只做一次）

1. 新建一个 Supabase 项目（免费版即可）。
2. 打开 SQL Editor，只执行当前唯一的初始化/结构收敛脚本：
   - `supabase/init_current.sql`（幂等，会创建全部表、索引、约束、RLS、RPC、触发器和省份/业务字典；已有项目也可重复执行以对齐结构）
   - **不要重跑** `supabase/archive/` 下的历史迁移；这些文件已归档并标注“不要重跑”。
3. 在 Authentication → Users 中创建 **管理员** 账号（邮箱 + 密码）；勾选 **Auto Confirm User**，并在 Authentication → Sign In / Up 中关闭公开注册。
4. 在 SQL Editor 中把管理员邮箱写入 `app_admins`（默认角色 admin）：

```sql
insert into public.app_admins(email, role) values ('你的管理员邮箱@example.com', 'admin');
```

**推荐**：管理员登录后台 → “账号管理” → 选择省份 → 设置初始密码 → “创建录入员账号”。用户名自动使用该省行政区划代码（如安徽 34、兵团 66）；创建后录入员直接输入省份代码作为用户名登录，首次登录后可在“修改密码”中改密；管理员也可在“重置录入员密码”中为录入员设置新密码，重置后该录入员旧登录令牌立即失效。

规则：
- 每个省份最多一个录入员账号；已创建过的省份在列表中标记“已创建”，不能重复创建；
- 初始密码由管理员创建时设置（8–72 位，不能使用 123456、12345678 等常见弱密码）；系统不再使用固定默认密码；
- 录入员只能新增、修改、停用、删除本省任务库和本省任务继承关系；可查看其他省份任务用于选择继承来源，但数据库 RLS 会拒绝写入其他省份；
- 录入员不能管理业务、省份、订阅者、发送记录和账号管理；
- 录入员账号的登录邮箱由系统内部映射为 `clerk<省代码>@zyp101.github.io`，仅用于 Supabase 登录，不对外发送邮件；
- 管理员可在“账号管理”列表中重置录入员密码或删除录入员账号；删除只清理登录账号和 `app_admins` 记录，不会删除该省任务数据，删除后该省份可重新创建录入员账号。管理员账号不可在页面删除。

5. 在 Project Settings → API 中记录：
   - `Project URL` → `SUPABASE_URL`
   - `anon public` key → `SUPABASE_ANON_KEY`
   - `service_role` key → `SUPABASE_SERVICE_ROLE_KEY`（只放 GitHub Actions Secrets，绝不能放进网页）

安全说明：

- 匿名访问只能读取启用的省份、业务和任务；
- 订阅者邮箱只有管理员（admin）可读；录入员（clerk）不可读订阅者和发送日志；
- 录入员可以查看全部任务，但只能新增/修改/删除本省任务和本省任务继承关系；不能新增/修改业务与省份；
- 管理后台登录后必须在 `app_admins` 中且角色有效；
- 新订阅提交后状态为 `pending`，不暴露邮箱是否已订阅；系统发送验证邮件，用户打开验证页面并点击“确认验证订阅”后由 `confirm_task_reminder` 置为 `active`，未验证邮箱不会收到提醒；
- 订阅 RPC 内置限流：同一邮箱每小时最多 3 次、同一 IP 每小时最多 20 次；
- 每封提醒邮件底部附带随机 UUID 取消订阅链接；打开退订页后需点击“确认取消订阅”，仅取消该业务订阅，其他业务订阅保留。

### 账号管理 Edge Function（`admin-clerk`）

- 源码位于 `supabase/functions/admin-clerk/index.ts`，项目 `xutakfxugdbdubtcancc` 已部署；函数名必须保持 `admin-clerk`，前端后台“账号管理”通过 `/functions/v1/admin-clerk` 调用。
- 函数首先校验调用者登录凭证，并确认其在 `app_admins` 中为管理员；随后使用 Supabase 自动注入的服务端环境变量调用 Auth Admin API，不向前端暴露 `service_role` 密钥。
- 历史 SQL 函数 `admin_create_clerk`、`admin_reset_clerk_password`、`admin_delete_clerk` 已从现行初始化脚本中移除（`drop function if exists`），录入员账号统一通过 `admin-clerk` Edge Function 维护，请勿重新创建或授权旧函数。
- 后续修改函数源码后重新部署：`supabase functions deploy admin-clerk --project-ref xutakfxugdbdubtcancc`（本机需先登录 Supabase CLI 或设置 `SUPABASE_ACCESS_TOKEN`）。

## 二、QQ 邮箱 SMTP 配置（默认发信通道）

1. 登录 QQ 邮箱 → 设置 → 账户 → 开启“POP3/SMTP 服务”，生成 16 位授权码；
2. 在 GitHub 公开仓库 `zyp101/agri-survey-reminder` 的 Settings → Secrets and variables → Actions 中添加：
   - `QQ_SMTP_USER`：完整 QQ 邮箱地址，例如 `1207057459@qq.com`；
   - `QQ_SMTP_PASS`：QQ 邮箱 SMTP 授权码（不是 QQ 登录密码）；
3. 工作流默认使用 `smtp.qq.com:465`（SSL），每 15 封为一批、批次间隔 180 秒，每日总上限 280 封（提醒 230 封 + 验证预留 50 封）；这些参数可在工作流 env 或本地 `.env` 中调整；
4. 遇到 `550 Sender frequency limited`、`550 IP frequency limited` 等限流/群发拒绝错误时，程序会立即写入当天停止标记并停止当天全部自动发送（提醒和验证邮件都不再尝试），不连续重试，其余顺延到次日；如确需当天强制重发，可在 GitHub Actions 手动运行 `Daily Survey Reminder` 并勾选 `force`（会清除当天停止标记）；
5. 如需手动把提醒/验证邮件切换到 Brevo，需设置 `EMAIL_PROVIDER=brevo`、配置 `BREVO_*` 并调整对应工作流环境变量；默认不启用，当前 Brevo 仅在监控告警中作为 QQ 失败/限流时的兜底通道。

> 不建议在 GitHub Actions 中长期使用 Gmail 个人邮箱作为发件人：免费个人邮箱存在动态频率限制和账号风控，且从云端出口 IP 发信更容易被限流。QQ 邮箱当前按小批量 + 间隔策略运行，但单个 QQ 个人邮箱的日发送量和频率仍受腾讯规则约束；如后续订阅规模明显增长，建议改用自有域名 + 事务邮件服务。

## 三、环境变量

本地可复制 `.env.example` 为 `.env` 并填写；线上把这些配置到 GitHub 公开仓库 `zyp101/agri-survey-reminder` 的 Settings → Secrets and variables → Actions 中。

> 代码仓库为公开仓库（私有仓库 Actions 受账单限制），仓库中不保存任何密钥，所有密钥只放在 Actions Secrets；`.env` 已被 `.gitignore` 忽略。

必需（默认 QQ SMTP 通道）：

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`（提醒任务和站点构建用）
- `SUPABASE_ANON_KEY`（构建 `docs/config.js` 用）
- `QQ_SMTP_USER`（QQ 邮箱地址，工作流中映射为 `SMTP_USER`）
- `QQ_SMTP_PASS`（QQ 邮箱 SMTP 授权码，工作流中映射为 `SMTP_PASS`）
- `GH_PAGES_TOKEN`（Fine-grained PAT，仅授权 `zyp101/zyp101.github.io` 的 Contents: Read and write）

可选：

- `EMAIL_PROVIDER`：`qq_smtp`（默认）或 `brevo`
- `SMTP_HOST`（默认 `smtp.qq.com`）、`SMTP_PORT`（默认 `465`）、`SMTP_USE_SSL`（默认端口 465 启用）
- `SMTP_SENDER_NAME`、`SMTP_REPLY_TO`
- `SMTP_BATCH_SIZE`（默认 `15`，范围 1–100）、`SMTP_BATCH_INTERVAL_SECONDS`（默认 `180`，范围 0–3600）
- `MAX_DAILY_EMAILS`（默认 `280`，上限 `300`）
- `MAX_REMINDER_EMAILS_PER_DAY`（默认 `230`，提醒每日上限；预留 `MAX_DAILY_EMAILS - MAX_REMINDER_EMAILS_PER_DAY` 给验证邮件）
- `REMINDER_LOCK_WAIT_SECONDS`（默认 `600`）；`REMINDER_LOCK_POLL_SECONDS`（默认 `10`）
- `REMINDER_DEADLINE_MODE`：保留兼容（`city_first` / `province_first`）；展示和提醒统一同时计算市县、省级两个截止节点，取最近的下一次到期日，市县已过而省级未到时继续按省级节点提醒
- `MAX_VERIFICATION_EMAILS_PER_DAY`（默认 `50`）；`VERIFY_MAX_ATTEMPTS`（默认 `5`）；`VERIFY_RETRY_COOLDOWN_MINUTES`（默认 `15`）
- `MONITOR_VERIFICATION_STALE_MINUTES`（默认 `30`）；`MONITOR_VERIFICATION_BACKLOG_MINUTES`（默认 `15`）
- `HEALTHCHECK_PING_URL`：可选，提醒任务的 Healthchecks.io 等外部心跳 ping URL（当前 GitHub Secret 已配置，作为项目内自动监控之外的第二重告警）
- `HEALTHCHECK_VERIFY_PING_URL`：可选，验证任务的独立 Healthchecks.io ping URL（未配置时仅依赖内部监控）
- `PAGES_REPO`（默认 `zyp101/zyp101.github.io`）、`PAGES_BRANCH`（默认 `main`）
- 可选 Brevo 备用通道：`BREVO_API_KEY`、`BREVO_SENDER_EMAIL`、`BREVO_SENDER_NAME`、`BREVO_REPLY_TO`（仅在 `EMAIL_PROVIDER=brevo` 时使用）

## 四、本地验证

```powershell
# 安装依赖
py -3 -m pip install -r requirements.txt

# 单元测试（不需要 Supabase）
py -3 -m unittest discover -s tests -v

# 用种子 JSON 生成本地预览 docs（无 Supabase 环境变量时）
py -3 -m agri_reminder.build_site

# 直接用浏览器打开 docs/index.html 即可查看本地预览

# 有 Supabase 环境变量时，先试算不发送
py -3 -m agri_reminder.reminder --dry-run

# 只检查心跳是否正常（不发告警邮件、不写去重记录）
py -3 -m agri_reminder.monitor --dry-run
```

`--dry-run` 会读取 Supabase、计算当天候选邮件并打印摘要，但不调用 QQ SMTP/Brevo、不写 `send_log`；用于正式发信前的最后检查。

## 五、GitHub Actions + cron-job.org 配置

代码放在独立公开仓库 `zyp101/agri-survey-reminder`，与“农情观察”等其他项目完全分开。

仓库内 `.github/workflows/daily-reminder.yml`（提醒主任务）、`.github/workflows/verify-mailer.yml`（订阅验证邮件）和 `.github/workflows/monitor-heartbeat.yml`（心跳监控）：

- 提醒主任务保留 `workflow_dispatch`（手动/外部触发），GitHub schedule 每日 **07:30、09:00（北京时间）** 仅作兜底；cron-job.org 在 07:00 触发一次；因实测本仓库 GitHub schedule 经常延迟或长时间不触发，若需要真正的 07:30/09:00 补发，请在 cron-job.org 增设对应触发任务；
- 验证邮件工作流由 cron-job.org 每 5 分钟触发 `verify-mailer.yml/dispatches`，处理待验证订阅（已验证重试次数未达上限、不在冷却期、未过期的记录）；GitHub schedule 每 5 分钟仅作兜底且不可靠；工作流超时 30 分钟，足以容纳验证邮件每批 15 封、间隔 180 秒的节奏；
- 监控工作流由 cron-job.org 每 30 分钟调用一次；GitHub schedule 每小时 45 分仅作兜底（重复检查是幂等的），避免与主触发重复排队；
- 执行 `python -m agri_reminder.reminder`；
- 发送后刷新 GitHub Pages 快照（`if: always()`，即使个别邮件发送失败仍会尝试更新快照）；
- 每次发送（含无候选/空跑）都会把摘要写入 `app_meta.last_reminder_run`，管理后台顶部显示“上次提醒运行”，超过 22 小时未更新会标红；
- 项目自带自动监控：cron-job.org 每 30 分钟（北京时间每小时 00、30 分）调用 `monitor-heartbeat.yml/dispatches`，GitHub schedule 每小时 45 分兜底运行 `python -m agri_reminder.monitor`，读取心跳；若从未运行、超过 22 小时未更新（北京时间 09:30 前仅当超过 26 小时才告警，避免在当天 07:00 提醒尚未运行前误报）、上次有发送失败/日志失败/状态更新失败/被发信锁跳过、触发限流或达到每日上限产生延后，会自动通过 QQ 邮箱向 `app_admins` 中所有管理员邮箱发送告警（同一天同一类异常只发一次，不占用订阅者额度）。另配置 Healthchecks.io 外部心跳监控：提醒工作流每天运行成功会 ping 一次，超过 4 小时宽限期未收到 ping 自动邮件告警管理员；内部监控与 Healthchecks 外部监控互为补充。展示页任务库缓存采用 1 分钟有效期 + 后台静默刷新，刷新失败保留旧数据并自动重试。
- 提醒工作流超时设为 180 分钟，以容纳默认“每批 15 封、批次间隔 180 秒”的发送节奏；如果调大间隔或批量，请同步确认超时时间足够。

在 GitHub 仓库配置 Secrets 后，用 cron-job.org 建以下任务（时区均选 Asia/Shanghai）：

- 提醒主任务：每天 07:00，调用
  `https://api.github.com/repos/zyp101/agri-survey-reminder/actions/workflows/daily-reminder.yml/dispatches`
- 验证邮件检查：每 5 分钟，调用
  `https://api.github.com/repos/zyp101/agri-survey-reminder/actions/workflows/verify-mailer.yml/dispatches`
- 心跳监控：每 30 分钟（每小时 00 分、30 分，北京时间），调用
  `https://api.github.com/repos/zyp101/agri-survey-reminder/actions/workflows/monitor-heartbeat.yml/dispatches`
  （原每天 09:30 的任务已改为每 30 分钟；原 12:30 的重复任务已停用，GitHub schedule 每小时 45 分仅作兜底）
- 可选补发：每天 07:30、09:00 调用同一个 `daily-reminder.yml/dispatches`（任务内部会跳过已发送用户，重复触发幂等）

所有任务统一配置：

- Method：`POST`
- Headers：`Authorization: Bearer <Fine-grained PAT>`、`Accept: application/vnd.github+json`
- Body：`{"ref":"main"}`

安全设置补充：
- 管理员/录入员在后台修改或重置密码后，数据库会记录 `credentials_changed_at` 并删除旧会话；旧 access token 因 `iat` 早于该时间会被鉴权函数立即拒绝，不必等 JWT 过期。本人在后台修改密码成功后，页面会直接退出登录并要求用新密码重新登录，不再自动续登。
- 项目在数据库鉴权层把 access token 最长可用窗口限制为 15 分钟（`iat` 超过 900 秒即拒绝）；管理后台会在 12 分钟时自动使用 refresh token 续期，无需频繁重新登录。
- Supabase 控制台 Authentication → Sessions → Access Token expiry time 已设为 900 秒，签发层与数据库层一致；新登录或续期得到的 token 有效期为 15 分钟。

Token 权限要求：

- cron-job.org 使用的 Token：Fine-grained PAT，仅限 `zyp101/agri-survey-reminder`，权限仅 `Actions: Read and write`；
- `GH_PAGES_TOKEN`：Fine-grained PAT，仅限 `zyp101/zyp101.github.io`，权限仅 `Contents: Read and write`；
- 不要使用带 `repo + workflow` 全范围权限的 Classic Token；建议设置到期时间并定期轮换。

说明：

- 代码内部统一用 `Asia/Shanghai` 计算日期；
- `publish_pages.py` 通过 GitHub Git Data API 把变化的文件合并为一次 commit 原子发布到 `zyp101/zyp101.github.io`，不需要把 token 拼进 git 地址。

## 六、管理后台使用

- 访问 `https://zyp101.github.io/admin.html`；
- 用 Supabase Auth 邮箱/密码登录，登录后按角色显示功能：
  - **管理员（admin）**：业务、省份、任务库、任务继承、订阅者、发送记录、账号管理、修改密码；
  - **录入员（clerk）**：用户名 = 省份代码（如 34），初始密码由管理员创建账号时设置；只能维护本省任务库与本省任务继承、修改密码；业务和省份只读（用于任务选择），看不到订阅者、发送记录和账号管理；
- **调查业务**：管理员新增/编辑/启停/删除调查业务（如农业调查、农村调查）；
- **省份管理**：管理员维护全部省份及新疆生产建设兵团，启用/停用/删除；停用业务或省份前会提示受影响的有效订阅者数量；列表“序号”显示行政区划代码前两位（如安徽省 34、新疆生产建设兵团 66），点击“序号”表头可切换升序/降序；已创建录入员账号的省份禁止修改行政区划代码（避免录入员登录用户名与省份代码不一致），如需修改须先删除该省录入员账号；
- **任务库继承**：本省自有任务全部停用时自动显示继承来源任务，继承任务支持直接编辑、启用/停用或删除，首次操作会先在数据库事务中复制为本省独立任务库再解除继承；继承来源省份、业务均须为启用状态，停用的中间来源不会继续向上继承；
- **任务库**：先选择省份和业务；有启用中的自有任务时显示并可编辑；无自有任务但配置了继承时，直接显示继承来的任务，可直接在本省编辑、启用/停用或删除（首次操作会复制为本省独立任务库并解除继承关系，不影响来源省）；本省自有任务全部停用但有有效继承时，列表会同时显示“本省停用任务（可操作）”与“当前继承生效任务（只读）”；新建任务自动生成排序号；
- **任务继承**：目标省份 + 目标业务只能继承另一个省份的同一业务（来源业务固定同目标业务），不能继承自己，也不能形成循环继承；下方列表显示已有继承关系，可按目标省份、目标业务及“被继承省份 / 业务”搜索筛选、编辑或删除；来源省外键为删除限制（RESTRICT），被其他省份继承的省份不能直接删除；
- **订阅者**：管理员查看全部订阅状态（含业务列、失败次数、最近发送时间、验证邮件是否已发/发送失败次数/过期等），可按状态筛选，支持删除订阅记录；`pending` 表示待邮箱验证，`active` 表示订阅生效，`bounced` 表示连续失败已暂停；
- **发送记录**：管理员查看最近发送日志（含业务列）；
- **账号管理**：管理员按省份创建录入员并设置初始密码，可重置录入员密码或删除录入员账号；账号列表显示“已锁定（需重置密码）”状态，重置密码后自动解锁；
- **修改密码**：登录后点击顶部“修改密码”（录入员忘记密码可由管理员在“账号管理”中重置）。

订阅流程：

- 用户在首页先选择业务和省份，再提交邮箱；业务和省份下拉框保持联动；没有有效任务库的省/业务组合会置灰订阅按钮并提示“该业务暂未配置任务”；
- 提交后状态为 `pending`，需前往邮箱验证：打开验证链接后在页面点击“确认验证订阅”按钮，成功后才变为 `active` 并开始接收提醒；
- 同一邮箱可按业务分别订阅；再次提交可更换省份（更换省份也需重新验证，验证前保留原订阅状态）；
- 每封提醒邮件底部都带“取消订阅”链接，打开页面并点击“确认取消订阅”后仅退订该业务，页面提示“已取消该业务订阅，其他业务订阅仍保留”；
- 管理后台看到的 `pending` 表示待验证，`active` 表示订阅生效，`unsubscribed` 表示已取消订阅，`bounced` 表示连续失败已暂停发送。

## 七、GitHub 安全设置

建议并在仓库中启用：

- Secret Scanning 与 Push Protection；
- Dependabot alerts；
- 主分支保护，禁止强制推送和删除；
- 仓库 Settings → Actions → General 保持允许 GitHub Actions，权限默认只读。

## 八、初始数据

`supabase/init_current.sql` 只创建结构和省份/业务字典；安徽省农业调查/农村调查任务数据在数据库中在线维护。历史任务种子 `supabase/archive/seed_anhui.sql` 仅作记录，不要重跑。