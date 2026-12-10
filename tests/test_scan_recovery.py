from contextlib import closing
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright

import accounts
import accounts
import database
import main
import scraper
from posting_details import read_posting


CAREER_URL = "https://example.test/careers"
POSTING_URL = "https://example.test/jobs/1"


def seed_signup_code(email: str, code: str = "123456") -> str:
    normalized = email.strip().casefold()
    now = int(time.time())
    with database.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO signup_verifications (email, code_hash, expires_at, attempts, sent_at) VALUES (?, ?, ?, 0, ?)",
            (normalized, accounts.digest_signup_code(normalized, code), now + 600, now),
        )
    return code


class ScanPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}))
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(database, "DB_PATH", Path(directory) / "tracker.db"))
        self.client = self.enterContext(
            TestClient(main.app, base_url="http://localhost", raise_server_exceptions=False)
        )

    def sign_up(self, client=None, email="tracker@example.test"):
        client = self.client if client is None else client
        code = seed_signup_code(email)
        response = client.post("/api/auth/signup", json={
            "first_name": "Sample", "last_name": "Tracker",
            "email": email, "password": "sample-test-password",
            "verification_code": code,
        })
        self.assertEqual(response.status_code, 201)

    def test_sign_in_and_sign_out_protect_tracker(self):
        self.assertEqual(self.client.get("/api/companies").status_code, 401)
        self.sign_up()
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 204)
        self.assertEqual(self.client.get("/dashboard", follow_redirects=False).status_code, 303)
        for password, status in (("wrong-password", 401), ("sample-test-password", 200)):
            result = self.client.post("/api/auth/login", json={
                "email": "TRACKER@example.test", "password": password,
            })
            self.assertEqual(result.status_code, status)
        self.assertEqual(self.client.get("/api/companies").status_code, 200)

    def test_signed_in_entry_redirects_and_renews_session_before_expiry(self):
        self.assertEqual(self.client.get("/", follow_redirects=False).status_code, 200)
        self.sign_up()
        for path in ("/", "/index.html", "/auth.html"):
            with self.subTest(path=path):
                response = self.client.get(path, follow_redirects=False)
                self.assertEqual(response.status_code, 303)
                self.assertEqual(response.headers["Location"], "/dashboard")
                self.assertEqual(response.headers["Cache-Control"], "no-store")

        self.assertNotIn("set-cookie", self.client.get("/api/auth/session").headers)
        with database.connect() as conn:
            conn.execute("UPDATE sessions SET expires_at = ?", (int(time.time()) + 60,))

        response = self.client.get("/api/auth/session")
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"Max-Age={accounts.SESSION_LIFETIME}", response.headers["Set-Cookie"])
        with database.connect() as conn:
            renewed = conn.execute("SELECT expires_at FROM sessions").fetchone()["expires_at"]
            self.assertGreater(renewed, int(time.time()) + accounts.SESSION_REFRESH_WINDOW)
            conn.execute("UPDATE sessions SET expires_at = 0")
        self.assertEqual(self.client.get("/api/auth/session").status_code, 401)

    def test_internships_exposes_dated_window_end_and_preserves_source_text(self):
        self.sign_up()
        company = self.client.post("/api/companies", json={"name": "Example", "url": CAREER_URL}).json()
        values = {
            "08/12/2026 to 08/11/2027": "2027-08-11",
            "09/01/2026 to 01/31/2027": "2027-01-31",
            "2027-01-02 to 2027-02-02": "2027-02-02",
            "2027-02-20": "2027-02-20",
            "2027-02-31": None,
            "Rolling basis": None,
        }
        database.record_scan(company["id"], [
            scraper.Internship(title=f"Intern {index}", url=f"{POSTING_URL}/{index}", location="Not specified", deadline_info=source)
            for index, source in enumerate(values)
        ])
        response = self.client.get("/api/internships")
        self.assertEqual(response.status_code, 200)
        self.assertEqual({row["deadline_info"]: row["deadline_date"] for row in response.json()}, values)

    def test_gemini_deadline_enriches_a_locally_verified_role(self):
        role = scraper.Internship(title="Engineering Intern", url=POSTING_URL, location="Istanbul")
        candidates = {
            "links": [],
            "cards": [{"title": role.title, "url": role.url, "text": "Deadline: 1 February 2027"}],
            "matching_text": "",
            "verified_roles": [role.model_dump()],
        }
        result = role.model_copy(update={"deadline_info": "2027-02-01"})
        with patch.object(scraper.genai, "Client") as gemini:
            model = gemini.return_value.__enter__.return_value.models
            model.generate_content.return_value = SimpleNamespace(text=json.dumps({"internships": [result.model_dump()]}))
            self.assertEqual(scraper.extract_internships(candidates, CAREER_URL, "test-key"), [result])

    def test_first_account_inherits_saved_items_and_later_accounts_are_isolated(self):
        company = database.add_company("Example", CAREER_URL)
        role = scraper.Internship(title="Engineering Intern", url=POSTING_URL, location="Istanbul")
        database.record_scan(company["id"], [role], {"coverage_status": "exhausted"})
        self.sign_up()
        self.assertEqual(self.client.get("/api/companies").json()[0]["id"], company["id"])
        self.assertEqual(self.client.get("/api/internships").json()[0]["title"], role.title)

        with TestClient(main.app, base_url="http://localhost") as other:
            self.sign_up(other, "other@example.test")
            self.assertEqual(other.get("/api/companies").json(), [])
            self.assertEqual(other.get("/api/internships").json(), [])
            self.assertEqual(other.delete(f"/api/companies/{company['id']}").status_code, 404)
            self.assertEqual(other.post("/api/companies", json={"name": "Example", "url": CAREER_URL}).status_code, 201)
            self.assertEqual(other.delete("/api/internships").json()["deleted"], 0)
        self.assertEqual(len(self.client.get("/api/internships").json()), 1)

    def test_single_add_rejects_invalid_keywords(self):
        self.sign_up()
        response = self.client.post("/api/companies", json={
            "name": "Example", "url": CAREER_URL, "keywords": "x" * 51,
        })
        self.assertEqual(response.status_code, 422)

    def test_location_variants_preserve_legacy_read_status_and_deadline(self):
        company = database.add_company("Example", CAREER_URL)
        company_id = company["id"]
        with closing(database.sqlite3.connect(database.DB_PATH)) as conn, conn:
            conn.execute(
                """INSERT INTO internships (company_id, title, url, location, deadline_info, is_new)
                   VALUES (?, 'Engineering Intern', ?, 'Istanbul', '2027-02-20', 0)""",
                (company_id, POSTING_URL),
            )
        candidates = {"links": [{"url": POSTING_URL}], "matching_text": ""}
        model_roles = [
            {"title": "Engineering Intern", "url": POSTING_URL, "location": city}
            for city in ("Istanbul", "Ankara")
        ]
        with patch.object(scraper.genai, "Client") as gemini:
            model = gemini.return_value.__enter__.return_value.models
            model.generate_content.return_value = SimpleNamespace(text=json.dumps({"internships": model_roles}))
            roles = scraper.extract_internships(candidates, CAREER_URL, "test-key")

        self.assertEqual(database.record_scan(company_id, roles), 1)
        self.assertEqual(database.record_scan(company_id, roles), 0)
        stored = {row["location"]: row for row in database.list_internships(False)}
        self.assertEqual(set(stored), {"Istanbul", "Ankara"})
        self.assertFalse(stored["Istanbul"]["is_new"])
        self.assertEqual(stored["Istanbul"]["deadline_info"], "2027-02-20")

    def test_scan_all_continues_after_one_company_fails(self):
        database.add_company("A failing company", CAREER_URL)
        database.add_company("B successful company", CAREER_URL)
        self.sign_up()
        summary = {"coverage_status": "partial", "coverage_note": "Next page failed."}
        role = scraper.Internship(title="Engineering Intern", url=POSTING_URL, location="Istanbul")
        with (
            patch.object(main, "get_api_key", return_value="test-key"),
            patch.object(main, "scan_career_page", side_effect=[scraper.ScanError("HTTP 503"), ([role], summary, {})]),
            self.assertLogs("main", level="WARNING") as logs,
        ):
            response = self.client.post("/api/companies/scan-all")

        self.assertEqual(response.status_code, 200)
        failed, succeeded = response.json()["results"]
        self.assertEqual(failed["error"], "HTTP 503")
        self.assertEqual(succeeded["new_count"], 1)
        self.assertEqual(succeeded["coverage_status"], "partial")
        self.assertIn("HTTP 503", logs.output[0])

    def test_background_scan_returns_202_and_completes_via_scan_status(self):
        database.add_company("Example", CAREER_URL)
        self.sign_up()
        summary = {"coverage_status": "exhausted", "found_count": 1}
        role = scraper.Internship(title="Engineering Intern", url=POSTING_URL, location="Baku")
        with (
            patch.object(main, "get_api_key", return_value="test-key"),
            patch.object(main, "scan_career_page", return_value=([role], summary, {})),
        ):
            response = self.client.post("/api/companies/scan-all?background=1")
            self.assertEqual(response.status_code, 202)
            self.assertTrue(response.json()["started"])
            status = {}
            for _ in range(80):
                status = self.client.get("/api/scan-status").json()
                if not status.get("active"):
                    break
                time.sleep(0.02)
            self.assertFalse(status["active"])
            self.assertEqual(status["outcome"], "complete")
            self.assertEqual(len(status["results"]), 1)
            self.assertEqual(status["results"][0]["new_count"], 1)


class ScraperRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_navigation_retries_transient_http_but_not_not_found(self):
        page = SimpleNamespace(
            goto=AsyncMock(side_effect=[
                SimpleNamespace(ok=False, status=503),
                SimpleNamespace(ok=True, status=200),
                SimpleNamespace(ok=False, status=404),
            ]),
            wait_for_load_state=AsyncMock(),
        )
        with patch.object(scraper, "NAVIGATION_RETRY_DELAYS", (0, 0)):
            await scraper.open_career_page(page, CAREER_URL)
            self.assertEqual(page.goto.await_count, 2)
            with self.assertRaisesRegex(scraper.ScanError, "HTTP 404"):
                await scraper.open_career_page(page, CAREER_URL)
        self.assertEqual(page.goto.await_count, 3)

    async def test_later_page_error_keeps_earlier_role_and_visible_deadline(self):
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            self.addAsyncCleanup(browser.close)
            page = await browser.new_page()
            html = """
                <main><article>
                    <h3><a href="/jobs/1">Engineering Intern</a></h3>
                    <p>Apply by 20 February 2027.</p>
                </article><a href="/careers?page=2" rel="next">Next page</a></main>
            """
            await page.route(CAREER_URL, lambda route: route.fulfill(body=html, content_type="text/html"))
            await page.route(CAREER_URL + "?page=2", lambda route: route.fulfill(status=503))
            await page.goto(CAREER_URL)
            with patch.object(scraper, "NAVIGATION_RETRY_DELAYS", (0, 0)):
                result = await scraper.scroll_and_extract(page)

        result["filter_strategy"] = "unfiltered"
        candidates = scraper.candidate_content(result)
        self.assertEqual(result["pages"], 1)
        self.assertEqual(result["coverage_status"], "partial")
        self.assertIn("HTTP 503", result["coverage_note"])
        self.assertEqual(candidates["verified_roles"][0]["deadline_info"], "2027-02-20")


class PostingDetailsTests(unittest.TestCase):
    def test_metadata_title_identifies_posting_when_heading_uses_a_tagline(self):
        html = """
            <head><title>Example Cloud Camp 2027</title></head>
            <main><h1>Start your cloud engineering career</h1>
            <p>Application Deadline: 31 December 2026</p>
            <p>Build your skills over six weeks with our instructors. The program includes
            workshops, technical projects, and mentoring sessions led by cloud engineers.</p></main>
        """
        self.assertEqual(read_posting(html, "Cloud Camp 2027"), ("2026-12-31", None))
        self.assertIsNone(read_posting("<title>Example Cloud Camp 2027</title><p>Loading…</p>", "Cloud Camp 2027"))


class EmptyPageTests(unittest.TestCase):
    def test_blank_page_is_a_scan_error(self):
        empty = {"text": " ", "links": [], "cards": []}
        with patch.object(scraper, "fetch_page", AsyncMock(return_value=empty)):
            with self.assertRaisesRegex(scraper.ScanError, "no readable text"):
                scraper.scan_career_page(CAREER_URL, "test-key", previous={})


class ScanPerformanceOptimizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_route_handler_blocks_images_media_and_fonts_only(self):
        for resource_type, should_abort in (
            ("image", True),
            ("media", True),
            ("font", True),
            ("document", False),
            ("stylesheet", False),
            ("script", False),
            ("fetch", False),
        ):
            route = SimpleNamespace(
                request=SimpleNamespace(resource_type=resource_type),
                abort=AsyncMock(),
                continue_=AsyncMock(),
            )
            await scraper._route_career_requests(route)
            self.assertEqual(route.abort.await_count, 1 if should_abort else 0)
            self.assertEqual(route.continue_.await_count, 0 if should_abort else 1)

    def test_browser_session_reuses_single_chromium_instance_across_pages(self):
        with TemporaryDirectory() as directory, scraper.BrowserSession() as session:
            page_one = Path(directory) / "one.html"
            page_two = Path(directory) / "two.html"
            page_one.write_text("<main><h3><a href='https://example.com/1'>Software Intern</a></h3></main>", encoding="utf-8")
            page_two.write_text("<main><h3><a href='https://example.com/2'>Data Intern</a></h3></main>", encoding="utf-8")
            browser_ids = []

            def run_for(uri):
                def _coro(browser):
                    browser_ids.append(id(browser))
                    return scraper.fetch_page(uri, browser=browser)
                return session.run(_coro)

            first = run_for(page_one.as_uri())
            second = run_for(page_two.as_uri())
            self.assertEqual(len(browser_ids), 2)
            self.assertEqual(browser_ids[0], browser_ids[1])
            self.assertIn("Software Intern", first["text"])
            self.assertIn("Data Intern", second["text"])

    async def test_filter_discovery_cache_replays_applied_steps_and_skips_unchanged_none(self):
        from filter_discovery import FilterAction, discover_internship_filter

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch()
            self.addAsyncCleanup(browser.close)
            page = await browser.new_page()

            html_with_filter = """
                <p id="count">14 Items</p>
                <button onclick="document.querySelector('aside').hidden = false">Tune listings</button>
                <aside hidden>
                    <label><input type="checkbox">Placement track</label>
                    <button onclick="document.querySelector('#count').textContent = '2 Items'">Refresh catalogue</button>
                </aside>
            """
            await page.set_content(html_with_filter)
            trajectory = iter([("open", "Tune listings"), ("select", "Placement track"), ("apply", "Refresh catalogue")])
            calls = 0

            def plan(key, model, controls, history):
                nonlocal calls
                calls += 1
                action, label = next(trajectory)
                control = next(c for c in controls if c["label"] == label)
                return FilterAction(action=action, control_id=control["id"])

            cache_one = {"in": None, "out": None}
            with patch("filter_discovery.plan_filter_action", side_effect=plan):
                selected = await discover_internship_filter(
                    page, "test-key", "test-model", scraper.FILTER_RESULTS_STATE, lambda _: None, filter_cache=cache_one
                )
            self.assertEqual(selected["label"], "Placement track")
            self.assertEqual(calls, 3)
            self.assertEqual(cache_one["out"]["outcome"], "applied")

            # Second run with cached steps must replay without calling Gemini at all.
            await page.set_content(html_with_filter)
            cache_two = {"in": cache_one["out"], "out": None}
            with patch("filter_discovery.plan_filter_action") as second_planner:
                replayed = await discover_internship_filter(
                    page, "test-key", "test-model", scraper.FILTER_RESULTS_STATE, lambda _: None, filter_cache=cache_two
                )
            second_planner.assert_not_called()
            self.assertEqual(replayed["label"], "Placement track")
            self.assertEqual(await page.locator("#count").inner_text(), "2 Items")

            # Pages that DO have visible controls must NOT cache a sticky "none" result,
            # so transient AI uncertainty never locks a filterable site into unfiltered scans.
            await page.set_content("<button>Sort by date</button><p>5 Items</p>")
            none_cache = {"in": None, "out": None}
            with patch("filter_discovery.plan_filter_action", return_value=FilterAction(action="none")) as none_planner:
                self.assertIsNone(await discover_internship_filter(
                    page, "test-key", "test-model", scraper.FILTER_RESULTS_STATE, lambda _: None, filter_cache=none_cache
                ))
                self.assertEqual(none_planner.call_count, 1)
                self.assertIsNone(none_cache["out"])

                # Even if an older cache entry had outcome="none", pages with controls still retry AI.
                stale_cache = {"in": {"url": page.url, "controls_sig": "any", "outcome": "none", "cached_at": int(time.time())}, "out": None}
                self.assertIsNone(await discover_internship_filter(
                    page, "test-key", "test-model", scraper.FILTER_RESULTS_STATE, lambda _: None, filter_cache=stale_cache
                ))
                self.assertEqual(none_planner.call_count, 2)

    def test_scan_all_runs_companies_concurrently_and_preserves_order(self):
        with (
            patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            patch.object(main, "get_api_key", return_value="test-key"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            client.post("/api/auth/signup", json={
                "first_name": "Speed", "last_name": "Tester",
                "email": "speed@example.test", "password": "sample-test-password",
                "verification_code": seed_signup_code("speed@example.test"),
            })
            for index in range(1, 4):
                self.assertEqual(client.post("/api/companies", json={
                    "name": f"Company {index}",
                    "url": f"https://company{index}.example.test/careers",
                }).status_code, 201)

            def slow_scan(url, *args, **kwargs):
                time.sleep(0.35)
                role = scraper.Internship(title=f"Role for {url}", url=f"{url}/role", location="Remote")
                return [role], {"coverage_status": "exhausted", "found_count": 1}, {}

            with patch.object(main, "scan_career_page", side_effect=slow_scan):
                started = time.monotonic()
                response = client.post("/api/companies/scan-all")
                elapsed = time.monotonic() - started

            self.assertEqual(response.status_code, 200, response.text)
            names = [item["company_name"] for item in response.json()["results"]]
            self.assertEqual(names, ["Company 1", "Company 2", "Company 3"])
            self.assertLess(elapsed, 0.9)

    def test_ssrf_protection_rejects_private_and_metadata_urls(self):
        with (
            patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            client.post("/api/auth/signup", json={
                "first_name": "Sec", "last_name": "Tester",
                "email": "sec@example.test", "password": "sample-test-password",
                "verification_code": seed_signup_code("sec@example.test"),
            })
            for blocked_url in (
                "http://127.0.0.1:8000/careers",
                "http://localhost/careers",
                "http://169.254.169.254/latest/meta-data",
                "http://10.0.0.1/careers",
                "http://192.168.1.5/careers",
                "http://[::1]/careers",
            ):
                with self.subTest(url=blocked_url):
                    resp = client.post("/api/companies", json={"name": "Bad", "url": blocked_url})
                    self.assertEqual(resp.status_code, 422, resp.text)

        fake_addr = [(2, 1, 6, "", ("169.254.169.254", 80))]
        with patch("scraper.socket.getaddrinfo", return_value=fake_addr):
            with self.assertRaisesRegex(scraper.ScanError, "private or restricted"):
                scraper.ensure_public_url("https://rebind.example/careers", resolve_dns=True)

    def test_forwarded_https_header_sets_secure_cookie(self):
        with (
            patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            resp = client.post(
                "/api/auth/signup",
                headers={"X-Forwarded-Proto": "https"},
                json={
                    "first_name": "Proxy", "last_name": "User",
                    "email": "proxy@example.test", "password": "sample-test-password",
                    "verification_code": seed_signup_code("proxy@example.test"),
                },
            )
            self.assertEqual(resp.status_code, 201)
            self.assertIn("Secure", resp.headers.get("set-cookie", ""))

    def test_two_accounts_can_scan_independently_without_blocking_each_other(self):
        from concurrent.futures import ThreadPoolExecutor

        with (
            patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            patch.object(main, "get_api_key", return_value="test-key"),
            TestClient(main.app, base_url="http://localhost") as client_a,
            TestClient(main.app, base_url="http://localhost") as client_b,
        ):
            for client, email in ((client_a, "a@example.test"), (client_b, "b@example.test")):
                self.assertEqual(client.post("/api/auth/signup", json={
                    "first_name": "User", "last_name": "Test",
                    "email": email, "password": "sample-test-password",
                    "verification_code": seed_signup_code(email),
                }).status_code, 201)
                self.assertEqual(client.post("/api/companies", json={
                    "name": f"Co {email}", "url": "https://careers.example.test/jobs",
                }).status_code, 201)

            def slow_scan(url, *args, **kwargs):
                time.sleep(0.3)
                return [scraper.Internship(title="Intern", url=f"{url}/1", location="Remote")], {"coverage_status": "exhausted", "found_count": 1}, {}

            with patch.object(main, "scan_career_page", side_effect=slow_scan):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_a = pool.submit(client_a.post, "/api/companies/scan-all")
                    fut_b = pool.submit(client_b.post, "/api/companies/scan-all")
                    resp_a, resp_b = fut_a.result(), fut_b.result()

            self.assertEqual(resp_a.status_code, 200, resp_a.text)
            self.assertEqual(resp_b.status_code, 200, resp_b.text)

    def test_forgot_and_reset_password_flow_updates_password_and_revokes_sessions(self):
        import re
        import notifications

        with (
            patch.dict(os.environ, {
                "TRACKER_DB_MODE": "sqlite",
                "GMAIL_ADDRESS": "",
                "GMAIL_APP_PASSWORD": "",
            }),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            self.assertEqual(client.post("/api/auth/signup", json={
                "first_name": "Reset", "last_name": "Owner",
                "email": "reset@example.test", "password": "old-password-123",
                "verification_code": seed_signup_code("reset@example.test"),
            }).status_code, 201)

            # Without Gmail configured, returns 503.
            unconfigured = client.post("/api/auth/forgot-password", json={"email": "reset@example.test"})
            self.assertEqual(unconfigured.status_code, 503)

            with (
                patch.dict(os.environ, {
                    "GMAIL_ADDRESS": "sender@example.test",
                    "GMAIL_APP_PASSWORD": "example-app-password",
                }),
                patch.object(notifications, "send_gmail") as send_gmail,
            ):
                # Unknown email returns generic 200 without sending email.
                unknown = client.post("/api/auth/forgot-password", json={"email": "nobody@example.test"})
                self.assertEqual(unknown.status_code, 200)
                send_gmail.assert_not_called()

                # Known email sends reset link.
                known = client.post("/api/auth/forgot-password", json={"email": "reset@example.test"})
                self.assertEqual(known.status_code, 200)
                self.assertEqual(known.json(), unknown.json())
                send_gmail.assert_called_once()
                config, subject, body = send_gmail.call_args.args
                self.assertEqual(config[2], "reset@example.test")
                self.assertIn("Reset", subject)
                match = re.search(r"/auth\.html\?reset=([A-Za-z0-9_-]+)#reset-password", body)
                self.assertIsNotNone(match, body)
                token = match.group(1)

            # Invalid token is rejected.
            self.assertEqual(client.post("/api/auth/reset-password", json={
                "token": "x" * 32, "password": "new-password-456",
            }).status_code, 400)

            # Valid token updates password and revokes existing session.
            done = client.post("/api/auth/reset-password", json={
                "token": token, "password": "new-password-456",
            })
            self.assertEqual(done.status_code, 200, done.text)
            self.assertEqual(client.get("/api/auth/session").status_code, 401)

            # Reusing token fails.
            self.assertEqual(client.post("/api/auth/reset-password", json={
                "token": token, "password": "another-password-789",
            }).status_code, 400)

            # Old password fails, new password succeeds.
            self.assertEqual(client.post("/api/auth/login", json={
                "email": "reset@example.test", "password": "old-password-123",
            }).status_code, 401)
            self.assertEqual(client.post("/api/auth/login", json={
                "email": "reset@example.test", "password": "new-password-456",
            }).status_code, 200)

    def test_company_catalog_returns_same_companies_for_all_accounts_including_query_urls(self):
        with (
            patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            TestClient(main.app, base_url="http://localhost") as client_a,
            TestClient(main.app, base_url="http://localhost") as client_b,
        ):
            for client, email in ((client_a, "cat-a@example.com"), (client_b, "cat-b@example.com")):
                self.assertEqual(client.post("/api/auth/signup", json={
                    "first_name": "Cat", "last_name": "User",
                    "email": email, "password": "sample-test-password",
                    "verification_code": seed_signup_code(email),
                }).status_code, 201)

            self.assertEqual(client_a.post("/api/companies", json={
                "name": "Commencis", "url": "https://www.commencis.com/careers/?type=intern#open",
            }).status_code, 201)
            self.assertEqual(client_b.post("/api/companies", json={
                "name": "Nvidia", "url": "https://jobs.nvidia.com/careers?query=intern",
            }).status_code, 201)

            catalog_a = client_a.get("/api/companies/catalog").json()
            catalog_b = client_b.get("/api/companies/catalog").json()
            self.assertEqual(catalog_a, catalog_b)
            self.assertEqual([item["name"] for item in catalog_a], ["Commencis", "Nvidia"])

    def test_gemini_resilience_rotates_backup_keys_fallback_models_and_retries_429(self):
        import gemini_client
        from google.genai import errors

        attempts = []

        class FakeClient:
            def __init__(self, api_key, **kwargs):
                self.api_key = api_key
                self.models = self

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def generate_content(self, *, model, contents, config):
                attempts.append((self.api_key, model))
                if len(attempts) < 4:
                    raise errors.APIError(429, {"error": {"message": "Rate limited"}})
                return SimpleNamespace(text='{"ok": true}')

        with (
            patch.dict(os.environ, {
                "GEMINI_API_KEY": "key-1",
                "GEMINI_API_FALLBACK_KEYS": "key-2",
                "GEMINI_FALLBACK_MODELS": "fallback-model",
            }),
            patch.object(gemini_client, "MIN_CALL_INTERVAL", 0.0),
            patch.object(gemini_client, "RETRY_DELAYS", (0.01,)),
        ):
            response = gemini_client.generate_content_resilient(
                api_key="key-1",
                primary_model="primary-model",
                contents="{}",
                config=None,
                client_cls=FakeClient,
            )

        self.assertEqual(response.text, '{"ok": true}')
        self.assertEqual(attempts, [
            ("key-1", "primary-model"),
            ("key-2", "primary-model"),
            ("key-1", "fallback-model"),
            ("key-2", "fallback-model"),
        ])

    def test_account_target_fields_persist_and_filter_gemini_extraction(self):
        with (
            patch.dict(os.environ, {"TRACKER_DB_MODE": "sqlite"}),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            patch.object(main, "get_api_key", return_value="test-key"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            signup = client.post("/api/auth/signup", json={
                "first_name": "Field", "last_name": "Owner",
                "email": "fields@example.com", "password": "sample-test-password",
                "target_fields": ["software", "Cybersecurity", "Biotech"],
                "verification_code": seed_signup_code("fields@example.com"),
            })
            self.assertEqual(signup.status_code, 201)
            self.assertEqual(signup.json()["target_fields"], ["software", "Cybersecurity", "Biotech"])

            # Overlong custom field rejected with 422.
            self.assertEqual(client.patch("/api/auth/account", json={
                "first_name": "Field", "last_name": "Owner", "target_fields": ["x" * 51],
            }).status_code, 422)

            # Valid target fields persist in session and DB.
            updated = client.patch("/api/auth/account", json={
                "first_name": "Field", "last_name": "Owner", "target_fields": ["software", "ai_data"],
            })
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["target_fields"], ["software", "ai_data"])
            self.assertEqual(client.get("/api/auth/session").json()["target_fields"], ["software", "ai_data"])

            # Verify extract_internships sends target_fields to Gemini and strictly filters results.
            candidates = {
                "links": [
                    {"url": "https://example.com/jobs/1", "text": "Devpos Intern"},
                    {"url": "https://example.com/jobs/2", "text": "SMM Təcrübəçi"},
                ],
                "matching_text": "Devpos Intern\nSMM Təcrübəçi",
            }
            gemini_payload = {
                "internships": [
                    {"title": "Devpos Intern", "url": "https://example.com/jobs/1", "location": "Baku", "category": "software"},
                    {"title": "SMM Təcrübəçi", "url": "https://example.com/jobs/2", "location": "Baku", "category": "marketing"},
                ]
            }
            with patch.object(scraper.genai, "Client") as gemini:
                model = gemini.return_value.__enter__.return_value.models
                model.generate_content.return_value = SimpleNamespace(text=json.dumps(gemini_payload))
                filtered = scraper.extract_internships(
                    candidates, "https://example.com/careers", "test-key", target_fields=["software", "ai_data"]
                )
                sent_contents = json.loads(model.generate_content.call_args.kwargs["contents"])
                self.assertEqual(sent_contents["target_fields"], ["software", "ai_data"])
            self.assertEqual([(r.title, r.category) for r in filtered], [("Devpos Intern", "software")])

            # Custom target_fields must NOT leak unfiltered locally-verified roles.
            custom_candidates = {
                "links": [],
                "cards": [],
                "matching_text": "",
                "verified_roles": [
                    {"title": "Software Engineering Intern", "url": "https://example.com/jobs/swe", "location": "Remote", "category": "software"},
                    {"title": "Cybersecurity Intern", "url": "https://example.com/jobs/sec", "location": "Remote", "category": "software"},
                ],
            }
            with patch.object(scraper.genai, "Client") as gemini:
                model = gemini.return_value.__enter__.return_value.models
                model.generate_content.return_value = SimpleNamespace(text=json.dumps({
                    "internships": [
                        {"title": "Cybersecurity Intern", "url": "https://example.com/jobs/sec", "location": "Remote", "category": "software"},
                    ]
                }))
                custom_filtered = scraper.extract_internships(
                    custom_candidates, "https://example.com/careers", "test-key", target_fields=["Cybersecurity"]
                )
            self.assertEqual([r.title for r in custom_filtered], ["Cybersecurity Intern"])

            # Verify scan-all forwards account target_fields to scan_career_page and persists category.
            self.assertEqual(client.post("/api/companies", json={
                "name": "ExampleCo", "url": "https://example.com/careers",
            }).status_code, 201)
            received_fields = []

            def fake_scan(*args, **kwargs):
                received_fields.append(kwargs.get("target_fields"))
                return filtered, {"coverage_status": "exhausted", "found_count": len(filtered)}, {}

            with patch.object(main, "scan_career_page", side_effect=fake_scan):
                self.assertEqual(client.post("/api/companies/scan-all").status_code, 200)
            self.assertEqual(received_fields, [["software", "ai_data"]])
            saved_roles = client.get("/api/internships").json()
            self.assertEqual([(r["title"], r["category"]) for r in saved_roles], [("Devpos Intern", "software")])

    def test_signup_email_verification_code_flow(self):
        import re
        import notifications

        with (
            patch.dict(os.environ, {
                "TRACKER_DB_MODE": "sqlite",
                "GMAIL_ADDRESS": "",
                "GMAIL_APP_PASSWORD": "",
            }),
            TemporaryDirectory() as directory,
            patch.object(database, "DB_PATH", Path(directory) / "tracker.db"),
            patch.object(main, "load_dotenv"),
            TestClient(main.app, base_url="http://localhost") as client,
        ):
            # Without Gmail configured, requesting a code returns 503.
            unconfigured = client.post("/api/auth/signup/request-code", json={
                "email": "newuser@example.test", "first_name": "Ada",
            })
            self.assertEqual(unconfigured.status_code, 503)

            # Signing up without requesting a code fails.
            no_code = client.post("/api/auth/signup", json={
                "first_name": "Ada", "last_name": "Lovelace",
                "email": "newuser@example.test", "password": "secure-password-1",
                "verification_code": "123456",
            })
            self.assertEqual(no_code.status_code, 400)

            with (
                patch.dict(os.environ, {
                    "GMAIL_ADDRESS": "sender@example.test",
                    "GMAIL_APP_PASSWORD": "example-app-password",
                }),
                patch.object(notifications, "send_gmail") as send_gmail,
            ):
                req = client.post("/api/auth/signup/request-code", json={
                    "email": "newuser@example.test", "first_name": "Ada",
                })
                self.assertEqual(req.status_code, 200, req.text)
                send_gmail.assert_called_once()
                config, subject, body = send_gmail.call_args.args
                self.assertEqual(config[2], "newuser@example.test")
                self.assertIn("verification code", subject.lower())
                match = re.search(r"\b(\d{6})\b", body)
                self.assertIsNotNone(match, body)
                code = match.group(1)

                # Immediate resend hits cooldown (429).
                cooldown = client.post("/api/auth/signup/request-code", json={
                    "email": "newuser@example.test", "first_name": "Ada",
                })
                self.assertEqual(cooldown.status_code, 429)

            # Wrong code is rejected and creates no account.
            wrong_code = "000000" if code != "000000" else "999999"
            bad = client.post("/api/auth/signup", json={
                "first_name": "Ada", "last_name": "Lovelace",
                "email": "newuser@example.test", "password": "secure-password-1",
                "verification_code": wrong_code,
            })
            self.assertEqual(bad.status_code, 400)
            self.assertEqual(client.get("/api/auth/session").status_code, 401)

            # Valid code creates the account and logs the user in.
            created = client.post("/api/auth/signup", json={
                "first_name": "Ada", "last_name": "Lovelace",
                "email": "newuser@example.test", "password": "secure-password-1",
                "target_fields": ["software"],
                "verification_code": code,
            })
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(created.json()["email"], "newuser@example.test")
            self.assertEqual(client.get("/api/auth/session").status_code, 200)

            # Requesting a code for an already-registered email returns 409.
            with (
                patch.dict(os.environ, {
                    "GMAIL_ADDRESS": "sender@example.test",
                    "GMAIL_APP_PASSWORD": "example-app-password",
                }),
                patch.object(notifications, "send_gmail") as send_gmail,
            ):
                dup = client.post("/api/auth/signup/request-code", json={
                    "email": "newuser@example.test", "first_name": "Ada",
                })
                self.assertEqual(dup.status_code, 409)
                send_gmail.assert_not_called()
