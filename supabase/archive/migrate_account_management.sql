-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 账号管理（可重复执行）
-- 规则：
-- 1. 管理员：使用邮箱登录，可管理全部省份和业务。
-- 2. 录入员：用户名 = 省份行政区划代码前两位（如安徽省 34、兵团 66），初始密码由管理员创建时设置；
--    每个省份最多一个录入员账号，只能新增/修改/删除本省任务和本省任务继承关系；
--    可查看其他省份任务用于选择继承来源，但不可修改其他省份数据。
-- 3. 管理员可在后台“账号管理”中按省份一键创建录入员，无需手工操作 auth.users。
-- 4. 自定义初始密码、重置密码的最终版本见 migrate_clerk_password_reset.sql。

-- ============================================================
-- 1. 扩展 app_admins：用户名、绑定省份
-- ============================================================
alter table public.app_admins
  add column if not exists username text;
alter table public.app_admins
  add column if not exists province_id bigint references public.provinces(id) on delete restrict;

create unique index if not exists app_admins_username_key
  on public.app_admins (lower(username)) where username is not null;
create unique index if not exists app_admins_clerk_province_key
  on public.app_admins (province_id) where role = 'clerk';

-- 省份简称 -> 行政区划代码前两位（与后台省份管理显示保持一致）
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

-- 当前登录者是否为指定省份的录入员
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
  );
$$;

-- 当前登录者的角色和省份范围（前端据此锁定录入员只能维护本省）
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
    'province_code', public.province_region_code(p.code),
    'province_name', p.name
  )
  from public.app_admins a
  left join public.provinces p on p.id = a.province_id
  where lower(a.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
  limit 1;
$$;

revoke all on function public.is_clerk_for(bigint) from public;
revoke all on function public.get_my_scope() from public;
grant execute on function public.is_clerk_for(bigint) to authenticated;
grant execute on function public.get_my_scope() to authenticated;

-- ============================================================
-- 2. RLS：管理员全部；录入员可读全部任务，只能写本省
-- ============================================================
drop policy if exists "staff manage tasks" on public.tasks;
drop policy if exists "staff read tasks" on public.tasks;
drop policy if exists "staff insert own province tasks" on public.tasks;
drop policy if exists "staff update own province tasks" on public.tasks;
drop policy if exists "staff delete own province tasks" on public.tasks;

create policy "staff read tasks"
  on public.tasks for select
  to authenticated
  using (public.is_staff());

create policy "staff insert own province tasks"
  on public.tasks for insert
  to authenticated
  with check (public.is_admin() or public.is_clerk_for(province_id));

create policy "staff update own province tasks"
  on public.tasks for update
  to authenticated
  using (public.is_admin() or public.is_clerk_for(province_id))
  with check (public.is_admin() or public.is_clerk_for(province_id));

create policy "staff delete own province tasks"
  on public.tasks for delete
  to authenticated
  using (public.is_admin() or public.is_clerk_for(province_id));

drop policy if exists "staff manage task inheritance" on public.task_inheritance;
drop policy if exists "staff read task inheritance" on public.task_inheritance;
drop policy if exists "staff insert own province inheritance" on public.task_inheritance;
drop policy if exists "staff update own province inheritance" on public.task_inheritance;
drop policy if exists "staff delete own province inheritance" on public.task_inheritance;

create policy "staff read task inheritance"
  on public.task_inheritance for select
  to authenticated
  using (public.is_staff());

create policy "staff insert own province inheritance"
  on public.task_inheritance for insert
  to authenticated
  with check (public.is_admin() or public.is_clerk_for(province_id));

create policy "staff update own province inheritance"
  on public.task_inheritance for update
  to authenticated
  using (public.is_admin() or public.is_clerk_for(province_id))
  with check (public.is_admin() or public.is_clerk_for(province_id));

create policy "staff delete own province inheritance"
  on public.task_inheritance for delete
  to authenticated
  using (public.is_admin() or public.is_clerk_for(province_id));

-- ============================================================
-- 3. 账号列表与创建录入员 RPC
-- ============================================================
create or replace function public.admin_list_staff()
returns jsonb
language plpgsql
stable
security definer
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
        'province_code', public.province_region_code(p.code),
        'province_name', p.name,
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

drop function if exists public.admin_create_clerk(text, text);
drop function if exists public.admin_create_clerk(bigint, text);

create or replace function public.admin_create_clerk(
  p_province_id bigint,
  p_password text
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_province_id bigint := p_province_id;
  v_password text := coalesce(p_password, '');
  v_province_name text;
  v_region_code text;
  v_username text;
  v_email text;
  v_user_id uuid := gen_random_uuid();
  v_now timestamptz := now();
begin
  if not public.is_admin() then
    raise exception '仅管理员可创建录入员账号';
  end if;

  if v_province_id is null then
    raise exception '请选择要分配录入员账号的省份';
  end if;

  select p.name, public.province_region_code(p.code)
    into v_province_name, v_region_code
  from public.provinces p
  where p.id = v_province_id;
  if not found then
    raise exception '省份不存在';
  end if;
  if v_region_code is null or v_region_code !~ '^[0-9]{2}$' then
    raise exception '该省份缺少有效的行政区划代码，无法生成用户名';
  end if;

  if char_length(v_password) < 8 or char_length(v_password) > 72 then
    raise exception '初始密码长度需在 8 到 72 位之间';
  end if;
  if lower(v_password) in ('123456', '12345678', '123456789', 'password', '11111111', '88888888', '87654321') then
    raise exception '不能使用常见弱密码，请设置更复杂的密码';
  end if;

  v_username := v_region_code;
  v_email := lower('clerk' || v_username || '@zyp101.github.io');

  if exists (
    select 1 from public.app_admins
    where role = 'clerk'
      and (province_id = v_province_id
        or lower(email) = v_email
        or lower(coalesce(username, '')) = lower(v_username))
  ) then
    raise exception '该省份已存在录入员账号（用户名 %），请勿重复创建', v_username;
  end if;
  if exists (select 1 from auth.users where lower(email) = v_email) then
    raise exception '用户名 % 对应的登录账号已存在，请先在 Supabase Authentication 中清理后再创建', v_username;
  end if;

  insert into auth.users (
    instance_id, id, aud, role, email, encrypted_password,
    email_confirmed_at, confirmation_token, recovery_token,
    email_change_token_new, email_change,
    raw_app_meta_data, raw_user_meta_data,
    created_at, updated_at, is_sso_user, is_anonymous
  )
  values (
    '00000000-0000-0000-0000-000000000000', v_user_id, 'authenticated', 'authenticated', v_email,
    extensions.crypt(v_password, extensions.gen_salt('bf', 10)),
    v_now, '', '', '', '',
    jsonb_build_object('provider', 'email', 'providers', jsonb_build_array('email')),
    jsonb_build_object(
      'role', 'clerk',
      'username', v_username,
      'province_id', v_province_id,
      'name', '录入员' || v_username,
      'email_verified', true
    ),
    v_now, v_now, false, false
  );

  insert into auth.identities (
    provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at
  )
  values (
    v_user_id::text, v_user_id,
    jsonb_build_object(
      'sub', v_user_id::text,
      'email', v_email,
      'email_verified', true,
      'phone_verified', false
    ),
    'email', null, v_now, v_now
  );

  insert into public.app_admins (email, role, username, province_id)
  values (v_email, 'clerk', v_username, v_province_id);

  return jsonb_build_object(
    'ok', true,
    'role', 'clerk',
    'username', v_username,
    'province_id', v_province_id,
    'province_code', v_region_code,
    'province_name', v_province_name
  );
end;
$$;

drop function if exists public.admin_delete_clerk(text);

create or replace function public.admin_delete_clerk(p_username text)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_username text := trim(coalesce(p_username, ''));
  v_clerk record;
  v_email text;
begin
  if not public.is_admin() then
    raise exception '仅管理员可删除录入员账号';
  end if;
  if v_username = '' then
    raise exception '请输入要删除的录入员用户名';
  end if;

  select a.email, a.username, a.province_id, p.name as province_name
    into v_clerk
  from public.app_admins a
  left join public.provinces p on p.id = a.province_id
  where a.role = 'clerk'
    and lower(coalesce(a.username, '')) = lower(v_username)
  limit 1;
  if not found then
    raise exception '未找到用户名 % 的录入员账号', v_username;
  end if;

  v_email := lower(v_clerk.email);
  delete from auth.identities
    where user_id in (select id from auth.users where lower(email) = v_email);
  delete from auth.users where lower(email) = v_email;
  delete from public.app_admins where lower(email) = v_email and role = 'clerk';

  return jsonb_build_object(
    'ok', true,
    'username', v_clerk.username,
    'province_id', v_clerk.province_id,
    'province_name', v_clerk.province_name
  );
end;
$$;

revoke all on function public.admin_delete_clerk(text) from public;
grant execute on function public.admin_delete_clerk(text) to authenticated;

revoke all on function public.admin_list_staff() from public;
revoke all on function public.admin_create_clerk(bigint, text) from public;
grant execute on function public.admin_list_staff() to authenticated;
grant execute on function public.admin_create_clerk(bigint, text) to authenticated;

notify pgrst, 'reload schema';