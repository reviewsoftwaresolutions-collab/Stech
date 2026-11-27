"""Stech - Flask + PostgreSQL/SQLite attendance backend.

Roles
  admin   : password from .env, full access (students, teachers, classes, edit locked attendance)
  teacher : ID + password given by admin, can edit assigned-class attendance until the next day
  student : name + date of birth (DDMMYYYY), can view own reports
"""
import hmac
import logging
import os
import re
import secrets
import sqlite3
import time
from calendar import monthrange
from datetime import date, datetime, timedelta
from functools import wraps
from threading import Lock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg_pool import ConnectionPool
from dotenv import load_dotenv
from flask import Flask, g, jsonify, request, send_from_directory, session
from psycopg.rows import dict_row
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for env_file in (".env", ".env.local", "_.env"):
    load_dotenv(os.path.join(BASE_DIR, env_file))

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = os.getenv("DB_PATH", os.path.join(BASE_DIR, "madrasa.db"))
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
IS_VERCEL = os.getenv("VERCEL") == "1"
APP_TIMEZONE_NAME = os.getenv("APP_TIMEZONE", "Asia/Kolkata")
INSTITUTION = os.getenv("INSTITUTION_NAME", "Stech")
STATUSES = {"present", "absent", "late", "leave"}


def validate_runtime_environment(is_vercel, database_url, secret_key):
    if is_vercel and not database_url:
        raise SystemExit("DATABASE_URL is required on Vercel; SQLite is not persistent there.")
    if is_vercel and not secret_key:
        raise SystemExit("SECRET_KEY is required on Vercel for stable login sessions.")


validate_runtime_environment(IS_VERCEL, DATABASE_URL, os.getenv("SECRET_KEY", ""))
try:
    APP_TIMEZONE = ZoneInfo(APP_TIMEZONE_NAME)
except ZoneInfoNotFoundError:
    raise SystemExit("APP_TIMEZONE must be a valid IANA timezone, such as Asia/Kolkata.")

if not ADMIN_PASSWORD:
    raise SystemExit("ADMIN_PASSWORD is missing. Add it to the .env file.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("madrasa")
POSTGRES_POOL = None
POSTGRES_POOL_LOCK = Lock()

app = Flask(__name__, static_folder=None)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "true" if IS_VERCEL else "false").lower() == "true",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=256 * 1024,
)
if not os.getenv("SECRET_KEY"):
    log.warning("SECRET_KEY not set in .env - logins will reset on every restart.")
if os.getenv("TRUST_PROXY", "false").lower() == "true":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

# --------------------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS classes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS students(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  admission_no TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  dob TEXT NOT NULL,
  father_name TEXT NOT NULL DEFAULT '',
  mother_name TEXT NOT NULL DEFAULT '',
  occupation TEXT NOT NULL DEFAULT '',
  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
  roll_no INTEGER,
  guardian_phone TEXT DEFAULT '',
  pw_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teachers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  name TEXT NOT NULL,
  phone TEXT DEFAULT '',
  pw_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teacher_classes(
  teacher_id INTEGER NOT NULL REFERENCES teachers(id) ON DELETE CASCADE,
  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  PRIMARY KEY(teacher_id, class_id)
);
CREATE TABLE IF NOT EXISTS attendance_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  class_id INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  marked_by TEXT NOT NULL,
  locked_at TEXT NOT NULL,
  UNIQUE(class_id, date)
);
CREATE TABLE IF NOT EXISTS attendance(
  session_id INTEGER NOT NULL REFERENCES attendance_sessions(id) ON DELETE CASCADE,
  student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status IN ('present','absent','late','leave')),
  PRIMARY KEY(session_id, student_id)
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sender_role TEXT NOT NULL CHECK(sender_role IN ('admin','teacher','student')),
  sender_id INTEGER NOT NULL,
  sender_name TEXT NOT NULL,
  recipient_role TEXT NOT NULL CHECK(recipient_role IN ('admin','teacher','student')),
  recipient_id INTEGER NOT NULL,
  recipient_name TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_att_student ON attendance(student_id);
CREATE INDEX IF NOT EXISTS idx_students_name_dob ON students(lower(name), dob);
CREATE INDEX IF NOT EXISTS idx_sess_date ON attendance_sessions(date);
CREATE INDEX IF NOT EXISTS idx_teacher_classes_class ON teacher_classes(class_id, teacher_id);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_role, sender_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_recipient ON messages(recipient_role, recipient_id, id);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS classes(
  id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  name TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_classes_name_lower ON classes(lower(name));
CREATE TABLE IF NOT EXISTS students(
  id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  admission_no TEXT NOT NULL,
  name TEXT NOT NULL,
  dob TEXT NOT NULL,
  father_name TEXT NOT NULL DEFAULT '',
  mother_name TEXT NOT NULL DEFAULT '',
  occupation TEXT NOT NULL DEFAULT '',
  class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE RESTRICT,
  roll_no INTEGER,
  guardian_phone TEXT DEFAULT '',
  pw_hash TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_students_admission_no_lower ON students(lower(admission_no));
CREATE INDEX IF NOT EXISTS idx_students_class ON students(class_id);
CREATE INDEX IF NOT EXISTS idx_students_name_dob ON students(lower(name), dob);
CREATE TABLE IF NOT EXISTS teachers(
  id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  username TEXT NOT NULL,
  name TEXT NOT NULL,
  phone TEXT DEFAULT '',
  pw_hash TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_teachers_username_lower ON teachers(lower(username));
CREATE TABLE IF NOT EXISTS teacher_classes(
  teacher_id BIGINT NOT NULL REFERENCES teachers(id) ON DELETE CASCADE,
  class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  PRIMARY KEY(teacher_id, class_id)
);
CREATE TABLE IF NOT EXISTS attendance_sessions(
  id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  class_id BIGINT NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  marked_by TEXT NOT NULL,
  locked_at TEXT NOT NULL,
  UNIQUE(class_id, date)
);
CREATE TABLE IF NOT EXISTS attendance(
  session_id BIGINT NOT NULL REFERENCES attendance_sessions(id) ON DELETE CASCADE,
  student_id BIGINT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK(status IN ('present','absent','late','leave')),
  PRIMARY KEY(session_id, student_id)
);
CREATE TABLE IF NOT EXISTS messages(
  id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
  sender_role TEXT NOT NULL CHECK(sender_role IN ('admin','teacher','student')),
  sender_id BIGINT NOT NULL,
  sender_name TEXT NOT NULL,
  recipient_role TEXT NOT NULL CHECK(recipient_role IN ('admin','teacher','student')),
  recipient_id BIGINT NOT NULL,
  recipient_name TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_att_student ON attendance(student_id);
CREATE INDEX IF NOT EXISTS idx_sess_date ON attendance_sessions(date);
CREATE INDEX IF NOT EXISTS idx_teacher_classes_class ON teacher_classes(class_id, teacher_id);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_role, sender_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_recipient ON messages(recipient_role, recipient_id, id);
"""


class DatabaseConnection:
    def __init__(self, connection, is_postgres, pool_context=None):
        self.connection = connection
        self.is_postgres = is_postgres
        self.pool_context = pool_context

    def execute(self, sql, params=()):
        if self.is_postgres:
            sql = sql.replace("?", "%s")
        return self.connection.execute(sql, params)

    def executemany(self, sql, params):
        if self.is_postgres:
            sql = sql.replace("?", "%s")
            with self.connection.cursor() as cursor:
                cursor.executemany(sql, params)
            return
        return self.connection.executemany(sql, params)

    def executescript(self, sql):
        return self.connection.executescript(sql)

    def commit(self):
        return self.connection.commit()

    def rollback(self):
        return self.connection.rollback()

    def close(self, error=None):
        if self.pool_context is not None:
            self.pool_context.__exit__(
                type(error) if error else None,
                error,
                error.__traceback__ if error else None,
            )
            return
        return self.connection.close()


def postgres_pool():
    global POSTGRES_POOL
    if POSTGRES_POOL is None:
        with POSTGRES_POOL_LOCK:
            if POSTGRES_POOL is None:
                POSTGRES_POOL = ConnectionPool(
                    conninfo=DATABASE_URL,
                    min_size=1,
                    max_size=4,
                    timeout=10,
                    kwargs={"row_factory": dict_row, "connect_timeout": 10},
                    open=False,
                )
                POSTGRES_POOL.open(wait=False)
    return POSTGRES_POOL


def db():
    if "db" not in g:
        if DATABASE_URL:
            pool_context = postgres_pool().connection(timeout=10)
            connection = pool_context.__enter__()
            g.db = DatabaseConnection(connection, True, pool_context)
        else:
            connection = sqlite3.connect(DB_PATH, timeout=15)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            g.db = DatabaseConnection(connection, False)
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close(_)


def init_db():
    if DATABASE_URL:
        connection = psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10)
        conn = DatabaseConnection(connection, True)
    else:
        connection = sqlite3.connect(DB_PATH)
        connection.execute("PRAGMA journal_mode = WAL")
        conn = DatabaseConnection(connection, False)
    try:
        if conn.is_postgres:
            for statement in POSTGRES_SCHEMA.split(";"):
                if statement.strip():
                    conn.execute(statement)
        else:
            conn.executescript(SCHEMA)
        migrate_student_details(conn)
        migrate_attendance_status(conn)
        conn.commit()
    finally:
        conn.close()


def migrate_student_details(conn):
    columns = ("father_name", "mother_name", "occupation")
    if conn.is_postgres:
        for column in columns:
            conn.execute(
                f"ALTER TABLE students ADD COLUMN IF NOT EXISTS {column} TEXT NOT NULL DEFAULT ''"
            )
        return

    existing = {row[1] for row in conn.execute("PRAGMA table_info(students)").fetchall()}
    for column in columns:
        if column not in existing:
            conn.execute(f"ALTER TABLE students ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")


def migrate_attendance_status(conn):
    if conn.is_postgres:
        constraint = conn.execute(
            "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid='attendance'::regclass AND conname='attendance_status_check'"
        ).fetchone()
        if not constraint or "leave" not in constraint["definition"].lower():
            conn.execute("ALTER TABLE attendance DROP CONSTRAINT IF EXISTS attendance_status_check")
            conn.execute(
                "ALTER TABLE attendance ADD CONSTRAINT attendance_status_check "
                "CHECK(status IN ('present','absent','late','leave'))"
            )
        return

    table = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='attendance'"
    ).fetchone()
    if table and "'leave'" not in table[0].lower():
        conn.execute(
            "CREATE TABLE attendance_new("
            "session_id INTEGER NOT NULL REFERENCES attendance_sessions(id) ON DELETE CASCADE,"
            "student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,"
            "status TEXT NOT NULL CHECK(status IN ('present','absent','late','leave')),"
            "PRIMARY KEY(session_id, student_id))"
        )
        conn.execute(
            "INSERT INTO attendance_new(session_id,student_id,status) "
            "SELECT session_id,student_id,status FROM attendance"
        )
        conn.execute("DROP TABLE attendance")
        conn.execute("ALTER TABLE attendance_new RENAME TO attendance")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_att_student ON attendance(student_id)")


# --------------------------------------------------------------------------- helpers
class ApiError(Exception):
    def __init__(self, message, status=400):
        self.message, self.status = message, status


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError("Invalid request.")
    return data


def verify_admin_password(data):
    password = data.get("admin_password")
    if not isinstance(password, str) or not hmac.compare_digest(
        password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")
    ):
        raise ApiError("Admin password is incorrect.", 403)


def text(data, key, label, required=True, max_len=80, pattern=None, rule=None):
    val = str(data.get(key, "") or "").strip()
    if required and not val:
        raise ApiError(f"{label} is required.")
    if len(val) > max_len:
        raise ApiError(f"{label} is too long.")
    if val and pattern and not re.fullmatch(pattern, val):
        raise ApiError(rule or f"{label} has invalid characters.")
    return val


def positive_int(value, label, maximum=None):
    if isinstance(value, bool):
        raise ApiError(f"{label} must be a positive number.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ApiError(f"{label} must be a positive number.")
    if number < 1 or (maximum is not None and number > maximum):
        raise ApiError(f"{label} is out of range.")
    return number


def class_id_list(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ApiError("Choose valid classes.")
    ids = [positive_int(item, "Class") for item in value]
    if len(ids) != len(set(ids)):
        raise ApiError("A class can only be selected once.")
    if ids:
        placeholders = ",".join("?" for _ in ids)
        found = db().execute(
            f"SELECT id FROM classes WHERE id IN ({placeholders})", tuple(ids)
        ).fetchall()
        if {row["id"] for row in found} != set(ids):
            raise ApiError("Choose valid classes.")
    return ids


def replace_teacher_classes(teacher_id, class_ids):
    conn = db()
    conn.execute("DELETE FROM teacher_classes WHERE teacher_id=?", (teacher_id,))
    conn.executemany(
        "INSERT INTO teacher_classes(teacher_id,class_id) VALUES(?,?)",
        [(teacher_id, class_id) for class_id in class_ids],
    )


def parse_date(value, label="Date"):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        raise ApiError(f"{label} must be a valid date.")


def dob_password(dob_iso):
    d = parse_date(dob_iso, "Date of birth")
    return d.strftime("%d%m%Y")


def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if session.get("role") not in roles:
                raise ApiError("Please sign in to continue.", 401 if "role" not in session else 403)
            return fn(*a, **kw)
        return wrapper
    return deco


def require_teacher_class_access(class_id):
    if session.get("role") == "teacher" and not db().execute(
        "SELECT 1 FROM teacher_classes WHERE teacher_id=? AND class_id=?",
        (session["uid"], class_id),
    ).fetchone():
        raise ApiError("You can only access classes assigned to your account.", 403)


def app_today():
    return datetime.now(APP_TIMEZONE).date()


def summarize(p, a, l, leave=0):
    attendance_days = p + a + l
    total = attendance_days + leave
    pct = round((p + l) * 100 / attendance_days, 1) if attendance_days else None
    return {
        "present": p, "absent": a, "late": l, "leave": leave,
        "total": total, "attendance_days": attendance_days, "percent": pct,
    }


# --------------------------------------------------------------------------- security
@app.before_request
def csrf_guard():
    # Cookies are SameSite=Strict; this header check adds a second layer against CSRF.
    if request.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("X-Requested-With") != "fetch":
            raise ApiError("Request blocked.", 403)


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "font-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
    )
    if request.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.errorhandler(ApiError)
def api_error(e):
    return jsonify(error=e.message), e.status


@app.errorhandler(HTTPException)
def http_error(e):
    msg = "Page not found." if e.code == 404 else (e.description or "Request failed.")
    return jsonify(error=msg), e.code


@app.errorhandler(sqlite3.IntegrityError)
def integrity_error(e):
    log.info("Integrity error: %s", e)
    return jsonify(error="That record conflicts with existing data (duplicate ID or still in use)."), 409


app.register_error_handler(psycopg.IntegrityError, integrity_error)


@app.errorhandler(Exception)
def unexpected(e):
    log.exception("Unexpected error")
    return jsonify(error="Something went wrong on the server. Please try again."), 500


FAILS = {}  # ip -> [failed_count, locked_until]


def login_guard():
    rec = FAILS.get(request.remote_addr)
    if rec and rec[1] > time.time():
        raise ApiError("Too many wrong attempts. Please wait 5 minutes and try again.", 429)


def login_failed():
    rec = FAILS.setdefault(request.remote_addr, [0, 0])
    rec[0] += 1
    if rec[0] >= 5:
        rec[0], rec[1] = 0, time.time() + 300
    raise ApiError("Wrong ID or password. Please check and try again.", 401)


# --------------------------------------------------------------------------- pages & auth
@app.get("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.get("/app.js")
def javascript():
    return send_from_directory(BASE_DIR, "app.js")


@app.get("/style.css")
def stylesheet():
    return send_from_directory(BASE_DIR, "style.css")


@app.get("/logo.png")
def logo():
    return send_from_directory(BASE_DIR, "madrasa-logo.png")


@app.get("/manifest.webmanifest")
def web_manifest():
    return send_from_directory(BASE_DIR, "manifest.webmanifest")


@app.get("/sw.js")
def service_worker():
    return send_from_directory(BASE_DIR, "sw.js", mimetype="application/javascript")


@app.get("/app-icon-192.png")
def app_icon_192():
    return send_from_directory(BASE_DIR, "app-icon-192.png")


@app.get("/app-icon-512.png")
def app_icon_512():
    return send_from_directory(BASE_DIR, "app-icon-512.png")


@app.get("/api/config")
def config():
    return jsonify(name=INSTITUTION)


@app.post("/api/login")
def login():
    login_guard()
    d = body()
    role = d.get("role")
    user = str(d.get("username", "")).strip()[:80]
    pw = str(d.get("password", ""))[:100]
    info = None

    if role == "admin":
        if hmac.compare_digest(pw.encode(), ADMIN_PASSWORD.encode()):
            info = {"role": "admin", "id": 0, "name": "Administrator"}
    elif role == "teacher":
        row = db().execute("SELECT * FROM teachers WHERE lower(username)=lower(?)", (user,)).fetchone()
        if row and check_password_hash(row["pw_hash"], pw):
            info = {"role": "teacher", "id": row["id"], "name": row["name"]}
    elif role == "student":
        digits = re.sub(r"\D", "", pw)
        try:
            student_dob = datetime.strptime(digits, "%d%m%Y").date().isoformat()
        except ValueError:
            login_failed()
        rows = db().execute(
            "SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id "
            "WHERE lower(s.name)=lower(?) AND s.dob=? LIMIT 2",
            (user, student_dob)).fetchall()
        if len(rows) == 1 and check_password_hash(rows[0]["pw_hash"], digits):
            row = rows[0]
            info = {"role": "student", "id": row["id"], "name": row["name"],
                    "class_name": row["class_name"], "admission_no": row["admission_no"]}
    else:
        raise ApiError("Choose a sign-in type.")

    if not info:
        login_failed()
    FAILS.pop(request.remote_addr, None)
    session.clear()
    session.permanent = True
    session["role"], session["uid"], session["name"] = info["role"], info["id"], info["name"]
    return jsonify(user=info)


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    role = session.get("role")
    if not role:
        return jsonify(user=None)
    info = {"role": role, "id": session["uid"], "name": session["name"]}
    if role == "student":
        row = db().execute(
            "SELECT s.admission_no, c.name AS class_name FROM students s JOIN classes c ON c.id=s.class_id "
            "WHERE s.id=?", (session["uid"],)).fetchone()
        if not row:  # student was removed
            session.clear()
            return jsonify(user=None)
        info.update(class_name=row["class_name"], admission_no=row["admission_no"])
    elif role == "teacher":
        if not db().execute("SELECT 1 FROM teachers WHERE id=?", (session["uid"],)).fetchone():
            session.clear()
            return jsonify(user=None)
    return jsonify(user=info)


# --------------------------------------------------------------------------- classes
@app.get("/api/classes")
@role_required("admin", "teacher")
def list_classes():
    if session["role"] == "teacher":
        rows = db().execute(
            "SELECT c.id, c.name, COUNT(s.id) AS students FROM classes c "
            "JOIN teacher_classes tc ON tc.class_id=c.id "
            "LEFT JOIN students s ON s.class_id=c.id "
            "WHERE tc.teacher_id=? GROUP BY c.id ORDER BY c.name",
            (session["uid"],),
        ).fetchall()
    else:
        rows = db().execute(
            "SELECT c.id, c.name, COUNT(s.id) AS students FROM classes c "
            "LEFT JOIN students s ON s.class_id=c.id GROUP BY c.id ORDER BY c.name"
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/api/classes")
@role_required("admin")
def add_class():
    name = text(body(), "name", "Class name", max_len=40)
    cur = db().execute("INSERT INTO classes(name) VALUES(?) RETURNING id", (name,))
    class_id = cur.fetchone()["id"]
    db().commit()
    return jsonify(id=class_id), 201


@app.delete("/api/classes/<int:cid>")
@role_required("admin")
def delete_class(cid):
    if db().execute("SELECT 1 FROM students WHERE class_id=?", (cid,)).fetchone():
        raise ApiError("Move or remove the students in this class first.", 409)
    db().execute("DELETE FROM classes WHERE id=?", (cid,))
    db().commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------------- students
def student_fields(d):
    dob = parse_date(d.get("dob"), "Date of birth")
    if not (date(1950, 1, 1) <= dob <= app_today()):
        raise ApiError("Date of birth looks wrong.")
    class_id = positive_int(d.get("class_id"), "Class")
    if not db().execute("SELECT 1 FROM classes WHERE id=?", (class_id,)).fetchone():
        raise ApiError("Choose a class.")
    roll = d.get("roll_no")
    roll = positive_int(roll, "Roll number", maximum=99999) if str(roll or "").strip() else None
    return {
        "admission_no": text(d, "admission_no", "Admission number", max_len=30, pattern=r"[A-Za-z0-9_./-]+"),
        "name": text(d, "name", "Student name", max_len=80),
        "dob": dob.isoformat(),
        "father_name": text(d, "father_name", "Father name", required=False, max_len=80),
        "mother_name": text(d, "mother_name", "Mother name", required=False, max_len=80),
        "occupation": text(d, "occupation", "Occupation", required=False, max_len=80),
        "class_id": class_id,
        "roll_no": roll,
        "guardian_phone": text(d, "guardian_phone", "Phone", required=False, max_len=20, pattern=r"[0-9+\-\s]+"),
    }


def ensure_student_login_unique(name, dob, exclude_id=None):
    sql = "SELECT 1 FROM students WHERE lower(name)=lower(?) AND dob=?"
    params = [name, dob]
    if exclude_id is not None:
        sql += " AND id<>?"
        params.append(exclude_id)
    if db().execute(sql + " LIMIT 1", tuple(params)).fetchone():
        raise ApiError(
            "Another student already has this name and date of birth; student sign-in must be unique.",
            409,
        )


@app.get("/api/students")
@role_required("admin")
def list_students():
    cid = request.args.get("class_id", type=int)
    sql = (
        "SELECT s.id, s.admission_no, s.name, s.dob, s.father_name, s.mother_name, s.occupation, "
        "s.class_id, s.roll_no, s.guardian_phone, c.name AS class_name "
        "FROM students s JOIN classes c ON c.id=s.class_id"
    )
    filters, args = [], []
    if cid:
        filters.append("s.class_id=?")
        args.append(cid)
    paginated = "page" in request.args or "limit" in request.args
    if paginated:
        page = request.args.get("page", default=1, type=int)
        page_size = request.args.get("limit", default=50, type=int)
        if page < 1 or page_size < 1 or page_size > 100:
            raise ApiError("Invalid student page.")
        search = request.args.get("search", "").strip().lower()[:80]
        if search:
            pattern = f"%{search}%"
            filters.append(
                "(lower(s.name) LIKE ? OR lower(s.admission_no) LIKE ? "
                "OR lower(s.father_name) LIKE ? OR lower(s.mother_name) LIKE ? "
                "OR lower(s.occupation) LIKE ?)"
            )
            args.extend((pattern,) * 5)
        where = " WHERE " + " AND ".join(filters) if filters else ""
        total = db().execute(
            "SELECT COUNT(*) AS total FROM students s" + where,
            tuple(args),
        ).fetchone()["total"]
        rows = db().execute(
            sql + where + " ORDER BY c.name, s.roll_no, s.name, s.id LIMIT ? OFFSET ?",
            tuple(args + [page_size, (page - 1) * page_size]),
        ).fetchall()
        return jsonify(items=[dict(row) for row in rows], total=total, page=page, page_size=page_size)
    where = " WHERE " + " AND ".join(filters) if filters else ""
    rows = db().execute(
        sql + where + " ORDER BY c.name, s.roll_no, s.name, s.id",
        tuple(args),
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/api/students")
@role_required("admin")
def add_student():
    f = student_fields(body())
    ensure_student_login_unique(f["name"], f["dob"])
    db().execute(
        "INSERT INTO students(admission_no,name,dob,father_name,mother_name,occupation,class_id,roll_no,guardian_phone,pw_hash) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (f["admission_no"], f["name"], f["dob"], f["father_name"], f["mother_name"], f["occupation"],
         f["class_id"], f["roll_no"], f["guardian_phone"],
         generate_password_hash(dob_password(f["dob"]))))
    db().commit()
    return jsonify(ok=True), 201


@app.put("/api/students/<int:sid>")
@role_required("admin")
def edit_student(sid):
    data = body()
    f = student_fields(data)
    existing = db().execute(
        "SELECT father_name,mother_name,occupation FROM students WHERE id=?", (sid,)
    ).fetchone()
    if not existing:
        raise ApiError("Student not found.", 404)
    for column in ("father_name", "mother_name", "occupation"):
        if column not in data:
            f[column] = existing[column]
    ensure_student_login_unique(f["name"], f["dob"], sid)
    cur = db().execute(
        "UPDATE students SET admission_no=?,name=?,dob=?,father_name=?,mother_name=?,occupation=?,"
        "class_id=?,roll_no=?,guardian_phone=?,pw_hash=? WHERE id=?",
        (f["admission_no"], f["name"], f["dob"], f["father_name"], f["mother_name"], f["occupation"],
         f["class_id"], f["roll_no"], f["guardian_phone"],
         generate_password_hash(dob_password(f["dob"])), sid))
    if cur.rowcount == 0:
        raise ApiError("Student not found.", 404)
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/students/<int:sid>")
@role_required("admin")
def delete_student(sid):
    verify_admin_password(body())
    db().execute("DELETE FROM students WHERE id=?", (sid,))
    db().commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------------- teachers
def teacher_fields(d, password_required):
    pw = str(d.get("password", "") or "")
    if (password_required or pw) and len(pw) < 6:
        raise ApiError("Password must be at least 6 characters.")
    if len(pw) > 100:
        raise ApiError("Password is too long.")
    return {
        "username": text(d, "username", "Teacher ID", max_len=30, pattern=r"[A-Za-z0-9_.-]{3,30}",
                         rule="Teacher ID must be 3-30 letters, numbers, dot, dash or underscore."),
        "name": text(d, "name", "Teacher name", max_len=80),
        "phone": text(d, "phone", "Phone", required=False, max_len=20, pattern=r"[0-9+\-\s]+"),
        "password": pw,
        "class_ids": class_id_list(d.get("class_ids", [])),
    }


@app.get("/api/teachers")
@role_required("admin")
def list_teachers():
    rows = db().execute(
        "SELECT t.id, t.username, t.name, t.phone, c.id AS class_id, c.name AS class_name "
        "FROM teachers t LEFT JOIN teacher_classes tc ON tc.teacher_id=t.id "
        "LEFT JOIN classes c ON c.id=tc.class_id ORDER BY t.name, c.name"
    ).fetchall()
    teachers = {}
    for row in rows:
        teacher = teachers.setdefault(row["id"], {
            "id": row["id"], "username": row["username"], "name": row["name"],
            "phone": row["phone"], "class_ids": [], "classes": [],
        })
        if row["class_id"] is not None:
            teacher["class_ids"].append(row["class_id"])
            teacher["classes"].append(row["class_name"])
    return jsonify(list(teachers.values()))


@app.post("/api/teachers")
@role_required("admin")
def add_teacher():
    f = teacher_fields(body(), True)
    conn = db()
    try:
        teacher_id = conn.execute(
            "INSERT INTO teachers(username,name,phone,pw_hash) VALUES(?,?,?,?) RETURNING id",
            (f["username"], f["name"], f["phone"], generate_password_hash(f["password"])),
        ).fetchone()["id"]
        replace_teacher_classes(teacher_id, f["class_ids"])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return jsonify(ok=True), 201


@app.put("/api/teachers/<int:tid>")
@role_required("admin")
def edit_teacher(tid):
    f = teacher_fields(body(), False)
    cur = db().execute("UPDATE teachers SET username=?, name=?, phone=? WHERE id=?",
                       (f["username"], f["name"], f["phone"], tid))
    if cur.rowcount == 0:
        raise ApiError("Teacher not found.", 404)
    if f["password"]:
        db().execute("UPDATE teachers SET pw_hash=? WHERE id=?", (generate_password_hash(f["password"]), tid))
    replace_teacher_classes(tid, f["class_ids"])
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/teachers/<int:tid>")
@role_required("admin")
def delete_teacher(tid):
    verify_admin_password(body())
    db().execute("DELETE FROM teachers WHERE id=?", (tid,))
    db().commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------------- messages
@app.get("/api/messages")
@role_required("admin", "teacher", "student")
def list_messages():
    role, uid = session["role"], session["uid"]
    sql = "SELECT id, sender_role, sender_id, sender_name, recipient_role, recipient_id, recipient_name, body, created_at FROM messages"
    args = []
    if role == "teacher":
        sql += (
            " WHERE ((sender_role='teacher' AND sender_id=?) "
            "OR (recipient_role='teacher' AND recipient_id IN (?,0)) "
            "OR (recipient_role='student' AND recipient_id=0))"
        )
        args.extend((uid, uid))
    elif role == "student":
        sql += (
            " WHERE ((sender_role='student' AND sender_id=?) "
            "OR (recipient_role='student' AND recipient_id IN (?,0)))"
        )
        args.extend((uid, uid))
    before = request.args.get("before", type=int)
    if before is not None:
        if before < 1:
            raise ApiError("Invalid message cursor.")
        sql += " AND id<?" if role != "admin" else " WHERE id<?"
        args.append(before)
    sql += " ORDER BY id DESC LIMIT 50"
    rows = db().execute(sql, tuple(args)).fetchall()
    return jsonify(items=[dict(row) for row in rows], has_more=len(rows) == 50)


@app.post("/api/messages")
@role_required("admin", "teacher")
def send_message():
    d = body()
    role = session["role"]
    audience = d.get("audience")
    if role == "admin" and (
        not isinstance(audience, str) or audience not in {"student", "teacher"}
    ):
        raise ApiError("Choose whether to post to all students or all teachers.")
    if role == "teacher" and audience != "student":
        raise ApiError("Teachers can post announcements to all students only.", 403)
    message = str(d.get("body", "") or "").strip()
    if not message:
        raise ApiError("Message cannot be empty.")
    if len(message) > 2000:
        raise ApiError("Message is too long (maximum 2,000 characters).")

    uid = session["uid"]
    audience_name = "All students" if audience == "student" else "All teachers"
    cursor = db().execute(
        "INSERT INTO messages(sender_role,sender_id,sender_name,recipient_role,recipient_id,recipient_name,body,created_at) "
        "VALUES(?,?,?,?,?,?,?,?) RETURNING id",
        (role, uid, session["name"], audience, 0, audience_name,
         message, datetime.now(APP_TIMEZONE).isoformat(timespec="seconds")),
    )
    message_id = cursor.fetchone()["id"]
    db().commit()
    return jsonify(id=message_id), 201


@app.delete("/api/messages/<int:message_id>")
@role_required("admin")
def delete_message(message_id):
    cursor = db().execute("DELETE FROM messages WHERE id=?", (message_id,))
    if cursor.rowcount == 0:
        raise ApiError("Message not found.", 404)
    db().commit()
    return jsonify(ok=True)


# --------------------------------------------------------------------------- attendance
@app.get("/api/attendance")
@role_required("admin", "teacher")
def get_attendance():
    cid = request.args.get("class_id", type=int)
    if not cid:
        raise ApiError("Choose a class.")
    selected_day = parse_date(request.args.get("date"))
    require_teacher_class_access(cid)
    students = db().execute(
        "SELECT id, admission_no, name, roll_no FROM students WHERE class_id=? ORDER BY roll_no, name",
        (cid,)).fetchall()
    sess = db().execute(
        "SELECT * FROM attendance_sessions WHERE class_id=? AND date=?",
        (cid, selected_day.isoformat()),
    ).fetchone()
    marks = {}
    if sess:
        marks = {r["student_id"]: r["status"] for r in
                 db().execute("SELECT student_id, status FROM attendance WHERE session_id=?", (sess["id"],))}
    manual_lock = bool(sess and sess["marked_by"].startswith("Admin (manual"))
    day_closed = selected_day < app_today()
    return jsonify(
        students=[{**dict(s), "status": marks.get(s["id"])} for s in students],
        locked=day_closed or manual_lock,
        locked_reason="day_closed" if day_closed else "admin_manual" if manual_lock else None,
        marked_by=sess["marked_by"] if sess else None,
    )


@app.post("/api/attendance/lock")
@role_required("admin")
def lock_today_attendance():
    d = body()
    class_id = positive_int(d.get("class_id"), "Class")
    status = d.get("status", "absent")
    if status not in ("absent", "leave"):
        raise ApiError("Choose either absent or leave when locking attendance.")
    today = app_today()
    requested_day = parse_date(d.get("date") or today.isoformat())
    if requested_day != today:
        raise ApiError("Only today's attendance can be manually locked.")
    students = db().execute(
        "SELECT id FROM students WHERE class_id=?", (class_id,)
    ).fetchall()
    if not students:
        raise ApiError("This class has no students.")
    existing = db().execute(
        "SELECT id, marked_by FROM attendance_sessions WHERE class_id=? AND date=?",
        (class_id, today.isoformat()),
    ).fetchone()
    if existing and existing["marked_by"].startswith("Admin (manual"):
        raise ApiError("Today's attendance is already manually locked.", 409)

    conn = db()
    try:
        marked_by = "Admin (manual leave)" if status == "leave" else "Admin (manual lock)"
        locked_at = datetime.now(APP_TIMEZONE).isoformat(timespec="seconds")
        if existing:
            session_id = existing["id"]
            conn.execute(
                "UPDATE attendance_sessions SET marked_by=?, locked_at=? WHERE id=?",
                (marked_by, locked_at, session_id),
            )
            conn.execute("DELETE FROM attendance WHERE session_id=?", (session_id,))
        else:
            session_id = conn.execute(
                "INSERT INTO attendance_sessions(class_id,date,marked_by,locked_at) "
                "VALUES(?,?,?,?) RETURNING id",
                (class_id, today.isoformat(), marked_by, locked_at),
            ).fetchone()["id"]
        conn.executemany(
            "INSERT INTO attendance(session_id,student_id,status) VALUES(?,?,?)",
            [(session_id, row["id"], status) for row in students],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    result_key = "marked_leave" if status == "leave" else "marked_absent"
    return jsonify(ok=True, locked=True, **{result_key: len(students)})


@app.post("/api/attendance")
@role_required("admin", "teacher")
def save_attendance():
    d = body()
    cid = positive_int(d.get("class_id"), "Class")
    day = parse_date(d.get("date"))
    today = app_today()
    is_admin = session["role"] == "admin"
    if not is_admin:
        require_teacher_class_access(cid)
        if day < today:
            raise ApiError("Attendance for a previous day is closed.", 409)
    if day > today:
        raise ApiError("You cannot mark attendance for a future date.")
    class_students = {r["id"] for r in db().execute("SELECT id FROM students WHERE class_id=?", (cid,))}
    if not class_students:
        raise ApiError("This class has no students.")
    records = d.get("records")
    if not isinstance(records, list):
        raise ApiError("Invalid attendance data.")
    marks = {}
    for r in records:
        if not isinstance(r, dict):
            raise ApiError("Invalid attendance data.")
        sid, st = r.get("student_id"), r.get("status")
        if (isinstance(sid, bool) or not isinstance(sid, int) or sid not in class_students
                or st not in STATUSES or (st == "leave" and session["role"] != "admin")):
            raise ApiError("Invalid attendance record.")
        if sid in marks:
            raise ApiError("Duplicate attendance record.")
        marks[sid] = st
    for sid in class_students:  # anyone missing is treated as absent
        marks.setdefault(sid, "absent")

    sess = db().execute(
        "SELECT id, marked_by FROM attendance_sessions WHERE class_id=? AND date=?",
        (cid, day.isoformat()),
    ).fetchone()
    manual_lock = bool(sess and sess["marked_by"].startswith("Admin (manual"))
    if manual_lock and not is_admin:
        raise ApiError("This attendance is manually locked by the admin.", 409)

    who = "Admin (manual lock)" if manual_lock else ("Admin" if is_admin else session["name"])
    now = datetime.now(APP_TIMEZONE).isoformat(timespec="seconds")
    conn = db()
    try:
        if sess:
            sid_ = sess["id"]
            conn.execute("UPDATE attendance_sessions SET marked_by=?, locked_at=? WHERE id=?", (who, now, sid_))
            conn.execute("DELETE FROM attendance WHERE session_id=?", (sid_,))
        else:
            sid_ = conn.execute(
                "INSERT INTO attendance_sessions(class_id,date,marked_by,locked_at) VALUES(?,?,?,?) RETURNING id",
                (cid, day.isoformat(), who, now)).fetchone()["id"]
        conn.executemany("INSERT INTO attendance(session_id,student_id,status) VALUES(?,?,?)",
                         [(sid_, k, v) for k, v in marks.items()])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return jsonify(ok=True)


# --------------------------------------------------------------------------- reports & stats
@app.get("/api/report")
@role_required("admin", "student")
def report():
    sid = session["uid"] if session["role"] == "student" else request.args.get("student_id", type=int)
    st = db().execute("SELECT s.name, s.admission_no, c.name AS class_name FROM students s "
                      "JOIN classes c ON c.id=s.class_id WHERE s.id=?", (sid,)).fetchone()
    if not st:
        raise ApiError("Student not found.", 404)
    today = app_today()
    year = request.args.get("year", type=int) or today.year
    month = request.args.get("month", type=int) or today.month
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise ApiError("Invalid month or year.")
    rows = db().execute(
        "SELECT s.date, a.status FROM attendance a JOIN attendance_sessions s ON s.id=a.session_id "
        "WHERE a.student_id=? AND s.date LIKE ? ORDER BY s.date", (sid, f"{year:04d}-%")).fetchall()

    per_month = {m: {"present": 0, "absent": 0, "late": 0, "leave": 0} for m in range(1, 13)}
    days = []
    for r in rows:
        m = int(r["date"][5:7])
        per_month[m][r["status"]] += 1
        if m == month:
            days.append({"date": r["date"], "status": r["status"]})
    yearly = [{"month": m, **summarize(v["present"], v["absent"], v["late"], v["leave"])}
              for m, v in per_month.items()]
    mm = per_month[month]
    y = [sum(per_month[m][k] for m in per_month) for k in ("present", "absent", "late", "leave")]
    return jsonify(student=dict(st), year=year, month=month, days=days,
                   month_summary=summarize(mm["present"], mm["absent"], mm["late"], mm["leave"]),
                   year_summary=summarize(*y), yearly=yearly,
                   days_in_month=monthrange(year, month)[1])


@app.get("/api/stats")
@role_required("admin")
def stats():
    day = parse_date(request.args.get("date") or app_today().isoformat()).isoformat()
    c = db()
    totals = c.execute(
        "SELECT (SELECT COUNT(*) FROM students) AS students, "
        "(SELECT COUNT(*) FROM teachers) AS teachers, "
        "(SELECT COUNT(*) FROM classes) AS classes"
    ).fetchone()
    today = c.execute(
        "SELECT c.name, s.marked_by, "
        "COALESCE(SUM(CASE WHEN a.status='present' THEN 1 ELSE 0 END),0) AS present, "
        "COALESCE(SUM(CASE WHEN a.status='late' THEN 1 ELSE 0 END),0) AS late, "
        "COALESCE(SUM(CASE WHEN a.status='absent' THEN 1 ELSE 0 END),0) AS absent, "
        "COALESCE(SUM(CASE WHEN a.status='leave' THEN 1 ELSE 0 END),0) AS leave "
        "FROM classes c "
        "LEFT JOIN attendance_sessions s ON s.class_id=c.id AND s.date=? "
        "LEFT JOIN attendance a ON a.session_id=s.id "
        "GROUP BY c.id, c.name, s.id, s.marked_by ORDER BY c.name",
        (day,),
    ).fetchall()
    return jsonify(**dict(totals), today=[dict(row) for row in today])


init_db()

if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    try:
        from waitress import serve
        log.info("Running on http://localhost:%s (press Ctrl+C to stop)", port)
        serve(app, host="0.0.0.0", port=port, threads=8)
    except ImportError:
        app.run(host="0.0.0.0", port=port)
