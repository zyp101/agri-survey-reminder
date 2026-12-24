-- 统计调查任务提醒 - 业务类型、全部省份及农村调查模板迁移（可重复执行）
-- 前置：已执行 schema.sql、migrate_hardening.sql

-- ============================================================
-- 1. 调查业务表
-- ============================================================
create table if not exists public.survey_types (
  id bigserial primary key,
  name text not null unique,
  code text unique,
  active boolean not null default true,
  sort_order integer not null default 100,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

drop trigger if exists survey_types_set_updated_at on public.survey_types;
create trigger survey_types_set_updated_at
  before update on public.survey_types
  for each row execute function public.set_updated_at();

alter table public.survey_types enable row level security;

drop policy if exists "public read active survey types" on public.survey_types;
create policy "public read active survey types"
  on public.survey_types for select
  to anon
  using (active = true);

drop policy if exists "admin manage survey types" on public.survey_types;
create policy "admin manage survey types"
  on public.survey_types for all
  to authenticated
  using (public.is_admin())
  with check (public.is_admin());

grant select on public.survey_types to anon, authenticated;
grant select, insert, update, delete on public.survey_types to authenticated;
grant all on table public.survey_types to service_role;
grant usage, select on sequence public.survey_types_id_seq to authenticated, service_role;

insert into public.survey_types (name, code, active, sort_order)
values ('农业调查', 'NY', true, 1)
on conflict (name) do nothing;

insert into public.survey_types (name, code, active, sort_order)
values ('农村调查', 'NC', true, 2)
on conflict (name) do nothing;

-- ============================================================
-- 2. 任务 / 订阅 / 发送日志增加业务字段
-- ============================================================
alter table public.tasks
  add column if not exists survey_type_id bigint references public.survey_types(id);
update public.tasks
set survey_type_id = (select id from public.survey_types where code = 'NY')
where survey_type_id is null;
alter table public.tasks alter column survey_type_id set not null;
create index if not exists idx_tasks_survey_type on public.tasks (survey_type_id);

alter table public.subscribers
  add column if not exists survey_type_id bigint references public.survey_types(id);
update public.subscribers
set survey_type_id = (select id from public.survey_types where code = 'NY')
where survey_type_id is null;
alter table public.subscribers alter column survey_type_id set not null;
alter table public.subscribers drop constraint if exists subscribers_email_key;
create unique index if not exists idx_subscribers_email_survey_type
  on public.subscribers (email, survey_type_id);
create index if not exists idx_subscribers_survey_province
  on public.subscribers (survey_type_id, status, province_id);

alter table public.send_log
  add column if not exists survey_type_id bigint references public.survey_types(id);
update public.send_log sl
set survey_type_id = s.survey_type_id
from public.subscribers s
where sl.subscriber_id = s.id and sl.survey_type_id is null;

-- ============================================================
-- 3. 全部省份及新疆生产建设兵团
-- ============================================================
insert into public.provinces (name, code, active, sort_order) values
  ('安徽省', 'AH', true, 1),
  ('北京市', 'BJ', true, 2),
  ('天津市', 'TJ', true, 3),
  ('河北省', 'HE', true, 4),
  ('山西省', 'SX', true, 5),
  ('内蒙古自治区', 'NM', true, 6),
  ('辽宁省', 'LN', true, 7),
  ('吉林省', 'JL', true, 8),
  ('黑龙江省', 'HL', true, 9),
  ('上海市', 'SH', true, 10),
  ('江苏省', 'JS', true, 11),
  ('浙江省', 'ZJ', true, 12),
  ('福建省', 'FJ', true, 13),
  ('江西省', 'JX', true, 14),
  ('山东省', 'SD', true, 15),
  ('河南省', 'HA', true, 16),
  ('湖北省', 'HB', true, 17),
  ('湖南省', 'HN', true, 18),
  ('广东省', 'GD', true, 19),
  ('广西壮族自治区', 'GX', true, 20),
  ('海南省', 'HI', true, 21),
  ('重庆市', 'CQ', true, 22),
  ('四川省', 'SC', true, 23),
  ('贵州省', 'GZ', true, 24),
  ('云南省', 'YN', true, 25),
  ('西藏自治区', 'XZ', true, 26),
  ('陕西省', 'SN', true, 27),
  ('甘肃省', 'GS', true, 28),
  ('青海省', 'QH', true, 29),
  ('宁夏回族自治区', 'NX', true, 30),
  ('新疆维吾尔自治区', 'XJ', true, 31),
  ('新疆生产建设兵团', 'BT', true, 32)
on conflict (name) do nothing;

-- ============================================================
-- 4. 以农业调查为模板复制一份农村调查任务（仅当农村调查尚无任务时）
-- ============================================================
do $$
declare
  v_ny bigint;
  v_nc bigint;
begin
  select id into v_ny from public.survey_types where code = 'NY';
  select id into v_nc from public.survey_types where code = 'NC';
  if v_ny is not null and v_nc is not null
     and not exists (select 1 from public.tasks where survey_type_id = v_nc) then
    insert into public.tasks (
      survey_type_id, table_no, name, content, period, table_type, unit,
      exempt, default_city_md, default_province_md, sort_order, active
    )
    select
      v_nc, table_no, name, content, period, table_type, unit,
      exempt, default_city_md, default_province_md, sort_order, active
    from public.tasks
    where survey_type_id = v_ny
    order by sort_order, id;
  end if;
end;
$$;

-- ============================================================
-- 5. 确认邮件与订阅 RPC 增加业务类型
-- ============================================================
drop function if exists public.send_subscribe_confirmation(text, text, uuid);

create or replace function public.send_subscribe_confirmation(
  p_email text,
  p_province_name text,
  p_token uuid,
  p_survey_type_name text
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
  v_label text;
begin
  select decrypted_secret into v_api_key
  from vault.decrypted_secrets
  where name = 'brevo_api_key'
  limit 1;

  if coalesce(v_api_key, '') = '' then
    raise exception '订阅确认邮件服务尚未配置';
  end if;

  v_label := p_province_name || p_survey_type_name || '任务提醒';
  v_confirm_url := 'https://zyp101.github.io/confirm.html?token=' || p_token::text;
  v_html :=
    '<div style="font-family:-apple-system,BlinkMacSystemFont,''Segoe UI'',''Microsoft YaHei'',sans-serif;max-width:620px;margin:0 auto;padding:20px;color:#111827">'
    || '<div style="background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;border-radius:10px;padding:18px 20px;margin-bottom:18px">'
    || '<div style="font-size:20px;font-weight:700">确认订阅统计调查任务提醒</div></div>'
    || '<div style="background:#f9fafb;border:1px solid #e5e7eb;border-radius:10px;padding:18px 20px">'
    || '<p style="margin:0 0 12px;font-size:14px;line-height:1.7">你正在订阅 <strong>' || replace(replace(v_label, '&', '&amp;'), '<', '&lt;') || '</strong>。</p>'
    || '<p style="margin:0 0 18px;font-size:14px;line-height:1.7">请点击下方按钮确认；确认后才会开始接收紧急任务每日提醒和非紧急任务周报。链接 24 小时内有效。</p>'
    || '<p style="margin:0 0 18px"><a href="' || v_confirm_url || '" style="display:inline-block;background:#4f46e5;color:#fff;text-decoration:none;padding:10px 18px;border-radius:8px;font-size:14px">确认订阅</a></p>'
    || '<p style="margin:0;font-size:12px;color:#6b7280;line-height:1.7">如果这不是你本人的操作，请忽略本邮件，邮箱不会收到任务提醒。退订可在提醒邮件底部操作。</p>'
    || '</div></div>';

  v_text := '确认订阅' || v_label
    || E'\n\n请在 24 小时内打开以下链接确认：\n' || v_confirm_url
    || E'\n\n如果不是你本人的操作，请忽略本邮件。';

  v_payload := jsonb_build_object(
    'sender', jsonb_build_object('email', 'zyp101zyp@gmail.com', 'name', '统计调查任务提醒'),
    'to', jsonb_build_array(jsonb_build_object('email', p_email)),
    'subject', '请确认订阅' || v_label,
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

revoke all on function public.send_subscribe_confirmation(text, text, uuid, text) from public;

drop function if exists public.subscribe_task_reminder(text, bigint, text);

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
  v_existing public.subscribers%rowtype;
  v_found boolean := false;
  v_token uuid := gen_random_uuid();
  v_province_name text;
  v_survey_type_name text;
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

  select name into v_survey_type_name
  from public.survey_types
  where id = p_survey_type_id and active = true;
  if v_survey_type_name is null then
    raise exception '所选业务不存在或未启用';
  end if;

  perform 1 from vault.decrypted_secrets where name = 'brevo_api_key' limit 1;
  if not found then
    raise exception '订阅确认服务尚未配置';
  end if;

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

  select * into v_existing
  from public.subscribers
  where email = v_email and survey_type_id = p_survey_type_id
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
      update public.subscribers
      set pending_province_id = p_province_id,
          confirm_token = v_token,
          confirm_expires_at = now() + interval '24 hours',
          last_subscribe_at = now(),
          updated_at = now()
      where id = v_existing.id;
    else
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
      email, survey_type_id, province_id, status, unsubscribe_token, digest_weekday,
      pending_province_id, confirm_token, confirm_expires_at,
      last_subscribe_at, confirmed_at, unsubscribed_at
    )
    values (
      v_email, p_survey_type_id, p_province_id, 'pending', gen_random_uuid(), v_weekday,
      p_province_id, v_token, now() + interval '24 hours',
      now(), null, null
    );
  end if;

  perform public.send_subscribe_confirmation(v_email, v_province_name, v_token, v_survey_type_name);

  return jsonb_build_object('ok', true, 'status', 'confirmation_sent');
end;
$$;

revoke all on function public.subscribe_task_reminder(text, bigint, text, bigint) from public;
grant execute on function public.subscribe_task_reminder(text, bigint, text, bigint) to anon, authenticated;

drop function if exists public.confirm_task_reminder(uuid);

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
  select name into v_survey_type_name from public.survey_types where id = v_row.survey_type_id;

  return jsonb_build_object(
    'ok', true,
    'province_name', coalesce(v_province_name, ''),
    'survey_type_name', coalesce(v_survey_type_name, '')
  );
end;
$$;

revoke all on function public.confirm_task_reminder(uuid) from public;
grant execute on function public.confirm_task_reminder(uuid) to anon, authenticated;

-- 重新加载 PostgREST schema 缓存
notify pgrst, 'reload schema';