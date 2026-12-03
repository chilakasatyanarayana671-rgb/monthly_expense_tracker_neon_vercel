"""Run the full account and planner flows on a disposable PostgreSQL schema."""
import os
import re
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from PIL import Image
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash

os.environ.setdefault("SECRET_KEY", "test-secret-for-flask-integration-only")
from app import app, indian_today
from database import get_connection
from migrate_admin import bootstrap, migrate

OWNER = "owner@example.test"
PASSWORD = "Example-only-password"
TEMP = "Temporary-example-password"
SCHEMA = Path(__file__).resolve().parents[1] / "schema.sql"
CSRF_PATTERN = rb'name="csrf_token"\s+value="([^"]+)"'


class PublicTests(unittest.TestCase):
    def test_templates_compile_and_public_pages_render(self):
        for template in app.jinja_env.list_templates():
            app.jinja_env.get_template(template)
        client = app.test_client()
        for path in ("/login", "/register", "/register/success"):
            self.assertEqual(client.get(path).status_code, 200)
        self.assertIn("no-store", client.get("/login").headers["Cache-Control"])
        self.assertEqual(client.post("/login").status_code, 400)
        self.assertEqual(client.get("/admin/").status_code, 302)


    def test_https_proxy_preserves_secure_csrf_cookie(self):
        origin = "https://planner.example.test"
        headers = {"X-Forwarded-Proto": "https", "Referer": origin + "/register"}
        with patch.dict(app.config, {"SESSION_COOKIE_SECURE": True}), patch.object(
            app, "wsgi_app", ProxyFix(app.wsgi_app, x_proto=1)
        ):
            client = app.test_client()
            page = client.get("/register", base_url=origin, headers=headers)
            self.assertIn("Secure", page.headers["Set-Cookie"])
            token = re.search(CSRF_PATTERN, page.data).group(1).decode()
            rejected = client.post("/register", base_url=origin, headers={
                **headers, "Referer": "https://different.example.test/register",
            }, data={"csrf_token": token})
            self.assertEqual(rejected.status_code, 400)
            accepted = client.post("/register", base_url=origin, headers=headers, data={"csrf_token": token})
            self.assertIn(b"Name must contain", accepted.data)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Set TEST_DATABASE_URL to a disposable PostgreSQL database")
class PostgreSQLTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ["TEST_DATABASE_URL"]
        self.schema = "slp_tests_" + uuid4().hex
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.clean_schema)
        config = patch.dict(app.config, {
            "TESTING": True, "SESSION_COOKIE_SECURE": False, "SUPER_ADMIN_EMAIL": OWNER, "ON_VERCEL": False,
        })
        config.start()
        self.addCleanup(config.stop)
        env = patch.dict(os.environ, {"DATABASE_URL": make_conninfo(self.url, options=f"-c search_path={self.schema}")})
        env.start()
        self.addCleanup(env.stop)
        with get_connection() as conn:
            conn.execute(SCHEMA.read_text(encoding="utf-8-sig").split("ALTER TABLE users\n    ADD COLUMN", 1)[0])
            self.owner_id = self.seed(conn, OWNER)
            self.existing_id = self.seed(conn, "legacy@example.test")
            conn.execute("UPDATE users SET monthly_goal = 12345, profile_image = %s WHERE id = %s",
                         (b"legacy-photo", self.existing_id))
            conn.execute("INSERT INTO expenses (user_id, amount, reason, category) VALUES (%s, 150, 'Legacy expense', 'Food')",
                         (self.existing_id,))
            conn.execute("INSERT INTO diary (user_id, note) VALUES (%s, 'Legacy private note')", (self.existing_id,))
            conn.execute("INSERT INTO timetable (user_id, day_of_week, start_time, end_time, activity) VALUES (%s, 'Monday', '08:00', '09:00', 'Legacy activity')",
                         (self.existing_id,))
        with get_connection() as conn:
            migrate(conn, self.owner_id, OWNER)

    def clean_schema(self):
        with psycopg.connect(self.url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    @staticmethod
    def seed(conn, email):
        return conn.execute("INSERT INTO users (name, email, password_hash) VALUES ('Test account', %s, %s) RETURNING id",
                            (email, generate_password_hash(PASSWORD))).fetchone()["id"]

    def post(self, client, path, data, form_path=None):
        page = client.get(form_path or path, follow_redirects=True)
        token = re.search(CSRF_PATTERN, page.data)
        self.assertIsNotNone(token, page.status_code)
        return client.post(path, data={**data, "csrf_token": token.group(1).decode()})

    def login(self, email, password=PASSWORD):
        client = app.test_client()
        result = self.post(client, "/login", {"email": email, "password": password})
        return client, result

    def owner(self):
        client, response = self.login(OWNER)
        self.assertEqual(response.location, "/admin/")
        self.assertEqual(client.get("/admin/").status_code, 200)
        return client

    def action(self, owner, action, ids, **fields):
        response = self.post(owner, "/admin/users/action", {
            "action": action, "user_id": ids, **fields,
        }, "/admin/users")
        self.assertEqual(response.status_code, 302)
        return response

    def register(self, email):
        client = app.test_client()
        result = self.post(client, "/register", {
            "name": "New User", "email": email, "password": PASSWORD,
            "confirm_password": PASSWORD, "role": "super_admin", "status": "active",
        })
        self.assertEqual(result.location, "/register/success")
        with get_connection() as conn:
            row = conn.execute("SELECT id, role, status FROM users WHERE email = %s", (email,)).fetchone()
        self.assertEqual((row["role"], row["status"]), ("user", "pending"))
        return row["id"]

    def test_migration_preserves_records_and_protects_owner(self):
        with get_connection() as conn:
            migrate(conn, self.owner_id, OWNER)
        with get_connection() as conn:
            owner = conn.execute("SELECT role, status, session_version FROM users WHERE id = %s", (self.owner_id,)).fetchone()
            self.assertEqual(owner, {"role": "super_admin", "status": "active", "session_version": 1})
            account = conn.execute("SELECT status, monthly_goal, profile_image FROM users WHERE id = %s",
                                   (self.existing_id,)).fetchone()
            self.assertEqual(account, {"status": "active", "monthly_goal": 12345, "profile_image": b"legacy-photo"})
            for table in ("expenses", "diary", "timetable"):
                self.assertEqual(conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()["count"], 1)
        with self.assertRaises(psycopg.errors.RaiseException), get_connection() as conn:
            conn.execute("DELETE FROM users WHERE id = %s", (self.owner_id,))
        with self.assertRaises(ValueError), get_connection() as conn:
            migrate(conn, self.existing_id, OWNER)
        with self.assertRaises(ValueError), get_connection() as conn:
            bootstrap(conn, OWNER, "Duplicate Owner", "unused")

    def test_registration_bulk_approval_and_rejection(self):
        owner = self.owner()
        first = self.register("first@example.test")
        second = self.register("second@example.test")
        rejected = self.register("rejected@example.test")
        pending, result = self.login("first@example.test")
        self.assertIn(b"pending administrator approval", result.data)
        self.assertEqual(pending.get("/").status_code, 302)
        results = owner.get("/admin/users?status=pending&q=example.test&sort=name")
        self.assertIn(b"second@example.test", results.data)
        self.action(owner, "approve", [first, second])
        self.action(owner, "reject", rejected)
        normal, response = self.login("first@example.test")
        self.assertEqual(response.location, "/")
        for path in ("/admin/", "/admin/permissions", "/admin/users", "/admin/activity"):
            self.assertEqual(normal.get(path).status_code, 403)
        self.assertEqual(owner.get("/admin/permissions").status_code, 200)
        self.assertNotIn(b"Daily Diary", normal.get("/").data)
        self.assertEqual(self.login("rejected@example.test")[1].status_code, 200)
        self.assertIn(b"Registration approved", owner.get("/admin/activity").data)
        self.action(owner, "activate", rejected)
        self.assertEqual(self.login("rejected@example.test")[1].location, "/")

    def test_manual_creation_profile_and_password_reset(self):
        owner = self.owner()
        response = self.post(owner, "/admin/users/new", {
            "name": "Manual User", "email": "manual@example.test", "password": TEMP, "confirm_password": TEMP,
        })
        self.assertEqual(response.location, "/admin/users")
        with get_connection() as conn:
            user_id = conn.execute("SELECT id FROM users WHERE email = 'manual@example.test'").fetchone()["id"]
        self.assertEqual(owner.get(f"/admin/users/{user_id}").status_code, 200)
        user, response = self.login("manual@example.test", TEMP)
        self.assertEqual(response.location, "/settings/password")
        self.assertEqual(user.get("/expenses").location, "/settings/password")
        response = self.post(user, "/profile/change-password", {
            "current_password": TEMP, "new_password": PASSWORD, "confirm_password": PASSWORD,
        }, "/settings/password")
        self.assertEqual(response.location, "/login")
        user, _ = self.login("manual@example.test")
        response = self.post(user, "/profile", {
            "name": "Updated User", "email": "manual@example.test", "monthly_goal": "34.50",
        })
        self.assertEqual(response.location, "/profile")
        self.assertIn(b"Updated User", user.get("/profile").data)
        photo = BytesIO()
        Image.new("RGB", (8, 8), color="green").save(photo, "PNG")
        photo.seek(0)
        self.assertEqual(self.post(user, "/profile", {
            "name": "Updated User", "email": "manual@example.test", "profile_pic": (photo, "picture.png"),
        }).status_code, 302)
        served = user.get("/profile/picture")
        self.assertEqual(served.mimetype, "image/jpeg")
        self.assertIn("no-store", served.headers["Cache-Control"])
        self.assertTrue(served.data.startswith(b"\xff\xd8"))
        served.close()
        self.action(owner, "edit", user_id, name="Admin Edited", email="edited@example.test")
        self.assertEqual(user.get("/profile").location, "/login")
        user, _ = self.login("edited@example.test")
        self.action(owner, "reset", user_id, password=TEMP, confirm_password=TEMP)
        self.assertEqual(user.get("/profile").location, "/login")
        self.assertEqual(self.login("edited@example.test", TEMP)[1].location, "/settings/password")

    def test_block_unblock_delete_restore_and_admin_protection(self):
        owner = self.owner()
        user, _ = self.login("legacy@example.test")
        another = self.register("another@example.test")
        self.action(owner, "approve", another)
        self.action(owner, "block", [self.existing_id, another])
        self.assertEqual(user.get("/expenses").location, "/login")
        self.assertEqual(self.login("legacy@example.test")[1].status_code, 200)
        self.action(owner, "unblock", self.existing_id)
        self.assertEqual(self.login("legacy@example.test")[1].location, "/")
        self.action(owner, "delete", self.existing_id)
        self.assertEqual(self.login("legacy@example.test")[1].status_code, 200)
        self.action(owner, "restore", self.existing_id)
        self.assertEqual(self.login("legacy@example.test")[1].location, "/")
        self.action(owner, "delete", self.owner_id)
        self.assertIn(b"Action denied", owner.get("/admin/activity").data)
        self.assertEqual(owner.get("/admin/").status_code, 200)
        self.assertEqual(self.post(owner, "/profile", {"name": "Owner", "email": "other@example.test"}).status_code, 403)

    def test_permanent_deletion_requires_confirmation_and_erases_owned_records(self):
        owner = self.owner()
        user, _ = self.login("legacy@example.test")
        path = f"/admin/users/{self.existing_id}"
        self.assertNotIn(b"Permanently delete", owner.get(path).data)
        self.assertEqual(self.post(user, "/admin/users/action", {
            "action": "purge", "user_id": self.existing_id, "confirm_purge": "DELETE",
        }, "/profile").status_code, 403)
        self.action(owner, "purge", self.existing_id, confirm_purge="DELETE")
        self.action(owner, "purge", self.owner_id, confirm_purge="DELETE")
        self.assertEqual(owner.get("/admin/").status_code, 200)
        self.action(owner, "delete", self.existing_id)
        self.assertIn(b"Permanently delete", owner.get(path).data)
        self.action(owner, "purge", self.existing_id, confirm_purge="incorrect")
        self.assertEqual(owner.get(path).status_code, 200)
        self.assertEqual(owner.post("/admin/users/action", data={
            "action": "purge", "user_id": self.existing_id, "confirm_purge": "DELETE",
        }).status_code, 400)

        result = self.action(owner, "purge", self.existing_id,
                             confirm_purge="DELETE", return_to_account="1")
        self.assertEqual(result.location, "/admin/users?status=deleted")
        self.assertEqual(owner.get(path).status_code, 404)
        with get_connection() as conn:
            for table, field in (
                ("users", "id"), ("expenses", "user_id"), ("diary", "user_id"),
                ("timetable", "user_id"), ("login_activity", "user_id"),
                ("admin_activity", "target_user_id"),
            ):
                self.assertIsNone(conn.execute(sql.SQL("SELECT 1 FROM {} WHERE {} = %s").format(
                    sql.Identifier(table), sql.Identifier(field)
                ), (self.existing_id,)).fetchone())
            self.assertIsNotNone(conn.execute("""
                SELECT 1 FROM admin_activity
                WHERE action = 'purge' AND result = 'success' AND target_user_id IS NULL
            """).fetchone())

    def test_expense_budget_permissions_and_ownership(self):
        owner = self.owner()
        new_id = self.register("expense@example.test")
        self.action(owner, "approve", new_id)
        user, _ = self.login("expense@example.test")
        self.assertEqual(user.get("/expenses/1/edit").status_code, 404)
        self.assertEqual(self.post(user, "/expenses/1/delete", {}, "/expenses").status_code, 404)
        self.assertEqual(user.post("/expenses", data={"amount": "10"}).status_code, 400)
        today = indian_today().isoformat()
        item = {"amount": "12.50", "reason": "Private lunch", "category": "Food", "date": today}
        self.assertEqual(self.post(user, "/expenses", item).status_code, 302)
        response = user.get("/expenses?q=lunch&category=Food")
        self.assertIn(b"Private lunch", response.data)
        self.assertNotIn(b"Legacy expense", response.data)
        with get_connection() as conn:
            item_id = conn.execute("SELECT id FROM expenses WHERE user_id = %s", (new_id,)).fetchone()["id"]
        item["amount"] = "15"
        self.assertEqual(self.post(user, f"/expenses/{item_id}/edit", item).status_code, 302)
        self.assertEqual(self.post(user, "/budget", {"monthly_goal": "50"}).status_code, 302)
        self.assertIn(b"35.00", user.get("/budget").data)
        self.assertEqual(self.post(user, f"/expenses/{item_id}/delete", {}, "/expenses").status_code, 302)
        self.assertNotIn(b"Private lunch", user.get("/expenses").data)
        for path in ("/diary", "/timetable"):
            self.assertEqual(user.get(path).status_code, 403)
        self.action(owner, "permissions", new_id, permission=["dashboard", "expenses", "diary", "timetable", "profile"])
        self.assertEqual(self.post(user, "/diary", {"date": today, "note": "My private note"}).status_code, 302)
        self.assertEqual(self.post(user, "/timetable", {
            "day": "Monday", "start_time": "10:00", "end_time": "11:00", "activity": "Study",
        }).status_code, 302)
        self.assertEqual(self.post(user, "/profile", {
            "name": "Expense User", "email": "expense@example.test", "monthly_goal": "500",
        }).status_code, 403)
        self.assertEqual(self.post(user, "/expenses", item).status_code, 403)
        self.assertEqual(user.get("/budget").status_code, 403)
        self.assertNotIn(b"My private note", owner.get("/").data)
        self.assertNotIn(b"Legacy private note", owner.get("/admin/").data)
        self.assertNotIn(b"Daily spending totals", user.get("/expenses").data)

    def test_login_throttle_across_clients(self):
        for _ in range(12):
            self.assertEqual(self.login("unknown@example.test")[1].status_code, 200)
        response = self.login("unknown@example.test")[1]
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "900")


if __name__ == "__main__":
    unittest.main()

