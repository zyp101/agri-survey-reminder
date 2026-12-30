-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 立即失效旧登录令牌（可重复执行）
-- 1. app_admins 记录 credentials_changed_at；重置/修改密码时更新为当前时间；
-- 2. 所有后台鉴权函数校验 JWT iat：早于 credentials_changed_at 的旧 access token 立即失效；
-- 3. 前端修改自己的密码后调用 staff_mark_credentials_changed()，同时使旧会话失效。

alter table public.app_admins
  add column if not exists credentials_changed_at timestamptz;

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
      and (
        a.credentials_changed_at is null
        or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
      )
      and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  );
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
    'province_code', public.province_region_code(p.code),
    'province_name', p.name
  )
  from public.app_admins a
  left join public.provinces p on p.id = a.province_id
  where lower(a.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
    and (
      a.credentials_changed_at is null
      or coalesce((auth.jwt() ->> 'iat')::numeric, 0) >= ceil(extract(epoch from a.credentials_changed_at))
    )
    and extract(epoch from now()) - coalesce((auth.jwt() ->> 'iat')::numeric, 0) <= 900
  limit 1;
$$;

revoke all on function public.is_admin() from public;
revoke all on function public.is_staff() from public;
revoke all on function public.is_clerk_for(bigint) from public;
revoke all on function public.get_my_scope() from public;
grant execute on function public.is_admin() to authenticated;
grant execute on function public.is_staff() to authenticated;
grant execute on function public.is_clerk_for(bigint) to authenticated;
grant execute on function public.get_my_scope() to authenticated;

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

  -- 使该账号此前的登录会话失效；配合上面的 iat 校验，旧 access token 也立即失效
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
     set credentials_changed_at = now()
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

revoke all on function public.staff_mark_credentials_changed() from public;
grant execute on function public.staff_mark_credentials_changed() to authenticated;

notify pgrst, 'reload schema';