-- 统计调查任务提醒 - 单任务库与任务继承迁移（可重复执行）
-- 前置：已执行 migrate_survey_types.sql
-- 目标：系统中只保留“安徽省 · 农业调查”任务库；其他省份和业务通过 task_inheritance 继承该任务库。

-- 1. 任务表增加归属省份，并清理非“安徽省农业调查”的重复任务
alter table public.tasks
  add column if not exists province_id bigint references public.provinces(id);

do $$
declare
  v_ah bigint;
  v_ny bigint;
begin
  select id into v_ah from public.provinces where code = 'AH';
  select id into v_ny from public.survey_types where code = 'NY';
  if v_ah is null or v_ny is null then
    raise exception '缺少安徽省或农业调查基础数据';
  end if;

  update public.tasks set province_id = v_ah where province_id is null;
  delete from public.tasks
  where not (province_id = v_ah and survey_type_id = v_ny);
end;
$$;

alter table public.tasks alter column province_id set not null;
create index if not exists idx_tasks_province_survey
  on public.tasks (province_id, survey_type_id);

-- 2. 省份 + 业务 -> 继承来源（省份 + 业务）
create table if not exists public.task_inheritance (
  province_id bigint not null references public.provinces(id) on delete cascade,
  survey_type_id bigint not null references public.survey_types(id) on delete cascade,
  source_province_id bigint not null references public.provinces(id) on delete cascade,
  source_survey_type_id bigint not null references public.survey_types(id) on delete cascade,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (province_id, survey_type_id),
  constraint task_inheritance_not_self
    check (province_id <> source_province_id or survey_type_id <> source_survey_type_id)
);

drop trigger if exists task_inheritance_set_updated_at on public.task_inheritance;
create trigger task_inheritance_set_updated_at
  before update on public.task_inheritance
  for each row execute function public.set_updated_at();

alter table public.task_inheritance enable row level security;

drop policy if exists "public read task inheritance" on public.task_inheritance;
create policy "public read task inheritance"
  on public.task_inheritance for select
  to anon
  using (true);

drop policy if exists "admin manage task inheritance" on public.task_inheritance;
create policy "admin manage task inheritance"
  on public.task_inheritance for all
  to authenticated
  using (public.is_admin())
  with check (public.is_admin());

grant select on public.task_inheritance to anon, authenticated;
grant select, insert, update, delete on public.task_inheritance to authenticated;
grant all on table public.task_inheritance to service_role;

-- 3. 默认：除“安徽省 · 农业调查”外，全部省份和业务继承“安徽省 · 农业调查”
insert into public.task_inheritance (
  province_id, survey_type_id, source_province_id, source_survey_type_id
)
select p.id, t.id, ah.id, ny.id
from public.provinces p
cross join public.survey_types t
cross join (select id from public.provinces where code = 'AH') ah
cross join (select id from public.survey_types where code = 'NY') ny
where not (p.id = ah.id and t.id = ny.id)
on conflict (province_id, survey_type_id) do nothing;

notify pgrst, 'reload schema';