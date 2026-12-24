-- 统计调查任务提醒 - 管理员创建录入员账号（可重复执行）
-- 说明：管理员登录后台后，可通过 admin_create_clerk RPC 创建 Supabase Auth 账号并分配 clerk 角色；
--       service_role key 不下发到前端，所有校验和写入都在 security definer 函数内完成。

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
        'email', a.email,
        'role', a.role,
        'created_at', u.created_at
      )
      order by a.role, a.email
    ),
    '[]'::jsonb
  )
  into v_rows
  from public.app_admins a
  left join auth.users u on lower(u.email) = lower(a.email);

  return v_rows;
end;
$$;

create or replace function public.admin_create_clerk(
  p_email text,
  p_password text
)
returns jsonb
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_email text := lower(trim(coalesce(p_email, '')));
  v_password text := coalesce(p_password, '');
  v_user_id uuid := gen_random_uuid();
  v_now timestamptz := now();
begin
  if not public.is_admin() then
    raise exception '仅管理员可创建录入员账号';
  end if;

  if v_email !~ '^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$' then
    raise exception '邮箱格式不正确';
  end if;

  if char_length(v_password) < 8 or char_length(v_password) > 72 then
    raise exception '密码长度需在 8 到 72 位之间';
  end if;
  if v_password !~ '[A-Za-z]' or v_password !~ '[0-9]' then
    raise exception '密码至少包含字母和数字';
  end if;

  if exists (select 1 from public.app_admins where lower(email) = v_email) then
    raise exception '该邮箱已在后台账号表中，请勿重复创建';
  end if;
  if exists (select 1 from auth.users where lower(email) = v_email) then
    raise exception '该邮箱已存在登录账号，请更换邮箱';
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
    jsonb_build_object('role', 'clerk', 'name', '录入员', 'email_verified', true),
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

  insert into public.app_admins (email, role)
  values (v_email, 'clerk');

  return jsonb_build_object('ok', true, 'email', v_email, 'role', 'clerk');
end;
$$;

revoke all on function public.admin_list_staff() from public;
revoke all on function public.admin_create_clerk(text, text) from public;
grant execute on function public.admin_list_staff() to authenticated;
grant execute on function public.admin_create_clerk(text, text) to authenticated;

notify pgrst, 'reload schema';