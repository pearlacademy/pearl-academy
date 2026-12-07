# PEARL ACADEMY — Complete System Requirements & Feature Specification

> **Purpose:** Single source of truth for building **Pearl Academy** (`d:\pearl_academy`, repo `https://github.com/pearlacademy/pearl-academy`) as a **completely separate project** from PEMS Academy.
>
> **STRICT PRIVACY RULE:** **NEVER** copy or include any private PEMS data, `.env`, `seed_data.py`, student/family lists, runtime JSON logs (`notifications_history.json`, `parent_activity.json`, `push_subscriptions.json`, `sunday_schedule.json`), PEMS teacher names (`Khadija`, `Abdullah`, `Amina`), PEMS JazzCash numbers, PEMS VAPID/secret keys, or PEMS branding/icons into Pearl Academy.

---

## 1. Academy Overview
**PEARL ACADEMY** is a tuition academy management web app and installable offline-capable Progressive Web App (PWA) built for Pakistani tuition operations with:
- **3 Default Rooms:** `Primary`, `Middle`, `High` (each holding multiple classes/grades; Admin can add/rename rooms anytime).
- **Database-Managed Teacher Profiles** with **Phone + Password** login and **Strict Room-Scoped Access** (1 teacher → 1 or many rooms; 3+ teachers → same room).
- **3-State Attendance** (`PRESENT` | `LEAVE` | `ABSENT`), Custom Sundays, and live per-room status sync.
- **Custom Family & Per-Student Sibling Fees** with **Flexible Admin-Managed Payment Methods** (Cash + JazzCash, EasyPaisa, Bank/Raast, SadaPay, NayaPay, etc.).
- **Class-Targeted Announcements**, **Quizzes / Test Marks**, and **Free Web Push Notifications** across Parent and Teacher portals.
- **Plug-and-Play Optional Meta WhatsApp Cloud API (Fee Reminders ONLY):** App works 100% completely without it on free App Push + 1-tap manual WhatsApp buttons; whenever the owner is ready later, she enters her Meta credentials in **Admin → Settings** and toggles it ON with zero code changes.

---

## 2. Branding, Theme & 3 Installable PWAs

### A. Visual Identity (Fresh for Pearl Academy)
* **Theme (`static/pearl-theme.css`):** Built using clean CSS custom properties from Day 1 so the entire color palette and logo can be swapped effortlessly at the end once the owner provides Pearl Academy's official logo and color preferences.
* **App Icons:** Exported to `static/icon-512.png`, `static/icon-192.png`, `static/apple-touch-icon.png`, and `static/favicon.png` (clean Pearl Academy placeholder until final logo arrives).
* **High-Contrast Semantic Colors Preserved:** Emerald = Present / Paid, Amber = Leave / Pending / Online Payment, Rose = Absent / Overdue.

### B. Three Installable PWAs
* **Parent Portal (`/parent`):** `static/manifest.json` (`id: "/parent"`, `Pearl Academy` / `Pearl`, `standalone` + `display_override`, separated `any` and `maskable` icon entries).
* **Teacher Portal (`/teacher`):** `static/manifest-teacher.json` (`id: "/teacher"`, `Pearl Teacher`, `standalone` + `display_override`, separated `any` and `maskable` icon entries).
* **Admin Dashboard (`/`):** `static/manifest-admin.json` (`id: "/"`, `Pearl Admin`, `standalone` + `display_override`, `orientation: "any"` for tablet landscape support).
* **Staff Login (`/login`):** Links the appropriate manifest dynamically (`manifest-teacher.json` or `manifest-admin.json`).
* **Platform-Aware Install Guidance:**
  * Android/Desktop Chrome: Deferred `beforeinstallprompt` install banner + manual 3-dots fallback.
  * iOS Safari (16.4+): Step-by-step **Share (↑) → Add to Home Screen** guide (on both Parent and Teacher portals — critical because iOS Web Push only works when installed to Home Screen).
  * In-App Browsers (WhatsApp, Facebook, Instagram): Dedicated banner with 1-tap **Copy App Link** instructing parents to open in Safari/Chrome.
  * Standalone Safe Areas: `viewport-fit=cover` with `env(safe-area-inset-top)` and `env(safe-area-inset-bottom)` across mobile headers and bottom navigation bars.

### C. Role-Isolated Offline Support (`static/sw.js`)
* **Separate Role Caches:** `pearl-parent-v1`, `pearl-teacher-v1`, `pearl-admin-v1`, and `pearl-static-v1` (cleanup only evicts old `pearl-*` caches).
* **No Cross-Role Fallbacks:** Offline `/teacher` and `/` never fall back to `/parent`; uncached offline pages show a branded Pearl Academy *"You're Offline — Retry"* screen.
* **No Stale Auth HTML:** HTML routes return `Cache-Control: private, no-cache, must-revalidate`; `/api/*` returns `Cache-Control: private, no-store`; `sw.js` bypasses browser disk cache on navigations (`cache: "no-store"`) and never caches redirects.
* **Full Offline Parent Viewing:** Caches both family dashboard (`pearl_parent_cache`) and per-child attendance/quiz details (`pearl_child_cache_<id>`) in `localStorage`, auto-refreshes on `window.online`, and shows a Retry button if storage was evicted while offline.
* **Offline Banners & Clean Logout Purge:** All 3 portals show an offline status banner when disconnected, and explicit Logout awaits `CLEAR_PRIVATE_CACHE` (via `MessageChannel`) for that role before redirecting.
* **Notification Click Routing:** `notificationclick` routes/focuses the exact target portal path (`/parent` vs `/teacher`).

---

## 3. Rooms, Teacher Profiles & Strict Room-Scoped Access (NEW for Pearl Academy)

### A. 3 Default Rooms (`Primary`, `Middle`, `High`)
* Default rooms: **`Primary`**, **`Middle`**, **`High`** (Admin can add, rename, or manage rooms in the **Rooms** tab and move students individually or in bulk).
* Each room holds multiple grade/class levels sitting together (e.g., `Primary` = Nursery–Class 5, `Middle` = Class 6–Class 8, `High` = Pre-9th–2nd Year — smart defaults when adding a student, still manually overrideable).
* Class levels include: `Nursery`, `Prep`, `Class 1`–`Class 8`, `Pre-9th`, `Class 9`, `Class 10`, `1st Year`, `2nd Year`.

### B. Database-Managed Teacher Profiles (`teachers` table)
* **NO hardcoded teachers in `.env` or code.**
* Admin manages all teachers inside a dedicated **Teachers** tab:
  * **Fields:** Full Name, Phone Number (unique login ID), Password (securely hashed; Admin can reset anytime), Active/Inactive toggle, and **Assigned Rooms** (`TEXT[]`, e.g., `['Primary']`, `['Middle', 'High']`, or `['ALL']`).
* **Teacher Login:** Teachers sign in at `/login` using **Phone Number + Password**.
* **Strict Room Isolation (Enforced on Backend API + UI):**
  * A teacher assigned only `['Middle']` sees **ONLY students in the `Middle` room** (all classes inside Middle) across Attendance Roll Call, Room Status, Quizzes, and Search — they **cannot** see, fetch, or modify students from `Primary` or `High` (returns `403` or strictly filtered results on every API route).
  * **1 Teacher → Multiple Rooms:** A teacher assigned `['Middle', 'High']` can freely switch between Middle and High (never Primary).
  * **3+ Teachers → Same Room:** Multiple teachers assigned to the same room (e.g., 3 teachers in `High`) can all access `High` students, create/grade quizzes for classes inside `High`, and see live who marked today's roll call (`High: Taken · Miss Ayesha`) so nobody accidentally overwrites it.
  * Inside their assigned room(s), teachers can filter by **class/grade** (e.g., `Class 10` only) and search by student/family/class with a 1-tap clear (`×`) button.
  * **Teacher Privacy Boundaries:** Teachers can edit **only** Student Name & Family Name (`PATCH /api/teacher/edit-names`) for students in their assigned room(s) — zero fee, parent phone, password, or admin details exposed.

---

## 4. Attendance & Multi-Room Roll Call Requirements

* **3-State Roll Call (`PRESENT` | `LEAVE` | `ABSENT`):**
  * Approved `LEAVE` (amber `L`) never lowers attendance percentage and never triggers Absent push alerts or WhatsApp Absent buttons.
* **Live Per-Room Confirmation Pills:**
  * Live status pills (`Primary: Taken (saved/total · Teacher)`, `Partial`, `Not taken`, `Off`) shown in Admin (all rooms) and Teacher Portal (assigned rooms only), clickable to switch rooms.
* **Glitch-Free Live Sync & Performance:**
  * Optimistic pending-status locks + request sequence and save-timestamp guards ensure background polling (3s Teacher / 4s Admin) never overwrites a button the teacher just tapped.
  * Background polling pauses automatically when offline or when the tab/screen is hidden (`document.hidden`).
  * Fast student loading via pooled persistent HTTPS connections (`_sb_get`), parallel student + attendance fetches (`ThreadPoolExecutor`), 30-second auto-invalidating active-student cache, Roll-Call-first Admin startup, and parallel Rooms + Attendance Teacher startup.
* **Friendly Teacher "Save Attendance" Reminders:**
  * **In-App Sticky Bar:** Automatically appears at the bottom of Teacher Portal whenever an assigned room is `Partial` (`saved > 0` and `unsaved > 0`), showing the unsaved count and a 1-tap **Save Now** button; hides automatically once saved.
  * **20-Minute Friendly Phone Ping:** Starts a 20-minute timer when a teacher toggles individual students; cancels silently if they click **Save Attendance** first; if any room they touched is still `Partial` after 20 minutes, pings **only** that teacher's subscribed device(s).
* **Daily Teacher Attendance Reminder:**
  * Scheduled at **4:35 PM PKT (`16:35` UTC+5)** Mon–Sat plus Custom Sundays (configurable in Admin → Settings with enable toggle, time picker, subscribed count, and Test Ping).
  * Only marks today as sent after push delivery succeeds (`sent > 0`).
* **Teacher Notifications Inbox (🔔 Bell):** Unread badge + history of past attendance reminders and academy announcements.
* **Roll Call Controls & Communication:**
  * **Filtered-Only Save Protection** in Admin (saving while a class/room/search filter is active only saves visible filtered students).
  * **1-Tap Mark Filtered Leave** for marking an entire filtered class/room as `Leave` in one click.
  * **Custom Sunday Classes** scheduler + **Class-Wise Attendance History** + **Teacher Date Picker** (all in Pakistan Standard Time `Asia/Karachi`).
  * **Instant Absent Web Push Alerts** to parents + **1-Tap Manual WhatsApp Absent Button** + **1-Tap `"Lene ajain"` Pickup WhatsApp Pill** on Present students.
  * **Compact Mobile Roll Call & Decluttered Admin Header:** Single slim Admin top bar with 1-word tabs (`Attendance`, `Rooms`, `Teachers`, `Families`, `Fees`, `Notices`, `Quizzes`, `Settings`) and compact 2×2 mobile filter grid.

---

## 5. Custom Family Fees & Flexible Payment Methods (UPGRADED for Pearl Academy)

* **Custom Family & Individual Sibling Billing:**
  * Admin sets custom monthly fees and due days (`1`–`31`) per family, plus optional per-student sibling fees (`STUDENT` mode rolling up to `PARTIALLY_PAID` / `PAID`).
  * Clickable **`Pending`** and **`Paid (Rs. X)`** filter pills + inline `×` clear search buttons in Attendance, Families, and Fees.
* **Flexible Admin-Managed Payment Methods (NEW):**
  * **Cash in Hand:** Always available with Rs. 0 surcharge.
  * **Dynamic Online Payment Accounts in Admin → Settings:** Admin can easily add, edit, enable, or disable any online payment method (**JazzCash**, **EasyPaisa**, **Bank Transfer / Raast**, **SadaPay**, **NayaPay**, etc.) with:
    * Method label (e.g. `JazzCash`, `EasyPaisa`, `Meezan Bank`)
    * Account Title
    * Account Number / IBAN
    * Optional Online Extra Fee / Surcharge (Rs. 0 or custom amount)
  * Whatever Admin enables automatically displays on the **Parent Portal** with 1-tap **Copy Account Number** and accurate fee totals!
* **Offline-Safe TID Submission:** Parent payment proof (`POST /api/parent/submit-payment`) uses PKT month/date, shows exact server errors, and preserves the entered TID with an inline unsent notice if submitted offline (no lost TID, no accidental duplicate replay).
* **Overdue Mode:** Disabled by default (`OVERDUE_MODE_ENABLED = False`); reports zero overdue families until explicitly enabled.
* **Automatic Fee Push Reminders:** Alternate-day reminders starting **5 days before** each family's due day (`max(1, due_day - 5)`), stopping immediately once marked `PAID`, with Supabase-persisted sent log so Render redeploys never send duplicates.

---

## 6. Plug-and-Play Optional Meta WhatsApp Cloud API — Fee Reminders ONLY (NEW)

* **100% Optional & Inactive by Default:**
  * Out of the box, `whatsapp_enabled = false`. The entire app runs at **Rs. 0/month** using free Web Push Notifications + free 1-tap manual WhatsApp buttons (important fallback for iPhone parents without Home Screen PWA).
* **Safe Owner Self-Activation in Admin → Settings (Zero Code Changes Later):**
  * Toggle: **Automated WhatsApp Fee Reminders** (`OFF` / `ON`)
  * Fields: `Meta Phone Number ID`, `Meta Access Token`, `Approved Utility Template Name`, `Query Contact Line` (e.g. *"For queries, contact Miss ___ at 03xx-xxxxxxx"*).
  * **Token Security:** Stored in Supabase behind RLS (`service_role` only); **never** returned in plain text to the browser (GET API returns masked `••••••••1234` + `has_token: true`). Render env vars (`WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_TEMPLATE_NAME`) also work as automatic fallback.
  * **Send Test WhatsApp** button in Settings to verify delivery before enabling automated reminders.
* **Future-Proof Unified Dispatcher (`send_fee_reminder_notification`):**
  * Single entry point for all fee reminders:
    1. Always delivers **App Push Notification** (free).
    2. If `whatsapp_enabled == True` AND Meta credentials are configured AND family has `whatsapp_opt_in == True` → formats guardian phone to international `923xxxxxxxxx` and calls **Meta WhatsApp Cloud API** directly (no third-party BSP markup).
  * **Family Opt-In Flag:** `whatsapp_opt_in` toggle on every Family record (required by Meta policy).
  * **Durable Delivery Log (`notification_logs` table in Supabase):** Records `family_id`, `channel` (`push` | `whatsapp`), `kind` (`fee`, `quiz`, `announcement`, `absent`), `status` (`sent` | `failed`), `provider_message_id`, `error_message`, and `created_at`.

---

## 7. Parent Portal, Siblings, Notices, Quizzes & Copy Rules

* **Zero-Flash One-Time Login:** 180-day signed `HttpOnly` cookie (`SameSite=Lax`, `Secure` on HTTPS/Render) with `0ms` cached dashboard rendering. Never clears saved login on temporary network hiccups — only on `401`/`404` or explicit Logout.
* **Parent Adoption Tracking in Admin → Families:** Live clickable `✓ Logged In: X / N` and `🔔 Subscribed: Y / N` summary pills synced with filter dropdown + per-family badges, persisted in Supabase.
* **1-Tap WhatsApp Login Invite:** Short & simple English message with Pearl Academy app link, install steps, and *"Please do not share your password with anyone."* (no internal family name, no iPhone clutter).
* **Sibling Switching:** Race-free switching (`AbortController` + request sequence) with Retry UI on network failure and monthly color-coded attendance calendar + quiz marks per child.
* **Class-Filtered Notice Board:** Dashboard Notice Board displays only `"ALL"` announcements and notices targeting the family's active children's classes.
* **Notifications Bell & Push:**
  * Unified inbox for fee reminders, quiz results (`kind="quiz"` with award icon), class announcements, and deduplicated absent alerts.
  * Accurate `Date.parse()` unread badge, HTML-escaped content, thread-locked writes, and durable persistence verification (`502` on save failure, never false `201`).
  * Animated slow-floating **Install** and **Allow** buttons + automatic **"Turn On Notifications"** popup with 7-day "Maybe later" cooldown (never nags `denied` users with a blocking modal on every visit).
* **Language Toggle:** Roman Urdu (default) and English switcher.
* **Copy & Visibility Rules (Inherited from PEMS):**
  * Student Mode ("Kid Mode") code preserved but hidden from Parent header by default.
  * Avoid `"Khata"`, `"Aap Ke Bache"`, `"Hazir"`/`"Ghair Hazir"`, `"Admin Dashboard"` link on login, and fee-reminder wording on the notification opt-in prompt.
  * No `(solo)` suffix on single-student family names.
* **Quizzes:** Create/edit/delete quizzes, upsert/clear student marks with remarks, push test results to parents (`kind="quiz"`).

---

## 8. Security, Privacy, Testing & Deployment Hygiene

* **Authentication & Access Control:**
  * Admin (`/`) and Teacher (`/teacher`) routes strictly separated; Teacher endpoints strictly enforce `assigned_rooms` ownership; Parent endpoints enforce `session["parent_family_id"]` ownership.
  * Gentle per-IP failed-login rate limiting on `/api/parent/login` (15 failures per 5 minutes); no default-password hint in UI.
  * Push `/unsubscribe` and `/test-self` strictly verify device endpoint ownership (preventing cross-family unsubscribes and SSRF relay).
  * Both Parent and Teacher logouts unsubscribe that device from Web Push with bounded network timeouts so logout never hangs offline.
* **Database & Repository Hygiene:**
  * Row Level Security (RLS) enabled on **every** Supabase table with zero public `anon` policies; backend uses server-side `SUPABASE_KEY` only.
  * `.env`, `seed_data.py`, and runtime JSON files are strictly excluded via `.gitignore` and never committed to Git.
* **Automated Testing & Safe Local Dev:**
  * Isolated `test_app.py` unit test suite (running in temp files with live Supabase disabled during `TESTING=True`).
  * Local `python app.py` does not auto-start background push reminder loops unless `ENABLE_LOCAL_REMINDERS=1` is set (Render/Gunicorn production starts them automatically).
  * `/health` endpoint monitored by Pearl Academy's own `cron-job.org` (10-minute interval) so Render stays awake 24/7 (<744 hrs/mo free tier) and Supabase never pauses.
