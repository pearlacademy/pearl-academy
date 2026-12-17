import base64
import gzip
import hashlib
import ipaddress
import uuid
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from urllib.parse import urlparse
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
    g,
    abort,
    has_request_context,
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


def _static_asset_version():
    """Changes whenever a static file changes, so phones fetch fresh scripts after a deploy."""
    try:
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
        newest = max((os.path.getmtime(os.path.join(base, f)) for f in os.listdir(base)), default=0)
        return str(int(newest))
    except OSError:
        return "1"


STATIC_ASSET_VERSION = _static_asset_version()


@app.context_processor
def inject_static_asset_version():
    return {"asset_version": STATIC_ASSET_VERSION}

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
    "Nazra Quran",
    "Hifz-ul-Quran",
    "Tarjuma & Tafseer",
)
DEFAULT_HALLS = ["Primary", "Middle", "High", "Quran"]


def default_room_for_class(class_level: str) -> str:
    """Smart default room mapping for Pearls Science & Quran Academy (Admin can always override)."""
    cls = (class_level or "").strip()
    low = cls.lower()
    if any(k in low for k in ("quran", "nazra", "hifz", "tafseer", "tarjuma", "tajweed")):
        return "Quran"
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


def _friendly_supabase_error(response, fallback="Database request failed."):
    """Convert a failed Supabase REST response into a clean, user-friendly (message, status) tuple."""
    status = getattr(response, "status_code", 502) or 502
    raw_text = (getattr(response, "text", "") or "").strip()
    parsed = {}
    if raw_text.startswith("{"):
        try:
            parsed = json.loads(raw_text)
        except (TypeError, ValueError):
            parsed = {}
    msg = str(
        parsed.get("message")
        or parsed.get("error_description")
        or parsed.get("error")
        or ""
    ).strip()
    details = str(parsed.get("details") or "").strip()
    code = str(parsed.get("code") or "").strip()
    lower_all = f"{msg} {details} {raw_text}".lower()

    if code == "42501" or "permission denied for table" in lower_all:
        return (
            "Database table permissions are missing for service_role. "
            "Run the GRANT statements at the bottom of docs/supabase_schema.sql in Supabase SQL Editor.",
            503,
        )
    if status in (401, 403) or "invalid api key" in lower_all or "jwt" in lower_all:
        return (
            "Database connection is not configured yet (invalid Supabase API key). "
            "Paste your Supabase service_role key into .env (SUPABASE_KEY) and restart the server.",
            503,
        )
    if code == "23505" or "duplicate key" in lower_all:
        return ("A record with this value already exists.", 409)
    if code == "23503" or "foreign key" in lower_all:
        return ("Related record not found or still in use.", 400)
    if (
        code in ("PGRST205", "42P01")
        or "could not find the table" in lower_all
        or "does not exist" in lower_all
    ):
        return (
            "Database schema is incomplete (missing table or column). "
            "Run docs/supabase_schema.sql in Supabase SQL Editor.",
            500,
        )
    if msg:
        return (msg, status if 400 <= status < 500 else 502)
    return (fallback, status if 400 <= status < 500 else 502)


def _supabase_error_response(response, fallback="Database request failed."):
    msg, status = _friendly_supabase_error(response, fallback=fallback)
    return jsonify({"error": msg}), status


@app.errorhandler(requests.exceptions.Timeout)
def _handle_upstream_timeout(exc):
    logging.warning("Upstream request timeout on %s: %s", request.path, exc)
    if request.path.startswith("/api/"):
        return jsonify({"error": "Database request timed out. Please check your internet connection and try again."}), 504
    return "Service temporarily timed out. Please refresh and try again.", 504


@app.errorhandler(requests.exceptions.ConnectionError)
def _handle_upstream_connection_error(exc):
    logging.warning("Upstream connection error on %s: %s", request.path, exc)
    if request.path.startswith("/api/"):
        return jsonify({"error": "Could not connect to the database server. Please check your internet connection and SUPABASE_URL."}), 503
    return "Could not connect to the database server. Please check your connection.", 503


@app.errorhandler(requests.exceptions.RequestException)
def _handle_upstream_request_error(exc):
    logging.warning("Upstream request error on %s: %s", request.path, exc)
    if request.path.startswith("/api/"):
        return jsonify({"error": "Database communication error. Please try again."}), 502
    return "Database communication error. Please try again.", 502


@app.errorhandler(Exception)
def _handle_unexpected_exception(exc):
    from werkzeug.exceptions import HTTPException
    if isinstance(exc, HTTPException):
        if request.path.startswith("/api/"):
            return jsonify({"error": exc.description or exc.name}), exc.code
        return exc
    logging.exception("Unhandled server error on %s", request.path)
    if request.path.startswith("/api/"):
        return jsonify({"error": "An unexpected server error occurred. Please try again."}), 500
    return "An unexpected server error occurred. Please try again.", 500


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


def _sb_post(url, **kwargs):
    if app.config.get("TESTING"):
        return requests.post(url, **kwargs)
    kwargs.setdefault("timeout", 15)
    return _http_session.post(url, **kwargs)


def _sb_patch(url, **kwargs):
    if app.config.get("TESTING"):
        return requests.patch(url, **kwargs)
    kwargs.setdefault("timeout", 15)
    return _http_session.patch(url, **kwargs)


def _sb_delete(url, **kwargs):
    if app.config.get("TESTING"):
        return requests.delete(url, **kwargs)
    kwargs.setdefault("timeout", 15)
    return _http_session.delete(url, **kwargs)


def fetch_all(table, params=None, page_size=1000, max_pages=100):
    """Fetch every PostgREST page; return (rows, error) and fail rather than silently truncate."""
    rows = []
    base_params = dict(params or {})
    headers = get_headers()
    headers["Range-Unit"] = "items"
    for page in range(max_pages):
        start = page * page_size
        page_headers = {**headers, "Range": f"{start}-{start + page_size - 1}"}
        response = _sb_get(
            f"{SUPABASE_URL}/rest/v1/{table}" + ("?" if base_params else ""),
            headers=page_headers,
            params=base_params,
        )
        if not response.ok:
            return None, response
        page_rows = response.json()
        if not isinstance(page_rows, list):
            return None, "Database returned an invalid list response."
        rows.extend(page_rows)
        if len(page_rows) < page_size:
            return rows, None
    logging.error("Pagination safety cap reached for table %s (%s pages).", table, max_pages)
    return None, "The result is too large to load safely. Narrow the date range or filters and try again."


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
    """Generate a cryptographically secure, readable 8-char password (e.g. K7M4-P9X2)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    part1 = "".join(secrets.choice(alphabet) for _ in range(4))
    part2 = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"{part1}-{part2}"


def generate_unique_family_password() -> str:
    """Generate a family password guaranteed not to match any existing family password in Supabase."""
    existing = set()
    try:
        r = _sb_get(f"{SUPABASE_URL}/rest/v1/families?select=password", headers=get_headers())
        if r.ok:
            existing = {str(row.get("password") or "").strip().lower() for row in (r.json() or [])}
    except requests.RequestException:
        pass
    for _ in range(20):
        candidate = generate_password()
        if candidate.lower() not in existing:
            return candidate
    return f"{generate_password()}-{secrets.token_hex(2).upper()}"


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
        or (path == "/api/sunday-schedule" and request.method in ("GET", "POST", "DELETE"))
        or (path == "/api/halls" and request.method == "GET")
        or (path == "/api/classes" and request.method == "GET")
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


# On by default. Set the environment variable OVERDUE_MODE_ENABLED=0 to switch it off again.
OVERDUE_MODE_ENABLED = os.environ.get("OVERDUE_MODE_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def is_fee_overdue(family, invoice, today=None, month_name=None):
    """True when this month's tuition is unpaid and the due day has passed.

    A family with no invoice row yet is unpaid. A payment waiting for approval is not overdue."""
    if not OVERDUE_MODE_ENABLED:
        return False
    today = today or pkt_today()
    month = month_name or (invoice or {}).get("month_year") or today.strftime("%B %Y")
    if today.strftime("%B %Y") != month:
        return False
    if float((family or {}).get("custom_monthly_fee") or 0) <= 0:
        return False
    if (invoice or {}).get("status") in ("PAID", "VERIFICATION_PENDING"):
        return False
    due_day = int((family or {}).get("custom_due_day") or 10)
    return today.day > due_day


def family_billing_mode(family):
    if family.get("approved_shared_tuition"):
        return "FAMILY"
    students = [student for student in family.get("students", []) if student.get("is_active", True)]
    family_fee = float(family.get("custom_monthly_fee") or 0)
    student_fees = [float(student.get("custom_monthly_fee") or 0) for student in students]
    if students and all(fee > 0 for fee in student_fees) and abs(sum(student_fees) - family_fee) < 0.01:
        return "STUDENT"
    return "FAMILY"


def _family_is_billable(family):
    """False for a deactivated family, or one whose children are all deactivated.

    Such a family has nobody to bill, so fee lists and reminders leave it out. A family
    with no students on file at all is not touched by this rule."""
    if family.get("is_active") is False:
        return False
    students = family.get("students") or []
    return not students or any(student.get("is_active", True) for student in students)


def summarize_family_fee(family, family_invoice, student_invoices):
    students = [student for student in family.get("students", []) if student.get("is_active", True)]
    billing_mode = family_billing_mode(family)
    family_fee = float(family.get("custom_monthly_fee") or 0)
    base_fee = (
        sum(float(student.get("custom_monthly_fee") or 0) for student in students)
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

    paid_students = [
        payment for payment in student_payments
        if payment["status"] == "PAID"
    ] if billing_mode == "STUDENT" else []
    if family_paid:
        status = "PAID"
        amount_paid = base_fee
    elif billing_mode == "STUDENT" and students and len(paid_students) == len(students):
        status = "PAID"
        amount_paid = base_fee
    elif paid_students:
        status = "PARTIALLY_PAID"
        amount_paid = sum(payment["base_fee"] for payment in paid_students)
    else:
        status = (family_invoice or {}).get("status", "PENDING")
        amount_paid = base_fee if status == "PAID" else 0

    payment_methods = {
        payment["payment_method"]
        for payment in paid_students
        if payment["payment_method"]
    }
    payment_method = (
        family_invoice.get("payment_method") if family_paid
        else next(iter(payment_methods)) if len(payment_methods) == 1
        else "MIXED" if len(payment_methods) > 1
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


def _load_monthly_billing_family(family_id):
    family_response = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=get_headers(),
        params={
            "id": f"eq.{family_id}",
            "select": "id,custom_monthly_fee,custom_due_day,students(id,name,class_level,custom_monthly_fee,is_active)",
        },
    )
    if not family_response.ok:
        return None, "Could not load family fee details.", 502
    if not family_response.json():
        return None, "Family not found.", 404
    return family_response.json()[0], None, None


def _family_fee_summary_for_month(family_id, month_year):
    family, error, status = _load_monthly_billing_family(family_id)
    if error:
        return None, None, error, status
    family = _family_with_approved_tuition(family, month_year)
    invoice_response = _sb_get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices",
        headers=get_headers(),
        params={
            "family_id": f"eq.{family_id}",
            "month_year": f"eq.{month_year}",
            "select": "id,family_id,student_id,month_year,status,base_fee,online_surcharge,payment_method,transaction_ref,paid_at",
        },
    )
    if not invoice_response.ok and "student_id" in invoice_response.text and "does not exist" in invoice_response.text:
        invoice, error, status_code = find_fee_invoice(family_id, month_year)
        if error:
            return None, None, error, status_code
        invoices = [invoice] if invoice else []
    elif not invoice_response.ok:
        return None, None, "Could not load monthly invoice.", 502
    else:
        invoices = invoice_response.json()

    family_invoice = next((row for row in invoices if not row.get("student_id")), None)
    student_invoices = {row["student_id"]: row for row in invoices if row.get("student_id")}
    try:
        summary = summarize_family_fee(family, family_invoice, student_invoices)
    except (TypeError, ValueError, KeyError) as err:
        return None, None, f"Stored family fee data is invalid: {err}", 502
    return summary, family_invoice, None, None


def find_fee_invoice(family_id, month_year, student_id=None):
    select_fields = "id,family_id,student_id,month_year,status,base_fee,online_surcharge,payment_method,transaction_ref,paid_at"
    params = {
        "family_id": f"eq.{family_id}",
        "month_year": f"eq.{month_year}",
        "select": select_fields,
        "student_id": f"eq.{student_id}" if student_id else "is.null",
    }
    response = _sb_get(f"{SUPABASE_URL}/rest/v1/fee_invoices", headers=get_headers(), params=params)
    if not response.ok:
        err_msg, err_status = _friendly_supabase_error(response, "Could not process fee invoice.")
        return None, err_msg, err_status
    invoices = response.json()
    if len(invoices) > 1:
        return None, "Duplicate invoices exist for this family/student and month.", 409
    return (invoices[0] if invoices else None), None, None


def parse_money(value, allow_zero=True, max_rupees=10_000_000):
    if isinstance(value, bool) or value is None:
        raise ValueError("Enter a valid amount in rupees.")
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise ValueError("Enter a valid amount in rupees.") from None
    if not amount.is_finite():
        raise ValueError("Amount must be a finite number.")
    if amount < 0 or (not allow_zero and amount == 0):
        raise ValueError("Amount must be greater than zero." if not allow_zero else "Amount cannot be negative.")
    if amount > Decimal(max_rupees):
        raise ValueError(f"Amount cannot exceed Rs. {max_rupees:,}.")
    rounded = amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    if not allow_zero and rounded == 0:
        raise ValueError("Amount must be at least one rupee.")
    return int(rounded)


def require_json_object():
    """Return (dict, None) or (None, (response, 400)) ensuring request body is a JSON object."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, (jsonify({"error": "Request body must be a JSON object."}), 400)
    return data, None


def parse_text(value, field_name, *, required=False, max_len=200, min_len=0):
    if value is None:
        if required:
            raise ValueError(f"{field_name} is required.")
        return ""
    if isinstance(value, (bool, dict, list)):
        raise ValueError(f"{field_name} must be text.")
    text = str(value).strip()
    if required and not text:
        raise ValueError(f"{field_name} is required.")
    if min_len and len(text) < min_len:
        raise ValueError(f"{field_name} must be at least {min_len} characters.")
    if len(text) > max_len:
        raise ValueError(f"{field_name} cannot exceed {max_len} characters.")
    return text


_fee_invoice_save_lock = threading.RLock()


def save_fee_invoice(family_id, month_year, student_id, payload, allow_create=False, *, combined_payment_id=None):
    payload = dict(payload or {})
    try:
        if "base_fee" in payload:
            payload["base_fee"] = parse_money(payload["base_fee"])
        if "online_surcharge" in payload:
            payload["online_surcharge"] = parse_money(payload["online_surcharge"])
    except ValueError as err:
        return None, str(err), 400

    with _fee_invoice_save_lock:
        pending = _pending_combined_payment(family_id)
        if (pending and pending["tuition"] and pending["month"] == month_year
                and pending["id"] != combined_payment_id):
            return None, "Review the combined payment before changing this month's tuition.", 409
        existing, error, status_code = find_fee_invoice(family_id, month_year, student_id)
        if error:
            return None, error, status_code
        if not payload.get("status") == "PAID" and not existing and not allow_create:
            return None, None, None

        url = f"{SUPABASE_URL}/rest/v1/fee_invoices"
        if existing:
            response = _sb_patch(
                f"{url}?id=eq.{existing['id']}",
                headers=get_headers(),
                json=payload,
            )
        else:
            invoice_payload = {
                "family_id": family_id,
                "month_year": month_year,
                **payload,
            }
            if student_id:
                invoice_payload["student_id"] = student_id
            response = _sb_post(url, headers=get_headers(), json=invoice_payload)
            if not response.ok and response.status_code == 409:
                existing, error, status_code = find_fee_invoice(family_id, month_year, student_id)
                if error:
                    return None, error, status_code
                if existing:
                    response = _sb_patch(
                        f"{url}?id=eq.{existing['id']}",
                        headers=get_headers(),
                        json=payload,
                    )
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
    response = _sb_get(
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


TEACHER_META_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "teacher_meta.json")


def _normalize_teacher_subjects(raw_subjects):
    if not isinstance(raw_subjects, list):
        return []
    cleaned = []
    seen = set()
    for item in raw_subjects:
        val = str(item or "").strip()[:40]
        if not val or val.lower() in seen:
            continue
        seen.add(val.lower())
        cleaned.append(val)
        if len(cleaned) >= 15:
            break
    return cleaned


def load_teacher_meta():
    remote = supabase_kv_get("teacher_meta")
    if isinstance(remote, dict):
        return remote
    if os.path.exists(TEACHER_META_FILE):
        try:
            with open(TEACHER_META_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def save_teacher_meta(meta):
    supabase_kv_set("teacher_meta", meta)
    try:
        with open(TEACHER_META_FILE, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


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
        meta = load_teacher_meta()
        out = []
        for row in r.json():
            item = _sanitize_teacher_row(row)
            tmeta = meta.get(str(item.get("id") or "")) or {}
            item["subjects"] = _normalize_teacher_subjects(tmeta.get("subjects") or [])
            out.append(item)
        return jsonify(out)

    data = request.json or {}
    name = (data.get("name") or "").strip()
    phone_norm = phone_digits(data.get("phone"))
    password = (data.get("password") or "").strip()
    assigned_rooms = _normalize_assigned_rooms(data.get("assigned_rooms") or [])
    subjects = _normalize_teacher_subjects(data.get("subjects") or [])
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
    r = _sb_post(f"{SUPABASE_URL}/rest/v1/teachers", headers=headers, json=payload)
    if not r.ok:
        if r.status_code == 409:
            return jsonify({"error": "A teacher with this phone number already exists."}), 409
        return _supabase_error_response(r)
    created = r.json()[0] if r.json() else payload
    tid = str(created.get("id") or "")
    if tid and subjects:
        meta = load_teacher_meta()
        meta[tid] = {"subjects": subjects}
        save_teacher_meta(meta)
    _invalidate_teacher_cache()
    result = _sanitize_teacher_row(created)
    result["subjects"] = subjects
    return jsonify(result), 201


@app.route("/api/teachers/<teacher_id>", methods=["PATCH", "DELETE"])
def modify_teacher(teacher_id):
    headers = get_headers()
    if request.method == "DELETE":
        r = _sb_delete(f"{SUPABASE_URL}/rest/v1/teachers", headers=headers, params={"id": f"eq.{teacher_id}"})
        if r.ok:
            meta = load_teacher_meta()
            if str(teacher_id) in meta:
                meta.pop(str(teacher_id), None)
                save_teacher_meta(meta)
            _invalidate_teacher_cache(teacher_id)
            return jsonify({"success": True, "deleted": teacher_id})
        return _supabase_error_response(r)

    data = request.json or {}
    payload = {}
    has_subjects_update = "subjects" in data
    subjects_val = _normalize_teacher_subjects(data.get("subjects") or []) if has_subjects_update else None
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

    if not payload and not has_subjects_update:
        return jsonify({"error": "No teacher fields provided."}), 400

    updated = {"id": teacher_id}
    if payload:
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        r = _sb_patch(
            f"{SUPABASE_URL}/rest/v1/teachers",
            headers=headers,
            params={"id": f"eq.{teacher_id}"},
            json=payload,
        )
        if not r.ok:
            return _supabase_error_response(r)
        updated = r.json()[0] if r.json() else payload

    if has_subjects_update:
        meta = load_teacher_meta()
        meta[str(teacher_id)] = {"subjects": subjects_val}
        save_teacher_meta(meta)

    _invalidate_teacher_cache(teacher_id)
    res_obj = _sanitize_teacher_row(updated) if payload else {"id": teacher_id}
    res_obj["subjects"] = (
        subjects_val
        if has_subjects_update
        else _normalize_teacher_subjects((load_teacher_meta().get(str(teacher_id)) or {}).get("subjects") or [])
    )
    return jsonify(res_obj)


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
    return render_template(
        "parent_portal.html",
        vapid_public_key=VAPID_PUBLIC_KEY,
        push_enabled=bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY),
    )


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
        r_students = _sb_get(f"{SUPABASE_URL}/rest/v1/students?select=id,is_active", headers=headers)
        r_fam = _sb_get(f"{SUPABASE_URL}/rest/v1/families?select=id,custom_monthly_fee,custom_due_day", headers=headers)
        r_att = _sb_get(f"{SUPABASE_URL}/rest/v1/attendance?attendance_date=eq.{today_str}&select=status,marked_by", headers=headers)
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
        valid_classes = set(load_classes())
        raw_students = data.get("students")
        students_to_create = []
        if isinstance(raw_students, list) and raw_students:
            for item in raw_students:
                if not isinstance(item, dict):
                    continue
                sname = str(item.get("name") or "").strip()
                if not sname:
                    continue
                cls = str(item.get("class_level") or "Class 9").strip()
                if cls not in valid_classes:
                    return jsonify({"error": f"Invalid class '{cls}' for student '{sname}'."}), 400
                students_to_create.append({
                    "name": sname,
                    "class_level": cls,
                    "hall_name": str(item.get("hall_name") or "").strip() or default_room_for_class(cls),
                    "school_name": str(item.get("school_name") or "").strip(),
                    "subjects_mode": str(item.get("subjects_mode") or "ALL").strip(),
                    "selected_subjects": item.get("selected_subjects") or [],
                    "custom_monthly_fee": item.get("student_fee", 0) or 0,
                })
        elif data.get("student_name"):
            cls = str(data.get("class_level") or "Class 9").strip()
            if cls not in valid_classes:
                return jsonify({"error": "Select a valid student class."}), 400
            students_to_create.append({
                "name": str(data.get("student_name")).strip(),
                "class_level": cls,
                "hall_name": str(data.get("hall_name") or "").strip() or default_room_for_class(cls),
                "school_name": str(data.get("school_name") or "").strip(),
                "subjects_mode": str(data.get("subjects_mode") or "ALL").strip(),
                "selected_subjects": data.get("selected_subjects") or [],
                "custom_monthly_fee": data.get("student_fee", 0) or 0,
            })

        enrollment_mode = data.get("enrollment_mode", "LEGACY")
        if enrollment_mode not in ("LEGACY", "SUBJECT", "TEST_ONLY"):
            return jsonify({"error": "Invalid enrollment pricing mode."}), 400
        if enrollment_mode != "LEGACY":
            if not students_to_create:
                return jsonify({"error": "Add at least one student."}), 400
            plan = load_fee_plan()
            for student in students_to_create:
                subjects = student["selected_subjects"]
                if enrollment_mode == "SUBJECT":
                    result = fee_plan.compute_monthly_fee(plan, student["class_level"], subjects)
                    if not result["ok"]:
                        return jsonify({"error": f"{student['name']}: {result['error']}"}), 400
                    subjects = [line["subject"] for line in result["lines"]]
                    student["custom_monthly_fee"] = result["fee"]
                else:
                    if subjects:
                        try:
                            subjects = _validate_test_subjects(student["class_level"], subjects, plan)
                        except ValueError as err:
                            return jsonify({"error": f"{student['name']}: {err}"}), 400
                    student["custom_monthly_fee"] = 0
                student.update(subjects_mode="SPECIFIC", selected_subjects=subjects)
            family_fee = round(sum(st["custom_monthly_fee"] for st in students_to_create), 2)

        phone_error = check_unique_guardian_phone(data.get("guardian_phone"))
        if phone_error:
            return phone_error

        custom_pw = str(data.get("password") or "").strip()
        if custom_pw and len(custom_pw) < 4:
            return jsonify({"error": "Family password must be at least 4 characters (or leave blank to auto-generate)."}), 400
        password = custom_pw or generate_unique_family_password()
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
        r = _sb_post(f"{SUPABASE_URL}/rest/v1/families", headers=headers, json=fam_payload)
        if not r.ok:
            return _supabase_error_response(r)
        new_fam = r.json()[0]

        if students_to_create:
            std_rows = [
                {
                    "family_id": new_fam["id"],
                    "name": st["name"],
                    "class_level": st["class_level"],
                    "school_name": st["school_name"],
                    "subjects_mode": st["subjects_mode"],
                    "selected_subjects": st["selected_subjects"],
                    "hall_name": st["hall_name"],
                    "custom_monthly_fee": st["custom_monthly_fee"],
                    "password": password,
                }
                for st in students_to_create
            ]
            student_response = _sb_post(
                f"{SUPABASE_URL}/rest/v1/students", headers=headers, json=std_rows
            )
            if not student_response.ok:
                return _supabase_error_response(
                    student_response,
                    "Family was created, but student(s) could not be saved.",
                )
            created_students = student_response.json() if student_response.json() else []
            if enrollment_mode != "LEGACY":
                with _fee_store_lock:
                    student_pricing = load_student_pricing()
                    for student in created_students:
                        student_pricing[student["id"]] = {
                            "type": "TEST_ONLY" if enrollment_mode == "TEST_ONLY" else "TUITION",
                            "fee_mode": "SUBJECT" if enrollment_mode == "SUBJECT" else "LEGACY",
                        }
                    _fee_store_set("student_pricing", student_pricing)

        return jsonify(new_fam), 201

    r_fam = _sb_get(f"{SUPABASE_URL}/rest/v1/families?select=*,students(*)", headers=headers)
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
    fam_resp = _sb_post(f"{SUPABASE_URL}/rest/v1/families", headers=get_headers(), json=fam_payload)
    if not fam_resp.ok:
        return _supabase_error_response(fam_resp, "Could not create family.")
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
        std_resp = _sb_post(f"{SUPABASE_URL}/rest/v1/students", headers=get_headers(), json=student_payload)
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
        if class_level not in load_classes():
            return jsonify({"error": "Select a valid student class."}), 400
        if fee < 0:
            return jsonify({"error": "Student fee cannot be negative."}), 400
        family_response = _sb_get(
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
        r = _sb_post(f"{SUPABASE_URL}/rest/v1/students", headers=headers, json=std_payload)
        if r.ok:
            return jsonify(r.json()[0]), 201
        return _supabase_error_response(r)

    r_std = _sb_get(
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
        "Pearls Science & Quran Academy — Friendly Reminder",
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
            resp = _sb_post(
                f"{SUPABASE_URL}/rest/v1/attendance",
                headers=upsert_headers,
                params={"on_conflict": "attendance_date,student_id"},
                json=payload,
            )
            if resp.ok:
                _schedule_or_clear_partial_attendance_ping(att_date, marked_by, len(records), is_draft=True)
                return jsonify({"success": True, "draft": True, "count": len(records), "marked_by": marked_by})
            return _supabase_error_response(resp)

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
                        f"Pearls Science & Quran Academy — {sname} Absent",
                        f"Assalam-o-Alaikum, {sname} ({scls}) was marked Absent today ({day_iso}).",
                        url="/parent",
                        tag=f"absent-{stu.get('id')}-{day_iso}",
                        preloaded_subs=all_subs,
                    )
            except Exception:
                logging.exception("Failed sending absent push alerts")

        upsert_headers = {**headers, "Prefer": "resolution=merge-duplicates,return=representation"}
        resp = _sb_post(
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
        return _supabase_error_response(resp)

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

    r_std = _sb_get(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=headers,
        params={
            "is_active": "eq.true",
            "select": "id,name,class_level,hall_name,families(guardian_name,guardian_phone)",
            "order": "name.asc",
        },
    )
    r_att = _sb_get(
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

    class_order = {cls: idx for idx, cls in enumerate(load_classes())}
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
    r_set = _sb_get(f"{SUPABASE_URL}/rest/v1/academy_settings?select=*", headers=headers)
    if not r_set.ok:
        return jsonify({"error": "Could not load fee settings."}), 502
    settings = r_set.json()[0] if r_set.json() else {"online_extra_fee": 0, "payment_methods": []}
    surcharge = float(settings.get("online_extra_fee") or 0)

    r_fam = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families?select=*,students(id,name,class_level,custom_monthly_fee,is_active)",
        headers=headers,
    )
    if not r_fam.ok:
        return jsonify({"error": "Could not load fee families."}), 502
    families = r_fam.json()

    r_inv = _sb_get(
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
    enrollment_requests = _fee_store_get("parent_enrollment_requests", {})
    pricing = load_student_pricing()
    for f in families:
        f = _family_with_approved_tuition(f, current_month_name, enrollment_requests)
        if not _family_is_billable(f):
            continue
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
        # Paid child by child counts as paid too, so decide from the summary, not only the family invoice.
        is_overdue = (is_fee_overdue(f, family_invoice, month_name=current_month_name)
                      and summary["status"] not in ("PAID", "VERIFICATION_PENDING"))
        days_overdue = (pkt_today().day - due_day) if is_overdue else 0
        active_students = [student for student in f.get("students", []) if student.get("is_active", True)]
        test_only_family = bool(active_students) and all(
            pricing.get(student["id"], {}).get("type") == "TEST_ONLY" for student in active_students)

        fee_item = {
            "test_only_family": test_only_family,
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

    family_response = _sb_get(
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
        settings_response = _sb_get(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=get_headers())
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
        valid_classes = load_classes()
        raw_classes = data.get("target_classes")
        if isinstance(raw_classes, list) and raw_classes:
            cleaned = [str(c).strip() for c in raw_classes if str(c).strip()]
            if "ALL" in cleaned:
                target_list = ["ALL"]
            else:
                if any(c not in valid_classes for c in cleaned):
                    return jsonify({"error": "Select valid announcement classes."}), 400
                target_list = sorted(set(cleaned), key=lambda c: valid_classes.index(c))
        else:
            single = (data.get("target_class") or "ALL").strip()
            if single != "ALL" and single not in valid_classes:
                return jsonify({"error": "Select a valid announcement class."}), 400
            target_list = [single]

        target_str = "ALL" if target_list == ["ALL"] else ", ".join(target_list)
        title = (data.get("title") or "").strip()
        message = (data.get("message") or "").strip()
        if not title or not message:
            return jsonify({"error": "Headline and message are required."}), 400

        payload = {"title": title, "message": message, "target_class": target_str}
        r = _sb_post(f"{SUPABASE_URL}/rest/v1/announcements", headers=headers, json=payload)
        if not r.ok:
            return _supabase_error_response(r)

        created = r.json()[0] if r.json() else payload
        _cache_invalidate("announcements_top10", "announcements_top30")
        push_sent = 0
        if data.get("send_push", True) and webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY:
            subs = load_push_subscriptions()
            if subs:
                if target_str == "ALL":
                    target_family_ids = {s.get("family_id") for s in subs if s.get("family_id")}
                else:
                    r_st = _sb_get(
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
                        f"Pearls Science & Quran Academy — {title}",
                        message,
                        url="/parent",
                        tag=f"ann-{created.get('id', 'notice')}",
                        preloaded_subs=subs,
                    )
                    push_sent += res.get("sent", 0)

        created["push_sent"] = push_sent
        return jsonify(created), 201

    r = _sb_get(
        f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc",
        headers=headers,
    )
    if r.ok:
        return jsonify([a for a in r.json() if a.get("target_class") != SYS_STORE_CLASS])
    return jsonify([]), r.status_code


@app.route("/api/announcements/<ann_id>", methods=["DELETE"])
def delete_announcement(ann_id):
    r = _sb_delete(f"{SUPABASE_URL}/rest/v1/announcements", headers=get_headers(), params={"id": f"eq.{ann_id}"})
    if r.ok:
        _cache_invalidate("announcements_top10", "announcements_top30")
        return jsonify({"success": True, "deleted": ann_id})
    return _supabase_error_response(r)


ANN_TEMPLATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "announcement_templates.json")
DEFAULT_ANN_TEMPLATES = [
    {
        "id": "rain",
        "label": "Rainy Day Off",
        "title": "Rainy Day — Academy Closed Today",
        "message": "Assalam-o-Alaikum, due to heavy rain, Pearls Science & Quran Academy is closed today. Stay safe at home!",
    },
    {
        "id": "off_today",
        "label": "Academy Off Today",
        "title": "Academy Closed Today",
        "message": "Assalam-o-Alaikum, Pearls Science & Quran Academy is off today. Classes will resume as per normal schedule tomorrow.",
    },
    {
        "id": "holiday",
        "label": "Academy Off Tomorrow",
        "title": "Holiday Notice — Academy Off Tomorrow",
        "message": "Assalam-o-Alaikum, Pearls Science & Quran Academy will remain closed tomorrow. Classes will resume as per normal schedule.",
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
        "message": "Assalam-o-Alaikum, a special class is scheduled for this Sunday at Pearls Science & Quran Academy. Attendance is mandatory.",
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
        if class_level not in load_classes():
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
        r = _sb_post(f"{SUPABASE_URL}/rest/v1/quizzes", headers=headers, json=payload)
        if r.ok:
            return jsonify(r.json()[0]), 201
        return _supabase_error_response(r)

    r = _sb_get(f"{SUPABASE_URL}/rest/v1/quizzes?select=*,quiz_scores(*)&order=quiz_date.desc", headers=headers)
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
        r = _sb_delete(f"{SUPABASE_URL}/rest/v1/quizzes", headers=headers, params={"id": f"eq.{quiz_id}"})
        if r.ok:
            return jsonify({"success": True, "deleted": quiz_id})
        return _supabase_error_response(r)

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
        if class_level not in load_classes():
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

    r = _sb_patch(f"{SUPABASE_URL}/rest/v1/quizzes", headers=headers, params={"id": f"eq.{quiz_id}"}, json=payload)
    if r.ok:
        rows = r.json()
        return jsonify(rows[0] if rows else payload)
    return _supabase_error_response(r)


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
    r = _sb_post(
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
                            f"Pearls Science & Quran Academy — Test Result ({stu.get('name', 'Student')})",
                            f"{stu.get('name', 'Student')} scored {marks_str}/{total_str} in {q_title}" + (f" ({q_subj})" if q_subj else "") + ".",
                            url="/parent",
                            tag=f"quiz-{q_id}-{stu['id']}",
                            preloaded_subs=all_subs,
                        )
                except Exception:
                    logging.exception("Failed sending quiz score push alerts")
            threading.Thread(target=_notify_quiz_scores, args=(quiz_id, payload), daemon=True).start()
        return jsonify({"success": True, "count": len(scores)})
    return _supabase_error_response(r)


@app.route("/api/quizzes/<quiz_id>/scores/<student_id>", methods=["DELETE"])
def delete_quiz_score(quiz_id, student_id):
    headers = get_headers()
    room_err = _verify_student_ids_in_allowed_rooms([student_id], headers)
    if room_err:
        return room_err
    r = _sb_delete(
        f"{SUPABASE_URL}/rest/v1/quiz_scores",
        headers=headers,
        params={"quiz_id": f"eq.{quiz_id}", "student_id": f"eq.{student_id}"},
    )
    if r.ok:
        return jsonify({"success": True})
    return _supabase_error_response(r)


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
            "account_title": account_title or "Pearls Science & Quran Academy",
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
        r = _sb_post(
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
            payload["jazzcash_title"] = str(data.get("jazzcash_title") or "Pearls Science & Quran Academy").strip()
        if "jazzcash_number" in data:
            payload["jazzcash_number"] = str(data.get("jazzcash_number") or "").strip()
        if "easypaisa_title" in data:
            payload["easypaisa_title"] = str(data.get("easypaisa_title") or "Pearls Science & Quran Academy").strip()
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

        if "allow_teacher_sunday_schedule" in data:
            perms = load_teacher_permissions()
            perms["allow_teacher_sunday_schedule"] = bool(data.get("allow_teacher_sunday_schedule"))
            save_teacher_permissions(perms)

        r = _sb_patch(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=headers, json=payload)
        if r.ok:
            _cache_invalidate("academy_settings")
            saved_row = r.json()[0] if r.json() else payload
            sanitized = _sanitize_settings_for_admin(saved_row)
            sanitized["allow_teacher_sunday_schedule"] = bool(
                load_teacher_permissions().get("allow_teacher_sunday_schedule", True)
            )
            return jsonify(sanitized)
        return _supabase_error_response(r)

    r = _sb_get(f"{SUPABASE_URL}/rest/v1/academy_settings?id=eq.1", headers=headers)
    if r.ok and r.json():
        sanitized = _sanitize_settings_for_admin(r.json()[0])
        sanitized["allow_teacher_sunday_schedule"] = bool(
            load_teacher_permissions().get("allow_teacher_sunday_schedule", True)
        )
        return jsonify(sanitized)
    return _supabase_error_response(r, "Could not load academy settings.")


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
        "Pearls Science & Quran Academy — Test WhatsApp Fee Reminder",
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
    enrollment_requests = _fee_store_get("parent_enrollment_requests", {})
    billed_family = _family_with_approved_tuition(family, current_month_name, enrollment_requests)
    summary = summarize_family_fee(billed_family, family_invoice, student_invoices)
    student_payment_map = {p["student_id"]: p for p in summary["student_payments"]}
    for student in family["students"]:
        payment = student_payment_map.get(student["id"], {})
        student["fee_payment_status"] = payment.get("status", "PENDING")
        student["fee_payment_method"] = payment.get("payment_method")

    base_fee = summary["base_fee"]
    online_fee = base_fee + surcharge
    is_overdue = (is_fee_overdue(family, family_invoice, month_name=current_month_name)
                  and summary["status"] not in ("PAID", "VERIFICATION_PENDING"))
    days_overdue = (pkt_today().day - due_day) if is_overdue else 0

    pricing = load_student_pricing()
    test_only_ids = {student["id"] for student in family["students"]
                     if pricing.get(student["id"], {}).get("type") == "TEST_ONLY"}
    test_only_portal = bool(family["students"]) and len(test_only_ids) == len(family["students"])
    options = _parent_enrollment_options()
    next_month = fee_plan.next_month_key(pkt_today())
    statement_month = fee_plan.month_key(pkt_today())
    test_fees = _parent_test_fees(f_id)
    package_session_classes = {}
    for row in load_test_sessions():
        if _session_open_to_parents(row, options):
            for grade in row.get("classes", []):
                package_session_classes.setdefault(grade, []).append(row["title"])
    available_test_classes = set(package_session_classes)
    clean_family = _sanitize_family_for_parent(family)
    for student in clean_family["students"]:
        student["test_only"] = student["id"] in test_only_ids
        if student.get("class_level") in PACKAGE_CLASSES:
            student["test_applications_available"] = student.get("class_level") in available_test_classes
            student["test_session_titles"] = package_session_classes.get(student.get("class_level"), [])
            student["package_requests"] = _student_package_requests(student["id"], enrollment_requests)
            approved = {k: v for k, v in _approved_subject_changes(enrollment_requests, f_id, next_month).items()
                        if not v.get("removal")}.get(student["id"])
            student_request = enrollment_requests.get(f'{student["id"]}:{next_month}')
            # The "Next month's subjects" card is only sent when the admin has switched subject
            # changes on, or this child already has a request or an approved change.
            if not (options["subject_changes"] or approved or student_request):
                continue
            if approved:
                student["next_month_subjects"] = approved["subjects"]
            elif student.get("subjects_mode") == "SPECIFIC" and isinstance(student.get("selected_subjects"), list):
                student["next_month_subjects"] = student["selected_subjects"]
            else:
                student["next_month_subjects"] = []
            student["next_month_approved_fee"] = approved["monthly_fee"] if approved and "family_monthly_fee" not in approved else None
            student["next_month_family_fee"] = approved.get("family_monthly_fee") if approved else None
            student["subject_change_payment_ready"] = (not student["test_only"]
                                                      and _student_tuition_paid(summary, student["id"]))
            student["enrollment_request"] = enrollment_requests.get(f'{student["id"]}:{next_month}')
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
        "test_fees": test_fees,
        "combined_payment": _combined_payment_quote(summary, test_fees, test_only_portal, 0),
        "combined_payment_pending": bool(_pending_combined_payment(f_id)) if test_fees else False,
        "statement_month": statement_month,
        "next_subject_month": next_month,
        "enrollment_options": options,
        "test_schedule": _parent_test_schedule(family, pricing),
        "test_only_portal": test_only_portal,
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
    if request.args.get("check") == "1":
        # A device whose sign-out reply was lost can confirm the server-side state without fetching family data.
        signed_in = bool(family_id) and err_resp is None
        return jsonify({"signed_in": signed_in}), 200 if signed_in else 401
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
    data, json_err = require_json_object()
    if json_err:
        return json_err
    family_id, err_resp = _require_parent_family_id(data.get("family_id"))
    if err_resp:
        return err_resp
    if not family_id:
        return jsonify({"error": "Family id is required."}), 400
    if _pending_combined_payment(family_id):
        return jsonify({"error": "A combined payment is already awaiting verification."}), 409
    request_id, request_id_error = _parse_payment_request_id(data)
    if request_id_error:
        return jsonify({"error": request_id_error}), 400
    previous_result, belongs_to_other_family = _payment_request_lookup(request_id, family_id)
    if belongs_to_other_family:
        return jsonify({"error": "Payment request ID belongs to another family."}), 403
    if previous_result is not None:
        return jsonify(previous_result)
    method = str(data.get("payment_method") or "ONLINE").strip()
    raw_tx_ref = data.get("transaction_ref", "")
    if not isinstance(raw_tx_ref, str):
        return jsonify({"error": "Transaction reference must be text."}), 400
    tx_ref = raw_tx_ref.strip()
    if len(tx_ref) > 120:
        return jsonify({"error": "Transaction reference is too long."}), 400
    current_month_name = pkt_now().strftime("%B %Y")
    today_str = pkt_today().isoformat()

    # Same fee breakdown as the parent dashboard, so partial payments only ask for the balance.
    r_fam = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families?id=eq.{family_id}&select=*,students(id,name,class_level,custom_monthly_fee,is_active)",
        headers=headers,
    )
    if not r_fam.ok or not r_fam.json():
        return jsonify({"error": "Family not found"}), 404
    fam = r_fam.json()[0]
    active_students = [student for student in fam.get("students", []) if student.get("is_active", True)]
    pricing = load_student_pricing()
    if active_students and all(pricing.get(student["id"], {}).get("type") == "TEST_ONLY" for student in active_students):
        return jsonify({"error": "This family is enrolled for tests only."}), 409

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
    billed_family = _family_with_approved_tuition(fam, current_month_name)
    summary = summarize_family_fee(billed_family, family_invoice, student_invoices)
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
    if tx_ref and existing and existing.get("status") == "VERIFICATION_PENDING":
        previous_ref = str(existing.get("transaction_ref") or "").strip().casefold()
        if previous_ref and previous_ref == tx_ref.casefold():
            return jsonify({"error": "This transaction reference was already submitted for this invoice."}), 409
    invoice, error, status_code = save_fee_invoice(family_id, current_month_name, None, payload, allow_create=True)
    if error:
        return jsonify({"error": error}), status_code
    result = {"success": True, "message": "Payment proof submitted! Admin will verify.", "invoice": invoice}
    result = _payment_request_store(request_id, family_id, current_month_name, result)
    _notify_admins_async(family_id, "Payment waiting for your check",
                         f"Rs. {int(float(base_fee or 0) + float(surcharge or 0)):,} for {current_month_name} by {method}"
                         + (f", reference {tx_ref}" if tx_ref else "") + ".", tag=f"admin-pay-{family_id}-{tx_ref or current_month_name}")
    return jsonify(result)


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
        r = _sb_delete(f"{SUPABASE_URL}/rest/v1/families", headers=get_headers(), params={"id": f"eq.{family_id}"})
        if r.ok:
            return jsonify({"success": True, "deleted": family_id})
        return _supabase_error_response(r)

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

    r = _sb_patch(f"{SUPABASE_URL}/rest/v1/families?id=eq.{family_id}", headers=get_headers(), json=payload)
    if r.ok:
        if "password" in payload:
            student_response = _sb_patch(
                f"{SUPABASE_URL}/rest/v1/students?family_id=eq.{family_id}",
                headers=get_headers(),
                json={"password": payload["password"]},
            )
            if not student_response.ok:
                return jsonify({"error": "Family saved, but linked student passwords could not be synchronized."}), 502
        return jsonify(payload)
    if r.status_code == 409:
        return jsonify({"error": "This guardian phone number is already used by another family."}), 409
    return _supabase_error_response(r)


@app.route("/api/students/<student_id>", methods=["PATCH", "DELETE"])
def update_student(student_id):
    if request.method == "DELETE":
        r = _sb_delete(f"{SUPABASE_URL}/rest/v1/students", headers=get_headers(), params={"id": f"eq.{student_id}"})
        if r.ok:
            return jsonify({"success": True, "deleted": student_id})
        return _supabase_error_response(r)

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
            if data[key] not in load_classes():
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

    r = _sb_patch(f"{SUPABASE_URL}/rest/v1/students?id=eq.{student_id}", headers=get_headers(), json=payload)
    if r.ok:
        return jsonify(payload)
    return _supabase_error_response(r)


# ----------------- TEACHER FEATURE PERMISSIONS -----------------
TEACHER_PERMS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "teacher_permissions.json")


def _default_teacher_permissions():
    return {"allow_teacher_sunday_schedule": True}


def load_teacher_permissions():
    defaults = _default_teacher_permissions()
    remote = supabase_kv_get("teacher_permissions")
    if isinstance(remote, dict):
        return {**defaults, **remote}
    if os.path.exists(TEACHER_PERMS_FILE):
        try:
            with open(TEACHER_PERMS_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return {**defaults, **data}
        except (OSError, ValueError):
            pass
    return defaults


def save_teacher_permissions(perms):
    clean = {
        "allow_teacher_sunday_schedule": bool((perms or {}).get("allow_teacher_sunday_schedule", True)),
    }
    supabase_kv_set("teacher_permissions", clean)
    try:
        with open(TEACHER_PERMS_FILE, "w", encoding="utf-8") as fh:
            json.dump(clean, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return clean


@app.route("/api/teacher/permissions", methods=["GET"])
def get_teacher_permissions():
    perms = load_teacher_permissions()
    role = session.get("role")
    allow_sunday = bool(perms.get("allow_teacher_sunday_schedule", True))
    return jsonify({
        "allow_teacher_sunday_schedule": allow_sunday,
        "can_manage_sunday": (role != "teacher") or allow_sunday,
    })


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

    if session.get("role") == "teacher":
        if not load_teacher_permissions().get("allow_teacher_sunday_schedule", True):
            return jsonify({"error": "Admin has disabled Sunday class scheduling for teachers."}), 403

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
    valid_cls_list = load_classes()
    if set(str(item) for item in classes) - set(valid_cls_list):
        return jsonify({"error": "Schedule contains an invalid class."}), 400

    record = {"id": schedule_date, "date": schedule_date, "classes": sorted(set(classes)), "note": note}
    records = [r for r in records if r.get("id") != schedule_date]
    records.append(record)
    records.sort(key=lambda r: r.get("date", ""))
    save_sunday_schedule(records)

    notified_families = 0
    if bool(data.get("notify_parents")):
        try:
            st_rows, st_ok = _get_cached_active_students_for_attendance(get_headers())
            if st_ok:
                open_set = set(record["classes"])
                target_fams = sorted({
                    str(s.get("family_id"))
                    for s in st_rows
                    if s.get("family_id") and s.get("class_level") in open_set
                })
                cls_summary = "All Classes" if len(open_set) >= len(valid_cls_list) else ", ".join(record["classes"])
                note_suffix = f" ({note})" if note else ""
                push_title = "Pearls Science & Quran Academy — Special Sunday Class"
                push_body = f"Assalam-o-Alaikum, special Sunday class is scheduled for {schedule_date} ({cls_summary}){note_suffix}."
                for fid in target_fams:
                    send_push_to_family(
                        fid,
                        push_title,
                        push_body,
                        url="/parent",
                        category="announcement",
                        tag=f"sunday-{schedule_date}",
                    )
                    notified_families += 1
        except Exception:
            logging.exception("Could not send Sunday class notifications")

    return jsonify({**record, "notified_families": notified_families}), 201


# ----------------- DYNAMIC CLASSES MANAGEMENT -----------------
CLASSES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "classes.json")


def load_classes():
    remote = supabase_kv_get("classes")
    if isinstance(remote, list) and all(isinstance(c, str) and c.strip() for c in remote):
        data = remote
    elif os.path.exists(CLASSES_FILE):
        try:
            with open(CLASSES_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = list(CLASS_LEVELS)
    else:
        return list(CLASS_LEVELS)
    cleaned = []
    seen = set()
    for item in (data if isinstance(data, list) else []):
        name = str(item or "").strip()[:50]
        if name and name.lower() not in seen:
            seen.add(name.lower())
            cleaned.append(name)
    return cleaned or list(CLASS_LEVELS)


def save_classes(classes):
    supabase_kv_set("classes", classes)
    try:
        with open(CLASSES_FILE, "w", encoding="utf-8") as fh:
            json.dump(classes, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


@app.route("/api/classes", methods=["GET", "POST", "PATCH", "DELETE"])
def manage_classes():
    classes = load_classes()
    if request.method == "GET":
        return jsonify(classes)

    data = request.json or {}
    if request.method == "POST":
        name = str(data.get("name") or "").strip()[:50]
        if not name:
            return jsonify({"error": "Class name is required."}), 400
        if any(c.lower() == name.lower() for c in classes):
            return jsonify({"error": f"Class '{name}' already exists."}), 409
        classes.append(name)
        save_classes(classes)
        return jsonify({"classes": classes, "added": name}), 201

    if request.method == "PATCH":
        old_name = str(data.get("old_name") or "").strip()
        new_name = str(data.get("new_name") or "").strip()[:50]
        if not old_name or not new_name:
            return jsonify({"error": "Both old_name and new_name are required."}), 400
        if old_name not in classes:
            return jsonify({"error": "Class not found."}), 404
        if any(c.lower() == new_name.lower() and c != old_name for c in classes):
            return jsonify({"error": f"Class '{new_name}' already exists."}), 409
        r = _sb_patch(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=get_headers(),
            params={"class_level": f"eq.{old_name}"},
            json={"class_level": new_name},
        )
        if not r.ok:
            return _supabase_error_response(r, f"Could not rename students in '{old_name}'.")
        classes = [new_name if c == old_name else c for c in classes]
        save_classes(classes)
        _cache_invalidate("active_students_att")
        return jsonify({"classes": classes, "renamed": [old_name, new_name]})

    # DELETE
    name = str(data.get("name") or "").strip()
    if name not in classes:
        return jsonify({"error": "Class not found."}), 404
    if len(classes) <= 1:
        return jsonify({"error": "At least one class must remain."}), 400
    classes = [c for c in classes if c != name]
    save_classes(classes)
    return jsonify({"classes": classes, "deleted": name})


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
            r = _sb_get(f"{SUPABASE_URL}/rest/v1/students?is_active=eq.true&select=hall_name", headers=get_headers())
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
        r = _sb_patch(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=get_headers(),
            params={"hall_name": f"eq.{old_name}"},
            json={"hall_name": new_name},
        )
        if not r.ok:
            msg, st = _friendly_supabase_error(r, f"Could not update students in '{old_name}'.")
            return jsonify({"error": msg}), st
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
        r = _sb_patch(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=get_headers(),
            params={"hall_name": f"eq.{name}"},
            json={"hall_name": reassign_to},
        )
        if not r.ok:
            msg, st = _friendly_supabase_error(r, f"Could not reassign students from '{name}'.")
            return jsonify({"error": msg}), st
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

    r = _sb_patch(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=get_headers(),
        params={"id": f"in.({','.join(cleaned_ids)})"},
        json={"hall_name": hall_name},
    )
    if not r.ok:
        return _supabase_error_response(r)
    return jsonify({"updated": len(cleaned_ids), "hall_name": hall_name})


# ----------------- WEB PUSH NOTIFICATIONS (100% FREE VAPID) -----------------
PUSH_SUBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "push_subscriptions.json")
NOTIF_HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notifications_history.json")
SYS_STORE_CLASS = "__SYS_STORE__"


def _supabase_kv_enabled():
    if app.config.get("TESTING"):
        return False
    return bool(SUPABASE_URL and SUPABASE_KEY and "example.supabase.co" not in SUPABASE_URL)


_KV_MISSING_SENTINEL = ("__KV_MISSING__",)


def supabase_kv_get(key, *, timeout=8):
    """Read a persistent JSON blob from Supabase (cached in-memory + pooled HTTP keep-alive)."""
    if not _supabase_kv_enabled():
        return None
    cached = _cache_get(f"kv:{key}")
    if cached is not None:
        return None if cached == _KV_MISSING_SENTINEL else cached
    try:
        r = _sb_get(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=get_headers(),
            params={"target_class": f"eq.{SYS_STORE_CLASS}", "title": f"eq.{key}", "select": "id,message", "order": "created_at.asc", "limit": "1"},
            timeout=timeout,
        )
        if r.ok:
            rows = r.json()
            if rows:
                row_id = rows[0].get("id")
                if row_id:
                    _cache_set(f"kv_id:{key}", row_id, ttl_seconds=3600)
                val = json.loads(rows[0].get("message") or "null")
                _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL if val is None else val, ttl_seconds=60)
                return val
            _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL, ttl_seconds=60)
        else:
            _note_kv_read_failure(key)
    except Exception:
        _note_kv_read_failure(key)
    return None


def supabase_kv_prefetch(keys, *, timeout=4):
    """Load several saved-data keys in ONE Supabase read and fill the 60 s cache.

    Keys already cached are skipped. A key with no stored row is cached as missing,
    exactly as supabase_kv_get would do. If the read fails nothing is cached, so each
    key falls back to its own read (and its own failure guard) later."""
    if not _supabase_kv_enabled():
        return
    wanted = [key for key in dict.fromkeys(keys) if _cache_get(f"kv:{key}") is None]
    if len(wanted) < 2:
        return
    titles = ",".join(f'"{key}"' for key in wanted)
    try:
        r = _sb_get(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=get_headers(),
            params={"target_class": f"eq.{SYS_STORE_CLASS}", "title": f"in.({titles})",
                    "select": "id,title,message", "order": "created_at.asc"},
            timeout=timeout,
        )
        if not r.ok:
            return
        rows = r.json()
        if not isinstance(rows, list):
            return
        found = {}
        for row in rows:
            # Same rule as supabase_kv_get: the oldest row for a key wins.
            if row.get("title") in wanted and row.get("title") not in found:
                found[row["title"]] = row
        parsed = {}
        for key, row in found.items():
            parsed[key] = (row.get("id"), json.loads(row.get("message") or "null"))
    except Exception:
        return
    for key in wanted:
        if key in parsed:
            row_id, val = parsed[key]
            if row_id:
                _cache_set(f"kv_id:{key}", row_id, ttl_seconds=3600)
            _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL if val is None else val, ttl_seconds=60)
        else:
            _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL, ttl_seconds=60)


def _note_kv_read_failure(key):
    """Remember, for this request only, that reading `key` from Supabase failed.
    A save of the same key in this request is then refused instead of overwriting
    the stored data with an empty default."""
    if has_request_context():
        failed = getattr(g, "kv_read_failures", None)
        if failed is None:
            failed = g.kv_read_failures = set()
        failed.add(key)


def supabase_kv_set(key, value):
    """Persist a JSON blob in Supabase (pooled HTTP + instant in-memory cache update)."""
    if not _supabase_kv_enabled():
        return False
    try:
        headers = get_headers()
        raw = json.dumps(value, ensure_ascii=False)
        cached_row_id = _cache_get(f"kv_id:{key}")
        if cached_row_id:
            pr = _sb_patch(
                f"{SUPABASE_URL}/rest/v1/announcements",
                headers=headers,
                params={"id": f"eq.{cached_row_id}"},
                json={"message": raw},
                timeout=8,
            )
            if pr.ok and pr.json():
                _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL if value is None else value, ttl_seconds=60)
                return True
        r = _sb_get(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=headers,
            params={"target_class": f"eq.{SYS_STORE_CLASS}", "title": f"eq.{key}", "select": "id", "order": "created_at.asc", "limit": "1"},
            timeout=8,
        )
        if r.ok and r.json():
            row_id = r.json()[0]["id"]
            _cache_set(f"kv_id:{key}", row_id, ttl_seconds=3600)
            pr = _sb_patch(
                f"{SUPABASE_URL}/rest/v1/announcements",
                headers=headers,
                params={"id": f"eq.{row_id}"},
                json={"message": raw},
                timeout=8,
            )
            if pr.ok:
                _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL if value is None else value, ttl_seconds=60)
            return pr.ok
        pr = _sb_post(
            f"{SUPABASE_URL}/rest/v1/announcements",
            headers=headers,
            json={"title": key, "message": raw, "target_class": SYS_STORE_CLASS},
            timeout=8,
        )
        if pr.ok:
            created = pr.json()
            if isinstance(created, list) and created and created[0].get("id"):
                _cache_set(f"kv_id:{key}", created[0]["id"], ttl_seconds=3600)
            _cache_set(f"kv:{key}", _KV_MISSING_SENTINEL if value is None else value, ttl_seconds=60)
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
        r = _sb_get(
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
            r = _sb_get(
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
            r = _sb_post(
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
                r = _sb_delete(f"{SUPABASE_URL}/rest/v1/push_subscriptions", headers=get_headers(), params=params, timeout=8)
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


def is_push_endpoint_registered(endpoint: str, family_id=None) -> bool:
    """Fast O(1) indexed check for a single device push endpoint without downloading all subscriptions."""
    if not endpoint:
        return False
    if _push_table_available():
        try:
            params = {"endpoint": f"eq.{endpoint}", "select": "endpoint", "limit": "1"}
            if family_id:
                params["family_id"] = f"eq.{family_id}"
            r = _sb_get(
                f"{SUPABASE_URL}/rest/v1/push_subscriptions",
                headers=get_headers(),
                params=params,
                timeout=5,
            )
            if r.ok and r.json():
                return True
        except Exception:
            pass
    legacy = _load_legacy_push_subscriptions()
    return any(
        (s.get("subscription") or {}).get("endpoint") == endpoint
        and (not family_id or s.get("family_id") == family_id)
        for s in legacy
    )


_payment_request_cache = {}
_payment_request_lock = threading.Lock()
_payment_request_table_state = {"available": None, "checked_at": 0.0}


def _parse_payment_request_id(data):
    request_id = data.get("request_id")
    if request_id in (None, ""):
        return None, None
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_id.strip()):
        return None, "Payment request ID is invalid."
    return request_id.strip(), None


def _payment_request_table_available():
    if app.config.get("TESTING") or not (SUPABASE_URL and SUPABASE_KEY):
        return False
    state = _payment_request_table_state
    now = time.time()
    if state["available"] is False and now - state["checked_at"] < 60:
        return False
    if state["available"] is True and now - state["checked_at"] < 300:
        return True
    try:
        response = _sb_get(
            f"{SUPABASE_URL}/rest/v1/payment_requests",
            headers=get_headers(),
            params={"select": "request_id", "limit": "1"},
            timeout=5,
        )
        state["available"] = response.ok
        state["checked_at"] = now
        return response.ok
    except Exception:
        state.update({"available": False, "checked_at": now})
        return False


def _payment_request_lookup(request_id, family_id):
    if not request_id:
        return None, False
    now = time.time()
    with _payment_request_lock:
        for key, entry in list(_payment_request_cache.items()):
            if entry["expires_at"] <= now:
                _payment_request_cache.pop(key, None)
        cached = _payment_request_cache.get(request_id)
    if cached:
        if str(cached["family_id"]) != str(family_id):
            return None, True
        return cached["response_payload"], False
    if not _payment_request_table_available():
        return None, False
    try:
        response = _sb_get(
            f"{SUPABASE_URL}/rest/v1/payment_requests",
            headers=get_headers(),
            params={"request_id": f"eq.{request_id}", "select": "family_id,response_payload", "limit": "1"},
            timeout=5,
        )
        if not response.ok or not response.json():
            return None, False
        row = response.json()[0]
        entry = {
            "family_id": row.get("family_id"),
            "response_payload": row.get("response_payload") or {},
            "expires_at": now + 86400,
        }
        with _payment_request_lock:
            _payment_request_cache[request_id] = entry
        if str(entry["family_id"]) != str(family_id):
            return None, True
        return entry["response_payload"], False
    except Exception:
        logging.warning("Could not read payment retry record.")
        return None, False


def _payment_request_store(request_id, family_id, month_year, response_payload):
    if not request_id:
        return response_payload
    entry = {
        "family_id": family_id,
        "response_payload": response_payload,
        "expires_at": time.time() + 86400,
    }
    with _payment_request_lock:
        _payment_request_cache[request_id] = entry
    if not _payment_request_table_available():
        return response_payload
    try:
        headers = {**get_headers(), "Prefer": "resolution=ignore-duplicates,return=minimal"}
        response = _sb_post(
            f"{SUPABASE_URL}/rest/v1/payment_requests",
            headers=headers,
            json={
                "request_id": request_id,
                "family_id": family_id,
                "month_year": month_year,
                "response_payload": response_payload,
            },
            timeout=8,
        )
        if not response.ok:
            logging.warning("Could not persist payment retry record (HTTP %s).", response.status_code)
            return response_payload
        _payment_request_table_state.update({"available": True, "checked_at": time.time()})
        original, _ = _payment_request_lookup(request_id, family_id)
        return original or response_payload
    except Exception:
        logging.warning("Could not persist payment retry record.")
        return response_payload

@app.route("/api/parent/push/status", methods=["POST"])
def push_status():
    """Verify whether this exact device endpoint is saved in Supabase for the logged-in family."""
    family_id, err_resp = _require_parent_family_id()
    if err_resp:
        return err_resp
    data = request.json or {}
    endpoint = (data.get("endpoint") or "").strip()
    enabled = bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)
    if not family_id or not endpoint:
        return jsonify({"subscribed": False, "enabled": enabled, "public_key": VAPID_PUBLIC_KEY})

    is_saved = is_push_endpoint_registered(endpoint, family_id=family_id)
    return jsonify({
        "subscribed": is_saved,
        "enabled": enabled,
        "public_key": VAPID_PUBLIC_KEY,
    })


@app.route("/api/parent/push/subscribe", methods=["POST"])
def push_subscribe():
    data = request.json or {}
    family_id, err_resp = _require_parent_family_id(data.get("family_id"))
    if err_resp:
        return err_resp
    subscription, subscription_error = normalize_push_subscription(data.get("subscription"))
    if not family_id or subscription_error:
        return jsonify({"error": "family_id and valid push subscription are required."}), 400

    if not upsert_push_subscription(family_id, subscription):
        return jsonify({"error": "Could not save push subscription. Please try again."}), 502
    return jsonify({"success": True}), 201


@app.route("/api/parent/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    role = session.get("role")
    parent_fid = (session.get("parent_family_id") or "").strip()
    if role == "teacher":
        return jsonify({"error": "Use the teacher subscription endpoint for teacher devices."}), 403
    if _parent_auth_enforced() and not (parent_fid or role == "admin"):
        return jsonify({"error": "Authentication required."}), 401
    data = request.json or {}
    endpoint = (data.get("endpoint") or "").strip()
    if not endpoint:
        return jsonify({"error": "endpoint is required."}), 400

    if role != "admin" and not is_push_endpoint_registered(endpoint, family_id=parent_fid):
        if is_push_endpoint_registered(endpoint):
            return jsonify({"error": "This device belongs to another family account."}), 403
        return jsonify({"success": True, "removed": 0})
    scoped_fid = None if role == "admin" else parent_fid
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
        "title": "Pearls Science & Quran Academy — Notifications Working!",
        "body": "Great! Your phone will now receive Pearls Science & Quran Academy alerts outside the app.",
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

    # 1. Direct family notifications (fee reminders, quiz results & absent alerts)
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

    # 2 & 3. Fetch active students in this family + cached/parallel announcements
    def _fetch_family_kids():
        return _sb_get(
            f"{SUPABASE_URL}/rest/v1/students",
            headers=headers,
            params={"family_id": f"eq.{family_id}", "is_active": "eq.true", "select": "id,name,class_level"},
        )

    def _fetch_top_anns():
        cached_ann = _cache_get("announcements_top30")
        if cached_ann is not None:
            return cached_ann, True
        r_a = _sb_get(f"{SUPABASE_URL}/rest/v1/announcements?target_class=neq.{SYS_STORE_CLASS}&order=created_at.desc&limit=30", headers=headers)
        if not r_a.ok:
            return [], False
        rows_a = [a for a in r_a.json() if a.get("target_class") != SYS_STORE_CLASS]
        _cache_set("announcements_top30", rows_a, ttl_seconds=30)
        return rows_a, True

    if app.config.get("TESTING"):
        r_st = _fetch_family_kids()
        ann_rows, ann_ok = _fetch_top_anns()
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_st = pool.submit(_fetch_family_kids)
            f_an = pool.submit(_fetch_top_anns)
            r_st = f_st.result()
            ann_rows, ann_ok = f_an.result()

    kids = r_st.json() if r_st.ok else []
    kid_classes = {k.get("class_level") for k in kids if k.get("class_level")}
    kid_map = {k["id"]: k for k in kids if k.get("id")}

    if ann_ok:
        for a in ann_rows[:25]:
            if a.get("target_class") == SYS_STORE_CLASS:
                continue
            t_raw = (a.get("target_class") or "ALL").strip()
            t_list = [c.strip() for c in t_raw.split(",")]
            if t_raw == "ALL" or any(c in kid_classes for c in t_list):
                title = f"Pearls Science & Quran Academy — {a.get('title', 'Announcement')}"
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

    # 4. Recent Absent alerts for the family's children (last 14 days)
    if kid_map:
        since_date = (pkt_today() - timedelta(days=14)).isoformat()
        id_filter = ",".join(kid_map.keys())
        absent_rows, absent_error = fetch_all("attendance", {
                "student_id": f"in.({id_filter})",
                "attendance_date": f"gte.{since_date}",
                "select": "id,student_id,attendance_date,status,created_at,marked_by",
                "order": "attendance_date.desc",
            })
        if not absent_error:
            for raw_row in absent_rows:
                row = normalize_attendance_row_for_parent(raw_row)
                if not row or row.get("status") != "ABSENT":
                    continue
                stu = kid_map.get(row.get("student_id"), {})
                stu_name = stu.get("name", "Student")
                att_day = str(row.get("attendance_date") or "")
                # Skip if already present from push history for this child & date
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


# ----------------- FEE REMINDERS: overdue, test fees, and the "already notified today" list -----------------
ACADEMY_TITLE = "Pearls Science & Quran Academy"
FEE_NOTIFY_LOG_KEY = "fee_notification_log"


def _paid_this_month(invoice_rows, family_rows):
    """Who has already paid this month, for fee reminders.

    A family counts as paid when it has a PAID family invoice, or when every active
    child has a PAID invoice of their own (families billed child by child)."""
    paid_student_ids = {
        inv["student_id"] for inv in invoice_rows
        if inv.get("student_id") and inv.get("status") == "PAID"
    }
    paid_family_ids = {
        inv["family_id"] for inv in invoice_rows
        if not inv.get("student_id") and inv.get("status") == "PAID"
    }
    for family in family_rows:
        active = [st for st in (family.get("students") or []) if st.get("is_active", True)]
        if active and all(st.get("id") in paid_student_ids for st in active):
            paid_family_ids.add(family.get("id"))
    return paid_family_ids, paid_student_ids


def _awaiting_tuition_check(invoice_rows, month_name):
    """Families whose tuition payment for this month is waiting for the academy to check it.

    Covers ordinary online payments (VERIFICATION_PENDING invoices) and combined online
    payments that include tuition. Fee reminders skip these families."""
    waiting = {inv.get("family_id") for inv in invoice_rows
               if inv.get("status") == "VERIFICATION_PENDING" and inv.get("family_id")}
    for row in _combined_payments().values():
        if (row.get("status") == "PENDING" and row.get("month") == month_name
                and parse_money(row.get("tuition") or 0) > 0):
            waiting.add(row.get("family_id"))
    return waiting


def _fee_reminder_text(month_name, amount, due_day, today, manual=False):
    """(title, body) for a tuition reminder: a gentle one before the due day, an overdue one after it."""
    amount = int(float(amount or 0))
    if today.day > due_day:
        return (f"{ACADEMY_TITLE} — Fee Overdue",
                f"Assalam-o-Alaikum, your {month_name} tuition fee (Rs. {amount:,}) is overdue. It was due on the "
                f"{format_ordinal_day(due_day)}. Please pay it as soon as possible.")
    tail = "Please submit it on time." if manual else "Please submit it."
    return (f"{ACADEMY_TITLE} — Fee Reminder",
            f"Assalam-o-Alaikum, your {month_name} tuition fee (Rs. {amount:,}) is due on the {format_ordinal_day(due_day)}. {tail}")


def _unpaid_extra_fees_by_family(today, exclude_family_ids=()):
    """Unpaid test fees and one-off fees that are visible to parents, grouped by family.

    Fees inside a combined payment that is waiting for approval are left out."""
    month = fee_plan.month_key(today)
    in_review = {charge["id"] for payment in _combined_payments().values() if payment.get("status") == "PENDING"
                 for charge in payment.get("charges", [])}
    # A fee the parent has just asked to change, or a package request waiting for the academy, is about to
    # change: reminding the old amount would be wrong, so wait for the review.
    in_review |= {fid for fid, change in _test_fee_changes().items() if change.get("status") == "PENDING"}
    waiting = {(key.split(":test:")[0], row.get("session_id")) for key, row in _fee_store_get("parent_enrollment_requests", {}).items()
               if ":test:" in key and (row.get("status") or "PENDING") == "PENDING"}
    grouped = {}
    for fee in load_test_fees():
        if (fee.get("student_id"), fee.get("session_id")) in waiting:
            continue
        if (fee.get("status") != "PENDING" or fee.get("id") in in_review
                or str(fee.get("billing_month") or "") > month
                or fee.get("family_id") in exclude_family_ids or not fee.get("family_id")):
            continue
        grouped.setdefault(fee["family_id"], []).append(fee)
    return grouped


def _extra_fee_reminder_text(fees, today):
    """(title, body, overdue) for a family's unpaid test and one-off fees."""
    total = int(sum(parse_money(fee.get("amount") or 0) for fee in fees))
    dated = sorted(fee.get("due_date") or "9999-12-31" for fee in fees)
    overdue = dated[0] < today.isoformat()
    if len(fees) == 1:
        fee = fees[0]
        what = f"{fee.get('title') or 'Test fee'} for {fee.get('student_name') or 'your child'} (Rs. {total:,})"
        when = fee.get("due_date")
    else:
        what = f"{len(fees)} test or other fees (Rs. {total:,} in total)"
        when = dated[0] if dated[0] != "9999-12-31" else None
    try:
        nice = date.fromisoformat(when).strftime("%d %b %Y") if when else None
    except ValueError:
        nice = when
    if overdue:
        return (f"{ACADEMY_TITLE} — Fee Overdue",
                f"Assalam-o-Alaikum, {what} is overdue" + (f". It was due on {nice}." if nice else ".") + " Please pay it as soon as possible.",
                True)
    return (f"{ACADEMY_TITLE} — Fee Reminder",
            f"Assalam-o-Alaikum, {what} is due" + (f" on {nice}." if nice else ".") + " Please submit it on time.", False)


# --- the "already notified today" list --------------------------------------------------------
# Every fee notification sent to a family (automatic or by the admin) is written here, so the admin
# can see who was already reminded today before sending again. Kept for 14 days. Kept in the
# key-value store, so no database change is needed.
_fee_notify_lock = threading.Lock()


def load_fee_notification_log():
    data = _fee_store_get(FEE_NOTIFY_LOG_KEY, [])
    return data if isinstance(data, list) else []


def record_fee_notification(family, kind, title, result, source):
    """kind: tuition | test_fee. result: sent | in_app | failed. source: auto | admin."""
    entry = {
        "family_id": (family or {}).get("id"),
        "family_name": (family or {}).get("guardian_name") or "",
        "kind": kind,
        "title": title,
        "result": result,
        "source": source,
        "at": pkt_now().isoformat(),
    }
    try:
        with _fee_notify_lock:
            rows = load_fee_notification_log()
            cutoff = (pkt_today() - timedelta(days=14)).isoformat()
            rows = [row for row in rows if str(row.get("at") or "")[:10] >= cutoff]
            rows.insert(0, entry)
            _fee_store_set(FEE_NOTIFY_LOG_KEY, rows[:1500])
    except Exception:
        logging.exception("Could not record the fee notification")
    return entry


def _delivery_result(res):
    if res.get("sent", 0) > 0 or (res.get("whatsapp") or {}).get("sent", 0) > 0:
        return "sent"
    if res.get("no_subscription"):
        return "in_app"
    return "failed"


def fee_notified_today(today=None):
    """{family_id: [entries sent today, newest first]}."""
    today_iso = (today or pkt_today()).isoformat()
    grouped = {}
    for row in load_fee_notification_log():
        if str(row.get("at") or "")[:10] == today_iso and row.get("family_id"):
            grouped.setdefault(row["family_id"], []).append(row)
    return grouped


@app.route("/api/fees/notified-today", methods=["GET"])
def fees_notified_today():
    """Which families have already been sent a fee notification today, with the time and type."""
    grouped = fee_notified_today()
    rows = []
    for family_id, entries in grouped.items():
        rows.append({"family_id": family_id, "family_name": entries[0].get("family_name"), "entries": entries})
    rows.sort(key=lambda row: row["entries"][0]["at"], reverse=True)
    return jsonify({"date": pkt_today().isoformat(), "families": rows})


def _reminder_targets(current_month, headers):
    """Everything both reminder routes need. Returns (data, error_response)."""
    r_fam = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=headers,
        params={"select": "id,guardian_name,guardian_phone,custom_monthly_fee,custom_due_day,whatsapp_opt_in,students(id,custom_monthly_fee,is_active)"},
    )
    r_inv = _sb_get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices",
        headers=headers,
        params={"month_year": f"eq.{current_month}", "select": "family_id,student_id,status"},
    )
    if not r_fam.ok or not r_inv.ok:
        return None, (jsonify({"error": "Could not load fee status for reminders."}), 502)
    paid_family_ids, paid_student_ids = _paid_this_month(r_inv.json(), r_fam.json())
    awaiting_check = _awaiting_tuition_check(r_inv.json(), current_month)
    enrollment_requests = _fee_store_get("parent_enrollment_requests", {})
    families = [_family_with_approved_tuition(row, current_month, enrollment_requests) for row in r_fam.json()]
    return {
        "families": families,
        "paid_family_ids": paid_family_ids,
        "paid_student_ids": paid_student_ids,
        "awaiting_check": awaiting_check,
        "extra_fees": _unpaid_extra_fees_by_family(pkt_today()),
    }, None


@app.route("/api/fees/send-reminder", methods=["POST"])
def send_fee_push_reminder():
    """Remind one family, or every family that owes something.

    A family that was already sent a fee notification today is NOT sent another one unless the
    admin confirms (`send_again: true`). Without it the reply says who was already notified so
    the screen can ask first."""
    data = request.json or {}
    family_id = (data.get("family_id") or "").strip()
    send_all = bool(data.get("send_all"))
    send_again = bool(data.get("send_again"))
    if not family_id and not send_all:
        return jsonify({"error": "Provide family_id or send_all=true."}), 400

    headers = get_headers()
    today = pkt_today()
    current_month = pkt_now().strftime("%B %Y")
    info, error = _reminder_targets(current_month, headers)
    if error:
        return error
    paid_family_ids = info["paid_family_ids"]
    awaiting_check = info["awaiting_check"]
    extra_fees = info["extra_fees"]
    owes_tuition = lambda f: float(f.get("custom_monthly_fee") or 0) > 0 and f["id"] not in paid_family_ids
    targets = info["families"]
    if family_id:
        targets = [f for f in targets if f["id"] == family_id]
        if targets and not _family_is_billable(targets[0]):
            return jsonify({"error": "This family is deactivated, so no fee reminder was sent."}), 409
        if targets and family_id in awaiting_check:
            return jsonify({"error": "This family's payment is waiting for your approval. Check it before sending a reminder."}), 409
        if targets and not owes_tuition(targets[0]) and not extra_fees.get(family_id):
            return jsonify({"error": "This family has nothing unpaid, so no reminder was sent."}), 409
    else:
        targets = [
            f for f in targets
            if (owes_tuition(f) or extra_fees.get(f["id"]))
            and f["id"] not in awaiting_check and _family_is_billable(f)
        ]

    already = fee_notified_today(today)
    already_targets = [f for f in targets if f["id"] in already]
    if already_targets and not send_again:
        summary = [{"family_id": f["id"], "family_name": f.get("guardian_name"),
                    "last_at": already[f["id"]][0]["at"], "kind": already[f["id"]][0]["kind"],
                    "source": already[f["id"]][0]["source"]} for f in already_targets]
        if family_id:
            # One family: ask first.
            return jsonify({"already_notified": True, "families": summary,
                            "error": "This family was already notified today. Send again only if you are sure."}), 409
        # Bulk: send to the others, leave the already-notified families out, and say so.
        targets = [f for f in targets if f["id"] not in already]

    settings, _ = get_cached_academy_settings(headers)
    all_subs = load_push_subscriptions()
    total_sent = total_failed = total_no_sub = total_wa_sent = 0
    all_errors = []
    for fam in targets:
        fee_amt = int(float(fam.get("custom_monthly_fee") or 0))
        due_day = int(fam.get("custom_due_day") or 10)
        due_label = format_ordinal_day(due_day)
        if owes_tuition(fam):
            kind = "tuition"
            title, body = _fee_reminder_text(current_month, fee_amt, due_day, today, manual=True)
            params = [fam.get("guardian_name") or "Parent", current_month, f"Rs. {fee_amt:,}", due_label]
        else:
            kind = "test_fee"
            title, body, _ = _extra_fee_reminder_text(extra_fees[fam["id"]], today)
            extra_total = int(sum(parse_money(fee.get("amount") or 0) for fee in extra_fees[fam["id"]]))
            params = [fam.get("guardian_name") or "Parent", "Test fees", f"Rs. {extra_total:,}", due_label]
        res = send_fee_reminder_notification(fam, title, body, template_params=params,
                                             tag=f"fee-{current_month}", preloaded_subs=all_subs, settings=settings)
        record_fee_notification(fam, kind, title, _delivery_result(res), "admin")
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
        "skipped_already_notified_today": 0 if send_again else len(already_targets),
        "errors": all_errors[:5],
    })


@app.route("/api/fees/send-reminder/preview", methods=["POST"])
def send_fee_reminder_preview():
    """Before a bulk reminder: how many families would be reminded and how many were already notified today."""
    headers = get_headers()
    today = pkt_today()
    current_month = pkt_now().strftime("%B %Y")
    info, error = _reminder_targets(current_month, headers)
    if error:
        return error
    paid_family_ids = info["paid_family_ids"]
    owes_tuition = lambda f: float(f.get("custom_monthly_fee") or 0) > 0 and f["id"] not in paid_family_ids
    targets = [f for f in info["families"]
               if (owes_tuition(f) or info["extra_fees"].get(f["id"]))
               and f["id"] not in info["awaiting_check"] and _family_is_billable(f)]
    already = fee_notified_today(today)
    notified = [{"family_id": f["id"], "family_name": f.get("guardian_name"),
                 "last_at": already[f["id"]][0]["at"], "kind": already[f["id"]][0]["kind"],
                 "source": already[f["id"]][0]["source"]} for f in targets if f["id"] in already]
    return jsonify({"would_send": len(targets) - len(notified), "already_notified_today": notified,
                    "total_owing": len(targets)})


def run_due_date_auto_reminders(today=None):
    """Send automatic fee reminders every alternate day starting 5 days before the due date until paid.

    After the due day the message says the fee is overdue. Unpaid test fees are reminded the same way."""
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

    r_fam = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=headers,
        params={"select": "id,guardian_name,guardian_phone,custom_monthly_fee,custom_due_day,whatsapp_opt_in,students(id,custom_monthly_fee,is_active)"},
        timeout=15,
    )
    r_inv = _sb_get(
        f"{SUPABASE_URL}/rest/v1/fee_invoices",
        headers=headers,
        params={"month_year": f"eq.{current_month}", "select": "family_id,student_id,status"},
        timeout=15,
    )
    if not r_fam.ok or not r_inv.ok:
        return {"error": "Could not load fee status."}

    paid_family_ids, paid_student_ids = _paid_this_month(r_inv.json(), r_fam.json())
    awaiting_check = _awaiting_tuition_check(r_inv.json(), current_month)
    log_data = load_reminder_log()
    all_subs = load_push_subscriptions() if push_ready else []
    sent_today = wa_sent_today = in_app_only = failed_today = skipped = checked = 0
    log_dirty = False

    enrollment_requests = _fee_store_get("parent_enrollment_requests", {})
    for family in r_fam.json():
        fam = _family_with_approved_tuition(family, current_month, enrollment_requests)
        fid = fam.get("id")
        fee_amt = float(fam.get("custom_monthly_fee") or 0)
        if fee_amt <= 0:
            # Billed child by child: remind only for the children who have not paid yet.
            fee_amt = sum(
                float(st.get("custom_monthly_fee") or 0)
                for st in (fam.get("students") or [])
                if st.get("is_active", True) and st.get("id") not in paid_student_ids
            )
        due_day = int(fam.get("custom_due_day") or 5)
        if fee_amt <= 0 or fid in paid_family_ids or fid in awaiting_check or not _family_is_billable(fam):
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

        title, body = _fee_reminder_text(current_month, fee_amt, due_day, today)
        res = send_fee_reminder_notification(
            fam, title, body,
            template_params=[fam.get("guardian_name") or "Parent", current_month, f"Rs. {int(fee_amt):,}", format_ordinal_day(due_day)],
            tag=f"fee-auto-{today_iso}", preloaded_subs=all_subs, settings=settings,
        )
        outcome = _delivery_result(res)
        wa_ok = (res.get("whatsapp") or {}).get("sent", 0) > 0
        if wa_ok:
            wa_sent_today += 1
        if res["sent"] > 0 or wa_ok or res.get("no_subscription"):
            log_data[fid] = today_iso
            log_dirty = True
        if res["sent"] > 0 or wa_ok:
            sent_today += 1
        elif res.get("no_subscription"):
            in_app_only += 1
        else:
            failed_today += 1
        record_fee_notification(fam, "tuition", title, outcome, "auto")

    # Unpaid test fees and one-off fees: same every-second-day rhythm, starting 3 days before the
    # earliest due date, for every family, including families whose tuition is Rs. 0 or already paid.
    extra_sent = 0
    family_rows = {f.get("id"): f for f in r_fam.json()}
    for fid, fees in _unpaid_extra_fees_by_family(today).items():
        family = family_rows.get(fid)
        if family is None or fid in awaiting_check or not _family_is_billable(family):
            continue
        earliest = min(fee.get("due_date") or today_iso for fee in fees)
        try:
            start = date.fromisoformat(earliest) - timedelta(days=3)
        except ValueError:
            continue
        if today < start:
            continue
        log_key = f"extra:{fid}"
        last = log_data.get(log_key)
        try:
            if last and (today - date.fromisoformat(last)).days < 2:
                continue
        except ValueError:
            if last == today_iso:
                continue
        title, body, _ = _extra_fee_reminder_text(fees, today)
        extra_total = int(sum(parse_money(fee.get("amount") or 0) for fee in fees))
        res = send_fee_reminder_notification(
            family, title, body,
            template_params=[family.get("guardian_name") or "Parent", "Test fees", f"Rs. {extra_total:,}", format_ordinal_day(int(family.get("custom_due_day") or 10))],
            tag=f"fee-extra-{today_iso}", preloaded_subs=all_subs, settings=settings,
        )
        if res["sent"] > 0 or res.get("no_subscription") or (res.get("whatsapp") or {}).get("sent", 0) > 0:
            log_data[log_key] = today_iso
            log_dirty = True
            extra_sent += 1
        record_fee_notification(family, "test_fee", title, _delivery_result(res), "auto")

    if log_dirty:
        save_reminder_log(log_data)

    return {"date": today_iso, "checked": checked, "sent": sent_today, "whatsapp_sent": wa_sent_today,
            "in_app_only": in_app_only, "failed": failed_today, "skipped_already_sent": skipped,
            "extra_fee_reminders": extra_sent}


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
            r = _sb_get(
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


def _normalize_teacher_reminders(raw_list, fallback_time="16:35", fallback_enabled=True):
    default_msg = "Assalam-o-Alaikum, please take today's room attendance now!"
    if not isinstance(raw_list, list) or not raw_list:
        return [{
            "id": "tr-default",
            "label": "Daily Attendance",
            "time": fallback_time or "16:35",
            "message": default_msg,
            "enabled": bool(fallback_enabled),
        }]
    cleaned = []
    for idx, item in enumerate(raw_list[:10]):
        if not isinstance(item, dict):
            continue
        t_val = str(item.get("time") or "").strip()
        if not re.match(r"^\d{2}:\d{2}$", t_val):
            continue
        hh, mm = map(int, t_val.split(":"))
        if hh > 23 or mm > 59:
            continue
        cleaned.append({
            "id": str(item.get("id") or f"tr-{idx + 1}")[:40],
            "label": str(item.get("label") or f"Reminder {idx + 1}").strip()[:60] or f"Reminder {idx + 1}",
            "time": t_val,
            "message": str(item.get("message") or default_msg).strip()[:200] or default_msg,
            "enabled": bool(item.get("enabled", True)),
        })
    return cleaned or [{
        "id": "tr-default",
        "label": "Daily Attendance",
        "time": fallback_time or "16:35",
        "message": default_msg,
        "enabled": bool(fallback_enabled),
    }]


def load_teacher_reminder_settings():
    raw = supabase_kv_get("teacher_reminder_settings")
    if not isinstance(raw, dict) and os.path.exists(TEACHER_REMINDER_SETTINGS_FILE):
        try:
            with open(TEACHER_REMINDER_SETTINGS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            raw = None
    if not isinstance(raw, dict):
        raw = {"enabled": True, "time": "16:35"}
    enabled = bool(raw.get("enabled", True))
    base_time = str(raw.get("time") or "16:35")
    reminders = _normalize_teacher_reminders(raw.get("reminders"), fallback_time=base_time, fallback_enabled=enabled)
    return {"enabled": enabled, "time": reminders[0]["time"], "reminders": reminders}


def save_teacher_reminder_settings(cfg):
    enabled = bool(cfg.get("enabled", True))
    base_time = str(cfg.get("time") or "16:35").strip() or "16:35"
    reminders = _normalize_teacher_reminders(cfg.get("reminders"), fallback_time=base_time, fallback_enabled=enabled)
    clean = {"enabled": enabled, "time": reminders[0]["time"], "reminders": reminders}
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
    now_hhmm = now_pkt.strftime("%H:%M")
    log_data = load_teacher_reminder_log()
    sent_by_date = log_data.get("sent_by_date") if isinstance(log_data.get("sent_by_date"), dict) else {}
    sent_today = set(sent_by_date.get(today_iso) or [])
    if not load_teacher_push_subscriptions():
        return {"skipped": "no_subscriptions", "sent": 0}

    total_sent = 0
    fired_ids = []
    for rem in cfg.get("reminders") or []:
        if not rem.get("enabled", True):
            continue
        rid = str(rem.get("id") or "")
        if rid in sent_today:
            continue
        if now_hhmm < str(rem.get("time") or "16:35"):
            continue
        res = send_push_to_all_teachers(
            title=f"Pearls Science & Quran Academy — {rem.get('label') or 'Attendance Reminder'}",
            body=rem.get("message") or "Assalam-o-Alaikum, please take today's room attendance now!",
            tag=f"teacher-att-{today_iso}-{rid}",
        )
        if res.get("sent", 0) > 0:
            total_sent += res.get("sent", 0)
            sent_today.add(rid)
            fired_ids.append(rid)

    if fired_ids:
        sent_by_date = {today_iso: sorted(sent_today)}
        log_data["last_sent_date"] = today_iso
        log_data["sent_by_date"] = sent_by_date
        save_teacher_reminder_log(log_data)
    return {"date": today_iso, "sent": total_sent, "fired": fired_ids}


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
        r_st = _sb_patch(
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
        r_fam = _sb_patch(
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
        r_ann = _sb_get(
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
            r = _sb_post(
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
        raw_reminders = data.get("reminders")
        if isinstance(raw_reminders, list):
            if not raw_reminders:
                return jsonify({"error": "Keep at least one reminder (or turn reminders off)."}), 400
            for item in raw_reminders:
                t_val = str((item or {}).get("time") or "").strip()
                if not re.match(r"^\d{2}:\d{2}$", t_val):
                    return jsonify({"error": f"Invalid time '{t_val}'. Use HH:MM format."}), 400
                hh, mm = map(int, t_val.split(":"))
                if hh > 23 or mm > 59:
                    return jsonify({"error": f"Invalid 24-hour time '{t_val}'."}), 400
            return jsonify(save_teacher_reminder_settings({
                "enabled": bool(data.get("enabled", True)),
                "reminders": raw_reminders,
            }))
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
    data = request.json or {}
    label = str(data.get("label") or "Attendance Reminder").strip()[:60]
    msg = str(data.get("message") or "Assalam-o-Alaikum, please take today's room attendance now!").strip()[:200]
    return jsonify(
        send_push_to_all_teachers(
            title=f"Pearls Science & Quran Academy — {label}",
            body=msg,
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


def normalize_push_subscription(subscription):
    if not isinstance(subscription, dict):
        return None, "Valid push subscription data is required."
    endpoint = subscription.get("endpoint")
    if not isinstance(endpoint, str) or not endpoint.startswith("https://") or len(endpoint) > 2048:
        return None, "Push endpoint must be a valid HTTPS URL."
    try:
        parsed = urlparse(endpoint)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError:
        return None, "Push endpoint URL is invalid."
    if parsed.scheme != "https" or not hostname or port not in (None, 443) or parsed.username or parsed.password:
        return None, "Push endpoint must be a public HTTPS URL."
    if hostname in ("localhost", "localhost.localdomain") or hostname.endswith((".local", ".internal")) or "." not in hostname:
        return None, "Push endpoint must use a public host name."
    try:
        if not ipaddress.ip_address(hostname).is_global:
            return None, "Push endpoint must use a public host name."
    except ValueError:
        pass

    keys = subscription.get("keys")
    if not isinstance(keys, dict):
        return None, "Push subscription keys are missing."
    normalized_keys = {}
    for key_name, expected_bytes in (("p256dh", 65), ("auth", 16)):
        key_value = keys.get(key_name)
        if not isinstance(key_value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key_value):
            return None, "Push subscription keys are invalid."
        try:
            padded = key_value + ("=" * ((4 - len(key_value) % 4) % 4))
            decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            return None, "Push subscription keys are invalid."
        if len(decoded) != expected_bytes:
            return None, "Push subscription keys are invalid."
        normalized_keys[key_name] = key_value

    return {"endpoint": endpoint, "keys": normalized_keys}, None


def _push_endpoint_ref(endpoint):
    return hashlib.sha256(str(endpoint or "").encode("utf-8")).hexdigest()[:12]


# ----- admin alerts: a phone/desktop push plus an in-app list for every parent request -----

ADMIN_PUSH_SUBS_KEY = "admin_push_subscriptions"
ADMIN_ALERTS_KEY = "admin_notifications"


def _admin_only():
    if _auth_enabled() and session.get("role") != "admin":
        return jsonify({"error": "Admin sign-in required."}), 401
    return None


def load_admin_push_subscriptions():
    data = _fee_store_get(ADMIN_PUSH_SUBS_KEY, [])
    return data if isinstance(data, list) else []


@app.route("/api/admin/push/status", methods=["POST"])
def admin_push_status():
    denied = _admin_only()
    if denied:
        return denied
    endpoint = ((request.json or {}).get("endpoint") or "").strip()
    enabled = bool(webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)
    saved = bool(endpoint) and any((s.get("subscription") or {}).get("endpoint") == endpoint
                                   for s in load_admin_push_subscriptions())
    return jsonify({"subscribed": saved, "enabled": enabled, "devices": len(load_admin_push_subscriptions())})


@app.route("/api/admin/push/subscribe", methods=["POST"])
def admin_push_subscribe():
    denied = _admin_only()
    if denied:
        return denied
    subscription, problem = normalize_push_subscription((request.json or {}).get("subscription"))
    if problem:
        return jsonify({"error": problem}), 400
    endpoint = subscription["endpoint"]
    with _fee_store_lock:
        subs = [s for s in load_admin_push_subscriptions() if (s.get("subscription") or {}).get("endpoint") != endpoint]
        subs.append({"subscription": subscription, "updated_at": datetime.now(timezone.utc).isoformat()})
        _fee_store_set(ADMIN_PUSH_SUBS_KEY, subs)
    return jsonify({"success": True, "devices": len(subs)}), 201


@app.route("/api/admin/push/unsubscribe", methods=["POST"])
def admin_push_unsubscribe():
    denied = _admin_only()
    if denied:
        return denied
    endpoint = ((request.json or {}).get("endpoint") or "").strip()
    if not endpoint:
        return jsonify({"error": "endpoint is required."}), 400
    with _fee_store_lock:
        subs = load_admin_push_subscriptions()
        kept = [s for s in subs if (s.get("subscription") or {}).get("endpoint") != endpoint]
        if len(kept) != len(subs):
            _fee_store_set(ADMIN_PUSH_SUBS_KEY, kept)
    return jsonify({"success": True})


@app.route("/api/admin/notifications", methods=["GET"])
def admin_notifications():
    denied = _admin_only()
    if denied:
        return denied
    rows = _fee_store_get(ADMIN_ALERTS_KEY, [])
    return jsonify(rows if isinstance(rows, list) else [])


def send_push_to_admins(title, body, tag="admin-request", url="/?go=fees"):
    """Save the alert in the admin's in-app list, then push it to every subscribed admin device.
    Parents and teachers are never touched: admin devices live in their own list."""
    with _fee_store_lock:
        history = _fee_store_get(ADMIN_ALERTS_KEY, [])
        history = history if isinstance(history, list) else []
        history.insert(0, {"id": uuid.uuid4().hex[:12], "title": title, "body": body, "tag": tag,
                           "created_at": pkt_now().isoformat()})
        _fee_store_set(ADMIN_ALERTS_KEY, history[:50])
    if not (webpush and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY):
        return {"sent": 0, "failed": 0}
    subs = load_admin_push_subscriptions()
    payload = json.dumps({"title": title, "body": body, "url": url, "tag": tag})
    sent = failed = 0
    dead = set()
    for entry in subs:
        if not entry.get("subscription"):
            continue
        outcome, endpoint, _ = _deliver_single_push(entry["subscription"], payload)
        if outcome == "sent":
            sent += 1
        else:
            failed += 1
            if outcome == "expired":
                dead.add(endpoint)
    if dead:
        with _fee_store_lock:
            _fee_store_set(ADMIN_PUSH_SUBS_KEY, [s for s in load_admin_push_subscriptions()
                                                 if (s.get("subscription") or {}).get("endpoint") not in dead])
    return {"sent": sent, "failed": failed}


def _notify_admins_async(family_id, title, text, tag):
    """One alert for a parent request: '<family>: <what they asked for>'. Runs off the request thread."""
    def _send():
        try:
            families, err = fetch_all("families", {"id": f"eq.{family_id}", "select": "id,guardian_name"}) if family_id else (None, True)
            name = next((f.get("guardian_name") for f in families or [] if f.get("id") == family_id), None) if not err else None
            send_push_to_admins(title, f"{name}: {text}" if name else text, tag=tag)
        except Exception:
            logging.exception("Could not send the admin alert")
    if app.config.get("TESTING"):
        _send()
    else:
        threading.Thread(target=_send, daemon=True).start()



# ----------------- SUBJECT FEE PLAN + TEST SESSIONS / TEST FEES -----------------
# All data lives in the KV store (no schema migration needed). Existing fees are
# never touched: a student only follows the plan after the admin switches them.
import fee_plan

FEE_STORE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fee_plan_store.json")
_fee_store_lock = threading.RLock()


def _fee_store_get(key, default):
    remote = supabase_kv_get(key)
    if remote is not None:
        return deepcopy(remote)
    try:
        with open(FEE_STORE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and key in data:
            return data[key]
    except (OSError, ValueError):
        pass
    return default


def _fee_store_set(key, value):
    if has_request_context() and key in (getattr(g, "kv_read_failures", None) or ()):
        logging.warning("Refused to save %s: reading it from Supabase failed in this request", key)
        abort(503, description="Could not load the saved pricing or test data. Nothing was changed; please try again.")
    with _fee_store_lock:
        if _supabase_kv_enabled():
            if not supabase_kv_set(key, value):
                abort(503, description="Could not save pricing or test data.")
            return
        temporary = FEE_STORE_FILE + ".tmp"
        try:
            try:
                with open(FEE_STORE_FILE, encoding="utf-8") as fh:
                    data = json.load(fh)
            except FileNotFoundError:
                data = {}
            data[key] = value
            with open(temporary, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
            os.replace(temporary, FEE_STORE_FILE)
        except (OSError, ValueError, TypeError):
            logging.exception("Could not save local pricing or test data")
            abort(503, description="Could not save pricing or test data.")


def _lock_test_updates(handler):
    @wraps(handler)
    def locked(*args, **kwargs):
        if request.method == "GET":
            return handler(*args, **kwargs)
        with _fee_store_lock:
            return handler(*args, **kwargs)
    return locked


def load_fee_plan_versions():
    versions = _fee_store_get("fee_plan_versions", None)
    if isinstance(versions, list) and versions:
        return versions
    plan = _fee_store_get("fee_plan", None)
    if not isinstance(plan, dict) or not isinstance(plan.get("classes"), dict):
        plan = fee_plan.default_plan()
    return [{"effective_from": "0001-01", "plan": plan}]


def load_fee_plan(month=None):
    month = month or fee_plan.month_key(pkt_today())
    return next(
        version["plan"] for version in reversed(load_fee_plan_versions())
        if version["effective_from"] <= month
    )


def load_test_prices():
    prices = _fee_store_get("test_price_lists", None)
    if not isinstance(prices, list) or not prices:
        prices = fee_plan.default_test_prices()
    return prices


def load_student_pricing():
    data = _fee_store_get("student_pricing", {})
    return data if isinstance(data, dict) else {}


def load_test_sessions():
    data = _fee_store_get("test_sessions", [])
    return data if isinstance(data, list) else []


def load_test_fees():
    data = _fee_store_get("test_fees", [])
    return data if isinstance(data, list) else []


def _parse_iso_date(value, field, required=True):
    text = str(value or "").strip()
    if not text:
        if required:
            raise ValueError(f"{field} is required.")
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f"{field} must be a date (YYYY-MM-DD).")


def _parse_month_key(value, field="Billing month"):
    text = str(value or "").strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", text):
        raise ValueError(f"{field} must look like 2027-01.")
    return text


@app.route("/api/fee-plan/settings", methods=["GET", "POST"])
def fee_plan_settings():
    next_month = fee_plan.next_month_key(pkt_today())
    if request.method == "POST":
        data, json_err = require_json_object()
        if json_err:
            return json_err
        try:
            plan = fee_plan.clean_plan(data["plan"]) if "plan" in data else None
            if plan is not None and any(is_quran_class(name) for name in plan["classes"]):
                raise ValueError("Quran classes cannot be part of the fee plan, tests or packages.")
            prices = fee_plan.clean_test_prices(data["test_prices"]) if "test_prices" in data else None
            if plan is not None:
                effective = _parse_month_key(data.get("effective_from") or next_month)
                if effective < next_month:
                    raise ValueError("Monthly price changes must start next month or later.")
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        with _fee_store_lock:
            if prices is not None:
                today = pkt_today().isoformat()
                historical = [entry for entry in load_test_prices() if entry["effective_from"] <= today]
                if historical and [entry for entry in prices if entry["effective_from"] <= today] != historical:
                    return jsonify({"error": "Keep active test prices and add a list with a future start date."}), 400
            if plan is not None:
                versions = [v for v in load_fee_plan_versions() if v["effective_from"] != effective]
                versions.append({"effective_from": effective, "plan": plan})
                _fee_store_set("fee_plan_versions", sorted(versions, key=lambda v: v["effective_from"]))
            if prices is not None:
                _fee_store_set("test_price_lists", prices)
    return jsonify({
        "plan": load_fee_plan(),
        "scheduled_plans": [v for v in load_fee_plan_versions() if v["effective_from"] >= next_month],
        "next_month": next_month,
        "today": pkt_today().isoformat(),
        "test_prices": load_test_prices(),
        "classes": load_classes(),
    })


@app.route("/api/fee-plan/preview", methods=["POST"])
def fee_plan_preview():
    data, json_err = require_json_object()
    if json_err:
        return json_err
    class_level = str(data.get("class_level") or "").strip()
    subjects = data.get("subjects") if isinstance(data.get("subjects"), list) else []
    return jsonify(fee_plan.compute_monthly_fee(load_fee_plan(), class_level, subjects))


def _fetch_student_with_family(student_id):
    resp = _sb_get(
        f"{SUPABASE_URL}/rest/v1/students",
        headers=get_headers(),
        params={"id": f"eq.{student_id}", "select": "id,name,class_level,family_id,custom_monthly_fee,is_active,subjects_mode,selected_subjects"},
    )
    if not resp.ok or not resp.json():
        return None
    return resp.json()[0]


def _student_tuition_paid(summary, student_id):
    return summary["status"] == "PAID" or (
        summary.get("billing_mode") == "STUDENT" and
        any(row["student_id"] == student_id and row["status"] == "PAID"
            for row in summary.get("student_payments", []))
    )


def _approved_subject_changes(requests, family_id, month):
    approved = sorted((row for row in requests.values() if row.get("status") == "APPROVED"
                       and row["family_id"] == family_id and row["kind"] == "SUBJECTS"
                       and row["month"] <= month and row.get("until", "9999-12") >= month),
                      key=lambda row: row["month"])
    return {row["student_id"]: row for row in approved}


def _family_with_approved_tuition(family, month_year, requests=None):
    if requests is None:
        requests = _fee_store_get("parent_enrollment_requests", {})
    if not requests:
        return family
    month = datetime.strptime(month_year, "%B %Y").strftime("%Y-%m")
    approved = _approved_subject_changes(requests, family.get("id"), month)
    if not approved:
        return family
    students = family.get("students", [])
    active = [student for student in students if student.get("is_active", True)]
    base = float(family.get("custom_monthly_fee") or 0)
    def student_with_fee(student):
        change = approved.get(student["id"])
        if not change or not student.get("is_active", True):
            return student
        return {**student, "custom_monthly_fee": change["monthly_fee"]}
    adjusted = [student_with_fee(student) for student in students]
    if all(before is after for before, after in zip(students, adjusted)):
        return family
    overrides = [approved[student["id"]] for student in active
                 if student["id"] in approved and "family_monthly_fee" in approved[student["id"]]]
    if overrides:
        latest = max(overrides, key=lambda row: (row["month"], row["approved_at"]))
        return {**family, "students": adjusted, "custom_monthly_fee": latest["family_monthly_fee"],
                "approved_shared_tuition": True}
    original_total = sum(float(student.get("custom_monthly_fee") or 0) for student in active)
    new_total = sum(float(student.get("custom_monthly_fee") or 0) for student in adjusted if student.get("is_active", True))
    return {**family, "students": adjusted,
            "custom_monthly_fee": new_total if len(active) == 1 else round(base + new_total - original_total, 2)}


def _parent_enrollment_options():
    options = _fee_store_get("parent_enrollment_options", {})
    return {key: options.get(key) is True for key in ("subject_changes", "test_applications", "show_packages")}


def _next_month_student_subjects(student, plan):
    selected = student.get("selected_subjects") if student.get("subjects_mode") == "SPECIFIC" else None
    return selected if selected is not None else fee_plan.offered_subjects(plan, student.get("class_level"))


@app.route("/api/fee-plan/parent-options", methods=["GET", "PUT"])
def parent_enrollment_settings():
    if request.method == "PUT":
        data, error = require_json_object()
        if error:
            return error
        current = _parent_enrollment_options()
        if any(key in data and not isinstance(data[key], bool) for key in current) or not any(key in data for key in current):
            return jsonify({"error": "Send the parent option settings as on/off values."}), 400
        _fee_store_set("parent_enrollment_options", {key: data.get(key, current[key]) for key in current})
    return jsonify({"options": _parent_enrollment_options(),
                    "requests": [row for row in _fee_store_get("parent_enrollment_requests", {}).values()
                             if not row.get("removal")]})


@app.route("/api/fee-plan/parent-options/approve", methods=["POST"])
@_lock_test_updates
def approve_subject_request():
    data, error = require_json_object()
    if error:
        return error
    month = fee_plan.next_month_key(pkt_today())
    student_id = data.get("student_id")
    if not isinstance(student_id, str) or data.get("month") != month:
        return jsonify({"error": "Approve a request for next month only."}), 400
    key = f"{student_id}:{month}"
    requests = _fee_store_get("parent_enrollment_requests", {})
    record = requests.get(key)
    if not record or record["kind"] != "SUBJECTS":
        return jsonify({"error": "Subject request not found."}), 404
    if record.get("status") == "APPROVED":
        return jsonify({"request": record})
    student = _fetch_student_with_family(student_id)
    if (not student or student.get("is_active") is False or student.get("family_id") != record["family_id"]
            or student.get("class_level") != record["class_level"] or student["class_level"] not in ("Class 9", "Class 10")):
        return jsonify({"error": "Student enrollment changed. Check the request before approving."}), 409
    family_id = record["family_id"]
    if load_student_pricing().get(student_id, {}).get("type") == "TEST_ONLY":
        return jsonify({"error": "This student is enrolled for tests only."}), 409
    with _fee_invoice_save_lock:
        summary, _, error, status = _family_fee_summary_for_month(family_id, pkt_today().strftime("%B %Y"))
        if error:
            return jsonify({"error": error}), status
        if not _student_tuition_paid(summary, student_id):
            return jsonify({"error": "Current tuition must be paid before approving."}), 409
        family, error, status = _load_monthly_billing_family(family_id)
        if error:
            return jsonify({"error": error}), status
        active = [row for row in family.get("students", []) if row.get("is_active", True)]
        shared = len(active) > 1 and (not float(student.get("custom_monthly_fee") or 0)
                  or abs(sum(float(row.get("custom_monthly_fee") or 0) for row in active)
                         - float(family.get("custom_monthly_fee") or 0)) >= 0.01)
        family_amount = None
        if shared:
            if data.get("family_monthly_fee") in (None, ""):
                return jsonify({"error": "Enter the agreed total tuition for this family next month.",
                                "needs_family_total": True}), 409
            try:
                family_amount = parse_money(data["family_monthly_fee"])
            except ValueError as err:
                return jsonify({"error": str(err)}), 400
        next_summary, next_invoice, error, status = _family_fee_summary_for_month(
            family_id, datetime.strptime(month, "%Y-%m").strftime("%B %Y"))
        if error:
            return jsonify({"error": error}), status
        if next_invoice or any(row.get("invoice_id") for row in next_summary.get("student_payments", [])):
            return jsonify({"error": "Next month already has an invoice. Review it before changing tuition."}), 409
        quote = fee_plan.compute_monthly_fee(load_fee_plan(month), student["class_level"], record["subjects"])
        if not quote["ok"]:
            return jsonify({"error": quote["error"]}), 400
        record.update(status="APPROVED", monthly_fee=parse_money(quote["fee"]), approved_at=pkt_now().isoformat())
        if family_amount is not None:
            record["family_monthly_fee"] = family_amount
        _fee_store_set("parent_enrollment_requests", requests)
    return jsonify({"request": record})


@app.route("/api/parent/enrollment-request/<student_id>", methods=["GET", "PUT", "DELETE"])
def parent_enrollment_request(student_id):
    family_id, error = _require_parent_family_id()
    if error:
        return error
    if not family_id:
        return jsonify({"error": "Parent login required."}), 401
    student = _fetch_student_with_family(student_id)
    if (not student or student.get("family_id") != family_id or student.get("is_active") is False
            or student.get("class_level") not in PACKAGE_CLASSES):
        return jsonify({"error": "Student not found."}), 404
    options = _parent_enrollment_options()
    month = fee_plan.next_month_key(pkt_today())
    plan = load_fee_plan(month)
    key = f"{student_id}:{month}"
    test_only = load_student_pricing().get(student_id, {}).get("type") == "TEST_ONLY"
    tuition_ready = False
    if options["subject_changes"] and not test_only:
        summary, _, error, _ = _family_fee_summary_for_month(family_id, pkt_today().strftime("%B %Y"))
        tuition_ready = not error and _student_tuition_paid(summary, student_id)
    options["subject_changes"] = options["subject_changes"] and tuition_ready
    response_request = None
    sessions = [row for row in load_test_sessions() if student["class_level"] in row["classes"]
                and _session_open_to_parents(row, options)]
    known_subjects = _student_known_subjects(student, plan)
    allowed = {"SUBJECTS": options["subject_changes"], "TEST_WITH_TUITION": bool(sessions),
               "TEST_ONLY": bool(sessions)}
    if request.method == "DELETE":
        # A parent may withdraw a test package request while the academy has not reviewed it yet.
        session_id = str(request.args.get("session_id") or "")
        cancel_key = f"{student_id}:test:{session_id}"
        with _fee_store_lock:
            requests = _fee_store_get("parent_enrollment_requests", {})
            record = requests.get(cancel_key)
            if not session_id or not record:
                return jsonify({"error": "Request not found."}), 404
            if record.get("status") in ("APPROVED", "DECLINED"):
                return jsonify({"error": "The academy has already reviewed this request."}), 409
            requests.pop(cancel_key)
            _fee_store_set("parent_enrollment_requests", requests)
        return jsonify({"success": True, "package_requests": _student_package_requests(student_id, requests)})
    if request.method == "PUT":
        data, error = require_json_object()
        if error:
            return error
        kind = data.get("kind")
        if not isinstance(kind, str) or not allowed.get(kind):
            return jsonify({"error": "This option is currently closed."}), 403
        test = None
        if kind != "SUBJECTS":
            test = next((row for row in sessions if row["id"] == data.get("session_id")), None)
            if not test:
                return jsonify({"error": "Choose an available test session."}), 400
            key = f"{student_id}:test:{test['id']}"
        package_choice = None
        if kind != "SUBJECTS" and test.get("packages"):
            package_choice = data.get("package")
            visible = _public_packages(test, known_subjects, plan["choice_groups"], student["class_level"])
            bundles = {b["id"]: b for b in visible.get("bundles", [])}
            if package_choice in ("TUITION_TEST", "TEST_ONLY") and visible.get(
                    "tuition_test_price" if package_choice == "TUITION_TEST" else "test_only_price") is None:
                return jsonify({"error": "That package is not offered for this test."}), 400
            if package_choice == "TUITION_TEST":
                kind = "TEST_WITH_TUITION"
            elif package_choice == "TEST_ONLY":
                kind = "TEST_ONLY"
            elif package_choice in bundles:
                kind = "TEST_ONLY"
            else:
                return jsonify({"error": "Choose a package."}), 400
            if kind == "TEST_WITH_TUITION" and load_student_pricing().get(student_id, {}).get("type") == "TEST_ONLY":
                return jsonify({"error": "Ask the academy to move this student to tuition first."}), 409
        if kind == "SUBJECTS" and student["class_level"] not in ("Class 9", "Class 10"):
            return jsonify({"error": "This option is currently closed."}), 403
        try:
            if package_choice:
                chosen = (bundles[package_choice]["subjects"] if package_choice in bundles else test["subjects"])
                subjects = _subjects_for_student(chosen, known_subjects, plan["choice_groups"], student["class_level"])
                picked = data.get("subjects")
                if test["packages"].get("allow_pick") and isinstance(picked, list) and picked:
                    if any(not isinstance(item, str) or item not in chosen for item in picked):
                        raise ValueError("Choose subjects from this package.")
                    subjects = [item for item in subjects if item in picked]
            else:
                subjects = (fee_plan.validate_subjects(plan, student["class_level"], data.get("subjects"))
                            if kind == "SUBJECTS"
                            else _validate_test_subjects(student["class_level"], data.get("subjects"), plan,
                                                         set(test["subjects"]) & set(_offered_test_subjects(student["class_level"]))))
            if not subjects:
                raise ValueError("Choose at least one subject.")
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        record = {"student_id": student_id, "student_name": student["name"], "class_level": student["class_level"],
                  "kind": kind, "subjects": subjects, "month": month, "family_id": family_id}
        if test:
            record.update(session_id=test["id"], session_title=test["title"], month=test["date"][:7])
            if package_choice:
                record["package_label"] = ("Tuition + Test" if package_choice == "TUITION_TEST" else "Test only"
                                           if package_choice == "TEST_ONLY" else bundles[package_choice]["name"])
                record["package"] = package_choice
                if package_choice in bundles:
                    record["bundle_id"] = package_choice
                picked_fee = _picked_package_fee(test, package_choice, subjects, student["class_level"])
                if picked_fee is not None:
                    record["picked_fee"] = picked_fee
        record["sent_at"] = pkt_now().isoformat()
        with _fee_store_lock:
            requests = _fee_store_get("parent_enrollment_requests", {})
            if requests.get(key, {}).get("status") in ("APPROVED", "DECLINED"):
                return jsonify({"error": "This request has already been reviewed."}), 409
            earlier = requests.get(key) or {}
            _fee_store_set("parent_enrollment_requests", {**requests, key: record})
        same = earlier and all(earlier.get(k) == record.get(k) for k in ("kind", "package", "bundle_id", "subjects"))
        if not same:      # one alert per new or changed request, never for a repeat of the same one
            if kind == "SUBJECTS":
                what = f"{student['name']} ({student['class_level']}) asked to change next month's subjects to {', '.join(subjects)}."
                alert_title = "New subject change request"
            else:
                what = (f"{student['name']} ({student['class_level']}) asked for {record.get('package_label') or 'a test fee'}"
                        f" for {record.get('session_title', 'a test')}" + (f": {', '.join(subjects)}" if record.get("picked_fee") is not None else "") + ".")
                alert_title = "New test package request"
            _notify_admins_async(family_id, alert_title, what, tag=f"admin-req-{key}")
        response_request = record
    requests = _fee_store_get("parent_enrollment_requests", {})
    return jsonify({
        "month": month, "options": options, "choice_groups": plan["choice_groups"],
        "tuition_subjects": fee_plan.offered_subjects(plan, student["class_level"]),
        "test_subjects": _offered_test_subjects(student["class_level"]) if options["test_applications"] else [],
        "sessions": [{**{k: row[k] for k in ("id", "title", "date")},
                      "subjects": _subjects_for_class(row["subjects"], student["class_level"]),
                      "packages": _public_packages(row, known_subjects, plan["choice_groups"], student["class_level"]) or None,
                      "allow_pick": bool((row.get("packages") or {}).get("allow_pick")),
                      "splits": ({key: value["lines"] for key, value in (_session_package_breakdowns(row, student["class_level"]) or {}).items()}
                                 if (row.get("packages") or {}).get("allow_pick") else None)}
                     for row in sessions],
        "current": _next_month_student_subjects(student, plan),
        "request": response_request or requests.get(key),
        "test_requests": {row["id"]: requests[f"{student_id}:test:{row['id']}"]
                          for row in sessions if f"{student_id}:test:{row['id']}" in requests},
        "package_requests": _student_package_requests(student_id, requests),
    })


def _student_package_requests(student_id, requests=None):
    """Test package requests a parent sent for one student, newest first, for the Packages tab.
    Requests for tests that already took place are left out."""
    if requests is None:
        requests = _fee_store_get("parent_enrollment_requests", {})
    sessions = {row["id"]: row for row in load_test_sessions()}
    today = pkt_today().isoformat()
    out = []
    for key, row in requests.items():
        if not key.startswith(f"{student_id}:test:") or row.get("removal"):
            continue
        session = sessions.get(row.get("session_id"))
        if not session or session.get("date", "") < today:
            continue
        out.append({**{k: row.get(k) for k in ("session_id", "session_title", "package", "package_label", "kind",
                                               "subjects", "status", "test_fee", "fee_billing_month", "fee_due_date",
                                               "sent_at", "reviewed_at", "decline_note", "picked_fee")},
                    "status": row.get("status") or "PENDING", "test_date": session.get("date"),
                    "test_time": session.get("time")})
    return sorted(out, key=lambda row: row.get("sent_at") or "", reverse=True)


@app.route("/api/fee-plan/student/<student_id>", methods=["GET", "PUT"])
def fee_plan_student(student_id):
    return _test_subject_preferences(student_id)


@app.route("/api/parent/test-subjects/<student_id>", methods=["GET", "PUT"])
def parent_test_subjects(student_id):
    family_id, error = _require_parent_family_id()
    if error:
        return error
    if not family_id:
        return jsonify({"error": "Parent login required."}), 401
    return _test_subject_preferences(student_id, family_id)


def _test_subject_preferences(student_id, family_id=None):
    student = _fetch_student_with_family(student_id)
    if (not student or student.get("is_active") is False
            or (family_id is not None and student.get("family_id") != family_id)):
        return jsonify({"error": "Active student not found."}), 404
    class_level = student["class_level"]
    offered = _offered_test_subjects(class_level)
    if request.method == "PUT":
        data, json_err = require_json_object()
        if json_err:
            return json_err
        subjects = data.get("test_subjects")
        if not isinstance(subjects, list) or any(not isinstance(s, str) for s in subjects):
            return jsonify({"error": "Choose test subjects from the list."}), 400
        try:
            subjects = _validate_test_subjects(class_level, subjects, load_fee_plan(), offered)
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        with _fee_store_lock:
            preferences = _fee_store_get("test_subject_preferences", {})
            _fee_store_set("test_subject_preferences", {**preferences, student_id: subjects})
    pricing = None
    if family_id is not None:
        student_type = load_student_pricing().get(student_id, {}).get("type")
        audience = "walkin" if student_type == "TEST_ONLY" else "member"
        price_list = fee_plan.pick_test_price_list(load_test_prices(), pkt_today())
        if price_list:
            pricing = fee_plan.price_block(price_list, student.get("class_level"), audience)
    return jsonify({
        "student": {k: student.get(k) for k in ("id", "name", "class_level")},
        "test_subjects": _fee_store_get("test_subject_preferences", {}).get(student_id, []),
        "offered": offered,
        "pricing": pricing,
        "choice_groups": load_fee_plan()["choice_groups"],
    })


def _validate_test_subjects(class_level, subjects, plan, offered=None):
    if offered is None:
        offered = _offered_test_subjects(class_level)
    selection_plan = {
        "classes": {class_level: {"rates": dict.fromkeys(offered, 0)}},
        "choice_groups": plan["choice_groups"],
    }
    return fee_plan.validate_subjects(selection_plan, class_level, subjects)


def _offered_test_subjects(class_level):
    plan = load_fee_plan()
    cfg = plan["classes"].get(class_level, {})
    religion = cfg.get("religion")
    prices = fee_plan.pick_test_price_list(load_test_prices(), pkt_today()) or {}
    offered = {subject for audience in ("member", "walkin")
               for subject in fee_plan.price_block(prices, class_level, audience).get("rates", {})}
    if religion:
        offered -= {"Islamiat", "Pak Studies"} - {religion}
    return sorted(offered)


# ----- test sessions -----

def _student_subjects_for_tests(student, rec, plan, session_subjects, preference=None):
    if preference:
        base = preference
    elif rec.get("subjects"):
        base = rec["subjects"]
    elif student.get("subjects_mode") == "SPECIFIC":
        base = student.get("selected_subjects")
    else:
        base = fee_plan.offered_subjects(plan, student.get("class_level")) or session_subjects
    blocked = _class_blocked_subjects(student.get("class_level"))
    return [s for s in session_subjects if s in (base or []) and s not in blocked]


def _default_due_date(family, billing_month):
    year, month = (int(part) for part in billing_month.split("-"))
    day = max(1, min(28, int((family or {}).get("custom_due_day") or 10)))
    return date(year, month, day).isoformat()


_QURAN_CLASS_RE = re.compile(r"quran|nazra|hifz|tafseer|tarjuma|tajweed", re.I)


def is_quran_class(name):
    return bool(_QURAN_CLASS_RE.search(str(name or "")))


class _PlanClasses:
    """The classes the admin has put in the fee plan. Tests, packages and subject
    requests are offered for these classes only; the admin adds or removes classes."""

    def __contains__(self, class_level):
        return class_level in (load_fee_plan().get("classes") or {})

    def __iter__(self):
        return iter(load_fee_plan().get("classes") or {})


PACKAGE_CLASSES = _PlanClasses()


def _flag(value, default):
    return value if isinstance(value, bool) else default


def _clean_session_packages(data, subjects, previous=None):
    """Flat per-session prices chosen by the admin (replaces per-subject maths for that session).

    `previous` is the session's stored packages when the admin edits them: bundle ids are kept so
    requests parents already sent still point at the same package."""
    mode = str(data.get("package_mode") or (previous or {}).get("mode") or "").upper()
    if mode in ("", "NONE"):
        return None
    if mode not in ("TOPUP", "PACKAGES"):
        raise ValueError("Choose top-up or packages.")
    previous = previous or {}
    out = {"mode": mode, "tuition_test_price": parse_money(data.get("price_tuition_test"))}
    if mode == "PACKAGES":
        out["test_only_price"] = parse_money(data.get("price_test_only"))
        # Parents see nothing until the admin switches the session on.
        out["show_to_parents"] = _flag(data.get("show_to_parents"), previous.get("show_to_parents") is True)
        out["show_tuition_test"] = _flag(data.get("show_tuition_test"), previous.get("show_tuition_test", True))
        out["show_test_only"] = _flag(data.get("show_test_only"), previous.get("show_test_only", True))
        old_ids = {b.get("id") for b in previous.get("bundles", [])}
        bundles, used = [], set()
        items = data.get("bundles") if "bundles" in data else previous.get("bundles", [])
        if not isinstance(items, list):
            raise ValueError("Packages must be a list.")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Invalid subject bundle.")
            name = parse_text(item.get("name"), "Bundle name", required=True, max_len=60)
            chosen = list(dict.fromkeys(str(x).strip() for x in (item.get("subjects") or []) if str(x).strip()))
            if not chosen or not set(chosen).issubset(subjects):
                raise ValueError(f"{name}: choose bundle subjects that are in this test session.")
            bundle_id = item.get("id") if item.get("id") in old_ids and item.get("id") not in used else None
            if not bundle_id:
                number = 1
                while f"b{number}" in old_ids or f"b{number}" in used:
                    number += 1
                bundle_id = f"b{number}"
            used.add(bundle_id)
            bundles.append({"id": bundle_id, "name": name, "subjects": chosen,
                            "price": parse_money(item.get("price"), allow_zero=False),
                            "show": _flag(item.get("show"), True)})
        out["bundles"] = bundles
        # Optional: parents may pick some of a package's subjects; the fee then adds up from the
        # package's subject split (automatic, or the admin's own split when it adds up to the price).
        out["allow_pick"] = _flag(data.get("allow_pick"), previous.get("allow_pick") is True)
        splits = data.get("splits") if "splits" in data else previous.get("splits") or {}
        if not isinstance(splits, dict):
            raise ValueError("Subject split must be a list of amounts.")
        prices = {"TUITION_TEST": out["tuition_test_price"], "TEST_ONLY": out["test_only_price"],
                  **{b["id"]: b["price"] for b in bundles}}
        clean_splits = {}
        for key, split in splits.items():
            if key not in prices or not isinstance(split, dict) or not split:
                continue
            amounts = {str(label)[:60]: parse_money(amount) for label, amount in split.items()}
            if abs(sum(amounts.values()) - float(prices[key])) < 0.01:
                clean_splits[key] = amounts
            elif "splits" in data:
                raise ValueError("Each subject split must add up to its package price.")
        out["splits"] = clean_splits
    return out


def _session_open_to_parents(row, options):
    """True when parents may see/apply for this session: upcoming, and switched on by the admin."""
    if row.get("date", "") < pkt_today().isoformat():
        return False
    packages = row.get("packages")
    if not packages:
        return options["test_applications"]
    return (packages.get("mode") == "PACKAGES" and options["show_packages"]
            and packages.get("show_to_parents") is True)


def _student_known_subjects(student, plan=None):
    """The subjects we know this student takes, or None when unknown (all subjects)."""
    preference = _fee_store_get("test_subject_preferences", {}).get(student.get("id"))
    if preference:
        return list(preference)
    rec = load_student_pricing().get(student.get("id")) or {}
    if rec.get("subjects"):
        return list(rec["subjects"])
    if student.get("subjects_mode") == "SPECIFIC" and student.get("selected_subjects"):
        return list(student["selected_subjects"])
    return None


def _class_blocked_subjects(class_level, plan=None):
    """Subjects a class does not study: 9th and 1st Year take Islamiat, 10th and 2nd Year take Pak Studies
    (the class's `religion` in the fee plan). Other classes are not restricted."""
    religion = (((plan or load_fee_plan())["classes"]).get(class_level) or {}).get("religion")
    return {"Islamiat", "Pak Studies"} - {religion} if religion else set()


def _subjects_for_class(subjects, class_level):
    blocked = _class_blocked_subjects(class_level)
    return [s for s in subjects if s not in blocked]


def _check_session_subjects(subjects, classes):
    """Error text when a chosen subject is not studied by any of the session's classes."""
    plan = load_fee_plan()
    for subject in subjects:
        if all(subject in _class_blocked_subjects(c, plan) for c in classes):
            return f"{subject} is not taken by {', '.join(classes)}. Untick it, or add a class that takes it."
    return None


def _unfit_subjects(known, choice_groups):
    """Subjects the student does not take because they picked another one from its choice group
    (e.g. a Computer student does not take Biology)."""
    if not known:
        return set()
    known = set(known)
    out = set()
    for group in choice_groups or []:
        if known.intersection(group):
            out |= set(group) - known
    return out


def _subjects_for_student(subjects, known, choice_groups, class_level=None):
    unfit = _unfit_subjects(known, choice_groups) | _class_blocked_subjects(class_level)
    return [s for s in subjects if s not in unfit]


def _public_packages(row, known=None, choice_groups=None, class_level=None):
    """Packages a parent may pick: only the ones the admin shows, and no bundle for a subject the
    student does not take (Biology-only is hidden from Computer students and the other way round)."""
    packages = row.get("packages")
    if not packages or packages.get("mode") != "PACKAGES":
        return {}
    unfit = _unfit_subjects(known, choice_groups) | _class_blocked_subjects(class_level)
    bundles = []
    for bundle in packages.get("bundles", []):
        subjects = [s for s in bundle["subjects"] if s not in unfit]
        if not bundle.get("show", True) or not subjects:
            continue
        # A bundle whose only choice-group subject the student does not take (e.g. a Biology bundle
        # for a Computer student) is hidden; a Science bundle with "Computer, Biology" keeps the one they take.
        if any(set(bundle["subjects"]) & set(group) and not set(subjects) & set(group) for group in choice_groups or []):
            continue
        bundles.append({"id": bundle["id"], "name": bundle["name"], "subjects": subjects, "price": bundle["price"]})
    return {
        "tuition_test_price": packages.get("tuition_test_price") if packages.get("show_tuition_test", True) else None,
        "test_only_price": packages.get("test_only_price") if packages.get("show_test_only", True) else None,
        "bundles": bundles,
    }


def _package_breakdown(price, subjects, rates, choice_groups, custom=None):
    """Split a flat package price across its subjects in proportion to the test price list.
    Subjects from one choice group (Computer / Biology) count as one slot, as a student takes one."""
    slots, seen = [], set()
    for subject in subjects:
        if subject in seen:
            continue
        group = next((g for g in choice_groups or [] if subject in g), None)
        # Label follows the choice group's own order, so it stays the same whatever order subjects are saved in.
        members = [s for s in group if s in subjects] if group else [subject]
        seen.update(members)
        slots.append((" / ".join(members), float(rates.get(members[0]) or 0)))
    total = sum(rate for _, rate in slots)
    price = float(price or 0)
    if custom and {label for label, _ in slots} == set(custom):
        return {"price": int(price) if price == int(price) else price,
                "list_total": int(total) if total == int(total) else total, "custom": True,
                "lines": [{"subject": label, "list_rate": int(rate) if rate == int(rate) else rate,
                           "share": int(custom[label]) if float(custom[label]) == int(custom[label]) else custom[label]}
                          for label, rate in slots]}
    lines, given = [], 0
    for index, (label, rate) in enumerate(slots):
        if index == len(slots) - 1:
            share = round(price - given)
        else:
            share = round(price * rate / total) if total else round(price / len(slots))
        given += share
        lines.append({"subject": label, "list_rate": int(rate) if rate == int(rate) else rate, "share": int(share)})
    return {"price": int(price) if price == int(price) else price, "list_total": int(total) if total == int(total) else total,
            "lines": lines}


def _session_package_breakdowns(row, class_level=None):
    packages = row.get("packages")
    if not packages or packages.get("mode") != "PACKAGES":
        return None
    # Only the subjects this class studies share the price (a 1st Year split has no Pak Studies).
    # Without a class (admin card), a one-class session uses that class; a mixed session shows all.
    if class_level is None and len(row.get("classes") or []) == 1:
        class_level = row["classes"][0]
    entry = fee_plan.pick_test_price_list(load_test_prices(), date.fromisoformat(row["date"])) or {}
    member = fee_plan.price_block(entry, class_level, "member").get("rates") or {}
    walkin = fee_plan.price_block(entry, class_level, "walkin").get("rates") or {}
    groups = load_fee_plan()["choice_groups"]
    splits = packages.get("splits") or {}
    own = (lambda names: _subjects_for_class(names, class_level)) if class_level else (lambda names: list(names))
    out = {"TUITION_TEST": _package_breakdown(packages["tuition_test_price"], own(row["subjects"]), member, groups, splits.get("TUITION_TEST")),
           "TEST_ONLY": _package_breakdown(packages["test_only_price"], own(row["subjects"]), walkin, groups, splits.get("TEST_ONLY"))}
    for bundle in packages.get("bundles", []):
        out[bundle["id"]] = _package_breakdown(bundle["price"], own(bundle["subjects"]), walkin, groups, splits.get(bundle["id"]))
    return out


def _picked_package_fee(row, package_key, subjects, class_level=None):
    """Fee when a parent picked only some of a package's subjects: the sum of those subjects'
    shares of the package split, never more than the full package price. None = full package."""
    packages = row.get("packages") or {}
    if not packages.get("allow_pick") or not package_key:
        return None
    breakdown = (_session_package_breakdowns(row, class_level) or {}).get(package_key)
    if not breakdown:
        return None
    chosen = set(subjects or [])
    picked = [line for line in breakdown["lines"] if chosen & set(line["subject"].split(" / "))]
    if len(picked) == len(breakdown["lines"]):
        return None
    return min(sum(line["share"] for line in picked), breakdown["price"])


def _session_fee_quote(row, audience, subjects, bundle_id=None, package_key=None, class_level=None):
    """Fee for one student in one session. Flat package prices when the session has them.
    class_level picks that class's own test prices where the admin has set them."""
    packages = row.get("packages")
    if not packages:
        return fee_plan.compute_test_fee(load_test_prices(), date.fromisoformat(row["date"]), audience, subjects,
                                         class_level)
    picked = _picked_package_fee(row, package_key, subjects, class_level)
    if picked is not None:
        return {"ok": True, "fee": picked, "raw_total": picked, "cap": None, "lines": [], "list_effective_from": None}
    if packages["mode"] == "TOPUP" or audience == "member":
        fee = packages["tuition_test_price"]
    elif bundle_id:
        bundle = next((b for b in packages.get("bundles", []) if b["id"] == bundle_id), None)
        if not bundle:
            return {"ok": False, "error": "That subject package is no longer offered."}
        fee = bundle["price"]
    else:
        fee = packages["test_only_price"]
    return {"ok": True, "fee": fee, "raw_total": fee, "cap": None, "lines": [], "list_effective_from": None}


def _generate_session_fees(session_row, billing_month, due_date, extra_student_ids, *, include_compulsory=True, application=None,
                           skipped=None):
    """Create the test fee for every student the session covers.

    For a whole-class batch (no `application`) a student who cannot be priced is skipped and listed in
    `skipped` (if given), so one student's problem never blocks everybody else's fee."""
    plan = load_fee_plan()
    prices = load_test_prices()
    pricing = load_student_pricing()
    students, err = fetch_all("students", {"is_active": "eq.true", "select": "id,name,class_level,family_id,subjects_mode,selected_subjects"})
    if err:
        return None, "Could not load students."
    families, err = fetch_all("families", {"select": "id,guardian_name,custom_due_day"})
    if err:
        return None, "Could not load families."
    families = {f["id"]: f for f in (families or [])}
    fees = load_test_fees()
    existing = {(f.get("session_id"), f.get("student_id")) for f in fees}
    extras = set(extra_student_ids or [])
    preferences = _fee_store_get("test_subject_preferences", {})
    created = []
    test_date = date.fromisoformat(session_row["date"])
    for student in students:
        sid = student["id"]
        rec = pricing.get(sid) or {}
        stype = rec.get("type") or "TUITION"
        in_audience = (
            student.get("class_level") in session_row["classes"]
            and ((include_compulsory and session_row.get("compulsory") and stype == "TUITION") or sid in extras)
        )
        if (sid in extras and not application and student.get("class_level") not in session_row["classes"]
                and skipped is not None):
            skipped.append({"student_id": sid, "name": student.get("name", sid),
                            "reason": f"is in {student.get('class_level') or 'no class'}, but this test is only for "
                                      + ", ".join(session_row["classes"])})
            continue
        if not in_audience or (session_row["id"], sid) in existing:
            continue
        subjects = (application["subjects"] if application else
                    _student_subjects_for_tests(student, rec, plan, session_row["subjects"], preferences.get(sid)))
        audience = ("walkin" if application["kind"] == "TEST_ONLY" else "member") if application else (
            "walkin" if stype == "TEST_ONLY" else "member")
        if session_row.get("packages") and not application:
            subjects = _subjects_for_student(session_row["subjects"], _student_known_subjects(student), plan["choice_groups"], student.get("class_level"))
        if not subjects:
            if skipped is not None and not application:
                skipped.append({"student_id": sid, "name": student.get("name", sid),
                                "reason": "none of the test's subjects are in this student's subject list"})
            continue
        if not session_row.get("packages"):
            clash = next((g for g in plan["choice_groups"] if len(set(subjects).intersection(g)) > 1), None)
            if clash:
                if skipped is not None and not application:
                    skipped.append({"student_id": sid, "name": student.get("name", sid),
                                    "reason": "takes only one of " + " / ".join(clash)
                                              + ", so set this student's subjects and add the fee again"})
                    continue
                return None, f"Choose one test subject for {student.get('name', sid)} from each choice group."
        result = _session_fee_quote(session_row, audience, subjects, (application or {}).get("bundle_id"),
                                    (application or {}).get("package"), student.get("class_level"))
        if not result.get("ok"):
            if skipped is not None and not application:
                skipped.append({"student_id": sid, "name": student.get("name", sid), "reason": result["error"]})
                continue
            return None, f"{student.get('name', sid)}: {result['error']}"
        family = families.get(student.get("family_id")) or {}
        created.append({
            "id": uuid.uuid4().hex[:12],
            "session_id": session_row["id"],
            "family_id": student.get("family_id"),
            "family_name": family.get("guardian_name", ""),
            "student_id": sid,
            "student_name": student.get("name", ""),
            "title": (f"{session_row['title']} · {application['package_label']}"
                      if application and application.get("package_label") else session_row["title"]),
            "subjects": subjects,
            "amount": result["fee"],
            "billing_month": billing_month,
            "due_date": due_date or _default_due_date(family, billing_month),
            "status": "PENDING" if result["fee"] else "WAIVED",
            "audience": audience,
            "compulsory": bool(session_row.get("compulsory")),
            "created_at": pkt_now().isoformat(),
        })
    if created:
        _fee_store_set("test_fees", fees + created)
    return created, None


@app.route("/api/fee-plan/test-application/review", methods=["POST"])
@_lock_test_updates
def review_test_application():
    data, error = require_json_object()
    if error:
        return error
    student_id, session_id, action = (data.get(key) for key in ("student_id", "session_id", "action"))
    if not isinstance(student_id, str) or not isinstance(session_id, str) or action not in ("approve", "decline"):
        return jsonify({"error": "Select a test application and review action."}), 400
    key = f"{student_id}:test:{session_id}"
    requests = _fee_store_get("parent_enrollment_requests", {})
    application = requests.get(key)
    if not application or application["kind"] not in ("TEST_WITH_TUITION", "TEST_ONLY"):
        return jsonify({"error": "Test application not found."}), 404
    if application.get("status") in ("APPROVED", "DECLINED"):
        return jsonify({"request": application})
    if action == "approve":
        row = next((item for item in load_test_sessions() if item["id"] == session_id), None)
        student = _fetch_student_with_family(student_id)
        if (not row or row["date"] < pkt_today().isoformat() or not student or student.get("is_active") is False
                or student.get("family_id") != application["family_id"]
                or student.get("class_level") != application["class_level"] or student["class_level"] not in row["classes"]
                or not set(application["subjects"]).issubset(row["subjects"])):
            return jsonify({"error": "The test or student enrollment changed. Review the application."}), 409
        audience = "walkin" if application["kind"] == "TEST_ONLY" else "member"
        quote = _session_fee_quote(row, audience, application["subjects"], application.get("bundle_id"),
                                   application.get("package"), student.get("class_level"))
        if not quote["ok"]:
            return jsonify({"error": quote["error"]}), 400
        # Where the fee line shows: the admin may bill it this month (so the parent sees and pays it
        # before the test) or in the test's month. Default stays the test's month.
        try:
            billing_month = (_parse_month_key(data["billing_month"]) if data.get("billing_month")
                             else row["date"][:7])
            due_date = _parse_iso_date(data.get("due_date"), "Fee due date", required=False) or row["date"]
        except ValueError as err:
            return jsonify({"error": str(err)}), 400
        if billing_month < fee_plan.month_key(pkt_today()) or billing_month > max(row["date"][:7], fee_plan.month_key(pkt_today())):
            return jsonify({"error": "Bill the test fee this month or in the test's month."}), 400
        if due_date < pkt_today().isoformat():
            return jsonify({"error": "The fee due date cannot be in the past."}), 400
        removal = None
        if application["kind"] == "TEST_ONLY" and data.get("tuition_share") not in (None, ""):
            try:
                share = parse_money(data["tuition_share"])
            except ValueError as err:
                return jsonify({"error": str(err)}), 400
            family, fam_error, fam_status = _load_monthly_billing_family(application["family_id"])
            if fam_error:
                return jsonify({"error": fam_error}), fam_status
            current_fee = float(family.get("custom_monthly_fee") or 0)
            if share > current_fee:
                return jsonify({"error": "The tuition share is more than the family's monthly fee."}), 400
            removal = {"kind": "SUBJECTS", "removal": True, "status": "APPROVED", "family_id": application["family_id"],
                       "student_id": student_id, "student_name": application.get("student_name", ""),
                       "class_level": application["class_level"], "subjects": [], "month": row["date"][:7],
                       "until": row["date"][:7], "monthly_fee": 0,
                       "family_monthly_fee": parse_money(current_fee - share),
                       "approved_at": pkt_now().isoformat()}
        fees = load_test_fees()
        prior = next((fee for fee in fees if fee.get("student_id") == student_id and fee.get("session_id") == session_id), None)
        if prior:
            matches = (prior.get("audience") == audience and set(prior.get("subjects") or []) == set(application["subjects"])
                       and prior["amount"] == quote["fee"])
            if not matches:
                pending = _pending_combined_payment(application["family_id"])
                if prior["status"] != "PENDING" or (pending and any(charge["id"] == prior["id"] for charge in pending["charges"])):
                    return jsonify({"error": "The existing charge was paid or included in a payment. Review it before approving."}), 409
                prior.update(audience=audience, subjects=application["subjects"], amount=quote["fee"],
                             status="PENDING" if quote["fee"] else "WAIVED")
                _fee_store_set("test_fees", fees)
        else:
            created, error = _generate_session_fees(row, billing_month, due_date, [student_id],
                                                    include_compulsory=False, application=application)
            if error or not created:
                return jsonify({"error": error or "Could not create a fee for this student."}), 409
        fee_row = next((fee for fee in load_test_fees()
                        if fee.get("student_id") == student_id and fee.get("session_id") == session_id), None) or {}
        application.update(status="APPROVED", test_fee=quote["fee"], reviewed_at=pkt_now().isoformat(),
                           fee_billing_month=fee_row.get("billing_month", billing_month),
                           fee_due_date=fee_row.get("due_date", due_date))
        if removal:
            application["tuition_share_removed"] = removal["family_monthly_fee"]
            requests[f"{student_id}:tuition-removal:{session_id}"] = removal
    else:
        application.update(status="DECLINED", reviewed_at=pkt_now().isoformat())
        note = parse_text(data.get("note", ""), "Note", required=False, max_len=200) if isinstance(data.get("note", ""), str) else ""
        if note:
            application["decline_note"] = note
    _fee_store_set("parent_enrollment_requests", requests)
    _notify_package_review(application)
    return jsonify({"request": application})


def _notify_package_review(application):
    """Tell the family (bell inbox + phone push) that the academy reviewed their package request."""
    label = application.get("package_label") or "Test package"
    who = application.get("student_name") or "your child"
    if application.get("status") == "APPROVED":
        month = application.get("fee_billing_month") or ""
        try:
            month_name = datetime.strptime(month, "%Y-%m").strftime("%B %Y") if month else ""
        except ValueError:
            month_name = ""
        title = "Test package approved"
        body = (f"{label} for {who} ({application.get('session_title', 'test')}) is approved. "
                f"Rs. {int(application.get('test_fee') or 0):,} is added to your fees"
                + (f" for {month_name}" if month_name else "") + ".")
    else:
        title = "Test package request declined"
        body = f"The academy could not approve {label} for {who}. " + (
            application.get("decline_note") or "Please contact the office for details.")
    family_id = application.get("family_id")
    tag = f"pkg-{application.get('student_id')}-{application.get('session_id')}"

    def _send():
        try:
            send_push_to_family(family_id, title, body, url="/parent", tag=tag)
        except Exception:
            logging.exception("Could not send package review notification")

    if app.config.get("TESTING"):
        _send()
    else:
        threading.Thread(target=_send, daemon=True).start()


@app.route("/api/test-sessions", methods=["GET", "POST"])
@_lock_test_updates
def test_sessions_collection():
    if request.method == "GET":
        sessions = sorted(load_test_sessions(), key=lambda s: s.get("date", ""))
        fees = load_test_fees()
        for row in sessions:
            row["fee_count"] = sum(1 for f in fees if f.get("session_id") == row["id"])
            row["package_breakdown"] = _session_package_breakdowns(row)
        return jsonify(sessions)

    data, json_err = require_json_object()
    if json_err:
        return json_err
    try:
        title = parse_text(data.get("title"), "Title", required=True, max_len=120)
        test_date = _parse_iso_date(data.get("date"), "Test date")
        test_time = parse_text(data.get("time", ""), "Time", required=False, max_len=20)
        due_date = _parse_iso_date(data.get("due_date"), "Fee due date", required=False)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    if any(not isinstance(data.get(key), list) for key in ("classes", "subjects")):
        return jsonify({"error": "Classes and subjects must be lists."}), 400
    # Only classes the admin put in the fee plan, and never Quran classes.
    valid_classes = {c for c in load_classes() if c in PACKAGE_CLASSES and not is_quran_class(c)}
    classes = [str(c).strip() for c in (data.get("classes") or []) if str(c).strip() in valid_classes]
    subjects = list(dict.fromkeys(str(s).strip()[:60] for s in data["subjects"] if str(s).strip()))
    if not classes or not subjects:
        return jsonify({"error": "Choose at least one class and one subject."}), 400
    subject_error = _check_session_subjects(subjects, classes)
    if subject_error:
        return jsonify({"error": subject_error}), 400
    try:
        packages = _clean_session_packages(data, set(subjects))
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    billing = str(data.get("billing") or "this").lower()
    today = pkt_today()
    billing_month = fee_plan.next_month_key(today) if billing == "next" else fee_plan.month_key(today)
    row = {
        "id": uuid.uuid4().hex[:12],
        "title": title,
        "date": test_date,
        "time": test_time,
        "classes": classes,
        "subjects": subjects,
        "compulsory": bool(data.get("compulsory")) or bool(packages and packages["mode"] == "TOPUP"),
        "created_at": pkt_now().isoformat(),
    }
    if packages:
        row["packages"] = packages
    sessions = load_test_sessions()
    sessions.append(row)
    _fee_store_set("test_sessions", sessions)
    created_count = 0
    skipped = []
    chosen_ids = data.get("student_ids")
    explicit_roster = isinstance(chosen_ids, list)
    if explicit_roster:
        # The admin ticked exactly who gets the fee. Everyone else in the classes is "excluded"
        # (automatic tests) or "not included yet" (optional and package tests, which wait for the parent).
        chosen_ids = [i for i in chosen_ids if isinstance(i, str)]
        candidates, cand_err = _session_candidates(classes)
        if cand_err:
            return jsonify({"error": cand_err}), 502
        if row["compulsory"] or (packages and packages["mode"] == "TOPUP"):
            row["excluded_student_ids"] = [c["student_id"] for c in candidates if c["student_id"] not in chosen_ids]
            _fee_store_set("test_sessions", sessions)
    if explicit_roster and chosen_ids:
        created, gen_err = _generate_session_fees(row, billing_month, due_date, chosen_ids, include_compulsory=False,
                                                  skipped=skipped)
        if gen_err:
            return jsonify({"session": row, "warning": gen_err}), 201
        created_count = len(created)
    elif not explicit_roster and data.get("generate_fees", True):
        extras = data.get("extra_student_ids") if isinstance(data.get("extra_student_ids"), list) else []
        if packages and packages["mode"] == "TOPUP":
            data["generate_fees"] = True
        created, gen_err = _generate_session_fees(row, billing_month, due_date, extras, skipped=skipped)
        if gen_err:
            return jsonify({"session": row, "warning": gen_err}), 201
        created_count = len(created)
    if data.get("notify", True) is not False:
        try:
            _announce_test_session(row)
        except Exception:
            logging.exception("Could not announce the new test")
    result = {"session": row, "fees_created": created_count, "billing_month": billing_month}
    if skipped:
        result["skipped"] = skipped
    return jsonify(result), 201


def _nice_date(iso):
    try:
        return date.fromisoformat(iso).strftime("%a %d %b")
    except (TypeError, ValueError):
        return iso or ""


def _announce_test_session(session_row, *, force=False):
    """Tell parents a test is being held: one push plus bell copy per family (not per child).

    Automatic tests go to the families who got a fee (the message names the amount, read AFTER the fees exist);
    optional and package tests go to every family with a child in the session's classes once the session is
    open to parents. Excluded students and deactivated families are skipped. Sent once per session unless
    `force` (the admin's "Notify parents again" button). Returns the number of families told."""
    if session_row.get("announced_at") and not force:
        return 0
    if session_row.get("date", "") < pkt_today().isoformat():
        return 0
    fees = [f for f in load_test_fees() if f.get("session_id") == session_row["id"] and f.get("status") != "WAIVED"]
    automatic = bool(session_row.get("compulsory"))
    if not automatic and not _session_open_to_parents(session_row, _parent_enrollment_options()):
        return 0
    students, err = fetch_all("students", {"is_active": "eq.true", "select": "id,name,class_level,family_id"})
    families, ferr = fetch_all("families", {"select": "id,is_active"})
    if err or ferr:
        return 0
    inactive = {f["id"] for f in families or [] if f.get("is_active") is False}
    excluded = set(session_row.get("excluded_student_ids") or [])
    classes = set(session_row.get("classes") or [])
    fees_by_family = {}
    for fee in fees:
        fees_by_family.setdefault(fee.get("family_id"), []).append(fee)
    audience = {}
    if not automatic:
        for student in students or []:
            if student.get("class_level") in classes and student["id"] not in excluded and student.get("family_id") not in inactive:
                audience[student["family_id"]] = True
    for family_id in fees_by_family:
        if family_id and family_id not in inactive:
            audience[family_id] = True
    when = _nice_date(session_row.get("date"))
    title = f"Test on {when}"
    told = 0
    for family_id in audience:
        mine = fees_by_family.get(family_id) or []
        if mine:
            parts = ", ".join(f"{f.get('student_name') or 'your child'} Rs. {int(parse_money(f.get('amount') or 0)):,}" for f in mine)
            body = (f"{session_row['title']} is on {when}. Fee: {parts}. "
                    "Open the parent portal to see it and pay.")
        else:
            body = (f"{session_row['title']} is on {when} for {', '.join(session_row.get('classes') or [])}. "
                    "Open the parent portal to choose your test package.")
        _notify_family_async(family_id, title, body, tag=f"test-{session_row['id']}")
        told += 1
    sessions = load_test_sessions()
    stored = next((row for row in sessions if row.get("id") == session_row["id"]), None)
    if stored is not None:
        stored.update(announced_at=pkt_now().isoformat(), announced_families=told)
        session_row.update(announced_at=stored["announced_at"], announced_families=told)
        _fee_store_set("test_sessions", sessions)
    return told


@app.route("/api/test-sessions/<session_id>/notify", methods=["POST"])
@_lock_test_updates
def notify_test_session(session_id):
    row = next((s for s in load_test_sessions() if s.get("id") == session_id), None)
    if not row:
        return jsonify({"error": "Test session not found."}), 404
    if row.get("date", "") < pkt_today().isoformat():
        return jsonify({"error": "This test has already happened."}), 409
    told = _announce_test_session(row, force=True)
    if not told:
        return jsonify({"error": "Nobody to tell yet. Hidden tests and tests with no fees are not announced."}), 409
    return jsonify({"families": told})


def _notify_new_session_fees(session_row, created):
    """One message per family for fees added to an existing test (e.g. from the Students sheet)."""
    per_family = {}
    for fee in created or []:
        per_family.setdefault(fee.get("family_id"), []).append(fee)
    for family_id, fees in per_family.items():
        if not family_id:
            continue
        parts = ", ".join(f"{f.get('student_name') or 'your child'} Rs. {int(parse_money(f.get('amount') or 0)):,}" for f in fees)
        _notify_family_async(family_id, "Test fee added",
                             f"{session_row['title']} on {_nice_date(session_row.get('date'))}: {parts}. Your tuition fee is not changed.",
                             tag=f"test-fee-{session_row['id']}")


def _session_candidates(classes):
    """Active students in the given classes, for the 'who gets the fee' lists."""
    students, err = fetch_all("students", {"is_active": "eq.true", "select": "id,name,class_level,family_id"})
    if err:
        return None, "Could not load students."
    families, err = fetch_all("families", {"select": "id,guardian_name"})
    if err:
        return None, "Could not load families."
    names = {f["id"]: f.get("guardian_name", "") for f in families or []}
    pricing = load_student_pricing()
    rows = [{"student_id": s["id"], "name": s.get("name", ""), "class_level": s.get("class_level", ""),
             "family_name": names.get(s.get("family_id"), ""),
             "type": (pricing.get(s["id"]) or {}).get("type") or "TUITION"}
            for s in students or [] if s.get("class_level") in set(classes)]
    return sorted(rows, key=lambda r: (r["class_level"], r["name"].lower())), None


@app.route("/api/test-sessions/candidates", methods=["GET"])
def test_session_candidates():
    classes = [c for c in (request.args.get("classes") or "").split(",") if c.strip()]
    rows, err = _session_candidates([c.strip() for c in classes])
    if err:
        return jsonify({"error": err}), 502
    return jsonify(rows)


def _fees_in_review():
    return {charge["id"] for payment in _combined_payments().values() if payment.get("status") == "PENDING"
            for charge in payment.get("charges", [])}


def _removable_unpaid(fee, in_review):
    return fee.get("status") == "PENDING" and fee.get("id") not in in_review


@app.route("/api/test-sessions/<session_id>/roster", methods=["GET", "POST"])
@_lock_test_updates
def test_session_roster(session_id):
    """Who has, or has not, got this test's fee. POST includes or excludes students."""
    row = next((s for s in load_test_sessions() if s.get("id") == session_id), None)
    if not row:
        return jsonify({"error": "Test session not found."}), 404
    all_students, err = fetch_all("students", {"select": "id,name,class_level,family_id,is_active"})
    if err:
        return jsonify({"error": "Could not load students."}), 502
    by_id = {s["id"]: s for s in all_students or []}
    fees = load_test_fees()
    fee_of = {f.get("student_id"): f for f in fees if f.get("session_id") == session_id}
    excluded = set(row.get("excluded_student_ids") or [])
    in_review = _fees_in_review()

    if request.method == "GET":
        families, ferr = fetch_all("families", {"select": "id,guardian_name"})
        names = {f["id"]: f.get("guardian_name", "") for f in (families or [])}
        pricing = load_student_pricing()
        requests_ = _fee_store_get("parent_enrollment_requests", {})
        out = []
        for sid, student in by_id.items():
            in_classes = student.get("class_level") in row["classes"]
            fee = fee_of.get(sid)
            if not fee and (not in_classes or student.get("is_active") is False):
                continue
            if fee:
                status = "fee"
            elif sid in excluded:
                status = "excluded"
            elif (requests_.get(f"{sid}:test:{session_id}") or {}).get("status") == "PENDING":
                status = "requested"
            else:
                status = "not_yet"
            out.append({"student_id": sid, "name": student.get("name", ""), "class_level": student.get("class_level", ""),
                        "family_name": names.get(student.get("family_id"), ""),
                        "type": (pricing.get(sid) or {}).get("type") or "TUITION",
                        "in_classes": in_classes, "active": student.get("is_active") is not False, "status": status,
                        "fee": ({"id": fee["id"], "amount": fee["amount"], "status": fee["status"],
                                 "in_review": fee["id"] in in_review} if fee else None)})
        return jsonify({"session": {k: row.get(k) for k in ("id", "title", "date", "classes", "subjects", "compulsory")},
                        "students": sorted(out, key=lambda r: (not r["in_classes"], r["class_level"], r["name"].lower()))})

    data, json_err = require_json_object()
    if json_err:
        return json_err
    include = [i for i in (data.get("include") or []) if isinstance(i, str)]
    exclude = [i for i in (data.get("exclude") or []) if isinstance(i, str)]
    if set(include) & set(exclude):
        return jsonify({"error": "A student cannot be included and excluded at once."}), 400
    try:
        due_date = _parse_iso_date(data.get("due_date"), "Fee due date", required=False)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    if due_date and due_date < pkt_today().isoformat():
        return jsonify({"error": "The fee due date cannot be in the past."}), 400
    today = pkt_today()
    billing_month = fee_plan.next_month_key(today) if str(data.get("billing") or "this").lower() == "next" else fee_plan.month_key(today)

    refused, removable = [], []
    for sid in exclude:
        fee = fee_of.get(sid)
        if not fee:
            continue
        if _removable_unpaid(fee, in_review):
            removable.append(fee)
        else:
            why = "already paid" if fee.get("status") == "PAID" else ("waived" if fee.get("status") == "WAIVED" else "in a payment waiting for approval")
            refused.append({"student_id": sid, "name": by_id.get(sid, {}).get("name", sid), "reason": f"their fee is {why}, so it was kept"})
    if removable and data.get("confirm_remove_unpaid") is not True:
        return jsonify({"error": "Excluding these students removes their unpaid fee. Confirm to continue.",
                        "needs_confirm": True, "unpaid_fees": len(removable),
                        "families": len({f.get("family_id") for f in removable}),
                        "total": sum(parse_money(f.get("amount") or 0) for f in removable)}), 409

    removed_ids = {f["id"] for f in removable}
    if removed_ids:
        _fee_store_set("test_fees", [f for f in fees if f.get("id") not in removed_ids])
    skipped = []
    created = []
    to_add = [sid for sid in include if sid not in fee_of]
    if to_add:
        created, gen_err = _generate_session_fees(row, billing_month, due_date, to_add, include_compulsory=False, skipped=skipped)
        if gen_err:
            return jsonify({"error": gen_err}), 502
    sessions = load_test_sessions()
    stored = next(s for s in sessions if s["id"] == session_id)
    kept = {sid for sid in (set(stored.get("excluded_student_ids") or []) | set(exclude)) if sid not in set(include)}
    # A student who was refused (fee kept) is not "excluded": they still have a fee.
    kept -= {item["student_id"] for item in refused}
    if kept or "excluded_student_ids" in stored:
        stored["excluded_student_ids"] = sorted(kept)
        _fee_store_set("test_sessions", sessions)
    if created:
        _notify_new_session_fees(row, created)
    for family_id in {f.get("family_id") for f in removable if f.get("family_id")}:
        gone = [f for f in removable if f.get("family_id") == family_id]
        _notify_family_async(family_id, "Test fee removed",
                             f"{row['title']}: " + ", ".join(f"{f.get('student_name') or 'your child'} Rs. {int(parse_money(f.get('amount') or 0)):,}" for f in gone)
                             + " removed from your fees. Your tuition fee is not changed.", tag=f"test-fee-removed-{session_id}")
    return jsonify({"added": len(created), "removed": len(removed_ids), "excluded": len(kept),
                    "refused": refused, "skipped": skipped, "billing_month": billing_month})


@app.route("/api/test-sessions/<session_id>", methods=["PATCH"])
@_lock_test_updates
def test_session_edit(session_id):
    """Edit a session's title, date, time, classes, subjects and the due date of its unpaid fees.

    Paid fees, fees in a payment waiting for approval and invoices are never touched. Anything that
    would change unpaid fees is described first and only done after the admin confirms."""
    sessions = load_test_sessions()
    row = next((s for s in sessions if s.get("id") == session_id), None)
    if not row:
        return jsonify({"error": "Test session not found."}), 404
    data, json_err = require_json_object()
    if json_err:
        return json_err
    try:
        title = parse_text(data["title"], "Title", required=True, max_len=120) if "title" in data else row["title"]
        test_date = _parse_iso_date(data["date"], "Test date") if "date" in data else row["date"]
        test_time = parse_text(data.get("time", ""), "Time", required=False, max_len=20) if "time" in data else row.get("time", "")
        new_due = _parse_iso_date(data.get("due_date"), "Fee due date", required=False) if "due_date" in data else None
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    if "date" in data and test_date != row["date"] and test_date < pkt_today().isoformat():
        return jsonify({"error": "The test date cannot be in the past."}), 400
    if new_due and new_due < pkt_today().isoformat():
        return jsonify({"error": "The fee due date cannot be in the past."}), 400
    classes, subjects = row["classes"], row["subjects"]
    if "classes" in data:
        if not isinstance(data["classes"], list):
            return jsonify({"error": "Classes must be a list."}), 400
        valid = set(load_classes())
        classes = [str(c).strip() for c in data["classes"] if str(c).strip() in valid]
        if not classes:
            return jsonify({"error": "Choose at least one class."}), 400
    if "subjects" in data:
        if not isinstance(data["subjects"], list):
            return jsonify({"error": "Subjects must be a list."}), 400
        subjects = list(dict.fromkeys(str(s).strip()[:60] for s in data["subjects"] if str(s).strip()))
        if not subjects:
            return jsonify({"error": "Choose at least one subject."}), 400
        removed_subjects = set(row["subjects"]) - set(subjects)
        used = {name for bundle in (row.get("packages") or {}).get("bundles", []) for name in bundle["subjects"]} & removed_subjects
        if used:
            return jsonify({"error": "Remove " + ", ".join(sorted(used)) + " from the packages first (Edit packages), then take it out of the test."}), 400
    if "subjects" in data or "classes" in data:
        subject_error = _check_session_subjects(subjects, classes)
        if subject_error:
            return jsonify({"error": subject_error}), 400

    fees = load_test_fees()
    mine = [f for f in fees if f.get("session_id") == session_id]
    in_review = _fees_in_review()
    unpaid = [f for f in mine if _removable_unpaid(f, in_review)]
    dropped_classes = set(row["classes"]) - set(classes)
    leaving = []
    if dropped_classes and unpaid:
        students, err = fetch_all("students", {"select": "id,class_level"})
        if err:
            return jsonify({"error": "Could not load students."}), 502
        klass = {s["id"]: s.get("class_level") for s in students or []}
        leaving = [f for f in unpaid if klass.get(f.get("student_id")) in dropped_classes]
    due_changes = [f for f in unpaid if new_due and f not in leaving and f.get("due_date") != new_due]
    subjects_changed = "subjects" in data and set(subjects) != set(row["subjects"]) and bool(unpaid)
    if (leaving or due_changes or subjects_changed) and data.get("confirm") is not True:
        return jsonify({"error": "This change affects fees already added. Confirm to continue.", "needs_confirm": True,
                        "remove_unpaid_fees": len(leaving), "change_due_date": len(due_changes),
                        "subjects_note": ("Fees already added keep their amounts. Only new fees use the new subjects."
                                          if subjects_changed else None)}), 409
    leaving_ids = {f["id"] for f in leaving}
    old_title = row["title"]
    for fee in fees:
        if fee.get("session_id") != session_id or fee.get("id") in leaving_ids or not _removable_unpaid(fee, in_review):
            continue
        if title != old_title and str(fee.get("title", "")).startswith(old_title):
            fee["title"] = title + fee["title"][len(old_title):]
        if new_due:
            fee["due_date"] = new_due
    fees = [f for f in fees if f.get("id") not in leaving_ids]
    moved = (test_date != row["date"]) or (test_time != row.get("time", ""))
    row.update(title=title, date=test_date, time=test_time, classes=classes, subjects=subjects)
    if leaving_ids:
        row["excluded_student_ids"] = sorted(set(row.get("excluded_student_ids") or []) | {f["student_id"] for f in leaving})
    _fee_store_set("test_sessions", sessions)
    _fee_store_set("test_fees", fees)
    if moved and test_date >= pkt_today().isoformat():
        left = {f.get("id") for f in leaving}
        fam_rows, fam_err = fetch_all("families", {"select": "id,is_active"})
        inactive = {f["id"] for f in (fam_rows or []) if f.get("is_active") is False}
        for family_id in {f.get("family_id") for f in fees if f.get("session_id") == session_id
                          and f.get("status") != "WAIVED" and f.get("id") not in left and f.get("family_id")} - inactive:
            _notify_family_async(family_id, "Test date changed",
                                 f"{title} is now on {_nice_date(test_date)}" + (f" at {test_time}" if test_time else "") + ".",
                                 tag=f"test-moved-{session_id}")
    return jsonify({"session": row, "removed_unpaid_fees": len(leaving_ids), "due_date_changed": len(due_changes)})


@app.route("/api/test-sessions/<session_id>/fees", methods=["POST"])
@_lock_test_updates
def test_session_add_fees(session_id):
    """Add fees for specific students (e.g. test-only students) to an existing session."""
    row = next((s for s in load_test_sessions() if s.get("id") == session_id), None)
    if not row:
        return jsonify({"error": "Test session not found."}), 404
    data, json_err = require_json_object()
    if json_err:
        return json_err
    ids = data.get("student_ids")
    if not isinstance(ids, list) or any(not isinstance(i, str) for i in ids):
        return jsonify({"error": "Student IDs must be a list of strings."}), 400
    if not ids:
        return jsonify({"error": "Choose at least one student."}), 400
    try:
        due_date = _parse_iso_date(data.get("due_date"), "Fee due date", required=False)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    today = pkt_today()
    billing_month = fee_plan.next_month_key(today) if str(data.get("billing") or "this").lower() == "next" else fee_plan.month_key(today)
    # Enrolled students are charged even if the session is optional.
    skipped = []
    created, err = _generate_session_fees(row, billing_month, due_date, ids, include_compulsory=False, skipped=skipped)
    if err:
        return jsonify({"error": err}), 502
    if not created and skipped and all("only for" in item["reason"] for item in skipped):
        return jsonify({"error": "Only students in " + ", ".join(row["classes"]) + " can be added to this test. "
                                 "The ones you chose are in other classes."}), 400
    if created:
        _notify_new_session_fees(row, created)
    return jsonify({"fees_created": len(created), "billing_month": billing_month, "skipped": skipped})


@app.route("/api/test-sessions/<session_id>/packages", methods=["PUT"])
@_lock_test_updates
def test_session_packages(session_id):
    """Edit a session's packages (prices, names, subjects, show/hide).

    Only the offer changes: test fees already added and requests already approved keep their amounts."""
    sessions = load_test_sessions()
    row = next((s for s in sessions if s.get("id") == session_id), None)
    if not row:
        return jsonify({"error": "Test session not found."}), 404
    if (row.get("packages") or {}).get("mode") != "PACKAGES":
        return jsonify({"error": "This session has no parent packages to edit."}), 400
    data, json_err = require_json_object()
    if json_err:
        return json_err
    current = row["packages"]
    merged = {"package_mode": "PACKAGES",
              "price_tuition_test": data.get("price_tuition_test", current["tuition_test_price"]),
              "price_test_only": data.get("price_test_only", current["test_only_price"])}
    merged.update({key: data[key] for key in ("show_to_parents", "show_tuition_test", "show_test_only", "bundles",
                                              "allow_pick", "splits") if key in data})
    try:
        row["packages"] = _clean_session_packages(merged, set(row["subjects"]), previous=current)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    _fee_store_set("test_sessions", sessions)
    if current.get("show_to_parents") is not True and row["packages"].get("show_to_parents") is True and not row.get("announced_at"):
        try:
            _announce_test_session(row)       # first time the test becomes visible: tell the parents once
        except Exception:
            logging.exception("Could not announce the test")
    return jsonify({"session": {**row, "package_breakdown": _session_package_breakdowns(row)}})


@app.route("/api/test-sessions/<session_id>", methods=["DELETE"])
@_lock_test_updates
def test_session_item(session_id):
    included_ids = {charge["id"] for payment in _combined_payments().values() if payment["status"] == "PENDING"
                    for charge in payment["charges"]}
    if any(row["id"] in included_ids for row in load_test_fees() if row.get("session_id") == session_id):
        return jsonify({"error": "Review the combined payment before deleting this session."}), 409
    all_fees = load_test_fees()
    unpaid = [f for f in all_fees if f.get("session_id") == session_id and f.get("status") == "PENDING"]
    if unpaid and request.args.get("remove_unpaid") != "1":
        # Families may already have been told this fee was added. Make the admin confirm first.
        families = {f.get("family_id") for f in unpaid}
        return jsonify({
            "error": "This session has unpaid fees. Confirm to remove them.",
            "needs_confirm": True,
            "unpaid_fees": len(unpaid),
            "families": len(families),
            "total": sum(parse_money(f.get("amount") or 0) for f in unpaid),
        }), 409
    session = next((s for s in load_test_sessions() if s.get("id") == session_id), None)
    sessions = [s for s in load_test_sessions() if s.get("id") != session_id]
    _fee_store_set("test_sessions", sessions)
    # Unpaid fees of a deleted session are removed; paid ones are kept for the records.
    fees = [f for f in all_fees if not (f.get("session_id") == session_id and f.get("status") == "PENDING")]
    _fee_store_set("test_fees", fees)
    notified = 0
    if unpaid and request.args.get("notify") == "1":
        title = (session or {}).get("title") or (unpaid[0].get("title") or "Test")
        per_family = {}
        for fee in unpaid:
            per_family[fee.get("family_id")] = per_family.get(fee.get("family_id"), 0) + parse_money(fee.get("amount") or 0)
        for family_id, amount in per_family.items():
            if not family_id:
                continue
            _notify_family_async(family_id, "Test fee removed",
                                 f"{title} has been cancelled. Rs. {int(amount):,} is removed from your fees. "
                                 "Your tuition fee is not changed.", tag=f"fee-removed-{session_id}")
            notified += 1
    return jsonify({"success": True, "removed_unpaid": len(unpaid), "notified_families": notified})


# ----- test fees -----

@app.route("/api/test-fees", methods=["GET", "POST"])
@_lock_test_updates
def test_fees_collection():
    if request.method == "GET":
        month = (request.args.get("month") or "").strip()
        rows = load_test_fees()
        if month:
            try:
                _parse_month_key(month, "Month")
            except ValueError as err:
                return jsonify({"error": str(err)}), 400
            rows = [f for f in rows if f.get("billing_month") == month]
        rows = sorted(rows, key=lambda f: (f.get("due_date") or "", f.get("family_name") or ""))
        return jsonify(rows)

    data, json_err = require_json_object()
    if json_err:
        return json_err
    try:
        title = parse_text(data.get("title"), "Title", required=True, max_len=120)
        amount = parse_money(data.get("amount"), allow_zero=False)
        billing_month = _parse_month_key(data.get("billing_month"))
        due_date = _parse_iso_date(data.get("due_date"), "Due date")
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    if due_date < pkt_today().isoformat():
        return jsonify({"error": "The fee due date cannot be in the past."}), 400
    student = _fetch_student_with_family(str(data.get("student_id") or ""))
    if not student:
        return jsonify({"error": "Student not found."}), 404
    fam_resp = _sb_get(
        f"{SUPABASE_URL}/rest/v1/families",
        headers=get_headers(),
        params={"id": f"eq.{student['family_id']}", "select": "id,guardian_name"},
    )
    family = fam_resp.json()[0] if fam_resp.ok and fam_resp.json() else {}
    row = {
        "id": uuid.uuid4().hex[:12],
        "session_id": str(data.get("session_id") or "") or None,
        "family_id": student["family_id"],
        "family_name": family.get("guardian_name", ""),
        "student_id": student["id"],
        "student_name": student.get("name", ""),
        "title": title,
        "subjects": [str(s)[:60] for s in (data.get("subjects") or [])][:20],
        "amount": amount,
        "billing_month": billing_month,
        "due_date": due_date,
        "status": "PENDING",
        "audience": "manual",
        "compulsory": False,
        "created_at": pkt_now().isoformat(),
    }
    _fee_store_set("test_fees", load_test_fees() + [row])
    # Tell the family when the fee is visible to them now (this month or earlier); a fee billed in a
    # later month stays hidden from parents until that month, so no alert is sent for it yet.
    if billing_month <= fee_plan.month_key(pkt_today()) and data.get("notify", True) is not False:
        try:
            nice_due = date.fromisoformat(due_date).strftime("%d %b %Y")
        except ValueError:
            nice_due = due_date
        _notify_family_async(student["family_id"], "New fee added",
                             f"{title} for {student.get('name', 'your child')}: Rs. {int(amount):,}, due {nice_due}. "
                             "Your tuition fee is not changed.", tag=f"fee-{row['id']}")
    return jsonify(row), 201


def _notify_family_async(family_id, title, body, tag):
    def _send():
        try:
            send_push_to_family(family_id, title, body, url="/parent", tag=tag)
        except Exception:
            logging.exception("Could not send fee notification")
    if app.config.get("TESTING"):
        _send()
    else:
        threading.Thread(target=_send, daemon=True).start()


def _notify_fee_edit(before, after):
    """One message for an admin edit of a test fee, worded from the fee AS SAVED (never the old values).
    Fees billed in a later month are still hidden from parents, so they get nothing yet."""
    family_id = after.get("family_id")
    if not family_id or str(after.get("billing_month") or "") > fee_plan.month_key(pkt_today()):
        return
    name = f"{after.get('title')} for {after.get('student_name') or 'your child'}"
    amount = lambda fee: f"Rs. {int(parse_money(fee.get('amount') or 0)):,}"
    if before.get("status") != "WAIVED" and after.get("status") == "WAIVED":
        title, body = "Test fee removed", f"{name} ({amount(before)}) was removed from your fees."
    elif before.get("status") == "WAIVED" and after.get("status") == "PENDING":
        title, body = "Test fee added", f"{name}: {amount(after)}, due {_nice_date(after.get('due_date'))}."
    elif before.get("status") != "PAID" and after.get("status") == "PAID":
        title, body = "Payment received", f"Thank you. {name} ({amount(after)}) is marked paid."
    elif after.get("status") == "PENDING" and (before.get("amount") != after.get("amount") or before.get("due_date") != after.get("due_date")):
        changes = []
        if before.get("amount") != after.get("amount"):
            changes.append(f"now {amount(after)} (was {amount(before)})")
        if before.get("due_date") != after.get("due_date"):
            changes.append(f"due {_nice_date(after.get('due_date'))}")
        title, body = "Test fee updated", f"{name} is " + ", ".join(changes) + "."
    else:
        return
    _notify_family_async(family_id, title, body, tag=f"fee-edit-{after.get('id')}")


@app.route("/api/test-fees/<fee_id>", methods=["PATCH", "DELETE"])
@_lock_test_updates
def test_fee_item(fee_id):
    fees = load_test_fees()
    target = next((f for f in fees if f.get("id") == fee_id), None)
    if not target:
        return jsonify({"error": "Test fee not found."}), 404
    pending = _pending_combined_payment(target["family_id"])
    if pending and any(charge["id"] == fee_id for charge in pending["charges"]):
        return jsonify({"error": "Review the combined payment before editing this charge."}), 409
    if request.method == "DELETE":
        if target.get("status") == "PAID":
            return jsonify({"error": "A paid test fee cannot be deleted. Mark it unpaid first."}), 409
        _fee_store_set("test_fees", [f for f in fees if f.get("id") != fee_id])
        if target.get("status") == "PENDING":
            _notify_family_async(target.get("family_id"), "Test fee removed",
                                 f"{target.get('title')} for {target.get('student_name') or 'your child'} "
                                 f"(Rs. {int(parse_money(target.get('amount') or 0)):,}) was removed from your fees.",
                                 tag=f"fee-removed-{fee_id}")
        return jsonify({"success": True})
    data, json_err = require_json_object()
    if json_err:
        return json_err
    before = dict(target)
    try:
        if "amount" in data:
            target["amount"] = parse_money(data["amount"], allow_zero=False)
        if "due_date" in data:
            new_due = _parse_iso_date(data["due_date"], "Due date")
            if new_due != target.get("due_date") and new_due < pkt_today().isoformat():
                return jsonify({"error": "The fee due date cannot be in the past."}), 400
            target["due_date"] = new_due
        if "billing_month" in data:
            target["billing_month"] = _parse_month_key(data["billing_month"])
        if "title" in data:
            target["title"] = parse_text(data["title"], "Title", required=True, max_len=120)
        if "status" in data:
            status = str(data["status"]).upper()
            if status not in fee_plan.TEST_FEE_STATUSES:
                return jsonify({"error": "Status must be PENDING, PAID or WAIVED."}), 400
            target["status"] = status
            if status == "PAID":
                target["paid_at"] = pkt_now().isoformat()
                method = str(data.get("payment_method") or "CASH").upper()
                target["payment_method"] = method[:20]
            else:
                target.pop("paid_at", None)
                target.pop("payment_method", None)
    except ValueError as err:
        return jsonify({"error": str(err)}), 400
    _fee_store_set("test_fees", fees)
    _notify_fee_edit(before, target)
    return jsonify(target)


def _combined_payments():
    return _fee_store_get("combined_online_payments", {})


def _pending_combined_payment(family_id):
    return next((row for row in _combined_payments().values()
                 if row["family_id"] == family_id and row["status"] == "PENDING"), None)


def _combined_payment_quote(summary, test_fees, test_only=False, surcharge=0):
    charges = [{"id": row["id"], "title": row["title"], "amount": parse_money(row["amount"])}
               for row in test_fees if row["status"] == "PENDING"]
    if not charges:
        return None
    tuition = 0 if test_only else parse_money(summary["balance_due"])
    tests = sum(row["amount"] for row in charges)
    extra = parse_money(surcharge or 0)
    return {"tuition": tuition, "test_fees": tests, "online_surcharge": extra,
            "total": tuition + tests + extra, "charges": charges}


@app.route("/api/parent/submit-combined-payment", methods=["POST"])
@_lock_test_updates
def parent_submit_combined_payment():
    data, error = require_json_object()
    if error:
        return error
    family_id, error = _require_parent_family_id(data.get("family_id"))
    if error:
        return error
    if not family_id:
        return jsonify({"error": "Parent login required."}), 401
    reference = data.get("transaction_ref")
    if not isinstance(reference, str) or not reference.strip() or len(reference.strip()) > 120:
        return jsonify({"error": "Enter a valid transaction reference."}), 400
    reference = reference.strip()
    payments = _combined_payments()
    existing = next((row for row in payments.values()
                     if row["transaction_ref"].casefold() == reference.casefold()), None)
    if existing:
        if existing["family_id"] == family_id and existing["status"] != "REJECTED":
            return jsonify({"success": True}), 200
        return jsonify({"error": "This transaction reference has already been used."}), 409
    if _pending_combined_payment(family_id):
        return jsonify({"error": "A payment is already awaiting verification."}), 409

    month = pkt_today().strftime("%B %Y")
    summary, invoice, error, status = _family_fee_summary_for_month(family_id, month)
    if error:
        return jsonify({"error": error}), status
    settings, ok = get_cached_academy_settings(get_headers())
    method = next((item for item in (((settings or {}).get("payment_methods") or []) if ok else [])
                   if isinstance(item, dict) and item.get("id") == data.get("payment_method_id")
                   and item.get("enabled", True) and item.get("account_number")), None)
    if not method:
        return jsonify({"error": "This online payment method is unavailable."}), 409
    quote = _combined_payment_quote(summary, _parent_test_fees(family_id),
                                    surcharge=_resolve_payment_method_surcharge(settings, method.get("id")))
    if not quote or quote["total"] != data.get("expected_total"):
        return jsonify({"error": "The balance changed. Refresh the portal to check the new total."}), 409
    if quote["tuition"] and (summary["status"] == "VERIFICATION_PENDING" or
                             (summary["billing_mode"] == "STUDENT" and summary["status"] == "PARTIALLY_PAID")):
        return jsonify({"error": "Ask the academy to resolve the existing tuition payment first."}), 409

    payment_id = uuid.uuid4().hex
    payments[payment_id] = {**quote, "id": payment_id, "family_id": family_id, "month": month,
                            "transaction_ref": reference, "payment_method": method.get("label") or method["id"],
                            "status": "PENDING", "created_at": pkt_now().isoformat()}
    _fee_store_set("combined_online_payments", payments)
    _notify_admins_async(family_id, "Payment waiting for your check",
                         f"Rs. {int(float(payments[payment_id].get('total') or 0)):,} online ({method.get('label') or 'online'}), reference {reference}.",
                         tag=f"admin-pay-{payment_id}")
    return jsonify({"success": True}), 201


@app.route("/api/fees/combined-payments", methods=["GET"])
def combined_payments_collection():
    payments = sorted(_combined_payments().values(), key=lambda row: row["created_at"], reverse=True)
    pending = [row for row in payments if row["status"] == "PENDING"]
    approved = [row for row in payments if row["status"] == "APPROVED"][:10]
    if not pending and not approved:
        return jsonify([])
    families, error = fetch_all("families", {"select": "id,guardian_name"})
    if error:
        return jsonify({"error": "Could not load family names."}), 502
    names = {row["id"]: row.get("guardian_name", "") for row in families}
    return jsonify([{**row, "family_name": names.get(row["family_id"], "")}
                    for row in pending + approved])


@app.route("/api/fees/combined-payments/<payment_id>", methods=["POST"])
@_lock_test_updates
def combined_payment_review(payment_id):
    data, error = require_json_object()
    if error:
        return error
    action = data.get("action")
    if action not in ("approve", "reject"):
        return jsonify({"error": "Choose approve or reject."}), 400
    payments = _combined_payments()
    payment = payments.get(payment_id)
    if not payment:
        return jsonify({"error": "Payment not found."}), 404
    if payment["status"] == "APPROVED" and action == "approve":
        return jsonify({"success": True})
    if payment["status"] != "PENDING":
        return jsonify({"error": "Payment has already been reviewed."}), 409

    fees = load_test_fees()
    fee_by_id = {row["id"]: row for row in fees}
    included = [fee_by_id.get(charge["id"]) for charge in payment["charges"]]
    if any(row is None or row["family_id"] != payment["family_id"]
           or parse_money(row["amount"]) != charge["amount"]
           or (row["status"] != "PENDING" and row.get("combined_payment_id") != payment_id)
           for row, charge in zip(included, payment["charges"])):
        return jsonify({"error": "A test charge changed. Check the payment and contact the family."}), 409

    if payment["tuition"]:
        family_id, month = payment["family_id"], payment["month"]
        with _fee_invoice_save_lock:
            summary, invoice, error, status = _family_fee_summary_for_month(family_id, month)
            if error:
                return jsonify({"error": error}), status
            same_payment = (invoice and invoice.get("status") == "PAID"
                            and invoice.get("transaction_ref") == payment["transaction_ref"]
                            and parse_money(invoice.get("base_fee") or 0) == payment["tuition"])
            if same_payment and action == "reject":
                return jsonify({"error": "Tuition was already recorded. Finish approving this payment."}), 409
            if action == "approve" and not same_payment:
                if (parse_money(summary["balance_due"]) != payment["tuition"]
                        or summary["status"] == "VERIFICATION_PENDING"
                        or (summary["billing_mode"] == "STUDENT" and summary["status"] == "PARTIALLY_PAID")):
                    return jsonify({"error": "The tuition balance changed. Check the payment before approving."}), 409
                _, error, status = save_fee_invoice(family_id, month, None, {
                    "base_fee": payment["tuition"], "online_surcharge": payment.get("online_surcharge", 0), "status": "PAID",
                    "payment_method": payment["payment_method"], "transaction_ref": payment["transaction_ref"],
                    "paid_at": pkt_now().isoformat(), "due_date": pkt_today().isoformat(),
                }, combined_payment_id=payment_id)
                if error:
                    return jsonify({"error": error}), status
    if action == "approve":
        for row in included:
            row.update(status="PAID", paid_at=pkt_now().isoformat(),
                       payment_method=payment["payment_method"], combined_payment_id=payment_id)
        _fee_store_set("test_fees", fees)
    elif any(row.get("combined_payment_id") == payment_id for row in included):
        return jsonify({"error": "Test fees were already recorded. Finish approving this payment."}), 409
    payment["status"] = "APPROVED" if action == "approve" else "REJECTED"
    _fee_store_set("combined_online_payments", payments)
    return jsonify({"success": True})


@app.route("/api/test-fees/reminder-preview")
def test_fee_reminder_preview():
    today = pkt_today().isoformat()
    pending = [fee for fee in load_test_fees()
               if fee.get("status") == "PENDING" and
               (fee.get("due_date") or "9999-12-31") <= today and
               (fee.get("billing_month") or "9999-12") <= today[:7]]
    return jsonify(sorted(pending, key=lambda fee: fee["due_date"]))


def _parent_test_schedule(family, pricing):
    today = pkt_today().isoformat()
    registrations = {fee.get("session_id") for fee in load_test_fees()
                     if fee.get("family_id") == family["id"]}
    tuition_classes = {student.get("class_level") for student in family["students"]
                       if pricing.get(student["id"], {}).get("type") != "TEST_ONLY"}
    my_classes = {student.get("class_level") for student in family["students"]}

    def shown(row):
        mine = [c for c in row.get("classes", []) if c in my_classes] or list(my_classes)
        return [sub for sub in row.get("subjects", []) if any(sub not in _class_blocked_subjects(c) for c in mine)]

    return [{**{key: row.get(key) for key in ("id", "title", "date", "time")}, "subjects": shown(row)}
            for row in sorted(load_test_sessions(), key=lambda row: row.get("date", ""))
            if row.get("date", "") >= today and (row["id"] in registrations or
                (row.get("compulsory") and tuition_classes.intersection(row.get("classes", []))))]


def _test_fee_changes():
    data = _fee_store_get("test_fee_changes", {})
    return data if isinstance(data, dict) else {}


def _fee_in_pending_payment(fee):
    pending = _pending_combined_payment(fee.get("family_id"))
    return bool(pending and any(charge["id"] == fee.get("id") for charge in pending["charges"]))


def _fee_is_changeable(fee, session_row):
    """A parent may ask to change a test fee only while it is unpaid, not in a payment waiting for
    approval, and the test has not happened yet."""
    return bool(fee.get("status") == "PENDING" and session_row
                and session_row.get("date", "") >= pkt_today().isoformat()
                and not _fee_in_pending_payment(fee))


def _fee_change_quote(fee, session_row, subjects, class_level):
    """New amount if only `subjects` are kept. Returns (amount, error)."""
    packages = session_row.get("packages")
    audience = fee.get("audience") or "member"
    if packages:
        key = "TUITION_TEST" if audience == "member" else "TEST_ONLY"
        full = packages["tuition_test_price"] if audience == "member" else packages["test_only_price"]
        if set(subjects) == set(fee.get("subjects") or []):
            return fee.get("amount"), None
        if not packages.get("allow_pick") or packages.get("mode") != "PACKAGES" or float(fee.get("amount") or 0) != float(full):
            return None, "This test is priced as a package. Please ask the academy to change the subjects."
        picked = _picked_package_fee(session_row, key, subjects, class_level)
        return (picked if picked is not None else full), None
    result = fee_plan.compute_test_fee(load_test_prices(), date.fromisoformat(session_row["date"]), audience,
                                       subjects, class_level)
    if not result.get("ok"):
        return None, result.get("error") or "Could not price those subjects."
    return result["fee"], None


def _parent_test_fees(family_id):
    """Test fee lines visible to a parent (never exposes the internal compulsory flag)."""
    current = fee_plan.month_key(pkt_today())
    sessions = {row["id"]: row for row in load_test_sessions()}
    changes = _test_fee_changes()
    visible = []
    for fee in load_test_fees():
        if fee.get("family_id") != family_id or fee.get("status") == "WAIVED":
            continue
        if str(fee.get("billing_month") or "") > current:
            continue
        session_row = sessions.get(fee.get("session_id"))
        changeable = _fee_is_changeable(fee, session_row)
        packages = (session_row or {}).get("packages")
        change = changes.get(fee.get("id"))
        visible.append({
            "id": fee.get("id"),
            "session_id": fee.get("session_id"),
            "student_id": fee.get("student_id"),
            "billing_month": fee.get("billing_month"),
            "title": fee.get("title"),
            "student_name": fee.get("student_name"),
            "subjects": fee.get("subjects") or [],
            "amount": fee.get("amount"),
            "due_date": fee.get("due_date"),
            "status": fee.get("status"),
            "can_change": changeable,
            "can_pick_subjects": bool(changeable and len(fee.get("subjects") or []) > 1
                                      and (not packages or (packages.get("allow_pick") and packages.get("mode") == "PACKAGES"))),
            "change_request": ({k: change.get(k) for k in ("action", "subjects", "new_amount", "status", "decline_note")}
                               if change and change.get("status") in ("PENDING", "DECLINED") else None),
        })
    return sorted(visible, key=lambda f: f.get("due_date") or "")


@app.route("/api/parent/test-fee/<fee_id>/change", methods=["POST", "DELETE"])
def parent_test_fee_change(fee_id):
    family_id, error = _require_parent_family_id()
    if error:
        return error
    if not family_id:
        return jsonify({"error": "Parent login required."}), 401
    with _fee_store_lock:
        fee = next((f for f in load_test_fees() if f.get("id") == fee_id and f.get("family_id") == family_id), None)
        if not fee:
            return jsonify({"error": "Test fee not found."}), 404
        session_row = next((row for row in load_test_sessions() if row["id"] == fee.get("session_id")), None)
        changes = _test_fee_changes()
        if request.method == "DELETE":
            if changes.get(fee_id, {}).get("status") != "PENDING":
                return jsonify({"error": "There is no waiting request to withdraw."}), 404
            changes.pop(fee_id)
            _fee_store_set("test_fee_changes", changes)
            return jsonify({"success": True})
        if not _fee_is_changeable(fee, session_row):
            return jsonify({"error": "This fee can no longer be changed here. Please contact the academy."}), 409
        data, json_err = require_json_object()
        if json_err:
            return json_err
        action = data.get("action")
        if action not in ("subjects", "skip"):
            return jsonify({"error": "Choose which subjects to keep, or that your child is not sitting the test."}), 400
        record = {"fee_id": fee_id, "session_id": fee["session_id"], "session_title": (session_row or {}).get("title", ""),
                  "family_id": family_id, "student_id": fee.get("student_id"), "student_name": fee.get("student_name"),
                  "old_subjects": fee.get("subjects") or [], "old_amount": fee.get("amount"),
                  "action": action, "status": "PENDING", "sent_at": pkt_now().isoformat()}
        if action == "subjects":
            chosen = data.get("subjects")
            if (not isinstance(chosen, list) or not chosen or any(not isinstance(item, str) for item in chosen)
                    or not set(chosen).issubset(fee.get("subjects") or [])):
                return jsonify({"error": "Choose at least one of the subjects on this fee."}), 400
            chosen = [item for item in fee["subjects"] if item in chosen]
            if set(chosen) == set(fee["subjects"]):
                return jsonify({"error": "All subjects are still ticked. Untick one, or choose not to sit the test."}), 400
            student = _fetch_student_with_family(fee.get("student_id"))
            if not student or student.get("family_id") != family_id:
                return jsonify({"error": "Student not found."}), 404
            amount, quote_error = _fee_change_quote(fee, session_row, chosen, student.get("class_level"))
            if quote_error:
                return jsonify({"error": quote_error}), 409
            record.update(subjects=chosen, new_amount=amount, class_level=student.get("class_level"))
            if data.get("preview") is True:
                return jsonify({"preview": True, "subjects": chosen, "new_amount": amount, "old_amount": fee.get("amount")})
        elif data.get("preview") is True:
            return jsonify({"preview": True, "new_amount": 0, "old_amount": fee.get("amount")})
        earlier = changes.get(fee_id) or {}
        _fee_store_set("test_fee_changes", {**changes, fee_id: record})
    if not (earlier.get("status") == "PENDING" and earlier.get("action") == record["action"]
            and earlier.get("subjects") == record.get("subjects")):
        what = (f"{record['student_name']} is not sitting {record['session_title'] or 'the test'} (fee Rs. {int(float(record['old_amount'] or 0)):,} would be removed)."
                if action == "skip" else
                f"{record['student_name']} wants only {', '.join(record['subjects'])} for {record['session_title'] or 'the test'} "
                f"(Rs. {int(float(record['old_amount'] or 0)):,} becomes Rs. {int(float(record['new_amount'] or 0)):,}).")
        _notify_admins_async(family_id, "Test fee change request", what, tag=f"admin-feechange-{fee_id}")
    return jsonify({"success": True, "request": record})


@app.route("/api/test-fee-changes", methods=["GET"])
def list_test_fee_changes():
    rows = sorted(_test_fee_changes().values(), key=lambda row: row.get("sent_at") or "", reverse=True)
    return jsonify(rows)


@app.route("/api/test-fee-changes/<fee_id>/review", methods=["POST"])
@_lock_test_updates
def review_test_fee_change(fee_id):
    data, json_err = require_json_object()
    if json_err:
        return json_err
    action = data.get("action")
    if action not in ("approve", "decline"):
        return jsonify({"error": "Choose approve or decline."}), 400
    changes = _test_fee_changes()
    change = changes.get(fee_id)
    if not change:
        return jsonify({"error": "Request not found."}), 404
    if change.get("status") != "PENDING":
        return jsonify({"request": change})
    fees = load_test_fees()
    fee = next((f for f in fees if f.get("id") == fee_id), None)
    if action == "approve":
        session_row = next((row for row in load_test_sessions() if row["id"] == change.get("session_id")), None)
        if not fee or not _fee_is_changeable(fee, session_row):
            return jsonify({"error": "The fee was paid, removed or is in a payment waiting for approval, or the test has passed. Decline this request or sort the fee out first."}), 409
        if change["action"] == "skip":
            fee.update(status="WAIVED", waived_reason="Parent will not sit this test (approved)",
                       waived_at=pkt_now().isoformat())
        else:
            amount, quote_error = _fee_change_quote(fee, session_row, change["subjects"], change.get("class_level"))
            if quote_error:
                return jsonify({"error": quote_error}), 409
            fee.update(subjects=change["subjects"], amount=amount, status="PENDING" if amount else "WAIVED")
        _fee_store_set("test_fees", fees)
        change.update(status="APPROVED", reviewed_at=pkt_now().isoformat())
    else:
        note = parse_text(data.get("note", ""), "Note", required=False, max_len=200) if isinstance(data.get("note", ""), str) else ""
        change.update(status="DECLINED", reviewed_at=pkt_now().isoformat(), decline_note=note)
    _fee_store_set("test_fee_changes", {**changes, fee_id: change})
    _notify_test_fee_change(change, fee)
    return jsonify({"request": change})


def _notify_test_fee_change(change, fee):
    who = change.get("student_name") or "your child"
    test = change.get("session_title") or "the test"
    if change["status"] == "APPROVED" and change["action"] == "skip":
        title, body = "Test fee removed", f"{who} is not sitting {test}. The fee is removed."
    elif change["status"] == "APPROVED":
        title = "Test fee updated"
        body = f"{test} for {who} is now Rs. {int(float((fee or {}).get('amount') or 0)):,} for {', '.join(change['subjects'])}."
    else:
        title = "Test fee change not approved"
        body = f"The academy kept the original fee for {who}. " + (change.get("decline_note") or "Please contact the office for details.")
    family_id = change.get("family_id")

    def _send():
        try:
            send_push_to_family(family_id, title, body, url="/parent", tag=f"tfc-{change.get('fee_id')}")
        except Exception:
            logging.exception("Could not send test fee change notification")

    if app.config.get("TESTING"):
        _send()
    else:
        threading.Thread(target=_send, daemon=True).start()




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
