"""Administrative account management. Planner records remain user-scoped."""
from io import BytesIO

import psycopg
from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for
from psycopg.types.json import Jsonb
from werkzeug.security import generate_password_hash

from security import DEFAULT_PERMISSIONS, FEATURES, get_db, reserved_email, super_admin_required, valid_email, valid_name

admin = Blueprint("admin", __name__, url_prefix="/admin")
STATUSES = ("active", "pending", "rejected", "blocked", "deleted")
TRANSITIONS = {
    "approve": ("active", {"pending"}),
    "reject": ("rejected", {"pending"}),
    "activate": ("active", {"rejected"}),
    "block": ("blocked", {"active"}),
    "unblock": ("active", {"blocked"}),
    "delete": ("deleted", set(STATUSES) - {"deleted"}),
}
EVENTS = {
    "create": "User created", "approve": "Registration approved",
    "reject": "Registration rejected", "activate": "Account activated",
    "block": "Account blocked", "unblock": "Account unblocked",
    "delete": "Account soft deleted", "restore": "Account restored",
    "purge": "Account and planner records permanently deleted",
    "edit": "Name and email updated", "reset": "Temporary password assigned",
    "permissions": "Feature permissions updated",
}


def audit(db, target, action, result="success"):
    db.execute("""
        INSERT INTO admin_activity (administrator_id, target_user_id, action, description, result)
        VALUES (%s, %s, %s, %s, %s)
    """, (g.user["id"], target, action, EVENTS[action] if result == "success" else "Action denied", result))


def activity():
    db = get_db()
    return {
        "events": db.execute("SELECT * FROM admin_activity ORDER BY id DESC LIMIT 30").fetchall(),
        "logins": db.execute("SELECT * FROM login_activity ORDER BY id DESC LIMIT 30").fetchall(),
    }


@admin.get("/")
@super_admin_required
def overview():
    db = get_db()
    counts = {row["status"]: row["count"] for row in db.execute(
        "SELECT status, COUNT(*) FROM users GROUP BY status"
    )}
    growth = db.execute("""
        WITH months AS (
            SELECT generate_series(
                date_trunc('month', now() AT TIME ZONE 'Asia/Kolkata') - interval '11 months',
                date_trunc('month', now() AT TIME ZONE 'Asia/Kolkata'), interval '1 month'
            ) AS month
        )
        SELECT to_char(month, 'Mon YYYY') AS label, COUNT(users.id) AS count
        FROM months LEFT JOIN users ON created_at >= month AT TIME ZONE 'Asia/Kolkata'
            AND created_at < (month + interval '1 month') AT TIME ZONE 'Asia/Kolkata'
        GROUP BY month ORDER BY month
    """).fetchall()
    recent = db.execute("SELECT id, name, status, created_at FROM users ORDER BY created_at DESC NULLS LAST, id DESC LIMIT 8").fetchall()
    return render_template("admin/overview.html", counts=counts, statuses=STATUSES,
                           growth=growth, recent=recent, **activity())


@admin.get("/activity")
@super_admin_required
def logs():
    return render_template("admin/activity.html", **activity())


@admin.get("/permissions", endpoint="permission_list")
@admin.get("/users")
@super_admin_required
def users():
    query = request.args.get("q", "").replace("\x00", "").strip().lower()[:254]
    status = request.args.get("status", "")
    status = status if status in STATUSES else ""
    sort = request.args.get("sort", "newest")
    orders = {
        "newest": "created_at DESC NULLS LAST, id DESC", "oldest": "created_at ASC NULLS LAST, id ASC",
        "name": "lower(name), id", "email": "lower(email), id", "last_login": "last_login DESC NULLS LAST, id",
    }
    page = max(1, min(request.args.get("page", 1, type=int), 100000))
    db = get_db()
    filters = """
        WHERE (strpos(lower(name), %s) > 0 OR strpos(lower(email), %s) > 0 OR id::text = %s)
        AND (%s = '' OR status = %s)
    """
    params = (query, query, query, status, status)
    rows = db.execute("""
        SELECT id, name, email, role, status, created_at, approved_at, last_login, permissions,
               (profile_image IS NOT NULL) AS has_picture
        FROM users
    """ + filters + f" ORDER BY {orders.get(sort, orders['newest'])} LIMIT 21 OFFSET %s",
        (*params, (page - 1) * 20)).fetchall()
    return render_template("admin/users.html", users=rows[:20], has_next=len(rows) > 20,
                           page=page, status=status, statuses=STATUSES, sort=sort,
                           orders=orders, query=query, features=FEATURES, defaults=DEFAULT_PERMISSIONS)


def account_fields():
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    if not valid_name(name):
        raise ValueError("Enter a name of 2–100 characters.")
    if not valid_email(email) or reserved_email(email):
        raise ValueError("Enter an available email address.")
    return name, email


def temporary_hash():
    password = request.form.get("password", "")
    if not 12 <= len(password) <= 128 or password != request.form.get("confirm_password"):
        raise ValueError("Provide matching temporary passwords of 12–128 characters.")
    return generate_password_hash(password)


@admin.route("/users/new", methods=["GET", "POST"])
@super_admin_required
def create():
    if request.method == "POST":
        db = get_db()
        try:
            name, email = account_fields()
            user = db.execute("""
                INSERT INTO users (name, email, password_hash, status, approved_at, approved_by, must_change_password)
                VALUES (%s, %s, %s, 'active', now(), %s, true) RETURNING id
            """, (name, email, temporary_hash(), g.user["id"])).fetchone()
            audit(db, user["id"], "create")
            db.commit()
            flash("User created. Share the temporary password privately.", "success")
            return redirect(url_for("admin.users"))
        except ValueError as error:
            flash(str(error), "error")
        except psycopg.IntegrityError:
            db.rollback()
            flash("Email is already in use.", "error")
    return render_template("admin/account.html", account=None, features=FEATURES)


@admin.get("/users/<int:user_id>")
@super_admin_required
def account(user_id):
    user = get_db().execute("""
        SELECT id, name, email, status, permissions, status_before_delete
        FROM users WHERE id = %s AND role = 'user'
    """, (user_id,)).fetchone()
    if not user:
        abort(404)
    actions = [action for action, (_, allowed) in TRANSITIONS.items() if user["status"] in allowed]
    if user["status"] == "deleted":
        actions.append("restore")
    return render_template("admin/account.html", account=user, actions=actions,
                           features=FEATURES, defaults=DEFAULT_PERMISSIONS)


@admin.get("/users/<int:user_id>/picture")
@super_admin_required
def picture(user_id):
    row = get_db().execute("SELECT profile_image FROM users WHERE id = %s", (user_id,)).fetchone()
    if not row or not row["profile_image"]:
        abort(404)
    return send_file(BytesIO(row["profile_image"]), mimetype="image/jpeg", max_age=0)


def apply_action(db, user, action):
    status = user["status"]
    user_id = user["id"]
    if user["role"] != "user":
        raise ValueError("The Super Admin account is protected.")
    if action in TRANSITIONS:
        new_status, allowed = TRANSITIONS[action]
        if status not in allowed:
            raise ValueError("That action is unavailable for the current account status.")
        db.execute("""
            UPDATE users SET status = %s,
                deleted_at = CASE WHEN %s = 'delete' THEN now() ELSE NULL END,
                status_before_delete = CASE WHEN %s = 'delete' THEN status ELSE NULL END,
                approved_at = CASE WHEN %s IN ('approve', 'activate') THEN now() ELSE approved_at END,
                approved_by = CASE WHEN %s IN ('approve', 'activate') THEN %s ELSE approved_by END,
                session_version = session_version + 1, updated_at = now()
            WHERE id = %s
        """, (new_status, action, action, action, action, g.user["id"], user_id))
    elif action == "restore":
        if status != "deleted":
            raise ValueError("Only deleted accounts can be restored.")
        original = user["status_before_delete"]
        db.execute("""
            UPDATE users SET status = %s, deleted_at = NULL, status_before_delete = NULL,
                session_version = session_version + 1, updated_at = now() WHERE id = %s
        """, (original if original in STATUSES[:-1] else "pending", user_id))
    elif action == "purge":
        if status != "deleted":
            raise ValueError("Move the account to Deleted Users before permanently deleting it.")
        if request.form.get("confirm_purge") != "DELETE":
            raise ValueError("Type DELETE to confirm permanent deletion.")
        # Run cleanup, cascading deletion and its audit in a single round trip.
        db.execute("""
            WITH anonymized AS (
                UPDATE admin_activity SET target_user_id = NULL WHERE target_user_id = %(id)s
            ), approvals AS (
                UPDATE users SET approved_by = NULL
                WHERE approved_by = %(id)s AND id <> %(id)s
            ), logins AS (
                DELETE FROM login_activity WHERE user_id = %(id)s
            ), purged AS (
                DELETE FROM users WHERE id = %(id)s AND role = 'user' AND status = 'deleted'
                RETURNING id
            )
            INSERT INTO admin_activity (administrator_id, action, description, result)
            SELECT %(administrator)s, 'purge', %(description)s, 'success' FROM purged
        """, {"id": user_id, "administrator": g.user["id"], "description": EVENTS[action]})
        return
    elif status == "deleted":
        raise ValueError("Restore the account before editing it.")
    elif action == "edit":
        name, email = account_fields()
        db.execute("""
            UPDATE users SET name = %s, email = %s, updated_at = now(),
                session_version = session_version + CASE WHEN email <> %s THEN 1 ELSE 0 END
            WHERE id = %s
        """, (name, email, email, user_id))
    elif action == "reset":
        db.execute("""
            UPDATE users SET password_hash = %s, must_change_password = true,
                session_version = session_version + 1, updated_at = now()
            WHERE id = %s
        """, (temporary_hash(), user_id))
    elif action == "permissions":
        permissions = {feature: feature in request.form.getlist("permission") for feature in FEATURES}
        db.execute("UPDATE users SET permissions = %s, updated_at = now() WHERE id = %s",
                   (Jsonb(permissions), user_id))
    audit(db, user_id, action)


@admin.post("/users/action")
@super_admin_required
def change_users():
    action = request.form.get("action")
    raw_ids = request.form.getlist("user_id")
    if action not in EVENTS or action == "create" or len(raw_ids) > 100:
        abort(400)
    if not raw_ids:
        flash("Select at least one user.", "error")
        return redirect(url_for("admin.users"))
    if any(not value.isascii() or not value.isdecimal() or len(value) > 10 for value in raw_ids):
        abort(400)
    ids = sorted({int(value) for value in raw_ids})
    if len(ids) > 1 and action not in {"approve", "reject", "block"}:
        abort(400)

    db = get_db()
    purged = False
    try:
        rows = db.execute("""
            SELECT id, role, status, status_before_delete FROM users
            WHERE id = ANY(%s) ORDER BY id FOR UPDATE
        """, (ids,)).fetchall()
        if len(rows) != len(ids):
            raise ValueError("One or more selected accounts could not be found.")
        for user in rows:
            apply_action(db, user, action)
        db.commit()
        purged = action == "purge"
        flash(EVENTS[action] + ".", "success")
    except (ValueError, psycopg.IntegrityError) as error:
        db.rollback()
        for user_id in ids:
            target = db.execute("SELECT id FROM users WHERE id = %s", (user_id,)).fetchone()
            audit(db, target["id"] if target else None, action, "denied")
        db.commit()
        flash(str(error) if isinstance(error, ValueError) else "The change conflicts with an existing account.", "error")

    if purged:
        return redirect(url_for("admin.users", status="deleted"))
    if len(ids) == 1 and request.form.get("return_to_account") == "1":
        return redirect(url_for("admin.account", user_id=ids[0]))
    return redirect(url_for("admin.users"))
