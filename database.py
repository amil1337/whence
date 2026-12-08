from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import logging
import os
import re
from pathlib import Path
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

from posting_details import DEADLINE_LABEL, NO_DEADLINE, NO_LOCATION, explicit_date, missing_location
from role_categories import infer_role_category, normalize_category, normalize_target_fields

DB_PATH = Path(__file__).with_name("tracker.db")
COMPANY_LIMIT = 20
SCANS_PER_COMPANY = 3
APPLICATION_STATUSES = ("none", "applied", "interview", "offer", "rejected")
logger = logging.getLogger(__name__)


class CompanyLimitError(Exception):
    pass


class DuplicateCompanyError(Exception):
    pass


def turso_credentials():
    if os.getenv("TRACKER_DB_MODE") == "sqlite":
        return None
    url = os.getenv("TURSO_DATABASE_URL", "").strip()
    token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
    if not url or not token:
        raise RuntimeError("Set TURSO_DATABASE_URL and TURSO_AUTH_TOKEN in .env.")
    parts = urlsplit(url)
    if parts.scheme not in {"libsql", "https"} or not parts.hostname or parts.username or parts.password:
        raise RuntimeError("TURSO_DATABASE_URL must be a libsql:// or https:// database URL.")
    return url, token


class TursoRow(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class TursoCursor:
    def __init__(self, cursor):
        self.cursor = cursor
        self.columns = tuple(column[0] for column in cursor.description or ())

    def fetchone(self):
        row = self.cursor.fetchone()
        return None if row is None else TursoRow(zip(self.columns, row))

    def fetchall(self):
        return [TursoRow(zip(self.columns, row)) for row in self.cursor.fetchall() or ()]

    def __iter__(self):
        return iter(self.fetchall())

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class TursoConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, parameters=()):
        return TursoCursor(self.connection.execute(sql, parameters))

    def __getattr__(self, name):
        return getattr(self.connection, name)


@contextmanager
def connect():
    credentials = turso_credentials()
    if credentials is None:
        with closing(sqlite3.connect(DB_PATH)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn
        return

    import libsql

    url, token = credentials
    with closing(libsql.connect(database=url, auth_token=token)) as connection, connection:
        yield TursoConnection(connection)


UUID4_SQL = """lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' ||
    substr(hex(randomblob(2)), 2) || '-' ||
    substr('89ab', (random() & 3) + 1, 1) || substr(hex(randomblob(2)), 2) ||
    '-' || hex(randomblob(6)))"""

TRACKER_TABLES = (
    "accounts", "companies", "internships", "sessions",
    "scan_state", "alert_schedule", "alert_outbox", "activity_log",
    "daily_scan_usage",
)

TRACKER_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT NOT NULL PRIMARY KEY DEFAULT ({UUID4_SQL}),
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
    target_fields TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS companies (
    id TEXT NOT NULL PRIMARY KEY DEFAULT ({UUID4_SQL}),
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_scanned_at TEXT,
    keywords TEXT NOT NULL DEFAULT '',
    account_id TEXT REFERENCES accounts(id)
);
CREATE TABLE IF NOT EXISTS activity_log (
    id TEXT NOT NULL PRIMARY KEY DEFAULT ({UUID4_SQL}),
    occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('success', 'partial', 'failure', 'cancelled')),
    http_status INTEGER,
    target_id TEXT,
    details TEXT NOT NULL DEFAULT '{{}}'
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT NOT NULL PRIMARY KEY DEFAULT ({UUID4_SQL}),
    token_hash TEXT NOT NULL UNIQUE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS internships (
    id TEXT NOT NULL PRIMARY KEY DEFAULT ({UUID4_SQL}),
    company_id TEXT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    location TEXT NOT NULL,
    location_key TEXT NOT NULL DEFAULT '',
    deadline_info TEXT,
    found_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    is_new INTEGER NOT NULL DEFAULT 1 CHECK (is_new IN (0, 1)),
    application_status TEXT NOT NULL DEFAULT 'none' CHECK (application_status IN ('none', 'applied', 'interview', 'offer', 'rejected')),
    status_updated_at TEXT,
    application_note TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'other',
    UNIQUE (company_id, title, url, location_key)
);
CREATE TABLE IF NOT EXISTS scan_state (
    company_id TEXT NOT NULL PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    cache TEXT
);
CREATE TABLE IF NOT EXISTS alert_schedule (
    account_id TEXT NOT NULL PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    channel TEXT NOT NULL CHECK (channel IN ('telegram', 'gmail')),
    interval_hours INTEGER NOT NULL CHECK (interval_hours IN (24, 48, 72)),
    next_run_at INTEGER,
    last_run_at INTEGER,
    last_status TEXT,
    channels TEXT,
    telegram_username TEXT,
    telegram_target TEXT,
    email_recipient TEXT
);
CREATE TABLE IF NOT EXISTS alert_outbox (
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    internship_id TEXT NOT NULL REFERENCES internships(id) ON DELETE CASCADE,
    delivered INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, internship_id)
);
CREATE TABLE IF NOT EXISTS daily_scan_usage (
    account_id TEXT NOT NULL PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    usage_date TEXT NOT NULL,
    manual_scans INTEGER NOT NULL DEFAULT 0 CHECK (manual_scans >= 0)
);
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS signup_verifications (
    email TEXT PRIMARY KEY,
    code_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    sent_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS tracker_activity_by_account ON activity_log (account_id, occurred_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS tracker_company_per_account
    ON companies (COALESCE(account_id, ''), name, url);
"""


def initialize():
    with connect() as conn:
        initialize_schema(conn)


def initialize_schema(conn):
    conn.execute("BEGIN IMMEDIATE")
    columns = {row["name"]: row["type"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if columns.get("id") == "INTEGER" or (not columns and conn.execute("PRAGMA table_info(companies)").fetchone()):
        migrate_uuid_keys(conn)
    else:
        create_tracker_schema(conn)


def create_tracker_schema(conn):
    # executescript can commit its caller's transaction on SQLite.
    for statement in TRACKER_SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)
    account_columns = {row["name"] for row in conn.execute("PRAGMA table_info(accounts)")}
    if "is_admin" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
    if "target_fields" not in account_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN target_fields TEXT NOT NULL DEFAULT '[]'")
    internship_columns = {row["name"] for row in conn.execute("PRAGMA table_info(internships)")}
    if "application_status" not in internship_columns:
        conn.execute("ALTER TABLE internships ADD COLUMN application_status TEXT NOT NULL DEFAULT 'none'")
    if "status_updated_at" not in internship_columns:
        conn.execute("ALTER TABLE internships ADD COLUMN status_updated_at TEXT")
    if "application_note" not in internship_columns:
        conn.execute("ALTER TABLE internships ADD COLUMN application_note TEXT NOT NULL DEFAULT ''")
    if "category" not in internship_columns:
        conn.execute("ALTER TABLE internships ADD COLUMN category TEXT NOT NULL DEFAULT 'other'")
        by_category = {}
        for role_row in conn.execute("SELECT id, title FROM internships").fetchall():
            inferred = infer_role_category(role_row["title"])
            if inferred != "other":
                by_category.setdefault(inferred, []).append(role_row["id"])
        for category_id, role_ids in by_category.items():
            for offset in range(0, len(role_ids), 100):
                chunk = role_ids[offset:offset + 100]
                placeholders = ", ".join("?" for _ in chunk)
                conn.execute(
                    f"UPDATE internships SET category = ? WHERE id IN ({placeholders})",
                    (category_id, *chunk),
                )
    alert_sql = conn.execute(
        "SELECT sql FROM sqlite_schema WHERE type = 'table' AND name = 'alert_schedule'"
    ).fetchone()
    if alert_sql and "(6, 12, 24)" in (alert_sql["sql"] or ""):
        conn.execute("ALTER TABLE alert_schedule RENAME TO legacy_alert_schedule")
        conn.execute("""
            CREATE TABLE alert_schedule (
                account_id TEXT NOT NULL PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                channel TEXT NOT NULL CHECK (channel IN ('telegram', 'gmail')),
                interval_hours INTEGER NOT NULL CHECK (interval_hours IN (24, 48, 72)),
                next_run_at INTEGER,
                last_run_at INTEGER,
                last_status TEXT,
                channels TEXT,
                telegram_username TEXT,
                telegram_target TEXT,
                email_recipient TEXT
            )
        """)
        conn.execute("""
            INSERT INTO alert_schedule (
                account_id, enabled, channel, interval_hours, next_run_at,
                last_run_at, last_status, channels, telegram_username,
                telegram_target, email_recipient
            )
            SELECT
                account_id, enabled, channel,
                CASE WHEN interval_hours IN (24, 48, 72) THEN interval_hours ELSE 24 END,
                next_run_at, last_run_at, last_status, channels,
                telegram_username, telegram_target, email_recipient
            FROM legacy_alert_schedule
        """)
        conn.execute("DROP TABLE legacy_alert_schedule")


def migrate_uuid_keys(conn):
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("Legacy tracker has broken foreign keys.")
    existing = {
        row["name"] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    }
    for table in TRACKER_TABLES:
        if table in existing:
            conn.execute(f"ALTER TABLE {table} RENAME TO legacy_{table}")
    create_tracker_schema(conn)

    projections = {
        "accounts": {"id": legacy_uuid(conn, "accounts")},
        "companies": {"id": legacy_uuid(conn, "companies"), "account_id": migrated_key("accounts", "account_id")},
        "internships": {"id": legacy_uuid(conn, "internships"), "company_id": migrated_key("companies", "company_id")},
        "sessions": {"account_id": migrated_key("accounts", "account_id")},
        "scan_state": {"company_id": migrated_key("companies", "company_id")},
        "alert_schedule": {"account_id": migrated_key("accounts", "account_id")},
        "alert_outbox": {"account_id": migrated_key("accounts", "account_id"),
                         "internship_id": migrated_key("internships", "internship_id")},
        "activity_log": {"id": UUID4_SQL, "target_id": "(SELECT id FROM uuid_company_targets WHERE legacy_id = old.target_id)",
                         "account_id": migrated_key("accounts", "account_id")},
        "daily_scan_usage": {"account_id": migrated_key("accounts", "account_id")},
    }
    for table in TRACKER_TABLES:
        if table not in existing:
            continue
        if table == "activity_log":
            # Historical activity may refer to companies that were deleted.
            conn.execute("CREATE TABLE uuid_company_targets (legacy_id INTEGER PRIMARY KEY, id TEXT NOT NULL)")
            conn.execute(f"""
                INSERT INTO uuid_company_targets
                SELECT refs.target_id, COALESCE(c.id, {UUID4_SQL})
                FROM (SELECT DISTINCT target_id FROM legacy_activity_log WHERE target_id IS NOT NULL) AS refs
                LEFT JOIN companies AS c ON c.rowid = refs.target_id
            """)
        old_columns = {row["name"].casefold() for row in conn.execute(f"PRAGMA table_info(legacy_{table})")}
        columns = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})") if row["name"].casefold() in old_columns]
        fields = ", ".join(f'"{column}"' for column in columns)
        values = ", ".join(projections[table].get(column, f'old."{column}"') for column in columns)
        order = "old.rowid"
        if "id" in old_columns:
            fields = "rowid, " + fields
            values = "old.id, " + values
        conn.execute(f'INSERT INTO "{table}" ({fields}) SELECT {values} FROM legacy_{table} AS old ORDER BY {order}')
        before = conn.execute(f"SELECT COUNT(*) FROM legacy_{table}").fetchone()[0]
        after = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if before != after:
            raise RuntimeError(f"UUID migration changed the record count for {table}.")
        logger.info("UUID migration table=%s records=%s", table, after)

    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise RuntimeError("UUID migration failed the foreign-key check.")
    for table in reversed(TRACKER_TABLES):
        if table in existing:
            conn.execute(f"DROP TABLE legacy_{table}")
    conn.execute("DROP TABLE IF EXISTS uuid_company_targets")
    conn.execute("DROP TABLE IF EXISTS account_id_counter")


def legacy_uuid(conn, table):
    columns = {row["name"] for row in conn.execute(f"PRAGMA table_info(legacy_{table})")}
    return f"COALESCE(old.public_id, {UUID4_SQL})" if "public_id" in columns else UUID4_SQL


def migrated_key(table, column):
    return f"(SELECT id FROM {table} WHERE rowid = old.{column})"


def record_activity(account_id, action, outcome, *, http_status=None, target_id=None, details=None):
    logger.log(
        logging.WARNING if outcome in ("failure", "partial") else logging.INFO,
        "activity action=%s outcome=%s account_id=%s http_status=%s target_id=%s details=%s",
        action, outcome, account_id, http_status, target_id, details or {},
    )
    try:
        with connect() as conn:
            conn.execute("""
                INSERT INTO activity_log (account_id, action, outcome, http_status, target_id, details)
                VALUES ((SELECT id FROM accounts WHERE id = ?), ?, ?, ?, ?, ?)
            """, (account_id, action, outcome, http_status, target_id, json.dumps(details or {}, ensure_ascii=False)))
    except Exception:
        logger.exception("Could not save activity action=%s outcome=%s account_id=%s", action, outcome, account_id)


def list_activity(account_id):
    with connect() as conn:
        rows = conn.execute("""
            SELECT id, occurred_at, "action" AS "action", outcome, http_status, target_id, details
            FROM activity_log WHERE account_id = ? ORDER BY occurred_at DESC, rowid DESC LIMIT 100
        """, (account_id,))
        return [dict(row) | {"details": json.loads(row["details"])} for row in rows]


def list_companies(account_id=None):
    with connect() as conn:
        rows = conn.execute("""
            SELECT c.*, s.summary AS scan_summary
            FROM companies AS c
            LEFT JOIN scan_state AS s ON s.company_id = c.id
            WHERE c.account_id IS ?
            ORDER BY c.name COLLATE NOCASE, c.id
        """, (account_id,))
        return [
            {**row, "scan_summary": json.loads(row["scan_summary"]) if row["scan_summary"] else None}
            for row in rows
        ]


def list_company_catalog(account_id=None):
    with connect() as conn:
        return [dict(row) for row in conn.execute("""
            SELECT DISTINCT name, url
            FROM companies
            ORDER BY name COLLATE NOCASE, url
        """)]


def get_company(company_id, account_id=None):
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM companies WHERE id = ? AND account_id IS ?", (str(company_id), account_id)
        ).fetchone()
        return dict(row) if row else None


def is_admin_account(conn, account_id):
    if not account_id:
        return False
    row = conn.execute("SELECT is_admin FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return bool(row and row["is_admin"])


def parse_target_fields(raw):
    if isinstance(raw, (list, tuple)):
        return normalize_target_fields(raw)
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return normalize_target_fields(parsed if isinstance(parsed, list) else [])


def get_account_target_fields(account_id):
    if not account_id:
        return []
    with connect() as conn:
        row = conn.execute("SELECT target_fields FROM accounts WHERE id = ?", (account_id,)).fetchone()
    return parse_target_fields(row["target_fields"]) if row else []


def count_companies(account_id=None):
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM companies WHERE account_id IS ?", (account_id,)
        ).fetchone()[0]


def add_company(name, url, keywords="", account_id=None, *, limit=None):
    with connect() as conn:
        if limit is not None:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT 1 FROM companies WHERE COALESCE(account_id, '') = COALESCE(?, '') AND name = ? AND url = ?",
                (account_id, name, url),
            ).fetchone()
            if existing is not None:
                return None
            if not is_admin_account(conn, account_id):
                count = conn.execute(
                    "SELECT COUNT(*) FROM companies WHERE account_id IS ?", (account_id,)
                ).fetchone()[0]
                if count >= limit:
                    raise CompanyLimitError(
                        f"You can track up to {limit} companies on this plan. Remove a company to add another."
                    )
        row = conn.execute(
            "INSERT INTO companies (name, url, keywords, account_id, id) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT DO NOTHING RETURNING *",
            (name, url, keywords, account_id, str(uuid4())),
        ).fetchone()
        return dict(row) if row else None


def utc_now():
    return datetime.now(timezone.utc)


def utc_usage_window(now=None):
    current = (now or utc_now()).astimezone(timezone.utc)
    today = current.date()
    next_reset = datetime(today.year, today.month, today.day, tzinfo=timezone.utc) + timedelta(days=1)
    return today.isoformat(), next_reset.isoformat()


def _usage_payload(company_count, daily_scans_used, usage_date, resets_at, *, is_admin=False):
    if is_admin:
        return {
            "is_admin": True,
            "unlimited": True,
            "company_count": company_count,
            "company_limit": None,
            "companies_remaining": None,
            "scans_per_company": SCANS_PER_COMPANY,
            "daily_scan_limit": None,
            "daily_scans_used": daily_scans_used,
            "daily_scans_remaining": None,
            "usage_date": usage_date,
            "resets_at": resets_at,
        }
    daily_scan_limit = company_count * SCANS_PER_COMPANY
    return {
        "is_admin": False,
        "unlimited": False,
        "company_count": company_count,
        "company_limit": COMPANY_LIMIT,
        "companies_remaining": max(0, COMPANY_LIMIT - company_count),
        "scans_per_company": SCANS_PER_COMPANY,
        "daily_scan_limit": daily_scan_limit,
        "daily_scans_used": daily_scans_used,
        "daily_scans_remaining": max(0, daily_scan_limit - daily_scans_used),
        "usage_date": usage_date,
        "resets_at": resets_at,
    }


def get_usage(account_id, *, now=None):
    usage_date, resets_at = utc_usage_window(now)
    with connect() as conn:
        admin = is_admin_account(conn, account_id)
        company_count = conn.execute(
            "SELECT COUNT(*) FROM companies WHERE account_id IS ?", (account_id,)
        ).fetchone()[0]
        row = conn.execute(
            "SELECT usage_date, manual_scans FROM daily_scan_usage WHERE account_id = ?",
            (account_id,),
        ).fetchone()
    daily_scans_used = row["manual_scans"] if row and row["usage_date"] == usage_date else 0
    return _usage_payload(company_count, daily_scans_used, usage_date, resets_at, is_admin=admin)


def consume_daily_scan(account_id, count=1, *, now=None):
    usage_date, resets_at = utc_usage_window(now)
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        admin = is_admin_account(conn, account_id)
        company_count = conn.execute(
            "SELECT COUNT(*) FROM companies WHERE account_id IS ?", (account_id,)
        ).fetchone()[0]
        daily_scan_limit = company_count * SCANS_PER_COMPANY
        row = conn.execute(
            "SELECT usage_date, manual_scans FROM daily_scan_usage WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        used = row["manual_scans"] if row and row["usage_date"] == usage_date else 0
        if not admin and used + count > daily_scan_limit:
            return False, _usage_payload(company_count, used, usage_date, resets_at, is_admin=False)
        new_used = used + count
        conn.execute(
            """
            INSERT INTO daily_scan_usage (account_id, usage_date, manual_scans)
            VALUES (?, ?, ?)
            ON CONFLICT (account_id) DO UPDATE SET
                usage_date = excluded.usage_date,
                manual_scans = excluded.manual_scans
            """,
            (account_id, usage_date, new_used),
        )
        return True, _usage_payload(company_count, new_used, usage_date, resets_at, is_admin=admin)


def update_keywords(company_id, keywords, account_id=None):
    with connect() as conn:
        row = conn.execute(
            "UPDATE companies SET keywords = ? WHERE id = ? AND account_id IS ? RETURNING *",
            (keywords, str(company_id), account_id),
        ).fetchone()
        return dict(row) if row else None


def update_company(company_id, name, url, keywords="", account_id=None):
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT * FROM companies WHERE id = ? AND account_id IS ?",
            (str(company_id), account_id),
        ).fetchone()
        if current is None:
            return None
        duplicate = conn.execute(
            "SELECT 1 FROM companies WHERE COALESCE(account_id, '') = COALESCE(?, '') AND name = ? AND url = ? AND id != ?",
            (account_id, name, url, str(company_id)),
        ).fetchone()
        if duplicate is not None:
            raise DuplicateCompanyError("This company and career URL are already tracked.")
        row = conn.execute(
            "UPDATE companies SET name = ?, url = ?, keywords = ? WHERE id = ? AND account_id IS ? RETURNING *",
            (name, url, keywords, str(company_id), account_id),
        ).fetchone()
        if current["url"] != url:
            conn.execute("DELETE FROM scan_state WHERE company_id = ?", (str(company_id),))
        return dict(row) if row else None


def delete_company(company_id, account_id=None):
    with connect() as conn:
        row = conn.execute(
            "DELETE FROM companies WHERE id = ? AND account_id IS ? RETURNING id", (str(company_id), account_id)
        ).fetchone()
        return row["id"] if row else None


def delete_companies(company_ids, account_id=None):
    if not company_ids:
        return []
    ids = [str(company_id) for company_id in company_ids]
    slots = ", ".join("?" for _ in ids)
    with connect() as conn:
        rows = conn.execute(
            f"DELETE FROM companies WHERE account_id IS ? AND id IN ({slots}) RETURNING id",
            (account_id, *ids),
        ).fetchall()
        return [row["id"] for row in rows]


def get_scan_cache(company_id):
    with connect() as conn:
        row = conn.execute("SELECT cache FROM scan_state WHERE company_id = ?", (company_id,)).fetchone()
        return json.loads(row["cache"]) if row and row["cache"] else {}


def store_scan_state(conn, company_id, summary, cache=None):
    conn.execute(
        """
        INSERT INTO scan_state (company_id, summary, cache)
        SELECT id, ?, ? FROM companies WHERE id = ?
        ON CONFLICT (company_id) DO UPDATE SET
            summary = excluded.summary, cache = COALESCE(excluded.cache, scan_state.cache)
        """,
        (json.dumps(summary), json.dumps(cache) if cache is not None else None, company_id),
    )


def record_scan_failure(company_id, summary):
    with connect() as conn:
        store_scan_state(conn, company_id, summary)


def source_key(url):
    parts = urlsplit(url)
    return parts.netloc.lower(), parts.path.rstrip("/")


def role_key(company_id, career_url, title, url, location_key=""):
    source = source_key(career_url)
    title = " ".join(title.casefold().split())
    parts = urlsplit(url)
    host, path = source_key(url)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    stable_id_names = {
        "career_job_req_id", "job_req_id", "jobreqid", "job_id", "jobid",
        "requisition_id", "requisitionid", "req_id", "reqid", "posting_id",
        "postingid", "job_posting_id", "jobpostingid", "gh_jid",
    }
    stable_id = next(
        ((name.casefold(), value.strip()) for name, value in query_pairs
         if name.casefold() in stable_id_names and value.strip()),
        None,
    )
    if stable_id:
        return source, host, path, stable_id, location_key

    parent, _, posting_id = path.rpartition("/")
    if parent.endswith("/careers/job") and posting_id.isdecimal():
        return source, host, path, location_key
    google_postings = "/about/careers/applications/jobs/results/"
    if host in {"google.com", "www.google.com"} and path.startswith(google_postings):
        posting_id = path[len(google_postings):].split("-", 1)[0]
        if posting_id.isdecimal():
            return source, "google", posting_id, location_key

    volatile_query_names = {
        "_s.crb", "browsertimezone", "jobalertcontroller_jobalertid",
        "jobalertcontroller_jobalertname",
    }
    query = [
        (name, value)
        for name, value in query_pairs
        if not name.lower().startswith("utm_")
        and name.lower() not in {"gclid", "fbclid", "msclkid"}
        and name.casefold() not in volatile_query_names
    ]
    if (host, path) == source:
        return company_id, title, host, path, urlencode(sorted(query)), parts.fragment, location_key
    return source, title, host, path, urlencode(sorted(query)), parts.fragment, location_key


def record_scan(company_id, internships, summary=None, cache=None, *, queue_alerts=False, inserted_roles=None):
    with connect() as conn:
        updated = conn.execute(
            "UPDATE companies SET last_scanned_at = CURRENT_TIMESTAMP WHERE id = ? RETURNING url, account_id", (company_id,)
        ).fetchone()
        if updated is None:
            return None

        career_url = updated["url"]
        saved = {}
        own_keys = set()
        own_rows = {}
        known_location_keys = {}
        rows = conn.execute(
            """
            SELECT i.*, c.url AS career_url
            FROM internships AS i JOIN companies AS c ON c.id = i.company_id
            WHERE c.account_id IS ?
            ORDER BY i.rowid
            """, (updated["account_id"],)
        )
        for row in rows:
            key = role_key(row["company_id"], row["career_url"], row["title"], row["url"], row["location_key"])
            saved.setdefault(key, row)
            if row["company_id"] == company_id:
                own_keys.add(key)
                own_rows.setdefault(key, row)
                if row["location_key"]:
                    known_location_keys.setdefault(key[:-1], set()).add(key)

        new_count = 0
        incoming_location_keys = {}
        for item in internships:
            if item.location_key:
                key = role_key(company_id, career_url, item.title, item.url, item.location_key)
                incoming_location_keys.setdefault(key[:-1], set()).add(key)
        for item in internships:
            key = role_key(company_id, career_url, item.title, item.url, item.location_key)
            if item.location_key and key not in own_keys:
                legacy_key = (*key[:-1], "")
                legacy = own_rows.get(legacy_key)
                if legacy and (" ".join(legacy["location"].casefold().split()) == item.location_key
                               or (missing_location(legacy["location"]) and len(incoming_location_keys[key[:-1]]) == 1)):
                    conn.execute("UPDATE internships SET location_key = ? WHERE id = ?", (item.location_key, legacy["id"]))
                    own_rows[key] = own_rows.pop(legacy_key)
                    own_keys.remove(legacy_key)
                    own_keys.add(key)
                    known_location_keys.setdefault(key[:-1], set()).add(key)
            elif not item.location_key and key not in own_keys:
                options = known_location_keys.get(key[:-1], set())
                if len(options) == 1:
                    key = next(iter(options))
            if key in own_keys:
                existing_row = own_rows[key]
                role_category = normalize_category(getattr(item, "category", ""), item.title)
                conn.execute(
                    """UPDATE internships SET
                        location = CASE WHEN ? = 'Not specified' OR (? = ? AND location_key != '')
                                        THEN location ELSE ? END,
                        deadline_info = CASE WHEN ? = ? AND deadline_info IS NOT NULL
                                             AND LOWER(TRIM(deadline_info)) NOT IN
                                                 ('', 'not listed', 'not specified', 'not found',
                                                  'deadline not listed', 'deadline not specified') THEN deadline_info
                                             ELSE COALESCE(?, deadline_info) END,
                        category = CASE WHEN ? != 'other' OR category IS NULL OR category = '' OR category = 'other'
                                        THEN ? ELSE category END
                        WHERE id = ?""",
                    (item.location, item.location, NO_LOCATION, item.location,
                     item.deadline_info, NO_DEADLINE, item.deadline_info,
                     role_category, role_category, existing_row["id"]),
                )
                continue
            existing = saved.get(key)
            role_id = str(uuid4())
            role_category = normalize_category(getattr(item, "category", ""), item.title)
            inserted = conn.execute(
                """
                INSERT INTO internships (
                    company_id, title, url, location, location_key, deadline_info,
                    found_at, is_new, application_status, status_updated_at, application_note, category, id
                )
                VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP), ?, ?, ?, ?, ?, ?)
                ON CONFLICT (company_id, title, url, location_key) DO NOTHING
                """,
                (company_id, item.title, item.url, item.location, item.location_key, item.deadline_info,
                 existing["found_at"] if existing else None, existing["is_new"] if existing else 1,
                 existing["application_status"] if existing else "none",
                 existing["status_updated_at"] if existing else None,
                 existing["application_note"] if existing else "",
                 role_category, role_id),
            )
            own_keys.add(key)
            if inserted.rowcount:
                own_rows[key] = {"id": role_id, "location": item.location}
                if item.location_key:
                    known_location_keys.setdefault(key[:-1], set()).add(key)
            if existing is None and inserted.rowcount:
                new_count += 1
                if inserted_roles is not None:
                    inserted_roles.append({
                        "id": role_id,
                        "title": item.title,
                        "url": item.url,
                        "location": item.location,
                        "deadline_info": item.deadline_info,
                    })
                if queue_alerts:
                    conn.execute(
                        "INSERT INTO alert_outbox (account_id, internship_id) VALUES (?, ?)",
                        (updated["account_id"], role_id),
                    )

        if summary is not None:
            summary["new_count"] = new_count
            store_scan_state(conn, company_id, summary, cache)
        return new_count


NUMERIC_APPLICATION_WINDOW = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s+(?:to|through)\s+(\d{1,2}/\d{1,2}/\d{4})",
    re.IGNORECASE,
)
ISO_APPLICATION_WINDOW = re.compile(
    r"(\d{4}-\d{2}-\d{2})\s+(?:to|through|[–—])\s+(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)


def application_deadline_date(value):
    """Return the closing day for a dated deadline or application window."""
    if not value:
        return None
    value = re.sub(r"^son tarix\s*[:–-]?\s*", "", value.strip(), flags=re.IGNORECASE)
    if label := DEADLINE_LABEL.match(value):
        value = value[label.end():]
    if window := NUMERIC_APPLICATION_WINDOW.fullmatch(value):
        formats = ("%m/%d/%Y", "%d/%m/%Y")
    elif window := ISO_APPLICATION_WINDOW.fullmatch(value):
        formats = ("%Y-%m-%d",)
    else:
        return explicit_date(value)

    # Existing slash-delimited windows use month/day/year. A day over 12 can
    # disambiguate day-first dates when both ends use that format.
    for date_format in formats:
        try:
            start, end = (datetime.strptime(bound, date_format).date() for bound in window.groups())
        except ValueError:
            continue
        return end.isoformat() if start <= end else None
    return None


def list_internships(new_only, account_id=None):
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT i.*, c.name AS company_name, c.url AS career_url, c.id AS company_public_id
            FROM internships AS i
            JOIN companies AS c ON c.id = i.company_id
            WHERE c.account_id IS ?
            ORDER BY i.found_at ASC, i.rowid ASC
            """, (account_id,)
        )
        unique_roles = {}
        for row in rows:
            key = role_key(row["company_id"], row["career_url"], row["title"], row["url"], row["location_key"])
            unique_roles.setdefault(key, dict(row))
        results = []
        for role in reversed(unique_roles.values()):
            role.pop("career_url")
            role["is_new"] = bool(role["is_new"])
            if not new_only or role["is_new"]:
                role["deadline_date"] = application_deadline_date(role["deadline_info"])
                results.append(role)
        return results


def mark_internship_read(internship_id, account_id=None):
    with connect() as conn:
        row = conn.execute("""
            UPDATE internships SET is_new = 0
            WHERE id = ?
              AND company_id IN (SELECT id FROM companies WHERE account_id IS ?)
            RETURNING id, is_new
        """, (str(internship_id), account_id)).fetchone()
        return dict(row) if row else None


def update_internship_status(internship_id, status, account_id=None, *, note=None):
    if status not in APPLICATION_STATUSES:
        raise ValueError(f"Unsupported application status: {status}")
    with connect() as conn:
        row = conn.execute("""
            UPDATE internships
            SET application_status = ?,
                status_updated_at = CASE WHEN ? = 'none' THEN NULL ELSE CURRENT_TIMESTAMP END,
                is_new = CASE WHEN ? = 'none' THEN is_new ELSE 0 END,
                application_note = CASE
                    WHEN ? IS NOT NULL THEN ?
                    WHEN ? = 'none' THEN ''
                    ELSE application_note
                END
            WHERE id = ?
              AND company_id IN (SELECT id FROM companies WHERE account_id IS ?)
            RETURNING id, application_status, status_updated_at, application_note, is_new
        """, (status, status, status, note, note, status, str(internship_id), account_id)).fetchone()
        return dict(row) if row else None


def mark_all_read(account_id=None):
    with connect() as conn:
        return conn.execute("""
            UPDATE internships SET is_new = 0 WHERE is_new = 1
            AND company_id IN (SELECT id FROM companies WHERE account_id IS ?)
        """, (account_id,)).rowcount


def clear_internships(account_id=None):
    with connect() as conn:
        deleted = conn.execute("""
            DELETE FROM internships WHERE company_id IN (SELECT id FROM companies WHERE account_id IS ?)
        """, (account_id,)).rowcount
        # Clear cached extractions so a later scan can repopulate deleted roles.
        conn.execute("""
            DELETE FROM scan_state WHERE company_id IN (SELECT id FROM companies WHERE account_id IS ?)
        """, (account_id,))
        return deleted
