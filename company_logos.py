import http.client
import ipaddress
import json
import re
import socket
import time
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


HTML_LIMIT = 768 * 1024
IMAGE_LIMIT = 384 * 1024
IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/webp", "image/gif", "image/avif",
    "image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon",
}
IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"\x00\x00\x01\x00", "image/x-icon"),
)
SHARED_BOARDS = ("greenhouse.io", "ashbyhq.com", "lever.co", "successfactors.eu", "successfactors.com")


def on_domain(host, domain):
    return host == domain or host.endswith("." + domain)


def connect_public(address, timeout, source_address=None):
    for family, kind, proto, _, target in socket.getaddrinfo(*address, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(target[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            continue
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(timeout)
            sock.connect(target)
            return sock
        except OSError:
            sock.close()
    raise OSError("No reachable public address.")


def image_type(content, declared_type):
    for signature, media_type in IMAGE_SIGNATURES:
        if content.startswith(signature):
            return media_type
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content[4:12] in {b"ftypavif", b"ftypavis"}:
        return "image/avif"
    if declared_type == "image/svg+xml" and re.search(rb"<svg[\s>]", content[:4096]):
        return declared_type
    return None


def fetch(url, limit, deadline, *, image=False, require_full_html=False):
    def unavailable(reason):
        if require_full_html:
            raise RuntimeError(reason)
        return None

    for _ in range(4):
        remaining = min(2.5, deadline - time.monotonic())
        if remaining <= 0:
            return unavailable("Request timed out")
        connection = None
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
                return unavailable("Unsupported URL")
            port = 443 if parsed.scheme == "https" else 80
            if parsed.port not in {None, port}:
                return unavailable("Unsupported port")
            connection_type = http.client.HTTPSConnection if port == 443 else http.client.HTTPConnection
            connection = connection_type(parsed.hostname, port, timeout=remaining)
            connection._create_connection = connect_public
            target = parsed.path or "/"
            if parsed.query:
                target += "?" + parsed.query
            connection.request("GET", target, headers={"User-Agent": "Mozilla/5.0 (compatible; Whence/1.0)"})
            response = connection.getresponse()
            if response.status in {301, 302, 303, 307, 308} and response.getheader("Location"):
                url = urljoin(url, response.getheader("Location"))
                continue
            kind = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if image:
                supported = kind in IMAGE_TYPES or kind == "application/octet-stream"
            else:
                supported = kind in {"text/html", "application/xhtml+xml"}
            if response.status != 200 or not supported:
                return unavailable(f"HTTP {response.status} ({kind or 'no content type'})")
            if not image:
                if require_full_html:
                    content = bytearray()
                    while len(content) <= limit:
                        if time.monotonic() >= deadline:
                            return unavailable("Timed out reading the posting")
                        chunk = response.read1(min(65536, limit + 1 - len(content)))
                        if not chunk:
                            break
                        content.extend(chunk)
                    if len(content) > limit:
                        return unavailable("The posting exceeds the HTML size limit")
                    charset = response.headers.get_content_charset() or "utf-8"
                    return url, kind, content.decode(charset, errors="replace")
                # Branding usually appears before long job lists. Parse the prefix.
                return url, kind, response.read(limit)
            content = response.read(limit + 1)
            if len(content) <= limit and (verified_type := image_type(content, kind)):
                return url, verified_type, content
            return None
        except (OSError, http.client.HTTPException, ValueError, LookupError):
            if require_full_html:
                raise
            return None
        finally:
            if connection is not None:
                connection.close()
    return unavailable("Too many redirects")


def normalize_name(value):
    return re.sub(r"[^\w]+", " ", value.casefold()).strip()


class LogoMetadata(HTMLParser):
    def __init__(self, company_name, shared):
        super().__init__()
        self.company_name = normalize_name(company_name)
        self.shared = shared
        self.logos = []
        self.icons = []
        self.previews = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link":
            rel = (attrs.get("rel") or "").lower().split()
            if attrs.get("href") and set(rel).intersection({"icon", "apple-touch-icon", "apple-touch-icon-precomposed"}):
                self.icons.append(attrs["href"])
        elif tag == "img" and attrs.get("src"):
            alt = normalize_name(attrs.get("alt") or "")
            src = attrs["src"]
            identifies_company = bool(self.company_name and self.company_name in alt)
            if identifies_company and ("logo" in alt or "logo" in src.lower()):
                self.logos.append(src)
            elif not self.shared and alt in {"logo", "company logo"}:
                self.logos.append(src)
        elif tag == "meta" and attrs.get("content"):
            if (attrs.get("property") or attrs.get("name")) in {"og:image", "twitter:image"}:
                self.previews.append(attrs["content"])


def ashby_value(html, key):
    match = re.search(r'"' + key + r'"\s*:\s*("(?:[^"\\]|\\.)*")', html)
    if match:
        try:
            return json.loads(match.group(1))
        except ValueError:
            return None
    return None


def logo_candidates(page_url, html, company_name):
    host = urlsplit(page_url).hostname
    shared = any(on_domain(host, domain) for domain in SHARED_BOARDS)
    metadata = LogoMetadata(company_name, shared)
    metadata.feed(html)
    if on_domain(host, "ashbyhq.com"):
        for key in ("logoSquareImageUrl", "logoWordmarkImageUrl"):
            if logo := ashby_value(html, key):
                yield urljoin(page_url, logo)
    for link in metadata.logos:
        yield urljoin(page_url, link)
    for link in metadata.previews:
        if "external_greenhouse_job_boards/logos/" in link or "lever-client-logos." in link:
            yield urljoin(page_url, link)
    if not shared:
        for link in metadata.icons:
            yield urljoin(page_url, link)
        yield urljoin(page_url, "/favicon.ico")


@lru_cache(maxsize=96)
def cached_logo(career_url, company_name, cache_hour):
    deadline = time.monotonic() + 7
    page = fetch(career_url, HTML_LIMIT, deadline)
    candidates = []
    if page:
        page_url, _, content = page
        html = content.decode("utf-8", errors="replace")
        candidates.extend(logo_candidates(page_url, html, company_name))
        if on_domain(urlsplit(page_url).hostname, "ashbyhq.com"):
            website = ashby_value(html, "publicWebsite")
            if not candidates and website and urlsplit(website).scheme in {"http", "https"}:
                homepage = fetch(website, HTML_LIMIT, deadline)
                if homepage:
                    url, _, html_bytes = homepage
                    candidates.extend(logo_candidates(url, html_bytes.decode("utf-8", errors="replace"), company_name))
    else:
        host = urlsplit(career_url).hostname
        if host and not any(on_domain(host, domain) for domain in SHARED_BOARDS):
            candidates.append(urljoin(career_url, "/favicon.ico"))

    for link in list(dict.fromkeys(candidates))[:5]:
        if image := fetch(link, IMAGE_LIMIT, deadline, image=True):
            _, kind, content = image
            return kind, content
    return None


def find_company_logo(career_url, company_name):
    return cached_logo(career_url, company_name, int(time.monotonic() // 3600))
