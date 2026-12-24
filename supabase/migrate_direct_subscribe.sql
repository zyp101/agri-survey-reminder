-- 统计调查任务提醒 - 订阅改为“提交即生效”（可重复执行）
-- 说明：不再发送订阅确认邮件，提交后订阅状态直接为 active，并立即纳入提醒发送；
-- 取消订阅统一使用每封提醒邮件底部的 unsubscribe_token 链接。

-- 旧的待确认订阅按新规则直接转为生效，避免历史提交丢失
update public.subscribers
set status = 'active',
    province_id = coalesce(pending_province_id, province_id),
    pending_province_id = null,
    confirm_token = null,
    confirm_expires_at = null,
    confirmed_at = coalesce(confirmed_at, now()),
    unsubscribed_at = null,
    updated_at = now()
where status = 'pending';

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

  -- 频率限制：同一邮箱每小时最多 3 次，同一 IP 每小时最多 20 次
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

  if v_found and v_existing.status = 'active' and v_existing.province_id = p_province_id then
    return jsonb_build_object('ok', true, 'status', 'already_active');
  end if;

  v_weekday := ((abs(hashtext(v_email)) % 7) + 1)::smallint;

  if v_found then
    -- 已存在记录：无论是老订阅、待确认还是已退订，提交后立即生效
    update public.subscribers
    set status = 'active',
        province_id = p_province_id,
        pending_province_id = null,
        confirm_token = null,
        confirm_expires_at = null,
        digest_weekday = v_weekday,
        confirmed_at = coalesce(confirmed_at, now()),
        unsubscribed_at = null,
        last_subscribe_at = now(),
        updated_at = now()
    where id = v_existing.id;
  else
    insert into public.subscribers (
      email, survey_type_id, province_id, status, unsubscribe_token, digest_weekday,
      pending_province_id, confirm_token, confirm_expires_at,
      last_subscribe_at, confirmed_at, unsubscribed_at
    )
    values (
      v_email, p_survey_type_id, p_province_id, 'active', gen_random_uuid(), v_weekday,
      null, null, null,
      now(), now(), null
    );
  end if;

  return jsonb_build_object('ok', true, 'status', 'subscribed');
end;
$$;

revoke all on function public.subscribe_task_reminder(text, bigint, text, bigint) from public;
grant execute on function public.subscribe_task_reminder(text, bigint, text, bigint) to anon, authenticated;

notify pgrst, 'reload schema';