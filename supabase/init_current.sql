-- ============================================================================
-- 统计调查任务提醒 - 唯一的现行初始化 / 结构收敛脚本
-- 适用：全新 Supabase 项目初始化，或已有项目收敛到当前结构（幂等，可重复执行）
-- 说明：
--   1. 旧迁移已归档到 supabase/archive/，仅作历史记录，不要重跑。
--   2. 本脚本只创建结构、RLS、函数与基础业务/省份字典；任务数据在管理后台维护。
--   3. 管理员账号需在 Supabase Authentication 创建邮箱用户后写入 app_admins
--      （role='admin'）；录入员账号由管理员在后台“账号管理”中创建。
-- 用法：Supabase SQL Editor 整段执行，或 psql "$DATABASE_URL" -f supabase/init_current.sql
-- ============================================================================

begin;

create schema if not exists extensions;
create extension if not exists pgcrypto with schema extensions;

-- ============================================================
-- 1. 表结构
-- ============================================================

create table if not exists public.provinces (
  id bigserial primary key,
  name text not null unique,
  code text unique,
  region_code text,
  active boolean not null default true,
  sort_order integer not null default 100,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.survey_types (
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
  province_id bigint not null references public.provinces(id),
  survey_type_id bigint not null references public.survey_types(id)
);

create table if not exists public.task_inheritance (
  province_id bigint not null,
  survey_type_id bigint not null,
  source_province_id bigint not null,
  source_survey_type_id bigint not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (province_id, survey_type_id)
);

create table if not exists public.subscribers (
  id bigserial primary key,
  email text not null,
  province_id bigint not null references public.provinces(id) on delete restrict,
  status text not null default 'active',
  unsubscribe_token uuid not null default gen_random_uuid(),
  digest_weekday smallint not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unsubscribed_at timestamptz,
  pending_province_id bigint references public.provinces(id) on delete set null,
  confirm_token uuid,
  confirm_expires_at timestamptz,
  confirm_email_sent_at timestamptz,
  confirm_send_count integer not null default 0,
  confirm_last_attempt_at timestamptz,
  confirm_last_error text,
  confirmed_at timestamptz,
  last_subscribe_at timestamptz,
  survey_type_id bigint not null references public.survey_types(id),
  last_sent_at timestamptz,
  failure_count integer not null default 0,
  last_error text
);

create table if not exists public.send_log (
  id bigserial primary key,
  send_date date not null,
  subscriber_id bigint not null references public.subscribers(id) on delete cascade,
  email text not null,
  province_id bigint,
  survey_type_id bigint references public.survey_types(id),
  kind text not null,
  status text not null,
  message_id text,
  error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.app_admins (
  email text primary key,
  role text not null default 'admin',
  username text,
  province_id bigint references public.provinces(id) on delete restrict,
  credentials_changed_at timestamptz,
  password_locked boolean not null default false
);

create table if not exists public.app_meta (
  key text primary key,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.subscribe_rate_events (
  id bigserial primary key,
  email_hash text not null,
  ip_hash text not null default '',
  created_at timestamptz not null default now()
);

-- 兼容旧库补列（全新库为 no-op）
alter table public.provinces add column if not exists code text;
alter table public.provinces add column if not exists region_code text;
alter table public.provinces add column if not exists active boolean not null default true;
alter table public.provinces add column if not exists sort_order integer not null default 100;
alter table public.provinces add column if not exists created_at timestamptz not null default now();
alter table public.provinces add column if not exists updated_at timestamptz not null default now();
alter table public.tasks add column if not exists table_no text not null default '';
alter table public.tasks add column if not exists content text not null default '';
alter table public.tasks add column if not exists period text not null default '';
alter table public.tasks add column if not exists table_type text not null default '';
alter table public.tasks add column if not exists unit text not null default '';
alter table public.tasks add column if not exists exempt boolean not null default false;
alter table public.tasks add column if not exists default_city_md text;
alter table public.tasks add column if not exists default_province_md text;
alter table public.tasks add column if not exists sort_order integer not null default 100;
alter table public.tasks add column if not exists active boolean not null default true;
alter table public.tasks add column if not exists created_at timestamptz not null default now();
alter table public.tasks add column if not exists updated_at timestamptz not null default now();
alter table public.subscribers add column if not exists pending_province_id bigint;
alter table public.subscribers add column if not exists confirm_token uuid;
alter table public.subscribers add column if not exists confirm_expires_at timestamptz;
alter table public.subscribers add column if not exists confirm_email_sent_at timestamptz;
alter table public.subscribers add column if not exists confirm_send_count integer not null default 0;
alter table public.subscribers add column if not exists confirm_last_attempt_at timestamptz;
alter table public.subscribers add column if not exists confirm_last_error text;
alter table public.subscribers add column if not exists confirmed_at timestamptz;
alter table public.subscribers add column if not exists last_subscribe_at timestamptz;
alter table public.subscribers add column if not exists survey_type_id bigint;
alter table public.subscribers add column if not exists last_sent_at timestamptz;
alter table public.subscribers add column if not exists failure_count integer not null default 0;
alter table public.subscribers add column if not exists last_error text;
alter table public.send_log add column if not exists survey_type_id bigint;
alter table public.app_admins add column if not exists role text not null default 'admin';
alter table public.app_admins add column if not exists username text;
alter table public.app_admins add column if not exists province_id bigint;
alter table public.app_admins add column if not exists credentials_changed_at timestamptz;
alter table public.app_admins add column if not exists password_locked boolean not null default false;

-- 约束（统一重建，保证旧库收敛到当前约束）
alter table public.tasks drop constraint if exists tasks_default_city_md_check;
alter table public.tasks add constraint tasks_default_city_md_check
  check (default_city_md is null or default_city_md ~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$');
alter table public.tasks drop constraint if exists tasks_default_province_md_check;
alter table public.tasks add constraint tasks_default_province_md_check
  check (default_province_md is null or default_province_md ~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$');
alter table public.tasks drop constraint if exists tasks_province_id_fkey;
alter table public.tasks add constraint tasks_province_id_fkey
  foreign key (province_id) references public.provinces(id);
alter table public.tasks drop constraint if exists tasks_survey_type_id_fkey;
alter table public.tasks add constraint tasks_survey_type_id_fkey
  foreign key (survey_type_id) references public.survey_types(id);

alter table public.provinces drop constraint if exists provinces_region_code_check;
alter table public.provinces add constraint provinces_region_code_check
  check (region_code is null or region_code ~ '^[0-9]{2}$');

alter table public.task_inheritance drop constraint if exists task_inheritance_not_self;
alter table public.task_inheritance add constraint task_inheritance_not_self
  check (province_id <> source_province_id or survey_type_id <> source_survey_type_id);
alter table public.task_inheritance drop constraint if exists task_inheritance_same_business;
alter table public.task_inheritance add constraint task_inheritance_same_business
  check (survey_type_id = source_survey_type_id);
alter table public.task_inheritance drop constraint if exists task_inheritance_province_id_fkey;
alter table public.task_inheritance add constraint task_inheritance_province_id_fkey
  foreign key (province_id) references public.provinces(id) on delete cascade;
alter table public.task_inheritance drop constraint if exists task_inheritance_source_province_id_fkey;
alter table public.task_inheritance add constraint task_inheritance_source_province_id_fkey
  foreign key (source_province_id) references public.provinces(id) on delete restrict;
alter table public.task_inheritance drop constraint if exists task_inheritance_survey_type_id_fkey;
alter table public.task_inheritance add constraint task_inheritance_survey_type_id_fkey
  foreign key (survey_type_id) references public.survey_types(id) on delete cascade;
alter table public.task_inheritance drop constraint if exists task_inheritance_source_survey_type_id_fkey;
alter table public.task_inheritance add constraint task_inheritance_source_survey_type_id_fkey
  foreign key (source_survey_type_id) references public.survey_types(id) on delete cascade;

alter table public.subscribers drop constraint if exists subscribers_status_check;
alter table public.subscribers add constraint subscribers_status_check
  check (status in ('pending', 'active', 'unsubscribed', 'bounced'));
alter table public.subscribers drop constraint if exists subscribers_digest_weekday_check;
alter table public.subscribers add constraint subscribers_digest_weekday_check
  check (digest_weekday between 1 and 7);
alter table public.subscribers drop constraint if exists subscribers_email_lower_check;
alter table public.subscribers add constraint subscribers_email_lower_check
  check (email = lower(email));
alter table public.subscribers drop constraint if exists subscribers_failure_count_check;
alter table public.subscribers add constraint subscribers_failure_count_check
  check (failure_count >= 0);
alter table public.subscribers drop constraint if exists subscribers_province_id_fkey;
alter table public.subscribers add constraint subscribers_province_id_fkey
  foreign key (province_id) references public.provinces(id) on delete restrict;
alter table public.subscribers drop constraint if exists subscribers_pending_province_id_fkey;
alter table public.subscribers add constraint subscribers_pending_province_id_fkey
  foreign key (pending_province_id) references public.provinces(id) on delete set null;
alter table public.subscribers drop constraint if exists subscribers_survey_type_id_fkey;
alter table public.subscribers add constraint subscribers_survey_type_id_fkey
  foreign key (survey_type_id) references public.survey_types(id);

alter table public.send_log drop constraint if exists send_log_kind_check;
alter table public.send_log add constraint send_log_kind_check
  check (kind in ('urgent', 'weekly', 'urgent_weekly'));
alter table public.send_log drop constraint if exists send_log_status_check;
alter table public.send_log add constraint send_log_status_check
  check (status in ('sending', 'sent', 'failed'));
alter table public.send_log drop constraint if exists send_log_subscriber_id_fkey;
alter table public.send_log add constraint send_log_subscriber_id_fkey
  foreign key (subscriber_id) references public.subscribers(id) on delete cascade;
alter table public.send_log drop constraint if exists send_log_survey_type_id_fkey;
alter table public.send_log add constraint send_log_survey_type_id_fkey
  foreign key (survey_type_id) references public.survey_types(id);
alter table public.send_log drop constraint if exists send_log_send_date_subscriber_id_key;
alter table public.send_log add constraint send_log_send_date_subscriber_id_key
  unique (send_date, subscriber_id);

alter table public.app_admins drop constraint if exists app_admins_role_check;
alter table public.app_admins add constraint app_admins_role_check
  check (role in ('admin', 'clerk'));
alter table public.app_admins drop constraint if exists app_admins_province_id_fkey;
alter table public.app_admins add constraint app_admins_province_id_fkey
  foreign key (province_id) references public.provinces(id) on delete restrict;

-- 唯一索引
create unique index if not exists idx_subscribers_email_survey_type
  on public.subscribers (email, survey_type_id);
create unique index if not exists idx_subscribers_confirm_token
  on public.subscribers (confirm_token) where confirm_token is not null;
create unique index if not exists app_admins_clerk_province_key
  on public.app_admins (province_id) where role = 'clerk';
create unique index if not exists app_admins_username_key
  on public.app_admins (lower(username)) where username is not null;
create unique index if not exists idx_provinces_region_code
  on public.provinces (region_code) where region_code is not null;

-- 普通索引
create index if not exists idx_subscribers_status_province
  on public.subscribers (status, province_id);
create index if not exists idx_subscribers_survey_province
  on public.subscribers (survey_type_id, status, province_id);
create index if not exists idx_send_log_date_status
  on public.send_log (send_date, status);
create index if not exists idx_subscribe_rate_created
  on public.subscribe_rate_events (created_at);
create index if not exists idx_subscribe_rate_email_time
  on public.subscribe_rate_events (email_hash, created_at);
create index if not exists idx_subscribe_rate_ip_time
  on public.subscribe_rate_events (ip_hash, created_at);
create index if not exists idx_tasks_province_survey
  on public.tasks (province_id, survey_type_id);
create index if not exists idx_tasks_survey_type
  on public.tasks (survey_type_id);

-- ============================================================
-- 2. 基础函数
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

create or replace function public.set_task_sort_order()
returns trigger
language plpgsql
set search_path = public, pg_temp
as $$
begin
  select coalesce(max(sort_order), 0) + 1
    into new.sort_order
  from public.tasks
  where province_id = new.province_id
    and survey_type_id = new.survey_type_id;
  return new;
end;
$$;

create or replace function public.validate_task_md()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_m integer;
  v_d integer;
  v_max integer;
begin
  if new.default_city_md is not null then
    if new.default_city_md !~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$' then
      raise exception '默认市县截止日期格式应为 MM-DD：%', new.default_city_md;
    end if;
    v_m := split_part(new.default_city_md, '-', 1)::integer;
    v_d := split_part(new.default_city_md, '-', 2)::integer;
    v_max := case v_m when 2 then 29 when 4 then 30 when 6 then 30 when 9 then 30 when 11 then 30 else 31 end;
    if v_d > v_max then
      raise exception '默认市县截止日期不存在：%', new.default_city_md;
    end if;
  end if;

  if new.default_province_md is not null then
    if new.default_province_md !~ '^(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$' then
      raise exception '默认省级截止日期格式应为 MM-DD：%', new.default_province_md;
    end if;
    v_m := split_part(new.default_province_md, '-', 1)::integer;
    v_d := split_part(new.default_province_md, '-', 2)::integer;
    v_max := case v_m when 2 then 29 when 4 then 30 when 6 then 30 when 9 then 30 when 11 then 30 else 31 end;
    if v_d > v_max then
      raise exception '默认省级截止日期不存在：%', new.default_province_md;
    end if;
  end if;

  return new;
end;
$$;

create or replace function public.province_region_code(p_code text)
returns text
language sql
immutable
as $$
  select case upper(trim(coalesce(p_code, '')))
    when 'AH' then '34' when 'BJ' then '11' when 'TJ' then '12' when 'HE' then '13'
    when 'SX' then '14' when 'NM' then '15' when 'LN' then '21' when 'JL' then '22'
    when 'HL' then '23' when 'SH' then '31' when 'JS' then '32' when 'ZJ' then '33'
    when 'FJ' then '35' when 'JX' then '36' when 'SD' then '37' when 'HA' then '41'
    when 'HB' then '42' when 'HN' then '43' when 'GD' then '44' when 'GX' then '45'
    when 'HI' then '46' when 'CQ' then '50' when 'SC' then '51' when 'GZ' then '52'
    when 'YN' then '53' when 'XZ' then '54' when 'SN' then '61' when 'GS' then '62'
    when 'QH' then '63' when 'NX' then '64' when 'XJ' then '65' when 'BT' then '66'
    else case
      when trim(coalesce(p_code, '')) ~ '^[0-9]{2}' then left(trim(p_code), 2)
      else null
    end
  end;
$$;

-- ============================================================
-- 3. 角色与 RLS 辅助函数
-- ============================================================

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
      and a.role = 'admin'
      and coalesce(a.password_locked, false) = false
      and (
        a.credentials_changed_at is null
        or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
      )
      and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  );
$$;

create or replace function public.is_staff()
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
      and a.role in ('admin', 'clerk')
      and coalesce(a.password_locked, false) = false
      and (
        a.credentials_changed_at is null
        or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
      )
      and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  );
$$;

create or replace function public.is_clerk_for(p_province_id bigint)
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
      and a.role = 'clerk'
      and a.province_id = p_province_id
      and coalesce(a.password_locked, false) = false
      and (
        a.credentials_changed_at is null
        or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
      )
      and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  );
$$;

create or replace function public.get_my_role()
returns text
language sql
stable
security definer
set search_path = public
as $$
  select a.role
  from public.app_admins a
  where lower(a.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
    and coalesce(a.password_locked, false) = false
    and (
      a.credentials_changed_at is null
      or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
    )
    and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  limit 1;
$$;

create or replace function public.get_my_scope()
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select jsonb_build_object(
    'role', a.role,
    'username', a.username,
    'province_id', a.province_id,
    'province_code', coalesce(nullif(p.region_code, ''), public.province_region_code(p.code)),
    'province_name', p.name
  )
  from public.app_admins a
  left join public.provinces p on p.id = a.province_id
  where lower(a.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
    and coalesce(a.password_locked, false) = false
    and (
      a.credentials_changed_at is null
      or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
    )
    and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  limit 1;
$$;

-- 已创建录入员账号的省份禁止修改行政区划代码，避免录入员登录用户名/内部邮箱与省份代码脱节。
create or replace function public.prevent_region_code_change_with_clerk()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
begin
  if new.region_code is distinct from old.region_code
     and exists (
       select 1 from public.app_admins a
       where a.role = 'clerk' and a.province_id = old.id
     ) then
    raise exception '该省份已创建录入员账号，不能修改行政区划代码；如需修改请先删除该录入员账号';
  end if;
  return new;
end;
$$;

-- ============================================================
-- 4. 触发器
-- ============================================================

create or replace function public.check_task_inheritance_cycle()
returns trigger
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  cur_province bigint := new.source_province_id;
  cur_type bigint := new.source_survey_type_id;
  next_province bigint;
  next_type bigint;
  steps integer := 0;
begin
  while steps < 64 loop
    if cur_province = new.province_id and cur_type = new.survey_type_id then
      raise exception '继承关系不能形成循环';
    end if;

    select source_province_id, source_survey_type_id
      into next_province, next_type
    from public.task_inheritance
    where province_id = cur_province
      and survey_type_id = cur_type;

    if not found then
      return new;
    end if;

    cur_province := next_province;
    cur_type := next_type;
    steps := steps + 1;
  end loop;

  raise exception '继承关系层级过深或存在循环';
end;
$$;

drop trigger if exists provinces_set_updated_at on public.provinces;
create trigger provinces_set_updated_at before update on public.provinces
  for each row execute function public.set_updated_at();
drop trigger if exists provinces_lock_region_code_with_clerk on public.provinces;
create trigger provinces_lock_region_code_with_clerk before update of region_code on public.provinces
  for each row execute function public.prevent_region_code_change_with_clerk();
drop trigger if exists survey_types_set_updated_at on public.survey_types;
create trigger survey_types_set_updated_at before update on public.survey_types
  for each row execute function public.set_updated_at();
drop trigger if exists tasks_set_updated_at on public.tasks;
create trigger tasks_set_updated_at before update on public.tasks
  for each row execute function public.set_updated_at();
drop trigger if exists tasks_validate_md on public.tasks;
create trigger tasks_validate_md before insert or update on public.tasks
  for each row execute function public.validate_task_md();
drop trigger if exists tasks_auto_sort_order on public.tasks;
create trigger tasks_auto_sort_order before insert on public.tasks
  for each row execute function public.set_task_sort_order();
drop trigger if exists task_inheritance_set_updated_at on public.task_inheritance;
create trigger task_inheritance_set_updated_at before update on public.task_inheritance
  for each row execute function public.set_updated_at();
drop trigger if exists task_inheritance_no_cycle on public.task_inheritance;
create trigger task_inheritance_no_cycle before insert or update on public.task_inheritance
  for each row execute function public.check_task_inheritance_cycle();
drop trigger if exists subscribers_set_updated_at on public.subscribers;
create trigger subscribers_set_updated_at before update on public.subscribers
  for each row execute function public.set_updated_at();
drop trigger if exists send_log_set_updated_at on public.send_log;
create trigger send_log_set_updated_at before update on public.send_log
  for each row execute function public.set_updated_at();
drop trigger if exists app_meta_set_updated_at on public.app_meta;
create trigger app_meta_set_updated_at before update on public.app_meta
  for each row execute function public.set_updated_at();

-- ============================================================
-- 5. RLS 策略
-- ============================================================

alter table public.provinces enable row level security;
alter table public.survey_types enable row level security;
alter table public.tasks enable row level security;
alter table public.task_inheritance enable row level security;
alter table public.subscribers enable row level security;
alter table public.send_log enable row level security;
alter table public.app_admins enable row level security;
alter table public.app_meta enable row level security;
alter table public.subscribe_rate_events enable row level security;

drop policy if exists "public read active provinces" on public.provinces;
create policy "public read active provinces" on public.provinces for select to anon using (active = true);
drop policy if exists "staff read provinces" on public.provinces;
create policy "staff read provinces" on public.provinces for select to authenticated using (public.is_staff());
drop policy if exists "admin manage provinces" on public.provinces;
create policy "admin manage provinces" on public.provinces for all to authenticated using (public.is_admin()) with check (public.is_admin());

drop policy if exists "public read active survey types" on public.survey_types;
create policy "public read active survey types" on public.survey_types for select to anon using (active = true);
drop policy if exists "staff read survey types" on public.survey_types;
create policy "staff read survey types" on public.survey_types for select to authenticated using (public.is_staff());
drop policy if exists "admin manage survey types" on public.survey_types;
create policy "admin manage survey types" on public.survey_types for all to authenticated using (public.is_admin()) with check (public.is_admin());

drop policy if exists "public read active tasks" on public.tasks;
create policy "public read active tasks" on public.tasks for select to anon using (
  active = true
  and exists (
    select 1 from public.provinces p
    where p.id = tasks.province_id and p.active = true
  )
  and exists (
    select 1 from public.survey_types s
    where s.id = tasks.survey_type_id and s.active = true
  )
);
drop policy if exists "staff read tasks" on public.tasks;
create policy "staff read tasks" on public.tasks for select to authenticated using (public.is_staff());
drop policy if exists "admin manage tasks" on public.tasks;
create policy "admin manage tasks" on public.tasks for all to authenticated using (public.is_admin()) with check (public.is_admin());
drop policy if exists "staff insert own province tasks" on public.tasks;
create policy "staff insert own province tasks" on public.tasks for insert to authenticated with check (public.is_admin() or public.is_clerk_for(province_id));
drop policy if exists "staff update own province tasks" on public.tasks;
create policy "staff update own province tasks" on public.tasks for update to authenticated using (public.is_admin() or public.is_clerk_for(province_id)) with check (public.is_admin() or public.is_clerk_for(province_id));
drop policy if exists "staff delete own province tasks" on public.tasks;
create policy "staff delete own province tasks" on public.tasks for delete to authenticated using (public.is_admin() or public.is_clerk_for(province_id));

drop policy if exists "public read task inheritance" on public.task_inheritance;
create policy "public read task inheritance" on public.task_inheritance for select to anon using (
  exists (
    select 1 from public.provinces p
    where p.id = task_inheritance.province_id and p.active = true
  )
  and exists (
    select 1 from public.provinces sp
    where sp.id = task_inheritance.source_province_id and sp.active = true
  )
  and exists (
    select 1 from public.survey_types s
    where s.id = task_inheritance.survey_type_id and s.active = true
  )
);
drop policy if exists "staff read task inheritance" on public.task_inheritance;
create policy "staff read task inheritance" on public.task_inheritance for select to authenticated using (public.is_staff());
drop policy if exists "admin manage task inheritance" on public.task_inheritance;
create policy "admin manage task inheritance" on public.task_inheritance for all to authenticated using (public.is_admin()) with check (public.is_admin());
drop policy if exists "staff insert own province inheritance" on public.task_inheritance;
create policy "staff insert own province inheritance" on public.task_inheritance for insert to authenticated with check (public.is_admin() or public.is_clerk_for(province_id));
drop policy if exists "staff update own province inheritance" on public.task_inheritance;
create policy "staff update own province inheritance" on public.task_inheritance for update to authenticated using (public.is_admin() or public.is_clerk_for(province_id)) with check (public.is_admin() or public.is_clerk_for(province_id));
drop policy if exists "staff delete own province inheritance" on public.task_inheritance;
create policy "staff delete own province inheritance" on public.task_inheritance for delete to authenticated using (public.is_admin() or public.is_clerk_for(province_id));

drop policy if exists "admin manage subscribers" on public.subscribers;
create policy "admin manage subscribers" on public.subscribers for all to authenticated using (public.is_admin()) with check (public.is_admin());
drop policy if exists "admin read send log" on public.send_log;
create policy "admin read send log" on public.send_log for select to authenticated using (public.is_admin());
drop policy if exists "staff read app meta" on public.app_meta;
create policy "staff read app meta" on public.app_meta for select to authenticated using (public.is_staff());

-- 表授权（RLS 负责细粒度限制；Supabase 默认也会授予类似权限）
grant usage on schema public to anon, authenticated;
grant select on public.provinces, public.survey_types, public.tasks, public.task_inheritance to anon, authenticated;
grant select, insert, update, delete on public.provinces, public.survey_types, public.tasks, public.task_inheritance, public.subscribers, public.send_log to authenticated;
grant select on public.app_meta to authenticated;
grant usage, select on all sequences in schema public to authenticated;
revoke all on all sequences in schema public from anon;

-- ============================================================
-- 6. 订阅 / 退订 RPC
-- ============================================================

-- 解析某省某业务的有效任务库来源：优先自有启用任务，否则沿同业务继承链查找；防循环。
create or replace function public.resolve_task_library_source(
  p_province_id bigint,
  p_survey_type_id bigint
)
returns table (source_province_id bigint, source_survey_type_id bigint, inherited boolean, depth integer)
language plpgsql
stable
security definer
set search_path = public, pg_temp
as $$
declare
  cur_province bigint := p_province_id;
  cur_type bigint := p_survey_type_id;
  seen text[] := array[]::text[];
  steps integer := 0;
  next_province bigint;
  next_type bigint;
  key text;
begin
  if cur_province is null or cur_type is null then
    return;
  end if;

  while steps < 32 loop
    -- 来源省份或业务已停用时，不再视为有效来源，避免继承链把停用任务库继续提供给订阅者。
    if not exists (
      select 1 from public.provinces p where p.id = cur_province and p.active = true
    ) or not exists (
      select 1 from public.survey_types s where s.id = cur_type and s.active = true
    ) then
      return;
    end if;

    if exists (
      select 1 from public.tasks t
      where t.province_id = cur_province
        and t.survey_type_id = cur_type
        and t.active = true
    ) then
      return query select cur_province, cur_type,
        (cur_province <> p_province_id or cur_type <> p_survey_type_id), steps;
      return;
    end if;

    key := cur_province::text || ':' || cur_type::text;
    if key = any(seen) then
      return;
    end if;
    seen := array_append(seen, key);

    select ti.source_province_id, ti.source_survey_type_id
      into next_province, next_type
    from public.task_inheritance ti
    where ti.province_id = cur_province
      and ti.survey_type_id = cur_type;

    if not found or next_province is null or next_type is null then
      return;
    end if;
    cur_province := next_province;
    cur_type := next_type;
    steps := steps + 1;
  end loop;
end;
$$;

-- 公众展示/订阅可用：只返回指定省份 + 业务的有效任务库（含继承），不返回全量任务。
create or replace function public.get_effective_task_library(
  p_province_id bigint,
  p_survey_type_id bigint
)
returns jsonb
language plpgsql
stable
security definer
set search_path = public, pg_temp
as $$
declare
  v_target_active boolean;
  v_src_pid bigint;
  v_src_tid bigint;
  v_src_inherited boolean;
  v_tasks jsonb;
  v_src_province_name text;
  v_src_type_name text;
begin
  select (
    exists (select 1 from public.provinces where id = p_province_id and active = true)
    and exists (select 1 from public.survey_types where id = p_survey_type_id and active = true)
  ) into v_target_active;
  if not coalesce(v_target_active, false) then
    return jsonb_build_object(
      'province_id', p_province_id,
      'survey_type_id', p_survey_type_id,
      'inherited', false,
      'tasks', '[]'::jsonb
    );
  end if;

  select r.source_province_id, r.source_survey_type_id, r.inherited
    into v_src_pid, v_src_tid, v_src_inherited
  from public.resolve_task_library_source(p_province_id, p_survey_type_id) r
  limit 1;

  if v_src_pid is null or v_src_tid is null then
    return jsonb_build_object(
      'province_id', p_province_id,
      'survey_type_id', p_survey_type_id,
      'inherited', false,
      'tasks', '[]'::jsonb
    );
  end if;

  select coalesce(jsonb_agg(jsonb_build_object(
      'id', t.id,
      'province_id', t.province_id,
      'survey_type_id', t.survey_type_id,
      'table_no', t.table_no,
      'name', t.name,
      'content', t.content,
      'period', t.period,
      'table_type', t.table_type,
      'unit', t.unit,
      'exempt', t.exempt,
      'default_city_md', t.default_city_md,
      'default_province_md', t.default_province_md,
      'sort_order', t.sort_order,
      'active', t.active
    ) order by t.sort_order asc, t.id asc), '[]'::jsonb)
    into v_tasks
  from public.tasks t
  where t.province_id = v_src_pid
    and t.survey_type_id = v_src_tid
    and t.active = true;

  select name into v_src_province_name from public.provinces where id = v_src_pid;
  select name into v_src_type_name from public.survey_types where id = v_src_tid;

  return jsonb_build_object(
    'province_id', p_province_id,
    'survey_type_id', p_survey_type_id,
    'inherited', coalesce(v_src_inherited, false),
    'source_province_id', v_src_pid,
    'source_survey_type_id', v_src_tid,
    'source_province_name', coalesce(v_src_province_name, ''),
    'source_survey_type_name', coalesce(v_src_type_name, ''),
    'tasks', coalesce(v_tasks, '[]'::jsonb)
  );
end;
$$;

create or replace function public.subscribe_task_reminder(
  p_email text,
  p_province_id bigint,
  p_honeypot text default '',
  p_survey_type_id bigint default 1
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_email text := lower(trim(coalesce(p_email, '')));
  v_weekday smallint;
  v_province_name text;
  v_survey_type_name text;
  v_email_hash text;
  v_ip text := '';
  v_ip_hash text := '';
  v_xff text := '';
  v_count integer;
  v_token uuid := gen_random_uuid();
begin
  if coalesce(trim(p_honeypot), '') <> '' then
    raise exception '订阅请求无效';
  end if;

  if v_email !~ '^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$' then
    raise exception '邮箱格式不正确';
  end if;

  select name into v_province_name
  from public.provinces
  where id = p_province_id and active = true;
  if v_province_name is null then
    raise exception '所选省份不存在或未启用';
  end if;

  select name into v_survey_type_name
  from public.survey_types
  where id = p_survey_type_id and active = true;
  if v_survey_type_name is null then
    raise exception '所选业务不存在或未启用';
  end if;

  -- 服务端校验：该省 + 业务必须有可用的有效任务库（含继承），避免对空任务库创建订阅。
  if not exists (
    select 1 from public.resolve_task_library_source(p_province_id, p_survey_type_id)
  ) then
    raise exception '该业务暂未配置任务，暂不可订阅';
  end if;

  -- 频率限制：同一邮箱每小时最多 3 次，同一 IP 每小时最多 20 次，全站每小时最多 20 次、每 24 小时最多 60 次
  begin
    v_xff := coalesce(current_setting('request.headers', true)::jsonb ->> 'x-forwarded-for', '');
  exception when others then
    v_xff := '';
  end;
  -- 可信代理通常在 X-Forwarded-For 末尾追加真实客户端 IP；取最后一段避免最左侧伪造值绕过当前网络限流。
  v_ip := coalesce((regexp_match(v_xff, '([^,\s]+)\s*$'))[1], '');
  v_ip := trim(v_ip);
  if v_ip = '' then
    begin
      v_ip := trim(coalesce(current_setting('request.headers', true)::jsonb ->> 'x-real-ip', ''));
    exception when others then
      v_ip := '';
    end;
  end if;
  v_email_hash := md5(v_email);
  v_ip_hash := case when v_ip = '' then '' else md5(v_ip) end;

  delete from public.subscribe_rate_events where created_at < now() - interval '2 days';

  select count(*) into v_count
  from public.subscribe_rate_events
  where email_hash = v_email_hash and created_at > now() - interval '1 hour';
  if v_count >= 3 then
    raise exception '请求过于频繁，请稍后再试';
  end if;

  if v_ip_hash <> '' then
    select count(*) into v_count
    from public.subscribe_rate_events
    where ip_hash = v_ip_hash and created_at > now() - interval '1 hour';
    if v_count >= 20 then
      raise exception '当前网络请求过多，请稍后再试';
    end if;
  end if;

  -- 全站频控：防止批量提交占满验证邮件/提醒邮件每日额度。
  select count(*) into v_count
  from public.subscribe_rate_events
  where created_at > now() - interval '1 hour';
  if v_count >= 20 then
    raise exception '当前订阅请求过多，请稍后再试';
  end if;

  select count(*) into v_count
  from public.subscribe_rate_events
  where created_at > now() - interval '24 hours';
  if v_count >= 60 then
    raise exception '今日订阅请求次数已达上限，请明天再试';
  end if;

  insert into public.subscribe_rate_events (email_hash, ip_hash)
  values (v_email_hash, v_ip_hash);

  v_weekday := ((abs(hashtext(v_email)) % 7) + 1)::smallint;

  insert into public.subscribers as s (
    email, survey_type_id, province_id, status, unsubscribe_token, digest_weekday,
    pending_province_id, confirm_token, confirm_expires_at, confirm_email_sent_at,
    last_subscribe_at, confirmed_at, unsubscribed_at,
    failure_count, last_error, last_sent_at
  )
  values (
    v_email, p_survey_type_id, p_province_id, 'pending', gen_random_uuid(), v_weekday,
    p_province_id, v_token, now() + interval '24 hours', null,
    now(), null, null,
    0, null, null
  )
  on conflict (email, survey_type_id) do update set
    status = 'pending',
    pending_province_id = excluded.pending_province_id,
    confirm_token = excluded.confirm_token,
    confirm_expires_at = excluded.confirm_expires_at,
    confirm_email_sent_at = null,
    confirm_send_count = 0,
    confirm_last_attempt_at = null,
    confirm_last_error = null,
    -- 曾经 active 的订阅保留旧 confirmed_at，作为“待验证期间未确认”时恢复原订阅的标记；
    -- 已退订/发送异常/待验证的订阅彻底清空旧状态，重新验证成功后才会生效。
    confirmed_at = case when s.status = 'active' then s.confirmed_at else null end,
    unsubscribed_at = null,
    failure_count = 0,
    last_error = null,
    last_sent_at = case when s.status = 'active' then s.last_sent_at else null end,
    last_subscribe_at = now(),
    updated_at = now();

  -- 不暴露邮箱是否已存在；新订阅必须完成邮箱验证后才变为 active
  return jsonb_build_object('ok', true, 'status', 'pending');
end;
$$;

create or replace function public.confirm_task_reminder(p_token uuid)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_row public.subscribers%rowtype;
  v_province_id bigint;
  v_province_name text;
  v_survey_type_name text;
begin
  if p_token is null then
    return jsonb_build_object('ok', false, 'message', '确认链接无效');
  end if;

  select * into v_row
  from public.subscribers
  where confirm_token = p_token
  for update;

  if not found then
    return jsonb_build_object('ok', false, 'message', '确认链接无效或已使用');
  end if;

  if v_row.confirm_expires_at is null or v_row.confirm_expires_at < now() then
    return jsonb_build_object('ok', false, 'message', '确认链接已过期，请重新提交订阅');
  end if;

  v_province_id := coalesce(v_row.pending_province_id, v_row.province_id);

  if not exists (select 1 from public.provinces where id = v_province_id and active = true)
     or not exists (select 1 from public.survey_types where id = v_row.survey_type_id and active = true)
     or not exists (
       select 1 from public.resolve_task_library_source(v_province_id, v_row.survey_type_id)
     ) then
    return jsonb_build_object(
      'ok', false,
      'message', '该省份或业务已停用或暂无调查任务，无法完成订阅，请重新选择后提交'
    );
  end if;

  update public.subscribers
  set status = 'active',
      province_id = v_province_id,
      pending_province_id = null,
      confirmed_at = now(),
      confirm_token = null,
      confirm_expires_at = null,
      confirm_email_sent_at = null,
      confirm_send_count = 0,
      confirm_last_attempt_at = null,
      confirm_last_error = null,
      unsubscribed_at = null,
      failure_count = 0,
      last_error = null,
      last_subscribe_at = now(),
      updated_at = now()
  where id = v_row.id;

  select name into v_province_name from public.provinces where id = v_province_id;
  select name into v_survey_type_name from public.survey_types where id = v_row.survey_type_id;

  return jsonb_build_object(
    'ok', true,
    'status', 'active',
    'province_name', coalesce(v_province_name, ''),
    'survey_type_name', coalesce(v_survey_type_name, '')
  );
end;
$$;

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
      pending_province_id = null,
      confirm_token = null,
      confirm_expires_at = null,
      confirm_email_sent_at = null,
      confirm_send_count = 0,
      confirm_last_attempt_at = null,
      confirm_last_error = null,
      updated_at = now()
  where unsubscribe_token = p_token;

  get diagnostics v_count = row_count;
  return jsonb_build_object('ok', v_count > 0);
end;
$$;

-- 发信互斥锁：原子获取/释放，避免提醒与验证任务同时发信；任何任务都不能抢占未过期的锁。
drop function if exists public.acquire_mail_lock(text, integer, boolean);
create or replace function public.acquire_mail_lock(
  p_owner text,
  p_ttl_minutes integer default 120
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_now timestamptz := now();
  v_owner text := nullif(trim(coalesce(p_owner, '')), '');
  v_ttl integer := greatest(1, least(coalesce(p_ttl_minutes, 120), 1440));
  v_row public.app_meta%rowtype;
  v_value jsonb;
  v_holder_owner text;
  v_expires timestamptz;
  v_new jsonb;
begin
  if v_owner is null then
    raise exception '锁 owner 不能为空';
  end if;

  -- 先确保锁所在行存在，再对该行加行锁，保证并发事务串行判断。
  insert into public.app_meta (key, value, updated_at)
  values ('mail_lock', '{}'::jsonb, v_now)
  on conflict (key) do nothing;

  select * into v_row
  from public.app_meta
  where key = 'mail_lock'
  for update;

  v_value := case when jsonb_typeof(v_row.value) = 'object' then v_row.value else '{}'::jsonb end;
  v_holder_owner := coalesce(v_value ->> 'owner', '');
  begin
    v_expires := (v_value ->> 'expires_at')::timestamptz;
  exception when others then
    v_expires := null;
  end;

  if v_holder_owner = ''
     or v_expires is null
     or v_expires <= v_now then
    v_new := jsonb_build_object(
      'owner', v_owner,
      'started_at', v_now,
      'expires_at', v_now + make_interval(mins => v_ttl)
    );
    update public.app_meta
    set value = v_new, updated_at = v_now
    where key = 'mail_lock';
    return jsonb_build_object('acquired', true, 'holder', null);
  end if;

  return jsonb_build_object('acquired', false, 'holder', v_value);
end;
$$;

create or replace function public.release_mail_lock(p_owner text)
returns boolean
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_count integer;
begin
  delete from public.app_meta
  where key = 'mail_lock'
    and (value ->> 'owner') = trim(coalesce(p_owner, ''));
  get diagnostics v_count = row_count;
  return v_count > 0;
end;
$$;

create or replace function public.cleanup_subscribe_rate_events(p_days integer default 2)
returns integer
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_count integer;
  v_days integer := greatest(1, least(coalesce(p_days, 2), 30));
begin
  delete from public.subscribe_rate_events
  where created_at < now() - make_interval(days => v_days);
  get diagnostics v_count = row_count;
  return v_count;
end;
$$;

-- 将继承任务库一次性转为该省自有任务并解除继承（事务内完成，失败自动回滚）。
create or replace function public.detach_inherited_library(
  p_province_id bigint,
  p_survey_type_id bigint
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_src_pid bigint;
  v_src_tid bigint;
  v_inherited boolean;
  v_task record;
  v_new_id bigint;
  v_map jsonb := '{}'::jsonb;
  v_count integer := 0;
begin
  if not (public.is_admin() or public.is_clerk_for(p_province_id)) then
    raise exception '无权限操作该省任务库';
  end if;

  if exists (
    select 1 from public.tasks
    where province_id = p_province_id
      and survey_type_id = p_survey_type_id
      and active = true
  ) then
    return jsonb_build_object(
      'ok', true, 'detached', false, 'reason', 'already_own_tasks', 'id_map', '{}'::jsonb
    );
  end if;

  select r.source_province_id, r.source_survey_type_id, r.inherited
    into v_src_pid, v_src_tid, v_inherited
  from public.resolve_task_library_source(p_province_id, p_survey_type_id) r
  limit 1;

  if v_src_pid is null or not coalesce(v_inherited, false) then
    return jsonb_build_object(
      'ok', true, 'detached', false, 'reason', 'not_inherited', 'id_map', '{}'::jsonb
    );
  end if;

  for v_task in
    select *
    from public.tasks
    where province_id = v_src_pid
      and survey_type_id = v_src_tid
      and active = true
    order by sort_order asc, id asc
  loop
    insert into public.tasks (
      province_id, survey_type_id, table_no, name, content, period, table_type, unit,
      exempt, default_city_md, default_province_md, sort_order, active
    )
    values (
      p_province_id, p_survey_type_id, v_task.table_no, v_task.name, v_task.content,
      v_task.period, v_task.table_type, v_task.unit, v_task.exempt,
      v_task.default_city_md, v_task.default_province_md, v_task.sort_order, true
    )
    returning id into v_new_id;
    v_map := v_map || jsonb_build_object(v_task.id::text, v_new_id::text);
    v_count := v_count + 1;
  end loop;

  delete from public.task_inheritance
  where province_id = p_province_id and survey_type_id = p_survey_type_id;

  return jsonb_build_object(
    'ok', true, 'detached', true, 'copied', v_count, 'id_map', v_map
  );
end;
$$;

-- 管理员对失败的待验证订阅重发验证邮件（10 分钟冷却，重置验证 token 与发送状态）。
create or replace function public.admin_resend_verification_email(p_subscriber_id bigint)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_row public.subscribers%rowtype;
  v_province_id bigint;
  v_last timestamptz;
begin
  if not public.is_admin() then
    raise exception '仅管理员可重发验证邮件';
  end if;

  select * into v_row
  from public.subscribers
  where id = p_subscriber_id
  for update;

  if not found then
    raise exception '订阅记录不存在';
  end if;
  if v_row.status <> 'pending' then
    raise exception '仅待验证订阅可以重发验证邮件';
  end if;

  v_province_id := coalesce(v_row.pending_province_id, v_row.province_id);
  if not exists (select 1 from public.provinces where id = v_province_id and active = true)
     or not exists (select 1 from public.survey_types where id = v_row.survey_type_id and active = true)
     or not exists (
       select 1 from public.resolve_task_library_source(v_province_id, v_row.survey_type_id)
     ) then
    raise exception '该省份或业务已停用或暂无调查任务，无法重发验证';
  end if;

  v_last := greatest(
    coalesce(v_row.confirm_email_sent_at, 'epoch'::timestamptz),
    coalesce(v_row.confirm_last_attempt_at, 'epoch'::timestamptz),
    coalesce(v_row.last_subscribe_at, 'epoch'::timestamptz)
  );
  if v_last > now() - interval '10 minutes' then
    raise exception '验证邮件刚刚发送过，请 10 分钟后再试';
  end if;

  update public.subscribers
  set confirm_token = gen_random_uuid(),
      confirm_expires_at = now() + interval '24 hours',
      confirm_email_sent_at = null,
      confirm_send_count = 0,
      confirm_last_attempt_at = null,
      confirm_last_error = null,
      last_subscribe_at = now(),
      updated_at = now()
  where id = p_subscriber_id;

  return jsonb_build_object(
    'ok', true,
    'message', '已加入验证邮件重发队列，将在下次验证任务运行时发送'
  );
end;
$$;

-- ============================================================
-- 7. 后台账号管理 RPC
-- ============================================================

create or replace function public.staff_mark_credentials_changed()
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_email text := lower(coalesce(auth.jwt() ->> 'email', ''));
  v_count integer;
  v_user_id uuid;
begin
  if v_email = '' then
    raise exception '未登录';
  end if;

  update public.app_admins
     set credentials_changed_at = date_trunc('second', now())
   where lower(email) = v_email
     and role in ('admin', 'clerk');
  get diagnostics v_count = row_count;
  if v_count = 0 then
    raise exception '当前账号无后台权限';
  end if;

  select u.id into v_user_id
  from auth.users u
  where lower(u.email) = v_email
  limit 1;
  if v_user_id is not null then
    delete from auth.sessions where user_id = v_user_id;
  end if;

  return jsonb_build_object('ok', true);
end;
$$;

create or replace function public.admin_list_staff()
returns jsonb
language plpgsql
stable security definer
set search_path = public, pg_temp
as $$
declare
  v_rows jsonb;
begin
  if not public.is_admin() then
    raise exception '仅管理员可查看账号列表';
  end if;

  select coalesce(
    jsonb_agg(
      jsonb_build_object(
        'username', a.username,
        'role', a.role,
        'email', a.email,
        'province_id', a.province_id,
        'province_code', coalesce(nullif(p.region_code, ''), public.province_region_code(p.code)),
        'province_name', p.name,
        'password_locked', coalesce(a.password_locked, false),
        'credentials_changed_at', a.credentials_changed_at,
        'created_at', u.created_at
      )
      order by case when a.role = 'admin' then 0 else 1 end, a.username nulls last, a.email
    ),
    '[]'::jsonb
  )
  into v_rows
  from public.app_admins a
  left join public.provinces p on p.id = a.province_id
  left join auth.users u on lower(u.email) = lower(a.email);

  return v_rows;
end;
$$;

-- 旧版 SQL 录入员管理函数已移除，统一改由 Supabase Edge Function `admin-clerk` 通过 Auth Admin API 处理。
drop function if exists public.admin_create_clerk(bigint, text);
drop function if exists public.admin_reset_clerk_password(text, text);
drop function if exists public.admin_delete_clerk(text);
-- ============================================================
-- 8. 函数权限
-- ============================================================

revoke all on function public.set_updated_at() from public;
revoke all on function public.set_task_sort_order() from public;
revoke all on function public.validate_task_md() from public;
revoke all on function public.check_task_inheritance_cycle() from public;
revoke all on function public.prevent_region_code_change_with_clerk() from public;
revoke all on function public.province_region_code(text) from public;
revoke all on function public.is_admin() from public;
revoke all on function public.is_staff() from public;
revoke all on function public.is_clerk_for(bigint) from public;
revoke all on function public.get_my_role() from public;
revoke all on function public.get_my_scope() from public;
revoke all on function public.staff_mark_credentials_changed() from public;
revoke all on function public.admin_list_staff() from public;
revoke all on function public.subscribe_task_reminder(text, bigint, text, bigint) from public;
revoke all on function public.confirm_task_reminder(uuid) from public;
revoke all on function public.unsubscribe_by_token(uuid) from public;
revoke all on function public.resolve_task_library_source(bigint, bigint) from public;
revoke all on function public.get_effective_task_library(bigint, bigint) from public;
revoke all on function public.acquire_mail_lock(text, integer) from public, anon, authenticated;
revoke all on function public.release_mail_lock(text) from public, anon, authenticated;
revoke all on function public.cleanup_subscribe_rate_events(integer) from public, anon, authenticated;
revoke all on function public.detach_inherited_library(bigint, bigint) from public, anon;
revoke all on function public.admin_resend_verification_email(bigint) from public, anon;

grant execute on function public.province_region_code(text) to anon, authenticated;
grant execute on function public.is_admin() to authenticated;
grant execute on function public.is_staff() to authenticated;
grant execute on function public.is_clerk_for(bigint) to authenticated;
grant execute on function public.get_my_role() to authenticated;
grant execute on function public.get_my_scope() to authenticated;
grant execute on function public.staff_mark_credentials_changed() to authenticated;
grant execute on function public.admin_list_staff() to authenticated;
grant execute on function public.subscribe_task_reminder(text, bigint, text, bigint) to anon, authenticated;
grant execute on function public.confirm_task_reminder(uuid) to anon, authenticated;
grant execute on function public.unsubscribe_by_token(uuid) to anon, authenticated;
grant execute on function public.get_effective_task_library(bigint, bigint) to anon, authenticated;
grant execute on function public.acquire_mail_lock(text, integer) to service_role;
grant execute on function public.release_mail_lock(text) to service_role;
grant execute on function public.cleanup_subscribe_rate_events(integer) to service_role;
grant execute on function public.detach_inherited_library(bigint, bigint) to authenticated;
grant execute on function public.admin_resend_verification_email(bigint) to authenticated;
grant execute on function public.get_effective_task_library(bigint, bigint) to service_role;
grant execute on function public.subscribe_task_reminder(text, bigint, text, bigint) to service_role;
grant execute on function public.confirm_task_reminder(uuid) to service_role;
grant execute on function public.unsubscribe_by_token(uuid) to service_role;
grant execute on function public.admin_list_staff() to service_role;
grant execute on function public.admin_resend_verification_email(bigint) to service_role;
grant execute on function public.detach_inherited_library(bigint, bigint) to service_role;

-- ============================================================
-- 9. 基础字典数据（32 个省级行政区 + 新疆生产建设兵团；4 类调查业务）
-- ============================================================

insert into public.provinces (id, name, code, active, sort_order) values
  (1, '安徽省', 'AH', true, 1),
  (3, '北京市', 'BJ', true, 2),
  (4, '天津市', 'TJ', true, 3),
  (5, '河北省', 'HE', true, 4),
  (6, '山西省', 'SX', true, 5),
  (7, '内蒙古自治区', 'NM', true, 6),
  (8, '辽宁省', 'LN', true, 7),
  (9, '吉林省', 'JL', true, 8),
  (10, '黑龙江省', 'HL', true, 9),
  (11, '上海市', 'SH', true, 10),
  (12, '江苏省', 'JS', true, 11),
  (13, '浙江省', 'ZJ', true, 12),
  (14, '福建省', 'FJ', true, 13),
  (15, '江西省', 'JX', true, 14),
  (16, '山东省', 'SD', true, 15),
  (17, '河南省', 'HA', true, 16),
  (18, '湖北省', 'HB', true, 17),
  (19, '湖南省', 'HN', true, 18),
  (20, '广东省', 'GD', true, 19),
  (21, '广西壮族自治区', 'GX', true, 20),
  (22, '海南省', 'HI', true, 21),
  (23, '重庆市', 'CQ', true, 22),
  (24, '四川省', 'SC', true, 23),
  (25, '贵州省', 'GZ', true, 24),
  (26, '云南省', 'YN', true, 25),
  (27, '西藏自治区', 'XZ', true, 26),
  (28, '陕西省', 'SN', true, 27),
  (29, '甘肃省', 'GS', true, 28),
  (30, '青海省', 'QH', true, 29),
  (31, '宁夏回族自治区', 'NX', true, 30),
  (32, '新疆维吾尔自治区', 'XJ', true, 31),
  (33, '新疆生产建设兵团', 'BT', true, 32)
on conflict do nothing;

insert into public.survey_types (id, name, code, active, sort_order) values
  (1, '农业调查', 'NY', true, 1),
  (2, '农村调查', 'NC', true, 2),
  (3, '劳动力调查', 'LDL', true, 3),
  (4, '房地产价格调查', 'FDC', true, 4)
on conflict do nothing;

-- 行政区划两位代码以 provinces.region_code 为唯一来源；旧库/首次初始化自动回填。
update public.provinces
set region_code = public.province_region_code(code)
where (region_code is null or trim(region_code) = '')
  and public.province_region_code(code) is not null;

select setval(pg_get_serial_sequence('public.provinces', 'id'), coalesce((select max(id) from public.provinces), 1), true);
select setval(pg_get_serial_sequence('public.survey_types', 'id'), coalesce((select max(id) from public.survey_types), 1), true);

notify pgrst, 'reload schema';

commit;
