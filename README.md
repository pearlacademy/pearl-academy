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
   ```
