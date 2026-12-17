# Pearls Science & Quran Academy — Feature Report & PEMS Comparison

**Academy Name:** Pearls Science & Quran Academy  
**Supervisor:** Mrs. Irsa Irfan  
**Identity:** Quran & Science Education Under One Roof *(Hifz, Nazra & Tarjuma Tafseer · Flexible Schedule)*  
**Last Updated:** December 7, 2026  
**Test Suite Status:** `14/14` Automated Unit & Security Tests Passing (`test_app.py`)  

---

## 1. Side-by-Side Comparison: PEMS vs. Pearls Science & Quran Academy

| Area | PEMS (Original Reference) | Pearls Science & Quran Academy (Upgraded) |
|---|---|---|
| **Default Rooms** | `Hall 1`, `Hall 2`, `Hall 3` | **`Primary`**, **`Middle`**, **`High`**, **`Quran`** (editable in Admin) with **smart Class → Room auto-suggestion** (`Nursery–5 → Primary`, `6–8 → Middle`, `Pre-9th–2nd Year → High`, `Nazra / Hifz / Tafseer → Quran`). |
| **Classes Management** | Hardcoded class list | **Dynamic Classes Manager (`Settings → Classes`, `/api/classes`)** — Add, Rename *(updates students automatically)*, or Delete custom Science & Quran classes (`Nazra Quran`, `Hifz-ul-Quran`, `Tarjuma & Tafseer` included by default). |
| **Teacher Management** | Static / env-based teacher list | **Full Database-Managed `teachers` Table** + Admin **Teachers** tab (Add, Edit, Reset Password, Enable/Disable, Delete). |
| **Teacher Login & Security** | Shared / basic portal access | **Individual Phone Number + Hashed Password** (`werkzeug.security`) login on `/login` with live DB re-validation on every request (deactivation = instant lockout). |
| **Room Isolation** | Teachers could view other halls | **Strict Server-Side Room Isolation** across `/api/halls`, `/api/students`, `/api/attendance*`, `/api/quizzes*`, and `/api/teacher/*`. Supports 1 room, multiple rooms, `All Rooms`, and 3+ teachers sharing one room. |
| **Teacher Profiles & Subjects** | Name only | **Subjects Taught** 1-tap chip picker (`Quran (Nazra)`, `Hifz`, `Tarjuma & Tafseer`, `Islamiat`, `Math`, `Physics`, `Chemistry`, `Biology`, `Computer`, `English`, `Urdu`, `General Science`, `All Primary`) + custom subject entry. |
| **Safe Teacher Password Editing** | Plain password field | When editing an existing teacher, password input is hidden behind a green **`🔒 Password is set & saved`** banner with an explicit **`Change Password`** button to prevent accidental resets. |
| **Custom Sunday Classes** | Managed separately | **Live Roll-Call Sunday Banner** (auto-appears on Sundays on both Admin & Teacher Portal): 1-tap **`Enable All Classes`**, **`Select Classes`** with Primary/Middle/High presets, **`Edit Classes`**, **`Turn Off`**, and 1-tap **`🔔 Notify Parents`** push. |
| **Admin → Teacher Permissions** | Not available | **Settings → Permissions** toggle (**Manage Custom Sunday Classes**). When OFF, Teacher Portal hides Sunday edit controls (even in Admin preview) and backend blocks teacher `POST`/`DELETE /api/sunday-schedule` with `403`. |
| **Family Admission & Siblings** | Single student at admission, auto-only password | **Multi-Sibling Admission** (`+ Add Sibling` dynamic rows with auto-room mapping) + **`+ Add Sibling`** button on every existing Family card. |
| **Family Passwords** | Auto-generated only | Admin can type a custom password, click the **`crypto.getRandomValues()` generator**, or leave blank for **`generate_unique_family_password()`** (8-char `XXXX-XXXX`, DB-checked to guarantee zero duplicates). |
| **WhatsApp Login Sharing** | Manual copy/typing | **1-Tap Free WhatsApp Login Share** (`wa.me`) modal after creating a family/teacher or resetting a password, plus **`Send Login`** on every Family card and **`Login`** on every Teacher card (includes Portal URL, Phone, Password, Children/Rooms). |
| **Payment Methods** | Hardcoded JazzCash / EasyPaisa | **Flexible Admin-Managed Payment Methods**: Cash (`Rs. 0`, always ON) + dynamic online accounts (JazzCash, EasyPaisa, Bank/Raast, SadaPay, NayaPay, or custom IBAN) with per-method optional surcharge, enable/disable, reorder, and live Parent Portal fee calculation. |
| **WhatsApp Fee Reminders (API)** | Not available | **Plug-and-Play Optional Meta WhatsApp Cloud API** (Fee Reminders ONLY, OFF by default = 100% free Web Push). Masked token storage, Render env fallback, per-family `whatsapp_opt_in`, built-in Test button, and `notification_logs` audit table. |
| **Admin Dashboard Layout** | Stacked top bars + 8 horizontal tabs | **Modern Left-Sidebar Admin Shell** on desktop (brand card, live Students/Families/Present/Absent KPI block, grouped Daily/Directory/Academy nav, quick portal footer) + compact single-row Roll Call toolbar. |
| **Settings UI Architecture** | Long vertical stack of forms | **Standard SaaS Left-Sidebar Settings** (`Payment Methods`, `WhatsApp API`, `Teacher Ping`, `Permissions`) showing one focused panel at a time with progressive disclosure. |
| **Attendance History Register** | Basic summary / separate view | **Month Picker + Full Day-by-Day Class Register** (`P`/`A`/`L` color chips, sticky Student column, `☀️ SUN` amber columns, `Custom Sundays Only` filter, Summary Pills Bar). |
| **Error & Exception Handling** | Raw Supabase `r.text` leaked to UI | **Centralized Exception Layer**: `_friendly_supabase_error()` across all 25 API sites + global `@app.errorhandler` for `Timeout`, `ConnectionError`, `RequestException`, and unexpected `Exception` + UI `try/catch`. |
| **Automated Test Suite** | Minimal | **14 Isolated Automated Tests** (`test_app.py`) including room isolation, deactivation lockout, draft/finalized attendance, flexible surcharges, WhatsApp token security, Sunday permissions, exception handling, and zero-PEMS-leak audit. |

---

## 2. Core Build Phases (Phases 1–5 Summary)

- **Phase 1 — Clean Project Scaffolding:** Fresh Git repo (`pearl-academy`), `requirements.txt`, `Procfile`, `render.yaml`, `.env.example`, modular `static/pearl-theme.css`, isolated PWA manifests & service worker (`pearl-static-v1`, `pearl-parent-v1`, `pearl-teacher-v1`, `pearl-admin-v1`), and fresh Pearls icons.
- **Phase 2 — Upgraded Supabase Schema:** Idempotent `docs/supabase_schema.sql` with RLS enabled on all 11 tables (`families`, `teachers`, `students`, `attendance`, `fee_invoices`, `quizzes`, `quiz_scores`, `announcements`, `academy_settings`, `push_subscriptions`, `notification_logs`), applied live to Supabase.
- **Phase 3 — Teacher Auth, Room Isolation & PEMS Attendance Sync:** Synced Draft vs. Finalized attendance (`[DRAFT]` / `[DRAFT:PREV]` hidden from parents until finalized, absent correction inbox pruning, serialized Teacher write queue, Teacher History tab, Admin Draft banner) + full `/api/teachers` CRUD and strict room isolation.
- **Phase 4 — Flexible Payment Methods & Optional WhatsApp Fee Module:** Dynamic `payment_methods` JSONB manager, per-method surcharge calculator, optional Meta Cloud API dispatcher for Fee Reminders only, masked token handling, and `POST /api/settings/test-whatsapp`.
- **Phase 5 — Automated Security & Regression Verification:** Built `test_app.py` verifying room isolation, multi-teacher shared rooms, deactivation lockout, draft/finalized flow, surcharges, WhatsApp security, rate limiting, and zero PEMS leaks.

---

## 3. Detailed Post-Phase Changelog (Changes Made After Phase 5)

Every enhancement below was designed, implemented, and verified after Phase 5 completion based on live testing feedback:

### C1. Quick Editable Announcement Templates in Admin Notices
- **Files:** `templates/index.html`
- **Specification:** Added quick reusable announcement templates dropdown, inline **Edit Template**, **Save as New Template**, **All Classes / Select Specific Classes** multi-checkbox targeting, and announcement delete controls to the Admin **Notices** tab.

### C2. Centralized Exception Handling & Database Grants
- **Files:** `app.py`, `templates/index.html`, `docs/supabase_schema.sql`, `test_app.py`
- **Specification:**
  - Added `_friendly_supabase_error()` and `_supabase_error_response()` in `app.py` and replaced all 25 raw `r.text` / `resp.text` API error returns so raw Supabase JSON/HTML never appears in browser alerts.
  - Translates `401/403` invalid API key → `503`, `42501` missing table grants → `503` with exact SQL fix hint, `23505` duplicate key → `409`, `23503` FK violation → `400`, missing table → `500`.
  - Added global Flask `@app.errorhandler` handlers for `requests.exceptions.Timeout` (`504`), `ConnectionError` (`503`), `RequestException` (`502`), and unexpected `Exception` (`500`) returning clean JSON on `/api/*`.
  - Added `GRANT USAGE / ALL PRIVILEGES` for `service_role` to `docs/supabase_schema.sql` and wrapped Admin Settings `fetch()` calls in `try/catch`.
  - Added `TestExceptionHandling` unit tests in `test_app.py`.

### C3. Live Roll-Call Sunday Classes System + Optional Parent Push
- **Files:** `app.py`, `templates/index.html`, `templates/teacher_portal.html`, `test_app.py`
- **Specification:**
  - Enabled `/api/sunday-schedule` (`GET`, `POST`, `DELETE`) for teachers in `enforce_staff_auth()`.
  - Added a context-aware **Sunday Classes Banner** right on the Roll Call screen (hidden Mon–Sat, auto-appears whenever a Sunday date is selected) in both Admin and Teacher Portal:
    - **1-Tap `Enable All Classes`** to open all 15 classes immediately.
    - **`Select Classes`** inline chip picker with quick group presets (`All`, `Primary (Nursery–5)`, `Middle (6–8)`, `High (Pre-9th–2nd Yr)`, `Clear`), individual class chips, and optional note.
    - **1-Tap `🔔 Notify Parents`** button on the active Sunday banner + optional `Notify Parents` checkbox inside the picker (`notify_parents: true` on `POST /api/sunday-schedule`, default `false` to prevent accidental spam) sending Web Push + Parent Inbox notices only to families of enabled classes.
    - **`Edit Classes`** and **`Turn Off`** controls right on the banner.

### C4. Admin → Teacher Feature Permissions Control
- **Files:** `app.py`, `templates/index.html`, `templates/teacher_portal.html`, `test_app.py`
- **Specification:**
  - Added `load_teacher_permissions()` / `save_teacher_permissions()` (persisted via `supabase_kv` under `teacher_permissions` — zero SQL migration required) and `GET /api/teacher/permissions`.
  - Integrated `allow_teacher_sunday_schedule` into `GET/POST /api/settings` and the **Settings → Permissions** panel.
  - Enforced server-side `403` on teacher `POST`/`DELETE /api/sunday-schedule` when disabled by Admin.
  - Updated Teacher Portal UI to strictly mirror `allow_teacher_sunday_schedule` (hiding all Sunday edit/enable buttons when OFF, even during Admin preview).
  - Verified live round-trip persistence in Supabase + added automated `403` test in `test_app.py`.

### C5. Standard SaaS Sidebar Settings Architecture
- **Files:** `templates/index.html`
- **Specification:**
  - Replaced stacked vertical Settings cards with a **Left Category Sidebar + Single Focused Panel** (`Payment Methods`, `WhatsApp API`, `Teacher Ping`, `Permissions`; horizontal pill strip on mobile).
  - Applied progressive disclosure: **Add Online Payment Account** is tucked inside a collapsible `+ Add Account` drawer, and **Meta API Credentials & Test** stays collapsed inside `<details>` when WhatsApp is OFF (auto-expanding when toggled ON).

### C6. Multi-Sibling Admission & Guaranteed-Unique Family Passwords
- **Files:** `app.py`, `templates/index.html`
- **Specification:**
  - Upgraded `POST /api/families` to accept a `students: [...]` array (backward-compatible with single `student_name`) and an optional custom `password` (min 4 chars).
  - Added `generate_unique_family_password()` in `app.py`: uses `secrets.choice()` (8-char `XXXX-XXXX`, $32^8 \approx 1.1 \times 10^{12}$ combinations) and queries existing `families.password` in Supabase to guarantee zero duplicates.
  - Upgraded UI generator `generateNfPassword()` to use `crypto.getRandomValues()` and check against loaded `familiesData`.
  - Upgraded **New Family Admission** modal with custom/auto Parent Password input + dynamic **Students / Siblings** list (`+ Add Sibling`, per-row Class → auto-suggested Room).
  - Added student chips, saved `🔑` password pill, and **`+ Add Sibling`** modal (`#modal-add-sibling`) to every existing Family card.

### C7. Official Academy Branding Update
- **Files:** `app.py`, `templates/index.html`, `templates/teacher_portal.html`, `templates/parent_portal.html`, `templates/login.html`, `static/manifest*.json`
- **Specification:**
  - Updated academy name across all portals, push notifications, WhatsApp messages, announcement templates, and PWA manifests to **Pearls Science & Quran Academy**.
  - Added **Supervisor: Mrs. Irsa Irfan**, **Quran & Science Education Under One Roof**, and **Hifz, Nazra & Tarjuma Tafseer · Flexible Schedule** cleanly without breaking mobile widths.
  - Kept PWA home-screen `short_name` compact (`Pearls`, `Pearls Teacher`, `Pearls Admin`).

### C8. Enhanced Teacher Admission, Safe Password Reset & Subjects Taught
- **Files:** `app.py`, `templates/index.html`, `test_app.py`
- **Specification:**
  - Added `teacher_meta` KV storage (`load_teacher_meta()` / `save_teacher_meta()`) and `_normalize_teacher_subjects()` integrated into `GET/POST /api/teachers` and `PATCH/DELETE /api/teachers/<id>` (zero SQL migration required).
  - Added **Password Generator** (`crypto.getRandomValues()`) + **Show/Hide Eye** toggle.
  - **Accidental Reset Protection:** When editing an existing teacher, hides the password field behind a green **`🔒 Password is set & saved`** banner; Admin must explicitly click **`Change Password`** (with a **`Keep existing password`** cancel option).
  - **Smart `All Rooms` Behavior:** Checking `All Rooms` automatically unchecks and dims individual rooms; checking any individual room automatically unchecks `All Rooms`.
  - **Subjects Taught Picker:** 1-tap toggle pills tailored for Pearls Science & Quran Academy + custom subject input (supports Enter key), displayed on every Teacher card.

### C9. 1-Tap Free WhatsApp Login Share (Parents & Teachers)
- **Files:** `templates/index.html`
- **Specification:**
  - Added `#modal-share-login` modal with formatted message preview, **Copy** button, and 1-tap **`Send on WhatsApp`** (`wa.me/923...`) link containing Portal URL, Login Phone, Password, and Children/Rooms.
  - Automatically opens after creating a new family, creating a new teacher, or resetting a teacher's password.
  - Added **`Send Login`** button to every Family card and **`Login`** button to every Teacher card.

### C10. Modern Left-Sidebar Admin Dashboard Shell
- **Files:** `templates/index.html`, `static/pearl-theme.css`
- **Specification:**
  - Replaced stacked desktop top header + horizontal 8-tab bar with a fixed **Left Navigation Sidebar** (`w-60`) featuring brand card, live 2×2 **Students / Families / Present / Absent** KPI block, grouped nav (*Daily · Directory · Academy*), and footer portal shortcuts (`Parent`, `Teacher`, `Sign Out`).
  - Consolidated Roll Call header + sub-tabs + filters + action buttons into 2 clean rows and added actionable empty states (`+ Add New Family` / `Sunday Holiday`).

### C11. Roll Call `Marked By / Alert` Column Fix
- **Files:** `templates/index.html`
- **Specification:**
  - Renamed the misleading `Instant Alert` column header to **`Marked By / Alert`**.
  - Displays the marking teacher's name (`marked_by`) and automatically renders a 1-tap green **`WhatsApp Alert`** button beside every **Absent** student (desktop & mobile) pre-filled with the guardian's absent notice.

### C12. Full Day-by-Day Attendance History Register
- **Files:** `templates/index.html`
- **Specification:**
  - Upgraded **Attendance → History & Sundays** with a **Month Picker** (auto-fills start/end range), custom date range, **Room**, **Class**, and **`Custom Sundays Only`** filters.
  - Added an overall **Summary Pills Bar** (`Students`, `Present`, `Absent`, `Overall %`, `Custom Sundays`).
  - Rendered collapsible class register cards with sticky **Student** column, **Summary** (`5P / 1A · 83%` + `Sun 1/1`), and individual day columns (`TUE 1 Dec`, ..., `☀️ SUN 6 Dec` in amber) with color-coded `P` / `A` / `L` badges.

### C13. Payment Methods Edit + Separate `Quran` Room + Dynamic Classes Manager
- **Files:** `app.py`, `templates/index.html`, `test_app.py`
- **Specification:**
  - Added **`Edit`** button on every online payment account in **Settings → Payment Methods** (pre-fills the drawer to update Label, Account Title, Number/IBAN, or Extra Fee in place).
  - Added **`Quran`** as a 4th default room (`Primary`, `Middle`, `High`, `Quran`) and synced it live to Supabase.
  - Added **`Nazra Quran`**, **`Hifz-ul-Quran`**, and **`Tarjuma & Tafseer`** default classes (auto-mapping to **`Quran`** room, plus a **`Quran`** preset chip in the Sunday picker).
  - Built full **Classes CRUD** (`GET`/`POST`/`PATCH`/`DELETE /api/classes` backed by `supabase_kv`, zero SQL migration) + **Settings → Classes** panel, and updated all backend validations and UI dropdowns to read dynamically from `load_classes()`.

### C14. Slide-Over Family Detail & Full-CRUD Drawer
- **Files:** `templates/index.html`
- **Specification:**
  - Simplified Family Directory cards to clean clickable rows with 1-tap **`Send Login`** + **`Manage ▸`**.
  - Added a right-side **Slide-Over Family Drawer** (`#family-detail-drawer`) containing all CRUD controls in one clean workspace:
    - **Quick Actions:** `Send Login on WhatsApp` + `WA Opt-In` toggle + Portal/Push status badges.
    - **Edit Family Profile & Billing:** Inline edit Guardian Name, Phone, Monthly Fee, Due Day, and Parent Password (with `crypto.getRandomValues()` unique generator) via `PATCH /api/families/<id>`.
    - **Inline Sibling / Student CRUD:** `+ Add Sibling`, inline edit Name / Class *(auto-suggests Room)* / Room (`PATCH /api/students/<id>`), and remove student (`DELETE /api/students/<id>`).
    - **Danger Zone:** Delete entire family (`DELETE /api/families/<id>`) with confirmation.

### C15. Multiple Scheduled Teacher Reminders & WhatsApp Desktop Formatting Fix
- **Files:** `app.py`, `templates/index.html`
- **Specification:**
  - Upgraded **Settings → Teacher Ping** from a single daily time to **Multiple Scheduled Reminders** (up to 10 shifts/times — e.g., Morning Quran, Afternoon Science, Evening Check), each with its own **Label**, **Time (PKT)**, **Custom Message**, **Edit**, **On/Paused toggle**, **Test**, and **Delete**.
  - Updated `run_daily_teacher_attendance_reminder()` to track fired reminder IDs per date (`sent_by_date[today_iso]`) so every enabled shift reminder fires reliably once per day with zero duplicates.
  - Replaced 4-byte emojis in WhatsApp login share messages with universal bold bullets and switched to `api.whatsapp.com/send` so Windows WhatsApp Desktop never displays `` boxes.

---

## 4. Current Workspace & Deployment Status

- **Automated Tests:** `14/14` passing (`python -m unittest test_app.py -v`).
- **Live Local Server:** Running on `http://127.0.0.1:5000` connected to live Pearl Academy Supabase (`service_role` grants applied and verified).
- **Demo Data (Temporary):** 3 demo teachers, 10 demo families (19 students), 114 Dec 1–7 attendance records, 3 paid invoices, 1 notice, 1 quiz — all using fictional `030010000xx` / `030020000xx` numbers for clean 1-step deletion before real launch.
- **Git Status:** Not yet pushed to GitHub (held per user instruction until testing & Phase 6 logo/colors are finalized).
