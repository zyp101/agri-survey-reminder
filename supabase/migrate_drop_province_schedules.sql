-- 清理已经不再使用的分省时间覆盖表（当前统一使用任务库默认时间）
drop table if exists public.province_schedules cascade;

notify pgrst, 'reload schema';