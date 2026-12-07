import gzip
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests
from requests.adapters import HTTPAdapter
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from pywebpush import webpush, WebPushException
except ImportError:
    webpush = None
    WebPushException = Exception

# Load local .env values for direct server startup.
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env_path):
    with open(_env_path, encoding="utf-8") as _env_file:
        for _line in _env_file:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _value = _line.split("=", 1)
                os.environ.setdefault(_key.strip(), _value.strip())

app = Flask(__name__)
_env_secret_key = os.environ.get("SECRET_KEY", "").strip()
if not _env_secret_key and os.environ.get("RENDER"):
    logging.warning(
        "SECRET_KEY is not set in Render Environment Variables! "
        "Set a fixed SECRET_KEY in Render Dashboard -> Environment so parent/staff sessions survive restarts."
    )
app.secret_key = _env_secret_key or secrets.token_hex(32)
app.permanent_session_lifetime = timedelta(days=180)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = bool(
    os.environ.get("RENDER") or os.environ.get("HTTPS_ONLY")
)

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "").strip()
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
_raw_vapid_email = os.environ.get("VAPID_EMAIL", "mailto:admin@pearlacademy.local").strip()
if (
    _raw_vapid_email
    and "@" in _raw_vapid_email
    and not _raw_vapid_email.startswith(("mailto:", "https://", "http://"))
):
    _raw_vapid_email = f"mailto:{_raw_vapid_email}"
VAPID_EMAIL = _raw_vapid_email

PKT_TZ = timezone(timedelta(hours=5))

CLASS_LEVELS = (
    "Nursery",
    "Prep",
    *(f"Class {level}" for level in range(1, 9)),
    "Pre-9th",
    "Class 9",
    "Class 10",
    "1st Year",
    "2nd Year",
)
DEFAULT_HALLS = ["Primary", "Middle", "High"]
OVERDUE_MODE_ENABLED = False


def default_room_for_class(class_level: str) -> str:
    """Smart default room mapping for Pearl Academy (Admin can always override)."""
    cls = (class_level or "").strip()
    if cls in ("Nursery", "Prep", "Class 1", "Class 2", "Class 3", "Class 4", "Class 5"):
        return "Primary"
    if cls in ("Class 6", "Class 7", "Class 8"):
        return "Middle"
    if cls in ("Pre-9th", "Class 9", "Class 10", "1st Year", "2nd Year"):
        return "High"
    return "Primary"


def pkt_now():
    return datetime.now(PKT_TZ)


def pkt_today():
    return pkt_now().date()


def format_ordinal_day(day) -> str:
    n = int(day or 5)
    if 11 <= (n % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def get_headers():
    """Return Supabase auth headers with return=representation preference."""
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }


# Persistent HTTP session for Supabase connection reuse
_http_session = requests.Session()
_http_adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20)
_http_session.mount("https://", _http_adapter)
_http_session.mount("http://", _http_adapter)


def _sb_get(url, **kwargs):
    if app.config.get("TESTING"):
        return requests.get(url, **kwargs)
    kwargs.setdefault("timeout", 15)
    return _http_session.get(url, **kwargs)


# Short-lived in-memory TTL cache for rarely changing Supabase reads
_ttl_cache = {}
_ttl_cache_lock = threading.Lock()


def _cache_get(key):
    if app.config.get("TESTING"):
        return None
    with _ttl_cache_lock:
        entry = _ttl_cache.get(key)
        if entry and entry[1] > time.time():
            return entry[0]
        return None


def _cache_set(key, value, ttl_seconds=60):
    if app.config.get("TESTING"):
        return
    with _ttl_cache_lock:
        _ttl_cache[key] = (value, time.time() + ttl_seconds)


def _cache_invalidate(*keys):
    with _ttl_cache_lock:
        for k in keys:
            _ttl_cache.pop(k, None)


def get_cached_academy_settings(headers):
    cached = _cache_get("academy_settings")
    if cached is not None:
        return cached, True
    r_set = _sb_get(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=headers)
    if not r_set.ok:
        return None, False
    settings = r_set.json()[0] if r_set.json() else {"online_extra_fee": 0, "payment_methods": []}
    _cache_set("academy_settings", settings, ttl_seconds=120)
    return settings, True


@app.after_request
def optimize_response_headers_and_compression(response):
    """Add safe caching headers and gzip-compress HTML/JSON/CSS/JS responses."""
    path = request.path or ""
    if path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    elif path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "private, no-store")
        if request.method in ("POST", "PATCH", "DELETE") and response.status_code < 400:
            if path.startswith(
                (
                    "/api/students",
                    "/api/families",
                    "/api/admin/create-family-student",
                    "/api/halls",
                    "/api/teacher/edit-names",
                )
            ):
                _cache_invalidate("active_students_att")
    elif path != "/sw.js":
        response.headers.setdefault("Cache-Control", "private, no-cache, must-revalidate")

    if (
        not app.config.get("TESTING")
        and response.status_code == 200
        and not response.direct_passthrough
        and "Content-Encoding" not in response.headers
        and "gzip" in (request.headers.get("Accept-Encoding") or "").lower()
    ):
        ctype = (response.content_type or "").lower()
        if any(t in ctype for t in ("text/html", "application/json", "text/css", "javascript")):
            raw = response.get_data()
            if len(raw) >= 1024:
                compressed = gzip.compress(raw, compresslevel=5)
                response.set_data(compressed)
                response.headers["Content-Encoding"] = "gzip"
                response.headers["Content-Length"] = str(len(compressed))
                response.headers.add("Vary", "Accept-Encoding")
    return response


def generate_password() -> str:
    """Generate a readable 8-char password (e.g. K7M4-P9X2)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    part1 = "".join(secrets.choice(alphabet) for _ in range(4))
    part2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"{part1}-{part2}"


def _auth_enabled():
    if app.config.get("TESTING") and not app.config.get("ENFORCE_AUTH_IN_TESTS"):
        return False
    return bool(ADMIN_PASSWORD)


def _normalize_assigned_rooms(raw_rooms):
    """Return a clean list of unique room names, or ['ALL'] if 'ALL' is present."""
    if not isinstance(raw_rooms, list):
        return []
    cleaned = []
    seen = set()
    for r in raw_rooms:
        val = str(r or "").strip()
        if not val:
            continue
        if val.upper() == "ALL":
            return ["ALL"]
        if val.lower() not in seen:
            seen.add(val.lower())
            cleaned.append(val)
    return cleaned


def _fetch_teacher_by_id(teacher_id):
    """Fetch a teacher row from Supabase (with 10s TTL cache, invalidated on teacher edits)."""
    tid = str(teacher_id or "").strip()
    if not tid:
        return None
    cache_key = f"teacher:{tid}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    try:
        r = _sb_get(
            f"{SUPABASE_URL}/rest/v1/teachers",
            headers=get_headers(),
            params={"id": f"eq.{tid}", "select": "id,name,phone,assigned_rooms,is_active"},
        )
        if r.ok and r.json():
            row = r.json()[0]
            _cache_set(cache_key, row, ttl_seconds=10)
            return row
    except Exception:
        logging.exception("Failed fetching teacher %s", tid)
    return None


def _invalidate_teacher_cache(teacher_id=None):
    with _ttl_cache_lock:
        if teacher_id:
            _ttl_cache.pop(f"teacher:{teacher_id}", None)
        else:
            for k in [k for k in _ttl_cache if str(k).startswith("teacher:")]:
                _ttl_cache.pop(k, None)


def _get_teacher_allowed_rooms():
    """Return None for unrestricted access (Admin or teacher with 'ALL'), or a list of allowed room names."""
    if session.get("role") != "teacher":
        return None
    rooms = _normalize_assigned_rooms(session.get("assigned_rooms") or [])
    if "ALL" in rooms:
        return None
    return rooms


def _filter_rooms_for_teacher(rooms_list):
    allowed = _get_teacher_allowed_rooms()
    if allowed is None:
        return list(rooms_list)
    allowed_set = set(allowed)
    return [r for r in rooms_list if r in allowed_set]


def _verify_student_ids_in_allowed_rooms(student_ids, headers):
    """For teacher sessions, verify every student_id belongs to the teacher's assigned rooms.
    Returns None if OK, or a Flask (response, 403/502) tuple if denied.
    """
    allowed = _get_teacher_allowed_rooms()
    if allowed is None:
        return None
    sids = sorted({str(sid).strip() for sid in (student_ids or []) if str(sid).strip()})
    if not sids:
        return None
    r = _sb_get(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=headers,
        params={"id": f"in.({','.join(sids)})", "select": "id,hall_name"},
    )
    if not r.ok:
        return jsonify({"error": "Could not verify student room access."}), 502
    found = {row["id"]: (row.get("hall_name") or "Primary") for row in r.json()}
    allowed_set = set(allowed)
    for sid in sids:
        room = found.get(sid)
        if room is None or room not in allowed_set:
            return jsonify({"error": "Access denied: student is outside your assigned room(s)."}), 403
    return None


@app.before_request
def enforce_staff_auth():
    if not _auth_enabled():
        return None
    path = request.path
    if (
        path in ("/login", "/logout", "/parent", "/portal", "/sw.js", "/health")
        or path.startswith("/static/")
        or path.startswith("/api/parent/")
        or path.startswith("/api/student/")
    ):
        return None

    role = session.get("role")
    if role == "admin":
        return None

    teacher_allowed = (
        path == "/teacher"
        or (path == "/api/attendance" and request.method in ("GET", "POST"))
        or (path == "/api/attendance/hall-status" and request.method == "GET")
        or (path == "/api/attendance/history" and request.method == "GET")
        or (path == "/api/halls" and request.method == "GET")
        or (path == "/api/students" and request.method == "GET")
        or path == "/api/quizzes"
        or path.startswith("/api/quizzes/")
        or path.startswith("/api/teacher/")
    )
    if role == "teacher" and teacher_allowed:
        # Re-validate against live teachers DB record so deactivation or room changes take effect immediately
        tid = session.get("teacher_id")
        if tid:
            teacher = _fetch_teacher_by_id(tid)
            if not teacher or not teacher.get("is_active", True):
                session.clear()
                if path.startswith("/api/"):
                    return jsonify({"error": "Your teacher account is inactive. Please contact Admin."}), 401
                return redirect(url_for("staff_login", next=path, role="teacher"))
            session["teacher_name"] = teacher.get("name") or session.get("teacher_name") or "Teacher"
            session["assigned_rooms"] = _normalize_assigned_rooms(teacher.get("assigned_rooms") or [])
        return None

    if path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401

    desired_role = "teacher" if path == "/teacher" else "admin"
    return redirect(url_for("staff_login", next=path, role=desired_role))


def is_fee_overdue(family, invoice, today=None):
    """Keep overdue status disabled until the academy explicitly enables it."""
    if not OVERDUE_MODE_ENABLED:
        return False
    today = today or pkt_today()
    if today.strftime("%B %Y") != (invoice or {}).get("month_year"):
        return False
    if float((family or {}).get("custom_monthly_fee") or 0) <= 0:
        return False
    if (invoice or {}).get("status") == "PAID":
        return False
    due_day = int((family or {}).get("custom_due_day") or 10)
    return today.day > due_day


def family_billing_mode(family):
    students = [s for s in family.get("students", []) if s.get("is_active", True)]
    family_fee = float(family.get("custom_monthly_fee") or 0)
    student_fees = [float(s.get("custom_monthly_fee") or 0) for s in students]
    if students and all(fee > 0 for fee in student_fees) and abs(sum(student_fees) - family_fee) < 0.01:
        return "STUDENT"
    return "FAMILY"


def summarize_family_fee(family, family_invoice, student_invoices):
    students = [s for s in family.get("students", []) if s.get("is_active", True)]
    billing_mode = family_billing_mode(family)
    family_fee = float(family.get("custom_monthly_fee") or 0)
    base_fee = (
        sum(float(s.get("custom_monthly_fee") or 0) for s in students)
        if billing_mode == "STUDENT"
        else family_fee
    )
    family_paid = bool(family_invoice and family_invoice.get("status") == "PAID")
    student_payments = []
    for student in students:
        invoice = student_invoices.get(student["id"])
        student_paid = family_paid or bool(invoice and invoice.get("status") == "PAID")
        student_payments.append({
            "student_id": student["id"],
            "name": student.get("name", ""),
            "class_level": student.get("class_level", ""),
            "base_fee": float(student.get("custom_monthly_fee") or 0),
            "status": "PAID" if student_paid else (invoice or {}).get("status", "PENDING"),
            "payment_method": family_invoice.get("payment_method") if family_paid else (invoice or {}).get("payment_method"),
            "invoice_id": family_invoice.get("id") if family_paid else (invoice or {}).get("id"),
            "covered_by_family": family_paid,
        })

    paid_students = [p for p in student_payments if p["status"] == "PAID"] if billing_mode == "STUDENT" else []
    if family_paid:
        status = "PAID"
        amount_paid = base_fee
    elif billing_mode == "STUDENT" and students and len(paid_students) == len(students):
        status = "PAID"
        amount_paid = base_fee
    elif paid_students:
        status = "PARTIALLY_PAID"
        amount_paid = sum(p["base_fee"] for p in paid_students)
    else:
        status = (family_invoice or {}).get("status", "PENDING")
        amount_paid = base_fee if status == "PAID" else 0

    payment_methods = {p["payment_method"] for p in paid_students if p["payment_method"]}
    payment_method = (
        family_invoice.get("payment_method")
        if family_paid
        else next(iter(payment_methods))
        if len(payment_methods) == 1
        else "MIXED"
        if len(payment_methods) > 1
        else (family_invoice or {}).get("payment_method")
    )
    return {
        "billing_mode": billing_mode,
        "base_fee": base_fee,
        "amount_paid": amount_paid,
        "balance_due": max(0, base_fee - amount_paid),
        "status": status,
        "payment_method": payment_method,
        "student_payments": student_payments,
    }


def find_fee_invoice(family_id, month_year, student_id=None):
    select_fields = "id,family_id,student_id,month_year,status,base_fee,online_surcharge,payment_method,transaction_ref,paid_at"
    params = {
        "family_id": f"eq.{family_id}",
        "month_year": f"eq.{month_year}",
        "select": select_fields,
        "student_id": f"eq.{student_id}" if student_id else "is.null",
    }
    response = requests.get(f"{SUPABASE_URL}/rest/v1/fee_invoices", headers=get_headers(), params=params)
    if not response.ok:
        return None, response.text, response.status_code
    invoices = response.json()
    if len(invoices) > 1:
        return None, "Duplicate invoices exist for this family/student and month.", 409
    return (invoices[0] if invoices else None), None, None


def save_fee_invoice(family_id, month_year, student_id, payload, allow_create=False):
    existing, error, status_code = find_fee_invoice(family_id, month_year, student_id)
    if error:
        return None, error, status_code
    if payload.get("status") != "PAID" and not existing and not allow_create:
        return None, None, None

    url = f"{SUPABASE_URL}/rest/v1/fee_invoices"
    if existing:
        response = requests.patch(f"{url}?id=eq.{existing['id']}", headers=get_headers(), json=payload)
    else:
        invoice_payload = {"family_id": family_id, "month_year": month_year, **payload}
        if student_id:
            invoice_payload["student_id"] = student_id
        response = requests.post(url, headers=get_headers(), json=invoice_payload)
    if not response.ok:
        return None, response.text, response.status_code
    rows = response.json()
    return (rows[0] if rows else payload), None, None


def phone_digits(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("0092"):
        digits = "0" + digits[4:]
    elif digits.startswith("92") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif len(digits) == 10 and digits.startswith("3"):
        digits = "0" + digits
    return digits


def check_unique_guardian_phone(phone, exclude_family_id=None):
    if len(phone_digits(phone)) < 7:
        return jsonify({"error": "Enter a valid guardian phone number."}), 400
    response = requests.get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=get_headers(),
        params={"select": "id,guardian_phone"},
    )
    if not response.ok:
        return jsonify({"error": "Could not verify phone number uniqueness."}), 502
    candidate = phone_digits(phone)
    duplicate = any(
        family.get("id") != exclude_family_id and phone_digits(family.get("guardian_phone")) == candidate
        for family in response.json()
    )
    if duplicate:
        return jsonify({"error": "This guardian phone number is already used by another family."}), 409
    return None


# ----------------- PAGES & STAFF AUTH -----------------
@app.route("/login", methods=["GET", "POST"])
def staff_login():
    next_url = (request.values.get("next") or "").strip()
    role = (request.values.get("role") or "admin").strip().lower()
    if role not in ("admin", "teacher"):
        role = "admin"
    teacher_phone = (request.values.get("phone") or "").strip()

    if request.method == "POST":
        if _check_login_rate_limit("staff"):
            return render_template(
                "login.html",
                error="Too many failed login attempts. Please wait a few minutes and try again.",
                next_url=next_url,
                role=role,
                teacher_phone=teacher_phone,
            ), 429

        provided = (request.form.get("password") or "").strip()
        if role == "admin":
            ok = bool(ADMIN_PASSWORD) and hmac.compare_digest(provided, ADMIN_PASSWORD)
            if ok:
                _clear_login_failures("staff")
                session.clear()
                session.permanent = True
                session["role"] = "admin"
                session["teacher_name"] = "Admin"
                target = next_url if (next_url.startswith("/") and not next_url.startswith("//")) else "/"
                return redirect(target)
        else:
            norm_phone = phone_digits(teacher_phone)
            if len(norm_phone) < 7 or not provided:
                _record_login_failure("staff")
                return render_template(
                    "login.html",
                    error="Enter your registered phone number and password.",
                    next_url=next_url,
                    role="teacher",
                    teacher_phone=teacher_phone,
                ), 401

            r_t = _sb_get(
                f"{SUPABASE_URL}/rest/v1/teachers",
                headers=get_headers(),
                params={"phone": f"eq.{norm_phone}", "select": "id,name,phone,password_hash,assigned_rooms,is_active"},
            )
            teacher = (r_t.json()[0] if (r_t.ok and r_t.json()) else None)
            if not teacher:
                _record_login_failure("staff")
                return render_template(
                    "login.html",
                    error="No teacher account found with this phone number.",
                    next_url=next_url,
                    role="teacher",
                    teacher_phone=teacher_phone,
                ), 401
            if not teacher.get("is_active", True):
                return render_template(
                    "login.html",
                    error="This teacher account is currently deactivated. Please contact Admin.",
                    next_url=next_url,
                    role="teacher",
                    teacher_phone=teacher_phone,
                ), 403
            pw_hash = teacher.get("password_hash") or ""
            if pw_hash and check_password_hash(pw_hash, provided):
                _clear_login_failures("staff")
                session.clear()
                session.permanent = True
                session["role"] = "teacher"
                session["teacher_id"] = teacher["id"]
                session["teacher_name"] = teacher["name"]
                session["assigned_rooms"] = _normalize_assigned_rooms(teacher.get("assigned_rooms") or [])
                target = next_url if (next_url.startswith("/") and not next_url.startswith("//")) else "/teacher"
                return redirect(target)

        _record_login_failure("staff")
        return render_template(
            "login.html",
            error="Incorrect credentials. Please try again.",
            next_url=next_url,
            role=role,
            teacher_phone=teacher_phone,
        ), 401

    return render_template(
        "login.html",
        error=None,
        next_url=next_url,
        role=role,
        teacher_phone=teacher_phone,
    )


# ----------------- TEACHERS MANAGEMENT (ADMIN ONLY) -----------------
def _sanitize_teacher_row(row):
    if not isinstance(row, dict):
        return row
    return {
        "id": row.get("id"),
        "name": row.get("name", ""),
        "phone": row.get("phone", ""),
        "assigned_rooms": _normalize_assigned_rooms(row.get("assigned_rooms") or []),
        "is_active": bool(row.get("is_active", True)),
        "created_at": row.get("created_at"),
    }


@app.route("/api/teachers", methods=["GET", "POST"])
def handle_teachers():
    headers = get_headers()
    if request.method == "GET":
        r = _sb_get(
            f"{SUPABASE_URL}/rest/v1/teachers",
            headers=headers,
            params={"select": "id,name,phone,assigned_rooms,is_active,created_at", "order": "name.asc"},
        )
        if not r.ok:
            return jsonify({"error": "Could not load teachers."}), 502
        return jsonify([_sanitize_teacher_row(row) for row in r.json()])

    data = request.json or {}
    name = (data.get("name") or "").strip()
    phone_norm = phone_digits(data.get("phone"))
    password = (data.get("password") or "").strip()
    assigned_rooms = _normalize_assigned_rooms(data.get("assigned_rooms") or [])
    is_active = bool(data.get("is_active", True))

    if not name or len(name) > 80:
        return jsonify({"error": "Teacher full name is required (max 80 characters)."}), 400
    if len(phone_norm) < 7:
        return jsonify({"error": "Enter a valid teacher phone number."}), 400
    if len(password) < 4:
        return jsonify({"error": "Password must be at least 4 characters."}), 400
    if not assigned_rooms:
        return jsonify({"error": "Assign at least one room (or All Rooms)."}), 400

    # Check duplicate phone
    r_dup = _sb_get(
        f"{SUPABASE_URL}/rest/v1/teachers",
        headers=headers,
        params={"phone": f"eq.{phone_norm}", "select": "id"},
    )
    if r_dup.ok and r_dup.json():
        return jsonify({"error": "A teacher with this phone number already exists."}), 409

    payload = {
        "name": name,
        "phone": phone_norm,
        "password_hash": generate_password_hash(password),
        "assigned_rooms": assigned_rooms,
        "is_active": is_active,
    }
    r = requests.post(f"{SUPABASE_URL}/rest/v1/teachers", headers=headers, json=payload)
    if not r.ok:
        if r.status_code == 409:
            return jsonify({"error": "A teacher with this phone number already exists."}), 409
        return jsonify({"error": r.text}), r.status_code
    created = r.json()[0] if r.json() else payload
    _invalidate_teacher_cache()
    return jsonify(_sanitize_teacher_row(created)), 201


@app.route("/api/teachers/<teacher_id>", methods=["PATCH", "DELETE"])
def modify_teacher(teacher_id):
    headers = get_headers()
    if request.method == "DELETE":
        r = requests.delete(f"{SUPABASE_URL}/rest/v1/teachers", headers=headers, params={"id": f"eq.{teacher_id}"})
        if r.ok:
            _invalidate_teacher_cache(teacher_id)
            return jsonify({"success": True, "deleted": teacher_id})
        return jsonify({"error": r.text}), r.status_code

    data = request.json or {}
    payload = {}
    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name or len(name) > 80:
            return jsonify({"error": "Teacher full name cannot be empty."}), 400
        payload["name"] = name
    if "phone" in data:
        phone_norm = phone_digits(data.get("phone"))
        if len(phone_norm) < 7:
            return jsonify({"error": "Enter a valid teacher phone number."}), 400
        r_dup = _sb_get(
            f"{SUPABASE_URL}/rest/v1/teachers",
            headers=headers,
            params={"phone": f"eq.{phone_norm}", "select": "id"},
        )
        if r_dup.ok and any(row.get("id") != teacher_id for row in r_dup.json()):
            return jsonify({"error": "Another teacher already uses this phone number."}), 409
        payload["phone"] = phone_norm
    if "assigned_rooms" in data:
        rooms = _normalize_assigned_rooms(data.get("assigned_rooms") or [])
        if not rooms:
            return jsonify({"error": "Assign at least one room (or All Rooms)."}), 400
        payload["assigned_rooms"] = rooms
    if "is_active" in data:
        if not isinstance(data.get("is_active"), bool):
            return jsonify({"error": "is_active must be true or false."}), 400
        payload["is_active"] = data["is_active"]
    if "password" in data and (data.get("password") or "").strip():
        new_pw = str(data.get("password") or "").strip()
        if len(new_pw) < 4:
            return jsonify({"error": "New password must be at least 4 characters."}), 400
        payload["password_hash"] = generate_password_hash(new_pw)

    if not payload:
        return jsonify({"error": "No teacher fields provided."}), 400
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()

    r = requests.patch(
        f"{SUPABASE_URL}/rest/v1/teachers",
        headers=headers,
        params={"id": f"eq.{teacher_id}"},
        json=payload,
    )
    if not r.ok:
        return jsonify({"error": r.text}), r.status_code
    _invalidate_teacher_cache(teacher_id)
    rows = r.json()
    return jsonify(_sanitize_teacher_row(rows[0] if rows else {"id": teacher_id, **payload}))


@app.route("/logout", methods=["GET", "POST"])
def staff_logout():
    session.clear()
    return redirect(url_for("staff_login"))


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/parent")
@app.route("/portal")
def parent_portal():
    return render_template("parent_portal.html")


@app.route("/teacher")
def teacher_portal():
    return render_template(
        "teacher_portal.html",
        teacher_name=session.get("teacher_name") or "Admin",
        user_role=session.get("role") or "admin",
        assigned_rooms=session.get("assigned_rooms") or DEFAULT_HALLS,
    )


@app.route("/sw.js")
def service_worker():
    resp = send_from_directory(
        os.path.join(app.root_path, "static"),
        "sw.js",
        mimetype="application/javascript",
    )
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


# ----------------- STATS OVERVIEW -----------------
@app.route("/api/stats")
def get_stats():
    headers = get_headers()
    today_str = pkt_today().isoformat()

    if app.config.get("TESTING"):
        r_students = requests.get(f"{SUPABASE_URL}/rest/v1/students?select=id,is_active", headers=headers)
        r_fam = requests.get(f"{SUPABASE_URL}/rest/v1/families?select=id,custom_monthly_fee,custom_due_day", headers=headers)
        r_att = requests.get(f"{SUPABASE_URL}/rest/v1/attendance?attendance_date=eq.{today_str}&select=status,marked_by", headers=headers)
        settings, set_ok = get_cached_academy_settings(headers)
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_std = pool.submit(_sb_get, f"{SUPABASE_URL}/rest/v1/students?select=id,is_active", headers=headers)
            f_fam = pool.submit(_sb_get, f"{SUPABASE_URL}/rest/v1/families?select=id,custom_monthly_fee,custom_due_day", headers=headers)
            f_att = pool.submit(_sb_get, f"{SUPABASE_URL}/rest/v1/attendance?attendance_date=eq.{today_str}&select=status,marked_by", headers=headers)
            f_set = pool.submit(get_cached_academy_settings, headers)
            r_students = f_std.result()
            r_fam = f_fam.result()
            r_att = f_att.result()
            settings, set_ok = f_set.result()

    if not r_students.ok:
        return jsonify({"error": "Could not load student statistics."}), 502
    active_students = [s for s in r_students.json() if s.get("is_active", True)]
    if not r_fam.ok:
        return jsonify({"error": "Could not load family statistics."}), 502
    families = r_fam.json()
    if not r_att.ok:
        return jsonify({"error": "Could not load attendance statistics."}), 502
    att_list = [normalize_attendance_row(a) for a in r_att.json()]
    present_today = len([a for a in att_list if a.get("status") == "PRESENT"])
    absent_today = len([a for a in att_list if a.get("status") == "ABSENT"])
    if not set_ok:
        return jsonify({"error": "Could not load academy settings."}), 502

    return jsonify({
        "total_students": len(active_students),
        "total_families": len(families),
        "present_today": present_today,
        "absent_today": absent_today,
        "defaulters_count": 0,
        "online_extra_fee": (settings or {}).get("online_extra_fee", 0),
        "today_date": today_str,
    })


# ----------------- FAMILIES & SIBLINGS -----------------
@app.route("/api/families", methods=["GET", "POST"])
def handle_families():
    headers = get_headers()
    if request.method == "POST":
        data = request.json or {}
        if not (data.get("guardian_name") or "").strip():
            return jsonify({"error": "Family name is required."}), 400
        due_day = int(data.get("custom_due_day", 10))
        family_fee = float(data.get("custom_monthly_fee", 0))
        if due_day < 1 or due_day > 31:
            return jsonify({"error": "Due day must be between 1 and 31."}), 400
        if family_fee < 0:
            return jsonify({"error": "Monthly family fee cannot be negative."}), 400
        if data.get("student_name") and data.get("class_level", "Class 9") not in CLASS_LEVELS:
            return jsonify({"error": "Select a valid student class."}), 400
        phone_error = check_unique_guardian_phone(data.get("guardian_phone"))
        if phone_error:
            return phone_error

        password = generate_password()
        fam_payload = {
            "guardian_name": data.get("guardian_name"),
            "guardian_phone": data.get("guardian_phone"),
            "address": data.get("address", ""),
            "custom_monthly_fee": family_fee,
            "custom_due_day": due_day,
            "parent_pin": data.get("parent_pin", "1234"),
            "password": password,
            "whatsapp_opt_in": bool(data.get("whatsapp_opt_in", True)),
        }
        r = requests.post(f"{SUPABASE_URL}/rest/v1/families", headers=headers, json=fam_payload)
        if not r.ok:
            return jsonify({"error": r.text}), r.status_code
        new_fam = r.json()[0]

        if data.get("student_name"):
            cls_level = data.get("class_level", "Class 9")
            std_payload = {
                "family_id": new_fam["id"],
                "name": data.get("student_name"),
                "class_level": cls_level,
                "school_name": data.get("school_name", ""),
                "subjects_mode": data.get("subjects_mode", "ALL"),
                "selected_subjects": data.get("selected_subjects", []),
                "hall_name": data.get("hall_name") or default_room_for_class(cls_level),
                "custom_monthly_fee": data.get("student_fee", 0),
                "password": password,
            }
            student_response = requests.post(
                f"{SUPABASE_URL}/rest/v1/students", headers=headers, json=std_payload
            )
            if not student_response.ok:
                return jsonify({"error": "Family was created, but the first student could not be saved."}), 502

        return jsonify(new_fam), 201

    r_fam = requests.get(f"{SUPABASE_URL}/rest/v1/families?select=*,students(*)", headers=headers)
    if r_fam.ok:
        families = r_fam.json()
        subs = load_push_subscriptions()
        push_counts = {}
        for s in subs:
            fid = s.get("family_id")
            if fid:
                push_counts[fid] = push_counts.get(fid, 0) + 1
        activity = load_parent_activity()
        for fam in families:
            fid = fam.get("id")
            p_count = push_counts.get(fid, 0)
            act = activity.get(fid) or {}
            fam["push_devices"] = p_count
            fam["push_subscribed"] = p_count > 0
            fam["last_login_at"] = act.get("last_login_at")
            fam["login_count"] = int(act.get("login_count") or 0)
            fam["has_logged_in"] = bool(act.get("last_login_at")) or p_count > 0
        return jsonify(families)
    return jsonify({"error": "Could not load families."}), 502


@app.route("/api/admin/create-family-student", methods=["POST"])
def admin_create_family_student():
    if not ADMIN_TOKEN or request.headers.get("X-Admin-Token") != ADMIN_TOKEN:
        return jsonify({"error": "Unauthorized"}), 401

    data = request.json or {}
    guardian_name = data.get("guardian_name")
    fee = data.get("fee", 0)
    custom_due_day = data.get("custom_due_day")
    students = data.get("students", [])
    password = generate_password()

    supplied_phone = data.get("guardian_phone", "")
    if not supplied_phone or supplied_phone == "0000000000":
        h = int(hashlib.md5((guardian_name or "").encode()).hexdigest(), 16) % 10_000_000_000
        placeholder_phone = str(h).zfill(10)
    else:
        placeholder_phone = supplied_phone

    fam_payload = {
        "guardian_name": guardian_name,
        "guardian_phone": placeholder_phone,
        "custom_monthly_fee": fee,
        "custom_due_day": custom_due_day if custom_due_day is not None else 10,
        "password": password,
        "parent_pin": data.get("parent_pin", "1234"),
        "whatsapp_opt_in": bool(data.get("whatsapp_opt_in", True)),
    }
    fam_resp = requests.post(f"{SUPABASE_URL}/rest/v1/families", headers=get_headers(), json=fam_payload)
    if not fam_resp.ok:
        return jsonify({"error": fam_resp.text}), fam_resp.status_code
    family_id = fam_resp.json()[0]["id"]

    created_student_ids = []
    for stu in students:
        cls_level = stu.get("class_level", "Class 9")
        student_payload = {
            "family_id": family_id,
            "name": stu.get("first_name") or stu.get("name", ""),
            "class_level": cls_level,
            "hall_name": stu.get("hall_name") or default_room_for_class(cls_level),
            "password": password,
            "custom_monthly_fee": stu.get("fee", 0),
            "is_active": True,
        }
        std_resp = requests.post(f"{SUPABASE_URL}/rest/v1/students", headers=get_headers(), json=student_payload)
        if std_resp.ok:
            created_student_ids.append(std_resp.json()[0]["id"])

    return jsonify({"family_id": family_id, "student_ids": created_student_ids, "generated_password": password}), 201


@app.route("/api/students", methods=["GET", "POST"])
def handle_students():
    headers = get_headers()
    if request.method == "POST":
        data = request.json or {}
        class_level = data.get("class_level", "Class 9")
        fee = float(data.get("custom_monthly_fee", 0) or 0)
        if class_level not in CLASS_LEVELS:
            return jsonify({"error": "Select a valid student class."}), 400
        if fee < 0:
            return jsonify({"error": "Student fee cannot be negative."}), 400
        family_response = requests.get(
            f"{SUPABASE_URL}/rest/v1/families?id=eq.{data.get('family_id')}&select=password",
            headers=headers,
        )
        if not family_response.ok or not family_response.json():
            return jsonify({"error": "Family not found."}), 404
        family_password = family_response.json()[0].get("password") or generate_password()
        std_payload = {
            "family_id": data.get("family_id"),
            "name": data.get("name"),
            "class_level": class_level,
            "school_name": data.get("school_name", ""),
            "subjects_mode": data.get("subjects_mode", "ALL"),
            "selected_subjects": data.get("selected_subjects", []),
            "hall_name": data.get("hall_name") or default_room_for_class(class_level),
            "custom_monthly_fee": fee,
            "password": family_password,
            "is_active": True,
        }
        r = requests.post(f"{SUPABASE_URL}/rest/v1/students", headers=headers, json=std_payload)
        if r.ok:
            return jsonify(r.json()[0]), 201
        return jsonify({"error": r.text}), r.status_code

    r_std = requests.get(
        f"{SUPABASE_URL}/rest/v1/students?select=*,families(guardian_name,guardian_phone,custom_monthly_fee,custom_due_day)&order=class_level.asc,name.asc",
        headers=headers,
    )
    if r_std.ok:
        students = r_std.json()
        if session.get("role") == "teacher":
            allowed = _get_teacher_allowed_rooms()
            if allowed is not None:
                allowed_set = set(allowed)
                students = [s for s in students if (s.get("hall_name") or "Primary") in allowed_set]
            # Strip sensitive family fee/phone/password fields from teacher student listing
            cleaned = []
            for s in students:
                fam = s.get("families") or {}
                cleaned.append({
                    "id": s.get("id"),
                    "family_id": s.get("family_id"),
                    "name": s.get("name"),
                    "class_level": s.get("class_level"),
                    "hall_name": s.get("hall_name") or "Primary",
                    "is_active": s.get("is_active", True),
                    "families": {"guardian_name": fam.get("guardian_name", "")},
                })
            return jsonify(cleaned)
        return jsonify(students)
    return jsonify({"error": "Could not load students."}), 502


# ----------------- ATTENDANCE (MULTI-ROOM + DRAFT/FINALIZED SUPPORT) -----------------
LEAVE_MARKER_PREFIX = "[LEAVE]"
DRAFT_MARKER_RE = re.compile(r"^\[DRAFT(?::(PRESENT|ABSENT|LEAVE))?\]\s*")


def normalize_attendance_row(row):
    """Parse [DRAFT[:PREV]] and fallback [LEAVE] tags for Staff (Teacher & Admin) views."""
    if not isinstance(row, dict):
        return row
    raw_marked_by = str(row.get("marked_by") or "")
    rest = raw_marked_by
    is_draft = False
    prev_published = None

    draft_match = DRAFT_MARKER_RE.match(rest)
    if draft_match:
        is_draft = True
        prev_published = draft_match.group(1)
        rest = rest[draft_match.end():]

    status = row.get("status")
    has_leave_prefix = rest.startswith(LEAVE_MARKER_PREFIX)
    if has_leave_prefix:
        status = "LEAVE"
        rest = rest[len(LEAVE_MARKER_PREFIX):]

    cleaned_mb = (rest.strip() or "Admin") if (is_draft or has_leave_prefix) else row.get("marked_by")
    published_status = prev_published if is_draft else status
    return {
        **row,
        "status": status,
        "marked_by": cleaned_mb,
        "is_draft": is_draft,
        "published_status": published_status,
    }


def normalize_attendance_row_for_parent(row):
    """Return ONLY finalized (Saved) attendance for Parent/Student views & history; hide unpublished drafts."""
    if not isinstance(row, dict):
        return None
    norm = normalize_attendance_row(row)
    pub_status = norm.get("published_status")
    if pub_status not in ("PRESENT", "ABSENT", "LEAVE"):
        return None
    return {**norm, "status": pub_status, "is_draft": False, "published_status": pub_status}


def _prune_absent_notif_history(family_id, student_name, day_iso):
    """Remove today's in-app absent history item if a student's saved attendance was corrected to Present/Leave."""
    if not family_id or not student_name or not day_iso:
        return
    sname_lower = student_name.strip().lower()
    with _notif_history_lock:
        items = load_notif_history()
        filtered = [
            item for item in items
            if not (
                item.get("family_id") == family_id
                and item.get("kind") == "absent"
                and (day_iso in str(item.get("body") or "") or str(item.get("created_at") or "")[:10] == day_iso)
                and sname_lower in f"{item.get('title', '')} {item.get('body', '')}".lower()
            )
        ]
        if len(filtered) != len(items):
            supabase_kv_set("parent_notif_history", filtered)
            try:
                with open(NOTIF_HISTORY_FILE, "w", encoding="utf-8") as f:
                    json.dump(filtered, f, ensure_ascii=False, indent=2)
            except OSError:
                pass


def _get_cached_active_students_for_attendance(headers):
    cached = _cache_get("active_students_att")
    if cached is not None:
        return cached, True
    r_std = _sb_get(
        f"{SUPABASE_URL}/rest/v1/students?is_active=eq.true&select=id,family_id,name,class_level,hall_name,families(guardian_name,guardian_phone)&order=hall_name.asc,class_level.asc,name.asc",
        headers=headers,
    )
    if not r_std.ok:
        return None, False
    rows = r_std.json()
    _cache_set("active_students_att", rows, ttl_seconds=30)
    return rows, True


_partial_att_timers = {}
_partial_att_timers_lock = threading.Lock()


def send_push_to_teacher(teacher_name, title, body, tag="teacher-save-nudge"):
    if not (webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
        return {"sent": 0, "failed": 0}
    target = (teacher_name or "").strip().lower()
    if not target:
        return {"sent": 0, "failed": 0}
    subs = load_teacher_push_subscriptions()
    matched = [s for s in subs if (s.get("teacher_name") or "").strip().lower() == target and s.get("subscription")]
    if not matched:
        return {"sent": 0, "failed": 0}
    sent = 0
    failed = 0
    dead_endpoints = set()
    payload = json.dumps({"title": title, "body": body, "url": "/teacher", "tag": tag})
    for entry in matched:
        outcome, ep, _ = _deliver_single_push(entry["subscription"], payload)
        if outcome == "sent":
            sent += 1
        elif outcome == "expired":
            failed += 1
            dead_endpoints.add(ep)
        else:
            failed += 1
    if dead_endpoints:
        cleaned = [s for s in subs if (s.get("subscription") or {}).get("endpoint") not in dead_endpoints]
        save_teacher_push_subscriptions(cleaned)
    return {"sent": sent, "failed": failed}


def check_and_ping_unsaved_attendance(day_iso, teacher_name):
    key = (day_iso, (teacher_name or "").strip().lower())
    with _partial_att_timers_lock:
        _partial_att_timers.pop(key, None)

    headers = get_headers()
    students, ok = _get_cached_active_students_for_attendance(headers)
    if not ok or not students:
        return {"sent": 0, "skipped": "no_students"}
    r_att = _sb_get(
        f"{SUPABASE_URL}/rest/v1/attendance?attendance_date=eq.{day_iso}&select=student_id,status,marked_by",
        headers=headers,
    )
    if not r_att.ok:
        return {"sent": 0, "skipped": "att_fetch_failed"}

    att_map = {a["student_id"]: normalize_attendance_row(a) for a in r_att.json()}
    target_lower = (teacher_name or "").strip().lower()
    by_hall = {}
    touched_halls = set()
    for s in students:
        h = s.get("hall_name") or "Primary"
        bucket = by_hall.setdefault(h, {"total": 0, "saved": 0, "draft": 0})
        bucket["total"] += 1
        rec = att_map.get(s["id"])
        if rec:
            if rec.get("is_draft"):
                bucket["draft"] += 1
            else:
                bucket["saved"] += 1
            if (rec.get("marked_by") or "").strip().lower() == target_lower:
                touched_halls.add(h)

    partial_halls = [
        (h, by_hall[h]["saved"], by_hall[h]["total"], by_hall[h]["draft"])
        for h in sorted(touched_halls)
        if by_hall[h]["saved"] < by_hall[h]["total"] or by_hall[h]["draft"] > 0
    ]
    if not partial_halls:
        return {"sent": 0, "skipped": "all_saved"}

    summary = ", ".join(
        f"{h} ({dr} unsaved draft)" if dr > 0 and sv == 0 else f"{h} ({sv}/{tot})"
        for h, sv, tot, dr in partial_halls
    )
    res = send_push_to_teacher(
        teacher_name,
        "Pearl Academy — Friendly Reminder",
        f"Hi {teacher_name}! You started roll call in {summary}. Don't forget to tap 'Save Attendance' to update parents!",
        tag=f"teacher-save-nudge-{day_iso}",
    )
    return {**res, "partial_halls": [h for h, _, _, _ in partial_halls]}


def _schedule_or_clear_partial_attendance_ping(day_iso, teacher_name, record_count, is_draft=False):
    if app.config.get("TESTING") or day_iso != pkt_today().isoformat():
        return
    tname = (teacher_name or "").strip()
    if not tname or tname.lower() in ("admin", "teacher"):
        return
    key = (day_iso, tname.lower())
    with _partial_att_timers_lock:
        if not is_draft and record_count > 0:
            existing = _partial_att_timers.pop(key, None)
            if existing:
                existing.cancel()
            return
        if key in _partial_att_timers:
            return
        timer = threading.Timer(1200.0, check_and_ping_unsaved_attendance, args=(day_iso, tname))
        timer.daemon = True
        _partial_att_timers[key] = timer
        timer.start()


@app.route("/api/attendance", methods=["GET", "POST"])
def handle_attendance():
    headers = get_headers()
    att_date = request.args.get("date", pkt_today().isoformat())
    hall_filter = request.args.get("hall", "ALL")
    allowed_rooms = _get_teacher_allowed_rooms()

    if request.method == "POST":
        body = request.json or {}
        records = body.get("records", [])
        is_draft = bool(body.get("draft", False))
        if session.get("role") == "teacher" and session.get("teacher_name"):
            marked_by = session["teacher_name"]
        else:
            marked_by = body.get("marked_by", "Teacher")
        if not records:
            return jsonify({"message": "No records provided"}), 400

        valid_statuses = {"PRESENT", "ABSENT", "LEAVE"}
        validated_records = []
        for r in records:
            st = (r.get("status") or "PRESENT").upper()
            if st not in valid_statuses:
                return jsonify({"error": f"Invalid attendance status: {st}"}), 400
            validated_records.append((r["student_id"], st))

        # Strict Room Isolation for Teachers
        room_err = _verify_student_ids_in_allowed_rooms([sid for sid, _ in validated_records], headers)
        if room_err:
            return room_err

        # 1. DRAFT MODE: Syncs live across Teacher & Admin without notifying parents or changing Parent Portal
        if is_draft:
            prev_pub_map = {}
            try:
                sids = [sid for sid, _ in validated_records if sid]
                if sids:
                    r_prev = _sb_get(
                        f"{SUPABASE_URL}/rest/v1/attendance",
                        headers=headers,
                        params={
                            "attendance_date": f"eq.{att_date}",
                            "student_id": f"in.({','.join(sids)})",
                            "select": "student_id,status,marked_by",
                        },
                    )
                    if r_prev.ok:
                        for raw_a in r_prev.json():
                            norm_a = normalize_attendance_row(raw_a)
                            if norm_a.get("student_id"):
                                prev_pub_map[norm_a["student_id"]] = norm_a.get("published_status")
            except Exception:
                prev_pub_map = {}

            payload = []
            for sid, st in validated_records:
                prev_pub = prev_pub_map.get(sid)
                if prev_pub and prev_pub == st:
                    row_mb = marked_by
                elif prev_pub in valid_statuses:
                    row_mb = f"[DRAFT:{prev_pub}] {marked_by}".strip()
                else:
                    row_mb = f"[DRAFT] {marked_by}".strip()
                payload.append({
                    "attendance_date": att_date,
                    "student_id": sid,
                    "status": st,
                    "marked_by": row_mb,
                })

            upsert_headers = {**headers, "Prefer": "resolution=merge-duplicates,return=representation"}
            resp = requests.post(
                f"{SUPABASE_URL}/rest/v1/attendance",
                headers=upsert_headers,
                params={"on_conflict": "attendance_date,student_id"},
                json=payload,
            )
            if resp.ok:
                _schedule_or_clear_partial_attendance_ping(att_date, marked_by, len(records), is_draft=True)
                return jsonify({"success": True, "draft": True, "count": len(records), "marked_by": marked_by})
            return jsonify({"error": resp.text}), resp.status_code

        # 2. FINAL SAVE / PUBLISH MODE
        payload = [
            {"attendance_date": att_date, "student_id": sid, "status": st, "marked_by": marked_by}
            for sid, st in validated_records
        ]

        newly_absent_ids = []
        corrected_from_absent_ids = []
        should_check_push = (
            att_date == pkt_today().isoformat()
            and (not app.config.get("TESTING") or app.config.get("TEST_ATTENDANCE_PUSH"))
        )
        if should_check_push:
            try:
                all_sids = [row["student_id"] for row in payload if row.get("student_id")]
                if all_sids:
                    r_prev = _sb_get(
                        f"{SUPABASE_URL}/rest/v1/attendance",
                        headers=headers,
                        params={
                            "attendance_date": f"eq.{att_date}",
                            "student_id": f"in.({','.join(all_sids)})",
                            "select": "student_id,status,marked_by",
                        },
                    )
                    prev_pub_absent = {
                        normalize_attendance_row(a).get("student_id")
                        for a in (r_prev.json() if r_prev.ok else [])
                        if normalize_attendance_row(a).get("published_status") == "ABSENT"
                    }
                    newly_absent_ids = [
                        row["student_id"] for row in payload
                        if row["status"] == "ABSENT" and row["student_id"] not in prev_pub_absent
                    ]
                    corrected_from_absent_ids = [
                        row["student_id"] for row in payload
                        if row["status"] != "ABSENT" and row["student_id"] in prev_pub_absent
                    ]
            except Exception:
                newly_absent_ids = []
                corrected_from_absent_ids = []

        def _notify_newly_absent_and_prune(absent_ids, corrected_ids, day_iso):
            try:
                if corrected_ids:
                    r_corr = _sb_get(
                        f"{SUPABASE_URL}/rest/v1/students",
                        headers=get_headers(),
                        params={"id": f"in.({','.join(corrected_ids)})", "select": "id,family_id,name"},
                    )
                    if r_corr.ok:
                        for stu in r_corr.json():
                            _prune_absent_notif_history(stu.get("family_id"), stu.get("name"), day_iso)
            except Exception:
                logging.exception("Failed pruning corrected absent history")

            if not absent_ids or not (webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
                return
            try:
                r_st = _sb_get(
                    f"{SUPABASE_URL}/rest/v1/students",
                    headers=get_headers(),
                    params={"id": f"in.({','.join(absent_ids)})", "select": "id,family_id,name,class_level"},
                )
                if not r_st.ok:
                    return
                all_subs = load_push_subscriptions()
                for stu in r_st.json():
                    fid = stu.get("family_id")
                    if not fid:
                        continue
                    sname = stu.get("name") or "Student"
                    scls = stu.get("class_level") or ""
                    send_push_to_family(
                        fid,
                        f"Pearl Academy — {sname} Absent",
                        f"Assalam-o-Alaikum, {sname} ({scls}) was marked Absent today ({day_iso}).",
                        url="/parent",
                        tag=f"absent-{stu.get('id')}-{day_iso}",
                        preloaded_subs=all_subs,
                    )
            except Exception:
                logging.exception("Failed sending absent push alerts")

        upsert_headers = {**headers, "Prefer": "resolution=merge-duplicates,return=representation"}
        resp = requests.post(
            f"{SUPABASE_URL}/rest/v1/attendance",
            headers=upsert_headers,
            params={"on_conflict": "attendance_date,student_id"},
            json=payload,
        )
        if resp.ok:
            if newly_absent_ids or corrected_from_absent_ids:
                if app.config.get("TESTING"):
                    _notify_newly_absent_and_prune(newly_absent_ids, corrected_from_absent_ids, att_date)
                else:
                    threading.Thread(
                        target=_notify_newly_absent_and_prune,
                        args=(newly_absent_ids, corrected_from_absent_ids, att_date),
                        daemon=True,
                    ).start()
            _schedule_or_clear_partial_attendance_ping(att_date, marked_by, len(records), is_draft=False)
            return jsonify({"success": True, "draft": False, "count": len(records), "marked_by": marked_by})
        return jsonify({"error": resp.text}), resp.status_code

    # GET: Strict room isolation for teachers
    if allowed_rooms is not None and hall_filter != "ALL" and hall_filter not in allowed_rooms:
        return jsonify({"error": "Access denied: you are not assigned to this room."}), 403

    def _fetch_att_rows():
        return _sb_get(
            f"{SUPABASE_URL}/rest/v1/attendance?attendance_date=eq.{att_date}&select=student_id,status,marked_by",
            headers=headers,
        )

    if app.config.get("TESTING"):
        students, std_ok = _get_cached_active_students_for_attendance(headers)
        r_att = _fetch_att_rows()
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_std = pool.submit(_get_cached_active_students_for_attendance, headers)
            f_att = pool.submit(_fetch_att_rows)
            students, std_ok = f_std.result()
            r_att = f_att.result()

    if not std_ok or not r_att.ok:
        return jsonify({"error": "Could not load attendance records."}), 502

    att_map = {a["student_id"]: normalize_attendance_row(a) for a in r_att.json()}

    try:
        attendance_date = date.fromisoformat(att_date)
    except ValueError:
        attendance_date = pkt_today()

    if attendance_date.weekday() == 6:
        try:
            sunday_overrides = load_sunday_schedule()
        except (OSError, ValueError):
            logging.exception("Could not read Sunday schedule")
            return jsonify({"error": "Sunday schedule data could not be read."}), 500
        sunday_override = next((r for r in sunday_overrides if r.get("date") == attendance_date.isoformat()), None)
        if sunday_override:
            open_classes = set(sunday_override.get("classes") or [])
            students = [s for s in students if s.get("class_level") in open_classes]
        else:
            students = []

    allowed_set = set(allowed_rooms) if allowed_rooms is not None else None
    result = []
    for s in students:
        hall = s.get("hall_name") or "Primary"
        if allowed_set is not None and hall not in allowed_set:
            continue
        if hall_filter != "ALL" and hall != hall_filter:
            continue
        s_id = s["id"]
        att_record = att_map.get(s_id, {})
        is_draft = bool(att_record and att_record.get("is_draft"))
        fam = s.get("families") or {}
        result.append({
            "student_id": s_id,
            "family_id": s.get("family_id") or "",
            "name": s["name"],
            "class_level": s["class_level"],
            "hall_name": hall,
            "guardian_name": fam.get("guardian_name", ""),
            "guardian_phone": fam.get("guardian_phone", ""),
            "status": att_record.get("status", "PRESENT"),
            "marked_by": att_record.get("marked_by", ""),
            "saved": bool(att_record and not is_draft),
            "is_draft": is_draft,
            "published_status": att_record.get("published_status") if att_record else None,
        })

    return jsonify(result)


@app.route("/api/attendance/hall-status")
def attendance_hall_status():
    headers = get_headers()
    att_date = request.args.get("date", pkt_today().isoformat())
    allowed_rooms = _get_teacher_allowed_rooms()
    allowed_set = set(allowed_rooms) if allowed_rooms is not None else None

    def _fetch_att_rows():
        return _sb_get(
            f"{SUPABASE_URL}/rest/v1/attendance?attendance_date=eq.{att_date}&select=student_id,status,marked_by",
            headers=headers,
        )

    if app.config.get("TESTING"):
        students, std_ok = _get_cached_active_students_for_attendance(headers)
        r_att = _fetch_att_rows()
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_std = pool.submit(_get_cached_active_students_for_attendance, headers)
            f_att = pool.submit(_fetch_att_rows)
            students, std_ok = f_std.result()
            r_att = f_att.result()

    if not std_ok or not r_att.ok:
        return jsonify({"error": "Could not load room attendance status."}), 502

    try:
        d_obj = date.fromisoformat(att_date)
    except ValueError:
        d_obj = pkt_today()
    if d_obj.weekday() == 6:
        try:
            sun_rec = next((r for r in load_sunday_schedule() if r.get("date") == d_obj.isoformat()), None)
        except Exception:
            sun_rec = None
        if sun_rec:
            open_classes = set(sun_rec.get("classes") or [])
            students = [s for s in students if s.get("class_level") in open_classes]
        else:
            students = []

    att_map = {a["student_id"]: normalize_attendance_row(a) for a in r_att.json()}
    halls_order = _filter_rooms_for_teacher(load_halls())
    by_hall = {
        h: {"hall_name": h, "total": 0, "saved": 0, "draft": 0, "present": 0, "leave": 0, "absent": 0, "marked_by": set()}
        for h in halls_order
    }
    for s in students:
        h = s.get("hall_name") or "Primary"
        if allowed_set is not None and h not in allowed_set:
            continue
        if h not in by_hall:
            by_hall[h] = {"hall_name": h, "total": 0, "saved": 0, "draft": 0, "present": 0, "leave": 0, "absent": 0, "marked_by": set()}
        bucket = by_hall[h]
        bucket["total"] += 1
        rec = att_map.get(s["id"])
        if rec:
            if rec.get("is_draft"):
                bucket["draft"] += 1
            else:
                bucket["saved"] += 1
            st = rec.get("status")
            if st == "PRESENT":
                bucket["present"] += 1
            elif st == "LEAVE":
                bucket["leave"] += 1
            elif st == "ABSENT":
                bucket["absent"] += 1
            mb = (rec.get("marked_by") or "").strip()
            if mb:
                bucket["marked_by"].add(mb)

    out_halls = []
    for h_name, b in by_hall.items():
        if b["total"] == 0 and b["saved"] == 0 and b["draft"] == 0:
            status = "NO_CLASS"
        elif b["draft"] > 0:
            status = "DRAFT"
        elif b["saved"] == 0:
            status = "NOT_TAKEN"
        elif b["saved"] >= b["total"]:
            status = "DONE"
        else:
            status = "PARTIAL"
        out_halls.append({
            "hall_name": h_name,
            "total": b["total"],
            "saved": b["saved"],
            "draft": b["draft"],
            "present": b["present"],
            "leave": b["leave"],
            "absent": b["absent"],
            "status": status,
            "marked_by": sorted(b["marked_by"]),
        })
    return jsonify({"date": att_date, "halls": out_halls})


@app.route("/api/attendance/history")
def attendance_history():
    headers = get_headers()
    today = pkt_today()
    default_start = today.replace(day=1).isoformat()
    start_str = (request.args.get("start_date") or default_start).strip()
    end_str = (request.args.get("end_date") or today.isoformat()).strip()
    hall_filter = (request.args.get("hall") or "ALL").strip()
    allowed_rooms = _get_teacher_allowed_rooms()
    if allowed_rooms is not None and hall_filter != "ALL" and hall_filter not in allowed_rooms:
        return jsonify({"error": "Access denied: you are not assigned to this room."}), 403

    try:
        start_dt = date.fromisoformat(start_str)
        end_dt = date.fromisoformat(end_str)
    except ValueError:
        return jsonify({"error": "Invalid start_date or end_date. Use YYYY-MM-DD."}), 400
    if start_dt > end_dt:
        return jsonify({"error": "start_date cannot be after end_date."}), 400

    r_std = requests.get(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=headers,
        params={
            "is_active": "eq.true",
            "select": "id,name,class_level,hall_name,families(guardian_name,guardian_phone)",
            "order": "name.asc",
        },
    )
    r_att = requests.get(
        f"{SUPABASE_URL}/rest/v1/attendance",
        headers=headers,
        params={
            "and": f"(attendance_date.gte.{start_dt.isoformat()},attendance_date.lte.{end_dt.isoformat()})",
            "select": "attendance_date,student_id,status,marked_by",
            "order": "attendance_date.asc",
        },
    )
    if not r_std.ok or not r_att.ok:
        return jsonify({"error": "Could not load attendance history."}), 502

    students = r_std.json()
    if allowed_rooms is not None:
        allowed_set = set(allowed_rooms)
        students = [s for s in students if (s.get("hall_name") or "Primary") in allowed_set]
    if hall_filter and hall_filter != "ALL":
        students = [s for s in students if (s.get("hall_name") or "Primary") == hall_filter]

    custom_sundays_by_date = {}
    try:
        for rec in load_sunday_schedule():
            rec_date = rec.get("date", "")
            if start_dt.isoformat() <= rec_date <= end_dt.isoformat():
                custom_sundays_by_date[rec_date] = {
                    "classes": set(rec.get("classes") or []),
                    "note": rec.get("note") or "",
                }
    except (OSError, ValueError):
        logging.exception("Could not read Sunday schedule for history")

    att_by_student = {}
    dates_by_student = {}
    for raw_row in r_att.json():
        row = normalize_attendance_row_for_parent(raw_row)
        if not row:
            continue
        sid = row.get("student_id")
        dstr = row.get("attendance_date")
        status = row.get("status")
        if not sid or not dstr or status not in ("PRESENT", "ABSENT", "LEAVE"):
            continue
        att_by_student.setdefault(sid, {})[dstr] = status
        dates_by_student.setdefault(sid, set()).add(dstr)

    students_by_class = {}
    for s in students:
        cls = s.get("class_level") or "Unassigned"
        students_by_class.setdefault(cls, []).append(s)

    class_order = {cls: idx for idx, cls in enumerate(CLASS_LEVELS)}
    ordered_classes = sorted(students_by_class.keys(), key=lambda c: (class_order.get(c, 999), c))

    classes_payload = []
    grand_present = 0
    grand_absent = 0
    all_custom_sunday_dates = set()

    for cls in ordered_classes:
        cls_students = sorted(students_by_class[cls], key=lambda s: (s.get("name") or "").lower())
        cls_date_set = set()
        for s in cls_students:
            cls_date_set.update(dates_by_student.get(s["id"], set()))
        for dstr, info in custom_sundays_by_date.items():
            if cls in info["classes"]:
                cls_date_set.add(dstr)

        sorted_dates = sorted(cls_date_set)
        date_meta = []
        for dstr in sorted_dates:
            try:
                is_sun = date.fromisoformat(dstr).weekday() == 6
            except ValueError:
                is_sun = False
            cs_info = custom_sundays_by_date.get(dstr)
            is_custom_sun = is_sun and (
                bool(cs_info and cls in cs_info["classes"])
                or any(dstr in dates_by_student.get(s["id"], set()) for s in cls_students)
            )
            if is_custom_sun:
                all_custom_sunday_dates.add(dstr)
            date_meta.append({
                "date": dstr,
                "is_sunday": is_sun,
                "is_custom_sunday": is_custom_sun,
                "sunday_note": (cs_info or {}).get("note", "") if is_custom_sun else "",
            })

        sunday_date_set = {d["date"] for d in date_meta if d["is_custom_sunday"]}
        cls_present = 0
        cls_absent = 0
        student_rows = []
        for s in cls_students:
            rec_map = att_by_student.get(s["id"], {})
            present_days = sum(1 for st in rec_map.values() if st == "PRESENT")
            absent_days = sum(1 for st in rec_map.values() if st == "ABSENT")
            leave_days = sum(1 for st in rec_map.values() if st == "LEAVE")
            total_marked = present_days + absent_days
            rate = round((present_days / total_marked) * 100) if total_marked else None
            sun_present = sum(1 for d, st in rec_map.items() if d in sunday_date_set and st == "PRESENT")
            sun_absent = sum(1 for d, st in rec_map.items() if d in sunday_date_set and st == "ABSENT")
            cls_present += present_days
            cls_absent += absent_days
            fam = s.get("families") or {}
            student_rows.append({
                "student_id": s["id"],
                "name": s.get("name", ""),
                "hall_name": s.get("hall_name") or "Primary",
                "guardian_name": fam.get("guardian_name", ""),
                "present_days": present_days,
                "absent_days": absent_days,
                "leave_days": leave_days,
                "total_marked": total_marked,
                "attendance_rate": rate,
                "sunday_present": sun_present,
                "sunday_absent": sun_absent,
                "records": rec_map,
            })

        cls_total = cls_present + cls_absent
        grand_present += cls_present
        grand_absent += cls_absent
        classes_payload.append({
            "class_level": cls,
            "student_count": len(student_rows),
            "dates": date_meta,
            "custom_sundays_count": len(sunday_date_set),
            "total_present": cls_present,
            "total_absent": cls_absent,
            "attendance_rate": round((cls_present / cls_total) * 100) if cls_total else None,
            "students": student_rows,
        })

    grand_total = grand_present + grand_absent
    return jsonify({
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "hall": hall_filter,
        "totals": {
            "total_classes": len(classes_payload),
            "total_students": len(students),
            "total_present": grand_present,
            "total_absent": grand_absent,
            "attendance_rate": round((grand_present / grand_total) * 100) if grand_total else None,
            "custom_sundays_count": len(all_custom_sunday_dates),
        },
        "classes": classes_payload,
    })


# ----------------- FEES & DEFAULTERS -----------------
def resolve_fee_month_name(raw_month):
    val = (raw_month or "").strip()
    if not val:
        return pkt_now().strftime("%B %Y")
    for fmt in ("%Y-%m", "%B %Y"):
        try:
            return datetime.strptime(val, fmt).strftime("%B %Y")
        except ValueError:
            pass
    return None


@app.route("/api/fees")
def get_fees():
    headers = get_headers()
    current_month_name = resolve_fee_month_name(request.args.get("month"))
    if not current_month_name:
        return jsonify({"error": "Invalid month format. Use YYYY-MM."}), 400
    r_set = requests.get(f"{SUPABASE_URL}/rest/v1/academy_settings?select=*", headers=headers)
    if not r_set.ok:
        return jsonify({"error": "Could not load fee settings."}), 502
    settings = r_set.json()[0] if r_set.json() else {"online_extra_fee": 0, "payment_methods": []}
    surcharge = float(settings.get("online_extra_fee") or 0)

    r_fam = requests.get(
        f"{SUPABASE_URL}/rest/v1/families?select=*,students(id,name,class_level,custom_monthly_fee,is_active)",
        headers=headers,
    )
    if not r_fam.ok:
        return jsonify({"error": "Could not load fee families."}), 502
    families = r_fam.json()

    r_inv = requests.get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices?month_year=eq.{current_month_name}&select=*",
        headers=headers,
    )
    if not r_inv.ok:
        return jsonify({"error": "Could not load monthly invoices."}), 502

    family_invoices = {}
    student_invoices = {}
    for invoice in r_inv.json():
        if invoice.get("student_id"):
            student_invoices[invoice["student_id"]] = invoice
        else:
            family_invoices[invoice["family_id"]] = invoice

    defaulters = []
    all_fees = []
    for f in families:
        f_id = f["id"]
        due_day = f.get("custom_due_day", 10)
        family_invoice = family_invoices.get(f_id)
        student_invoices_for_family = {
            student["id"]: student_invoices[student["id"]]
            for student in f.get("students", [])
            if student.get("is_active", True) and student["id"] in student_invoices
        }
        summary = summarize_family_fee(f, family_invoice, student_invoices_for_family)
        base_fee = summary["base_fee"]
        online_fee = base_fee + surcharge
        kids = [
            f"{s['name']} ({s['class_level']})"
            for s in f.get("students", [])
            if s.get("is_active", True)
        ]
        is_overdue = is_fee_overdue(f, family_invoice)
        days_overdue = (pkt_today().day - due_day) if is_overdue else 0

        fee_item = {
            "family_id": f_id,
            "guardian_name": f["guardian_name"],
            "guardian_phone": f["guardian_phone"],
            "whatsapp_opt_in": f.get("whatsapp_opt_in", True),
            "kids": kids,
            "base_fee": base_fee,
            "online_fee": online_fee,
            "amount_paid": summary["amount_paid"],
            "balance_due": summary["balance_due"],
            "billing_mode": summary["billing_mode"],
            "student_payments": summary["student_payments"],
            "due_day": due_day,
            "status": summary["status"],
            "payment_method": summary["payment_method"],
            "transaction_ref": (family_invoice or {}).get("transaction_ref"),
            "is_overdue": is_overdue,
            "days_overdue": days_overdue,
            "invoice_id": (family_invoice or {}).get("id"),
        }
        all_fees.append(fee_item)
        if is_overdue:
            defaulters.append(fee_item)

    return jsonify({
        "month_year": current_month_name,
        "online_extra_fee": surcharge,
        "fees": all_fees,
        "defaulters": defaulters,
        "settings": _sanitize_settings_for_admin(settings),
        "student_invoice_schema_ready": True,
    })


@app.route("/api/fees/mark-paid", methods=["POST"])
def set_fee_paid():
    data = request.json or {}
    family_id = data.get("family_id")
    student_id = data.get("student_id")
    is_paid = data.get("is_paid")
    payment_method = (data.get("payment_method") or "CASH").strip()
    if not family_id:
        return jsonify({"error": "Family id is required."}), 400
    if not isinstance(is_paid, bool):
        return jsonify({"error": "Paid status must be true or false."}), 400
    if not payment_method or len(payment_method) > 50:
        return jsonify({"error": "Select a valid payment method."}), 400

    family_response = requests.get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=get_headers(),
        params={
            "id": f"eq.{family_id}",
            "select": "id,custom_monthly_fee,custom_due_day,students(id,name,class_level,custom_monthly_fee,is_active)",
        },
    )
    if not family_response.ok:
        return jsonify({"error": "Could not load the family fee details."}), 502
    if not family_response.json():
        return jsonify({"error": "Family not found."}), 404
    family = family_response.json()[0]
    students = [s for s in family.get("students", []) if s.get("is_active", True)]
    billing_mode = family_billing_mode(family)
    month_year = resolve_fee_month_name(data.get("month") or data.get("month_year"))
    if not month_year:
        return jsonify({"error": "Invalid month format."}), 400
    family_invoice, error, status_code = find_fee_invoice(family_id, month_year)
    if error:
        return jsonify({"error": error}), status_code

    if student_id:
        if billing_mode != "STUDENT":
            return jsonify({
                "error": "Individual fee marking is available after every active sibling has an individual fee totaling the family fee."
            }), 409
        if family_invoice and family_invoice.get("status") == "PAID":
            return jsonify({"error": "The family invoice is already paid. Unmark the family before changing individual payments."}), 409
        student = next((item for item in students if item["id"] == student_id), None)
        if not student:
            return jsonify({"error": "Active student not found in this family."}), 404
        invoice_student_id = student_id
        amount = float(student.get("custom_monthly_fee") or 0)
    else:
        invoice_student_id = None
        amount = (
            sum(float(s.get("custom_monthly_fee") or 0) for s in students)
            if billing_mode == "STUDENT"
            else float(family.get("custom_monthly_fee") or 0)
        )

    surcharge = 0.0
    if is_paid and payment_method.upper() != "CASH":
        settings_response = requests.get(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=get_headers())
        if not settings_response.ok:
            return jsonify({"error": "Could not load the online payment surcharge."}), 502
        settings = settings_response.json()[0] if settings_response.json() else {}
        surcharge = _resolve_payment_method_surcharge(settings, payment_method)

    invoice_payload = {
        "due_date": pkt_today().isoformat(),
        "base_fee": amount,
        "online_surcharge": surcharge,
        "status": "PAID" if is_paid else "PENDING",
        "payment_method": payment_method if is_paid else None,
        "paid_at": datetime.now(timezone.utc).isoformat() if is_paid else None,
        "transaction_ref": None,
    }
    invoice, error, status_code = save_fee_invoice(family_id, month_year, invoice_student_id, invoice_payload)
    if error:
        return jsonify({"error": error}), status_code
    return jsonify({"success": True, "invoice": invoice, "billing_mode": billing_mode})


@app.route("/api/fees/receive-cash", methods=["POST"])
def receive_cash():
    data = request.json or {}
    family_id = data.get("family_id")
    amount = float(data.get("amount", 0))
    current_month_name = pkt_now().strftime("%B %Y")
    invoice_payload = {
        "family_id": family_id,
        "month_year": current_month_name,
        "due_date": pkt_today().isoformat(),
        "base_fee": amount,
        "online_surcharge": 0,
        "status": "PAID",
        "payment_method": "CASH",
        "paid_at": datetime.now(timezone.utc).isoformat(),
    }
    invoice, error, status_code = save_fee_invoice(family_id, current_month_name, None, invoice_payload)
    if error:
        return jsonify({"error": error}), status_code
    return jsonify({"success": True, "invoice": invoice})


@app.route("/api/fees/approve-online", methods=["POST"])
def approve_online():
    data = request.json or {}
    family_id = data.get("family_id")
    amount = float(data.get("amount", 0))
    surcharge = float(data.get("online_surcharge", 0))
    payment_method = (data.get("payment_method") or "ONLINE").strip()
    tx_ref = data.get("transaction_ref", "")
    current_month_name = pkt_now().strftime("%B %Y")
    invoice_payload = {
        "family_id": family_id,
        "month_year": current_month_name,
        "due_date": pkt_today().isoformat(),
        "base_fee": amount,
        "online_surcharge": surcharge,
        "status": "PAID",
        "payment_method": payment_method,
        "transaction_ref": tx_ref,
        "paid_at": datetime.now(timezone.utc).isoformat(),
    }
    invoice, error, status_code = save_fee_invoice(family_id, current_month_name, None, invoice_payload)
    if error:
        return jsonify({"error": error}), status_code
    return jsonify({"success": True, "invoice": invoice})


# ----------------- ANNOUNCEMENTS & TEMPLATES -----------------
@app.route("/api/announcements", methods=["GET", "POST"])
def handle_announcements():
    headers = get_headers()
    if request.method == "POST":
        data = request.json or {}
        raw_classes = data.get("target_classes")
        if isinstance(raw_classes, list) and raw_classes:
            cleaned = [str(c).strip() for c in raw_classes if str(c).strip()]
            if "ALL" in cleaned:
                target_list = ["ALL"]
            else:
                if any(c not in CLASS_LEVELS for c in cleaned):
                    return jsonify({"error": "Select valid announcement classes."}), 400
                target_list = sorted(set(cleaned), key=lambda c: CLASS_LEVELS.index(c))
        else:
            single = (data.get("target_class") or "ALL").strip()
            if single != "ALL" and single not in CLASS_LEVELS:
                return jsonify({"error": "Select a valid announcement class."}), 400
            target_list = [single]

        target_str = "ALL" if target_list == ["ALL"] else ", ".join(target_list)
        title = (data.get("title") or "").strip()
        message = (data.get("message") or "").strip()
        if not title or not message:
            return jsonify({"error": "Headline and message are required."}), 400

        payload = {"title": title, "message": message, "target_class": target_str}
        r = requests.post(f"{SUPABASE_URL}/rest/v1/announcements", headers=headers, json=payload)
        if not r.ok:
            return jsonify({"error": r.text}), r.status_code

        created = r.json()[0] if r.json() else payload
        _cache_invalidate("announcements_top10", "announcements_top30")
        push_sent = 0
        if data.get("send_push", True) and webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY:
            subs = load_push_subscriptions()
            if subs:
                if target_str == "ALL":
                    target_family_ids = {s.get("family_id") for s in subs if s.get("family_id")}
                else:
                    r_st = requests.get(
                        f"{SUPABASE_URL}/rest/v1/students",
                        headers=headers,
                        params={"is_active": "eq.true", "select": "family_id,class_level"},
                    )
                    target_set = set(target_list)
                    target_family_ids = {
                        row["family_id"]
                        for row in (r_st.json() if r_st.ok else [])
                        if row.get("family_id") and row.get("class_level") in target_set
                    }
                for fid in target_family_ids:
                    res = send_push_to_family(
                        fid,
                        f"Pearl Academy — {title}",
                        message,
                        url="/parent",
                        tag=f"ann-{created.get('id', 'notice')}",
                        preloaded_subs=subs,
                    )
                    push_sent += res.get("sent", 0)

        created["push_sent"] = push_sent
        return jsonify(created), 201

    r = requests.get(
        f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc",
        headers=headers,
    )
    if r.ok:
        return jsonify([a for a in r.json() if a.get("target_class") != SYS_STORE_CLASS])
    return jsonify([]), r.status_code


@app.route("/api/announcements/<ann_id>", methods=["DELETE"])
def delete_announcement(ann_id):
    r = requests.delete(f"{SUPABASE_URL}/rest/v1/announcements", headers=get_headers(), params={"id": f"eq.{ann_id}"})
    if r.ok:
        _cache_invalidate("announcements_top10", "announcements_top30")
        return jsonify({"success": True, "deleted": ann_id})
    return jsonify({"error": r.text}), r.status_code


ANN_TEMPLATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "announcement_templates.json")
DEFAULT_ANN_TEMPLATES = [
    {
        "id": "rain",
        "label": "Rainy Day Off",
        "title": "Rainy Day — Academy Closed Today",
        "message": "Assalam-o-Alaikum, due to heavy rain, Pearl Academy is closed today. Stay safe at home!",
    },
    {
        "id": "off_today",
        "label": "Academy Off Today",
        "title": "Academy Closed Today",
        "message": "Assalam-o-Alaikum, Pearl Academy is off today. Classes will resume as per normal schedule tomorrow.",
    },
    {
        "id": "holiday",
        "label": "Academy Off Tomorrow",
        "title": "Holiday Notice — Academy Off Tomorrow",
        "message": "Assalam-o-Alaikum, Pearl Academy will remain closed tomorrow. Classes will resume as per normal schedule.",
    },
    {
        "id": "test",
        "label": "Test Reminder",
        "title": "Class Test Reminder",
        "message": "Assalam-o-Alaikum, there is an important class test tomorrow. Please ensure your child comes prepared and on time.",
    },
    {
        "id": "timing",
        "label": "Timing Change",
        "title": "Academy Timing Update",
        "message": "Assalam-o-Alaikum, please note that academy timings have been updated. Kindly send and pick up your child according to the new schedule.",
    },
    {
        "id": "sunday",
        "label": "Sunday Class",
        "title": "Special Sunday Class",
        "message": "Assalam-o-Alaikum, a special class is scheduled for this Sunday at Pearl Academy. Attendance is mandatory.",
    },
]


def load_ann_templates():
    remote = supabase_kv_get("announcement_templates")
    if isinstance(remote, list) and remote:
        return remote
    if not os.path.exists(ANN_TEMPLATES_FILE):
        return [dict(t) for t in DEFAULT_ANN_TEMPLATES]
    try:
        with open(ANN_TEMPLATES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list) and data:
            return data
    except (OSError, ValueError):
        pass
    return [dict(t) for t in DEFAULT_ANN_TEMPLATES]


def save_ann_templates(templates):
    supabase_kv_set("announcement_templates", templates)
    try:
        with open(ANN_TEMPLATES_FILE, "w", encoding="utf-8") as f:
            json.dump(templates, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


@app.route("/api/announcement-templates", methods=["GET", "POST"])
def handle_ann_templates():
    templates = load_ann_templates()
    if request.method == "GET":
        return jsonify({"templates": templates})
    data = request.json or {}
    label = (data.get("label") or "").strip()
    title = (data.get("title") or "").strip()
    message = (data.get("message") or "").strip()
    if not label or not title or not message:
        return jsonify({"error": "Label, headline, and message are required."}), 400
    new_tpl = {"id": f"tpl-{secrets.token_hex(4)}", "label": label[:40], "title": title, "message": message}
    templates.append(new_tpl)
    save_ann_templates(templates)
    return jsonify({"template": new_tpl, "templates": templates}), 201


@app.route("/api/announcement-templates/<tpl_id>", methods=["PATCH", "DELETE"])
def modify_ann_template(tpl_id):
    templates = load_ann_templates()
    idx = next((i for i, t in enumerate(templates) if t.get("id") == tpl_id), None)
    if idx is None:
        return jsonify({"error": "Template not found."}), 404
    if request.method == "DELETE":
        templates.pop(idx)
        save_ann_templates(templates)
        return jsonify({"success": True, "templates": templates})
    data = request.json or {}
    label = (data.get("label") or templates[idx]["label"]).strip()
    title = (data.get("title") or templates[idx]["title"]).strip()
    message = (data.get("message") or templates[idx]["message"]).strip()
    if not label or not title or not message:
        return jsonify({"error": "Label, headline, and message are required."}), 400
    templates[idx] = {"id": tpl_id, "label": label[:40], "title": title, "message": message}
    save_ann_templates(templates)
    return jsonify({"template": templates[idx], "templates": templates})


# ----------------- QUIZZES & MARKS -----------------
@app.route("/api/quizzes", methods=["GET", "POST"])
def handle_quizzes():
    headers = get_headers()
    allowed_rooms = _get_teacher_allowed_rooms()
    if request.method == "POST":
        data = request.json or {}
        class_level = data.get("class_level")
        if class_level not in CLASS_LEVELS:
            return jsonify({"error": "Select a valid quiz class."}), 400
        payload = {
            "title": data.get("title"),
            "class_level": class_level,
            "subject": data.get("subject"),
            "total_marks": float(data.get("total_marks", 20)),
            "quiz_date": data.get("quiz_date", pkt_today().isoformat()),
        }
        if session.get("role") == "teacher" and session.get("teacher_id"):
            payload["created_by_teacher_id"] = session["teacher_id"]
        r = requests.post(f"{SUPABASE_URL}/rest/v1/quizzes", headers=headers, json=payload)
        if r.ok:
            return jsonify(r.json()[0]), 201
        return jsonify({"error": r.text}), r.status_code

    r = requests.get(f"{SUPABASE_URL}/rest/v1/quizzes?select=*,quiz_scores(*)&order=quiz_date.desc", headers=headers)
    if not r.ok:
        return jsonify([]), r.status_code
    quizzes = r.json()
    if allowed_rooms is not None:
        r_st = _sb_get(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=headers,
            params={"is_active": "eq.true", "select": "id,class_level,hall_name"},
        )
        allowed_set = set(allowed_rooms)
        room_students = [s for s in (r_st.json() if r_st.ok else []) if (s.get("hall_name") or "Primary") in allowed_set]
        allowed_student_ids = {s["id"] for s in room_students}
        allowed_classes = {s.get("class_level") for s in room_students if s.get("class_level")}
        tid = session.get("teacher_id")
        filtered_quizzes = []
        for q in quizzes:
            if q.get("class_level") in allowed_classes or (tid and q.get("created_by_teacher_id") == tid):
                q_copy = dict(q)
                q_copy["quiz_scores"] = [sc for sc in (q.get("quiz_scores") or []) if sc.get("student_id") in allowed_student_ids]
                filtered_quizzes.append(q_copy)
        return jsonify(filtered_quizzes)
    return jsonify(quizzes)


@app.route("/api/quizzes/<quiz_id>", methods=["PATCH", "DELETE"])
def modify_quiz(quiz_id):
    headers = get_headers()
    if request.method == "DELETE":
        r = requests.delete(f"{SUPABASE_URL}/rest/v1/quizzes", headers=headers, params={"id": f"eq.{quiz_id}"})
        if r.ok:
            return jsonify({"success": True, "deleted": quiz_id})
        return jsonify({"error": r.text}), r.status_code

    data = request.json or {}
    payload = {}
    if "title" in data:
        title = (data.get("title") or "").strip()
        if not title:
            return jsonify({"error": "Quiz title cannot be empty."}), 400
        payload["title"] = title
    if "subject" in data:
        subject = (data.get("subject") or "").strip()
        if not subject:
            return jsonify({"error": "Subject cannot be empty."}), 400
        payload["subject"] = subject
    if "class_level" in data:
        class_level = data.get("class_level")
        if class_level not in CLASS_LEVELS:
            return jsonify({"error": "Select a valid quiz class."}), 400
        payload["class_level"] = class_level
    if "total_marks" in data:
        try:
            total_marks = float(data.get("total_marks"))
        except (TypeError, ValueError):
            return jsonify({"error": "Total marks must be a number."}), 400
        if total_marks <= 0:
            return jsonify({"error": "Total marks must be greater than 0."}), 400
        payload["total_marks"] = total_marks
    if "quiz_date" in data:
        qdate = (data.get("quiz_date") or "").strip()
        try:
            date.fromisoformat(qdate)
        except ValueError:
            return jsonify({"error": "Invalid quiz date."}), 400
        payload["quiz_date"] = qdate

    if not payload:
        return jsonify({"error": "No valid fields to update."}), 400

    r = requests.patch(f"{SUPABASE_URL}/rest/v1/quizzes", headers=headers, params={"id": f"eq.{quiz_id}"}, json=payload)
    if r.ok:
        rows = r.json()
        return jsonify(rows[0] if rows else payload)
    return jsonify({"error": r.text}), r.status_code


@app.route("/api/quizzes/<quiz_id>/scores", methods=["POST"])
def save_quiz_scores(quiz_id):
    headers = get_headers()
    scores = (request.json or {}).get("scores", [])
    if not scores:
        return jsonify({"error": "Provide at least one student score."}), 400
    room_err = _verify_student_ids_in_allowed_rooms([s.get("student_id") for s in scores], headers)
    if room_err:
        return room_err
    payload = [
        {
            "quiz_id": quiz_id,
            "student_id": s["student_id"],
            "marks_obtained": float(s["marks_obtained"]),
            "teacher_remark": (s.get("teacher_remark") or "").strip(),
        }
        for s in scores
    ]

    upsert_headers = {**headers, "Prefer": "resolution=merge-duplicates,return=representation"}
    r = requests.post(
        f"{SUPABASE_URL}/rest/v1/quiz_scores",
        headers=upsert_headers,
        params={"on_conflict": "quiz_id,student_id"},
        json=payload,
    )
    if r.ok:
        if not app.config.get("TESTING") and webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY:
            def _notify_quiz_scores(q_id, score_rows):
                try:
                    hdrs = get_headers()
                    r_q = _sb_get(f"{SUPABASE_URL}/rest/v1/quizzes", headers=hdrs, params={"id": f"eq.{q_id}", "select": "title,subject,total_marks"})
                    quiz = r_q.json()[0] if (r_q.ok and r_q.json()) else {}
                    sids = [row["student_id"] for row in score_rows if row.get("student_id")]
                    if not sids:
                        return
                    r_st = _sb_get(f"{SUPABASE_URL}/rest/v1/students", headers=hdrs, params={"id": f"in.({','.join(sids)})", "select": "id,family_id,name"})
                    stu_map = {s["id"]: s for s in (r_st.json() if r_st.ok else [])}
                    all_subs = load_push_subscriptions()
                    q_title = quiz.get("title") or "Class Test"
                    q_subj = quiz.get("subject") or ""
                    q_total = quiz.get("total_marks") or 20
                    for row in score_rows:
                        stu = stu_map.get(row["student_id"])
                        if not stu or not stu.get("family_id"):
                            continue
                        marks = row["marks_obtained"]
                        marks_str = int(marks) if float(marks).is_integer() else marks
                        total_str = int(q_total) if float(q_total).is_integer() else q_total
                        send_push_to_family(
                            stu["family_id"],
                            f"Pearl Academy — Test Result ({stu.get('name', 'Student')})",
                            f"{stu.get('name', 'Student')} scored {marks_str}/{total_str} in {q_title}" + (f" ({q_subj})" if q_subj else "") + ".",
                            url="/parent",
                            tag=f"quiz-{q_id}-{stu['id']}",
                            preloaded_subs=all_subs,
                        )
                except Exception:
                    logging.exception("Failed sending quiz score push alerts")
            threading.Thread(target=_notify_quiz_scores, args=(quiz_id, payload), daemon=True).start()
        return jsonify({"success": True, "count": len(scores)})
    return jsonify({"error": r.text}), r.status_code


@app.route("/api/quizzes/<quiz_id>/scores/<student_id>", methods=["DELETE"])
def delete_quiz_score(quiz_id, student_id):
    headers = get_headers()
    room_err = _verify_student_ids_in_allowed_rooms([student_id], headers)
    if room_err:
        return room_err
    r = requests.delete(
        f"{SUPABASE_URL}/rest/v1/quiz_scores",
        headers=headers,
        params={"quiz_id": f"eq.{quiz_id}", "student_id": f"eq.{student_id}"},
    )
    if r.ok:
        return jsonify({"success": True})
    return jsonify({"error": r.text}), r.status_code


# ----------------- FLEXIBLE PAYMENT METHODS & OPTIONAL META WHATSAPP CLOUD API -----------------
def _normalize_payment_methods(raw_methods):
    """Validate and sanitize Admin-configured online payment methods (Cash is always built-in with Rs. 0)."""
    if not isinstance(raw_methods, list):
        return None, "payment_methods must be a list."
    cleaned = []
    for idx, item in enumerate(raw_methods):
        if not isinstance(item, dict):
            return None, "Each payment method must be an object."
        label = str(item.get("label") or "").strip()[:50]
        account_title = str(item.get("account_title") or "").strip()[:80]
        account_number = str(item.get("account_number") or "").strip()[:60]
        if not label:
            return None, f"Payment method #{idx + 1} requires a label (e.g. JazzCash, EasyPaisa, Bank)."
        if not account_number:
            return None, f"Payment method '{label}' requires an account number or IBAN."
        try:
            extra_fee = float(item.get("extra_fee", 0) or 0)
        except (TypeError, ValueError):
            return None, f"Extra fee for '{label}' must be a valid number."
        if not math.isfinite(extra_fee) or extra_fee < 0:
            return None, f"Extra fee for '{label}' must be zero or more."
        pm_id = str(item.get("id") or "").strip() or f"pm-{secrets.token_hex(4)}"
        cleaned.append({
            "id": pm_id[:40],
            "label": label,
            "account_title": account_title or "Pearl Academy",
            "account_number": account_number,
            "extra_fee": extra_fee,
            "enabled": bool(item.get("enabled", True)),
        })
    return cleaned, None


def _resolve_payment_method_surcharge(settings, payment_method):
    """Return exact surcharge for a payment method (Cash is always Rs. 0)."""
    method_str = str(payment_method or "CASH").strip()
    if not method_str or method_str.upper() == "CASH":
        return 0.0
    methods = (settings or {}).get("payment_methods") or []
    if isinstance(methods, list):
        target = method_str.lower()
        for m in methods:
            if not isinstance(m, dict):
                continue
            if str(m.get("id") or "").strip().lower() == target or str(m.get("label") or "").strip().lower() == target:
                try:
                    return max(0.0, float(m.get("extra_fee") or 0))
                except (TypeError, ValueError):
                    return 0.0
    try:
        return max(0.0, float((settings or {}).get("online_extra_fee") or 0))
    except (TypeError, ValueError):
        return 0.0


def _mask_secret(token: str) -> str:
    raw = str(token or "").strip()
    if not raw:
        return ""
    if len(raw) <= 4:
        return "••••••••"
    return f"••••••••{raw[-4:]}"


def _get_effective_whatsapp_config(settings=None):
    """Resolve Meta WhatsApp Cloud API config with Render env var fallback. Inactive by default."""
    s = settings if isinstance(settings, dict) else {}
    enabled = bool(s.get("whatsapp_enabled", False))
    phone_number_id = str(s.get("whatsapp_phone_number_id") or "").strip() or os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    access_token = str(s.get("whatsapp_access_token") or "").strip() or os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip()
    template_name = str(s.get("whatsapp_template_name") or "").strip() or os.environ.get("WHATSAPP_TEMPLATE_NAME", "").strip()
    query_contact = str(s.get("whatsapp_query_contact") or "").strip()
    configured = bool(phone_number_id and access_token and template_name)
    return {
        "enabled": enabled,
        "phone_number_id": phone_number_id,
        "access_token": access_token,
        "template_name": template_name,
        "query_contact": query_contact,
        "configured": configured,
    }


def _sanitize_settings_for_admin(settings):
    """NEVER return plain-text whatsapp_access_token to the browser; return masked preview + status flags."""
    s = dict(settings or {})
    eff = _get_effective_whatsapp_config(s)
    s.pop("whatsapp_access_token", None)
    s["whatsapp_enabled"] = eff["enabled"]
    s["whatsapp_phone_number_id"] = eff["phone_number_id"]
    s["whatsapp_template_name"] = eff["template_name"]
    s["whatsapp_query_contact"] = eff["query_contact"]
    s["whatsapp_has_token"] = bool(eff["access_token"])
    s["whatsapp_token_masked"] = _mask_secret(eff["access_token"])
    s["whatsapp_configured"] = eff["configured"]
    if not isinstance(s.get("payment_methods"), list):
        s["payment_methods"] = []
    return s


def format_pk_whatsapp_phone(phone: str) -> str:
    """Format Pakistani phone numbers into international Meta WhatsApp Cloud API format (923xxxxxxxxx)."""
    first = re.split(r"[,;/]+", str(phone or ""))[0].strip()
    digits = re.sub(r"\D", "", first)
    if digits.startswith("0092"):
        digits = "92" + digits[4:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = "92" + digits[1:]
    elif len(digits) == 10 and digits.startswith("3"):
        digits = "92" + digits
    if len(digits) == 12 and digits.startswith("923"):
        return digits
    return ""


def log_notification_delivery(family_id, channel, kind, title, body, status, provider_message_id=None, error_message=None):
    """Write a durable delivery audit row to Supabase notification_logs."""
    if not _supabase_kv_enabled():
        return False
    try:
        payload = {
            "family_id": family_id or None,
            "channel": channel,
            "kind": kind,
            "title": str(title or "")[:200],
            "body": str(body or "")[:1000],
            "status": status,
            "provider_message_id": provider_message_id,
            "error_message": str(error_message)[:500] if error_message else None,
        }
        r = requests.post(
            f"{SUPABASE_URL}/rest/v1/notification_logs",
            headers=get_headers(),
            json=payload,
            timeout=8,
        )
        return r.ok
    except Exception:
        logging.exception("Failed writing notification_logs entry")
        return False


def send_whatsapp_fee_template(to_phone, template_name, template_params, phone_number_id, access_token):
    """Send an approved Meta WhatsApp Cloud API utility template message (Fee Reminders ONLY)."""
    wa_to = format_pk_whatsapp_phone(to_phone)
    if not wa_to:
        return {"sent": False, "error": "Invalid Pakistani mobile number for WhatsApp."}
    url = f"https://graph.facebook.com/v21.0/{phone_number_id}/messages"
    body_params = [{"type": "text", "text": str(p or "")} for p in (template_params or [])]
    payload = {
        "messaging_product": "whatsapp",
        "to": wa_to,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": "en"},
            **({"components": [{"type": "body", "parameters": body_params}]} if body_params else {}),
        },
    }
    try:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=15,
        )
        data = resp.json() if resp.text.strip().startswith("{") else {}
        if resp.ok:
            msg_id = None
            msgs = data.get("messages")
            if isinstance(msgs, list) and msgs:
                msg_id = msgs[0].get("id")
            return {"sent": True, "provider_message_id": msg_id, "to": wa_to}
        err_obj = data.get("error") if isinstance(data, dict) else None
        err_msg = (err_obj.get("message") if isinstance(err_obj, dict) else None) or f"HTTP {resp.status_code}: {resp.text[:160]}"
        return {"sent": False, "error": err_msg, "to": wa_to}
    except Exception as exc:
        return {"sent": False, "error": str(exc)[:160], "to": wa_to}


def send_fee_reminder_notification(family, title, body, template_params=None, tag="pearl-fee", preloaded_subs=None, settings=None):
    """Unified Fee Reminder Dispatcher:
    1. Always delivers free App Push notification and logs to notification_logs.
    2. Calls Meta WhatsApp Cloud API ONLY when whatsapp_enabled=True, credentials are valid,
       and family.whatsapp_opt_in=True.
    """
    fid = (family or {}).get("id")
    push_res = send_push_to_family(
        fid,
        title,
        body,
        url="/parent",
        tag=tag,
        preloaded_subs=preloaded_subs,
    )
    push_status = "sent" if push_res.get("sent", 0) > 0 else ("skipped" if push_res.get("no_subscription") else "failed")
    log_notification_delivery(
        fid,
        "push",
        "fee",
        title,
        body,
        push_status,
        error_message="; ".join(push_res.get("errors") or []) or None,
    )

    wa_result = {"sent": 0, "skipped": True, "reason": "disabled"}
    eff = _get_effective_whatsapp_config(settings)
    if eff["enabled"]:
        if not eff["configured"]:
            wa_result = {"sent": 0, "skipped": True, "reason": "not_configured"}
        elif not bool((family or {}).get("whatsapp_opt_in", True)):
            wa_result = {"sent": 0, "skipped": True, "reason": "opted_out"}
        else:
            params = list(template_params or [])
            if eff["query_contact"] and eff["query_contact"] not in params:
                params.append(eff["query_contact"])
            res = send_whatsapp_fee_template(
                (family or {}).get("guardian_phone", ""),
                eff["template_name"],
                params,
                eff["phone_number_id"],
                eff["access_token"],
            )
            if res.get("sent"):
                wa_result = {"sent": 1, "skipped": False, "provider_message_id": res.get("provider_message_id")}
                log_notification_delivery(
                    fid,
                    "whatsapp",
                    "fee",
                    title,
                    body,
                    "sent",
                    provider_message_id=res.get("provider_message_id"),
                )
            else:
                wa_result = {"sent": 0, "skipped": False, "error": res.get("error")}
                log_notification_delivery(
                    fid,
                    "whatsapp",
                    "fee",
                    title,
                    body,
                    "failed",
                    error_message=res.get("error"),
                )

    return {**push_res, "whatsapp": wa_result}


# ----------------- SETTINGS -----------------
@app.route("/api/settings", methods=["GET", "POST"])
def handle_settings():
    headers = get_headers()
    if request.method == "POST":
        data = request.json or {}
        try:
            online_extra_fee = float(data.get("online_extra_fee", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "Online payment extra fee must be a valid amount."}), 400
        if not math.isfinite(online_extra_fee) or online_extra_fee < 0:
            return jsonify({"error": "Online payment extra fee must be zero or more."}), 400

        payload = {
            "online_extra_fee": online_extra_fee,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if "jazzcash_title" in data:
            payload["jazzcash_title"] = str(data.get("jazzcash_title") or "Pearl Academy").strip()
        if "jazzcash_number" in data:
            payload["jazzcash_number"] = str(data.get("jazzcash_number") or "").strip()
        if "easypaisa_title" in data:
            payload["easypaisa_title"] = str(data.get("easypaisa_title") or "Pearl Academy").strip()
        if "easypaisa_number" in data:
            payload["easypaisa_number"] = str(data.get("easypaisa_number") or "").strip()

        if "payment_methods" in data:
            cleaned_methods, pm_err = _normalize_payment_methods(data["payment_methods"])
            if pm_err:
                return jsonify({"error": pm_err}), 400
            payload["payment_methods"] = cleaned_methods

        # Optional Meta WhatsApp Cloud API settings (Fee Reminders ONLY)
        if "whatsapp_enabled" in data:
            payload["whatsapp_enabled"] = bool(data.get("whatsapp_enabled"))
        if "whatsapp_phone_number_id" in data:
            payload["whatsapp_phone_number_id"] = str(data.get("whatsapp_phone_number_id") or "").strip()
        if "whatsapp_template_name" in data:
            payload["whatsapp_template_name"] = str(data.get("whatsapp_template_name") or "").strip()
        if "whatsapp_query_contact" in data:
            payload["whatsapp_query_contact"] = str(data.get("whatsapp_query_contact") or "").strip()[:200]
        if data.get("clear_whatsapp_token"):
            payload["whatsapp_access_token"] = ""
        elif "whatsapp_access_token" in data:
            raw_tok = str(data.get("whatsapp_access_token") or "").strip()
            # Keep existing token if blank or masked placeholder was sent back
            if raw_tok and not raw_tok.startswith("••••"):
                payload["whatsapp_access_token"] = raw_tok

        r = requests.patch(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=headers, json=payload)
        if r.ok:
            _cache_invalidate("academy_settings")
            saved_row = r.json()[0] if r.json() else payload
            return jsonify(_sanitize_settings_for_admin(saved_row))
        return jsonify({"error": r.text}), r.status_code

    r = requests.get(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=headers)
    if r.ok and r.json():
        return jsonify(_sanitize_settings_for_admin(r.json()[0]))
    return jsonify({"error": "Could not load academy settings."}), 502


@app.route("/api/settings/test-whatsapp", methods=["POST"])
def test_whatsapp_settings():
    """Send a test WhatsApp fee reminder template using saved/env Meta credentials."""
    data = request.json or {}
    test_phone = (data.get("phone") or "").strip()
    if not format_pk_whatsapp_phone(test_phone):
        return jsonify({"error": "Enter a valid Pakistani mobile number (e.g. 03001234567)."}), 400

    settings, ok = get_cached_academy_settings(get_headers())
    if not ok:
        return jsonify({"error": "Could not load WhatsApp settings."}), 502
    eff = _get_effective_whatsapp_config(settings)
    if not eff["configured"]:
        return jsonify({"error": "Save your Meta Phone Number ID, Access Token, and Approved Template Name first."}), 400

    month_label = pkt_now().strftime("%B %Y")
    params = ["Test Parent", month_label, "Rs. 3,000", "10th"]
    if eff["query_contact"]:
        params.append(eff["query_contact"])

    res = send_whatsapp_fee_template(
        test_phone,
        eff["template_name"],
        params,
        eff["phone_number_id"],
        eff["access_token"],
    )
    log_notification_delivery(
        None,
        "whatsapp",
        "test",
        "Pearl Academy — Test WhatsApp Fee Reminder",
        f"Test template '{eff['template_name']}' to {res.get('to') or test_phone}",
        "sent" if res.get("sent") else "failed",
        provider_message_id=res.get("provider_message_id"),
        error_message=res.get("error"),
    )
    if res.get("sent"):
        return jsonify({"success": True, "to": res.get("to"), "provider_message_id": res.get("provider_message_id")})
    return jsonify({"error": res.get("error") or "WhatsApp test delivery failed."}), 502


# ----------------- MOBILE PARENT & STUDENT APIS -----------------
def _parent_auth_enforced():
    if app.config.get("TESTING") and not app.config.get("ENFORCE_AUTH_IN_TESTS"):
        return False
    return True


def _sanitize_family_for_parent(family):
    if not isinstance(family, dict):
        return family
    clean = {k: v for k, v in family.items() if k != "password"}
    if isinstance(clean.get("students"), list):
        clean["students"] = [
            {k: v for k, v in st.items() if k != "password"}
            for st in clean["students"]
            if isinstance(st, dict)
        ]
    return clean


def _sanitize_student_for_parent(student):
    if not isinstance(student, dict):
        return student
    clean = {k: v for k, v in student.items() if k != "password"}
    if isinstance(clean.get("families"), dict):
        clean["families"] = {k: v for k, v in clean["families"].items() if k != "password"}
    return clean


def _require_parent_family_id(requested_family_id=None, allow_staff=False):
    if allow_staff and session.get("role") in ("admin", "teacher"):
        fid = (requested_family_id or session.get("parent_family_id") or "").strip()
        return fid, None
    session_fid = (session.get("parent_family_id") or "").strip()
    if _parent_auth_enforced():
        if not session_fid:
            return None, (jsonify({"error": "Parent login required. Please sign in again."}), 401)
        if requested_family_id and str(requested_family_id).strip() != session_fid:
            return None, (jsonify({"error": "Access denied for this family account."}), 403)
        return session_fid, None
    fid = session_fid or (str(requested_family_id).strip() if requested_family_id else "")
    return fid, None


def _build_parent_portal_payload(family, headers):
    family = dict(family)
    family["students"] = [s for s in family.get("students", []) if s.get("is_active", True)]
    f_id = family["id"]
    current_month_name = pkt_now().strftime("%B %Y")
    due_day = family.get("custom_due_day", 10)

    def _fetch_settings():
        s, ok = get_cached_academy_settings(headers)
        return s if (ok and isinstance(s, dict)) else {}

    def _fetch_invoices():
        return _sb_get(
            f"{SUPABASE_URL}/rest/v1/fee_invoices?family_id=eq.{f_id}&month_year=eq.{current_month_name}&select=*",
            headers=headers,
        )

    def _fetch_announcements():
        cached_ann = _cache_get("announcements_top30")
        if cached_ann is not None:
            return cached_ann
        r_ann = _sb_get(
            f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc&limit=30",
            headers=headers,
        )
        anns = [a for a in (r_ann.json() if r_ann.ok else []) if a.get("target_class") != SYS_STORE_CLASS]
        if r_ann.ok:
            _cache_set("announcements_top30", anns, ttl_seconds=30)
        return anns

    if app.config.get("TESTING"):
        settings = _fetch_settings()
        r_inv = _fetch_invoices()
        raw_announcements = _fetch_announcements()
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_set = pool.submit(_fetch_settings)
            f_inv = pool.submit(_fetch_invoices)
            f_ann = pool.submit(_fetch_announcements)
            settings = f_set.result()
            r_inv = f_inv.result()
            raw_announcements = f_ann.result()

    family_classes = {
        (s.get("class_level") or "").strip()
        for s in family["students"]
        if (s.get("class_level") or "").strip()
    }
    announcements = [
        a for a in raw_announcements
        if (a.get("target_class") or "ALL").strip() == "ALL"
        or any(c.strip() in family_classes for c in str(a.get("target_class") or "").split(","))
    ][:10]

    surcharge = float(settings.get("online_extra_fee") or 0)
    if not r_inv.ok:
        return None, (jsonify({"error": "Could not load monthly billing."}), 502)
    inv_rows = r_inv.json()
    family_invoice = next((inv for inv in inv_rows if not inv.get("student_id")), None)
    student_invoices = {inv["student_id"]: inv for inv in inv_rows if inv.get("student_id")}
    summary = summarize_family_fee(family, family_invoice, student_invoices)
    student_payment_map = {p["student_id"]: p for p in summary["student_payments"]}
    for student in family["students"]:
        payment = student_payment_map.get(student["id"], {})
        student["fee_payment_status"] = payment.get("status", "PENDING")
        student["fee_payment_method"] = payment.get("payment_method")

    base_fee = summary["base_fee"]
    online_fee = base_fee + surcharge
    is_overdue = is_fee_overdue(family, family_invoice)
    days_overdue = (pkt_today().day - due_day) if is_overdue else 0

    clean_family = _sanitize_family_for_parent(family)
    # Never expose whatsapp secrets in parent portal settings
    safe_settings = {
        k: v for k, v in (settings or {}).items()
        if not str(k).startswith("whatsapp_")
    }
    return {
        "family": clean_family,
        "students": clean_family.get("students", []),
        "fee_info": {
            "month_year": current_month_name,
            "base_fee": base_fee,
            "online_fee": online_fee,
            "online_surcharge": surcharge,
            "due_day": due_day,
            "status": summary["status"],
            "billing_mode": summary["billing_mode"],
            "amount_paid": summary["amount_paid"],
            "balance_due": summary["balance_due"],
            "is_overdue": is_overdue,
            "days_overdue": days_overdue,
            "payment_method": summary["payment_method"],
            "transaction_ref": (family_invoice or {}).get("transaction_ref"),
        },
        "settings": safe_settings,
        "announcements": announcements,
    }, None


_login_attempts = {}
_login_attempts_lock = threading.Lock()


def _check_login_rate_limit(scope: str, limit: int = 15, window_seconds: int = 300):
    if app.config.get("TESTING") and not app.config.get("ENFORCE_RATE_LIMIT_IN_TESTS"):
        return False
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "unknown").split(",")[0].strip()
    key = f"{scope}:{ip}"
    now = time.time()
    with _login_attempts_lock:
        recent = [ts for ts in _login_attempts.get(key, []) if now - ts < window_seconds]
        _login_attempts[key] = recent
        return len(recent) >= limit


def _record_login_failure(scope: str, window_seconds: int = 300):
    if app.config.get("TESTING") and not app.config.get("ENFORCE_RATE_LIMIT_IN_TESTS"):
        return
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "unknown").split(",")[0].strip()
    key = f"{scope}:{ip}"
    now = time.time()
    with _login_attempts_lock:
        recent = [ts for ts in _login_attempts.get(key, []) if now - ts < window_seconds]
        recent.append(now)
        _login_attempts[key] = recent


def _clear_login_failures(scope: str):
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "unknown").split(",")[0].strip()
    with _login_attempts_lock:
        _login_attempts.pop(f"{scope}:{ip}", None)


@app.route("/api/parent/login", methods=["POST"])
def parent_login():
    if _check_login_rate_limit("parent"):
        return jsonify({"error": "Too many failed login attempts. Please wait a few minutes and try again."}), 429
    headers = get_headers()
    body = request.json or {}
    phone = (body.get("phone") or "").strip()
    provided_password = (body.get("password") or "").strip()

    normalized_input = phone_digits(phone)
    if len(normalized_input) < 7:
        return jsonify({"error": "Baraye meharbani durust mobile number darj karein (Enter a valid phone number)."}), 400
    if not provided_password:
        return jsonify({"error": "Password zaroori hai (Password is required)."}), 401

    search_tail = normalized_input[-10:]
    r = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families?guardian_phone=ilike.%25{search_tail}%25&select=*,students(*)",
        headers=headers,
    )
    if not r.ok or not r.json():
        _record_login_failure("parent")
        return jsonify({"error": "No family account found with this phone number. Please check with academy administration."}), 404

    family = None
    for cand in r.json():
        raw_phones = re.split(r"[,;/]+", str(cand.get("guardian_phone") or ""))
        if any(phone_digits(p) == normalized_input or phone_digits(p)[-10:] == search_tail for p in raw_phones if p.strip()):
            family = cand
            break
    if not family:
        _record_login_failure("parent")
        return jsonify({"error": "No family account found with this phone number. Please check with academy administration."}), 404

    stored_password = (family.get("password") or "").strip()
    if not stored_password or not hmac.compare_digest(provided_password.upper(), stored_password.upper()):
        _record_login_failure("parent")
        return jsonify({"error": "Ghalat Password! Baraye meharbani durust password darj karein (Incorrect Password)."}), 401

    _clear_login_failures("parent")
    payload, err_resp = _build_parent_portal_payload(family, headers)
    if err_resp:
        return err_resp

    session.permanent = True
    session["parent_family_id"] = family["id"]

    if app.config.get("TESTING"):
        try:
            record_parent_login(family["id"])
        except Exception:
            pass
    else:
        threading.Thread(target=record_parent_login, args=(family["id"],), daemon=True).start()

    return jsonify(payload)


@app.route("/api/parent/session", methods=["GET"])
def parent_session():
    family_id, err_resp = _require_parent_family_id()
    if err_resp:
        return err_resp
    if not family_id:
        return jsonify({"error": "Not signed in."}), 401

    headers = get_headers()
    r = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=headers,
        params={"id": f"eq.{family_id}", "select": "*,students(*)"},
    )
    if not r.ok:
        return jsonify({"error": "Could not load family account."}), 502
    rows = r.json()
    if not rows:
        session.pop("parent_family_id", None)
        return jsonify({"error": "Family account not found."}), 404

    payload, err_resp = _build_parent_portal_payload(rows[0], headers)
    if err_resp:
        return err_resp
    return jsonify(payload)


@app.route("/api/parent/logout", methods=["POST"])
def parent_logout():
    session.pop("parent_family_id", None)
    return jsonify({"success": True})


@app.route("/api/parent/submit-payment", methods=["POST"])
def parent_submit_payment():
    headers = get_headers()
    data = request.json or {}
    family_id, err_resp = _require_parent_family_id(data.get("family_id"))
    if err_resp:
        return err_resp
    if not family_id:
        return jsonify({"error": "Family id is required."}), 400
    method = (data.get("payment_method") or "ONLINE").strip()
    tx_ref = (data.get("transaction_ref") or "").strip()
    current_month_name = pkt_now().strftime("%B %Y")
    today_str = pkt_today().isoformat()

    r_fam = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families?id=eq.{family_id}&select=*,students(id,name,class_level,custom_monthly_fee,is_active)",
        headers=headers,
    )
    if not r_fam.ok or not r_fam.json():
        return jsonify({"error": "Family not found"}), 404
    fam = r_fam.json()[0]

    r_set = _sb_get(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=headers)
    settings = r_set.json()[0] if r_set.ok and r_set.json() else {}
    surcharge = _resolve_payment_method_surcharge(settings, method)

    r_inv = _sb_get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices?family_id=eq.{family_id}&month_year=eq.{current_month_name}&select=*",
        headers=headers,
    )
    if not r_inv.ok:
        return jsonify({"error": "Could not load monthly billing."}), 502
    invoices = r_inv.json()
    family_invoice = next((inv for inv in invoices if not inv.get("student_id")), None)
    student_invoices = {inv["student_id"]: inv for inv in invoices if inv.get("student_id")}
    summary = summarize_family_fee(fam, family_invoice, student_invoices)
    if summary["status"] == "PAID":
        return jsonify({"error": "This month's fee is already marked paid."}), 409
    base_fee = summary["balance_due"] if summary["status"] == "PARTIALLY_PAID" else summary["base_fee"]

    payload = {
        "family_id": family_id,
        "month_year": current_month_name,
        "due_date": today_str,
        "base_fee": base_fee,
        "online_surcharge": surcharge,
        "status": "VERIFICATION_PENDING",
        "payment_method": method,
        "transaction_ref": tx_ref,
    }
    existing, error, status_code = find_fee_invoice(family_id, current_month_name)
    if error:
        return jsonify({"error": error}), status_code
    if existing and existing.get("status") == "PAID":
        return jsonify({"error": "This month's family fee is already marked paid."}), 409
    invoice, error, status_code = save_fee_invoice(family_id, current_month_name, None, payload, allow_create=True)
    if error:
        return jsonify({"error": error}), status_code
    return jsonify({"success": True, "message": "Payment proof submitted! Admin will verify.", "invoice": invoice})


@app.route("/api/student/<student_id>/details")
def student_details(student_id):
    headers = get_headers()
    is_staff = session.get("role") in ("admin", "teacher")
    parent_fid = None
    if not is_staff:
        parent_fid, err_resp = _require_parent_family_id()
        if err_resp:
            return err_resp

    r_std = _sb_get(f"{SUPABASE_URL}/rest/v1/students?id=eq.{student_id}&select=*,families(*)", headers=headers)
    if not r_std.ok or not r_std.json():
        return jsonify({"error": "Student not found"}), 404
    student = r_std.json()[0]

    if not is_staff and _parent_auth_enforced():
        if str(student.get("family_id") or "") != str(parent_fid or ""):
            return jsonify({"error": "Access denied for this student."}), 403

    def _fetch_att():
        r_att = _sb_get(
            f"{SUPABASE_URL}/rest/v1/attendance?student_id=eq.{student_id}&order=attendance_date.desc&limit=366",
            headers=headers,
        )
        rows = r_att.json() if r_att.ok else []
        if is_staff:
            return [normalize_attendance_row(a) for a in rows]
        return [r for r in (normalize_attendance_row_for_parent(a) for a in rows) if r]

    def _fetch_scores():
        r_scores = _sb_get(
            f"{SUPABASE_URL}/rest/v1/quiz_scores?student_id=eq.{student_id}&select=*,quizzes(*)&order=created_at.desc",
            headers=headers,
        )
        return r_scores.json() if r_scores.ok else []

    def _fetch_anns():
        cached_ann = _cache_get("announcements_top30")
        if cached_ann is not None:
            return cached_ann
        r_ann = _sb_get(
            f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc&limit=30",
            headers=headers,
        )
        raw = [a for a in (r_ann.json() if r_ann.ok else []) if a.get("target_class") != SYS_STORE_CLASS]
        if r_ann.ok:
            _cache_set("announcements_top30", raw, ttl_seconds=30)
        return raw

    if app.config.get("TESTING"):
        attendance = _fetch_att()
        scores = _fetch_scores()
        raw_ann = _fetch_anns()
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_att = pool.submit(_fetch_att)
            f_sc = pool.submit(_fetch_scores)
            f_ann = pool.submit(_fetch_anns)
            attendance = f_att.result()
            scores = f_sc.result()
            raw_ann = f_ann.result()

    stu_cls = (student.get("class_level") or "").strip()
    announcements = [
        a for a in raw_ann
        if (a.get("target_class") or "ALL").strip() == "ALL"
        or stu_cls in [c.strip() for c in str(a.get("target_class") or "").split(",")]
    ][:10]

    return jsonify({
        "student": _sanitize_student_for_parent(student) if not is_staff else student,
        "attendance": attendance,
        "scores": scores,
        "announcements": announcements,
    })


@app.route("/api/families/<family_id>", methods=["PATCH", "DELETE"])
def update_family(family_id):
    if request.method == "DELETE":
        r = requests.delete(f"{SUPABASE_URL}/rest/v1/families", headers=get_headers(), params={"id": f"eq.{family_id}"})
        if r.ok:
            return jsonify({"success": True, "deleted": family_id})
        return jsonify({"error": r.text}), r.status_code

    data = request.json or {}
    payload = {}
    if "guardian_name" in data:
        payload["guardian_name"] = data["guardian_name"]
    if "guardian_phone" in data:
        phone_error = check_unique_guardian_phone(data["guardian_phone"], family_id)
        if phone_error:
            return phone_error
        payload["guardian_phone"] = data["guardian_phone"]
    if "address" in data:
        payload["address"] = data["address"]
    if "custom_monthly_fee" in data:
        payload["custom_monthly_fee"] = float(data["custom_monthly_fee"] or 0)
    if "custom_due_day" in data:
        due_day = int(data["custom_due_day"] or 10)
        if due_day < 1 or due_day > 31:
            return jsonify({"error": "Due day must be between 1 and 31."}), 400
        payload["custom_due_day"] = due_day
    if "password" in data:
        payload["password"] = str(data["password"] or "")
    if "parent_pin" in data:
        payload["parent_pin"] = str(data["parent_pin"] or "1234")
    if "whatsapp_opt_in" in data:
        payload["whatsapp_opt_in"] = bool(data["whatsapp_opt_in"])

    if not payload:
        return jsonify({"error": "No family fields provided"}), 400

    r = requests.patch(f"{SUPABASE_URL}/rest/v1/families?id=eq.{family_id}", headers=get_headers(), json=payload)
    if r.ok:
        if "password" in payload:
            student_response = requests.patch(
                f"{SUPABASE_URL}/rest/v1/students?family_id=eq.{family_id}",
                headers=get_headers(),
                json={"password": payload["password"]},
            )
            if not student_response.ok:
                return jsonify({"error": "Family saved, but linked student passwords could not be synchronized."}), 502
        return jsonify(payload)
    if r.status_code == 409:
        return jsonify({"error": "This guardian phone number is already used by another family."}), 409
    return jsonify({"error": r.text}), r.status_code


@app.route("/api/students/<student_id>", methods=["PATCH", "DELETE"])
def update_student(student_id):
    if request.method == "DELETE":
        r = requests.delete(f"{SUPABASE_URL}/rest/v1/students", headers=get_headers(), params={"id": f"eq.{student_id}"})
        if r.ok:
            return jsonify({"success": True, "deleted": student_id})
        return jsonify({"error": r.text}), r.status_code

    data = request.json or {}
    payload = {}
    allowed_fields = (
        "name",
        "class_level",
        "school_name",
        "subjects_mode",
        "selected_subjects",
        "hall_name",
        "is_active",
        "custom_monthly_fee",
    )
    for key in allowed_fields:
        if key not in data:
            continue
        if key == "custom_monthly_fee":
            fee = float(data[key] or 0)
            if fee < 0:
                return jsonify({"error": "Student fee cannot be negative."}), 400
            payload[key] = fee
        elif key == "class_level":
            if data[key] not in CLASS_LEVELS:
                return jsonify({"error": "Select a valid class."}), 400
            payload[key] = data[key]
        elif key == "subjects_mode":
            if data[key] not in ("ALL", "SPECIFIC"):
                return jsonify({"error": "Subjects mode must be ALL or SPECIFIC."}), 400
            payload[key] = data[key]
        elif key == "selected_subjects":
            if not isinstance(data[key], list):
                return jsonify({"error": "Selected subjects must be a list."}), 400
            payload[key] = data[key]
        elif key == "is_active":
            if not isinstance(data[key], bool):
                return jsonify({"error": "Active status must be true or false."}), 400
            payload[key] = data[key]
        else:
            payload[key] = data[key]

    if not payload:
        return jsonify({"error": "No student fields provided"}), 400

    r = requests.patch(f"{SUPABASE_URL}/rest/v1/students?id=eq.{student_id}", headers=get_headers(), json=payload)
    if r.ok:
        return jsonify(payload)
    return jsonify({"error": r.text}), r.status_code


# ----------------- SUNDAY SCHEDULE -----------------
SUNDAY_SCHEDULE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sunday_schedule.json")


def _validate_sunday_records(data):
    if not isinstance(data, list) or any(
        not isinstance(rec, dict)
        or not isinstance(rec.get("date"), str)
        or not isinstance(rec.get("id"), str)
        or not isinstance(rec.get("classes"), list)
        for rec in data
    ):
        raise ValueError("Sunday schedule data must be a list.")
    return data


def load_sunday_schedule():
    remote = supabase_kv_get("sunday_schedule")
    if isinstance(remote, list):
        return _validate_sunday_records(remote)
    if not os.path.exists(SUNDAY_SCHEDULE_FILE):
        return []
    with open(SUNDAY_SCHEDULE_FILE, "r", encoding="utf-8") as file:
        data = json.load(file)
    return _validate_sunday_records(data)


def save_sunday_schedule(records):
    supabase_kv_set("sunday_schedule", records)
    try:
        with open(SUNDAY_SCHEDULE_FILE, "w", encoding="utf-8") as file:
            json.dump(records, file, ensure_ascii=False, indent=2)
    except OSError:
        pass


@app.route("/api/sunday-schedule", methods=["GET", "POST", "DELETE"])
def sunday_schedule():
    try:
        records = load_sunday_schedule()
    except (OSError, ValueError):
        logging.exception("Could not read Sunday schedule")
        return jsonify({"error": "Sunday schedule data could not be read."}), 500

    if request.method == "GET":
        selected_date = (request.args.get("date") or "").strip()
        if selected_date:
            records = [r for r in records if r.get("date") == selected_date]
        return jsonify(records)

    if request.method == "DELETE":
        schedule_id = (request.json or {}).get("id")
        if not schedule_id:
            return jsonify({"error": "Schedule id is required."}), 400
        if not any(r.get("id") == schedule_id for r in records):
            return jsonify({"error": "Sunday schedule not found."}), 404
        records = [r for r in records if r.get("id") != schedule_id]
        save_sunday_schedule(records)
        return jsonify({"success": True})

    data = request.json or {}
    schedule_date = (data.get("date") or "").strip()
    classes = data.get("classes") or []
    note = (data.get("note") or "").strip()
    if not schedule_date:
        return jsonify({"error": "Sunday date is required"}), 400
    try:
        parsed_date = date.fromisoformat(schedule_date)
    except ValueError:
        return jsonify({"error": "Invalid date"}), 400
    if parsed_date.weekday() != 6:
        return jsonify({"error": "The selected date must be a Sunday"}), 400
    if not isinstance(classes, list) or not classes:
        return jsonify({"error": "Select at least one class."}), 400
    if set(str(item) for item in classes) - set(CLASS_LEVELS):
        return jsonify({"error": "Schedule contains an invalid class."}), 400

    record = {"id": schedule_date, "date": schedule_date, "classes": sorted(set(classes)), "note": note}
    records = [r for r in records if r.get("id") != schedule_date]
    records.append(record)
    records.sort(key=lambda r: r.get("date", ""))
    save_sunday_schedule(records)
    return jsonify(record), 201


# ----------------- ROOMS (HALLS) MANAGEMENT -----------------
HALLS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "halls.json")


def load_halls():
    remote = supabase_kv_get("halls")
    if isinstance(remote, list) and all(isinstance(h, str) and h.strip() for h in remote):
        data = remote
    else:
        if not os.path.exists(HALLS_FILE):
            return list(DEFAULT_HALLS)
        with open(HALLS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        if not isinstance(data, list) or not all(isinstance(h, str) and h.strip() for h in data):
            raise ValueError("Rooms data must be a list of non-empty strings.")
    cleaned = []
    seen = set()
    for h in data:
        name = h.strip()
        if name.lower() not in seen:
            seen.add(name.lower())
            cleaned.append(name)
    return cleaned or list(DEFAULT_HALLS)


def save_halls(halls):
    supabase_kv_set("halls", halls)
    try:
        with open(HALLS_FILE, "w", encoding="utf-8") as file:
            json.dump(halls, file, ensure_ascii=False, indent=2)
    except OSError:
        pass


@app.route("/api/halls", methods=["GET", "POST", "PATCH", "DELETE"])
def manage_halls():
    try:
        halls = load_halls()
    except (OSError, ValueError):
        logging.exception("Could not read rooms")
        return jsonify({"error": "Rooms configuration could not be read."}), 500

    if request.method == "GET":
        try:
            r = requests.get(f"{SUPABASE_URL}/rest/v1/students?is_active=eq.true&select=hall_name", headers=get_headers())
            if r.ok:
                existing_lower = {h.lower() for h in halls}
                for row in r.json():
                    hn = (row.get("hall_name") or "").strip()
                    if hn and hn.lower() not in existing_lower:
                        halls.append(hn)
                        existing_lower.add(hn.lower())
        except Exception:
            pass
        return jsonify({"halls": _filter_rooms_for_teacher(halls)})

    data = request.json or {}
    if request.method == "POST":
        name = (data.get("name") or "").strip()
        if not name or len(name) > 50:
            return jsonify({"error": "Room name is required (max 50 characters)."}), 400
        if any(h.lower() == name.lower() for h in halls):
            return jsonify({"error": f"Room '{name}' already exists."}), 409
        halls.append(name)
        save_halls(halls)
        return jsonify({"halls": halls, "added": name}), 201

    if request.method == "PATCH":
        old_name = (data.get("old_name") or "").strip()
        new_name = (data.get("new_name") or "").strip()
        if not old_name or not new_name or len(new_name) > 50:
            return jsonify({"error": "Both old_name and new_name are required (max 50 characters)."}), 400
        if old_name not in halls:
            return jsonify({"error": f"Room '{old_name}' not found."}), 404
        if old_name.lower() != new_name.lower() and any(h.lower() == new_name.lower() for h in halls):
            return jsonify({"error": f"Room '{new_name}' already exists."}), 409
        r = requests.patch(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=get_headers(),
            params={"hall_name": f"eq.{old_name}"},
            json={"hall_name": new_name},
        )
        if not r.ok:
            return jsonify({"error": f"Could not update students in '{old_name}': {r.text}"}), r.status_code
        halls = [new_name if h == old_name else h for h in halls]
        save_halls(halls)
        return jsonify({"halls": halls, "old_name": old_name, "new_name": new_name})

    if request.method == "DELETE":
        name = (data.get("name") or "").strip()
        if not name or name not in halls:
            return jsonify({"error": "Room not found."}), 404
        if len(halls) <= 1:
            return jsonify({"error": "Cannot delete the last remaining room."}), 400
        remaining = [h for h in halls if h != name]
        reassign_to = (data.get("reassign_to") or "").strip() or remaining[0]
        if reassign_to not in remaining:
            return jsonify({"error": f"Reassign target '{reassign_to}' is not a valid remaining room."}), 400
        r = requests.patch(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=get_headers(),
            params={"hall_name": f"eq.{name}"},
            json={"hall_name": reassign_to},
        )
        if not r.ok:
            return jsonify({"error": f"Could not reassign students from '{name}': {r.text}"}), r.status_code
        save_halls(remaining)
        return jsonify({"halls": remaining, "deleted": name, "reassigned_to": reassign_to})


@app.route("/api/halls/assign", methods=["POST"])
def assign_students_to_hall():
    data = request.json or {}
    student_ids = data.get("student_ids") or []
    hall_name = (data.get("hall_name") or "").strip()
    if not hall_name or len(hall_name) > 50:
        return jsonify({"error": "Valid hall_name is required."}), 400
    if not isinstance(student_ids, list) or not student_ids:
        return jsonify({"error": "Select at least one student to move."}), 400
    cleaned_ids = [str(sid).strip() for sid in student_ids if str(sid).strip()]
    if not cleaned_ids:
        return jsonify({"error": "Select at least one valid student."}), 400

    try:
        halls = load_halls()
        if not any(h.lower() == hall_name.lower() for h in halls):
            halls.append(hall_name)
            save_halls(halls)
    except (OSError, ValueError):
        pass

    r = requests.patch(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=get_headers(),
        params={"id": f"in.({','.join(cleaned_ids)})"},
        json={"hall_name": hall_name},
    )
    if not r.ok:
        return jsonify({"error": r.text}), r.status_code
    return jsonify({"updated": len(cleaned_ids), "hall_name": hall_name})


# ----------------- WEB PUSH NOTIFICATIONS (100% FREE VAPID) -----------------
PUSH_SUBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "push_subscriptions.json")
NOTIF_HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notifications_history.json")
SYS_STORE_CLASS = "__SYS_STORE__"


def _supabase_kv_enabled():
    if app.config.get("TESTING"):
        return False
    return bool(SUPABASE_URL and SUPABASE_KEY and "example.supabase.co" not in SUPABASE_URL)


def supabase_kv_get(key):
    if not _supabase_kv_enabled():
        return None
    try:
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=get_headers(),
            params={"target_class": f"eq.{SYS_STORE_CLASS}", "title": f"eq.{key}", "select": "id,message", "order": "created_at.asc", "limit": "1"},
            timeout=10,
        )
        if r.ok and r.json():
            return json.loads(r.json()[0].get("message") or "null")
    except Exception:
        pass
    return None


def supabase_kv_set(key, value):
    if not _supabase_kv_enabled():
        return False
    try:
        headers = get_headers()
        raw = json.dumps(value, ensure_ascii=False)
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=headers,
            params={"target_class": f"eq.{SYS_STORE_CLASS}", "title": f"eq.{key}", "select": "id", "order": "created_at.asc", "limit": "1"},
            timeout=10,
        )
        if r.ok and r.json():
            row_id = r.json()[0]["id"]
            pr = requests.patch(
                f"{SUPABASE_URL}/rest/v1/announcements",
                headers=headers,
                params={"id": f"eq.{row_id}"},
                json={"message": raw},
                timeout=10,
            )
            return pr.ok
        pr = requests.post(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=headers,
            json={"title": key, "message": raw, "target_class": SYS_STORE_CLASS},
            timeout=10,
        )
        return pr.ok
    except Exception:
        return False


def load_notif_history():
    remote = supabase_kv_get("parent_notif_history")
    if isinstance(remote, list):
        return remote
    if not os.path.exists(NOTIF_HISTORY_FILE):
        return []
    try:
        with open(NOTIF_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


_notif_history_lock = threading.Lock()


def append_notif_history(family_id, title, body, kind="fee"):
    if not family_id:
        return
    with _notif_history_lock:
        items = load_notif_history()
        items.insert(0, {
            "id": secrets.token_hex(8),
            "family_id": family_id,
            "kind": kind,
            "title": title,
            "body": body,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        trimmed = items[:250]
        supabase_kv_set("parent_notif_history", trimmed)
        try:
            with open(NOTIF_HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(trimmed, f, ensure_ascii=False, indent=2)
        except OSError:
            logging.exception("Could not save notification history")


_push_subs_lock = threading.Lock()
_push_table_state = {"available": None, "checked_at": 0.0}


def _push_table_available():
    if not _supabase_kv_enabled() or app.config.get("TESTING"):
        return False
    now = time.time()
    if _push_table_state["available"] is True:
        return True
    if _push_table_state["available"] is False and (now - _push_table_state["checked_at"]) < 60:
        return False
    try:
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/push_subscriptions",
            headers=get_headers(),
            params={"select": "endpoint", "limit": "1"},
            timeout=6,
        )
        ok = r.ok
        _push_table_state["available"] = ok
        _push_table_state["checked_at"] = now
        return ok
    except Exception:
        _push_table_state["available"] = False
        _push_table_state["checked_at"] = now
        return False


def _row_to_push_entry(row):
    sub = row.get("subscription")
    if not isinstance(sub, dict):
        sub = {"endpoint": row.get("endpoint"), "keys": {"p256dh": row.get("p256dh"), "auth": row.get("auth")}}
    return {
        "family_id": row.get("family_id"),
        "teacher_id": row.get("teacher_id"),
        "teacher_name": row.get("teacher_name"),
        "role": row.get("role") or ("teacher" if row.get("teacher_name") else "parent"),
        "subscription": sub,
        "updated_at": row.get("updated_at") or "",
    }


def _load_legacy_push_subscriptions():
    remote = supabase_kv_get("push_subscriptions")
    if isinstance(remote, list):
        return remote
    if not os.path.exists(PUSH_SUBS_FILE):
        return []
    try:
        with open(PUSH_SUBS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def load_push_subscriptions():
    if _push_table_available():
        try:
            r = requests.get(
                f"{SUPABASE_URL}/rest/v1/push_subscriptions",
                headers=get_headers(),
                params={"role": "eq.parent", "select": "family_id,endpoint,p256dh,auth,subscription,updated_at"},
                timeout=10,
            )
            if r.ok:
                return [_row_to_push_entry(row) for row in r.json() if row.get("endpoint")]
        except Exception:
            logging.exception("Failed reading push_subscriptions table")
    return _load_legacy_push_subscriptions()


def upsert_push_subscription(family_id, subscription):
    endpoint = subscription["endpoint"]
    keys = subscription.get("keys") or {}
    now_iso = datetime.now(timezone.utc).isoformat()
    if _push_table_available():
        try:
            upsert_headers = {**get_headers(), "Prefer": "resolution=merge-duplicates,return=representation"}
            r = requests.post(
                f"{SUPABASE_URL}/rest/v1/push_subscriptions",
                headers=upsert_headers,
                params={"on_conflict": "endpoint"},
                json={
                    "role": "parent",
                    "family_id": family_id,
                    "endpoint": endpoint,
                    "p256dh": keys.get("p256dh", ""),
                    "auth": keys.get("auth", ""),
                    "subscription": subscription,
                    "updated_at": now_iso,
                },
                timeout=10,
            )
            if r.ok:
                return True
        except Exception:
            logging.exception("Failed upserting into push_subscriptions table")

    with _push_subs_lock:
        subs = _load_legacy_push_subscriptions()
        subs = [s for s in subs if (s.get("subscription") or {}).get("endpoint") != endpoint]
        subs.append({"family_id": family_id, "subscription": subscription, "updated_at": now_iso})
        kv_enabled = _supabase_kv_enabled()
        kv_ok = supabase_kv_set("push_subscriptions", subs) if kv_enabled else False
        file_ok = False
        try:
            with open(PUSH_SUBS_FILE, "w", encoding="utf-8") as f:
                json.dump(subs, f, ensure_ascii=False, indent=2)
            file_ok = True
        except OSError:
            logging.exception("Could not write push_subscriptions.json")
        return bool(kv_ok if kv_enabled else file_ok)


def delete_push_endpoints(endpoints, family_id=None):
    ep_set = {e for e in (endpoints or []) if e}
    if not ep_set:
        return 0
    removed = 0
    if _push_table_available():
        for ep in ep_set:
            try:
                params = {"endpoint": f"eq.{ep}"}
                if family_id:
                    params["family_id"] = f"eq.{family_id}"
                r = requests.delete(f"{SUPABASE_URL}/rest/v1/push_subscriptions", headers=get_headers(), params=params, timeout=8)
                if r.ok:
                    rows = r.json() if r.text.strip().startswith("[") else []
                    removed += len(rows) if isinstance(rows, list) else (0 if family_id else 1)
            except Exception:
                pass
    with _push_subs_lock:
        subs = _load_legacy_push_subscriptions()
        before = len(subs)
        subs = [
            s for s in subs
            if not ((s.get("subscription") or {}).get("endpoint") in ep_set and (not family_id or s.get("family_id") == family_id))
        ]
        diff = before - len(subs)
        if diff > 0:
            removed += diff
            supabase_kv_set("push_subscriptions", subs)
            try:
                with open(PUSH_SUBS_FILE, "w", encoding="utf-8") as f:
                    json.dump(subs, f, ensure_ascii=False, indent=2)
            except OSError:
                pass
    return removed


def _deliver_single_push(sub_info, payload):
    endpoint = sub_info.get("endpoint")
    try:
        webpush(
            subscription_info=sub_info,
            data=payload,
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims={"sub": VAPID_EMAIL},
            ttl=3600,
            headers={"Urgency": "high"},
            timeout=10,
        )
        return "sent", endpoint, None
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        body_txt = ""
        try:
            body_txt = (getattr(exc, "response", None).text or "").strip()[:120]
        except Exception:
            pass
        detail = f"HTTP {status}: {body_txt or str(exc)[:120]}" if status else str(exc)[:140]
        if status in (404, 410):
            return "expired", endpoint, f"Expired device ({detail})"
        return "failed", endpoint, detail
    except Exception as exc:
        logging.exception("Web push failed")
        return "failed", endpoint, str(exc)[:140]


def send_push_to_family(family_id, title, body, url="/parent", tag="pearl-fee", preloaded_subs=None):
    tag_str = str(tag or "")
    if tag_str.startswith("ann-"):
        kind = "announcement"
    elif tag_str.startswith("absent-"):
        kind = "absent"
    elif tag_str.startswith("quiz-"):
        kind = "quiz"
    else:
        kind = "fee"
    if kind != "announcement":
        append_notif_history(family_id, title, body, kind=kind)
    if not (webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
        return {"sent": 0, "failed": 0, "no_subscription": 1, "errors": ["VAPID keys not configured on server."]}
    subs = preloaded_subs if preloaded_subs is not None else load_push_subscriptions()
    family_subs = [s for s in subs if s.get("family_id") == family_id and s.get("subscription")]
    if not family_subs:
        return {"sent": 0, "failed": 0, "no_subscription": 1, "errors": []}

    sent = 0
    failed = 0
    expired_endpoints = set()
    errors = []
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag})

    with ThreadPoolExecutor(max_workers=min(6, len(family_subs))) as pool:
        futures = [pool.submit(_deliver_single_push, item["subscription"], payload) for item in family_subs]
        for fut in futures:
            outcome, ep, err = fut.result()
            if outcome == "sent":
                sent += 1
            elif outcome == "expired":
                expired_endpoints.add(ep)
                failed += 1
                if err:
                    errors.append(err)
            else:
                failed += 1
                if err:
                    errors.append(err)

    if expired_endpoints:
        delete_push_endpoints(expired_endpoints)

    return {"sent": sent, "failed": failed, "no_subscription": 0, "errors": errors[:5]}


@app.route("/api/parent/push/public-key")
def push_public_key():
    return jsonify({
        "public_key": VAPID_PUBLIC_KEY,
        "enabled": bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY),
    })


@app.route("/api/parent/push/status", methods=["POST"])
def push_status():
    family_id, err_resp = _require_parent_family_id()
    if err_resp:
        return err_resp
    data = request.json or {}
    endpoint = (data.get("endpoint") or "").strip()
    enabled = bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)
    if not family_id or not endpoint:
        return jsonify({"subscribed": False, "enabled": enabled, "public_key": VAPID_PUBLIC_KEY})
    subs = load_push_subscriptions()
    is_saved = any(
        s.get("family_id") == family_id and (s.get("subscription") or {}).get("endpoint") == endpoint
        for s in subs
    )
    return jsonify({"subscribed": is_saved, "enabled": enabled, "public_key": VAPID_PUBLIC_KEY})


@app.route("/api/parent/push/subscribe", methods=["POST"])
def push_subscribe():
    data = request.json or {}
    family_id, err_resp = _require_parent_family_id(data.get("family_id"))
    if err_resp:
        return err_resp
    subscription = data.get("subscription")
    if not family_id or not isinstance(subscription, dict) or not subscription.get("endpoint"):
        return jsonify({"error": "family_id and valid push subscription are required."}), 400
    if not upsert_push_subscription(family_id, subscription):
        return jsonify({"error": "Could not save push subscription. Please try again."}), 502
    subs = load_push_subscriptions()
    return jsonify({"success": True, "count": len([s for s in subs if s.get("family_id") == family_id])}), 201


@app.route("/api/parent/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    is_staff = session.get("role") in ("admin", "teacher")
    parent_fid = (session.get("parent_family_id") or "").strip()
    if _parent_auth_enforced() and not (parent_fid or is_staff):
        return jsonify({"error": "Authentication required."}), 401
    data = request.json or {}
    endpoint = (data.get("endpoint") or "").strip()
    if not endpoint:
        return jsonify({"error": "endpoint is required."}), 400
    scoped_fid = None if is_staff else (parent_fid or None)
    removed = delete_push_endpoints([endpoint], family_id=scoped_fid)
    return jsonify({"success": True, "removed": removed})


@app.route("/api/parent/push/test-self", methods=["POST"])
def push_test_self():
    is_staff = session.get("role") in ("admin", "teacher")
    parent_fid = (session.get("parent_family_id") or "").strip()
    if _parent_auth_enforced() and not (parent_fid or is_staff):
        return jsonify({"error": "Authentication required."}), 401
    data = request.json or {}
    sub_info = data.get("subscription")
    portal_url = data.get("url") or "/parent"
    if not isinstance(sub_info, dict) or not sub_info.get("endpoint"):
        return jsonify({"error": "No push subscription found on this device."}), 400
    endpoint = str(sub_info.get("endpoint") or "").strip()
    if not endpoint.startswith("https://"):
        return jsonify({"error": "Invalid push endpoint."}), 400
    if _parent_auth_enforced():
        if is_staff:
            teacher_eps = {(s.get("subscription") or {}).get("endpoint") for s in load_teacher_push_subscriptions()}
            parent_eps = {(s.get("subscription") or {}).get("endpoint") for s in load_push_subscriptions()}
            if endpoint not in teacher_eps and endpoint not in parent_eps:
                return jsonify({"error": "Device subscription is not registered yet."}), 403
        else:
            family_eps = {
                (s.get("subscription") or {}).get("endpoint")
                for s in load_push_subscriptions()
                if s.get("family_id") == parent_fid
            }
            if endpoint not in family_eps:
                return jsonify({"error": "Device subscription does not belong to this family account."}), 403
    if not (webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
        return jsonify({"error": "Push notifications are not configured on the server."}), 500
    payload = json.dumps({
        "title": "Pearl Academy — Notifications Working!",
        "body": "Great! Your phone will now receive Pearl Academy alerts outside the app.",
        "url": portal_url,
        "tag": f"pearl-test-{int(time.time())}",
    })
    try:
        webpush(
            subscription_info=sub_info,
            data=payload,
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims={"sub": VAPID_EMAIL},
            ttl=3600,
            headers={"Urgency": "high"},
            timeout=10,
        )
        return jsonify({"success": True, "sent": 1})
    except Exception as exc:
        return jsonify({"error": f"Push delivery failed: {str(exc)[:160]}"}), 502


@app.route("/api/parent/notifications")
def parent_notifications():
    family_id, err_resp = _require_parent_family_id(request.args.get("family_id"), allow_staff=True)
    if err_resp:
        return err_resp
    if not family_id:
        return jsonify({"error": "family_id is required."}), 400

    headers = get_headers()
    results = []
    seen_keys = set()
    seen_absent_sigs = set()

    for item in load_notif_history():
        if item.get("family_id") == family_id:
            day_prefix = str(item.get("created_at", ""))[:10]
            key = (item.get("kind"), item.get("title"), item.get("body"), day_prefix)
            if key not in seen_keys:
                seen_keys.add(key)
                results.append(item)
                if item.get("kind") == "absent":
                    seen_absent_sigs.add((day_prefix, str(item.get("title") or "").lower(), str(item.get("body") or "").lower()))

    r_st = _sb_get(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=headers,
        params={"family_id": f"eq.{family_id}", "is_active": "eq.true", "select": "id,name,class_level"},
    )
    kids = r_st.json() if r_st.ok else []
    kid_classes = {k.get("class_level") for k in kids if k.get("class_level")}
    kid_map = {k["id"]: k for k in kids if k.get("id")}

    r_ann = _sb_get(f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc&limit=25", headers=headers)
    if r_ann.ok:
        for a in r_ann.json():
            if a.get("target_class") == SYS_STORE_CLASS:
                continue
            t_raw = (a.get("target_class") or "ALL").strip()
            t_list = [c.strip() for c in t_raw.split(",")]
            if t_raw == "ALL" or any(c in kid_classes for c in t_list):
                title = f"Pearl Academy — {a.get('title', 'Announcement')}"
                body = a.get("message", "")
                created_at = a.get("created_at") or ""
                key = ("announcement", title, body, str(created_at)[:10])
                if key not in seen_keys:
                    seen_keys.add(key)
                    results.append({
                        "id": f"ann-{a.get('id')}",
                        "family_id": family_id,
                        "kind": "announcement",
                        "title": a.get("title", "Announcement"),
                        "body": body,
                        "created_at": created_at,
                    })

    if kid_map:
        since_date = (pkt_today() - timedelta(days=14)).isoformat()
        r_abs = _sb_get(
            f"{SUPABASE_URL}/rest/v1/attendance",
            headers=headers,
            params={
                "student_id": f"in.({','.join(kid_map.keys())})",
                "status": "eq.ABSENT",
                "attendance_date": f"gte.{since_date}",
                "select": "id,student_id,attendance_date,created_at,marked_by",
                "order": "attendance_date.desc",
            },
        )
        if r_abs.ok:
            for raw_row in r_abs.json():
                row = normalize_attendance_row_for_parent(raw_row)
                if not row or row.get("status") != "ABSENT":
                    continue
                stu = kid_map.get(row.get("student_id"), {})
                stu_name = stu.get("name", "Student")
                att_day = str(row.get("attendance_date") or "")
                already_recorded = any(
                    (att_day in body_txt or day_p == att_day) and stu_name.lower() in (title_txt + " " + body_txt)
                    for (day_p, title_txt, body_txt) in seen_absent_sigs
                )
                if already_recorded:
                    continue
                results.append({
                    "id": f"abs-{row.get('id')}",
                    "family_id": family_id,
                    "kind": "absent",
                    "title": f"{stu_name} Marked Absent",
                    "body": f"{stu_name} ({stu.get('class_level', '')}) was marked Absent on {att_day}.",
                    "created_at": row.get("created_at") or f"{att_day}T00:00:00+00:00",
                })

    results.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return jsonify({"notifications": results[:30]})


@app.route("/api/fees/send-reminder", methods=["POST"])
def send_fee_push_reminder():
    data = request.json or {}
    family_id = (data.get("family_id") or "").strip()
    send_all = bool(data.get("send_all"))
    if not family_id and not send_all:
        return jsonify({"error": "Provide family_id or send_all=true."}), 400

    headers = get_headers()
    current_month = pkt_now().strftime("%B %Y")
    r_fam = requests.get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=headers,
        params={"select": "id,guardian_name,guardian_phone,custom_monthly_fee,custom_due_day,whatsapp_opt_in"},
    )
    r_inv = requests.get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices",
        headers=headers,
        params={"month_year": f"eq.{current_month}", "select": "family_id,student_id,status"},
    )
    if not r_fam.ok or not r_inv.ok:
        return jsonify({"error": "Could not load fee status for reminders."}), 502

    paid_family_ids = {inv["family_id"] for inv in r_inv.json() if not inv.get("student_id") and inv.get("status") == "PAID"}
    targets = r_fam.json()
    if family_id:
        targets = [f for f in targets if f["id"] == family_id]
    else:
        targets = [f for f in targets if float(f.get("custom_monthly_fee") or 0) > 0 and f["id"] not in paid_family_ids]

    settings, _ = get_cached_academy_settings(headers)
    all_subs = load_push_subscriptions()
    total_sent = 0
    total_failed = 0
    total_no_sub = 0
    total_wa_sent = 0
    all_errors = []
    for fam in targets:
        fee_amt = int(float(fam.get("custom_monthly_fee") or 0))
        due_day = int(fam.get("custom_due_day") or 10)
        due_label = format_ordinal_day(due_day)
        title = "Pearl Academy — Fee Reminder"
        body = f"Assalam-o-Alaikum, your {current_month} tuition fee (Rs. {fee_amt:,}) is due on the {due_label}. Please submit it on time."
        res = send_fee_reminder_notification(
            fam,
            title,
            body,
            template_params=[fam.get("guardian_name") or "Parent", current_month, f"Rs. {fee_amt:,}", due_label],
            tag=f"fee-{current_month}",
            preloaded_subs=all_subs,
            settings=settings,
        )
        total_sent += res["sent"]
        total_failed += res["failed"]
        total_no_sub += res["no_subscription"]
        total_wa_sent += (res.get("whatsapp") or {}).get("sent", 0)
        if res.get("errors"):
            all_errors.extend(res["errors"])
        wa_err = (res.get("whatsapp") or {}).get("error")
        if wa_err:
            all_errors.append(f"WhatsApp: {wa_err}")

    return jsonify({
        "targets": len(targets),
        "sent": total_sent,
        "whatsapp_sent": total_wa_sent,
        "failed": total_failed,
        "no_subscription": total_no_sub,
        "errors": all_errors[:5],
    })


# ----------------- AUTOMATIC DAILY DUE-DATE FEE REMINDERS -----------------
FEE_REMINDER_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fee_reminder_log.json")
PARENT_ACTIVITY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "parent_activity.json")


def load_parent_activity():
    remote = supabase_kv_get("parent_activity")
    if isinstance(remote, dict):
        return remote
    if not os.path.exists(PARENT_ACTIVITY_FILE):
        return {}
    try:
        with open(PARENT_ACTIVITY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def record_parent_login(family_id):
    if not family_id:
        return
    data = load_parent_activity()
    entry = data.get(family_id) or {}
    entry["last_login_at"] = datetime.now(timezone.utc).isoformat()
    entry["login_count"] = int(entry.get("login_count") or 0) + 1
    data[family_id] = entry
    supabase_kv_set("parent_activity", data)
    try:
        with open(PARENT_ACTIVITY_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass


def load_reminder_log():
    remote = supabase_kv_get("fee_reminder_log")
    if isinstance(remote, dict):
        return remote
    if not os.path.exists(FEE_REMINDER_LOG_FILE):
        return {}
    try:
        with open(FEE_REMINDER_LOG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_reminder_log(log_data):
    supabase_kv_set("fee_reminder_log", log_data)
    try:
        with open(FEE_REMINDER_LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(log_data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def run_due_date_auto_reminders(today=None):
    today = today or pkt_today()
    today_iso = today.isoformat()
    current_month = today.strftime("%B %Y")
    if not (SUPABASE_URL and SUPABASE_KEY):
        return {"checked": 0, "sent": 0, "whatsapp_sent": 0, "skipped_already_sent": 0}

    headers = get_headers()
    settings, _ = get_cached_academy_settings(headers)
    eff_wa = _get_effective_whatsapp_config(settings)
    push_ready = bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)
    if not push_ready and not (eff_wa["enabled"] and eff_wa["configured"]):
        return {"checked": 0, "sent": 0, "whatsapp_sent": 0, "skipped_already_sent": 0}

    r_fam = requests.get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=headers,
        params={"select": "id,guardian_name,guardian_phone,custom_monthly_fee,custom_due_day,whatsapp_opt_in"},
        timeout=15,
    )
    r_inv = requests.get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices",
        headers=headers,
        params={"month_year": f"eq.{current_month}", "select": "family_id,student_id,status"},
        timeout=15,
    )
    if not r_fam.ok or not r_inv.ok:
        return {"error": "Could not load fee status."}

    paid_family_ids = {inv["family_id"] for inv in r_inv.json() if not inv.get("student_id") and inv.get("status") == "PAID"}
    log_data = load_reminder_log()
    all_subs = load_push_subscriptions() if push_ready else []
    sent_today = 0
    wa_sent_today = 0
    skipped = 0
    checked = 0

    for fam in r_fam.json():
        fid = fam.get("id")
        fee_amt = float(fam.get("custom_monthly_fee") or 0)
        due_day = int(fam.get("custom_due_day") or 5)
        if fee_amt <= 0 or fid in paid_family_ids:
            continue
        if today.day < max(1, due_day - 5):
            continue
        checked += 1
        last_sent_iso = log_data.get(fid)
        if last_sent_iso:
            try:
                if (today - date.fromisoformat(last_sent_iso)).days < 2:
                    skipped += 1
                    continue
            except ValueError:
                if last_sent_iso == today_iso:
                    skipped += 1
                    continue

        due_label = format_ordinal_day(due_day)
        title = "Pearl Academy — Fee Reminder"
        body = f"Assalam-o-Alaikum, your {current_month} tuition fee (Rs. {int(fee_amt):,}) is due on the {due_label}. Please submit it."
        res = send_fee_reminder_notification(
            fam,
            title,
            body,
            template_params=[fam.get("guardian_name") or "Parent", current_month, f"Rs. {int(fee_amt):,}", due_label],
            tag=f"fee-auto-{today_iso}",
            preloaded_subs=all_subs,
            settings=settings,
        )
        wa_ok = (res.get("whatsapp") or {}).get("sent", 0) > 0
        if wa_ok:
            wa_sent_today += 1
        if res["sent"] > 0 or wa_ok:
            log_data[fid] = today_iso
            sent_today += 1

    if sent_today > 0:
        save_reminder_log(log_data)

    return {"date": today_iso, "checked": checked, "sent": sent_today, "whatsapp_sent": wa_sent_today, "skipped_already_sent": skipped}


@app.route("/api/fees/run-auto-reminders", methods=["POST"])
def trigger_auto_reminders():
    result = run_due_date_auto_reminders()
    if "error" in result:
        return jsonify(result), 502
    return jsonify(result)


# ----------------- DAILY TEACHER ATTENDANCE PUSH REMINDER (PKT UTC+5) -----------------
TEACHER_PUSH_SUBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "teacher_push_subscriptions.json")
TEACHER_REMINDER_SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "teacher_reminder_settings.json")
TEACHER_REMINDER_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "teacher_reminder_log.json")


def load_teacher_push_subscriptions():
    if _push_table_available():
        try:
            r = requests.get(
                f"{SUPABASE_URL}/rest/v1/push_subscriptions",
                headers=get_headers(),
                params={"role": "eq.teacher", "select": "teacher_id,teacher_name,endpoint,p256dh,auth,subscription,updated_at"},
                timeout=10,
            )
            if r.ok:
                return [_row_to_push_entry(row) for row in r.json() if row.get("endpoint")]
        except Exception:
            logging.exception("Failed reading teacher push_subscriptions table")
    remote = supabase_kv_get("teacher_push_subscriptions")
    if isinstance(remote, list):
        return remote
    if not os.path.exists(TEACHER_PUSH_SUBS_FILE):
        return []
    try:
        with open(TEACHER_PUSH_SUBS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_teacher_push_subscriptions(subs):
    supabase_kv_set("teacher_push_subscriptions", subs)
    try:
        with open(TEACHER_PUSH_SUBS_FILE, "w", encoding="utf-8") as f:
            json.dump(subs, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def load_teacher_reminder_settings():
    default = {"enabled": True, "time": "16:35"}
    remote = supabase_kv_get("teacher_reminder_settings")
    if isinstance(remote, dict) and remote.get("time"):
        return {"enabled": bool(remote.get("enabled", True)), "time": str(remote.get("time", "16:35"))}
    if os.path.exists(TEACHER_REMINDER_SETTINGS_FILE):
        try:
            with open(TEACHER_REMINDER_SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("time"):
                return {"enabled": bool(data.get("enabled", True)), "time": str(data.get("time", "16:35"))}
        except (OSError, ValueError):
            pass
    return default


def save_teacher_reminder_settings(cfg):
    clean = {"enabled": bool(cfg.get("enabled", True)), "time": str(cfg.get("time", "16:35")).strip() or "16:35"}
    supabase_kv_set("teacher_reminder_settings", clean)
    try:
        with open(TEACHER_REMINDER_SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return clean


def load_teacher_reminder_log():
    remote = supabase_kv_get("teacher_reminder_log")
    if isinstance(remote, dict):
        return remote
    if os.path.exists(TEACHER_REMINDER_LOG_FILE):
        try:
            with open(TEACHER_REMINDER_LOG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}
    return {}


def save_teacher_reminder_log(log_data):
    supabase_kv_set("teacher_reminder_log", log_data)
    try:
        with open(TEACHER_REMINDER_LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(log_data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def load_teacher_notif_history():
    remote = supabase_kv_get("teacher_notif_history")
    return remote if isinstance(remote, list) else []


def append_teacher_notif_history(title, body, kind="reminder"):
    items = load_teacher_notif_history()
    items.insert(0, {
        "id": secrets.token_hex(8),
        "kind": kind,
        "title": title,
        "body": body,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })
    supabase_kv_set("teacher_notif_history", items[:100])


def send_push_to_all_teachers(title, body, tag="teacher-att-reminder", record_history=True):
    if not (webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
        return {"sent": 0, "failed": 0, "total_devices": 0, "errors": ["VAPID keys not configured on server."]}
    subs = load_teacher_push_subscriptions()
    if not subs:
        return {"sent": 0, "failed": 0, "total_devices": 0, "errors": []}
    sent = 0
    failed = 0
    dead_endpoints = set()
    errors = []
    payload = json.dumps({"title": title, "body": body, "url": "/teacher", "tag": tag})
    for entry in subs:
        sub_info = entry.get("subscription")
        if not sub_info:
            continue
        outcome, ep, err = _deliver_single_push(sub_info, payload)
        if outcome == "sent":
            sent += 1
        elif outcome == "expired":
            failed += 1
            dead_endpoints.add(ep)
            if err:
                errors.append(err)
        else:
            failed += 1
            if err:
                errors.append(err)
    if dead_endpoints:
        delete_push_endpoints(dead_endpoints)
        cleaned = [s for s in subs if (s.get("subscription") or {}).get("endpoint") not in dead_endpoints]
        save_teacher_push_subscriptions(cleaned)
    if record_history and sent > 0:
        append_teacher_notif_history(title, body, kind="reminder")
    return {"sent": sent, "failed": failed, "total_devices": len(subs), "errors": errors[:5]}


def run_teacher_attendance_reminder(now_pkt=None):
    now_pkt = now_pkt or pkt_now()
    cfg = load_teacher_reminder_settings()
    if not cfg.get("enabled", True):
        return {"skipped": "disabled", "sent": 0}
    today_iso = now_pkt.date().isoformat()
    if now_pkt.weekday() == 6:
        try:
            sun_dates = {rec.get("date") for rec in load_sunday_schedule()}
            if today_iso not in sun_dates:
                return {"skipped": "sunday", "sent": 0}
        except Exception:
            return {"skipped": "sunday", "sent": 0}
    if now_pkt.strftime("%H:%M") < cfg.get("time", "16:35"):
        return {"skipped": "before_time", "sent": 0}
    log_data = load_teacher_reminder_log()
    if log_data.get("last_sent_date") == today_iso:
        return {"skipped": "already_sent_today", "sent": 0}
    if not load_teacher_push_subscriptions():
        return {"skipped": "no_subscriptions", "sent": 0}
    res = send_push_to_all_teachers(
        title="Pearl Academy — Attendance Reminder",
        body="Assalam-o-Alaikum, please take today's room attendance now!",
        tag=f"teacher-att-{today_iso}",
    )
    if res.get("sent", 0) > 0:
        log_data["last_sent_date"] = today_iso
        save_teacher_reminder_log(log_data)
    return {"date": today_iso, **res}


@app.route("/api/teacher/edit-names", methods=["PATCH"])
def teacher_edit_names():
    data = request.json or {}
    student_id = (data.get("student_id") or "").strip()
    family_id = (data.get("family_id") or "").strip()
    student_name = (data.get("student_name") or "").strip()
    guardian_name = (data.get("guardian_name") or "").strip()
    if not student_id and not family_id:
        return jsonify({"error": "student_id or family_id is required."}), 400
    if student_id and not student_name:
        return jsonify({"error": "Student name cannot be empty."}), 400
    if family_id and "guardian_name" in data and not guardian_name:
        return jsonify({"error": "Family name cannot be empty."}), 400

    headers = get_headers()
    # Strict room isolation for teachers: verify target student (or family) belongs to assigned rooms
    allowed_rooms = _get_teacher_allowed_rooms()
    if allowed_rooms is not None:
        if student_id:
            room_err = _verify_student_ids_in_allowed_rooms([student_id], headers)
            if room_err:
                return room_err
        if family_id:
            r_fs = _sb_get(
                f"{SUPABASE_URL}/rest/v1/students",
                headers=headers,
                params={"family_id": f"eq.{family_id}", "select": "id,hall_name"},
            )
            if not r_fs.ok:
                return jsonify({"error": "Could not verify family room access."}), 502
            allowed_set = set(allowed_rooms)
            if not any((row.get("hall_name") or "Primary") in allowed_set for row in r_fs.json()):
                return jsonify({"error": "Access denied: family has no students in your assigned room(s)."}), 403
    updated = {}
    if student_id and student_name:
        r_st = requests.patch(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=headers,
            params={"id": f"eq.{student_id}"},
            json={"name": student_name},
            timeout=15,
        )
        if not r_st.ok:
            return jsonify({"error": "Could not update student name."}), r_st.status_code
        updated["student_name"] = student_name
    if family_id and guardian_name:
        r_fam = requests.patch(
            f"{SUPABASE_URL}/rest/v1/families",
            headers=headers,
            params={"id": f"eq.{family_id}"},
            json={"guardian_name": guardian_name},
            timeout=15,
        )
        if not r_fam.ok:
            return jsonify({"error": "Could not update family name."}), r_fam.status_code
        updated["guardian_name"] = guardian_name
    return jsonify({"success": True, **updated})


@app.route("/api/teacher/notifications")
def teacher_notifications():
    results = [
        {
            "id": item.get("id") or secrets.token_hex(4),
            "kind": item.get("kind") or "reminder",
            "title": item.get("title") or "Attendance Reminder",
            "body": item.get("body") or "",
            "created_at": item.get("created_at") or "",
        }
        for item in load_teacher_notif_history()[:40]
    ]
    try:
        r_ann = requests.get(
            f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc&limit=20",
            headers=get_headers(),
            timeout=10,
        )
        if r_ann.ok:
            for a in r_ann.json():
                if a.get("target_class") == SYS_STORE_CLASS:
                    continue
                target = a.get("target_class") or "ALL"
                results.append({
                    "id": f"ann-{a.get('id', '')}",
                    "kind": "announcement",
                    "title": f"{a.get('title', 'Announcement')}" + ("" if target == "ALL" else f" ({target})"),
                    "body": a.get("message") or "",
                    "created_at": a.get("created_at") or "",
                })
    except Exception:
        pass
    results.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return jsonify({"notifications": results[:40]})


@app.route("/api/teacher/push/status", methods=["POST"])
def teacher_push_status():
    data = request.json or {}
    endpoint = (data.get("endpoint") or "").strip()
    enabled = bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)
    if not endpoint:
        return jsonify({"subscribed": False, "enabled": enabled, "public_key": VAPID_PUBLIC_KEY})
    subs = load_teacher_push_subscriptions()
    is_saved = any((s.get("subscription") or {}).get("endpoint") == endpoint for s in subs)
    return jsonify({"subscribed": is_saved, "enabled": enabled, "public_key": VAPID_PUBLIC_KEY})


@app.route("/api/teacher/push/subscribe", methods=["POST"])
def teacher_push_subscribe():
    data = request.json or {}
    subscription = data.get("subscription")
    if not isinstance(subscription, dict) or not subscription.get("endpoint"):
        return jsonify({"error": "Valid push subscription is required."}), 400
    teacher_name = session.get("teacher_name") or (data.get("teacher_name") or "Teacher").strip()
    teacher_id = session.get("teacher_id")
    endpoint = subscription["endpoint"]
    keys = subscription.get("keys") or {}
    now_iso = datetime.now(timezone.utc).isoformat()
    if _push_table_available():
        try:
            upsert_headers = {**get_headers(), "Prefer": "resolution=merge-duplicates,return=representation"}
            r = requests.post(
                f"{SUPABASE_URL}/rest/v1/push_subscriptions",
                headers=upsert_headers,
                params={"on_conflict": "endpoint"},
                json={
                    "role": "teacher",
                    "teacher_id": teacher_id,
                    "teacher_name": teacher_name,
                    "endpoint": endpoint,
                    "p256dh": keys.get("p256dh", ""),
                    "auth": keys.get("auth", ""),
                    "subscription": subscription,
                    "updated_at": now_iso,
                },
                timeout=10,
            )
            if r.ok:
                subs = load_teacher_push_subscriptions()
                return jsonify({"success": True, "count": len(subs)}), 201
        except Exception:
            logging.exception("Failed upserting teacher push subscription")
    subs = load_teacher_push_subscriptions()
    subs = [s for s in subs if (s.get("subscription") or {}).get("endpoint") != endpoint]
    subs.append({"teacher_id": teacher_id, "teacher_name": teacher_name, "subscription": subscription, "updated_at": now_iso})
    save_teacher_push_subscriptions(subs)
    return jsonify({"success": True, "count": len(subs)}), 201


@app.route("/api/teacher/push/unsubscribe", methods=["POST"])
def teacher_push_unsubscribe():
    data = request.json or {}
    endpoint = (data.get("endpoint") or "").strip()
    if not endpoint:
        return jsonify({"error": "endpoint is required."}), 400
    delete_push_endpoints([endpoint])
    subs = load_teacher_push_subscriptions()
    subs = [s for s in subs if (s.get("subscription") or {}).get("endpoint") != endpoint]
    save_teacher_push_subscriptions(subs)
    return jsonify({"success": True})


@app.route("/api/teacher-reminder-settings", methods=["GET", "POST"])
def handle_teacher_reminder_settings():
    if request.method == "POST":
        data = request.json or {}
        t_val = str(data.get("time") or "16:35").strip()
        if not re.match(r"^\d{2}:\d{2}$", t_val):
            return jsonify({"error": "Time must be in HH:MM format (e.g. 16:35)."}), 400
        hh, mm = map(int, t_val.split(":"))
        if hh > 23 or mm > 59:
            return jsonify({"error": "Enter a valid 24-hour time."}), 400
        return jsonify(save_teacher_reminder_settings({"enabled": bool(data.get("enabled", True)), "time": t_val}))

    cfg = load_teacher_reminder_settings()
    subs = load_teacher_push_subscriptions()
    teachers = sorted({s.get("teacher_name") or "Teacher" for s in subs})
    return jsonify({**cfg, "subscribed_devices": len(subs), "subscribed_teachers": teachers})


@app.route("/api/teacher-reminder/send-now", methods=["POST"])
def send_teacher_reminder_now():
    return jsonify(
        send_push_to_all_teachers(
            title="Pearl Academy — Attendance Reminder",
            body="Assalam-o-Alaikum, please take today's room attendance now!",
            tag=f"teacher-att-manual-{int(time.time())}",
        )
    )


_last_health_reminder_ts = 0.0
_last_health_fee_ts = 0.0
_health_reminder_lock = threading.Lock()


def _run_scheduled_reminders_async():
    global _last_health_reminder_ts, _last_health_fee_ts
    if app.config.get("TESTING"):
        return
    now_ts = time.time()
    run_teacher = False
    run_fee = False
    with _health_reminder_lock:
        if now_ts - _last_health_reminder_ts >= 60:
            _last_health_reminder_ts = now_ts
            run_teacher = True
        if now_ts - _last_health_fee_ts >= 1800:
            _last_health_fee_ts = now_ts
            run_fee = True
    if not (run_teacher or run_fee):
        return

    def _task():
        if run_teacher:
            try:
                run_teacher_attendance_reminder()
            except Exception:
                logging.exception("Health-triggered teacher reminder failed")
        if run_fee:
            try:
                run_due_date_auto_reminders()
            except Exception:
                logging.exception("Health-triggered fee reminder failed")

    threading.Thread(target=_task, daemon=True).start()


@app.route("/health")
def health_check():
    _run_scheduled_reminders_async()
    return jsonify({"status": "ok", "app": "pearl-academy"})


_reminder_worker_started = False
_reminder_lock_file = None


def _acquire_single_worker_lock():
    global _reminder_lock_file
    try:
        import fcntl

        lock_path = "/tmp/pearl_reminder_worker.lock"
        f = open(lock_path, "w")
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        _reminder_lock_file = f
        return True
    except ImportError:
        return True
    except OSError:
        return False


def _start_auto_reminder_worker():
    global _reminder_worker_started
    if _reminder_worker_started:
        return
    if not _acquire_single_worker_lock():
        return
    _reminder_worker_started = True

    def _loop():
        time.sleep(15)
        last_fee_check = 0.0
        while True:
            try:
                run_teacher_attendance_reminder()
            except Exception:
                logging.exception("Teacher attendance reminder worker failed")
            now_ts = time.time()
            if now_ts - last_fee_check >= 3600:
                last_fee_check = now_ts
                try:
                    run_due_date_auto_reminders()
                except Exception:
                    logging.exception("Auto fee reminder worker failed")
            time.sleep(60)

    threading.Thread(target=_loop, daemon=True).start()


if os.environ.get("RENDER") or "gunicorn" in os.environ.get("SERVER_SOFTWARE", "").lower():
    _start_auto_reminder_worker()


if __name__ == "__main__":
    if os.environ.get("ENABLE_LOCAL_REMINDERS") == "1" and (
        os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug
    ):
        _start_auto_reminder_worker()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=os.environ.get("FLASK_DEBUG", "1") == "1")
