import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.async_api import async_playwright

from filter_discovery import FilterAction, discover_internship_filter
from scraper import (
    FILTER_OPEN,
    FILTER_RESULTS_STATE,
    INTERNSHIP_FILTER,
    LOAD_MORE,
    NEXT_PAGE,
    ROLE_TYPE_FIELD,
    ScanError,
    candidate_content,
    next_control_by_page_indicator,
    scan_career_page,
    scroll_and_extract,
    select_inline_internship,
)


class FilterControlTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        playwright = await self.enterAsyncContext(async_playwright())
        browser = await playwright.chromium.launch()
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page()

    async def select_filter(self):
        checkbox = self.page.get_by_role("checkbox", name=INTERNSHIP_FILTER)
        label = self.page.locator("label").filter(has_text=INTERNSHIP_FILTER)
        return await select_inline_internship(self.page, checkbox, label, lambda message: None)

    async def test_visible_label_and_deferred_confirmation(self):
        english = [(action, "Internship", "Items") for action in ("Apply filters", "Show 2 results", "Apply", "Done")]
        cases = english + [
            ("Filtrləri tətbiq et", "Təcrübəçi", "nəticə tapıldı"),
            ("2 vakansiyanı göstər", "Təcrübə proqramı", "vakansiya"),
            ("Təsdiqlə", "Təcrübə", "nəticə"),
            ("Filtreleri uygula", "Stajyer", "sonuç bulundu"),
            ("2 iş ilanını göster", "Staj Programı", "İŞ İLANI"),
            ("2 iş ilanı göster", "Stajyer (Belirli Süreli)", "iş ilanı"),
            ("Tamam", "Stajyerlik", "sonuç"),
        ]
        for action, label, count_label in cases:
            with self.subTest(action=action):
                await self.page.set_content(f"""
                    <aside aria-hidden="true">
                        <label><input type="checkbox">{label}</label>
                        <div role="button" onclick="applyFilter()">{action}</div>
                    </aside>
                    <p id="count">14 {count_label}</p>
                    <script>
                        function applyFilter() {{
                            if (!document.querySelector('input').checked) return;
                            document.getElementById('count').textContent = 'Loading';
                            setTimeout(() => document.getElementById('count').textContent = '2 {count_label}', 150);
                        }}
                    </script>
                """)
                self.assertTrue(await self.select_filter())
                self.assertEqual(await self.page.locator("#count").inner_text(), f"2 {count_label}")

    async def test_checkbox_that_filters_immediately(self):
        await self.page.set_content("""
            <label><input type="checkbox" onchange="document.querySelector('p').textContent = '2 Items'">
                Internship
            </label>
            <p>14 Items</p>
        """)
        self.assertTrue(await self.select_filter())

    async def test_page_indicator_identifies_reused_navigation_arrows(self):
        for prefix, separator, previous, next_label in (
            ("Page", "of", "Previous week", "Next week"),
            ("Səhifə", "/", "Əvvəlki həftə", "Növbəti həftə"),
            ("Sayfa", "/", "Önceki hafta", "Sonraki hafta"),
        ):
            with self.subTest(prefix=prefix):
                await self.page.set_content(f"""
                    <div><button aria-label="{previous}"></button><span>June 1</span>
                        <button aria-label="{next_label}"></button></div>
                    <div><button aria-label="{previous}" disabled></button>
                        <span id="page">{prefix} 1 {separator} 2</span>
                        <button aria-label="{next_label}"
                            onclick="document.querySelector('#page').textContent = '{prefix} 2 {separator} 2'">
                        </button></div>
                """)
                arrow = await next_control_by_page_indicator(self.page)
                self.assertIsNotNone(arrow)
                await arrow.click()
                self.assertIsNone(await next_control_by_page_indicator(self.page))

    def test_localized_filter_and_pagination_labels(self):
        self.assertRegex("Bütün filtrlər", FILTER_OPEN)
        self.assertRegex("Tüm filtreler", FILTER_OPEN)
        self.assertRegex("Məşğulluq növü", ROLE_TYPE_FIELD)
        self.assertRegex("İstihdam türü", ROLE_TYPE_FIELD)
        self.assertRegex("Daha çox vakansiya göstər", LOAD_MORE)
        self.assertRegex("Daha fazla ilan göster", LOAD_MORE)
        self.assertRegex("Növbəti səhifəyə keç", NEXT_PAGE)
        self.assertRegex("Sonraki sayfaya geç", NEXT_PAGE)

    async def test_unfiltered_scan_tries_next_after_load_more_stalls(self):
        await self.page.set_content("""
            <main>
                <h3>Full-time engineer</h3>
                <a href="https://example.com/jobs/first">Full-time engineer</a>
                <button>Load more</button>
                <button onclick="nextPage()">Next page</button>
            </main>
            <script>
                function nextPage() {
                    document.querySelector('main').innerHTML =
                        '<h3>Engineering Intern</h3><a href="https://example.com/jobs/intern">Engineering Intern</a>';
                }
            </script>
        """)
        result = await scroll_and_extract(self.page)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["coverage_status"], "exhausted")
        self.assertEqual([link["url"] for link in candidate_content(result)["links"]], ["https://example.com/jobs/intern"])

    async def test_load_more_falls_back_to_dom_click_when_covered_and_unfocusable(self):
        await self.page.set_content("""
            <main>
                <div id="jobs">
                    <h3><a href="https://example.com/jobs/first">Full-time engineer</a></h3>
                </div>
                <div role="button" id="more" onclick="loadMore()">Load more</div>
                <div style="position:fixed;inset:0;z-index:999;"></div>
            </main>
            <script>
                function loadMore() {
                    const jobs = document.getElementById('jobs');
                    jobs.insertAdjacentHTML('beforeend',
                        '<h3><a href="https://example.com/jobs/intern">Engineering Intern</a></h3>');
                    document.getElementById('more').remove();
                }
            </script>
        """)
        result = await scroll_and_extract(self.page)
        self.assertEqual(result["load_more"], 1)
        self.assertEqual(result["coverage_status"], "exhausted")
        self.assertEqual([link["url"] for link in candidate_content(result)["links"]], ["https://example.com/jobs/intern"])

    def test_link_budget_keeps_matches_from_late_pages(self):
        page = {
            "links": [
                {"url": f"https://example.com/jobs/{index}", "text": f"Engineering Intern {index}", "context": "d" * 900}
                for index in range(162)
            ],
            "text": "",
            "cards": [],
            "coverage_status": "exhausted",
            "coverage_note": "",
        }
        candidates = candidate_content(page)
        self.assertEqual(len(candidates["links"]), 162)
        self.assertEqual(candidates["links"][-1]["url"], "https://example.com/jobs/161")
        self.assertEqual(page["coverage_status"], "exhausted")

    async def test_ai_can_select_and_confirm_controls_with_unfamiliar_names(self):
        await self.page.set_content("""
            <p id="count">14 Items</p>
            <button onclick="document.querySelector('aside').hidden = false">Tune listings</button>
            <aside hidden>
                <label><input type="checkbox">Placement track</label>
                <button onclick="document.querySelector('#count').textContent = '2 Items'">Refresh catalogue</button>
            </aside>
        """)
        trajectory = iter([("open", "Tune listings"), ("select", "Placement track"), ("apply", "Refresh catalogue")])

        def plan(key, model, controls, history):
            action, label = next(trajectory)
            control = next(control for control in controls if control["label"] == label)
            return FilterAction(action=action, control_id=control["id"])

        with patch("filter_discovery.plan_filter_action", side_effect=plan):
            selected = await discover_internship_filter(self.page, "test-key", "test-model", FILTER_RESULTS_STATE, lambda _: None)
        self.assertEqual(selected["label"], "Placement track")
        self.assertEqual(await self.page.locator("#count").inner_text(), "2 Items")


class ScanFallbackTests(unittest.TestCase):
    def test_site_error_skips_filter_and_extraction(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "careers.html"
            path.write_text("""
                <nav><a href="https://example.com/jobs">Jobs</a></nav>
                <main><h2>Something went wrong.</h2>
                    <p>Try refreshing the page or try again later.</p>
                </main>
            """, encoding="utf-8")
            progress = []
            with patch("scraper.discover_internship_filter") as planner, patch("scraper.extract_internships") as extract:
                with self.assertRaisesRegex(ScanError, "did not load the job list"):
                    scan_career_page(path.as_uri(), "test-key", progress=progress.append)
            planner.assert_not_called()
            extract.assert_not_called()
            self.assertTrue(any("Trying the job list again" in line for line in progress))

    def test_failed_ai_filter_restores_unfiltered_list_and_finds_intern_on_next_page(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "careers.html"
            path.write_text("""
                <main>
                    <h3><a href="https://example.com/jobs/101">Full-time engineer</a></h3>
                    <button onclick="document.querySelector('main').innerHTML = 'Panel failed'">Tune listings</button>
                    <button onclick="nextPage()">Next page</button>
                </main>
                <script>
                    function nextPage() {
                        document.querySelector('main').innerHTML =
                            '<h3><a href="https://example.com/jobs/102">Engineering Intern</a></h3>';
                    }
                </script>
            """, encoding="utf-8")

            def plan(key, model, controls, history):
                if history:
                    return FilterAction(action="none")
                control = next(control for control in controls if control["label"] == "Tune listings")
                return FilterAction(action="open", control_id=control["id"])

            posting_url = "https://example.com/jobs/102"
            posting_html = """<main><h1>Engineering Intern</h1>
                <p>Location: Baku</p><p>Apply by 10 February 2027 at 17:00.</p>
                <p>Help the engineering team improve our product and internal tooling.</p></main>"""
            with (
                patch("filter_discovery.plan_filter_action", side_effect=plan),
                patch("posting_details.fetch", return_value=(posting_url, "text/html", posting_html)) as fetch_posting,
            ):
                roles, summary, _ = scan_career_page(path.as_uri(), "test-key", previous={})
        self.assertEqual(summary["filter_strategy"], "unfiltered")
        self.assertEqual(summary["pages"], 2)
        self.assertEqual([role.url for role in roles], ["https://example.com/jobs/102"])
        fetch_posting.assert_called_once()
        self.assertEqual((roles[0].deadline_info, roles[0].location), ("2027-02-10", "Baku"))

    def test_small_single_page_list_skips_ai_filter_discovery(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "careers.html"
            path.write_text("""
                <main>
                    <button>Filter</button>
                    <h3><a href="https://example.com/jobs/101">Senior Backend Engineer</a></h3>
                    <h3><a href="https://example.com/jobs/102">Software Engineering Intern</a></h3>
                </main>
            """, encoding="utf-8")
            posting_url = "https://example.com/jobs/102"
            posting_html = """<main><h1>Software Engineering Intern</h1>
                <p>Location: Baku</p><p>Apply by 15 March 2027.</p></main>"""
            with (
                patch("scraper.discover_internship_filter") as discover,
                patch("posting_details.fetch", return_value=(posting_url, "text/html", posting_html)),
            ):
                roles, summary, _ = scan_career_page(path.as_uri(), "test-key", previous={})
        discover.assert_not_called()
        self.assertEqual(summary["filter_strategy"], "unfiltered")
        self.assertEqual([role.url for role in roles], ["https://example.com/jobs/102"])
