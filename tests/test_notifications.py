import json
import os
import time
import unittest
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

import accounts
import database
import main
import notifications
from scraper import Internship


class AutomaticAlertTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}))
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(database, "DB_PATH", Path(directory) / "tracker.db"))
        self.enterContext(patch.object(main, "load_dotenv"))
        self.enterContext(patch.object(notifications, "POLL_SECONDS", 0.04))
        self.enterContext(patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "example-token",
            "TELEGRAM_CHAT_ID": "1234",
            "GMAIL_ADDRESS": "",
            "GMAIL_APP_PASSWORD": "",
            "GMAIL_TO": "",
        }))
        self.scanner = self.enterContext(patch.object(main, "scan_career_page", side_effect=lambda *args, **kwargs: (
            [Internship(title="Test Intern", url="https://example.test/intern", location="Remote")],
            {"coverage_status": "exhausted", "found_count": 1},
            {},
        )))
        self.enterContext(patch.object(main, "get_api_key", return_value="test-key"))
        self.client = self.enterContext(TestClient(main.app, base_url="http://localhost"))
        with database.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO signup_verifications (email, code_hash, expires_at, attempts, sent_at) VALUES (?, ?, ?, 0, ?)",
                ("owner@example.test", accounts.digest_signup_code("owner@example.test", "123456"), int(time.time()) + 600, int(time.time())),
            )
        self.assertEqual(self.client.post("/api/auth/signup", json={
            "first_name": "Test", "last_name": "Account",
            "email": "owner@example.test", "password": "test-password",
            "verification_code": "123456",
        }).status_code, 201)
        self.assertEqual(self.client.post("/api/companies", json={
            "name": "Example", "url": "https://example.test/careers",
        }).status_code, 201)

    def wait_for_status(self, fragment):
        for _ in range(80):
            settings = self.client.get("/api/alerts").json()
            if fragment in (settings["last_status"] or ""):
                return settings
            time.sleep(.04)
        self.fail(f"Status never contained {fragment!r}: {settings}")

    def test_background_schedule_retries_saved_roles_and_pauses(self):
        send_error = notifications.DeliveryError("Test delivery failure.")
        with patch.object(notifications, "send_telegram", side_effect=[send_error, None]) as send:
            response = self.client.put("/api/alerts", json={
                "enabled": True, "channel": "telegram", "interval_hours": 24,
            })
            self.assertEqual(response.status_code, 200)
            with database.connect() as conn:
                conn.execute("UPDATE alert_schedule SET next_run_at = 0")
            self.wait_for_status("will be retried")
            with database.connect() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0], 1)
                conn.execute("UPDATE alert_schedule SET next_run_at = 0")
            self.wait_for_status("Sent 1 new role via Telegram.")
            self.assertEqual(send.call_count, 2)
            self.assertEqual(self.scanner.call_count, 2)
            self.assertIn("https://example.test/intern", send.call_args.args[2])
            with database.connect() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0], 0)

            response = self.client.put("/api/alerts", json={
                "enabled": False, "channel": "telegram", "interval_hours": 48,
            })
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.json()["next_run_at"])

    def test_scheduling_requires_a_configured_channel(self):
        response = self.client.put("/api/alerts", json={
            "enabled": True, "channel": "gmail", "interval_hours": 24,
        })
        self.assertEqual(response.status_code, 409)
        self.assertFalse(self.client.get("/api/alerts").json()["enabled"])
        self.scanner.assert_not_called()

    def test_two_channels_keep_independent_retries_and_explicit_recipients(self):
        with (
            patch.dict(os.environ, {
                "GMAIL_ADDRESS": "sender@example.test", "GMAIL_APP_PASSWORD": "example-password",
            }),
            patch.object(notifications, "resolve_telegram_target", return_value="5678") as resolve,
            patch.object(notifications, "send_telegram") as telegram,
            patch.object(notifications, "send_gmail", side_effect=[notifications.DeliveryError("Offline."), None]) as gmail,
        ):
            response = self.client.put("/api/alerts", json={
                "enabled": True, "channels": ["telegram", "gmail"], "interval_hours": 72,
                "telegram_username": "My_Handle", "email_recipient": "receiver@example.test",
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["channels"], ["telegram", "gmail"])
            self.assertEqual(response.json()["telegram_username"], "@my_handle")
            resolve.assert_called_once_with("example-token", "@my_handle")
            with database.connect() as conn:
                conn.execute("UPDATE alert_schedule SET next_run_at = 0")
            self.wait_for_status("will be retried")
            with database.connect() as conn:
                self.assertEqual(conn.execute("SELECT delivered FROM alert_outbox").fetchone()[0], 1)
                conn.execute("UPDATE alert_schedule SET next_run_at = 0")
            self.wait_for_status("Sent 1 new role via Gmail.")
            self.assertEqual(telegram.call_count, 1)
            self.assertEqual(gmail.call_count, 2)
            self.assertEqual(telegram.call_args.args[0], ("example-token", "5678"))
            self.assertEqual(gmail.call_args.args[0][2], "receiver@example.test")
            with database.connect() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0], 0)

    def test_scheduled_scan_sends_summary_when_no_new_roles_found(self):
        with patch.object(notifications, "send_telegram") as send:
            response = self.client.put("/api/alerts", json={
                "enabled": True, "channel": "telegram", "interval_hours": 24,
            })
            self.assertEqual(response.status_code, 200)
            with patch.object(main, "scan_career_page", return_value=([], {"coverage_status": "exhausted", "found_count": 0}, {})):
                with database.connect() as conn:
                    conn.execute("UPDATE alert_schedule SET next_run_at = 0")
                self.wait_for_status("Summary sent via Telegram.")
            send.assert_called_once()
            self.assertIn("0 new roles", send.call_args.args[2])


class DeliveryTests(unittest.TestCase):
    def test_personal_telegram_username_resolves_only_matching_private_chat(self):
        updates = [
            {"message": {"chat": {"type": "private", "username": "AlErT_ReCiPiEnT", "id": 5678}}},
            {"message": {"chat": {"type": "group", "username": "alert_recipient", "id": -123}}},
        ]
        with patch.object(notifications, "telegram_lookup", side_effect=[None, updates]):
            self.assertEqual(notifications.resolve_telegram_target("token", "@alert_recipient"), "5678")

    def test_telegram_routes_short_messages_and_large_reports(self):
        with patch.object(notifications, "urlopen") as open_url:
            open_url.return_value.__enter__.return_value.read.return_value = b'{"ok": true}'
            notifications.send_telegram(("test-token", "1234"), "New roles", "One")
            request = open_url.call_args.args[0]
            self.assertTrue(request.full_url.endswith("/sendMessage"))
            self.assertEqual(json.loads(request.data)["chat_id"], "1234")

            open_url.reset_mock()
            body = "\n\n".join(f"Role {index}\nhttps://example.test/jobs/{index}" for index in range(150))
            notifications.send_telegram(("test-token", "1234"), "New roles", body)
            self.assertGreater(open_url.call_count, 1)
            sent_texts = []
            for call in open_url.call_args_list:
                req = call.args[0]
                self.assertTrue(req.full_url.endswith("/sendMessage"))
                payload = json.loads(req.data)
                self.assertEqual(payload["chat_id"], "1234")
                self.assertLessEqual(len(payload["text"].encode("utf-16-le")) // 2, 4096)
                sent_texts.append(payload["text"])
            self.assertEqual("\n\n".join(sent_texts), body)

    def test_gmail_sends_the_report_to_the_configured_recipient(self):
        with patch.object(notifications.smtplib, "SMTP_SSL") as smtp:
            server = smtp.return_value.__enter__.return_value
            server.send_message.return_value = {}
            notifications.send_gmail(("sender@example.test", "test-pass", "recipient@example.test"),
                                     "New roles", "One role")
            server.login.assert_called_once_with("sender@example.test", "test-pass")
            message = server.send_message.call_args.args[0]
            self.assertEqual(message["From"], "Whence <sender@example.test>")
            self.assertEqual(message["To"], "recipient@example.test")
            self.assertTrue(message["Date"])
            self.assertTrue(message["Message-ID"])
            plain = message.get_body(preferencelist=("plain",))
            html_part = message.get_body(preferencelist=("html",))
            self.assertEqual(plain.get_content().strip(), "One role")
            self.assertIn("One role", html_part.get_content())

