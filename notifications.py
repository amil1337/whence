import asyncio
import html
import json
import logging
import os
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import Literal
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

try:
    import certifi
except ImportError:
    certifi = None

from fastapi import APIRouter, HTTPException, Request as APIRequest
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

import database
from accounts import Account

router = APIRouter(prefix="/api/alerts")
logger = logging.getLogger(__name__)
POLL_SECONDS = 5
CHANNEL_FLAGS = {"telegram": 1, "gmail": 2}
CHANNEL_NAMES = {"telegram": "Telegram", "gmail": "Gmail"}
Channel = Literal["telegram", "gmail"]
_BOT_USERNAME_CACHE: dict[str, str] = {}
_PENDING_TELEGRAM_VERIFICATIONS: dict[str, dict] = {}
VERIFICATION_TTL_SECONDS = 900


class TelegramVerifyRequest(BaseModel):
    telegram_username: str | None = Field(default=None, max_length=33)

    @field_validator("telegram_username")
    @classmethod
    def normalize_username(cls, value):
        if value is None:
            return None
        value = value.strip().lstrip("@")
        if not value:
            return ""
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", value):
            raise ValueError("Enter a valid Telegram username (5–32 letters, numbers, or underscores).")
        return "@" + value.lower()


class DeliverySettings(BaseModel):
    channel: Channel | None = None
    channels: list[Channel] | None = Field(default=None, max_length=2)
    telegram_username: str | None = Field(default=None, max_length=33)
    email_recipient: str | None = Field(default=None, max_length=254)

    @field_validator("telegram_username")
    @classmethod
    def normalize_telegram_username(cls, value):
        if value is None:
            return None
        value = value.strip().lstrip("@")
        if not value:
            return ""
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", value):
            raise ValueError("Enter a valid Telegram username (5–32 letters, numbers, or underscores).")
        return "@" + value.lower()

    @field_validator("email_recipient")
    @classmethod
    def validate_recipient(cls, value):
        if value is None:
            return None
        value = value.strip()
        if value and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", value):
            raise ValueError("Enter one valid recipient email address.")
        return value

    @model_validator(mode="after")
    def validate_channels(self):
        if self.channels is None and self.channel is None:
            raise ValueError("Choose a delivery channel.")
        return self


class AlertSettings(DeliverySettings):
    enabled: bool
    interval_hours: Literal[24, 48, 72]


def setting(name):
    return os.getenv(name, "").strip()


def delivery_config():
    return {
        "telegram": (setting("TELEGRAM_BOT_TOKEN"), setting("TELEGRAM_CHAT_ID")),
        "gmail": (
            setting("GMAIL_ADDRESS"),
            "".join(setting("GMAIL_APP_PASSWORD").split()),
            setting("GMAIL_TO") or setting("GMAIL_ADDRESS"),
        ),
    }


def selected_channels(schedule):
    if not schedule:
        return []
    if schedule["channels"] is None:
        return [schedule["channel"]] if schedule["enabled"] else []
    return json.loads(schedule["channels"])


def account_delivery_config(account_id):
    config = delivery_config()
    with database.connect() as conn:
        first = conn.execute("SELECT id FROM accounts ORDER BY rowid LIMIT 1").fetchone()
    if not first or first["id"] != account_id:
        config["telegram"] = (config["telegram"][0], "")
        config["gmail"] = (*config["gmail"][:2], "")
    return config


def recipient_config(schedule, account_id):
    config = account_delivery_config(account_id)
    if schedule and schedule["telegram_username"]:
        config["telegram"] = (config["telegram"][0], schedule["telegram_target"])
    if schedule and schedule["email_recipient"]:
        config["gmail"] = (*config["gmail"][:2], schedule["email_recipient"])
    return config


def telegram_lookup(token, method, data):
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(data).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            payload = json.load(response)
            return payload.get("result") if payload.get("ok") else None
    except HTTPError as exc:
        if exc.code in (400, 403, 409):
            return None
        raise DeliveryError("Couldn’t verify the Telegram recipient. Check the bot token.") from None
    except (OSError, ValueError):
        raise DeliveryError("Couldn’t reach Telegram to verify the recipient.") from None


def telegram_bot_username(token):
    if not token:
        return ""
    if token in _BOT_USERNAME_CACHE:
        return _BOT_USERNAME_CACHE[token]
    try:
        me = telegram_lookup(token, "getMe", {})
    except DeliveryError:
        return ""
    username = (me or {}).get("username") or ""
    if username:
        _BOT_USERNAME_CACHE[token] = username
    return username


def resolve_telegram_target(token, recipient):
    if not recipient.startswith("@"):
        return recipient
    chat = telegram_lookup(token, "getChat", {"chat_id": recipient})
    if chat and chat.get("id") is not None:
        return str(chat["id"])

    updates = telegram_lookup(token, "getUpdates", {"limit": 100, "timeout": 0})
    for update in reversed(updates or []):
        chat = update.get("message", {}).get("chat", {})
        if chat.get("type") == "private" and chat.get("username", "").lower() == recipient[1:]:
            return str(chat["id"])
    raise DeliveryError("Open the Telegram bot, send /start, then try again.")


def get_schedule(account_id, conn):
    return conn.execute("SELECT * FROM alert_schedule WHERE account_id = ?", (account_id,)).fetchone()


def prepared_delivery(channel, data, previous, account_id):
    config = account_delivery_config(account_id)[channel]
    if channel == "gmail":
        recipient = data.email_recipient
        if recipient is None and previous:
            recipient = previous["email_recipient"]
        if not (recipient or config[2]):
            raise DeliveryError("Enter the email address for your alerts.")
        if not all(config[:2]):
            raise DeliveryError("Gmail delivery is unavailable.")
        return (*config[:2], recipient or config[2])

    username = data.telegram_username
    if username is None and previous:
        username = previous["telegram_username"]
    token, default_target = config
    if not (username or default_target):
        raise DeliveryError("Enter your Telegram username.")
    if not token:
        raise DeliveryError("Telegram delivery is unavailable.")
    if not username:
        return (token, default_target)
    if previous and previous["telegram_username"] == username and previous["telegram_target"]:
        return (token, previous["telegram_target"])
    return (token, resolve_telegram_target(token, username))


def schedule_response(account_id):
    with database.connect() as conn:
        row = get_schedule(account_id, conn)
    return {
        "enabled": bool(row["enabled"]) if row else False,
        "channel": row["channel"] if row else None,
        "channels": selected_channels(row),
        "telegram_username": (row["telegram_username"] or "") if row else "",
        "telegram_connected": bool(row and row["telegram_username"] and row["telegram_target"]),
        "telegram_bot_username": telegram_bot_username(setting("TELEGRAM_BOT_TOKEN")),
        "email_recipient": (row["email_recipient"] or "") if row else "",
        "interval_hours": row["interval_hours"] if row and row["interval_hours"] in (24, 48, 72) else 24,
        "next_run_at": row["next_run_at"] if row else None,
        "last_run_at": row["last_run_at"] if row else None,
        "last_status": row["last_status"] if row else None,
        "configured": {channel: all(values) for channel, values in recipient_config(row, account_id).items()},
        "transport_configured": {
            "telegram": bool(setting("TELEGRAM_BOT_TOKEN")),
            "gmail": all(delivery_config()["gmail"][:2]),
        },
    }


@router.get("")
def alerts(account: Account):
    return schedule_response(account["id"])


@router.post("/telegram/start")
def start_telegram_verification(data: TelegramVerifyRequest, account: Account):
    token = setting("TELEGRAM_BOT_TOKEN")
    bot_username = telegram_bot_username(token)
    if not token or not bot_username:
        raise HTTPException(409, "Telegram bot is not configured.")
    code = f"verify_{secrets.token_hex(6)}"
    _PENDING_TELEGRAM_VERIFICATIONS[account["id"]] = {
        "code": code,
        "username": data.telegram_username or "",
        "created_at": int(time.time()),
    }
    return {
        "code": code,
        "bot_username": bot_username,
        "url": f"https://t.me/{bot_username}?start={code}",
    }


@router.post("/telegram/verify")
def verify_telegram_start(data: TelegramVerifyRequest, account: Account):
    account_id = account["id"]
    token = setting("TELEGRAM_BOT_TOKEN")
    if not token:
        raise HTTPException(409, "Telegram delivery is unavailable.")
    pending = _PENDING_TELEGRAM_VERIFICATIONS.get(account_id)
    if not pending or int(time.time()) - pending["created_at"] > VERIFICATION_TTL_SECONDS:
        _PENDING_TELEGRAM_VERIFICATIONS.pop(account_id, None)
        return {"verified": False, "expired": True}

    expected = (data.telegram_username or pending["username"] or "").lower()
    code = pending["code"]
    try:
        updates = telegram_lookup(token, "getUpdates", {"limit": 100, "timeout": 0})
    except DeliveryError as exc:
        raise HTTPException(502, str(exc)) from None

    for update in reversed(updates or []):
        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        chat = message.get("chat") or {}
        if chat.get("type") != "private" or chat.get("id") is None:
            continue
        if text != f"/start {code}":
            continue
        sender_handle = (chat.get("username") or "").strip().lower()
        sender_username = f"@{sender_handle}" if sender_handle else ""
        if expected and sender_username and sender_username != expected:
            return {
                "verified": False,
                "mismatch": True,
                "message": f"Received /start from {sender_username}, not {expected}.",
            }
        verified_username = expected or sender_username
        if not verified_username:
            return {
                "verified": False,
                "message": "Your Telegram account needs a public @username.",
            }
        target_id = str(chat["id"])
        with database.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = get_schedule(account_id, conn)
            if old:
                conn.execute(
                    "UPDATE alert_schedule SET telegram_username = ?, telegram_target = ? WHERE account_id = ?",
                    (verified_username, target_id, account_id),
                )
            else:
                conn.execute("""
                    INSERT INTO alert_schedule (
                        account_id, enabled, channel, interval_hours, next_run_at,
                        channels, telegram_username, telegram_target, email_recipient
                    )
                    VALUES (?, 0, 'telegram', 24, NULL, '[]', ?, ?, '')
                """, (account_id, verified_username, target_id))
        _PENDING_TELEGRAM_VERIFICATIONS.pop(account_id, None)
        return {
            "verified": True,
            "telegram_username": verified_username,
            "telegram_connected": True,
        }

    return {"verified": False}


@router.put("")
def save_alerts(data: AlertSettings, account: Account):
    account_id = account["id"]
    with database.connect() as conn:
        previous = get_schedule(account_id, conn)
    channels = list(dict.fromkeys(data.channels if data.channels is not None else [data.channel]))
    telegram_username = data.telegram_username if data.telegram_username is not None else (
        previous["telegram_username"] if previous else ""
    )
    email_recipient = data.email_recipient if data.email_recipient is not None else (
        previous["email_recipient"] if previous else ""
    )
    telegram_target = previous["telegram_target"] if previous and previous["telegram_username"] == telegram_username else None

    if data.enabled:
        if not channels:
            raise HTTPException(409, "Select Telegram, Gmail, or both to enable automatic alerts.")
        for channel in channels:
            try:
                config = prepared_delivery(channel, data, previous, account_id)
                if channel == "telegram" and telegram_username:
                    telegram_target = config[1]
            except DeliveryError as exc:
                raise HTTPException(409, str(exc)) from None

    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = get_schedule(account_id, conn)
        same_schedule = (
            old and old["enabled"] and set(selected_channels(old)) == set(channels)
            and old["interval_hours"] == data.interval_hours
            and (old["telegram_username"] or "") == (telegram_username or "")
            and (old["email_recipient"] or "") == (email_recipient or "")
        )
        next_run = None
        if data.enabled:
            next_run = old["next_run_at"] if same_schedule else int(time.time()) + data.interval_hours * 3600
        conn.execute("""
            INSERT INTO alert_schedule (
                account_id, enabled, channel, interval_hours, next_run_at, channels,
                telegram_username, telegram_target, email_recipient
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (account_id) DO UPDATE SET enabled = excluded.enabled, channel = excluded.channel,
                interval_hours = excluded.interval_hours, next_run_at = excluded.next_run_at,
                channels = excluded.channels, telegram_username = excluded.telegram_username,
                telegram_target = excluded.telegram_target, email_recipient = excluded.email_recipient
        """, (
            account_id, data.enabled, next(iter(channels), "telegram"), data.interval_hours,
            next_run, json.dumps(channels), telegram_username, telegram_target, email_recipient,
        ))
    return schedule_response(account_id)


def claim_due_run():
    now = int(time.time())
    with database.connect() as conn:
        due = conn.execute("""
            SELECT account_id FROM alert_schedule
            WHERE enabled = 1 AND next_run_at <= ?
            ORDER BY next_run_at LIMIT 1
        """, (now,)).fetchone()
        if due is None:
            return None
        return conn.execute("""
            UPDATE alert_schedule
            SET next_run_at = ? + interval_hours * 3600, last_run_at = ?, last_status = 'Scanning career pages…'
            WHERE account_id = ? AND enabled = 1 AND next_run_at <= ?
            RETURNING account_id
        """, (now, now, due["account_id"], now)).fetchone()


def set_run_status(account_id, message):
    with database.connect() as conn:
        conn.execute("UPDATE alert_schedule SET last_status = ? WHERE account_id = ?", (message, account_id))


def pending_roles(account_id):
    with database.connect() as conn:
        schedule = conn.execute(
            "SELECT * FROM alert_schedule WHERE account_id = ? AND enabled = 1", (account_id,)
        ).fetchone()
        roles = conn.execute("""
            SELECT i.id, i.title, i.url, i.location, i.deadline_info, c.name AS company_name, o.delivered
            FROM alert_outbox AS o JOIN internships AS i ON i.id = o.internship_id
            JOIN companies AS c ON c.id = i.company_id
            WHERE o.account_id = ? AND c.account_id = o.account_id
            ORDER BY i.found_at DESC, i.rowid DESC
        """, (account_id,)).fetchall()
        return schedule, roles


def acknowledge_delivery(account_id, roles, channel):
    with database.connect() as conn:
        conn.executemany(
            "UPDATE alert_outbox SET delivered = delivered | ? WHERE account_id = ? AND internship_id = ?",
            [(CHANNEL_FLAGS[channel], account_id, role["id"]) for role in roles],
        )


def clear_delivered_roles(account_id):
    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        schedule = get_schedule(account_id, conn)
        if not schedule or not schedule["enabled"]:
            return
        mask = sum(CHANNEL_FLAGS[channel] for channel in selected_channels(schedule))
        if mask:
            conn.execute(
                "DELETE FROM alert_outbox WHERE account_id = ? AND (delivered & ?) = ?",
                (account_id, mask, mask),
            )


def report_text(roles):
    noun = "role" if len(roles) == 1 else "roles"
    subject = f"Whence · {len(roles)} new {noun}"
    entries = [subject]
    for role in roles:
        heading = f"{role['title']} · {role['company_name']}"
        if role["location"] and role["location"] != "Not specified":
            heading += f" · {role['location']}"
        if role["deadline_info"]:
            heading += f"\nDeadline: {role['deadline_info']}"
        entries.append(f"{heading}\n{role['url']}")
    return subject, "\n\n".join(entries)


def _utf16_len(text):
    return len(text.encode("utf-16-le")) // 2


def _split_telegram_chunks(body, limit=4096):
    if _utf16_len(body) <= limit:
        return [body]

    chunks = []
    current = ""

    def flush():
        nonlocal current
        if current:
            chunks.append(current)
            current = ""

    def append_piece(piece, separator):
        nonlocal current
        if not current:
            current = piece
            return
        candidate = current + separator + piece
        if _utf16_len(candidate) <= limit:
            current = candidate
        else:
            flush()
            current = piece

    for block in body.split("\n\n"):
        if _utf16_len(block) <= limit:
            append_piece(block, "\n\n")
            continue
        flush()
        for line in block.split("\n"):
            if _utf16_len(line) <= limit:
                append_piece(line, "\n")
                continue
            flush()
            part = ""
            for ch in line:
                if _utf16_len(part + ch) > limit:
                    chunks.append(part)
                    part = ch
                else:
                    part += ch
            if part:
                current = part
        flush()
    flush()
    return chunks or [body]


def send_telegram(config, subject, body):
    token, chat_id = config
    chunks = _split_telegram_chunks(body, limit=4096)
    for index, chunk in enumerate(chunks):
        payload = json.dumps({
            "chat_id": chat_id,
            "text": chunk,
            "link_preview_options": {"is_disabled": True},
        }).encode("utf-8")
        request = Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=20) as response:
                accepted = json.load(response).get("ok") is True
        except HTTPError as exc:
            if exc.code == 429:
                raise DeliveryError("Telegram rate limited the report.") from None
            raise DeliveryError("Telegram rejected the report. Check the bot token and chat ID.") from None
        if not accepted:
            raise DeliveryError("Telegram rejected the report. Check the bot token and chat ID.")
        if index + 1 < len(chunks):
            time.sleep(0.05)


def _ssl_context():
    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


_URL_RE = re.compile(r"https?://[^\s<>]+")


def _linkify_html(line):
    parts = []
    pos = 0
    for match in _URL_RE.finditer(line):
        if match.start() > pos:
            parts.append(html.escape(line[pos:match.start()]))
        url = match.group(0)
        safe_url = html.escape(url, quote=True)
        parts.append(f'<a href="{safe_url}" style="color:#0a0a0a;text-decoration:underline;">{html.escape(url)}</a>')
        pos = match.end()
    if pos < len(line):
        parts.append(html.escape(line[pos:]))
    return "".join(parts)


def _render_email_html(subject, body):
    paragraphs = []
    for block in body.strip().split("\n\n"):
        lines = [_linkify_html(line) for line in block.splitlines() if line.strip()]
        if lines:
            paragraphs.append(
                f'<p style="margin:0 0 14px;color:#1f2328;font-size:15px;line-height:1.55;">{"<br>".join(lines)}</p>'
            )
    content = "".join(paragraphs)
    safe_subject = html.escape(subject)
    return (
        "<!doctype html><html><body style=\"margin:0;padding:24px;background:#f7f7f8;"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;\">"
        "<div style=\"max-width:560px;margin:0 auto;padding:24px 28px;background:#ffffff;"
        "border:1px solid #e4e4e8;border-radius:14px;\">"
        f"<p style=\"margin:0 0 16px;font-size:13px;font-weight:700;letter-spacing:-0.02em;color:#575757;\">Whence</p>"
        f"<h1 style=\"margin:0 0 16px;font-size:18px;line-height:1.3;color:#0a0a0a;\">{safe_subject}</h1>"
        f"{content}"
        "</div></body></html>"
    )


def send_gmail(config, subject, body):
    address, password, recipient = config
    domain = address.split("@", 1)[1] if "@" in address else None
    message = EmailMessage()
    message["From"] = formataddr(("Whence", address))
    message["To"] = recipient
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(body)
    message.add_alternative(_render_email_html(subject, body), subtype="html")
    context = _ssl_context()
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(address, password)
            refused = smtp.send_message(message)
    except (OSError, smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected) as exc:
        logger.warning("Gmail port 587 failed error=%r; retrying port 465", exc)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20, context=context) as smtp:
            smtp.login(address, password)
            refused = smtp.send_message(message)
    if refused:
        raise DeliveryError("Gmail rejected the recipient address.")


class DeliveryError(Exception):
    pass


def send_channel_message(channel, config, subject, body):
    if not all(config):
        raise DeliveryError("Delivery is unavailable for this channel.")
    try:
        send = send_telegram if channel == "telegram" else send_gmail
        send(config, subject, body)
    except smtplib.SMTPAuthenticationError as exc:
        logger.warning("Gmail authentication failed code=%s error=%r", exc.smtp_code, exc.smtp_error)
        raise DeliveryError("Gmail sign-in failed. Check the address and app password.") from None
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        logger.warning("Delivery error channel=%s error=%r", channel, exc)
        raise DeliveryError("Delivery failed. Check the channel configuration and connection.") from None


def deliver_to_channel(channel, config, roles):
    send_channel_message(channel, config, *report_text(roles))


def manual_scan_report_text(results, new_roles):
    if new_roles:
        return report_text(new_roles)
    if len(results) == 1:
        subject = f"Whence · {results[0]['company_name']} scan complete (0 new roles)"
    else:
        subject = f"Whence · Scan complete ({len(results)} companies · 0 new roles)"
    lines = [subject]
    for item in results:
        if "error" in item:
            lines.append(f"{item['company_name']} · Failed: {item['error']}")
        else:
            found = item.get("found_count", 0)
            lines.append(f"{item['company_name']} · 0 new roles ({found} found)")
    return subject, "\n".join(lines)


def notify_manual_scan(account_id, results, new_roles):
    with database.connect() as conn:
        schedule = get_schedule(account_id, conn)
    if schedule is None or not schedule["enabled"]:
        return
    channels = selected_channels(schedule)
    if not channels:
        return
    subject, body = manual_scan_report_text(results, new_roles)
    configs = recipient_config(schedule, account_id)
    for channel in channels:
        try:
            send_channel_message(channel, configs[channel], subject, body)
        except DeliveryError as exc:
            logger.warning("Manual scan alert failed account_id=%s channel=%s message=%s", account_id, channel, exc)
        else:
            logger.info("Manual scan alert sent account_id=%s channel=%s", account_id, channel)


@router.post("/test")
def test_alert_delivery(data: DeliverySettings, request: APIRequest, account: Account):
    account_id = account["id"]
    with database.connect() as conn:
        previous = get_schedule(account_id, conn)
    channels = list(dict.fromkeys(data.channels if data.channels is not None else [data.channel]))
    if not channels:
        raise HTTPException(409, "Select Telegram, Gmail, or both to send a test notification.")

    results = []
    for channel in channels:
        try:
            config = prepared_delivery(channel, data, previous, account_id)
            send_channel_message(channel, config, "Whence test notification",
                                 "This is a test notification from Whence. Your delivery channel is working.")
        except DeliveryError as exc:
            logger.warning("Test notification failed account_id=%s channel=%s message=%s", account_id, channel, exc)
            results.append({"channel": channel, "sent": False, "message": str(exc)})
        else:
            logger.info("Test notification sent account_id=%s channel=%s", account_id, channel)
            results.append({"channel": channel, "sent": True, "message": "Test notification sent."})
    sent = sum(result["sent"] for result in results)
    request.state.activity_outcome = "success" if sent == len(results) else "partial" if sent else "failure"
    request.state.activity_details = {"channels": channels, "sent": sent, "failed": len(results) - sent}
    return {"results": results}


def recover_interrupted_runs():
    with database.connect() as conn:
        conn.execute(
            """
            UPDATE alert_schedule
            SET last_status = 'Previous scan was interrupted by a server restart.'
            WHERE last_status = 'Scanning career pages…'
            """
        )


def deliver_pending(account_id, results=None):
    messages = []
    failed = False
    enabled = False
    had_pending = False
    for channel, flag in CHANNEL_FLAGS.items():
        schedule, roles = pending_roles(account_id)
        if schedule is None:
            break
        enabled = True
        if roles:
            had_pending = True
        if channel not in selected_channels(schedule):
            continue
        undelivered = [role for role in roles if not (role["delivered"] & flag)]
        if not undelivered:
            continue
        name = CHANNEL_NAMES[channel]
        try:
            deliver_to_channel(channel, recipient_config(schedule, account_id)[channel], undelivered)
        except DeliveryError as exc:
            failed = True
            messages.append(f"{name}: {exc}")
            continue
        acknowledge_delivery(account_id, undelivered, channel)
        count = len(undelivered)
        messages.append(f"Sent {count} new {'role' if count == 1 else 'roles'} via {name}.")

    clear_delivered_roles(account_id)
    if not had_pending and enabled and results:
        with database.connect() as conn:
            schedule = get_schedule(account_id, conn)
        if schedule and schedule["enabled"]:
            channels = selected_channels(schedule)
            if channels:
                subject, body = manual_scan_report_text(results, [])
                configs = recipient_config(schedule, account_id)
                for channel in channels:
                    name = CHANNEL_NAMES[channel]
                    try:
                        send_channel_message(channel, configs[channel], subject, body)
                    except DeliveryError as exc:
                        failed = True
                        messages.append(f"{name}: {exc}")
                    else:
                        messages.append(f"No new roles found. Summary sent via {name}.")

    if failed:
        messages.append("Delivery will be retried after the next scheduled scan.")
        logger.warning("Automatic alert delivery failed for local account %s", account_id)
    if messages:
        return " ".join(messages), failed
    return ("No new roles found." if enabled else "Automatic alerts paused."), False


async def run_due_alert(app, scan):
    if app.state.global_scan_slots.locked():
        return
    schedule = await run_in_threadpool(claim_due_run)
    if schedule is None:
        return
    account_id = schedule["account_id"]
    try:
        result = await scan(app, account_id, queue_alerts=True)
    except HTTPException as exc:
        await run_in_threadpool(set_run_status, account_id, str(exc.detail))
        await run_in_threadpool(
            database.record_activity, account_id, "Planlı skan və bildiriş", "failure",
            details={"nəticə": str(exc.detail)},
        )
        return
    except Exception as exc:
        logger.exception("Automatic alert scan crashed account_id=%s", account_id)
        detail = f"Scheduled scan failed unexpectedly: {exc}"
        await run_in_threadpool(set_run_status, account_id, detail)
        await run_in_threadpool(
            database.record_activity, account_id, "Planlı skan və bildiriş", "failure",
            details={"nəticə": detail},
        )
        return

    try:
        message, delivery_failed = await run_in_threadpool(
            deliver_pending, account_id, result.get("results"),
        )
        if any("error" in company for company in result["results"]):
            message += " Some career pages failed to scan."
        if result.get("cancelled"):
            message += " Scan stopped."
    except DeliveryError as exc:
        delivery_failed = True
        message = f"{exc} Delivery will be retried after the next scheduled scan."
        logger.warning("Automatic alert delivery failed for local account %s", account_id)
    await run_in_threadpool(set_run_status, account_id, message)
    outcome = "success"
    if result.get("cancelled"):
        outcome = "cancelled"
    elif delivery_failed or any(company.get("coverage_status") in {"error", "partial"}
                                or "error" in company for company in result["results"]):
        outcome = "partial"
    await run_in_threadpool(
        database.record_activity, account_id, "Planlı skan və bildiriş", outcome,
        details={"nəticə": message},
    )


async def alert_scheduler(app, scan, stop):
    try:
        await run_in_threadpool(recover_interrupted_runs)
    except Exception:
        logger.exception("Failed to recover interrupted automatic alert runs")
    while not stop.is_set():
        try:
            await run_due_alert(app, scan)
        except Exception:
            logger.exception("Automatic alert cycle failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
        except TimeoutError:
            continue

