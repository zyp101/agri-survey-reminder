-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 任务继承统一为“同业务跨省继承”迁移（可重复执行）
-- 规则：某省 A 业务只能继承另一个省的 A 业务；不能继承自己。
-- 目标：清理跨业务继承，为有任务的业务补齐其他省份的同业务默认继承，并加数据库约束。

-- 初始化标记表：存在 default_inheritance_seeded 后，重跑本文件不会再恢复默认继承。
create table if not exists public.app_meta (
  key text primary key,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

-- 1. 清理跨业务继承
delete from public.task_inheritance
where survey_type_id <> source_survey_type_id;

-- 2. 清理“自己继承自己”或指向来源省份不存在的异常数据
delete from public.task_inheritance ti
where ti.province_id = ti.source_province_id
   or not exists (
     select 1 from public.provinces p where p.id = ti.source_province_id
   );

-- 3. 为每个已有启用任务的业务，给其他省份补齐同业务默认继承（优先任务数最多的来源省份）
-- 仅在首次初始化时执行；重跑不会再恢复已删除的默认继承。
do $$
begin
  if exists (select 1 from public.app_meta where key = 'default_inheritance_seeded') then
    return;
  end if;

  insert into public.task_inheritance (
    province_id, survey_type_id, source_province_id, source_survey_type_id
  )
  select p.id, t.id, src.province_id, t.id
  from public.provinces p
  cross join public.survey_types t
  join lateral (
    select tk.province_id, count(*) as task_count
    from public.tasks tk
    where tk.survey_type_id = t.id
      and tk.active = true
    group by tk.province_id
    order by task_count desc, tk.province_id asc
    limit 1
  ) src on src.province_id <> p.id
  where not exists (
    select 1
    from public.task_inheritance ti
    where ti.province_id = p.id
      and ti.survey_type_id = t.id
  )
  on conflict (province_id, survey_type_id) do nothing;

  insert into public.app_meta (key, value)
  values ('default_inheritance_seeded', jsonb_build_object('seeded_at', now()))
  on conflict (key) do nothing;
end;
$$;

-- 4. 约束：来源业务必须等于目标业务（配合 task_inheritance_not_self 即不能继承自己）
alter table public.task_inheritance
  drop constraint if exists task_inheritance_same_business;
alter table public.task_inheritance
  add constraint task_inheritance_same_business
  check (survey_type_id = source_survey_type_id);

notify pgrst, 'reload schema';