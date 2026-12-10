from datetime import datetime, timezone
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import time
import accounts
import database
import main
import notifications
from scraper import Internship


class UsageAndQuotaTests(unittest.TestCase):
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
        self.current_time = datetime(2026, 12, 7, 15, 30, 0, tzinfo=timezone.utc)
        self.enterContext(patch.object(database, "utc_now", side_effect=lambda: self.current_time))
        self.scanner = self.enterContext(patch.object(main, "scan_career_page", side_effect=lambda *args, **kwargs: (
            [Internship(title="Test Intern", url="https://example.test/intern", location="Remote")],
            {"coverage_status": "exhausted", "found_count": 1},
            {},
        )))
        self.enterContext(patch.object(main, "get_api_key", return_value="test-key"))
        self.client = self.enterContext(TestClient(main.app, base_url="http://localhost"))

    def sign_up(self, client=None, email="owner@example.test"):
        client = self.client if client is None else client
        normalized = email.strip().casefold()
        now = int(time.time())
        with database.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO signup_verifications (email, code_hash, expires_at, attempts, sent_at) VALUES (?, ?, ?, 0, ?)",
                (normalized, accounts.digest_signup_code(normalized, "123456"), now + 600, now),
            )
        response = client.post("/api/auth/signup", json={
            "first_name": "Test", "last_name": "Owner",
            "email": email, "password": "test-password",
            "verification_code": "123456",
        })
        self.assertEqual(response.status_code, 201, response.text)

    def add_company(self, index, client=None):
        client = self.client if client is None else client
        return client.post("/api/companies", json={
            "name": f"Company {index}",
            "url": f"https://company{index}.example.test/careers",
        })

    def test_usage_endpoint_requires_auth_and_reports_limits_and_reset_window(self):
        self.assertEqual(self.client.get("/api/usage").status_code, 401)
        self.sign_up()

        response = self.client.get("/api/usage")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "is_admin": False,
            "unlimited": False,
            "company_count": 0,
            "company_limit": 20,
            "companies_remaining": 20,
            "scans_per_company": 3,
            "daily_scan_limit": 0,
            "daily_scans_used": 0,
            "daily_scans_remaining": 0,
            "usage_date": "2026-12-07",
            "resets_at": "2026-12-08T00:00:00+00:00",
        })

        self.assertEqual(self.add_company(1).status_code, 201)
        self.assertEqual(self.add_company(2).status_code, 201)
        usage = self.client.get("/api/usage").json()
        self.assertEqual(usage["company_count"], 2)
        self.assertEqual(usage["companies_remaining"], 18)
        self.assertEqual(usage["daily_scan_limit"], 6)
        self.assertEqual(usage["daily_scans_remaining"], 6)

    def test_company_limit_enforced_for_single_and_bulk_add(self):
        self.sign_up()
        created = []
        for index in range(1, 19):
            response = self.add_company(index)
            self.assertEqual(response.status_code, 201)
            created.append(response.json())

        # 2 slots remain: duplicate does not consume a slot, 2 valid add, 1 exceeds limit.
        bulk_lines = "\n".join([
            "Company 1 | https://company1.example.test/careers",
            "Company 19 | https://company19.example.test/careers",
            "Company 20 | https://company20.example.test/careers",
            "Company 21 | https://company21.example.test/careers",
        ])
        bulk_response = self.client.post("/api/companies/bulk", json={"lines": bulk_lines})
        self.assertEqual(bulk_response.status_code, 200, bulk_response.text)
        payload = bulk_response.json()
        self.assertEqual(payload["added"], 2)
        self.assertEqual(payload["duplicates"], 1)
        self.assertEqual(payload["errors"], 1)
        self.assertTrue(payload["limit_reached"])
        self.assertIn("up to 20 companies", payload["results"][3]["message"])

        # At 20 companies: duplicate still returns 409, new company returns 403, bulk returns 403.
        self.assertEqual(self.add_company(1).status_code, 409)
        blocked = self.add_company(22)
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("20 companies", blocked.json()["detail"])

        blocked_bulk = self.client.post("/api/companies/bulk", json={
            "lines": "Company 22 | https://company22.example.test/careers",
        })
        self.assertEqual(blocked_bulk.status_code, 403)

        # Removing one company frees a slot.
        self.assertEqual(self.client.delete(f"/api/companies/{created[0]['id']}").status_code, 204)
        self.assertEqual(self.add_company(22).status_code, 201)
        self.assertEqual(self.client.get("/api/usage").json()["companies_remaining"], 0)

    def test_daily_scan_limit_blocks_single_and_scan_all_when_exhausted(self):
        self.sign_up()
        company_one = self.add_company(1).json()
        company_two = self.add_company(2).json()

        # 2 companies -> 6 daily scans. Scan-all uses 2 scans.
        self.assertEqual(self.client.post("/api/companies/scan-all").status_code, 200)
        usage = self.client.get("/api/usage").json()
        self.assertEqual(usage["daily_scans_used"], 2)
        self.assertEqual(usage["daily_scans_remaining"], 4)

        # Run 3 single scans -> 5 used, 1 remaining.
        for _ in range(3):
            self.assertEqual(self.client.post(f"/api/companies/{company_one['id']}/scan").status_code, 200)
        usage = self.client.get("/api/usage").json()
        self.assertEqual(usage["daily_scans_used"], 5)
        self.assertEqual(usage["daily_scans_remaining"], 1)

        # Scan-all needs 2 scans, only 1 remains -> blocked with 429 without running scanner.
        calls_before = self.scanner.call_count
        scan_all_blocked = self.client.post("/api/companies/scan-all")
        self.assertEqual(scan_all_blocked.status_code, 429)
        self.assertIn("Only 1 daily scan remaining", scan_all_blocked.json()["detail"])
        self.assertEqual(self.scanner.call_count, calls_before)

        # Single scan still succeeds with the last remaining scan.
        self.assertEqual(self.client.post(f"/api/companies/{company_two['id']}/scan").status_code, 200)
        usage = self.client.get("/api/usage").json()
        self.assertEqual(usage["daily_scans_used"], 6)
        self.assertEqual(usage["daily_scans_remaining"], 0)

        # Further single scan is blocked with 429.
        calls_before = self.scanner.call_count
        blocked = self.client.post(f"/api/companies/{company_one['id']}/scan")
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Daily scan limit reached", blocked.json()["detail"])
        self.assertEqual(self.scanner.call_count, calls_before)

    def test_scheduled_alerts_do_not_count_toward_daily_scan_limit(self):
        self.sign_up()
        company = self.add_company(1).json()

        # Exhaust all 3 manual scans for the 1 tracked company.
        for _ in range(3):
            self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 200)
        self.assertEqual(self.client.get("/api/usage").json()["daily_scans_remaining"], 0)
        self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 429)

        # Scheduled alert scan must still run and must not change manual scan usage.
        with patch.object(notifications, "send_telegram") as send_telegram:
            response = self.client.put("/api/alerts", json={
                "enabled": True, "channels": ["telegram"], "interval_hours": 24,
            })
            self.assertEqual(response.status_code, 200, response.text)
            with database.connect() as conn:
                conn.execute("UPDATE alert_schedule SET next_run_at = 0")
            for _ in range(80):
                settings = self.client.get("/api/alerts").json()
                if settings["last_status"] and "Scanning" not in settings["last_status"]:
                    break
                time.sleep(0.04)
            self.assertIsNotNone(settings["last_run_at"])
            self.assertGreaterEqual(self.scanner.call_count, 4)
            send_telegram.assert_called_once()
            self.assertIn("0 new roles", send_telegram.call_args.args[2])

        usage = self.client.get("/api/usage").json()
        self.assertEqual(usage["daily_scans_used"], 3)
        self.assertEqual(usage["daily_scans_remaining"], 0)

    def test_daily_scan_usage_resets_at_utc_midnight(self):
        self.sign_up()
        company = self.add_company(1).json()

        for _ in range(3):
            self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 200)
        self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 429)

        # Advance clock to next UTC day 00:00:00Z.
        self.current_time = datetime(2026, 12, 8, 0, 0, 0, tzinfo=timezone.utc)
        usage = self.client.get("/api/usage").json()
        self.assertEqual(usage["usage_date"], "2026-12-08")
        self.assertEqual(usage["resets_at"], "2026-12-09T00:00:00+00:00")
        self.assertEqual(usage["daily_scans_used"], 0)
        self.assertEqual(usage["daily_scans_remaining"], 3)

        self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 200)
        after = self.client.get("/api/usage").json()
        self.assertEqual(after["daily_scans_used"], 1)
        self.assertEqual(after["daily_scans_remaining"], 2)

    def test_mark_single_internship_read_updates_only_matching_account_role(self):
        self.sign_up()
        company = self.add_company(1).json()
        self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 200)
        roles = self.client.get("/api/internships").json()
        self.assertEqual(len(roles), 1)
        self.assertTrue(roles[0]["is_new"])

        with TestClient(main.app, base_url="http://localhost") as other:
            self.sign_up(other, "other@example.test")
            self.assertEqual(other.post(f"/api/internships/{roles[0]['id']}/read").status_code, 404)

        response = self.client.post(f"/api/internships/{roles[0]['id']}/read")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"id": roles[0]["id"], "is_new": False})
        self.assertFalse(self.client.get("/api/internships").json()[0]["is_new"])

    def test_application_status_transitions_persist_and_isolate_accounts(self):
        self.sign_up()
        company = self.add_company(1).json()
        self.assertEqual(self.client.post(f"/api/companies/{company['id']}/scan").status_code, 200)
        role = self.client.get("/api/internships").json()[0]
        self.assertEqual(role["application_status"], "none")
        self.assertIsNone(role["status_updated_at"])

        with TestClient(main.app, base_url="http://localhost") as other:
            self.sign_up(other, "other@example.test")
            self.assertEqual(
                other.patch(f"/api/internships/{role['id']}/status", json={"status": "applied"}).status_code,
                404,
            )

        self.assertEqual(
            self.client.patch(f"/api/internships/{role['id']}/status", json={"status": "unknown"}).status_code,
            422,
        )

        for status in ("applied", "interview", "offer", "rejected"):
            response = self.client.patch(
                f"/api/internships/{role['id']}/status",
                json={"status": status, "note": f"Note for {status}"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            payload = response.json()
            self.assertEqual(payload["application_status"], status)
            self.assertEqual(payload["application_note"], f"Note for {status}")
            self.assertIsNotNone(payload["status_updated_at"])
            self.assertFalse(payload["is_new"])

        cleared = self.client.patch(f"/api/internships/{role['id']}/status", json={"status": "none"})
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()["application_status"], "none")
        self.assertEqual(cleared.json()["application_note"], "")
        self.assertIsNone(cleared.json()["status_updated_at"])

        activity = self.client.get("/api/activity").json()
        self.assertTrue(any(item["action"] == "Müraciət statusu yeniləndi" for item in activity))

    def test_admin_account_bypasses_company_and_daily_scan_limits(self):
        self.sign_up(email="admin@example.test")
        with database.connect() as conn:
            conn.execute("UPDATE accounts SET is_admin = 1 WHERE email = ?", ("admin@example.test",))

        usage = self.client.get("/api/usage").json()
        self.assertTrue(usage["is_admin"])
        self.assertTrue(usage["unlimited"])
        self.assertIsNone(usage["company_limit"])
        self.assertIsNone(usage["daily_scan_limit"])

        # Add 22 companies (exceeding the normal 20 limit) via single + bulk.
        for index in range(1, 22):
            self.assertEqual(self.add_company(index).status_code, 201)
        bulk = self.client.post("/api/companies/bulk", json={
            "lines": "Company 22 | https://company22.example.test/careers",
        })
        self.assertEqual(bulk.status_code, 200)
        self.assertEqual(bulk.json()["added"], 1)

        # Run more scans than normal daily quota without hitting 429.
        companies = self.client.get("/api/companies").json()
        self.assertEqual(len(companies), 22)
        for _ in range(4):
            self.assertEqual(self.client.post("/api/companies/scan-all").status_code, 200)
        after = self.client.get("/api/usage").json()
        self.assertEqual(after["daily_scans_used"], 88)
        self.assertIsNone(after["daily_scans_remaining"])


if __name__ == "__main__":
    unittest.main()
