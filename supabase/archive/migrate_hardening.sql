-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 农业调查任务提醒 - 安全加固迁移（可重复执行）
-- 注意：其中的“双重确认”逻辑已由 migrate_direct_subscribe.sql 覆盖为“提交即生效”；
-- 本文件保留限流表与历史确认函数，执行顺序应放在 migrate_direct_subscribe.sql 之前。
-- 2. 增加订阅频率限制：同一邮箱每小时最多 3 次，同一 IP 每小时最多 20 次
-- 3. 通过 Supabase Vault 读取 Brevo API Key，用 pg_net 发送确认邮件

create extension if not exists pg_net with schema extensions;

-- ============================================================
-- 1. subscribers 表补充字段
-- ============================================================
alter table public.subscribers
  add column if not exists pending_province_id bigint references public.provinces(id) on delete set null;
alter table public.subscribers add column if not exists confirm_token uuid;
alter table public.subscribers add column if not exists confirm_expires_at timestamptz;
alter table public.subscribers add column if not exists confirmed_at timestamptz;
alter table public.subscribers add column if not exists last_subscribe_at timestamptz;

alter table public.subscribers drop constraint if exists subscribers_status_check;
alter table public.subscribers
  add constraint subscribers_status_check
  check (status in ('pending', 'active', 'unsubscribed'));

-- 迁移前已生效的老订阅视为已确认，避免中断提醒
update public.subscribers
set confirmed_at = coalesce(confirmed_at, created_at)
where status = 'active' and confirmed_at is null;

create unique index if not exists idx_subscribers_confirm_token
  on public.subscribers (confirm_token)
  where confirm_token is not null;

-- ============================================================
-- 2. 订阅请求限流表（仅 security definer 函数使用）
-- ============================================================
create table if not exists public.subscribe_rate_events (
  id bigserial primary key,
  email_hash text not null,
  ip_hash text not null default '',
  created_at timestamptz not null default now()
);

alter table public.subscribe_rate_events enable row level security;
revoke all on table public.subscribe_rate_events from anon, authenticated;
grant all on table public.subscribe_rate_events to service_role;
grant usage, select on sequence public.subscribe_rate_events_id_seq to service_role;

create index if not exists idx_subscribe_rate_email_time
  on public.subscribe_rate_events (email_hash, created_at);
create index if not exists idx_subscribe_rate_ip_time
  on public.subscribe_rate_events (ip_hash, created_at);
create index if not exists idx_subscribe_rate_created
  on public.subscribe_rate_events (created_at);

-- ============================================================
-- 3. 历史确认订阅 RPC 已移除
-- ============================================================
-- 订阅确认逻辑已废弃；最终“提交即生效”的 subscribe_task_reminder 由 migrate_direct_subscribe.sql 统一创建。
-- 本文件只保留 subscribers 字段与限流表，不再重定义订阅函数或确认邮件函数。

notify pgrst, 'reload schema';
