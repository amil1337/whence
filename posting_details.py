import json
import logging
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime
from html.parser import HTMLParser
from urllib.parse import urldefrag, urlsplit

from company_logos import fetch

logger = logging.getLogger(__name__)
NO_DEADLINE = "Deadline not found"
NO_LOCATION = "Location not found"
MISSING_DEADLINES = {"", "not listed", "not specified", "not found", "none", "n/a",
                     "deadline not listed", "deadline not specified", NO_DEADLINE.casefold()}
MISSING_LOCATIONS = {"", "not listed", "not specified", "not found", "none", "n/a",
                     "location not listed", "location not specified", NO_LOCATION.casefold()}
DATE_AT_START = re.compile(
    r"^\s*(\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|[^\W\d_]+ \d{1,2},? \d{4}|\d{1,2} [^\W\d_]+ \d{4})\b"
)
DEADLINE_LABEL = re.compile(
    r"\b(?:application deadline|deadline(?: for applications)?|apply by|applications? (?:will )?closes?"
    r"|closing date|son müraciət tarixi|son müraciet tarixi|son başvuru tarihi)[\s:–-]*(?:on\s+)?", re.IGNORECASE
)
LOCATION_LABEL = re.compile(
    r"^(?:job location|locations?|iş yeri|məkan|konum)\b(?:\s*[:–]\s*|\s+|$)(?P<value>[^;\n]{0,100})$",
    re.IGNORECASE,
)
ROLLING = re.compile(r"\b(?:open until filled|rolling basis)\b", re.IGNORECASE)
BLOCKS = {"article", "div", "section", "main", "p", "li", "br", "tr", "dt", "dd", "td", "h1", "h2", "h3", "title"}
NON_CONTENT = {"script", "style", "template", "nav", "footer", "noscript", "title"}
LOCAL_MONTHS = {
    month.casefold(): index
    for names in (
        "yanvar fevral mart aprel may iyun iyul avqust sentyabr oktyabr noyabr dekabr",
        "ocak şubat mart nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık",
    )
    for index, month in enumerate(names.split(), start=1)
}


def missing_deadline(value):
    return (value or "").strip().rstrip(".").casefold() in MISSING_DEADLINES


def missing_location(value):
    return (value or "").strip().rstrip(".").casefold() in MISSING_LOCATIONS


def comparable(value):
    return " ".join(re.findall(r"\w+", value.casefold()))


class PostingHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []
        self.title = []
        self.structured = []
        self.skip = None
        self.json_parts = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in NON_CONTENT:
            self.skip = tag
            if tag == "script" and dict(attrs).get("type") == "application/ld+json":
                self.json_parts = []
        elif tag in BLOCKS:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip:
                self.skip = None
                if self.json_parts is not None:
                    try:
                        self.structured.append(json.loads("".join(self.json_parts)))
                    except ValueError:
                        pass  # The visible posting can still carry the details.
                    self.json_parts = None
        elif tag in BLOCKS:
            self.text.append("\n")

    def handle_data(self, data):
        if self.json_parts is not None:
            self.json_parts.append(data)
        elif self.skip == "title":
            self.title.append(data)
        elif not self.skip:
            self.text.append(data)


def job_postings(documents):
    pending = list(documents)
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            kind = value.get("@type", [])
            kinds = [kind] if isinstance(kind, str) else kind
            if isinstance(kinds, list) and any(
                isinstance(item, str) and item.rsplit("/", 1)[-1] == "JobPosting" for item in kinds
            ):
                yield value
            pending.extend(value.values())


def structured_location(posting):
    locations = posting.get("jobLocation")
    places = []
    for place in locations if isinstance(locations, list) else [locations]:
        if isinstance(place, str):
            name = place
        elif isinstance(place, dict):
            address = place.get("address", place)
            if isinstance(address, dict):
                values = (address.get(key) for key in ("addressLocality", "addressRegion", "addressCountry"))
                name = ", ".join(dict.fromkeys(value for value in values if isinstance(value, str) and value.strip()))
                if not name and isinstance(place.get("name"), str):
                    name = place["name"]
            else:
                name = address if isinstance(address, str) else ""
        else:
            continue
        if not missing_location(name):
            places.append(name)
    if places:
        return " / ".join(dict.fromkeys(places))[:160]
    if str(posting.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        return "Remote"
    return None


def explicit_date(value):
    for pattern in ("%Y-%m-%d", "%d.%m.%Y", "%B %d, %Y", "%b %d, %Y",
                    "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            continue
    parts = value.casefold().split()
    if len(parts) == 3 and parts[0].isdigit() and parts[1] in LOCAL_MONTHS and parts[2].isdigit():
        try:
            return date(int(parts[2]), LOCAL_MONTHS[parts[1]], int(parts[0])).isoformat()
        except ValueError:
            return None
    return None


def read_posting(html, title):
    page = PostingHTML()
    page.feed(html)
    lines = [" ".join(line.split()) for line in "".join(page.text).splitlines() if line.strip()]
    text = "\n".join(lines)
    title_key = comparable(title)
    matching = [item for item in job_postings(page.structured)
                if isinstance(item.get("title"), str) and comparable(item["title"]) == title_key]
    if len(matching) > 1 or not title_key:
        return None
    title_visible = any(title_key in comparable(line) for line in lines)
    # A short listing title can match the browser title when the heading uses a tagline.
    title_in_metadata = title_key in comparable("".join(page.title)) and len(text) >= 180
    if not matching and (not (title_visible or title_in_metadata) or len(text) < len(title) + 45):
        return None
    posting = matching[0] if matching else {}
    deadline = None
    value = posting.get("validThrough")
    if isinstance(value, str):
        try:
            deadline = date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    if not deadline:
        for label in DEADLINE_LABEL.finditer(text):
            day = DATE_AT_START.match(text[label.end():label.end() + 100])
            if day and (deadline := explicit_date(day[1])):
                break
    if not deadline and (rolling := ROLLING.search(text)):
        deadline = rolling[0]
    location = structured_location(posting)
    if not location:
        for index, line in enumerate(lines):
            if match := LOCATION_LABEL.fullmatch(line):
                value = match["value"].strip()
                if not value and index + 1 < len(lines):
                    value = lines[index + 1]
                if not missing_location(value) and len(value) <= 100 and not DEADLINE_LABEL.match(value):
                    location = value
                    break
    return deadline, location


def detail_url(url):
    return urldefrag(url)[0].rstrip("/")


def enrich_postings(roles, career_url, progress, cancelled):
    targets = {}
    for role in roles:
        url = detail_url(role.url)
        if url != detail_url(career_url) and (missing_deadline(role.deadline_info) or missing_location(role.location)):
            targets.setdefault(url, []).append(role)
    if not targets:
        return {}

    def check(url):
        try:
            final_url, _, html = fetch(url, 1536 * 1024, time.monotonic() + 8, require_full_html=True)
            if detail_url(final_url) == detail_url(career_url):
                raise RuntimeError("Redirected to the job list")
            return [(role, read_posting(html, role.title)) for role in targets[url]]
        except Exception:
            logger.warning("Posting detail request failed host=%s", urlsplit(url).hostname, exc_info=True)
            return []

    def report(message):
        if progress:
            progress(message)

    details = {"detail_pages_checked": 0, "detail_pages_unavailable": 0,
               "deadlines_recovered": 0, "locations_recovered": 0}
    total = len(targets)
    report(f"Checking {total} individual posting pages for missing deadlines and locations.")
    with ThreadPoolExecutor(max_workers=5) as pool:
        remaining = iter(targets)
        active = {pool.submit(check, url) for _, url in zip(range(5), remaining)}
        while active and not (cancelled and cancelled.is_set()):
            done, active = wait(active, timeout=.25, return_when=FIRST_COMPLETED)
            for future in done:
                results = future.result()
                verified = False
                for role, fields in results:
                    if fields is None:
                        continue
                    verified = True
                    deadline, location = fields
                    if missing_deadline(role.deadline_info):
                        role.deadline_info = deadline or NO_DEADLINE
                        details["deadlines_recovered"] += bool(deadline)
                    if missing_location(role.location):
                        role.location = location or NO_LOCATION
                        role.location_key = location.casefold() if location else ""
                        details["locations_recovered"] += bool(location)
                details["detail_pages_checked" if verified else "detail_pages_unavailable"] += 1
                if results and not verified:
                    logger.info("Posting details unavailable: source did not contain a matching role")
                next_url = next(remaining, None)
                if next_url is not None and not (cancelled and cancelled.is_set()):
                    active.add(pool.submit(check, next_url))
            if done:
                checked = details["detail_pages_checked"] + details["detail_pages_unavailable"]
                report(f"Posting pages checked: {checked}/{total}. "
                       f"Deadlines found: {details['deadlines_recovered']}. "
                       f"Locations found: {details['locations_recovered']}. "
                       f"Pages unavailable: {details['detail_pages_unavailable']}.")
    return details
