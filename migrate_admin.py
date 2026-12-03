"""Apply the additive upgrade and promote a verified existing account."""
import argparse
from getpass import getpass
from pathlib import Path

from werkzeug.security import generate_password_hash

from database import get_connection
from security import valid_email, valid_name

SCHEMA = Path(__file__).with_name("schema.sql")


def migrate(conn, owner_id, email):
    conn.execute("LOCK TABLE users IN ACCESS EXCLUSIVE MODE")
    owner = conn.execute(
        "SELECT id FROM users WHERE id = %s AND lower(btrim(email)) = %s",
        (owner_id, email),
    ).fetchone()
    if not owner:
        raise ValueError("The supplied owner ID and configured email do not match.")
    if conn.execute("SELECT 1 FROM users GROUP BY lower(btrim(email)) HAVING count(*) > 1 LIMIT 1").fetchone():
        raise ValueError("Resolve duplicate normalized addresses before applying the upgrade.")
    conn.execute(SCHEMA.read_text(encoding="utf-8-sig"))
    existing = conn.execute("SELECT id FROM users WHERE role = 'super_admin'").fetchone()
    if existing and existing["id"] != owner_id:
        raise ValueError("A different Super Admin already exists.")
    conn.execute("""
        UPDATE users SET role = 'super_admin', status = 'active', deleted_at = NULL,
            status_before_delete = NULL, approved_at = COALESCE(approved_at, now()),
            session_version = session_version + 1, updated_at = now()
        WHERE id = %s AND role = 'user'
    """, (owner_id,))


def bootstrap(conn, email, name, password_hash):
    conn.execute(SCHEMA.read_text(encoding="utf-8-sig"))
    conn.execute("LOCK TABLE users IN ACCESS EXCLUSIVE MODE")
    if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        raise ValueError("Bootstrapping requires an empty database. Use --owner-id for an existing account.")
    conn.execute("""
        INSERT INTO users (name, email, password_hash, role, status, approved_at)
        VALUES (%s, %s, %s, 'super_admin', 'active', now())
    """, (name, email, password_hash))


def main():
    import os

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--owner-id", type=int)
    mode.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--apply", required=True, action="store_true")
    args = parser.parse_args()
    email = os.getenv("SUPER_ADMIN_EMAIL", "").strip().lower()
    if not valid_email(email):
        parser.error("Set a valid SUPER_ADMIN_EMAIL before applying the migration.")
    try:
        if args.bootstrap:
            name = input("Super Admin name: ").strip()
            password = getpass("Super Admin password: ")
            if not valid_name(name) or not 12 <= len(password) <= 128 or password != getpass("Confirm password: "):
                raise ValueError("Supply a valid name and matching passwords of 12–128 characters.")
        with get_connection() as conn:
            if args.bootstrap:
                bootstrap(conn, email, name, generate_password_hash(password))
            else:
                migrate(conn, args.owner_id, email)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print("Upgrade complete.")


if __name__ == "__main__":
    main()
