-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 录入员密码管理（可重复执行）
-- 1. 创建录入员时必须由管理员设置初始密码（不再固定默认密码 123456）；
-- 2. 管理员可重置录入员密码；重置后旧登录会话失效。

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

  if char_length(v_password) < 8 or char_length(v_password) > 72 then
    raise exception '初始密码长度需在 8 到 72 位之间';
  end if;
  if lower(v_password) in ('123456', '12345678', '123456789', 'password', '11111111', '88888888', '87654321') then
    raise exception '不能使用常见弱密码，请设置更复杂的密码';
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

revoke all on function public.admin_create_clerk(bigint, text) from public;
grant execute on function public.admin_create_clerk(bigint, text) to authenticated;

create or replace function public.admin_reset_clerk_password(
  p_username text,
  p_password text
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_username text := lower(trim(coalesce(p_username, '')));
  v_password text := coalesce(p_password, '');
  v_clerk record;
  v_user_id uuid;
begin
  if not public.is_admin() then
    raise exception '仅管理员可重置录入员密码';
  end if;
  if v_username = '' then
    raise exception '请选择要重置密码的录入员账号';
  end if;
  if char_length(v_password) < 8 or char_length(v_password) > 72 then
    raise exception '新密码长度需在 8 到 72 位之间';
  end if;
  if lower(v_password) in ('123456', '12345678', '123456789', 'password', '11111111', '88888888', '87654321') then
    raise exception '不能使用常见弱密码，请设置更复杂的密码';
  end if;

  select a.email, a.username, a.province_id, p.name as province_name
    into v_clerk
  from public.app_admins a
  left join public.provinces p on p.id = a.province_id
  where a.role = 'clerk'
    and lower(coalesce(a.username, '')) = v_username
  limit 1;
  if not found then
    raise exception '未找到用户名 % 的录入员账号', v_username;
  end if;

  select u.id into v_user_id
  from auth.users u
  where lower(u.email) = lower(v_clerk.email)
  limit 1;
  if v_user_id is null then
    raise exception '录入员 % 对应的登录账号不存在', v_username;
  end if;

  update auth.users
     set encrypted_password = extensions.crypt(v_password, extensions.gen_salt('bf', 10)),
         updated_at = now()
   where id = v_user_id;

  update public.app_admins
     set credentials_changed_at = now()
   where role = 'clerk'
     and lower(coalesce(username, '')) = v_username;

  -- 使该账号此前的登录会话失效；配合 iat 校验，旧 access token 立即失效
  delete from auth.sessions where user_id = v_user_id;

  return jsonb_build_object(
    'ok', true,
    'username', v_clerk.username,
    'province_id', v_clerk.province_id,
    'province_name', v_clerk.province_name
  );
end;
$$;

revoke all on function public.admin_reset_clerk_password(text, text) from public;
grant execute on function public.admin_reset_clerk_password(text, text) to authenticated;

notify pgrst, 'reload schema';