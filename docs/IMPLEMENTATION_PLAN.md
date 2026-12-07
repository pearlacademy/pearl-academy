# Pearl Academy — Phased Implementation Plan

**Project Folder:** `d:\pearl_academy` *(separate standalone project — do NOT mix with PEMS)*  
**GitHub Repo:** `https://github.com/pearlacademy/pearl-academy`  
**Full Specification:** See `docs/PEARL_ACADEMY_REQUIREMENTS.md`

---

## Strict Isolation & Zero-PEMS-Data Rule
Before any commit or push to `pearlacademy/pearl-academy`:
- **NEVER copy:** `.env`, `seed_data.py`, `notifications_history.json`, `parent_activity.json`, `push_subscriptions.json`, `sunday_schedule.json`, `announcement_templates.json` (with PEMS data), `docs/screenshots/`, or any PEMS database credentials, VAPID keys, JazzCash numbers, or teacher names (`Khadija`, `Abdullah`, `Amina`).
- Every key (`SECRET_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `SUPABASE_URL`, `SUPABASE_KEY`, `ADMIN_PASSWORD`) must be **freshly generated** for Pearl Academy.

---

## Phase 1 — Clean Project Scaffolding (`d:\pearl_academy`)
1. Initialize Git in `d:\pearl_academy` and connect remote `origin` to `https://github.com/pearlacademy/pearl-academy`.
2. Create clean `.gitignore` (excluding `.env`, `seed_data.py`, `*.json` runtime data files, `__pycache__/`, `.venv/`).
3. Scaffold core Flask + Gunicorn + `pywebpush` application structure (`app.py`, `templates/`, `static/`, `requirements.txt`, `Procfile`, `render.yaml`, `.env.example`, `README.md`) cleanly rebranded to **Pearl Academy**:
   - Service name in `render.yaml`: `pearl-academy`
   - Cache namespaces in `static/sw.js`: `pearl-parent-v1`, `pearl-teacher-v1`, `pearl-admin-v1`, `pearl-static-v1`
   - `localStorage` keys: `pearl_parent_cache`, `pearl_child_cache_<id>`
   - Remove legacy unused Twilio `send_whatsapp` stub and hardcoded `TEACHER_ACCOUNTS` / Khadija / Abdullah room defaults.

## Phase 2 — Upgraded Supabase Database Schema (`docs/supabase_schema.sql`)
Create a single clean, idempotent SQL setup script for Pearl Academy's Supabase project with **RLS enabled on every table**:
1. Core tables: `families` (with `whatsapp_opt_in BOOLEAN NOT NULL DEFAULT true`), `students` (with `hall_name TEXT NOT NULL DEFAULT 'Primary'`), `attendance` (`PRESENT`, `LEAVE`, `ABSENT`), `fee_invoices` (family & per-student modes), `quizzes`, `quiz_scores`, `announcements`, `academy_settings`.
2. **NEW `teachers` table:**
   - `id UUID PRIMARY KEY DEFAULT gen_random_uuid()`
   - `name TEXT NOT NULL`
   - `phone TEXT NOT NULL UNIQUE` *(login ID, normalized)*
   - `password_hash TEXT NOT NULL`
   - `assigned_rooms TEXT[] NOT NULL DEFAULT '{}'` *(e.g. `['Primary']`, `['Middle', 'High']`, or `['ALL']`)*
   - `is_active BOOLEAN NOT NULL DEFAULT true`
   - `created_at TIMESTAMPTZ`
3. **NEW `payment_methods` JSONB on `academy_settings`:**
   - Stores array of online payment methods (`id`, `label`, `account_title`, `account_number`, `extra_fee`, `enabled`), while Cash (Rs. 0 surcharge) is always built-in.
4. **NEW `whatsapp_settings` (in `academy_settings` / KV):**
   - `enabled`, `phone_number_id`, `access_token` *(masked on GET)*, `template_name`, `query_contact_text`.
5. **NEW `notification_logs` table:**
   - `id`, `family_id`, `channel` (`push` | `whatsapp`), `kind` (`fee`, `quiz`, `announcement`, `absent`), `title`, `body`, `status` (`sent` | `failed`), `provider_message_id`, `error_message`, `created_at`.
6. **NEW `push_subscriptions` table:**
   - Durable storage for parent & teacher Web Push endpoints (replaces fragile local JSON files).

## Phase 3 — Teacher Profiles, Phone Login & Strict Room Isolation
1. **Admin `Teachers` Tab:**
   - Add / Edit / Deactivate teachers, assign 1 or more rooms (`Primary`, `Middle`, `High`, custom rooms, or `All Rooms`), and reset teacher passwords.
2. **Teacher Login (`/login`):**
   - Authenticate against `teachers` table using **Phone Number + Password** (using secure password hashing via `werkzeug.security`).
   - Store `teacher_id`, `teacher_name`, `assigned_rooms` in session (and re-validate against active DB record so Admin room changes / deactivation take effect immediately!).
3. **Strict Backend Room Isolation:**
   - Helper `_get_teacher_allowed_rooms()` enforced on `/api/students`, `/api/attendance`, `/api/attendance/hall-status`, `/api/halls`, `/api/quizzes`, `/api/quizzes/<id>/scores`, and `/api/teacher/edit-names`.
   - Teachers can only see/mark/quiz students whose `hall_name` is in their `assigned_rooms`.
   - Multiple teachers assigned to the same room (e.g., 3 teachers in `High`) see live `High: Taken · <Teacher Name>` pills so they never accidentally overwrite each other's attendance.
4. **3 Default Rooms (`Primary`, `Middle`, `High`):**
   - Smart room defaults by class when enrolling students (`Nursery–Class 5` → `Primary`, `Class 6–8` → `Middle`, `Pre-9th–2nd Year` → `High`), fully editable by Admin.

## Phase 4 — Flexible Payment Methods & Plug-and-Play WhatsApp Fee Module
1. **Admin → Settings → Payment Methods:**
   - Clean UI to add, edit, reorder, or toggle **JazzCash, EasyPaisa, Bank Transfer / Raast, SadaPay, NayaPay**, etc., each with its own Account Title, Account Number, and optional extra fee.
   - Parent Portal dynamically renders enabled payment methods with 1-tap Copy & live totals, and lets parents pick the method when submitting a Transaction ID.
2. **Plug-and-Play Meta WhatsApp Cloud API (Fee Reminders ONLY):**
   - Single dispatcher `send_fee_reminder_notification(family, title, body, template_params)`:
     - Always sends free **App Push** and logs to `notification_logs`.
     - Sends **Meta WhatsApp Cloud API** (`POST https://graph.facebook.com/v21.0/{phone_number_id}/messages`) **ONLY** when `whatsapp_enabled == True`, credentials are valid, and `family.whatsapp_opt_in == True`.
     - Formats Pakistani numbers automatically to `923xxxxxxxxx`.
   - **Admin → Settings → WhatsApp Fee Reminders (Optional):**
     - Clear *"Inactive (Free App Push Active)"* status badge when off.
     - Toggle ON/OFF, Phone Number ID, masked Access Token (`••••••••1234`), Template Name, Query Contact Line, and **Send Test WhatsApp** button.
     - Supports Render env var fallback (`WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_TEMPLATE_NAME`).
   - Keep 1-tap manual WhatsApp fee reminder button in Admin → Fees for iPhone/non-PWA parents.
   - Add `whatsapp_opt_in` toggle in Admin → Families form.

## Phase 5 — Comprehensive Automated Testing & Security Verification
Build isolated `test_app.py` covering:
- All PEMS core flows (3-state attendance, filtered save, sibling fees, offline-safe TID submission, quizzes, class-filtered notices, push subscriptions, logout unsubscribe, rate limiting).
- **Room isolation tests:** Teacher in `Middle` sees `Middle` students only and gets `403` when attempting to mark/edit `Primary` or `High` students.
- **Multi-teacher shared room tests:** 3 teachers assigned to `High` can all access `High` and see who marked attendance.
- **Teacher phone login & deactivation tests:** Disabled teacher immediately loses access.
- **Flexible payment methods tests:** Cash + dynamic online accounts + surcharge calculation.
- **WhatsApp Fee Reminder tests:** Completely skipped when disabled; fires with `+92` formatting when enabled + opted-in; skipped when `whatsapp_opt_in=False`; Access Token never leaked in `GET /api/settings`.
- **Zero-PEMS-leak audit:** Verify no PEMS strings, secrets, or seed files exist in `d:\pearl_academy`.

## Phase 6 — Final Fresh UI Polish, Logo & Theme (Once Owner Shares Branding)
- Apply Pearl Academy's chosen color palette in `static/pearl-theme.css` + subtle UI refinements.
- Generate `icon-512.png`, `icon-192.png`, `apple-touch-icon.png`, and `favicon.png` from Pearl Academy's logo.
- Verify all 3 PWA manifests (`/parent`, `/teacher`, `/`) and offline splash screens.

## Phase 7 — Deployment & Handover
1. Run `docs/supabase_schema.sql` in Pearl Academy's Supabase SQL Editor.
2. Generate fresh `SECRET_KEY`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and set them in Pearl Academy's Render service (`pearl-academy.onrender.com`).
3. Set up 10-minute `cron-job.org` ping to `https://pearl-academy.onrender.com/health` under Pearl Academy's Gmail.
4. Install Admin PWA on the owner's phone, create her first rooms & teacher accounts, and verify push notifications + 1-tap WhatsApp links live.
