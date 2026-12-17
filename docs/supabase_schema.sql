-- ============================================================================
-- PEARL ACADEMY — Complete Upgraded Supabase Database Schema
-- Idempotent setup script with Row Level Security (RLS) enabled on EVERY table.
-- Run this once in the Pearl Academy Supabase SQL Editor.
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ----------------------------------------------------------------------------
-- 1. FAMILIES
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.families (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    guardian_name TEXT NOT NULL,
    guardian_phone TEXT NOT NULL UNIQUE,
    address TEXT NOT NULL DEFAULT '',
    custom_monthly_fee NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (custom_monthly_fee >= 0),
    custom_due_day INTEGER NOT NULL DEFAULT 10 CHECK (custom_due_day BETWEEN 1 AND 31),
    parent_pin TEXT NOT NULL DEFAULT '1234',
    password TEXT NOT NULL,
    whatsapp_opt_in BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ----------------------------------------------------------------------------
-- 2. TEACHERS (Database-managed profiles with Phone + Password & Room Scoping)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.teachers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    phone TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    assigned_rooms TEXT[] NOT NULL DEFAULT '{}',
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS teachers_phone_idx ON public.teachers (phone);
CREATE INDEX IF NOT EXISTS teachers_active_idx ON public.teachers (is_active);

-- ----------------------------------------------------------------------------
-- 3. STUDENTS (Default Room: 'Primary'; rooms: Primary, Middle, High, custom)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.students (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id UUID NOT NULL REFERENCES public.families(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    class_level TEXT NOT NULL,
    school_name TEXT NOT NULL DEFAULT '',
    subjects_mode TEXT NOT NULL DEFAULT 'ALL' CHECK (subjects_mode IN ('ALL', 'SPECIFIC')),
    selected_subjects JSONB NOT NULL DEFAULT '[]'::jsonb,
    hall_name TEXT NOT NULL DEFAULT 'Primary',
    custom_monthly_fee NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (custom_monthly_fee >= 0),
    password TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS students_family_id_idx ON public.students (family_id);
CREATE INDEX IF NOT EXISTS students_hall_name_idx ON public.students (hall_name);
CREATE INDEX IF NOT EXISTS students_class_level_idx ON public.students (class_level);
CREATE INDEX IF NOT EXISTS students_active_hall_idx ON public.students (is_active, hall_name);

-- ----------------------------------------------------------------------------
-- 4. ATTENDANCE (3-State: PRESENT | LEAVE | ABSENT)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.attendance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    attendance_date DATE NOT NULL,
    student_id UUID NOT NULL REFERENCES public.students(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('PRESENT', 'LEAVE', 'ABSENT')),
    marked_by TEXT NOT NULL DEFAULT 'Teacher',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (attendance_date, student_id)
);

CREATE INDEX IF NOT EXISTS attendance_date_idx ON public.attendance (attendance_date);
CREATE INDEX IF NOT EXISTS attendance_student_date_idx ON public.attendance (student_id, attendance_date DESC);

-- ----------------------------------------------------------------------------
-- 5. FEE INVOICES (Supports both Family-level and Per-Student sibling billing)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.fee_invoices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id UUID NOT NULL REFERENCES public.families(id) ON DELETE CASCADE,
    student_id UUID REFERENCES public.students(id) ON DELETE CASCADE,
    month_year TEXT NOT NULL,
    due_date DATE,
    base_fee NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (base_fee >= 0),
    online_surcharge NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (online_surcharge >= 0),
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'VERIFICATION_PENDING', 'PAID')),
    payment_method TEXT,
    transaction_ref TEXT,
    paid_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS fee_invoices_family_month_uidx
    ON public.fee_invoices (family_id, month_year)
    WHERE student_id IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS fee_invoices_student_month_uidx
    ON public.fee_invoices (student_id, month_year)
    WHERE student_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS fee_invoices_month_idx ON public.fee_invoices (month_year);

-- ----------------------------------------------------------------------------
-- 6. QUIZZES & QUIZ SCORES
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.quizzes (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    class_level TEXT NOT NULL,
    subject TEXT NOT NULL,
    total_marks NUMERIC(6, 2) NOT NULL DEFAULT 20 CHECK (total_marks > 0),
    quiz_date DATE NOT NULL DEFAULT CURRENT_DATE,
    created_by_teacher_id UUID REFERENCES public.teachers(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS quizzes_class_date_idx ON public.quizzes (class_level, quiz_date DESC);

CREATE TABLE IF NOT EXISTS public.quiz_scores (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    quiz_id UUID NOT NULL REFERENCES public.quizzes(id) ON DELETE CASCADE,
    student_id UUID NOT NULL REFERENCES public.students(id) ON DELETE CASCADE,
    marks_obtained NUMERIC(6, 2) NOT NULL CHECK (marks_obtained >= 0),
    teacher_remark TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (quiz_id, student_id)
);

CREATE INDEX IF NOT EXISTS quiz_scores_student_idx ON public.quiz_scores (student_id);

-- ----------------------------------------------------------------------------
-- 7. ANNOUNCEMENTS (Class-targeted notices + internal __SYS_STORE__ KV)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.announcements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    target_class TEXT NOT NULL DEFAULT 'ALL',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS announcements_created_idx ON public.announcements (created_at DESC);
CREATE INDEX IF NOT EXISTS announcements_target_idx ON public.announcements (target_class);

-- ----------------------------------------------------------------------------
-- 8. ACADEMY SETTINGS (Flexible Payment Methods + Optional WhatsApp Cloud API)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.academy_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    online_extra_fee NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (online_extra_fee >= 0),
    jazzcash_title TEXT NOT NULL DEFAULT 'Pearl Academy',
    jazzcash_number TEXT NOT NULL DEFAULT '',
    easypaisa_title TEXT NOT NULL DEFAULT 'Pearl Academy',
    easypaisa_number TEXT NOT NULL DEFAULT '',
    -- Flexible online payment methods: [{id, label, account_title, account_number, extra_fee, enabled}]
    -- Cash (Rs. 0 surcharge) is always built-in.
    payment_methods JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- Plug-and-play optional Meta WhatsApp Cloud API (Fee Reminders ONLY; OFF by default)
    whatsapp_enabled BOOLEAN NOT NULL DEFAULT false,
    whatsapp_phone_number_id TEXT NOT NULL DEFAULT '',
    whatsapp_access_token TEXT NOT NULL DEFAULT '',
    whatsapp_template_name TEXT NOT NULL DEFAULT '',
    whatsapp_query_contact TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO public.academy_settings (id, online_extra_fee, payment_methods, whatsapp_enabled)
VALUES (1, 0, '[]'::jsonb, false)
ON CONFLICT (id) DO NOTHING;

-- ----------------------------------------------------------------------------
-- 9. PUSH SUBSCRIPTIONS (Durable Web Push storage for Parents & Teachers)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.push_subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    role TEXT NOT NULL DEFAULT 'parent' CHECK (role IN ('parent', 'teacher')),
    family_id UUID REFERENCES public.families(id) ON DELETE CASCADE,
    teacher_id UUID REFERENCES public.teachers(id) ON DELETE CASCADE,
    teacher_name TEXT,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL DEFAULT '',
    auth TEXT NOT NULL DEFAULT '',
    subscription JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS push_subscriptions_role_idx ON public.push_subscriptions (role);
CREATE INDEX IF NOT EXISTS push_subscriptions_family_idx ON public.push_subscriptions (family_id);
CREATE INDEX IF NOT EXISTS push_subscriptions_teacher_idx ON public.push_subscriptions (teacher_id);

-- ----------------------------------------------------------------------------
-- 10. NOTIFICATION LOGS (Durable delivery audit for Push & WhatsApp reminders)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.notification_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    family_id UUID REFERENCES public.families(id) ON DELETE SET NULL,
    channel TEXT NOT NULL CHECK (channel IN ('push', 'whatsapp')),
    kind TEXT NOT NULL CHECK (kind IN ('fee', 'quiz', 'announcement', 'absent', 'test')),
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'skipped')),
    provider_message_id TEXT,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS notification_logs_family_idx ON public.notification_logs (family_id, created_at DESC);
CREATE INDEX IF NOT EXISTS notification_logs_channel_kind_idx ON public.notification_logs (channel, kind, created_at DESC);

-- ----------------------------------------------------------------------------
-- 11. ROW LEVEL SECURITY (RLS) — Enabled on EVERY table, zero public anon access.
-- Backend uses Supabase service_role key exclusively.
-- ----------------------------------------------------------------------------
ALTER TABLE public.families ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.teachers ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.students ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fee_invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.quizzes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.quiz_scores ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.announcements ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.academy_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.push_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notification_logs ENABLE ROW LEVEL SECURITY;

-- Grant full API access to Supabase service_role (required for backend REST API)
GRANT USAGE ON SCHEMA public TO service_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO service_role;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO service_role;

-- ----------------------------------------------------------------------------
-- 11. PAYMENT RETRY RECORDS (optional but recommended)
-- Lets the server recognise a parent double-tapping "Submit payment" and answer with
-- the first result instead of creating a second request. The app works without it.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.payment_requests (
    request_id TEXT PRIMARY KEY,
    family_id UUID NOT NULL REFERENCES public.families(id) ON DELETE CASCADE,
    month_year TEXT NOT NULL,
    response_payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE public.payment_requests ENABLE ROW LEVEL SECURITY;
