-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 审计整改迁移（可重复执行；必须在 migrate_direct_subscribe.sql 之前执行）
-- 内容：
-- 1. 系统元数据表 app_meta（用于初始化标记、提醒心跳）
-- 2. 管理员/录入员角色：app_admins.role + is_admin()/is_staff()/get_my_role()
-- 3. 订阅者发送状态字段：last_sent_at / failure_count / last_error，状态增加 bounced
-- 4. 任务月日真实日期校验触发器
-- 5. 任务继承循环校验触发器
-- 6. 录入员 RLS 权限：可维护任务与任务继承，只读业务/省份；不可查看订阅者与发送日志

-- ============================================================
-- 1. 系统元数据与初始化标记
-- ============================================================
create table if not exists public.app_meta (
  key text primary key,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

drop trigger if exists app_meta_set_updated_at on public.app_meta;
create trigger app_meta_set_updated_at
  before update on public.app_meta
  for each row execute function public.set_updated_at();

alter table public.app_meta enable row level security;
revoke all on table public.app_meta from anon;
grant select on table public.app_meta to authenticated;
grant all on table public.app_meta to service_role;

-- 标记当前库已经完成过“默认继承”初始化：
-- 之后即使有人误重跑旧迁移，也不会再把用户已删除的默认继承重新写回来。
insert into public.app_meta (key, value)
values ('default_inheritance_seeded', jsonb_build_object('seeded_at', now()))
on conflict (key) do nothing;

-- ============================================================
-- 2. 管理员 / 录入员角色
-- ============================================================
alter table public.app_admins
  add column if not exists role text not null default 'admin';

alter table public.app_admins drop constraint if exists app_admins_role_check;
alter table public.app_admins
  add constraint app_admins_role_check check (role in ('admin', 'clerk'));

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
  limit 1;
$$;

revoke all on function public.is_admin() from public;
revoke all on function public.is_staff() from public;
revoke all on function public.get_my_role() from public;
grant execute on function public.is_admin() to authenticated;
grant execute on function public.is_staff() to authenticated;
grant execute on function public.get_my_role() to authenticated;

-- ============================================================
-- 3. 订阅者发送状态字段
-- ============================================================
alter table public.subscribers
  add column if not exists last_sent_at timestamptz;
alter table public.subscribers
  add column if not exists failure_count integer not null default 0;
alter table public.subscribers
  add column if not exists last_error text;

alter table public.subscribers drop constraint if exists subscribers_status_check;
alter table public.subscribers
  add constraint subscribers_status_check
  check (status in ('pending', 'active', 'unsubscribed', 'bounced'));

alter table public.subscribers drop constraint if exists subscribers_failure_count_check;
alter table public.subscribers
  add constraint subscribers_failure_count_check check (failure_count >= 0);

-- ============================================================
-- 4. 任务日期真实合法性校验
-- ============================================================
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

revoke all on function public.validate_task_md() from public;

drop trigger if exists tasks_validate_md on public.tasks;
create trigger tasks_validate_md
  before insert or update on public.tasks
  for each row execute function public.validate_task_md();

-- ============================================================
-- 5. 任务继承循环校验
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

revoke all on function public.check_task_inheritance_cycle() from public;

drop trigger if exists task_inheritance_no_cycle on public.task_inheritance;
create trigger task_inheritance_no_cycle
  before insert or update on public.task_inheritance
  for each row execute function public.check_task_inheritance_cycle();

-- ============================================================
-- 6. RLS：录入员权限
-- ============================================================
-- app_meta：管理员/录入员可读
drop policy if exists "staff read app meta" on public.app_meta;
create policy "staff read app meta"
  on public.app_meta for select
  to authenticated
  using (public.is_staff());

-- 业务：录入员只读（含停用，便于任务库显示名称）；管理员仍可管理
drop policy if exists "staff read survey types" on public.survey_types;
create policy "staff read survey types"
  on public.survey_types for select
  to authenticated
  using (public.is_staff());

-- 省份：录入员只读（含停用）；管理员仍可管理
drop policy if exists "staff read provinces" on public.provinces;
create policy "staff read provinces"
  on public.provinces for select
  to authenticated
  using (public.is_staff());

-- 任务：录入员和管理员均可维护
drop policy if exists "staff manage tasks" on public.tasks;
create policy "staff manage tasks"
  on public.tasks for all
  to authenticated
  using (public.is_staff())
  with check (public.is_staff());

-- 任务继承：录入员和管理员均可维护
drop policy if exists "staff manage task inheritance" on public.task_inheritance;
create policy "staff manage task inheritance"
  on public.task_inheritance for all
  to authenticated
  using (public.is_staff())
  with check (public.is_staff());

notify pgrst, 'reload schema';