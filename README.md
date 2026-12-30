# 统计调查任务提醒（GitHub Pages + Supabase + GitHub Actions + QQ 邮箱 SMTP）

公网展示与邮件提醒系统，完全使用免费额度：

- **GitHub Pages**：任务展示页、管理员后台、退订页；
- **Supabase**：PostgreSQL 数据库、管理员登录与 RLS 权限；
- **GitHub Actions**：独立公开代码仓库 `zyp101/agri-survey-reminder` 中的提醒工作流，由 cron-job.org 每天北京时间 07:00 触发；
- **QQ 邮箱 SMTP**：通过 QQ 邮箱授权码直发，默认每批 15 封、批次间隔 180 秒，每日上限 200 封；遇到 `550 Sender frequency limited`、`550 IP frequency limited` 等限流错误立即停止当天剩余发送，不连续重试；`BREVO_*` 保留作为可选备用通道（设置 `EMAIL_PROVIDER=brevo` 时启用）。

发送规则：

- 系统默认保留一套主任务库：**安徽省 · 农业调查**（初始 66 条任务）；
- 任务库可按“省份 + 业务”切换维护；某个组合有启用中的自有任务时优先使用本库，否则按“同业务跨省继承”查找来源任务库；
- “任务继承”只允许某省 A 业务继承另一个省的 A 业务（不能继承自己），例如江苏省农业调查继承安徽省农业调查；系统支持多级继承并自动防循环；
- 在任务库选择已被继承的省份和业务时，可直接看到继承来的任务；首次在本省编辑、启用/停用或删除时，系统会把继承任务复制为本省独立任务库并解除该条继承关系（不影响来源省），之后可像自有任务一样维护；
- 不维护分省时间覆盖，展示和提醒统一使用任务库中的默认时间；
- 7 天内到期的任务：**每日提醒**；
- 8–90 天内到期的任务：**每周汇总一次**（按邮箱哈希分配到周一至周日，分摊发送量）；
- 每日发送量硬上限默认 **200 封**（`MAX_DAILY_EMAILS` 可调，最高 300），超过后顺延；同一紧急程度和截止天数下，优先发送给最久未收到邮件的订阅者，避免固定偏向低 ID；
- 默认每 **15 封为一批**，批次之间休息 **180 秒**（可通过 `SMTP_BATCH_SIZE`、`SMTP_BATCH_INTERVAL_SECONDS` 调整）；遇到 QQ 邮箱返回的频率限制错误时立即停止当天剩余发送、不连续重试，已发送记录保留，其余顺延到下一次定时任务；
- 订阅提交后立即生效，不需要邮箱确认；同一邮箱可按业务分别订阅；
- 每封提醒邮件底部都带“取消订阅”链接，同时附带 `List-Unsubscribe` 邮件头；打开页面并点击“确认取消订阅”后才会退订；
- 只向 `status=active` 且已提交订阅的有效订阅者发信；明确无效的收件邮箱（如 550 Invalid User / User not found / Mailbox not found）第一次即标记为 `bounced` 停止重试，其他可恢复的收件人错误连续失败 5 次后标记为 `bounced`；
- 发送失败/达到上限延后/触发限流时，如配置 `HEALTHCHECK_PING_URL`，会向 Healthchecks.io 发送失败心跳（可选，与项目内自动监控并存）；
- 项目自带心跳监控：每天 09:30、12:30 检查提醒是否正常完成，异常时自动通过 QQ 邮箱通知管理员；
- 后台角色分为 **管理员（admin）** 和 **录入员（clerk）**：管理员邮箱登录，管理全部数据；录入员用户名 = 省份代码（如安徽 34），每个省份一个账号，初始密码由管理员创建账号时设置，管理员也可在后台重置录入员密码；录入员只能维护本省任务和本省任务继承，不能管理业务/省份、订阅者、发送日志；管理员可在后台“账号管理”中按省份创建录入员账号（`admin_create_clerk` RPC），无需手工操作 `auth.users`。

## 目录结构

```text
agri_reminder/
  config.py           # 环境变量、上海时区
  timeutil.py         # MM-DD 年度循环、跨年计算
  tasks.py            # 任务视图、紧急/周报分类
  render.py           # 邮件 HTML/文本模板
  mailer.py           # QQ 邮箱 SMTP 发信客户端（含限流/无效邮箱错误分类）
  brevo.py            # Brevo API（可选备用通道）
  supabase_client.py  # Supabase REST API
  reminder.py         # 每日提醒主任务（默认 200 封配额、分批间隔、限流即停）
  monitor.py          # 提醒心跳监控（异常时通过 QQ 邮箱通知管理员）
  build_site.py       # 生成 docs 静态文件
  publish_pages.py    # 通过 GitHub API 发布到 zyp101.github.io
supabase/
  schema.sql             # 表、RLS、基础 RPC
  seed_anhui.sql           # 安徽 66 条任务初始数据
  migrate_hardening.sql    # 限流、历史确认函数（可重复执行）
  migrate_survey_types.sql    # 调查业务、全部省份与兵团迁移（可重复执行）
  migrate_task_inheritance.sql # 单主任务库与任务继承迁移（历史文件；已加初始化标记保护）
  migrate_inheritance_same_business.sql # 同业务跨省继承约束（历史文件；已加初始化标记保护）
  migrate_audit_fixes.sql # 审计整改：app_meta、角色/RLS、订阅状态字段、日期与继承触发器
  migrate_direct_subscribe.sql # 订阅提交即生效（须最后执行；含原子 upsert 与通用返回）
  migrate_account_management.sql # 后台账号管理 RPC：管理员查看/创建/删除录入员，按省份绑定权限（可重复执行）
  migrate_clerk_password_reset.sql # 录入员自定义初始密码与管理员重置密码 RPC（可重复执行）
  migrate_session_revocation.sql # 修改/重置密码后旧 access token 立即失效（可重复执行）
  migrate_drop_province_schedules.sql # 清理已废弃的分省时间覆盖表（可重复执行）
web/
  index.html          # 展示 + 分省订阅
  admin.html          # 管理后台
  unsubscribe.html    # 取消订阅页
docs/                 # 构建产物（首页/后台/退订 + config.js + data.json + data.js）
data/seed_anhui.json  # 无 Supabase 配置时的本地预览兜底
tests/test_core.py    # 日期、提醒分类、渲染测试
tests/test_mailer_and_pacing.py # QQ SMTP 错误分类、分批间隔、限流即停、无效邮箱清理测试
```

## 一、Supabase 初始化（只做一次）

1. 新建一个 Supabase 项目（免费版即可）。
2. 打开 SQL Editor，依次执行：
   - `supabase/schema.sql`
   - `supabase/seed_anhui.sql`
   - `supabase/migrate_hardening.sql`
   - `supabase/migrate_survey_types.sql`（业务类型、32 个省级行政区及兵团）
   - `supabase/migrate_task_inheritance.sql`（主任务库与任务继承表）
   - `supabase/migrate_inheritance_same_business.sql`（清理跨业务继承，统一为同业务跨省继承，并添加数据库约束）
   - `supabase/migrate_audit_fixes.sql`（角色、RLS、订阅状态字段、日期与继承循环校验）
   - `supabase/migrate_direct_subscribe.sql`（订阅改为提交即生效，无需确认）
   - `supabase/migrate_account_management.sql`（后台查看账号、管理员创建/删除录入员账号 RPC）
   - `supabase/migrate_clerk_password_reset.sql`（录入员创建时自定义初始密码、管理员重置密码 RPC，须在账号管理之后执行）
   - `supabase/migrate_session_revocation.sql`（密码修改/重置后旧 access token 立即失效，须在密码重置迁移之后执行）
   - `supabase/migrate_drop_province_schedules.sql`（清理已废弃的 `province_schedules` 表；新库可跳过）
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
- 订阅提交后立即生效，不做邮箱确认，RPC 统一返回 `subscribed`，不暴露邮箱是否已订阅；
- 订阅 RPC 内置限流：同一邮箱每小时最多 3 次、同一 IP 每小时最多 20 次；
- 每封提醒邮件底部附带随机 UUID 取消订阅链接；打开退订页后需点击“确认取消订阅”，随后调用 `unsubscribe_by_token` 完成退订。

## 二、QQ 邮箱 SMTP 配置（默认发信通道）

1. 登录 QQ 邮箱 → 设置 → 账户 → 开启“POP3/SMTP 服务”，生成 16 位授权码；
2. 在 GitHub 公开仓库 `zyp101/agri-survey-reminder` 的 Settings → Secrets and variables → Actions 中添加：
   - `QQ_SMTP_USER`：完整 QQ 邮箱地址，例如 `1207057459@qq.com`；
   - `QQ_SMTP_PASS`：QQ 邮箱 SMTP 授权码（不是 QQ 登录密码）；
3. 工作流默认使用 `smtp.qq.com:465`（SSL），每 15 封为一批、批次间隔 180 秒，每日上限 200 封；这些参数可在工作流 env 或本地 `.env` 中调整；
4. 遇到 `550 Sender frequency limited`、`550 IP frequency limited` 等限流/群发拒绝错误时，程序会立即停止当天剩余发送，不连续重试；下一次定时任务再自动补发未发送的订阅者；
5. 如需临时切换回 Brevo，设置 `EMAIL_PROVIDER=brevo` 并配置原有 `BREVO_*` Secrets 即可；默认不启用 Brevo。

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
- `MAX_DAILY_EMAILS`（默认 `200`，上限 `300`）
- `REMINDER_DEADLINE_MODE`：保留兼容（`city_first` / `province_first`）；展示和提醒统一同时计算市县、省级两个截止节点，取最近的下一次到期日，市县已过而省级未到时继续按省级节点提醒
- `HEALTHCHECK_PING_URL`：可选，Healthchecks.io 等外部心跳监控的 ping URL（不配置不影响项目内自动监控）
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

仓库内 `.github/workflows/daily-reminder.yml`（提醒主任务）和 `.github/workflows/monitor-heartbeat.yml`（心跳监控）：

- 只监听 `workflow_dispatch`（手动/外部触发），不依赖 GitHub 自带的 schedule（自带 cron 可能延迟）；监控工作流额外保留 GitHub schedule 作为兜底（北京时间 09:35、12:35），与 cron-job.org 的 09:30、12:30 触发互补，重复检查是幂等的；
- 执行 `python -m agri_reminder.reminder`；
- 发送后刷新 GitHub Pages 快照（`if: always()`，即使个别邮件发送失败仍会尝试更新快照）；
- 每次发送（含无候选/空跑）都会把摘要写入 `app_meta.last_reminder_run`，管理后台顶部显示“上次提醒运行”，超过 22 小时未更新会标红；
- 项目自带自动监控：`.github/workflows/monitor-heartbeat.yml` 由 cron-job.org 每天北京时间 09:30、12:30 调用 `python -m agri_reminder.monitor`（并有 09:35、12:35 的 GitHub schedule 兜底），读取心跳；若从未运行、超过 22 小时未更新、上次有发送失败/日志失败/状态更新失败、触发限流或达到每日上限产生延后，会自动通过 QQ 邮箱向 `app_admins` 中所有管理员邮箱发送告警（同一天同一类异常只发一次，不占用订阅者额度）。无需注册 Healthchecks.io。
- 提醒工作流超时设为 180 分钟，以容纳默认“每批 15 封、批次间隔 180 秒”的发送节奏；如果调大间隔或批量，请同步确认超时时间足够。

在 GitHub 仓库配置 Secrets 后，用 cron-job.org 建三个每日任务（时区均选 Asia/Shanghai）：

- 提醒主任务：每天 07:00，调用
  `https://api.github.com/repos/zyp101/agri-survey-reminder/actions/workflows/daily-reminder.yml/dispatches`
- 心跳监控（首次检查）：每天 09:30，调用
  `https://api.github.com/repos/zyp101/agri-survey-reminder/actions/workflows/monitor-heartbeat.yml/dispatches`
- 心跳监控（补充检查）：每天 12:30，调用同一个 `monitor-heartbeat.yml/dispatches`

三个任务统一配置：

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
- `publish_pages.py` 通过 GitHub Contents API 发布到 `zyp101/zyp101.github.io`，不需要把 token 拼进 git 地址。

## 六、管理后台使用

- 访问 `https://zyp101.github.io/admin.html`；
- 用 Supabase Auth 邮箱/密码登录，登录后按角色显示功能：
  - **管理员（admin）**：业务、省份、任务库、任务继承、订阅者、发送记录、账号管理、修改密码；
  - **录入员（clerk）**：用户名 = 省份代码（如 34），初始密码由管理员创建账号时设置；只能维护本省任务库与本省任务继承、修改密码；业务和省份只读（用于任务选择），看不到订阅者、发送记录和账号管理；
- **调查业务**：管理员新增/编辑/启停/删除调查业务（如农业调查、农村调查）；
- **省份管理**：管理员维护全部省份及新疆生产建设兵团，启用/停用/删除；停用业务或省份前会提示受影响的有效订阅者数量；列表“序号”显示行政区划代码前两位（如安徽省 34、新疆生产建设兵团 66），点击“序号”表头可切换升序/降序；
- **任务库**：先选择省份和业务；有自有任务时显示并可编辑；无自有任务但配置了继承时，直接显示继承来的任务，可直接在本省编辑、启用/停用或删除（首次操作会复制为本省独立任务库并解除继承关系，不影响来源省）；
- **任务继承**：目标省份 + 目标业务只能继承另一个省份的同一业务（来源业务固定同目标业务），不能继承自己，也不能形成循环继承；下方列表显示已有继承关系，可筛选、编辑或删除；
- **订阅者**：管理员查看全部订阅状态（含业务列、失败次数、最近发送时间），支持删除订阅记录；`bounced` 表示连续失败已暂停；
- **发送记录**：管理员查看最近发送日志（含业务列）；
- **账号管理**：管理员按省份创建录入员并设置初始密码，可重置录入员密码或删除录入员账号；
- **修改密码**：登录后点击顶部“修改密码”（录入员忘记密码可由管理员在“账号管理”中重置）。

订阅流程：

- 用户在首页先选择业务和省份，再提交邮箱；
- 提交后立即生效，无需邮箱确认；
- 同一邮箱可按业务分别订阅；再次提交可更换省份；
- 每封提醒邮件底部都带“取消订阅”链接，打开页面并点击“确认取消订阅”后才会退订；
- 管理后台看到的 `active` 表示订阅生效，`unsubscribed` 表示已取消订阅，`bounced` 表示连续失败已暂停发送。

## 七、GitHub 安全设置

建议并在仓库中启用：

- Secret Scanning 与 Push Protection；
- Dependabot alerts；
- 主分支保护，禁止强制推送和删除；
- 仓库 Settings → Actions → General 保持允许 GitHub Actions，权限默认只读。

## 八、初始数据

`supabase/seed_anhui.sql` 保留作为安徽省 66 条任务的初始种子；日常维护直接通过管理后台写入数据库。