-- 农业调查任务提醒 - Supabase PostgreSQL 数据库结构
-- 在 Supabase SQL Editor 中依次执行本文件、seed_anhui.sql、migrate_hardening.sql、migrate_survey_types.sql、migrate_task_inheritance.sql、migrate_inheritance_same_business.sql、migrate_direct_subscribe.sql
-- 说明：所有日期只存 MM-DD，按年循环计算；不依赖 Excel。
-- 安全加固（双重确认订阅、限流、确认邮件）见 migrate_hardening.sql，会覆盖本文件中的订阅 RPC。
-- 调查业务（农业调查/农村调查）、全部省份兵团见 migrate_survey_types.sql；单主任务库与任务继承见 migrate_task_inheritance.sql；同业务跨省继承约束见 migrate_inheritance_same_business.sql；订阅提交即生效见 migrate_direct_subscribe.sql。

create extension if not exists pgcrypto;

-- ============================================================
-- 1. 表结构
-- ============================================================

create table if not exists public.provinces (
  id bigserial primary key,
  name text not null unique,
  code text unique,
  active boolean not null default true,
  sort_order integer not null default 100,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.tasks (
  id bigserial primary key,
  table_no text not null default '',
  name text not null,
  content text not null default '',
  period text not null default '',
  table_type text not null default '',
  unit text not null default '',
  exempt boolean not null default false,
  default_city_md text,
  default_province_md text,
  sort_order integer not null default 100,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint tasks_default_city_md_check
    check (default_city_md is null or default_city_md ~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'),
  constraint tasks_default_province_md_check
    check (default_province_md is null or default_province_md ~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$')
);

create table if not exists public.province_schedules (
  province_id bigint not null references public.provinces(id) on delete cascade,
  task_id bigint not null references public.tasks(id) on delete cascade,
  city_md text,
  province_md text,
  exempt_override boolean,
  note text not null default '',
  updated_at timestamptz not null default now(),
  primary key (province_id, task_id),
  constraint province_schedules_city_md_check
    check (city_md is null or city_md ~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'),
  constraint province_schedules_province_md_check
    check (province_md is null or province_md ~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$')
);

create table if not exists public.subscribers (
  id bigserial primary key,
  email text not null unique,
  province_id bigint not null references public.provinces(id) on delete restrict,
  status text not null default 'active'
    check (status in ('active', 'unsubscribed')),
  unsubscribe_token uuid not null default gen_random_uuid(),
  digest_weekday smallint not null default 1
    check (digest_weekday between 1 and 7),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unsubscribed_at timestamptz,
  constraint subscribers_email_lower_check check (email = lower(email))
);

create table if not exists public.send_log (
  id bigserial primary key,
  send_date date not null,
  subscriber_id bigint not null references public.subscribers(id) on delete cascade,
  email text not null,
  province_id bigint,
  kind text not null check (kind in ('urgent', 'weekly', 'urgent_weekly')),
  status text not null check (status in ('sent', 'failed')),
  message_id text,
  error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (send_date, subscriber_id)
);

create table if not exists public.app_admins (
  email text primary key
);

-- 登录用户中只有 app_admins 里的邮箱才是管理员
create or replace function public.is_admin()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1
    from public.app_admins a
    where lower(a.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
  );
$$;

revoke all on function public.is_admin() from public;
grant execute on function public.is_admin() to authenticated;

-- ============================================================
-- 2. updated_at 自动更新时间
-- ============================================================

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists provinces_set_updated_at on public.provinces;
create trigger provinces_set_updated_at
  before update on public.provinces
  for each row execute function public.set_updated_at();

drop trigger if exists tasks_set_updated_at on public.tasks;
create trigger tasks_set_updated_at
  before update on public.tasks
  for each row execute function public.set_updated_at();

drop trigger if exists province_schedules_set_updated_at on public.province_schedules;
create trigger province_schedules_set_updated_at
  before update on public.province_schedules
  for each row execute function public.set_updated_at();

drop trigger if exists subscribers_set_updated_at on public.subscribers;
create trigger subscribers_set_updated_at
  before update on public.subscribers
  for each row execute function public.set_updated_at();

drop trigger if exists send_log_set_updated_at on public.send_log;
create trigger send_log_set_updated_at
  before update on public.send_log
  for each row execute function public.set_updated_at();

-- ============================================================
-- 3. RLS 行级权限
-- ============================================================

alter table public.provinces enable row level security;
alter table public.tasks enable row level security;
alter table public.province_schedules enable row level security;
alter table public.subscribers enable row level security;
alter table public.send_log enable row level security;
alter table public.app_admins enable row level security;

-- 省份：公开读启用省份；管理员全部权限
drop policy if exists "public read active provinces" on public.provinces;
create policy "public read active provinces"
  on public.provinces for select
  to anon
  using (active = true);

drop policy if exists "admin manage provinces" on public.provinces;
create policy "admin manage provinces"
  on public.provinces for all
  to authenticated
  using (public.is_admin())
  with check (public.is_admin());

-- 任务：公开读启用任务；管理员全部权限
drop policy if exists "public read active tasks" on public.tasks;
create policy "public read active tasks"
  on public.tasks for select
  to anon
  using (active = true);

drop policy if exists "admin manage tasks" on public.tasks;
create policy "admin manage tasks"
  on public.tasks for all
  to authenticated
  using (public.is_admin())
  with check (public.is_admin());

-- 分省时间：公开可读；管理员全部权限
drop policy if exists "public read province schedules" on public.province_schedules;
create policy "public read province schedules"
  on public.province_schedules for select
  to anon
  using (true);

drop policy if exists "admin manage province schedules" on public.province_schedules;
create policy "admin manage province schedules"
  on public.province_schedules for all
  to authenticated
  using (public.is_admin())
  with check (public.is_admin());

-- 订阅者：仅管理员可读；匿名写入只通过下方 RPC
drop policy if exists "admin manage subscribers" on public.subscribers;
create policy "admin manage subscribers"
  on public.subscribers for all
  to authenticated
  using (public.is_admin())
  with check (public.is_admin());

-- 发送日志：仅管理员可读；服务端提醒脚本使用 service_role 写入
drop policy if exists "admin read send log" on public.send_log;
create policy "admin read send log"
  on public.send_log for select
  to authenticated
  using (public.is_admin());

-- app_admins 不开放任何 API 访问（仅 security definer 函数读取）

-- 表授权
grant usage on schema public to anon, authenticated, service_role;
grant select on public.provinces, public.tasks, public.province_schedules to anon, authenticated;
grant select, insert, update, delete on public.provinces, public.tasks, public.province_schedules, public.subscribers, public.send_log to authenticated;
-- service_role 供服务端提醒脚本使用：绕过 RLS 但仍需要表级授权
grant all on all tables in schema public to service_role;
grant all on all sequences in schema public to service_role;
grant usage, select on all sequences in schema public to authenticated;

-- ============================================================
-- 4. 订阅 / 退订 RPC（匿名可调用，security definer）
-- ============================================================

create or replace function public.subscribe_task_reminder(
  p_email text,
  p_province_id bigint,
  p_honeypot text default ''
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_email text := lower(trim(coalesce(p_email, '')));
  v_weekday smallint;
  v_id bigint;
begin
  -- 蜜罐字段：机器人填写后直接拒绝
  if coalesce(trim(p_honeypot), '') <> '' then
    raise exception '订阅请求无效';
  end if;

  if v_email !~ '^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$' then
    raise exception '邮箱格式不正确';
  end if;

  if not exists (
    select 1 from public.provinces
    where id = p_province_id and active = true
  ) then
    raise exception '所选省份不存在或未启用';
  end if;

  -- 按邮箱哈希稳定分配周报日：1=周一 ... 7=周日
  v_weekday := ((abs(hashtext(v_email)) % 7) + 1)::smallint;

  insert into public.subscribers (
    email, province_id, status, unsubscribe_token, digest_weekday, unsubscribed_at
  )
  values (
    v_email, p_province_id, 'active', gen_random_uuid(), v_weekday, null
  )
  on conflict (email) do update set
    province_id = excluded.province_id,
    status = 'active',
    unsubscribe_token = gen_random_uuid(),
    digest_weekday = excluded.digest_weekday,
    unsubscribed_at = null,
    updated_at = now()
  returning id into v_id;

  return jsonb_build_object('ok', true, 'subscriber_id', v_id);
end;
$$;

revoke all on function public.subscribe_task_reminder(text, bigint, text) from public;
grant execute on function public.subscribe_task_reminder(text, bigint, text) to anon, authenticated;

create or replace function public.unsubscribe_by_token(p_token uuid)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_count integer;
begin
  update public.subscribers
  set status = 'unsubscribed',
      unsubscribed_at = coalesce(unsubscribed_at, now()),
      updated_at = now()
  where unsubscribe_token = p_token;

  get diagnostics v_count = row_count;
  return jsonb_build_object('ok', v_count > 0);
end;
$$;

revoke all on function public.unsubscribe_by_token(uuid) from public;
grant execute on function public.unsubscribe_by_token(uuid) to anon, authenticated;

-- ============================================================
-- 5. 常用索引
-- ============================================================

create index if not exists idx_subscribers_status_province
  on public.subscribers (status, province_id);
create index if not exists idx_send_log_date_status
  on public.send_log (send_date, status);
create index if not exists idx_province_schedules_province
  on public.province_schedules (province_id);