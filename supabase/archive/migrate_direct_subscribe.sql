-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 订阅改为“提交即生效”（可重复执行；须在 migrate_audit_fixes.sql 之后执行）
-- 说明：
-- 1. 不再发送订阅确认邮件，提交后订阅状态直接为 active，并立即纳入提醒发送；
-- 2. 取消订阅统一使用每封提醒邮件底部的 unsubscribe_token 链接；
-- 3. 无论新订阅还是已存在订阅，统一返回 subscribed，避免暴露邮箱订阅状态；
-- 4. 使用 ON CONFLICT 原子写入，避免并发首次订阅时出现唯一键冲突。

-- 旧的待确认订阅按新规则直接转为生效，避免历史提交丢失
update public.subscribers
set status = 'active',
    province_id = coalesce(pending_province_id, province_id),
    pending_province_id = null,
    confirm_token = null,
    confirm_expires_at = null,
    confirmed_at = coalesce(confirmed_at, now()),
    unsubscribed_at = null,
    failure_count = 0,
    last_error = null,
    updated_at = now()
where status = 'pending';

-- 清理旧的 3 参数订阅 RPC（若存在）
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

  v_weekday := ((abs(hashtext(v_email)) % 7) + 1)::smallint;

  insert into public.subscribers (
    email, survey_type_id, province_id, status, unsubscribe_token, digest_weekday,
    pending_province_id, confirm_token, confirm_expires_at,
    last_subscribe_at, confirmed_at, unsubscribed_at,
    failure_count, last_error, last_sent_at
  )
  values (
    v_email, p_survey_type_id, p_province_id, 'active', gen_random_uuid(), v_weekday,
    null, null, null,
    now(), now(), null,
    0, null, null
  )
  on conflict (email, survey_type_id) do update set
    province_id = excluded.province_id,
    status = 'active',
    unsubscribe_token = excluded.unsubscribe_token,
    digest_weekday = excluded.digest_weekday,
    pending_province_id = null,
    confirm_token = null,
    confirm_expires_at = null,
    confirmed_at = coalesce(public.subscribers.confirmed_at, now()),
    unsubscribed_at = null,
    last_subscribe_at = now(),
    failure_count = 0,
    last_error = null,
    updated_at = now();

  -- 统一返回通用结果，不区分“新订阅/已存在/换了省份”，减少邮箱枚举。
  return jsonb_build_object('ok', true, 'status', 'subscribed');
end;
$$;

revoke all on function public.subscribe_task_reminder(text, bigint, text, bigint) from public;
grant execute on function public.subscribe_task_reminder(text, bigint, text, bigint) to anon, authenticated;

notify pgrst, 'reload schema';