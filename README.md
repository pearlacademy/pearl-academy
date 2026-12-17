# Pearl Academy — Tuition Management App & 3-Portal PWA

Installable, offline-capable Progressive Web App (PWA) for **Pearl Academy** built with Flask, Supabase, and free Web Push notifications.

## Key Features
- **3 Installable PWAs:** Admin Dashboard (`/`), Teacher Portal (`/teacher`), and Parent & Student Portal (`/parent`) with role-isolated offline caches (`static/sw.js`).
- **3 Default Rooms:** `Primary`, `Middle`, and `High` (editable in Admin → Rooms; each room holds multiple class levels).
- **Database-Managed Teacher Profiles:** Admin manages teachers in the **Teachers** tab with **Phone Number + Password** login and **strict room-scoped access** (1 teacher → 1 or multiple rooms; multiple teachers can share the same room).
- **3-State Attendance & Live Sync:** `PRESENT` | `LEAVE` | `ABSENT`, Custom Sundays, live per-room completion pills, and friendly save reminders.
- **Custom Family & Sibling Fees + Flexible Payment Methods:** Cash (Rs. 0 surcharge) + Admin-configurable online accounts (JazzCash, EasyPaisa, Bank/Raast, SadaPay, NayaPay, etc.).
- **Class-Targeted Notices, Quizzes & Free Web Push:** Instant absent alerts, quiz results, class announcements, and automatic alternate-day fee reminders.
- **Optional Plug-and-Play Meta WhatsApp Cloud API (Fee Reminders Only):** Inactive by default (Rs. 0/month). Can be enabled anytime from **Admin → Settings** with zero code changes.

## Fees, tests and reminders
- **Fee plan (Admin → Settings → Fee plan):** starts empty. Tick the classes that use it, then type your own subject prices, optional caps and test prices. Nothing is charged until you do, and new prices only start from the month you choose. Old invoices are never changed.
- **Test sessions and packages (Admin → Fees → Tests):** for the classes you choose (never Quran classes). Parents see the packages you switch on in the **Packages** tab of the parent app and send a request; you approve it.
- **Online payments:** use the payment methods and per-method extra charge you set in Settings → Payment Methods. A parent can pay tuition and test fees together in one transfer.
- **Overdue:** on by default. Families past their due day are listed in a collapsible box on the Fees tab.
- **Who was already reminded today:** the Fees tab shows every family notified today (time, kind, delivered or not). Before you send a reminder again, the app tells you who was already notified and asks you to confirm.
- **Alerts to the admin phone:** tap "Get an alert when a parent sends a request" in the side menu on the admin phone. Only that phone is alerted.
- **Help:** the Help tab in the admin app explains each screen in plain words.

## Credits
Built by **Amina Khan** ([@aaminahhkhan](https://github.com/aaminahhkhan)) for Pearls Science & Quran Academy.

## Setup
1. Run `docs/supabase_schema.sql` in your Pearl Academy Supabase SQL Editor.
2. Copy `.env.example` to `.env` and fill in fresh Pearl Academy credentials.
3. Install dependencies and run locally:
   ```bash
   pip install -r requirements.txt
   python app.py
   ```
4. Run automated tests:
   ```bash
   python -m unittest test_app.py -v
   python -m pytest -q          # runs every test file
   ```
5. The parent app uses a precompiled stylesheet. After changing `templates/parent_portal.html`, run `scripts/build-parent-css.sh` and commit `static/parent.min.css`.
6. The server runs as **one** gunicorn worker with 8 threads (see `Procfile`). Keep it at one worker: reminder de-duplication and fee-data safety locks live in the process.
