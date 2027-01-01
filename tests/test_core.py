import unittest
from datetime import date

from agri_reminder.render import render_email
from agri_reminder.tasks import build_task_views, choose_email_kind, sort_candidates, split_views
from agri_reminder.timeutil import next_occurrence


class TimeUtilTests(unittest.TestCase):
    def test_same_year_and_next_year(self):
        self.assertEqual(next_occurrence("12-25", date(2026, 12, 22)), date(2026, 12, 25))
        self.assertEqual(next_occurrence("07-20", date(2026, 12, 22)), date(2027, 7, 20))

    def test_today_is_included(self):
        self.assertEqual(next_occurrence("12-22", date(2026, 12, 22)), date(2026, 12, 22))

    def test_leap_day_falls_back_in_non_leap_year(self):
        self.assertEqual(next_occurrence("02-29", date(2026, 3, 1)), date(2027, 2, 28))

    def test_invalid_md(self):
        self.assertIsNone(next_occurrence("13-40", date(2026, 1, 1)))
        self.assertIsNone(next_occurrence("02-30", date(2026, 1, 1)))
        self.assertIsNone(next_occurrence("04-31", date(2026, 1, 1)))


class TaskLogicTests(unittest.TestCase):
    def setUp(self):
        self.tasks = [
            {
                "id": 1,
                "table_no": "A204表",
                "name": "早稻产量预计",
                "content": "早稻",
                "period": "季节报",
                "unit": "总队",
                "exempt": False,
                "default_city_md": "07-20",
                "default_province_md": "07-25",
                "sort_order": 1,
                "active": True,
            },
            {
                "id": 2,
                "table_no": "A101表",
                "name": "农户耕地流转",
                "content": "",
                "period": "年报",
                "unit": "全部县",
                "exempt": True,
                "default_city_md": None,
                "default_province_md": None,
                "sort_order": 2,
                "active": True,
            },
        ]

    def test_schedule_override_and_exempt(self):
        today = date(2026, 7, 18)
        views = build_task_views(
            self.tasks,
            {1: {"city_md": "07-19", "province_md": None, "exempt_override": None}},
            today,
        )
        urgent, nonurgent, exempt = split_views(views)
        self.assertEqual(len(urgent), 1)
        self.assertEqual(urgent[0]["deadline"], date(2026, 7, 19))
        self.assertEqual(len(exempt), 1)

        views2 = build_task_views(
            self.tasks,
            {1: {"exempt_override": True}},
            today,
        )
        urgent2, nonurgent2, exempt2 = split_views(views2)
        self.assertEqual(len(urgent2), 0)
        self.assertEqual(len(exempt2), 2)

    def test_weekly_choice(self):
        today = date(2026, 12, 21)  # Monday
        self.assertEqual(today.isoweekday(), 1)
        urgent = [{"days_left": 2}]
        nonurgent = [{"days_left": 20}]
        self.assertEqual(choose_email_kind(urgent, nonurgent, today, 1), "urgent_weekly")
        self.assertEqual(choose_email_kind(urgent, nonurgent, today, 2), "urgent")
        self.assertEqual(choose_email_kind([], nonurgent, today, 1), "weekly")
        self.assertIsNone(choose_email_kind([], nonurgent, today, 2))

    def test_urgent_sorted_before_weekly(self):
        candidates = [
            {"kind": "weekly", "subscriber": {"id": 2}, "urgent": [], "nonurgent": [{"days_left": 10}]},
            {"kind": "urgent", "subscriber": {"id": 1}, "urgent": [{"days_left": 3}], "nonurgent": []},
        ]
        ordered = sort_candidates(candidates)
        self.assertEqual(ordered[0]["subscriber"]["id"], 1)

    def test_same_priority_prefers_least_recently_sent(self):
        candidates = [
            {"kind": "urgent", "subscriber": {"id": 1, "last_sent_at": "2026-12-24T00:00:00+00:00"}, "urgent": [{"days_left": 3}], "nonurgent": []},
            {"kind": "urgent", "subscriber": {"id": 2, "last_sent_at": "2026-12-20T00:00:00+00:00"}, "urgent": [{"days_left": 3}], "nonurgent": []},
            {"kind": "urgent", "subscriber": {"id": 3, "last_sent_at": None}, "urgent": [{"days_left": 3}], "nonurgent": []},
        ]
        ordered = sort_candidates(candidates)
        self.assertEqual([c["subscriber"]["id"] for c in ordered], [3, 2, 1])

    def test_render_email_contains_unsubscribe(self):
        views = build_task_views(self.tasks, {}, date(2026, 7, 18))
        urgent, nonurgent, exempt = split_views(views)
        subject, html, text = render_email(
            province_name="安徽省",
            today=date(2026, 7, 18),
            kind="urgent",
            urgent=urgent,
            nonurgent=nonurgent,
            exempt=exempt,
            unsubscribe_url="https://zyp101.github.io/unsubscribe.html?token=abc",
        )
        self.assertIn("安徽省", subject)
        self.assertIn("unsubscribe.html?token=abc", html)
        self.assertIn("取消订阅", html)
        self.assertIn(
            "取消订阅（点击并确认后仅取消该业务订阅）：https://zyp101.github.io/unsubscribe.html?token=abc",
            text,
        )
        self.assertIn("早稻产量预计", html)

    def test_urgent_window_starts_10_days_before_city_and_runs_to_province_deadline(self):
        task = {
            "id": 201,
            "table_no": "",
            "name": "测试任务",
            "content": "",
            "period": "季报",
            "unit": "总队",
            "exempt": False,
            "default_city_md": "01-20",
            "default_province_md": "02-05",
            "sort_order": 1,
            "active": True,
        }
        cases = [
            (date(2027, 1, 9), "upcoming", date(2027, 1, 20), 11),
            (date(2027, 1, 10), "urgent", date(2027, 1, 20), 10),
            (date(2027, 1, 25), "urgent", date(2027, 2, 5), 11),
            (date(2027, 2, 5), "urgent", date(2027, 2, 5), 0),
        ]
        for today, expected_kind, expected_deadline, expected_days in cases:
            views = build_task_views([task], {}, today)
            self.assertEqual(views[0]["kind"], expected_kind, today)
            self.assertEqual(views[0]["deadline"], expected_deadline, today)
            self.assertEqual(views[0]["days_left"], expected_days, today)

    def test_urgent_window_without_city_starts_10_days_before_province(self):
        task = {
            "id": 202,
            "table_no": "",
            "name": "仅省级节点任务",
            "content": "",
            "period": "季报",
            "unit": "总队",
            "exempt": False,
            "default_city_md": None,
            "default_province_md": "02-05",
            "sort_order": 1,
            "active": True,
        }
        before = build_task_views([task], {}, date(2027, 1, 25))
        self.assertEqual(before[0]["kind"], "upcoming")
        self.assertEqual(before[0]["days_left"], 11)
        start_day = build_task_views([task], {}, date(2027, 1, 26))
        self.assertEqual(start_day[0]["kind"], "urgent")
        self.assertEqual(start_day[0]["days_left"], 10)

    def test_staged_deadline_uses_upcoming_province_after_city_passed(self):
        task = {
            "id": 161,
            "table_no": "",
            "name": "四季度主要畜禽监测",
            "content": "市县上报：12月26日-12月30日；省级上报：1月3日前",
            "period": "季报",
            "unit": "总队",
            "exempt": False,
            "default_city_md": "12-30",
            "default_province_md": "01-03",
            "sort_order": 1,
            "active": True,
        }
        # 市县节点刚过、省级节点未到：应继续按省级节点提醒。
        views = build_task_views([task], {}, date(2026, 12, 31))
        urgent, nonurgent, exempt = split_views(views)
        self.assertEqual(len(urgent), 1)
        self.assertEqual(urgent[0]["deadline"], date(2027, 1, 3))
        self.assertEqual(urgent[0]["deadline_stage"], "province")
        self.assertEqual(urgent[0]["days_left"], 3)

        # 市县节点当天，仍优先按市县节点。
        views_same_day = build_task_views([task], {}, date(2026, 12, 30))
        urgent_same_day, _, _ = split_views(views_same_day)
        self.assertEqual(urgent_same_day[0]["deadline"], date(2026, 12, 30))
        self.assertEqual(urgent_same_day[0]["deadline_stage"], "city")

    def test_render_escapes_table_no_once(self):
        views = build_task_views(
            [{**self.tasks[0], "table_no": "A&B<1>", "period": "季&节", "unit": "总队<1>"}],
            {},
            date(2026, 7, 18),
        )
        urgent, nonurgent, exempt = split_views(views)
        subject, html, text = render_email(
            province_name="安徽省",
            today=date(2026, 7, 18),
            kind="urgent",
            urgent=urgent,
            nonurgent=nonurgent,
            exempt=exempt,
        )
        self.assertIn("A&amp;B&lt;1&gt;", html)
        self.assertIn("季&amp;节 · 总队&lt;1&gt;", html)
        self.assertNotIn("&amp;amp;", html)

    def test_monitor_verification_heartbeat_and_backlog(self):
        from datetime import datetime, timezone
        from agri_reminder.monitor import (
            evaluate_verification_details,
            evaluate_verification_backlog,
        )

        now = datetime(2026, 12, 31, 1, 30, tzinfo=timezone.utc)
        self.assertEqual(
            [c for c, _ in evaluate_verification_details(None, now)],
            ["verification_heartbeat_missing"],
        )
        fresh = {"value": {"finished_at": "2026-12-31T01:25:00+00:00", "failed": 0, "state_failed": 0, "invalid": 0, "rate_limited": False}}
        self.assertEqual(evaluate_verification_details(fresh, now, 30), [])
        stale = {"value": {"finished_at": "2026-12-31T00:30:00+00:00", "failed": 1, "rate_limited": True}}
        codes = [c for c, _ in evaluate_verification_details(stale, now, 30)]
        self.assertIn("verification_heartbeat_stale", codes)
        self.assertIn("verification_send_failed", codes)
        self.assertIn("verification_rate_limited", codes)
        backlog = [{"last_subscribe_at": "2026-12-31T01:00:00+00:00"}]
        self.assertEqual(
            [c for c, _ in evaluate_verification_backlog(backlog, now, 15)],
            ["verification_backlog"],
        )
        recent = [{"last_subscribe_at": "2026-12-31T01:25:00+00:00"}]
        self.assertEqual(evaluate_verification_backlog(recent, now, 15), [])

    def test_recipient_failure_detection(self):
        from agri_reminder.reminder import _is_recipient_failure
        self.assertTrue(_is_recipient_failure(RuntimeError("Brevo 返回 400: Invalid email address")))
        self.assertFalse(_is_recipient_failure(RuntimeError("Brevo 返回 400: sender is invalid")))
        self.assertFalse(_is_recipient_failure(RuntimeError("Brevo 返回 401: unauthorized")))
        self.assertFalse(_is_recipient_failure(RuntimeError("Brevo 网络错误：timeout")))


class InheritanceTests(unittest.TestCase):
    def test_own_tasks_used_first(self):
        from agri_reminder.reminder import _resolve_tasks
        libs = {(1, 1): [{"id": 1}], (3, 1): [{"id": 9}]}
        links = {(3, 1): (1, 1)}
        self.assertEqual(_resolve_tasks(3, 1, libs, links), [{"id": 9}])

    def test_inherit_chain_and_cycle(self):
        from agri_reminder.reminder import _resolve_tasks
        libs = {(1, 1): [{"id": 1}]}
        links = {(3, 1): (5, 1), (5, 1): (1, 1), (8, 1): (9, 1), (9, 1): (8, 1)}
        self.assertEqual(_resolve_tasks(3, 1, libs, links), [{"id": 1}])
        self.assertEqual(_resolve_tasks(8, 1, libs, links), [])
        self.assertEqual(_resolve_tasks(7, 1, libs, links), [])

    def test_inactive_intermediate_source_stops_inheritance(self):
        from agri_reminder.reminder import _resolve_tasks
        # 省份 3 -> 省份 5 -> 省份 1；省份 5 停用后，省份 3 不能再借道拿到省份 1 的任务。
        libs = {(1, 1): [{"id": 1}]}
        links = {(3, 1): (5, 1), (5, 1): (1, 1)}
        self.assertEqual(
            _resolve_tasks(3, 1, libs, links, active_provinces={1, 3}, active_types={1}),
            [],
        )
        self.assertEqual(
            _resolve_tasks(3, 1, libs, links, active_provinces={1, 3, 5}, active_types={1}),
            [{"id": 1}],
        )
        self.assertEqual(
            _resolve_tasks(3, 1, libs, links, active_provinces={1, 3, 5}, active_types=set()),
            [],
        )


class MonitorTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime, timezone
        self.now = datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc)

    def test_missing_heartbeat_is_abnormal(self):
        from agri_reminder.monitor import evaluate_heartbeat
        self.assertTrue(evaluate_heartbeat(None, self.now))

    def test_fresh_healthy_heartbeat(self):
        from agri_reminder.monitor import evaluate_heartbeat
        row = {"value": {"finished_at": "2026-12-24T04:00:00+00:00", "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0}}
        self.assertEqual(evaluate_heartbeat(row, self.now), [])

    def test_skipped_locked_heartbeat_is_abnormal(self):
        from agri_reminder.monitor import evaluate_heartbeat_details
        row = {"value": {
            "finished_at": "2026-12-24T04:00:00+00:00",
            "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0,
            "skipped_locked": True, "lock_holder": "verification-x",
        }}
        codes = [c for c, _ in evaluate_heartbeat_details(row, self.now)]
        self.assertIn("heartbeat_skipped_locked", codes)

    def test_stale_and_failures_detected(self):
        from agri_reminder.monitor import evaluate_heartbeat
        row = {"value": {"finished_at": "2026-12-22T04:00:00+00:00", "failed": 2, "log_failed": 1, "state_failed": 1, "deferred": 3}}
        reasons = evaluate_heartbeat(row, self.now, stale_hours=22)
        joined = " ".join(reasons)
        self.assertIn("已超过", joined)
        self.assertIn("发送失败", joined)
        self.assertIn("日志写入失败", joined)
        self.assertIn("状态更新失败", joined)
        self.assertIn("延后", joined)

    def test_missing_finished_at_falls_back_to_updated_at(self):
        from agri_reminder.monitor import evaluate_heartbeat
        row = {"value": {"failed": 0}, "updated_at": "2026-12-24T04:10:00+00:00"}
        self.assertEqual(evaluate_heartbeat(row, self.now), [])

    def test_overnight_gap_before_daily_alert_cutoff_not_flagged(self):
        from datetime import datetime, timezone
        from agri_reminder.monitor import evaluate_heartbeat_details
        # 上次运行：北京时间 12-24 07:00；当前：北京时间 12-25 05:15（距 22.25 小时，当天提醒尚未到点）
        row = {"value": {"finished_at": "2026-12-23T23:00:00+00:00", "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0}}
        now = datetime(2026, 12, 24, 21, 15, tzinfo=timezone.utc)
        codes = [c for c, _ in evaluate_heartbeat_details(row, now)]
        self.assertNotIn("heartbeat_stale", codes)

    def test_stale_flagged_after_daily_alert_cutoff(self):
        from datetime import datetime, timezone
        from agri_reminder.monitor import evaluate_heartbeat_details
        row = {"value": {"finished_at": "2026-12-23T23:00:00+00:00", "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0}}
        # 当前：北京时间 12-25 09:30，昨天 07:00 后一直未再运行，应告警
        now = datetime(2026, 12, 25, 1, 30, tzinfo=timezone.utc)
        codes = [c for c, _ in evaluate_heartbeat_details(row, now)]
        self.assertIn("heartbeat_stale", codes)

    def test_multi_day_miss_still_flagged_before_cutoff(self):
        from datetime import datetime, timezone
        from agri_reminder.monitor import evaluate_heartbeat_details
        # 当前：北京时间 12-25 05:15；上次运行还是 12-23 07:00，距约 46 小时，超过 26 小时宽限，应告警
        row = {"value": {"finished_at": "2026-12-22T23:00:00+00:00", "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0}}
        now = datetime(2026, 12, 24, 21, 15, tzinfo=timezone.utc)
        codes = [c for c, _ in evaluate_heartbeat_details(row, now)]
        self.assertIn("heartbeat_stale", codes)

    def test_reason_key_stable_across_dynamic_age(self):
        from datetime import datetime, timezone
        from agri_reminder.monitor import evaluate_heartbeat_details, reason_key_from_findings
        row1 = {"value": {"finished_at": "2026-12-22T04:00:00+00:00", "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0}}
        row2 = {"value": {"finished_at": "2026-12-22T01:00:00+00:00", "failed": 0, "log_failed": 0, "state_failed": 0, "deferred": 0}}
        f1 = evaluate_heartbeat_details(row1, datetime(2026, 12, 24, 0, 30, tzinfo=timezone.utc))
        f2 = evaluate_heartbeat_details(row2, datetime(2026, 12, 24, 4, 30, tzinfo=timezone.utc))
        self.assertNotEqual(f1[0][1], f2[0][1])
        self.assertEqual(reason_key_from_findings(f1), reason_key_from_findings(f2))
        missing = evaluate_heartbeat_details(None, self.now)
        self.assertNotEqual(reason_key_from_findings(f1), reason_key_from_findings(missing))


if __name__ == "__main__":
    unittest.main()