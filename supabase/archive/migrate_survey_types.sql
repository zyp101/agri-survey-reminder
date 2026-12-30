-- ============================================================\r\n-- 【已归档，请勿重跑】历史迁移/脚本，仅作记录保留。\r\n-- 现行唯一初始化/结构收敛脚本：supabase/init_current.sql\r\n-- 重跑旧迁移可能覆盖现行权限、订阅验证或约束配置，导致越权或功能回退。\r\n-- ============================================================\r\n\r\n-- 统计调查任务提醒 - 业务类型、全部省份及农村调查模板迁移（可重复执行）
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
-- 4. 历史订阅确认 RPC 已移除
-- ============================================================
-- 订阅确认逻辑已废弃；最终“提交即生效”的 subscribe_task_reminder 由 migrate_direct_subscribe.sql 统一创建。
-- 本文件不再重定义订阅函数，避免重复执行时覆盖现行“提交即生效”逻辑。

notify pgrst, 'reload schema';
