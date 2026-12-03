import os
import psycopg
from io import BytesIO
from database import get_connection

from pathlib import Path
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from security import (
    DUMMY_HASH, can, feature_required, get_db, is_admin, login_limited,
    login_required, reserved_email, valid_email, valid_name,
)

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, g, abort, jsonify, send_file
)

from flask_wtf.csrf import CSRFProtect, CSRFError
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)
from werkzeug.middleware.proxy_fix import ProxyFix
from dotenv import load_dotenv
from PIL import Image, ImageOps


# ==================================================
# 1. APPLICATION CONFIGURATION
# ==================================================

load_dotenv()

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")

if not app.config["SECRET_KEY"]:
    raise RuntimeError("Set SECRET_KEY in the .env file.")

app.config["ON_VERCEL"] = os.getenv("VERCEL") == "1"
if app.config["ON_VERCEL"]:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)
app.config["SUPER_ADMIN_EMAIL"] = os.getenv("SUPER_ADMIN_EMAIL", "").strip().lower()
app.permanent_session_lifetime = timedelta(hours=12)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.getenv("VERCEL") == "1" or os.getenv("SECURE_COOKIES") == "1"
app.config["SESSION_COOKIE_NAME"] = "lifeplanner_session"
app.config["SESSION_COOKIE_PATH"] = "/"
app.config["WTF_CSRF_TIME_LIMIT"] = 3600

# Enable CSRF protection for all POST requests
csrf = CSRFProtect(app)

BASE_DIR = Path(__file__).resolve().parent
CATEGORIES = ["Food", "Travel", "Bills", "Shopping", "Other"]

DAYS = [
    "Monday", "Tuesday", "Wednesday",
    "Thursday", "Friday", "Saturday", "Sunday"
]

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

# Limit excessively large image dimensions
Image.MAX_IMAGE_PIXELS = 16_000_000


# ==================================================
# 2. DATABASE CONNECTION
# ==================================================

@app.teardown_appcontext
def close_db(error=None):
    """Close the database after each request."""

    db = g.pop("db", None)

    if db is not None:
        db.close()


# ==================================================
# 3. HELPER FUNCTIONS
# ==================================================

@app.before_request
def load_logged_in_user():
    """Retrieve the currently logged-in user."""

    user_id = session.get("user_id")

    g.user = None

    if user_id is not None and request.endpoint != "static":
        lock = " FOR UPDATE" if request.method in {"POST", "PUT", "PATCH", "DELETE"} else ""
        g.user = get_db().execute("""
            SELECT id, name, email, monthly_goal, role, status, permissions,
                   session_version, must_change_password, (profile_image IS NOT NULL) AS profile_pic
            FROM users WHERE id = %s
        """ + lock, (user_id,)).fetchone()

        if (
            not g.user or g.user["status"] != "active"
            or session.get("session_version") != g.user["session_version"]
            or (g.user["role"] == "super_admin" and not is_admin())
        ):
            g.user = None
            session.clear()



@app.before_request
def enforce_password_change():
    if g.user and g.user["must_change_password"] and request.endpoint not in {
        "password_settings", "change_password", "logout", "static",
    }:
        return redirect(url_for("password_settings"))


def home():
    if is_admin():
        return url_for("admin.overview")
    for feature, endpoint in (
        ("dashboard", "dashboard"), ("expenses", "expenses"), ("budget", "budget"), ("diary", "diary"),
        ("timetable", "timetable"), ("profile", "profile")
    ):
        if can(feature):
            return url_for(endpoint)
    return url_for("password_settings")


@app.get("/settings/password")
@login_required
def password_settings():
    return render_template("password.html")


@app.template_filter("money")
def format_money(value):
    """Convert integer paise into formatted rupees."""

    return f"₹{Decimal(value) / 100:,.2f}"


def parse_money(value, allow_zero=False):
    """
    Convert rupees to integer paise.
    Example: 150.50 becomes 15050.
    This avoids floating-point money calculation errors.
    """

    try:
        amount = Decimal(value)

        if not amount.is_finite():
            raise ValueError

        if amount < 0 or amount > 100000000:
            raise ValueError

        if not allow_zero and amount == 0:
            raise ValueError

        paise = amount * 100

        if paise != paise.to_integral_value():
            raise ValueError

        return int(paise)

    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(
            "Enter a valid amount with up to two decimal places."
        )


def valid_date(value):
    try:
        parsed = date.fromisoformat(value)
        return parsed.isoformat() == value
    except (ValueError, TypeError):
        return False


def valid_time(value):
    try:
        parsed = datetime.strptime(value, "%H:%M")
        return parsed.strftime("%H:%M") == value
    except (ValueError, TypeError):
        return False


IST = timezone(timedelta(hours=5, minutes=30))


@app.template_filter("ist")
def format_ist(value):
    return value.astimezone(IST).strftime("%d %b %Y, %H:%M") if value else "–"


def indian_today():
    return datetime.now(IST).date()


def get_month():
    """Read and validate the selected month."""

    month = request.args.get(
        "month", indian_today().strftime("%Y-%m")
    )

    try:
        parsed = datetime.strptime(month, "%Y-%m")

        if parsed.strftime("%Y-%m") != month:
            raise ValueError

        return month

    except ValueError:
        return indian_today().strftime("%Y-%m")


def monthly_summary(user_id, month):
    """Calculate spending, goal and category totals."""

    db = get_db()

    rows = db.execute("""
        SELECT category, SUM(amount) AS total
        FROM expenses
        WHERE user_id = %s
          AND expense_date >= %s::date AND expense_date < %s::date + interval '1 month'
        GROUP BY category
    """, (user_id, month + "-01", month + "-01")).fetchall()

    category_totals = {category: 0 for category in CATEGORIES}

    for row in rows:
        category_totals[row["category"]] = int(row["total"])

    total = sum(category_totals.values())
    goal = g.user["monthly_goal"] if can("budget") else 0

    remaining = goal - total

    percentage = round(total / goal * 100, 1) if goal else 0

    return {
        "total": total,
        "goal": goal,
        "remaining": remaining,
        "percentage": percentage,
        "progress": min(percentage, 100),
        "over_budget": goal > 0 and total > goal,
        "chart_labels": list(category_totals.keys()),
        "chart_values": [
            float(value / 100) for value in category_totals.values()
        ]
    }


@app.context_processor
def inject_globals():
    """Make common values available to every template."""

    return {
        "current_user": g.get("user"),
        "today": indian_today().isoformat(),
        "categories": CATEGORIES,
        "days": DAYS,
        "can": can,
        "is_admin": is_admin
    }


# ==================================================
# 4. AUTHENTICATION
# ==================================================

@app.route("/register", methods=["GET", "POST"])
def register():

    if g.user:
        return redirect(home())

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if not valid_name(name):
            flash("Name must contain 2–100 characters.", "error")

        elif not valid_email(email) or reserved_email(email):
            flash("Enter a valid email address.", "error")

        elif not 8 <= len(password) <= 128:
            flash("Password must contain 8–128 characters.", "error")

        elif password != confirm:
            flash("Passwords do not match.", "error")

        else:
            db = get_db()

            try:
                db.execute("""
                    INSERT INTO users
                    (name, email, password_hash, status)
                    VALUES (%s, %s, %s, 'pending')
                """, (
                    name,
                    email,
                    generate_password_hash(password)
                ))

                db.commit()

                return redirect(url_for("registration_success"))

            except psycopg.IntegrityError:
                db.rollback()
                flash("Email is already registered.", "error")

    return render_template("register.html")


@app.get("/register/success")
def registration_success():
    return render_template("registration_success.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home())

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if login_limited(email):
            flash("Too many login attempts. Try again in 15 minutes.", "error")
            return render_template("login.html"), 429, {"Retry-After": "900"}

        db = get_db()
        user = db.execute("""
            SELECT id, email, password_hash, role, status, session_version, must_change_password
            FROM users WHERE lower(btrim(email)) = %s
        """, (email if valid_email(email) else "",)).fetchone()
        authenticated = len(password) <= 128 and check_password_hash(
            user["password_hash"] if user else DUMMY_HASH, password
        ) and bool(user)
        result = "invalid_credentials"
        if authenticated:
            result = "inactive_account"
            if user["status"] == "active" and (
                user["role"] != "super_admin" or reserved_email(user["email"].strip().lower())
            ):
                updated = db.execute("""
                    UPDATE users SET last_login = now()
                    WHERE id = %s AND session_version = %s AND status = 'active'
                    RETURNING id, email, role, permissions
                """, (user["id"], user["session_version"])).fetchone()
                if updated:
                    result = "success"

        db.execute("INSERT INTO login_activity (user_id, result) VALUES (%s, %s)",
                   (user["id"] if user else None, result))
        db.commit()
        if result == "success":
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["session_version"] = user["session_version"]
            g.user = updated
            flash("Welcome back!", "success")
            return redirect(url_for("password_settings") if user["must_change_password"] else home())

        message = "Your account is pending administrator approval." if authenticated and user["status"] == "pending" else "Invalid credentials or account unavailable."
        flash(message, "error")

    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():

    session.clear()
    flash("You have been logged out.", "success")

    return redirect(url_for("login"))


# ==================================================
# 5. DASHBOARD
# ==================================================

@app.route("/")
@feature_required("dashboard")
def dashboard():

    db = get_db()
    user_id = g.user["id"]

    today_date = indian_today().isoformat()
    month = indian_today().strftime("%Y-%m")
    weekday = DAYS[indian_today().weekday()]

    summary = monthly_summary(user_id, month) if can("expenses", "reports") else None

    note = db.execute("""
        SELECT * FROM diary
        WHERE user_id = %s AND entry_date = %s
    """, (user_id, today_date)).fetchone() if can("diary") else None

    slots = db.execute("""
        SELECT * FROM timetable
        WHERE user_id = %s AND day_of_week = %s
        ORDER BY start_time
    """, (user_id, weekday)).fetchall() if can("timetable") else []

    recent_expenses = db.execute("""
        SELECT * FROM expenses
        WHERE user_id = %s
        ORDER BY expense_date DESC, id DESC
        LIMIT 5
    """, (user_id,)).fetchall() if can("expenses") else []

    return render_template(
        "dashboard.html",
        summary=summary,
        note=note,
        slots=slots,
        recent_expenses=recent_expenses,
        month=month,
        weekday=weekday
    )


# ==================================================
# 6. EXPENSE TRACKER
# ==================================================

def read_expense_form():
    """Validate expense form inputs."""

    amount = parse_money(request.form.get("amount", ""))

    reason = request.form.get("reason", "").strip()
    category = request.form.get("category", "")
    expense_date = request.form.get("date", "")

    if not 1 <= len(reason) <= 250 or "\x00" in reason:
        raise ValueError("Enter a reason of 1–250 characters.")

    if category not in CATEGORIES:
        raise ValueError("Select a valid category.")

    if not valid_date(expense_date):
        raise ValueError("Select a valid date.")

    return amount, reason, category, expense_date


@app.route("/expenses", methods=["GET", "POST"])
@feature_required("expenses")
def expenses():

    db = get_db()
    user_id = g.user["id"]

    if request.method == "POST":
        if not can("add"):
            abort(403)

        try:
            amount, reason, category, expense_date = (
                read_expense_form()
            )

            db.execute("""
                INSERT INTO expenses
                (user_id, amount, reason, category, expense_date)
                VALUES (%s, %s, %s, %s, %s)
            """, (
                user_id, amount, reason,
                category, expense_date
            ))

            db.commit()

            flash("Expense added successfully.", "success")

            return redirect(url_for(
                "expenses", month=expense_date[:7]
            ))

        except ValueError as error:
            flash(str(error), "error")

    month = get_month()

    query = request.args.get("q", "").replace("\x00", "").strip()[:100]
    category = request.args.get("category", "")
    if category not in CATEGORIES:
        category = ""
    records = db.execute("""
        SELECT * FROM expenses
        WHERE user_id = %s
          AND expense_date >= %s::date AND expense_date < %s::date + interval '1 month'
          AND strpos(lower(reason), lower(%s)) > 0
          AND (%s = '' OR category = %s)
        ORDER BY expense_date DESC, id DESC
    """, (user_id, month + "-01", month + "-01", query, category, category)).fetchall()

    return render_template(
        "expenses.html",
        records=records,
        month=month,
        summary=monthly_summary(user_id, month) if can("reports") else None,
        daily_totals=db.execute("""
            SELECT expense_date, SUM(amount) AS total FROM expenses
            WHERE user_id = %s AND expense_date >= %s::date AND expense_date < %s::date + interval '1 month'
            GROUP BY expense_date ORDER BY expense_date DESC
        """, (user_id, month + "-01", month + "-01")).fetchall() if can("reports") else [],
        query=query, selected_category=category
    )


@app.route(
    "/expenses/<int:expense_id>/edit",
    methods=["GET", "POST"]
)
@feature_required("expenses", "edit")
def edit_expense(expense_id):

    db = get_db()
    user_id = g.user["id"]

    expense = db.execute("""
        SELECT * FROM expenses
        WHERE id = %s AND user_id = %s
    """, (expense_id, user_id)).fetchone()

    if expense is None:
        abort(404)

    if request.method == "POST":

        try:
            amount, reason, category, expense_date = (
                read_expense_form()
            )

            db.execute("""
                UPDATE expenses
                SET amount = %s, reason = %s,
                    category = %s, expense_date = %s
                WHERE id = %s AND user_id = %s
            """, (
                amount, reason, category,
                expense_date, expense_id, user_id
            ))

            db.commit()

            flash("Expense updated.", "success")

            return redirect(url_for(
                "expenses", month=expense_date[:7]
            ))

        except ValueError as error:
            flash(str(error), "error")

    return render_template(
        "edit_expense.html", expense=expense
    )


@app.post("/expenses/<int:expense_id>/delete")
@feature_required("expenses", "delete")
def delete_expense(expense_id):

    db = get_db()

    expense = db.execute("""
        SELECT expense_date FROM expenses
        WHERE id = %s AND user_id = %s
    """, (expense_id, g.user["id"])).fetchone()

    if expense is None:
        abort(404)

    db.execute("""
        DELETE FROM expenses
        WHERE id = %s AND user_id = %s
    """, (expense_id, g.user["id"]))

    db.commit()

    flash("Expense deleted.", "success")

    return redirect(url_for(
        "expenses", month=str(expense["expense_date"])[:7]
    ))


# ==================================================
# 7. DAILY DIARY
# ==================================================

@app.route("/diary", methods=["GET", "POST"])
@feature_required("diary")
def diary():

    db = get_db()
    user_id = g.user["id"]

    selected_date = request.args.get(
        "date", indian_today().isoformat()
    )

    if not valid_date(selected_date):
        selected_date = indian_today().isoformat()

    if request.method == "POST":

        selected_date = request.form.get("date", "")
        note = request.form.get("note", "").strip()

        if not valid_date(selected_date):
            flash("Invalid date.", "error")
            return redirect(url_for("diary"))

        if not 1 <= len(note) <= 10000 or "\x00" in note:
            flash(
                "Note must contain 1–10,000 characters.",
                "error"
            )

        else:
            # Insert a new note or update the existing note
            db.execute("""
                INSERT INTO diary (user_id, entry_date, note)
                VALUES (%s, %s, %s)
                ON CONFLICT(user_id, entry_date)
                DO UPDATE SET note = excluded.note
            """, (user_id, selected_date, note))

            db.commit()

            flash("Diary saved.", "success")

            return redirect(url_for(
                "diary", date=selected_date
            ))

    entry = db.execute("""
        SELECT * FROM diary
        WHERE user_id = %s AND entry_date = %s
    """, (user_id, selected_date)).fetchone()

    daily_expenses = db.execute("""
        SELECT * FROM expenses
        WHERE user_id = %s AND expense_date = %s
        ORDER BY id DESC
    """, (user_id, selected_date)).fetchall() if can("expenses") else []

    history = db.execute("""
        SELECT entry_date FROM diary
        WHERE user_id = %s
        ORDER BY entry_date DESC
    """, (user_id,)).fetchall()

    daily_total = sum(
        item["amount"] for item in daily_expenses
    )

    return render_template(
        "diary.html",
        selected_date=selected_date,
        entry=entry,
        daily_expenses=daily_expenses,
        daily_total=daily_total,
        history=history
    )


@app.post("/diary/delete")
@feature_required("diary")
def delete_diary():

    selected_date = request.form.get("date", "")

    if not valid_date(selected_date):
        abort(400)

    db = get_db()

    db.execute("""
        DELETE FROM diary
        WHERE user_id = %s AND entry_date = %s
    """, (g.user["id"], selected_date))

    db.commit()

    flash("Diary entry deleted.", "success")

    return redirect(url_for(
        "diary", date=selected_date
    ))


# ==================================================
# 8. WEEKLY TIMETABLE
# ==================================================

def read_slot_form():

    day = request.form.get("day", "")
    start = request.form.get("start_time", "")
    end = request.form.get("end_time", "")
    activity = request.form.get("activity", "").strip()

    if day not in DAYS:
        raise ValueError("Select a valid day.")

    if not valid_time(start) or not valid_time(end):
        raise ValueError("Enter valid start and end times.")

    if start >= end:
        raise ValueError("End time must be after start time.")

    if not 1 <= len(activity) <= 250 or "\x00" in activity:
        raise ValueError("Enter an activity of 1–250 characters.")

    return day, start, end, activity


def slot_overlaps(day, start, end, exclude_id=0):
    """Prevent two activities occupying the same time."""

    return get_db().execute("""
        SELECT id FROM timetable
        WHERE user_id = %s
          AND day_of_week = %s
          AND start_time < %s
          AND end_time > %s
          AND id != %s
        LIMIT 1
    """, (
        g.user["id"], day, end, start, exclude_id
    )).fetchone() is not None


@app.route("/timetable", methods=["GET", "POST"])
@feature_required("timetable")
def timetable():

    db = get_db()
    user_id = g.user["id"]

    if request.method == "POST":

        try:
            day, start, end, activity = read_slot_form()

            if slot_overlaps(day, start, end):
                db.rollback()
                raise ValueError(
                    "This time overlaps another activity."
                )

            db.execute("""
                INSERT INTO timetable
                (user_id, day_of_week, start_time, end_time, activity)
                VALUES (%s, %s, %s, %s, %s)
            """, (user_id, day, start, end, activity))

            db.commit()

            flash("Timetable slot added.", "success")
            return redirect(url_for("timetable"))

        except ValueError as error:
            flash(str(error), "error")

    records = db.execute("""
        SELECT * FROM timetable
        WHERE user_id = %s
        ORDER BY start_time, end_time
    """, (user_id,)).fetchall()

    # Build a weekly table with one column per day
    time_ranges = sorted({
        (row["start_time"], row["end_time"])
        for row in records
    })

    grid = {
        (row["day_of_week"], row["start_time"], row["end_time"]): row
        for row in records
    }

    return render_template(
        "timetable.html",
        time_ranges=time_ranges,
        grid=grid
    )


@app.route(
    "/timetable/<int:slot_id>/edit",
    methods=["GET", "POST"]
)
@feature_required("timetable")
def edit_slot(slot_id):

    db = get_db()
    user_id = g.user["id"]

    slot = db.execute("""
        SELECT * FROM timetable
        WHERE id = %s AND user_id = %s
    """, (slot_id, user_id)).fetchone()

    if slot is None:
        abort(404)

    if request.method == "POST":

        try:
            day, start, end, activity = read_slot_form()

            if slot_overlaps(day, start, end, slot_id):
                db.rollback()
                raise ValueError(
                    "This time overlaps another activity."
                )

            db.execute("""
                UPDATE timetable
                SET day_of_week = %s, start_time = %s,
                    end_time = %s, activity = %s
                WHERE id = %s AND user_id = %s
            """, (
                day, start, end, activity,
                slot_id, user_id
            ))

            db.commit()

            flash("Timetable updated.", "success")
            return redirect(url_for("timetable"))

        except ValueError as error:
            flash(str(error), "error")

    return render_template("edit_slot.html", slot=slot)


@app.post("/timetable/<int:slot_id>/delete")
@feature_required("timetable")
def delete_slot(slot_id):

    db = get_db()

    result = db.execute("""
        DELETE FROM timetable
        WHERE id = %s AND user_id = %s
    """, (slot_id, g.user["id"]))

    if result.rowcount == 0:
        abort(404)

    db.commit()

    flash("Timetable slot deleted.", "success")

    return redirect(url_for("timetable"))


# ==================================================
# 9. PROFILE PICTURE UPLOAD
# ==================================================

def save_profile_picture(file):
    """
    Validate image extension, size and actual contents.
    Resize and re-encode the image to a safe JPEG file.
    """

    extension = Path(file.filename).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Only JPG, PNG and WEBP are allowed.")

    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)

    if size > 2 * 1024 * 1024:
        raise ValueError("Profile picture must be below 2 MB.")

    destination = BytesIO()

    try:
        with Image.open(file.stream) as image:

            if image.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("Unsupported image format.")

            if image.width * image.height > 16_000_000:
                raise ValueError("Image dimensions are too large.")

            image = ImageOps.exif_transpose(image)
            image = image.convert("RGB")

            image.thumbnail((512, 512))
            image.save(destination, "JPEG", quality=88)

    except Exception:
        raise ValueError("Upload a valid, supported image.")

    return destination.getvalue()


@app.get("/profile/picture")
@feature_required("profile")
def profile_picture():
    row = get_db().execute("SELECT profile_image FROM users WHERE id = %s", (g.user["id"],)).fetchone()
    if not row or not row["profile_image"]:
        return redirect(url_for("static", filename="images/avatar.svg"))
    return send_file(BytesIO(row["profile_image"]), mimetype="image/jpeg", max_age=0)


# ==================================================
# 10. PROFILE MANAGEMENT
# ==================================================

@app.route("/budget", methods=["GET", "POST"])
@feature_required("budget")
def budget():
    if request.method == "POST":
        try:
            goal = parse_money(request.form.get("monthly_goal"), allow_zero=True)
        except ValueError as error:
            flash(str(error), "error")
        else:
            db = get_db()
            db.execute("UPDATE users SET monthly_goal = %s, updated_at = now() WHERE id = %s",
                       (goal, g.user["id"]))
            db.commit()
            flash("Budget saved.", "success")
            return redirect(url_for("budget"))
    month = get_month()
    return render_template("budget.html", month=month,
                           summary=monthly_summary(g.user["id"], month) if can("expenses", "reports") else None)


@app.route("/profile", methods=["GET", "POST"])
@feature_required("profile")
def profile():

    if request.method == "POST":

        db = get_db()

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()

        new_picture = None

        try:
            if "monthly_goal" in request.form and not can("budget"):
                abort(403)
            goal = parse_money(request.form["monthly_goal"], allow_zero=True) if "monthly_goal" in request.form else None
            if is_admin():
                if "email" in request.form and email != g.user["email"].strip().lower():
                    abort(403)
                email = g.user["email"]
            elif reserved_email(email):
                abort(403)

            if not valid_name(name):
                raise ValueError("Name must contain 2–100 characters.")

            if not valid_email(email):
                raise ValueError("Enter a valid email.")

            existing = db.execute("""
                SELECT id FROM users
                WHERE lower(btrim(email)) = %s AND id != %s
            """, (email.strip().lower(), g.user["id"])).fetchone()

            if existing:
                raise ValueError("Email is already in use.")

            picture = request.files.get("profile_pic")

            if picture and picture.filename:
                new_picture = save_profile_picture(picture)

            db.execute("""
                UPDATE users
                SET name = %s, email = %s,
                    monthly_goal = COALESCE(%s, monthly_goal), updated_at = now(),
                    profile_image = COALESCE(%s, profile_image)
                WHERE id = %s
            """, (
                name, email, goal,
                new_picture,
                g.user["id"]
            ))

            db.commit()

            flash("Profile updated successfully.", "success")

            return redirect(url_for("profile"))

        except ValueError as error:
            flash(str(error), "error")

        except psycopg.IntegrityError:
            db.rollback()
            flash("Email is already in use.", "error")

    return render_template("profile.html")


@app.post("/profile/remove-picture")
@feature_required("profile")
def remove_profile_picture():

    db = get_db()

    db.execute("""
        UPDATE users SET profile_image = NULL, profile_picture = NULL
        WHERE id = %s
    """, (g.user["id"],))

    db.commit()

    flash("Profile picture removed.", "success")

    return redirect(url_for("profile"))


@app.post("/profile/change-password")
@login_required
def change_password():

    db = get_db()
    account = db.execute(
        "SELECT password_hash, session_version FROM users WHERE id = %s FOR UPDATE", (g.user["id"],)
    ).fetchone()
    if account["session_version"] != session["session_version"]:
        session.clear()
        return redirect(url_for("login"))

    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")

    if (
        len(current) > 128
        or not check_password_hash(
            account["password_hash"], current
        )
    ):
        flash("Current password is incorrect.", "error")

    elif not 8 <= len(new) <= 128:
        flash("New password must contain 8–128 characters.", "error")

    elif new != confirm:
        flash("New passwords do not match.", "error")

    elif current == new:
        flash("Choose a different password.", "error")

    else:
        db = get_db()

        db.execute("""
            UPDATE users
            SET password_hash = %s, must_change_password = false,
                session_version = session_version + 1, updated_at = now()
            WHERE id = %s
        """, (
            generate_password_hash(new),
            g.user["id"]
        ))

        db.commit()

        session.clear()

        flash("Password changed. Please log in again.", "success")

        return redirect(url_for("login"))

    return redirect(url_for("password_settings"))


# ==================================================
# 11. ERROR HANDLING
# ==================================================

@app.after_request
def prevent_private_page_caching(response):
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    app.logger.warning("CSRF validation failed: %s", error.description)
    return render_template(
        "request_error.html", title="Form session expired or missing",
        message="Open a fresh page on the same address, enable cookies, and submit the form again.",
    ), 400


@app.errorhandler(413)
def file_too_large(error):

    flash("Upload is too large.", "error")

    if g.get("user"):
        return redirect(home())

    return redirect(url_for("login"))


# ==================================================
# 12. START APPLICATION
# ==================================================

@app.get("/api/db-status")
def db_status():
    try:
        with get_connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify(status="connected", database="PostgreSQL"), 200
    except Exception:
        app.logger.warning("Database connection failed")
        return jsonify(status="disconnected"), 503



from admin import admin

app.register_blueprint(admin)


@app.errorhandler(psycopg.Error)
def database_error(error):
    app.logger.error("Database request failed (%s)", type(error).__name__)
    return render_template("request_error.html", title="Service unavailable",
                           message="Please try again in a moment."), 503


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False
    )