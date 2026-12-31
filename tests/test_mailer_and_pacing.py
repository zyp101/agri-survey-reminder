import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from agri_reminder.mailer import (
    FatalMailError,
    MailError,
    QQSMTPMailer,
    RateLimitError,
    RecipientError,
    classify_smtp_error,
)
from agri_reminder import reminder as reminder_mod


class MailerClassificationTests(unittest.TestCase):
    def test_frequency_errors_are_rate_limits(self):
        for message in (
            "Sender frequency limited",
            "IP frequency limited",
            "Domain frequency limited",
            "Connection frequency limited",
            "Mail content denied",
        ):
            with self.subTest(message=message):
                self.assertIsInstance(classify_smtp_error(550, message), RateLimitError)

    def test_auth_smtp_error_is_fatal(self):
        self.assertIsInstance(classify_smtp_error(535, "Authentication failed"), FatalMailError)

    def test_invalid_recipient_is_permanent(self):
        for message in ("Invalid User", "user not found", "mailbox not found", "收件人不存在"):
            with self.subTest(message=message):
                error = classify_smtp_error(550, message)
                self.assertIsInstance(error, RecipientError)
                self.assertTrue(error.permanent)

    def test_rate_limit_is_not_recipient_failure(self):
        self.assertFalse(
            reminder_mod._is_recipient_failure(RateLimitError("550 Sender frequency limited"))
        )
        self.assertTrue(
            reminder_mod._is_recipient_failure(
                RecipientError("550 Invalid User", 550, permanent=True)
            )
        )

    def test_smtp_mailer_builds_message_and_logs_in(self):
        class FakeSMTP:
            instance = None

            def __init__(self, host, port, timeout=None, context=None):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.logged_in = None
                self.sent = []
                self.quit_called = False
                FakeSMTP.instance = self

            def login(self, user, password):
                self.logged_in = (user, password)

            def send_message(self, msg, from_addr=None, to_addrs=None):
                self.sent.append((msg, from_addr, to_addrs))

            def quit(self):
                self.quit_called = True

            def close(self):
                pass

        env = {
            "EMAIL_PROVIDER": "qq_smtp",
            "SMTP_HOST": "smtp.qq.com",
            "SMTP_PORT": "465",
            "SMTP_USER": "sender@qq.com",
            "SMTP_PASS": "auth-code",
            "SMTP_SENDER_NAME": "统计调查任务提醒",
            "SMTP_USE_SSL": "1",
        }
        with patch.dict(os.environ, env, clear=False), patch(
            "agri_reminder.mailer.smtplib.SMTP_SSL", FakeSMTP
        ):
            mailer = QQSMTPMailer()
            message_id = mailer.send(
                to_email="reader@example.com",
                subject="测试主题",
                html_content="<p>测试正文</p>",
                text_content="测试正文",
                headers={"List-Unsubscribe": "<https://zyp101.github.io/unsubscribe.html?token=abc>"},
            )
            mailer.close()

        server = FakeSMTP.instance
        self.assertIsNotNone(server)
        self.assertEqual(server.host, "smtp.qq.com")
        self.assertEqual(server.port, 465)
        self.assertEqual(server.logged_in, ("sender@qq.com", "auth-code"))
        self.assertEqual(len(server.sent), 1)
        msg, from_addr, to_addrs = server.sent[0]
        self.assertEqual(from_addr, "sender@qq.com")
        self.assertEqual(to_addrs, ["reader@example.com"])
        self.assertEqual(msg["To"], "reader@example.com")
        self.assertIn("List-Unsubscribe", msg)
        self.assertTrue(message_id)
        self.assertTrue(server.quit_called)


class _FakeSupabase:
    def __init__(self, *args, **kwargs):
        self.patches = []
        self.upserts = []
        self.deletes = []

    def select(self, table, columns, params=None, paginate=True):
        return []

    def patch(self, table, params, payload):
        self.patches.append((table, params, payload))

    def upsert(self, table, rows, on_conflict):
        self.upserts.append((table, rows, on_conflict))

    def delete(self, table, params):
        self.deletes.append((table, params))

    def rpc(self, name, payload=None):
        payload = payload or {}
        if name == "acquire_mail_lock":
            return {"acquired": True, "holder": None}
        if name == "release_mail_lock":
            return True
        if name == "cleanup_subscribe_rate_events":
            return 0
        return None

    def send_log_upserts(self):
        return [row[1][0] for row in self.upserts if row[0] == "send_log"]


class ReminderPacingTests(unittest.TestCase):
    def _data(self):
        today = date(2026, 12, 25)
        provinces = [{"id": 1, "name": "安徽省", "code": "34", "active": True, "sort_order": 1}]
        survey_types = [{"id": 1, "name": "农业调查", "code": "agri", "active": True, "sort_order": 1}]
        tasks = [
            {
                "id": 1,
                "province_id": 1,
                "survey_type_id": 1,
                "table_no": "A1",
                "name": "测试任务",
                "content": "",
                "period": "月报",
                "unit": "",
                "exempt": False,
                "default_city_md": "12-26",
                "default_province_md": "12-26",
                "sort_order": 1,
                "active": True,
            }
        ]
        subscribers = [
            {
                "id": index,
                "email": f"user{index}@example.com",
                "province_id": 1,
                "survey_type_id": 1,
                "status": "active",
                "unsubscribe_token": f"token{index}",
                "digest_weekday": 1,
                "confirmed_at": "2026-12-01T00:00:00+00:00",
                "failure_count": 0,
                "last_sent_at": None,
            }
            for index in (1, 2, 3)
        ]
        return today, (provinces, survey_types, tasks, [], subscribers, [])

    def _run(self, mailer, env_extra=None, data_override=None, lock_result=None):
        today, data = self._data()
        if data_override is not None:
            data = data_override
        fake_sb = _FakeSupabase()
        heartbeats = []
        env = {
            "MAX_DAILY_EMAILS": "200",
            "SMTP_BATCH_SIZE": "2",
            "SMTP_BATCH_INTERVAL_SECONDS": "5",
            "SMTP_SENDER_NAME": "统计调查任务提醒",
        }
        if env_extra:
            env.update(env_extra)
        with patch.dict(os.environ, env, clear=False), patch.object(
            reminder_mod, "load_env", lambda: None
        ), patch.object(reminder_mod, "require_env", lambda name: "x"), patch.object(
            reminder_mod, "SupabaseClient", lambda *a, **k: fake_sb
        ), patch.object(reminder_mod, "_load_data", lambda sb, day: data), patch.object(
            reminder_mod, "create_mailer", lambda: mailer
        ), patch.object(
            reminder_mod,
            "_write_heartbeat",
            lambda sb, summary, **kwargs: heartbeats.append(dict(summary)),
        ), patch.object(reminder_mod, "_ping_healthcheck", lambda *a, **k: None), patch.object(
            reminder_mod.time, "sleep", lambda seconds: sleeps.append(seconds)
        ):
            sleeps = []
            if lock_result is not None:
                with patch.object(
                    reminder_mod.mailstate,
                    "acquire_lock_with_retry",
                    lambda *a, **k: lock_result,
                ):
                    summary = reminder_mod.run(today=today, verbose=False)
            else:
                summary = reminder_mod.run(today=today, verbose=False)
        return summary, fake_sb, heartbeats, sleeps

    def test_rate_limit_stops_immediately_and_defers_rest(self):
        class FakeMailer:
            def __init__(self):
                self.calls = 0
                self.closed = 0

            def send(self, **kwargs):
                self.calls += 1
                raise RateLimitError("550 IP frequency limited", 550)

            def close(self):
                self.closed += 1

        mailer = FakeMailer()
        summary, sb, heartbeats, sleeps = self._run(mailer)

        self.assertEqual(mailer.calls, 1)
        self.assertEqual(summary["sent"], 0)
        self.assertEqual(summary["failed"], 1)
        self.assertTrue(summary["rate_limited"])
        self.assertIn("IP frequency limited", summary["stopped_reason"])
        self.assertEqual(summary["deferred"], 2)
        self.assertEqual(sleeps, [])
        # 发送前占位写入 sending，失败后更新为 failed
        logged = sb.send_log_upserts()
        self.assertEqual([row["status"] for row in logged], ["sending", "failed"])
        # 写入当天限流停止标记
        stop_rows = [row[1][0] for row in sb.upserts if row[0] == "app_meta" and row[1][0].get("key") == "mail_daily_stop"]
        self.assertEqual(len(stop_rows), 1)
        self.assertEqual(stop_rows[0]["value"]["source"], "reminder")
        # 限流不应把订阅者标记为失效，也不应累计失败次数
        self.assertEqual(sb.patches, [])
        self.assertEqual(heartbeats[0]["rate_limited"], True)

    def test_fatal_error_stops_immediately_without_marking_subscriber(self):
        class FakeMailer:
            def __init__(self):
                self.calls = 0

            def send(self, **kwargs):
                self.calls += 1
                raise FatalMailError("SMTP 认证失败（535 Authentication failed）")

            def close(self):
                pass

        mailer = FakeMailer()
        summary, sb, heartbeats, sleeps = self._run(mailer)

        self.assertEqual(mailer.calls, 1)
        self.assertEqual(summary["sent"], 0)
        self.assertEqual(summary["failed"], 1)
        self.assertTrue(summary["fatal_error"])
        self.assertTrue(summary["fatal_reason"])
        self.assertEqual(summary["deferred"], 2)
        self.assertEqual(sleeps, [])
        self.assertEqual(sb.patches, [])
        self.assertTrue(heartbeats[0]["fatal_error"])

    def test_batches_sleep_between_batches(self):
        class FakeMailer:
            def __init__(self):
                self.calls = 0
                self.closed = 0

            def send(self, **kwargs):
                self.calls += 1
                return f"id-{self.calls}"

            def close(self):
                self.closed += 1

        mailer = FakeMailer()
        summary, sb, _heartbeats, sleeps = self._run(mailer)

        self.assertEqual(mailer.calls, 3)
        self.assertEqual(summary["sent"], 3)
        self.assertEqual(summary["failed"], 0)
        self.assertFalse(summary["rate_limited"])
        self.assertEqual(sleeps, [5])
        # 两批之间关闭一次，最后结束再关闭一次
        self.assertEqual(mailer.closed, 2)
        logged = [row["status"] for row in sb.send_log_upserts()]
        self.assertEqual(logged, ["sending", "sent", "sending", "sent", "sending", "sent"])

    def test_permanent_bounce_still_continues_batch(self):
        class FakeMailer:
            def __init__(self):
                self.calls = 0

            def send(self, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise RecipientError("550 Invalid User", 550, permanent=True)
                return f"id-{self.calls}"

            def close(self):
                pass

        mailer = FakeMailer()
        summary, sb, _heartbeats, _sleeps = self._run(mailer, {"SMTP_BATCH_SIZE": "15"})

        self.assertEqual(mailer.calls, 3)
        self.assertEqual(summary["sent"], 2)
        self.assertEqual(summary["failed"], 1)
        bounced = [
            payload
            for table, _params, payload in sb.patches
            if table == "subscribers" and payload.get("status") == "bounced"
        ]
        self.assertEqual(len(bounced), 1)
        self.assertEqual(bounced[0]["failure_count"], 1)

    def test_skipped_locked_writes_heartbeat(self):
        class FakeMailer:
            def send(self, **kwargs):
                raise AssertionError("lock skipped should not send")

            def close(self):
                pass

        summary, _sb, heartbeats, _sleeps = self._run(
            FakeMailer(), lock_result=(False, {"owner": "verification-abc"})
        )
        self.assertTrue(summary["skipped_locked"])
        self.assertEqual(summary["lock_holder"], "verification-abc")
        self.assertEqual(len(heartbeats), 1)
        self.assertTrue(heartbeats[0]["skipped_locked"])

    def test_previous_sending_log_is_not_resent_same_day(self):
        class FakeMailer:
            def __init__(self):
                self.calls = 0

            def send(self, **kwargs):
                self.calls += 1
                return f"id-{self.calls}"

            def close(self):
                pass

        today, (provinces, survey_types, tasks, inheritance, subscribers, _logs) = self._data()
        data = (
            provinces,
            survey_types,
            tasks,
            inheritance,
            subscribers,
            [{"subscriber_id": 1, "status": "sending"}],
        )
        mailer = FakeMailer()
        summary, _sb, _heartbeats, _sleeps = self._run(
            mailer, env_extra={"SMTP_BATCH_SIZE": "15"}, data_override=data
        )
        self.assertEqual(mailer.calls, 2)
        self.assertEqual(summary["already_sent_today"], 1)
        self.assertEqual(summary["sent"], 2)

    def test_reminder_quota_leaves_verification_reserve(self):
        class FakeMailer:
            def send(self, **kwargs):
                return "id"

            def close(self):
                pass

        summary, _sb, _heartbeats, _sleeps = self._run(
            FakeMailer(),
            env_extra={
                "MAX_DAILY_EMAILS": "280",
                "MAX_VERIFICATION_EMAILS_PER_DAY": "50",
                "SMTP_BATCH_SIZE": "15",
            },
        )
        self.assertEqual(summary["daily_cap"], 280)
        self.assertEqual(summary["reminder_daily_cap"], 230)
        self.assertEqual(summary["verification_reserve"], 50)
        self.assertEqual(summary["sent"], 3)


class BrevoAndVerificationTests(unittest.TestCase):
    def test_brevo_429_raises_rate_limit_without_retry(self):
        from agri_reminder.brevo import BrevoClient

        class FakeResponse:
            status_code = 429
            text = "rate limit exceeded"
            headers = {}

            def json(self):
                return {}

        with patch("agri_reminder.brevo.requests.post", return_value=FakeResponse()) as post, patch(
            "agri_reminder.brevo.time.sleep"
        ) as sleep:
            client = BrevoClient(api_key="test-key", sender_email="sender@example.com")
            with self.assertRaises(RateLimitError):
                client.send(
                    to_email="reader@example.com",
                    subject="测试",
                    html_content="<p>测试</p>",
                )
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()

    def test_verification_email_contains_confirm_link(self):
        from agri_reminder.render import render_verification_email

        subject, html, text = render_verification_email(
            province_name="安徽省",
            survey_type_name="农村调查",
            confirm_url="https://zyp101.github.io/verify.html?token=abc",
        )
        self.assertIn("请验证", subject)
        self.assertIn("verify.html?token=abc", html)
        self.assertIn("verify.html?token=abc", text)
        self.assertIn("24", html)
        self.assertIn("确认验证订阅", html)
        self.assertIn("确认验证订阅", text)

    def test_mailstate_daily_stop_lock_and_counter(self):
        from agri_reminder import mailstate

        class MemorySupabase:
            def __init__(self):
                self.tables = {}

            def select(self, table, columns, params=None, paginate=True):
                key = (params or {}).get("key", "")
                key = key.replace("eq.", "") if key.startswith("eq.") else key
                row = self.tables.get((table, key))
                return [dict(row)] if row else []

            def upsert(self, table, rows, on_conflict):
                row = rows[0]
                key = row.get("key") or row.get("id")
                self.tables[(table, key)] = dict(row)

            def delete(self, table, params):
                key = (params or {}).get("key", "").replace("eq.", "")
                self.tables.pop((table, key), None)

            def rpc(self, name, payload=None):
                payload = payload or {}
                if name == "acquire_mail_lock":
                    now = datetime.now(timezone.utc)
                    row = self.tables.get(("app_meta", "mail_lock"))
                    value = dict((row or {}).get("value") or {})
                    expires = None
                    if value.get("expires_at"):
                        expires = datetime.fromisoformat(str(value["expires_at"]).replace("Z", "+00:00"))
                    owner = str(payload.get("p_owner") or "")
                    fresh = expires is not None and expires > now
                    if fresh:
                        return {"acquired": False, "holder": value}
                    new_value = {
                        "owner": owner,
                        "started_at": now.isoformat(),
                        "expires_at": (now + timedelta(minutes=int(payload.get("p_ttl_minutes") or 1))).isoformat(),
                    }
                    self.upsert("app_meta", [{"key": "mail_lock", "value": new_value}], "key")
                    return {"acquired": True, "holder": None}
                if name == "release_mail_lock":
                    row = self.tables.get(("app_meta", "mail_lock"))
                    value = dict((row or {}).get("value") or {})
                    if value.get("owner") == str(payload.get("p_owner") or ""):
                        self.delete("app_meta", {"key": "eq.mail_lock"})
                    return True
                if name == "cleanup_subscribe_rate_events":
                    return 0
                return None

        sb = MemorySupabase()
        self.assertIsNone(mailstate.get_daily_stop(sb, "2026-12-31"))
        mailstate.set_daily_stop(sb, "2026-12-31", "550 IP frequency limited", "reminder")
        self.assertIsNotNone(mailstate.get_daily_stop(sb, "2026-12-31"))
        self.assertIsNone(mailstate.get_daily_stop(sb, "2027-01-01"))
        mailstate.clear_daily_stop(sb)
        self.assertIsNone(mailstate.get_daily_stop(sb, "2026-12-31"))

        self.assertEqual(mailstate.get_verification_sent_today(sb, "2026-12-31"), 0)
        mailstate.set_verification_sent_today(sb, "2026-12-31", 2)
        self.assertEqual(mailstate.get_verification_sent_today(sb, "2026-12-31"), 2)
        self.assertEqual(mailstate.get_verification_sent_today(sb, "2027-01-01"), 0)

        ok, _ = mailstate.acquire_lock(sb, "verification", ttl_minutes=15)
        self.assertTrue(ok)
        ok2, holder = mailstate.acquire_lock(sb, "verification", ttl_minutes=15)
        self.assertFalse(ok2)
        self.assertEqual(holder["owner"], "verification")
        # 提醒任务不得抢占未过期的验证锁
        ok3, holder3 = mailstate.acquire_lock(sb, "reminder", ttl_minutes=120)
        self.assertFalse(ok3)
        self.assertEqual(holder3["owner"], "verification")
        mailstate.release_lock(sb, "verification")
        ok4, _ = mailstate.acquire_lock(sb, "reminder", ttl_minutes=120)
        self.assertTrue(ok4)
        mailstate.release_lock(sb, "reminder")
        self.assertIsNone(mailstate.peek_fresh_lock(sb))

    def test_acquire_lock_with_retry_waits_for_holder(self):
        from agri_reminder import mailstate

        class SeqSB:
            def __init__(self):
                self.calls = 0

            def rpc(self, name, payload=None):
                if name == "acquire_mail_lock":
                    self.calls += 1
                    if self.calls < 3:
                        return {"acquired": False, "holder": {"owner": "verification"}}
                    return {"acquired": True, "holder": None}
                return True

        sb = SeqSB()
        sleeps = []
        with patch.object(mailstate.time, "sleep", lambda s: sleeps.append(s)), patch.object(
            mailstate.time, "monotonic", side_effect=[0, 0, 5, 10, 15, 20, 25]
        ):
            ok, holder = mailstate.acquire_lock_with_retry(
                sb, "reminder-x", ttl_minutes=190, wait_seconds=20, poll_seconds=5
            )
        self.assertTrue(ok)
        self.assertIsNone(holder)
        self.assertEqual(sb.calls, 3)
        self.assertEqual(len(sleeps), 2)


class VerificationRunTests(unittest.TestCase):
    class _SB:
        def __init__(self, rows, fail_sent_patch=False):
            self.rows = rows
            self.fail_sent_patch = fail_sent_patch
            self.patches = []
            self.deletes = []
            self.upserts = []

        def select(self, table, columns, params=None, paginate=True):
            if table == "provinces":
                return [{"id": 1, "name": "安徽省", "active": True}]
            if table == "survey_types":
                return [{"id": 1, "name": "农业调查", "active": True}]
            if table == "tasks":
                return [{"province_id": 1, "survey_type_id": 1}]
            if table == "task_inheritance":
                return []
            if table == "subscribers":
                return self.rows
            if table == "send_log":
                return []
            return []

        def patch(self, table, params, payload):
            if self.fail_sent_patch and "confirm_email_sent_at" in payload:
                raise RuntimeError("db update failed")
            self.patches.append((table, params, payload))

        def delete(self, table, params):
            self.deletes.append((table, params))

        def upsert(self, table, rows, on_conflict):
            self.upserts.append((table, rows, on_conflict))

    def _row(self):
        return [{
            "id": 10,
            "email": "pending@example.com",
            "province_id": 1,
            "pending_province_id": 1,
            "survey_type_id": 1,
            "status": "pending",
            "confirmed_at": None,
            "confirm_token": "11111111-1111-1111-1111-111111111111",
            "confirm_expires_at": "2099-01-01T00:00:00+00:00",
            "confirm_email_sent_at": None,
            "confirm_send_count": 0,
            "confirm_last_attempt_at": None,
            "last_subscribe_at": "2026-12-31T00:00:00+00:00",
            "created_at": "2026-12-31T00:00:00+00:00",
        }]

    def _run(self, sb, mailer):
        from agri_reminder import verification as verification_mod

        heartbeats = []
        with patch.dict(os.environ, {"SUPABASE_URL": "x", "SUPABASE_SERVICE_ROLE_KEY": "y"}, clear=False), patch.object(
            verification_mod, "load_env", lambda: None
        ), patch.object(verification_mod, "require_env", lambda name: "x"), patch.object(
            verification_mod, "SupabaseClient", lambda *a, **k: sb
        ), patch.object(verification_mod, "_cleanup_expired", lambda sb, now: (0, 0)), patch.object(
            verification_mod, "_write_heartbeat", lambda sb, summary, **k: heartbeats.append(dict(summary))
        ), patch.object(verification_mod, "_ping_healthcheck", lambda *a, **k: None), patch.object(
            verification_mod, "create_mailer", lambda: mailer
        ), patch.object(verification_mod.mailstate, "get_daily_stop", lambda *a, **k: None), patch.object(
            verification_mod.mailstate, "acquire_lock", lambda *a, **k: (True, None)
        ), patch.object(verification_mod.mailstate, "lock_owned_by", lambda *a, **k: True), patch.object(
            verification_mod.mailstate, "release_lock", lambda *a, **k: None
        ), patch.object(verification_mod.mailstate, "get_verification_sent_today", lambda *a, **k: 0), patch.object(
            verification_mod.mailstate, "set_verification_sent_today", lambda *a, **k: None
        ):
            summary = verification_mod.run(verbose=False)
        return summary, heartbeats

    def test_premark_attempt_before_send_and_no_immediate_resend_on_state_failure(self):
        sb = self._SB(self._row(), fail_sent_patch=True)
        observed = {}

        class FakeMailer:
            def send(self, **kwargs):
                observed["patch_count_at_send"] = len(sb.patches)
                return "msg-1"

            def close(self):
                pass

        summary, _heartbeats = self._run(sb, FakeMailer())
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(summary["state_failed"], 1)
        self.assertGreaterEqual(observed["patch_count_at_send"], 1)
        first_patch = sb.patches[0][2]
        self.assertEqual(first_patch["confirm_send_count"], 1)
        self.assertIn("confirm_last_attempt_at", first_patch)
        self.assertNotIn("confirm_email_sent_at", first_patch)

    def test_permanent_failure_deletes_new_pending_row(self):
        sb = self._SB(self._row())

        class FakeMailer:
            def send(self, **kwargs):
                raise RecipientError("550 Invalid User", 550, permanent=True)

            def close(self):
                pass

        summary, _heartbeats = self._run(sb, FakeMailer())
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(len(sb.deletes), 1)
        self.assertEqual(sb.deletes[0][0], "subscribers")
        self.assertEqual(sb.deletes[0][1]["id"], "eq.10")

    def test_idle_no_due_does_not_acquire_mail_lock(self):
        from agri_reminder import verification as verification_mod

        sb = self._SB([])
        heartbeats = []
        with patch.dict(os.environ, {"SUPABASE_URL": "x", "SUPABASE_SERVICE_ROLE_KEY": "y"}, clear=False), patch.object(
            verification_mod, "load_env", lambda: None
        ), patch.object(verification_mod, "require_env", lambda name: "x"), patch.object(
            verification_mod, "SupabaseClient", lambda *a, **k: sb
        ), patch.object(verification_mod, "_cleanup_expired", lambda sb, now: (0, 0)), patch.object(
            verification_mod, "_write_heartbeat", lambda sb, summary, **k: heartbeats.append(dict(summary))
        ), patch.object(verification_mod, "_ping_healthcheck", lambda *a, **k: None), patch.object(
            verification_mod.mailstate, "get_daily_stop", lambda *a, **k: None
        ), patch.object(
            verification_mod.mailstate,
            "acquire_lock",
            side_effect=AssertionError("idle verification must not acquire mail lock"),
        ):
            summary = verification_mod.run(verbose=False)
        self.assertTrue(summary["idle_no_due"])
        self.assertEqual(summary["due"], 0)
        self.assertEqual(len(heartbeats), 1)


if __name__ == "__main__":
    unittest.main()