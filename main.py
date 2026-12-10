import asyncio
import html
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

import database
from accounts import Account, current_account, router as accounts_router
from company_logos import find_company_logo
from notifications import alert_scheduler, notify_manual_scan, router as alerts_router
from scraper import BrowserSession, ScanError, get_api_key, is_restricted_host, scan_career_page

PROJECT_DIR = Path(__file__).resolve().parent
FRONTEND = PROJECT_DIR / "frontend"
IDLE_SCAN = {"active": False, "message": "Ready to scan"}
SCAN_CONCURRENCY = 3
GLOBAL_SCAN_CONCURRENCY = max(1, int(os.getenv("MAX_CONCURRENT_SCANS", "2")))
SCAN_PHASE_ORDER = {"prepare": 0, "read": 1, "analyze": 2, "save": 3}
logger = logging.getLogger(__name__)
ACTIVITY_ACTIONS = {
    "signup": "Hesab yaradıldı",
    "login": "Hesaba giriş",
    "logout": "Hesabdan çıxış",
    "forgot_password": "Şifrə sıfırlama sorğusu",
    "reset_password": "Şifrə yeniləndi",
    "update_account": "Profil məlumatları yeniləndi",
    "delete_account": "Hesab silmə əməliyyatı",
    "dashboard": "Dashboard açıldı",
    "add_company": "Şirkət əlavə etmə",
    "add_companies_bulk": "Şirkətləri toplu əlavə etmə",
    "update_company": "Şirkət məlumatlarını yeniləmə",
    "update_company_keywords": "Şirkətin açar sözlərini dəyişmə",
    "delete_company": "Şirkət silmə",
    "delete_companies_bulk": "Şirkətləri toplu silmə",
    "mark_all_read": "Elanları oxunmuş kimi işarələmə",
    "mark_internship_read": "Elanı oxunmuş kimi işarələmə",
    "update_internship_status": "Müraciət statusu yeniləndi",
    "clear_internships": "Saxlanmış elanları silmə",
    "scan_one": "Şirkət üzrə skan sorğusu",
    "scan_all": "Bütün şirkətlər üzrə skan sorğusu",
    "cancel_scan": "Skanı dayandırma sorğusu",
    "save_alerts": "Avtomatik bildiriş ayarlarını saxlama",
    "test_alert_delivery": "Sınaq bildirişi göndərmə",
}


def allowed_hosts():
    raw = os.getenv("ALLOWED_HOSTS", "").strip()
    hosts = [item.strip() for item in raw.split(",") if item.strip()]
    return hosts or ["localhost", "127.0.0.1"]


def get_account_scan(app, account_id):
    scans = app.state.account_scans
    slot = scans.get(account_id)
    if slot is None:
        slot = {
            "lock": asyncio.Lock(),
            "status": IDLE_SCAN,
            "cancelled": Event(),
        }
        scans[account_id] = slot
    return slot


@asynccontextmanager
async def lifespan(app):
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s %(filename)s:%(lineno)d %(message)s")
    logger.setLevel(logging.INFO)
    database.logger.setLevel(logging.INFO)
    load_dotenv(PROJECT_DIR / ".env")
    await run_in_threadpool(database.initialize)
    logger.info("Database ready backend=%s", "Turso" if database.turso_credentials() else "SQLite")
    app.state.account_scans = {}
    app.state.global_scan_slots = asyncio.Semaphore(GLOBAL_SCAN_CONCURRENCY)
    alert_stop = asyncio.Event()
    task = asyncio.create_task(alert_scheduler(app, scan_companies, alert_stop))
    try:
        yield
    finally:
        tasks = []
        for slot in app.state.account_scans.values():
            slot["cancelled"].set()
            bg_task = slot.get("task")
            if bg_task and not bg_task.done():
                bg_task.cancel()
                tasks.append(bg_task)
        alert_stop.set()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await task


load_dotenv(PROJECT_DIR / ".env")
app = FastAPI(title="Custom URL Internship Tracker", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())
app.include_router(accounts_router)
app.include_router(alerts_router)
app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if not request.url.path.startswith("/api/auth/"):
        return await request_validation_exception_handler(request, exc)
    detail = [{"loc": error["loc"], "msg": error["msg"]} for error in exc.errors()]
    return JSONResponse({"detail": detail}, status_code=422)


class KeywordsInput(BaseModel):
    keywords: str = Field(default="", max_length=300)

    @field_validator("keywords")
    @classmethod
    def normalize_keywords(cls, value):
        terms = list(dict.fromkeys(term.strip() for term in value.split(",") if term.strip()))
        if len(terms) > 20 or any(len(term) > 50 for term in terms):
            raise ValueError("Use up to 20 comma-separated keywords, each at most 50 characters.")
        return ", ".join(terms)


class CompanyInput(KeywordsInput):
    name: str = Field(min_length=1, max_length=150)
    url: HttpUrl

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("url")
    @classmethod
    def reject_credentials(cls, value):
        if value.username is not None or value.password is not None:
            raise ValueError("Career URL cannot include credentials")
        if is_restricted_host(value.host):
            raise ValueError("Career URL must point to a public website.")
        return value


class BulkCompanyInput(BaseModel):
    lines: str = Field(min_length=1, max_length=30000)


class BulkDeleteInput(BaseModel):
    company_ids: list[UUID] = Field(min_length=1, max_length=500)

    @field_validator("company_ids")
    @classmethod
    def unique_ids(cls, value):
        return list(dict.fromkeys(value))


class ApplicationStatusInput(BaseModel):
    status: Literal["none", "applied", "interview", "offer", "rejected"]
    note: str | None = Field(default=None, max_length=300)

    @field_validator("note", mode="before")
    @classmethod
    def normalize_note(cls, value):
        return value.strip() if isinstance(value, str) else value


def _is_allowed_origin(origin: str, request: Request) -> bool:
    actual = urlsplit(str(request.base_url))
    if origin == f"{actual.scheme}://{actual.netloc}":
        return True
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    hosts = allowed_hosts()
    if parsed.hostname not in hosts:
        return False
    return parsed.scheme == "https" or parsed.hostname in {"localhost", "127.0.0.1"}


@app.middleware("http")
async def restrict_cross_origin_mutations(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and origin:
        if not _is_allowed_origin(origin, request):
            return JSONResponse({"detail": "Open the dashboard directly to make changes."}, status_code=403)
    try:
        response = await call_next(request)
    except Exception:
        await log_activity(request, 500)
        raise
    await log_activity(request, response.status_code)
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


async def log_activity(request, status):
    route = request.scope.get("route")
    name = getattr(route, "name", "")
    account_id = getattr(request.state, "activity_account_id", None)
    action = ACTIVITY_ACTIONS.get(name)
    if action and (name != "dashboard" or (account_id is not None and status == 200)):
        target_id = getattr(request.state, "activity_target_id", request.path_params.get("company_id"))
        if target_id is not None:
            try:
                target_id = str(UUID(str(target_id)))
            except ValueError:
                target_id = None
        outcome = getattr(request.state, "activity_outcome", "success")
        await run_in_threadpool(
            database.record_activity, account_id, action, "failure" if status >= 400 else outcome,
            http_status=status, target_id=target_id, details=getattr(request.state, "activity_details", None),
        )


@app.get("/api/activity")
def activity(account: Account):
    return database.list_activity(account["id"])


@app.get("/api/usage")
def usage(account: Account):
    return database.get_usage(account["id"])


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def home(request: Request):
    headers = {"Cache-Control": "no-store"}
    if current_account(request):
        return RedirectResponse("/dashboard", status_code=303, headers=headers)
    return FileResponse(FRONTEND / "index.html", headers=headers)


@app.get("/auth.html", include_in_schema=False)
def auth_page(request: Request):
    if current_account(request) and not request.query_params.get("reset"):
        return RedirectResponse("/dashboard", status_code=303, headers={"Cache-Control": "no-store"})
    return FileResponse(FRONTEND / "auth.html", headers={"Cache-Control": "no-store"})


def _account_initials(name: str) -> str:
    parts = name.strip().split()
    letters = (parts[0][0] + parts[1][0]) if len(parts) > 1 else name.strip()[:2]
    return letters.upper()


def _render_dashboard_html(account) -> str:
    content = (FRONTEND / "dashboard.html").read_text(encoding="utf-8")
    first_name = (account["first_name"] or "").strip()
    last_name = (account["last_name"] or "").strip()
    full_name = " ".join(part for part in (first_name, last_name) if part)
    email = (account["email"] or "").strip()
    if first_name:
        safe_first = html.escape(first_name)
        content = content.replace(
            '<span id="dashboard-greeting">Hello</span>',
            f'<span id="dashboard-greeting">Hello, {safe_first}!</span>',
            1,
        )
        content = content.replace(
            '<span class="profile-name" id="profile-first-name">Account</span>',
            f'<span class="profile-name" id="profile-first-name">{safe_first}</span>',
            1,
        )
    if full_name:
        safe_full = html.escape(full_name)
        safe_initials = html.escape(_account_initials(full_name))
        content = content.replace(
            '<span class="profile-avatar" id="profile-avatar" aria-hidden="true"><svg class="ui-icon"><use href="#icon-user"/></svg></span>',
            f'<span class="profile-avatar" id="profile-avatar" aria-hidden="true">{safe_initials}</span>',
            1,
        )
        content = content.replace(
            '<strong id="profile-name">Your account</strong>',
            f'<strong id="profile-name">{safe_full}</strong>',
            1,
        )
    if email:
        content = content.replace(
            '<span id="profile-email"></span>',
            f'<span id="profile-email">{html.escape(email)}</span>',
            1,
        )
    return content


@app.get("/dashboard.html", include_in_schema=False)
@app.get("/dashboard", include_in_schema=False)
def dashboard(request: Request):
    account = current_account(request)
    if not account:
        return RedirectResponse("/auth.html#sign-in", status_code=303, headers={"Cache-Control": "no-store"})
    return HTMLResponse(_render_dashboard_html(account), headers={"Cache-Control": "no-store"})


@app.get("/api/companies")
def companies(account: Account):
    return database.list_companies(account["id"])


@app.get("/api/companies/catalog")
def company_catalog(account: Account):
    entries = []
    seen_urls = set()
    for row in database.list_company_catalog(account["id"]):
        try:
            company = CompanyInput.model_validate(row)
        except ValueError:
            continue
        url = company.url
        host = url.host or ""
        suffix = host.rstrip(".").rsplit(".", 1)[-1]
        if (
            "." not in host
            or not suffix.isalpha()
            or suffix in {"local", "localhost", "internal", "test"}
        ):
            continue
        raw_url = str(url)
        parts = urlsplit(raw_url)
        norm_key = (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            parts.query,
        )
        if norm_key in seen_urls:
            continue
        seen_urls.add(norm_key)
        entries.append({"name": company.name, "url": raw_url})
    return entries


@app.get("/api/companies/{company_id}/logo")
def company_logo(company_id: UUID, account: Account):
    company = database.get_company(company_id, account["id"])
    if company is None:
        return Response(status_code=404)
    logo = find_company_logo(company["url"], company["name"])
    headers = {
        "Cache-Control": "private, max-age=3600" if logo else "private, max-age=900",
        "Vary": "Cookie",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        "X-Content-Type-Options": "nosniff",
    }
    if logo is None:
        return Response(status_code=404, headers=headers)
    media_type, content = logo
    return Response(content, media_type=media_type, headers=headers)


@app.post("/api/companies", status_code=201)
def add_company(company: CompanyInput, request: Request, account: Account):
    try:
        row = database.add_company(
            company.name, str(company.url), company.keywords, account["id"],
            limit=database.COMPANY_LIMIT,
        )
    except database.CompanyLimitError as exc:
        raise HTTPException(403, str(exc)) from None
    if row is None:
        raise HTTPException(409, "This company and career URL are already tracked.")
    request.state.activity_target_id = row["id"]
    return row


@app.post("/api/companies/bulk")
def add_companies_bulk(data: BulkCompanyInput, request: Request, account: Account):
    is_admin = bool(account["is_admin"])
    if not is_admin and database.count_companies(account["id"]) >= database.COMPANY_LIMIT:
        raise HTTPException(
            403,
            f"You can track up to {database.COMPANY_LIMIT} companies on this plan. Remove a company to add another.",
        )
    results = []
    limit_reached = False
    for line_number, raw_line in enumerate(data.lines.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) not in (2, 3):
            results.append({"line": line_number, "status": "error", "message": "Use: company name | career URL | optional keywords"})
            continue
        try:
            company = CompanyInput.model_validate({
                "name": parts[0], "url": parts[1], "keywords": parts[2] if len(parts) == 3 else ""
            })
            row = database.add_company(
                company.name, str(company.url), company.keywords, account["id"],
                limit=database.COMPANY_LIMIT,
            )
            if row is None:
                results.append({"line": line_number, "status": "duplicate", "name": company.name, "message": "Already tracked"})
            else:
                results.append({"line": line_number, "status": "added", "name": row["name"]})
        except database.CompanyLimitError as exc:
            limit_reached = True
            results.append({"line": line_number, "status": "error", "name": company.name, "message": str(exc)})
        except ValidationError as exc:
            results.append({"line": line_number, "status": "error", "message": str(exc)})
        except Exception:
            logger.exception("Bulk company add failed account_id=%s input_line=%s", account["id"], line_number)
            results.append({"line": line_number, "status": "error", "message": "Could not add the company. See the server log."})
    counts = {
        "added": sum(result["status"] == "added" for result in results),
        "duplicates": sum(result["status"] == "duplicate" for result in results),
        "errors": sum(result["status"] == "error" for result in results),
    }
    request.state.activity_details = {
        "əlavə_edildi": counts["added"], "təkrar": counts["duplicates"], "xəta": counts["errors"],
    }
    if counts["errors"]:
        request.state.activity_outcome = "partial" if counts["added"] else "failure"
    return {"results": results, "limit_reached": limit_reached, **counts}


@app.post("/api/companies/bulk-delete")
def delete_companies_bulk(data: BulkDeleteInput, account: Account):
    deleted = database.delete_companies(data.company_ids, account["id"])
    return {"deleted_ids": deleted, "deleted": len(deleted)}


@app.patch("/api/companies/{company_id}")
def update_company(company_id: UUID, data: CompanyInput, request: Request, account: Account):
    try:
        row = database.update_company(company_id, data.name, str(data.url), data.keywords, account["id"])
    except database.DuplicateCompanyError as exc:
        raise HTTPException(409, str(exc)) from None
    if row is None:
        raise HTTPException(404, "Company not found.")
    request.state.activity_target_id = row["id"]
    return row


@app.patch("/api/companies/{company_id}/keywords")
def update_company_keywords(company_id: UUID, data: KeywordsInput, request: Request, account: Account):
    row = database.update_keywords(company_id, data.keywords, account["id"])
    if row is None:
        raise HTTPException(404, "Company not found.")
    request.state.activity_target_id = row["id"]
    return row


@app.delete("/api/companies/{company_id}", status_code=204)
def delete_company(company_id: UUID, request: Request, account: Account):
    deleted_id = database.delete_company(company_id, account["id"])
    if deleted_id is None:
        raise HTTPException(404, "Company not found.")
    request.state.activity_target_id = deleted_id
    return Response(status_code=204)


@app.get("/api/internships")
def internships(account: Account, new_only: bool = False):
    return database.list_internships(new_only, account["id"])


@app.post("/api/internships/mark-all-read")
def mark_all_read(account: Account):
    return {"updated": database.mark_all_read(account["id"])}


@app.post("/api/internships/{internship_id}/read")
def mark_internship_read(internship_id: UUID, request: Request, account: Account):
    row = database.mark_internship_read(internship_id, account["id"])
    if row is None:
        raise HTTPException(404, "Role not found.")
    request.state.activity_target_id = row["id"]
    return {"id": row["id"], "is_new": False}


@app.patch("/api/internships/{internship_id}/status")
def update_internship_status(
    internship_id: UUID,
    data: ApplicationStatusInput,
    request: Request,
    account: Account,
):
    row = database.update_internship_status(
        internship_id, data.status, account["id"], note=data.note,
    )
    if row is None:
        raise HTTPException(404, "Role not found.")
    request.state.activity_target_id = row["id"]
    request.state.activity_details = {"status": data.status}
    return {
        "id": row["id"],
        "application_status": row["application_status"],
        "status_updated_at": row["status_updated_at"],
        "application_note": row["application_note"],
        "is_new": bool(row["is_new"]),
    }


@app.delete("/api/internships")
def clear_internships(account: Account):
    return {"deleted": database.clear_internships(account["id"])}


@app.get("/api/scan-status")
def scan_status(request: Request, account: Account):
    return get_account_scan(request.app, account["id"])["status"]


@app.post("/api/scan-cancel")
async def cancel_scan(request: Request, account: Account):
    slot = get_account_scan(request.app, account["id"])
    if not slot["status"].get("active"):
        raise HTTPException(409, "No scan is running for this account.")
    slot["cancelled"].set()
    slot["status"] = {
        **slot["status"],
        "stopping": True,
        "message": "Stopping scan after the current operation…",
    }
    return {"message": "Stop requested."}


async def scan_companies(app, account_id, company_id=None, *, queue_alerts=False):
    slot = get_account_scan(app, account_id)
    lock = slot["lock"]
    if lock.locked():
        raise HTTPException(409, "A scan is already running.")

    async with lock:
        cancelled = slot["cancelled"]
        cancelled.clear()

        started_at = datetime.now(timezone.utc).isoformat()
        results = []
        ordered_results = []
        ordered_new_roles = []
        completed_count = 0
        active_phases = {}
        total = 0
        error = None
        status = {
            "active": True,
            "started_at": started_at,
            "company": None,
            "phase": "prepare",
            "total": total,
            "completed": 0,
            "logs": [],
        }
        slot["status"] = status

        def progress(message, *, phase=None, company_name=None):
            nonlocal status
            if cancelled.is_set():
                return
            if company_name and phase:
                active_phases[company_name] = phase
            if active_phases:
                effective_phase = max(
                    active_phases.values(), key=lambda item: SCAN_PHASE_ORDER.get(item, 0)
                )
            else:
                effective_phase = phase or status["phase"]
            primary_company = company_name or next(iter(active_phases), status["company"])
            display_company = (
                f"{primary_company} (+{len(active_phases) - 1} active)"
                if primary_company and len(active_phases) > 1
                else primary_company
            )
            logger.info("Scan progress account_id=%s company=%r phase=%s completed=%d total=%d message=%s",
                        account_id, primary_company, phase or effective_phase, completed_count, total, message)
            log_entry = f"{company_name}: {message}" if total > 1 and company_name else message
            logs = [] if (phase == "read" and total <= 1) else status["logs"]
            status = {
                **status,
                "company": display_company,
                "phase": effective_phase,
                "message": message,
                "total": total,
                "completed": completed_count,
                "logs": [*logs[-5:], log_entry],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            slot["status"] = status

        progress("Preparing the list of companies.")
        browser_session = BrowserSession()
        try:
            async with app.state.global_scan_slots:
                if company_id is None:
                    targets = await run_in_threadpool(database.list_companies, account_id)
                else:
                    company = await run_in_threadpool(database.get_company, company_id, account_id)
                    if company is None:
                        raise HTTPException(404, "Company not found.")
                    targets = [company]

                total = len(targets)
                if not targets:
                    return {"results": [], "cancelled": cancelled.is_set(), "started_at": started_at}
                api_key = get_api_key() if not cancelled.is_set() else None
                if not api_key and not cancelled.is_set():
                    raise HTTPException(503, "Set GEMINI_API_KEY and restart the server to run scans.")

                if not queue_alerts and not cancelled.is_set():
                    current_usage = await run_in_threadpool(database.get_usage, account_id)
                    if not current_usage["unlimited"]:
                        remaining = current_usage["daily_scans_remaining"]
                        daily_limit = current_usage["daily_scan_limit"]
                        used = current_usage["daily_scans_used"]
                        if remaining <= 0:
                            raise HTTPException(
                                429,
                                f"Daily scan limit reached ({used}/{daily_limit} used). Resets at 00:00 UTC.",
                            )
                        if company_id is None and remaining < len(targets):
                            noun = "scan" if remaining == 1 else "scans"
                            raise HTTPException(
                                429,
                                f"Only {remaining} daily {noun} remaining ({used}/{daily_limit} used), "
                                f"but scanning all requires {len(targets)}. Scan individual companies or wait until 00:00 UTC.",
                            )

                ordered_results = [None] * total
                ordered_new_roles = [[] for _ in range(total)]
                target_fields = await run_in_threadpool(database.get_account_target_fields, account_id)
                concurrency = 1 if queue_alerts else min(SCAN_CONCURRENCY, total)
                semaphore = asyncio.Semaphore(concurrency)
                launch_lock = asyncio.Lock()
                db_lock = asyncio.Lock()

                async def scan_target(index, company):
                    nonlocal completed_count
                    company_name = company["name"]
                    async with semaphore:
                        if cancelled.is_set():
                            return
                        try:
                            loop = asyncio.get_running_loop()
                            async with launch_lock:
                                if cancelled.is_set():
                                    return
                                async with db_lock:
                                    if not queue_alerts:
                                        allowed, current_usage = await run_in_threadpool(
                                            database.consume_daily_scan, account_id, 1
                                        )
                                        if not allowed:
                                            raise HTTPException(
                                                429,
                                                f"Daily scan limit reached ({current_usage['daily_scans_used']}/"
                                                f"{current_usage['daily_scan_limit']} used). Resets at 00:00 UTC.",
                                            )
                                    previous = await run_in_threadpool(database.get_scan_cache, company["id"])
                                progress("Checking the career page.", phase="read", company_name=company_name)
                                entered = Event()

                                def _invoke_scanner():
                                    entered.set()
                                    return scan_career_page(
                                        company["url"],
                                        api_key,
                                        company["keywords"],
                                        lambda message, name=company_name: loop.call_soon_threadsafe(
                                            lambda: progress(message, company_name=name)
                                        ),
                                        cancelled,
                                        previous,
                                        on_analysis=lambda name=company_name: loop.call_soon_threadsafe(
                                            lambda: progress(
                                                "Checking candidate listings.", phase="analyze", company_name=name
                                            )
                                        ),
                                        browser_session=browser_session,
                                        target_fields=target_fields,
                                    )

                                scan_future = loop.run_in_executor(None, _invoke_scanner)
                                await run_in_threadpool(entered.wait, 1.0)
                                if total > 1:
                                    await asyncio.sleep(0.005)

                            result = {"company_id": company["id"], "company_name": company_name, "new_count": 0}
                            found = []
                            inserted = 0
                            try:
                                found, summary, cache = await scan_future
                                if cancelled.is_set():
                                    return
                                progress("Saving verified results to the database.", phase="save", company_name=company_name)
                                summary["at"] = datetime.now(timezone.utc).isoformat()
                                company_new_roles = [] if not queue_alerts else None
                                async with db_lock:
                                    inserted = await run_in_threadpool(
                                        database.record_scan, company["id"], found, summary, cache,
                                        queue_alerts=queue_alerts, inserted_roles=company_new_roles,
                                    )
                                if inserted is None:
                                    raise ScanError("The company was deleted during the scan.")
                                if company_new_roles:
                                    for role in company_new_roles:
                                        role["company_name"] = company_name
                                    ordered_new_roles[index].extend(company_new_roles)
                                result.update(summary)
                                if summary["coverage_status"] == "partial":
                                    logger.warning("Partial scan for %s: %s", company_name, summary["coverage_note"])
                            except ScanError as exc:
                                if cancelled.is_set():
                                    return
                                result["error"] = str(exc)
                            except Exception:
                                logger.exception("Unexpected scan error for %s", company_name)
                                result["error"] = "Unexpected scan error. See the server log."

                            async with db_lock:
                                if "error" in result:
                                    logger.warning("Scan failed for %s: %s", company_name, result["error"])
                                    try:
                                        await run_in_threadpool(database.record_scan_failure, company["id"], {
                                            "at": datetime.now(timezone.utc).isoformat(),
                                            "error": result["error"],
                                            "coverage_status": "error",
                                            "coverage_note": result["error"],
                                        })
                                    except Exception:
                                        logger.exception("Could not save scan failure for %s", company_name)
                                    outcome = "failure"
                                    details = {"message": result["error"]}
                                else:
                                    outcome = "partial" if result["coverage_status"] == "partial" else "success"
                                    details = {
                                        "tapılan_elanlar": result.get("found_count", len(found)),
                                        "yeni_elanlar": inserted, "yoxlanmış_səhifələr": result.get("pages"),
                                    }
                                await run_in_threadpool(
                                    database.record_activity, account_id,
                                    "Avtomatik skan" if queue_alerts else "Şirkət skanı",
                                    outcome, target_id=company["id"], details=details,
                                )

                            ordered_results[index] = result
                            completed_count += 1
                        finally:
                            active_phases.pop(company_name, None)

                await asyncio.gather(*(scan_target(index, company) for index, company in enumerate(targets)))
                results = [item for item in ordered_results if item is not None]
                manual_new_roles = [role for bucket in ordered_new_roles for role in bucket]
                if not queue_alerts and not cancelled.is_set() and results:
                    await run_in_threadpool(notify_manual_scan, account_id, results, manual_new_roles)
                return {"results": results, "cancelled": cancelled.is_set(), "started_at": started_at}
        except asyncio.CancelledError:
            cancelled.set()
            raise
        except HTTPException as exc:
            error = exc.detail
            logger.warning("Scan request failed account_id=%s status=%s message=%s", account_id, exc.status_code, error)
            raise
        except Exception:
            error = "Unexpected scan error. See the server log."
            logger.exception("Scan batch failed account_id=%s", account_id)
            raise
        finally:
            await run_in_threadpool(browser_session.close)
            results = [item for item in ordered_results if item is not None]
            stopped = cancelled.is_set()
            outcome = "error" if error else "cancelled" if stopped else "complete"
            logger.info("Scan finished account_id=%s outcome=%s completed=%d total=%d",
                        account_id, outcome, len(results), total)
            slot["status"] = {
                "active": False,
                "started_at": started_at,
                "outcome": outcome,
                "message": error or ("Scan stopped." if stopped else "Scan complete."),
                "cancelled": stopped,
                "results": [
                    {key: result[key] for key in ("company_name", "new_count", "coverage_status", "error") if key in result}
                    for result in results
                ],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }


async def _run_background_scan(app, account_id, company_id=None):
    try:
        await scan_companies(app, account_id, company_id)
    except (HTTPException, asyncio.CancelledError):
        pass
    except Exception:
        pass


async def start_background_scan(app, account_id, company_id=None):
    slot = get_account_scan(app, account_id)
    if slot["lock"].locked() or slot["status"].get("active"):
        raise HTTPException(409, "A scan is already running.")

    if company_id is None:
        targets = await run_in_threadpool(database.list_companies, account_id)
    else:
        company = await run_in_threadpool(database.get_company, company_id, account_id)
        if company is None:
            raise HTTPException(404, "Company not found.")
        targets = [company]

    started_at = datetime.now(timezone.utc).isoformat()
    if not targets:
        return {"results": [], "cancelled": False, "started_at": started_at}

    if not get_api_key():
        raise HTTPException(503, "Set GEMINI_API_KEY and restart the server to run scans.")

    current_usage = await run_in_threadpool(database.get_usage, account_id)
    if not current_usage["unlimited"]:
        remaining = current_usage["daily_scans_remaining"]
        daily_limit = current_usage["daily_scan_limit"]
        used = current_usage["daily_scans_used"]
        if remaining <= 0:
            raise HTTPException(
                429,
                f"Daily scan limit reached ({used}/{daily_limit} used). Resets at 00:00 UTC.",
            )
        if company_id is None and remaining < len(targets):
            noun = "scan" if remaining == 1 else "scans"
            raise HTTPException(
                429,
                f"Only {remaining} daily {noun} remaining ({used}/{daily_limit} used), "
                f"but scanning all requires {len(targets)}. Scan individual companies or wait until 00:00 UTC.",
            )

    slot["cancelled"].clear()
    slot["status"] = {
        "active": True,
        "started_at": started_at,
        "company": targets[0]["name"] if len(targets) == 1 else None,
        "phase": "prepare",
        "total": len(targets),
        "completed": 0,
        "message": "Preparing the list of companies.",
        "logs": [],
        "updated_at": started_at,
    }
    slot["task"] = asyncio.create_task(_run_background_scan(app, account_id, company_id))
    return JSONResponse({"started": True, "active": True, "started_at": started_at}, status_code=202)


@app.post("/api/companies/scan-all")
async def scan_all(request: Request, account: Account, background: bool = False):
    if background:
        return await start_background_scan(request.app, account["id"])
    return await scan_companies(request.app, account["id"])


@app.post("/api/companies/{company_id}/scan")
async def scan_one(company_id: UUID, request: Request, account: Account, background: bool = False):
    request.state.activity_target_id = str(company_id)
    if background:
        return await start_background_scan(request.app, account["id"], company_id)
    return await scan_companies(request.app, account["id"], company_id)


FRONTEND_FILES = {
    "styles.css", "dashboard.css", "navigation.js", "showcase.js", "guide.js",
    "api.js", "auth.js", "dashboard.js",
}


@app.get("/{filename}", include_in_schema=False)
def frontend_file(filename: str):
    if filename not in FRONTEND_FILES:
        raise HTTPException(404)
    return FileResponse(FRONTEND / filename)
