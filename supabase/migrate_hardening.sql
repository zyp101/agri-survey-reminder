-- 农业调查任务提醒 - 安全加固迁移（可重复执行）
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
-- 3. 发送确认邮件（内部调用）
-- ============================================================
create or replace function public.send_subscribe_confirmation(
  p_email text,
  p_province_name text,
  p_token uuid
)
returns void
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_api_key text;
  v_confirm_url text;
  v_html text;
  v_text text;
  v_payload jsonb;
begin
  select decrypted_secret into v_api_key
  from vault.decrypted_secrets
  where name = 'brevo_api_key'
  limit 1;

  if coalesce(v_api_key, '') = '' then
    raise exception '订阅确认邮件服务尚未配置';
  end if;

  v_confirm_url := 'https://zyp101.github.io/confirm.html?token=' || p_token::text;
  v_html :=
    '<div style="font-family:-apple-system,BlinkMacSystemFont,''Segoe UI'',''Microsoft YaHei'',sans-serif;max-width:620px;margin:0 auto;padding:20px;color:#111827">'
    || '<div style="background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;border-radius:10px;padding:18px 20px;margin-bottom:18px">'
    || '<div style="font-size:20px;font-weight:700">确认订阅农业调查任务提醒</div></div>'
    || '<div style="background:#f9fafb;border:1px solid #e5e7eb;border-radius:10px;padding:18px 20px">'
    || '<p style="margin:0 0 12px;font-size:14px;line-height:1.7">你正在订阅 <strong>' || replace(replace(p_province_name, '&', '&amp;'), '<', '&lt;') || '</strong> 的农业调查任务提醒。</p>'
    || '<p style="margin:0 0 18px;font-size:14px;line-height:1.7">请点击下方按钮确认；确认后才会开始接收紧急任务每日提醒和非紧急任务周报。链接 24 小时内有效。</p>'
    || '<p style="margin:0 0 18px"><a href="' || v_confirm_url || '" style="display:inline-block;background:#4f46e5;color:#fff;text-decoration:none;padding:10px 18px;border-radius:8px;font-size:14px">确认订阅</a></p>'
    || '<p style="margin:0;font-size:12px;color:#6b7280;line-height:1.7">如果这不是你本人的操作，请忽略本邮件，邮箱不会收到任务提醒。退订可在提醒邮件底部操作。</p>'
    || '</div></div>';

  v_text := '确认订阅' || p_province_name || '农业调查任务提醒'
    || E'\n\n请在 24 小时内打开以下链接确认：\n' || v_confirm_url
    || E'\n\n如果不是你本人的操作，请忽略本邮件。';

  v_payload := jsonb_build_object(
    'sender', jsonb_build_object('email', 'zyp101zyp@gmail.com', 'name', '农业调查任务提醒'),
    'to', jsonb_build_array(jsonb_build_object('email', p_email)),
    'subject', '请确认订阅' || p_province_name || '农业调查任务提醒',
    'htmlContent', v_html,
    'textContent', v_text
  );

  perform net.http_post(
    url := 'https://api.brevo.com/v3/smtp/email',
    body := v_payload,
    headers := jsonb_build_object(
      'api-key', v_api_key,
      'Content-Type', 'application/json',
      'Accept', 'application/json'
    ),
    timeout_milliseconds := 10000
  );
end;
$$;

revoke all on function public.send_subscribe_confirmation(text, text, uuid) from public;
-- 只允许内部 security definer 函数调用，不向 anon/authenticated 授权

-- ============================================================
-- 4. 订阅 RPC（匿名可调用）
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
  v_existing public.subscribers%rowtype;
  v_found boolean := false;
  v_token uuid := gen_random_uuid();
  v_province_name text;
  v_email_hash text;
  v_ip text := '';
  v_ip_hash text := '';
  v_count integer;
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

  -- 先确认确认邮件服务已配置
  perform 1 from vault.decrypted_secrets where name = 'brevo_api_key' limit 1;
  if not found then
    raise exception '订阅确认服务尚未配置';
  end if;

  -- 频率限制：邮箱每小时 3 次、IP 每小时 20 次
  begin
    v_ip := coalesce(current_setting('request.headers', true)::jsonb ->> 'x-forwarded-for', '');
  exception when others then
    v_ip := '';
  end;
  v_ip := trim(split_part(v_ip, ',', 1));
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

  insert into public.subscribe_rate_events (email_hash, ip_hash)
  values (v_email_hash, v_ip_hash);

  -- 已有订阅判断
  select * into v_existing
  from public.subscribers
  where email = v_email
  for update;
  v_found := found;

  if v_found
     and v_existing.status = 'active'
     and v_existing.province_id = p_province_id
     and (v_existing.pending_province_id is null or v_existing.pending_province_id = p_province_id) then
    return jsonb_build_object('ok', true, 'status', 'already_active');
  end if;

  v_weekday := ((abs(hashtext(v_email)) % 7) + 1)::smallint;

  if v_found then
    if v_existing.status = 'active' then
      -- 已确认的老订阅更换省份：确认前保持原省份生效，避免被恶意停发
      update public.subscribers
      set pending_province_id = p_province_id,
          confirm_token = v_token,
          confirm_expires_at = now() + interval '24 hours',
          last_subscribe_at = now(),
          updated_at = now()
      where id = v_existing.id;
    else
      -- 新订阅或已退订邮箱：状态先置为 pending，确认后才开始发送
      update public.subscribers
      set status = 'pending',
          pending_province_id = p_province_id,
          confirm_token = v_token,
          confirm_expires_at = now() + interval '24 hours',
          digest_weekday = v_weekday,
          unsubscribed_at = null,
          last_subscribe_at = now(),
          updated_at = now()
      where id = v_existing.id;
    end if;
  else
    insert into public.subscribers (
      email, province_id, status, unsubscribe_token, digest_weekday,
      pending_province_id, confirm_token, confirm_expires_at,
      last_subscribe_at, confirmed_at, unsubscribed_at
    )
    values (
      v_email, p_province_id, 'pending', gen_random_uuid(), v_weekday,
      p_province_id, v_token, now() + interval '24 hours',
      now(), null, null
    );
  end if;

  perform public.send_subscribe_confirmation(v_email, v_province_name, v_token);

  return jsonb_build_object('ok', true, 'status', 'confirmation_sent');
end;
$$;

revoke all on function public.subscribe_task_reminder(text, bigint, text) from public;
grant execute on function public.subscribe_task_reminder(text, bigint, text) to anon, authenticated;

-- 兼容旧的确认函数名：省略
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

  update public.subscribers
  set status = 'active',
      province_id = v_province_id,
      pending_province_id = null,
      confirmed_at = coalesce(confirmed_at, now()),
      confirm_token = null,
      confirm_expires_at = null,
      unsubscribed_at = null,
      last_subscribe_at = now(),
      updated_at = now()
  where id = v_row.id;

  select name into v_province_name from public.provinces where id = v_province_id;

  return jsonb_build_object('ok', true, 'province_name', coalesce(v_province_name, ''));
end;
$$;

revoke all on function public.confirm_task_reminder(uuid) from public;
grant execute on function public.confirm_task_reminder(uuid) to anon, authenticated;