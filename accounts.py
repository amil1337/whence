import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import time
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

import database
from role_categories import ROLE_CATEGORY_IDS, normalize_target_fields

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth")
COOKIE_NAME = "whence_session"
SESSION_LIFETIME = 14 * 24 * 60 * 60
SESSION_REFRESH_WINDOW = 7 * 24 * 60 * 60
RESET_TOKEN_LIFETIME = 30 * 60
SIGNUP_CODE_LIFETIME = 10 * 60
SIGNUP_CODE_COOLDOWN = 30
SIGNUP_CODE_MAX_ATTEMPTS = 5


class Credentials(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    email: str = Field(max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, value):
        if isinstance(value, str):
            value = value.strip().casefold()
        if not isinstance(value, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address.")
        return value


class ProfileNames(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    target_fields: list[str] | None = None

    @field_validator("first_name", "last_name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("target_fields")
    @classmethod
    def validate_target_fields(cls, value):
        if value is None:
            return None
        if len(value) > 15:
            raise ValueError("Choose up to 15 internship fields.")
        for item in value:
            if len(str(item or "").strip()) > 50:
                raise ValueError("Each custom field must be at most 50 characters.")
        return normalize_target_fields(value)


class SignupCodeRequest(BaseModel):
    email: str = Field(max_length=254)
    first_name: str = Field(default="", max_length=80)

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, value):
        return Credentials.validate_email(value)

    @field_validator("first_name", mode="before")
    @classmethod
    def trim_first_name(cls, value):
        return value.strip() if isinstance(value, str) else ""


class Registration(Credentials, ProfileNames):
    password: SecretStr = Field(min_length=8, max_length=128)
    verification_code: str = Field(min_length=6, max_length=12)

    @field_validator("verification_code", mode="before")
    @classmethod
    def validate_verification_code(cls, value):
        if isinstance(value, str):
            value = re.sub(r"[\s-]+", "", value)
        if not isinstance(value, str) or not re.fullmatch(r"\d{6}", value):
            raise ValueError("Enter the 6-digit verification code from your email.")
        return value


class AccountDeletion(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    password: SecretStr = Field(min_length=1, max_length=128)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(max_length=254)

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, value):
        return Credentials.validate_email(value)


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    token: SecretStr = Field(min_length=16, max_length=256)
    password: SecretStr = Field(min_length=8, max_length=128)


def derive_password(password, salt):
    return hashlib.scrypt(
        password.get_secret_value().encode("utf-8"),
        salt=salt,
        n=2**15,
        r=8,
        p=1,
        maxmem=64 * 1024 * 1024,
    )


def digest_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def digest_signup_code(email: str, code: str):
    return digest_token(f"signup:{email}:{code}")


def send_signup_verification_email(recipient: str, first_name: str, code: str):
    import notifications

    address = os.getenv("GMAIL_ADDRESS", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not address or not app_password:
        raise HTTPException(503, "Email verification is not configured on this server.")
    greeting = f"Hi {first_name}," if first_name else "Hi,"
    body = (
        f"{greeting}\n\n"
        "Your Whence verification code is:\n\n"
        f"{code}\n\n"
        "Enter this 6-digit code within 10 minutes to finish creating your account.\n\n"
        "If you did not request this code, you can safely ignore this email."
    )
    try:
        notifications.send_gmail((address, app_password, recipient), "Your Whence verification code", body)
    except (notifications.DeliveryError, smtplib.SMTPException, OSError) as exc:
        logger.warning("Signup verification email failed error=%r", exc)
        raise HTTPException(502, "Could not send the verification email right now. Please try again later.") from None


def password_matches(password, password_hash):
    salt, expected = password_hash.split(":")
    return hmac.compare_digest(derive_password(password, bytes.fromhex(salt)), bytes.fromhex(expected))


def public_account(account):
    keys = account.keys()
    data = {key: account[key] for key in ("id", "first_name", "last_name", "email")}
    data["is_admin"] = bool(account["is_admin"]) if "is_admin" in keys else False
    data["target_fields"] = database.parse_target_fields(account["target_fields"]) if "target_fields" in keys else []
    return data


def current_account(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    with database.connect() as conn:
        account = conn.execute("""
            SELECT a.id, a.first_name, a.last_name, a.email, a.is_admin, a.target_fields, s.expires_at
            FROM accounts AS a JOIN sessions AS s ON s.account_id = a.id
            WHERE s.token_hash = ? AND s.expires_at > ?
        """, (digest_token(token), int(time.time()))).fetchone()
    request.state.activity_account_id = account["id"] if account else None
    return account


def require_account(request: Request):
    account = current_account(request)
    if account is None:
        raise HTTPException(401, "Sign in to access your tracker.")
    return account


Account = Annotated[sqlite3.Row, Depends(require_account)]


def set_session(request, response, conn, account_id):
    now = int(time.time())
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    previous_token = request.cookies.get(COOKIE_NAME)
    if previous_token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest_token(previous_token),))
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token_hash, account_id, expires_at) VALUES (?, ?, ?)",
        (digest_token(token), account_id, now + SESSION_LIFETIME),
    )
    set_session_cookie(request, response, token)


def is_https_request(request: Request):
    if request.url.scheme == "https":
        return True
    forwarded = request.headers.get("x-forwarded-proto", "")
    return forwarded.split(",", 1)[0].strip().lower() == "https"


def set_session_cookie(request, response, token):
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_LIFETIME,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
    )


@router.post("/signup/request-code")
def request_signup_code(data: SignupCodeRequest):
    address = os.getenv("GMAIL_ADDRESS", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not address or not app_password:
        raise HTTPException(503, "Email verification is not configured on this server.")

    now = int(time.time())
    code = f"{secrets.randbelow(1_000_000):06d}"
    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM signup_verifications WHERE expires_at <= ?", (now,))
        if conn.execute("SELECT 1 FROM accounts WHERE email = ?", (data.email,)).fetchone() is not None:
            raise HTTPException(409, "An account with this email already exists.")
        existing = conn.execute(
            "SELECT sent_at FROM signup_verifications WHERE email = ?", (data.email,)
        ).fetchone()
        if existing is not None and now - existing["sent_at"] < SIGNUP_CODE_COOLDOWN:
            wait = SIGNUP_CODE_COOLDOWN - (now - existing["sent_at"])
            raise HTTPException(429, f"Please wait {wait} seconds before requesting a new code.")
        conn.execute("""
            INSERT OR REPLACE INTO signup_verifications (email, code_hash, expires_at, attempts, sent_at)
            VALUES (?, ?, ?, 0, ?)
        """, (data.email, digest_signup_code(data.email, code), now + SIGNUP_CODE_LIFETIME, now))

    try:
        send_signup_verification_email(data.email, data.first_name, code)
    except HTTPException:
        with database.connect() as conn:
            conn.execute("DELETE FROM signup_verifications WHERE email = ?", (data.email,))
        raise

    return {
        "message": "We sent a 6-digit verification code to your email.",
        "cooldown_seconds": SIGNUP_CODE_COOLDOWN,
    }


@router.post("/signup", status_code=201)
def signup(data: Registration, request: Request, response: Response):
    salt = secrets.token_bytes(16)
    password_hash = f"{salt.hex()}:{derive_password(data.password, salt).hex()}"
    now = int(time.time())
    expected_hash = digest_signup_code(data.email, data.verification_code)
    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM signup_verifications WHERE expires_at <= ?", (now,))
        verification = conn.execute(
            "SELECT code_hash, attempts FROM signup_verifications WHERE email = ?",
            (data.email,),
        ).fetchone()
        if verification is None:
            raise HTTPException(400, "Verification code expired or not requested. Request a new code.")
        if verification["attempts"] >= SIGNUP_CODE_MAX_ATTEMPTS:
            conn.execute("DELETE FROM signup_verifications WHERE email = ?", (data.email,))
            conn.commit()
            raise HTTPException(400, "Too many incorrect attempts. Request a new verification code.")
        if not hmac.compare_digest(verification["code_hash"], expected_hash):
            attempts = verification["attempts"] + 1
            if attempts >= SIGNUP_CODE_MAX_ATTEMPTS:
                conn.execute("DELETE FROM signup_verifications WHERE email = ?", (data.email,))
                conn.commit()
                raise HTTPException(400, "Too many incorrect attempts. Request a new verification code.")
            conn.execute(
                "UPDATE signup_verifications SET attempts = ? WHERE email = ?",
                (attempts, data.email),
            )
            conn.commit()
            raise HTTPException(400, "Invalid verification code. Please check your email and try again.")
        first_account = conn.execute("SELECT 1 FROM accounts LIMIT 1").fetchone() is None
        account = conn.execute("""
            INSERT INTO accounts (id, first_name, last_name, email, password_hash, target_fields)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (email) DO NOTHING
            RETURNING id, first_name, last_name, email, is_admin, target_fields
        """, (
            str(uuid4()), data.first_name, data.last_name, data.email, password_hash,
            json.dumps(data.target_fields or []),
        )).fetchone()
        if account is None:
            raise HTTPException(409, "An account with this email already exists.")
        conn.execute("DELETE FROM signup_verifications WHERE email = ?", (data.email,))
        if first_account:
            conn.execute("UPDATE companies SET account_id = ? WHERE account_id IS NULL", (account["id"],))
        set_session(request, response, conn, account["id"])
    request.state.activity_account_id = account["id"]
    return public_account(account)


@router.post("/login")
def login(data: Credentials, request: Request, response: Response):
    with database.connect() as conn:
        account = conn.execute("SELECT * FROM accounts WHERE email = ?", (data.email,)).fetchone()
        password_hash = account["password_hash"] if account else "00" * 16 + ":" + "00" * 32
        valid = password_matches(data.password, password_hash)
        if account is None or not valid:
            raise HTTPException(401, "Email or password is incorrect.")
        set_session(request, response, conn, account["id"])
    request.state.activity_account_id = account["id"]
    return public_account(account)


@router.get("/session")
def session(request: Request, response: Response, account: Account):
    now = int(time.time())
    if account["expires_at"] > now + SESSION_REFRESH_WINDOW:
        return public_account(account)
    token = request.cookies[COOKIE_NAME]
    with database.connect() as conn:
        renewed = conn.execute("""
            UPDATE sessions SET expires_at = ?
            WHERE token_hash = ? AND account_id = ? AND expires_at > ? AND expires_at <= ?
            RETURNING token_hash
        """, (now + SESSION_LIFETIME, digest_token(token), account["id"], now, now + SESSION_REFRESH_WINDOW)).fetchone()
    if renewed:
        set_session_cookie(request, response, token)
    return public_account(account)


@router.patch("/account")
def update_account(data: ProfileNames, account: Account):
    with database.connect() as conn:
        if data.target_fields is None:
            updated = conn.execute("""
                UPDATE accounts SET first_name = ?, last_name = ? WHERE id = ?
                RETURNING id, first_name, last_name, email, is_admin, target_fields
            """, (data.first_name, data.last_name, account["id"])).fetchone()
        else:
            updated = conn.execute("""
                UPDATE accounts SET first_name = ?, last_name = ?, target_fields = ? WHERE id = ?
                RETURNING id, first_name, last_name, email, is_admin, target_fields
            """, (data.first_name, data.last_name, json.dumps(data.target_fields), account["id"])).fetchone()
    if updated is None:
        raise HTTPException(401, "Sign in to access your tracker.")
    return public_account(updated)


@router.delete("/account", status_code=204)
def delete_account(data: AccountDeletion, request: Request, response: Response, account: Account):
    account_id = account["id"]
    with database.connect() as conn:
        row = conn.execute("SELECT password_hash FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            raise HTTPException(401, "Sign in to access your tracker.")
        if not password_matches(data.password, row["password_hash"]):
            raise HTTPException(403, "Current password is incorrect.")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM companies WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    clear_session_cookie(request, response)


def clear_session_cookie(request: Request, response: Response):
    response.delete_cookie(COOKIE_NAME, httponly=True, samesite="lax", secure=is_https_request(request))


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    current_account(request)
    token = request.cookies.get(COOKIE_NAME)
    if token:
        with database.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest_token(token),))
    clear_session_cookie(request, response)


def send_password_reset_email(recipient: str, first_name: str, reset_url: str):
    import notifications

    address = os.getenv("GMAIL_ADDRESS", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not address or not app_password:
        raise HTTPException(503, "Password reset email is not configured on this server.")
    greeting = f"Hi {first_name}," if first_name else "Hi,"
    body = (
        f"{greeting}\n\n"
        "We received a request to reset your Whence password.\n\n"
        f"Open this link within 30 minutes to choose a new password:\n{reset_url}\n\n"
        "If you did not request this, you can safely ignore this email."
    )
    try:
        notifications.send_gmail((address, app_password, recipient), "Reset your Whence password", body)
    except (notifications.DeliveryError, smtplib.SMTPException, OSError) as exc:
        logger.warning("Password reset email failed error=%r", exc)
        raise HTTPException(502, "Could not send the reset email right now. Please try again later.") from None


@router.post("/forgot-password")
def forgot_password(data: ForgotPasswordRequest, request: Request):
    address = os.getenv("GMAIL_ADDRESS", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not address or not app_password:
        raise HTTPException(503, "Password reset email is not configured on this server.")

    now = int(time.time())
    token = None
    first_name = ""
    recipient = None
    with database.connect() as conn:
        conn.execute("DELETE FROM password_resets WHERE expires_at <= ?", (now,))
        account = conn.execute(
            "SELECT id, first_name, email FROM accounts WHERE email = ?", (data.email,)
        ).fetchone()
        if account is not None:
            request.state.activity_account_id = account["id"]
            token = secrets.token_urlsafe(32)
            first_name = account["first_name"]
            recipient = account["email"]
            conn.execute("DELETE FROM password_resets WHERE account_id = ?", (account["id"],))
            conn.execute(
                "INSERT INTO password_resets (token_hash, account_id, expires_at) VALUES (?, ?, ?)",
                (digest_token(token), account["id"], now + RESET_TOKEN_LIFETIME),
            )

    if token and recipient:
        public_base = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
        if not public_base:
            origin = request.headers.get("origin", "").strip().rstrip("/")
            if origin.startswith(("https://", "http://")):
                public_base = origin
            else:
                scheme = "https" if is_https_request(request) else request.url.scheme
                public_base = f"{scheme}://{request.url.netloc}"
        reset_url = f"{public_base}/auth.html?reset={token}#reset-password"
        send_password_reset_email(recipient, first_name, reset_url)

    return {"message": "If an account exists for that email, we sent a password reset link."}


@router.post("/reset-password")
def reset_password(data: ResetPasswordRequest, request: Request):
    now = int(time.time())
    token_hash = digest_token(data.token.get_secret_value())
    salt = secrets.token_bytes(16)
    password_hash = f"{salt.hex()}:{derive_password(data.password, salt).hex()}"

    with database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM password_resets WHERE expires_at <= ?", (now,))
        row = conn.execute(
            "SELECT account_id FROM password_resets WHERE token_hash = ? AND expires_at > ?",
            (token_hash, now),
        ).fetchone()
        if row is None:
            raise HTTPException(400, "This password reset link is invalid or has expired.")
        account_id = row["account_id"]
        conn.execute("UPDATE accounts SET password_hash = ? WHERE id = ?", (password_hash, account_id))
        conn.execute("DELETE FROM password_resets WHERE account_id = ?", (account_id,))
        conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))

    request.state.activity_account_id = account_id
    return {"message": "Your password has been updated. Sign in with your new password."}

