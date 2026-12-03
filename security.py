"""Shared account validation, access checks and database-backed login limits."""
import hashlib
import hmac
import re
import secrets
from functools import wraps

from flask import abort, current_app, flash, g, redirect, request, url_for
from werkzeug.security import generate_password_hash

from database import get_connection

FEATURES = {
    "dashboard": "Dashboard",
    "expenses": "Expense tracker",
    "add": "Add expenses",
    "edit": "Edit expenses",
    "delete": "Delete expenses",
    "reports": "Expense reports",
    "budget": "Monthly budget",
    "diary": "Daily diary",
    "timetable": "Weekly timetable",
    "profile": "Profile management",
}
DEFAULT_PERMISSIONS = {key: key not in {"diary", "timetable"} for key in FEATURES}
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(32))


def get_db():
    if "db" not in g:
        g.db = get_connection()
    return g.db


def valid_email(email):
    return len(email) <= 254 and re.fullmatch(r"[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+\.[^@\s\x00-\x1f]+", email) is not None


def valid_name(name):
    return 2 <= len(name) <= 100 and all(character.isprintable() for character in name)


def reserved_email(email):
    return email == current_app.config["SUPER_ADMIN_EMAIL"]


def is_admin():
    return bool(g.user and g.user["role"] == "super_admin" and reserved_email(g.user["email"].strip().lower()))


def can(*features):
    if not g.user:
        return False
    return is_admin() or all(
        g.user["permissions"].get(feature, DEFAULT_PERMISSIONS[feature]) is True
        for feature in features
    )


def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if g.user is None:
            flash("Please log in first.", "error")
            return redirect(url_for("login"))
        return function(*args, **kwargs)
    return wrapper


def super_admin_required(function):
    @login_required
    @wraps(function)
    def wrapper(*args, **kwargs):
        if not is_admin():
            abort(403)
        return function(*args, **kwargs)
    return wrapper


def feature_required(*features):
    def decorate(function):
        @login_required
        @wraps(function)
        def wrapper(*args, **kwargs):
            if not can(*features):
                abort(403)
            return function(*args, **kwargs)
        return wrapper
    return decorate


def login_limited(email):
    db = get_db()
    key = current_app.secret_key.encode()
    source = request.remote_addr or "unknown"
    if current_app.config["ON_VERCEL"]:
        source = request.headers.get("X-Vercel-Forwarded-For") or source
    source_bucket = hmac.new(key, f"source:{source}".encode(), hashlib.sha256).hexdigest()
    account_bucket = hmac.new(key, f"account:{email[:254]}".encode(), hashlib.sha256).hexdigest()
    row = db.execute("""
        WITH source_limit AS (
            INSERT INTO login_limits (bucket, window_start, attempts)
            VALUES (%(source)s, now(), 1)
            ON CONFLICT (bucket) DO UPDATE SET
                attempts = CASE WHEN login_limits.window_start <= now() - interval '15 minutes'
                    THEN 1 ELSE LEAST(login_limits.attempts, 1000) + 1 END,
                window_start = CASE WHEN login_limits.window_start <= now() - interval '15 minutes'
                    THEN now() ELSE login_limits.window_start END
            RETURNING attempts
        ), account_limit AS (
            INSERT INTO login_limits (bucket, window_start, attempts)
            SELECT %(account)s, now(), 1 FROM source_limit WHERE attempts <= 80
            ON CONFLICT (bucket) DO UPDATE SET
                attempts = CASE WHEN login_limits.window_start <= now() - interval '15 minutes'
                    THEN 1 ELSE LEAST(login_limits.attempts, 1000) + 1 END,
                window_start = CASE WHEN login_limits.window_start <= now() - interval '15 minutes'
                    THEN now() ELSE login_limits.window_start END
            RETURNING attempts
        ), expired AS (
            SELECT bucket FROM login_limits
            WHERE window_start < now() - interval '1 day'
                AND bucket NOT IN (%(source)s, %(account)s)
            ORDER BY window_start
            LIMIT 100 FOR UPDATE SKIP LOCKED
        ), cleaned AS (
            DELETE FROM login_limits USING expired WHERE login_limits.bucket = expired.bucket
        )
        SELECT source_limit.attempts > 80 OR COALESCE(account_limit.attempts > 12, false) AS limited
        FROM source_limit LEFT JOIN account_limit ON true
    """, {"source": source_bucket, "account": account_bucket}).fetchone()
    db.commit()
    return row["limited"]
