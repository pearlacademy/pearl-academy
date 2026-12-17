import json
import os
import re
import tempfile
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from werkzeug.security import generate_password_hash

import app as pearl


def make_mock_response(data, status=200):
    resp = MagicMock()
    resp.ok = status < 400
    resp.status_code = status
    resp.json.return_value = data
    resp.text = json.dumps(data) if isinstance(data, (dict, list)) else str(data)
    return resp


class PearlAcademyTestBase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        tmp = self._tmpdir.name
        self._orig_files = {
            "HALLS_FILE": pearl.HALLS_FILE,
            "SUNDAY_SCHEDULE_FILE": pearl.SUNDAY_SCHEDULE_FILE,
            "PUSH_SUBS_FILE": pearl.PUSH_SUBS_FILE,
            "NOTIF_HISTORY_FILE": pearl.NOTIF_HISTORY_FILE,
            "FEE_REMINDER_LOG_FILE": pearl.FEE_REMINDER_LOG_FILE,
            "PARENT_ACTIVITY_FILE": pearl.PARENT_ACTIVITY_FILE,
            "TEACHER_PUSH_SUBS_FILE": pearl.TEACHER_PUSH_SUBS_FILE,
            "TEACHER_REMINDER_SETTINGS_FILE": pearl.TEACHER_REMINDER_SETTINGS_FILE,
            "TEACHER_REMINDER_LOG_FILE": pearl.TEACHER_REMINDER_LOG_FILE,
            "ANN_TEMPLATES_FILE": pearl.ANN_TEMPLATES_FILE,
            "TEACHER_PERMS_FILE": pearl.TEACHER_PERMS_FILE,
            "TEACHER_META_FILE": pearl.TEACHER_META_FILE,
            "CLASSES_FILE": pearl.CLASSES_FILE,
        }
        pearl.HALLS_FILE = os.path.join(tmp, "halls.json")
        pearl.SUNDAY_SCHEDULE_FILE = os.path.join(tmp, "sunday_schedule.json")
        pearl.PUSH_SUBS_FILE = os.path.join(tmp, "push_subscriptions.json")
        pearl.NOTIF_HISTORY_FILE = os.path.join(tmp, "notifications_history.json")
        pearl.FEE_REMINDER_LOG_FILE = os.path.join(tmp, "fee_reminder_log.json")
        pearl.PARENT_ACTIVITY_FILE = os.path.join(tmp, "parent_activity.json")
        pearl.TEACHER_PUSH_SUBS_FILE = os.path.join(tmp, "teacher_push_subscriptions.json")
        pearl.TEACHER_REMINDER_SETTINGS_FILE = os.path.join(tmp, "teacher_reminder_settings.json")
        pearl.TEACHER_REMINDER_LOG_FILE = os.path.join(tmp, "teacher_reminder_log.json")
        pearl.ANN_TEMPLATES_FILE = os.path.join(tmp, "announcement_templates.json")
        pearl.TEACHER_PERMS_FILE = os.path.join(tmp, "teacher_permissions.json")
        pearl.TEACHER_META_FILE = os.path.join(tmp, "teacher_meta.json")
        pearl.CLASSES_FILE = os.path.join(tmp, "classes.json")

        pearl.app.config["TESTING"] = True
        pearl.app.config["ENFORCE_AUTH_IN_TESTS"] = False
        pearl.app.config["ENFORCE_RATE_LIMIT_IN_TESTS"] = False
        pearl.app.config["TEST_ATTENDANCE_PUSH"] = False
        pearl.SUPABASE_URL = "https://example.supabase.co"
        pearl.SUPABASE_KEY = "test-service-key"
        pearl.ADMIN_PASSWORD = "admin-test-password"
        pearl.VAPID_PUBLIC_KEY = "test-vapid-public"
        pearl.VAPID_PRIVATE_KEY = "test-vapid-private"
        pearl._ttl_cache.clear()
        pearl._login_attempts.clear()
        self.client = pearl.app.test_client()

    def tearDown(self):
        for attr, val in self._orig_files.items():
            setattr(pearl, attr, val)
        pearl._ttl_cache.clear()
        pearl._login_attempts.clear()
        self._tmpdir.cleanup()


class TestCoreRoutesAndPWA(PearlAcademyTestBase):
    def test_health_and_pwa_assets(self):
        r_health = self.client.get("/health")
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.get_json()["app"], "pearl-academy")

        r_sw = self.client.get("/sw.js")
        self.assertEqual(r_sw.status_code, 200)
        self.assertEqual(r_sw.headers.get("Service-Worker-Allowed"), "/")
        self.assertIn(b"pearl-parent-v2", r_sw.data)
        self.assertIn(b"pearl-teacher-v2", r_sw.data)
        self.assertIn(b"pearl-admin-v2", r_sw.data)
        r_sw.close()

        for manifest_path, expected_id in [
            ("/static/manifest.json", "/parent"),
            ("/static/manifest-teacher.json", "/teacher"),
            ("/static/manifest-admin.json", "/"),
        ]:
            r_m = self.client.get(manifest_path)
            self.assertEqual(r_m.status_code, 200)
            self.assertEqual(json.loads(r_m.data)["id"], expected_id)
            r_m.close()

    def test_default_rooms_and_smart_class_mapping(self):
        self.assertEqual(pearl.DEFAULT_HALLS, ["Primary", "Middle", "High", "Quran"])
        self.assertEqual(pearl.default_room_for_class("Nursery"), "Primary")
        self.assertEqual(pearl.default_room_for_class("Class 5"), "Primary")
        self.assertEqual(pearl.default_room_for_class("Class 6"), "Middle")
        self.assertEqual(pearl.default_room_for_class("Class 8"), "Middle")
        self.assertEqual(pearl.default_room_for_class("Pre-9th"), "High")
        self.assertEqual(pearl.default_room_for_class("Class 10"), "High")
        self.assertEqual(pearl.default_room_for_class("2nd Year"), "High")
        self.assertEqual(pearl.default_room_for_class("Nazra Quran"), "Quran")
        self.assertEqual(pearl.default_room_for_class("Hifz-ul-Quran"), "Quran")
        self.assertEqual(pearl.default_room_for_class("Tarjuma & Tafseer"), "Quran")


class TestDraftAndFinalizedAttendance(PearlAcademyTestBase):
    def test_draft_vs_finalized_normalization_and_parent_hiding(self):
        draft_row = {"student_id": "s1", "status": "ABSENT", "marked_by": "[DRAFT] Miss Ayesha"}
        staff_norm = pearl.normalize_attendance_row(draft_row)
        self.assertTrue(staff_norm["is_draft"])
        self.assertEqual(staff_norm["status"], "ABSENT")
        self.assertEqual(staff_norm["marked_by"], "Miss Ayesha")
        self.assertIsNone(staff_norm["published_status"])
        self.assertIsNone(pearl.normalize_attendance_row_for_parent(draft_row))

        edited_row = {"student_id": "s1", "status": "ABSENT", "marked_by": "[DRAFT:PRESENT] Miss Ayesha"}
        parent_norm = pearl.normalize_attendance_row_for_parent(edited_row)
        self.assertIsNotNone(parent_norm)
        self.assertEqual(parent_norm["status"], "PRESENT")
        self.assertFalse(parent_norm["is_draft"])

        leave_row = {"student_id": "s2", "status": "LEAVE", "marked_by": "Admin"}
        self.assertEqual(pearl.normalize_attendance_row_for_parent(leave_row)["status"], "LEAVE")

    def test_absent_push_only_fires_on_finalized_save_and_prunes_on_correction(self):
        pearl.app.config["TEST_ATTENDANCE_PUSH"] = True
        today_iso = pearl.pkt_today().isoformat()
        students = [{"id": "s1", "family_id": "f1", "name": "Ali", "class_level": "Class 9"}]
        prev_att = [{"student_id": "s1", "status": "ABSENT", "marked_by": "Admin"}]

        # 1. Draft save must NEVER notify parents
        with patch("app.requests.get", return_value=make_mock_response([])), \
             patch("app.requests.post", return_value=make_mock_response([{}])), \
             patch("app.send_push_to_family") as mock_push:
            r = self.client.post(
                f"/api/attendance?date={today_iso}",
                json={"records": [{"student_id": "s1", "status": "ABSENT"}], "marked_by": "Admin", "draft": True},
            )
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json()["draft"])
            mock_push.assert_not_called()

        # 2. Finalized save DOES notify parents for newly absent student
        def fake_get_final(url, **kwargs):
            if "/students" in url:
                return make_mock_response(students)
            return make_mock_response([])

        with patch("app.requests.get", side_effect=fake_get_final), \
             patch("app.requests.post", return_value=make_mock_response([{}])), \
             patch("app.send_push_to_family", return_value={"sent": 1, "failed": 0, "no_subscription": 0, "errors": []}) as mock_push:
            r = self.client.post(
                f"/api/attendance?date={today_iso}",
                json={"records": [{"student_id": "s1", "status": "ABSENT"}], "marked_by": "Admin", "draft": False},
            )
            self.assertEqual(r.status_code, 200)
            mock_push.assert_called_once()

        # 3. Correcting previously finalized ABSENT -> PRESENT prunes today's absent history
        pearl.append_notif_history("f1", "Pearl Academy — Ali Absent", f"Ali was marked Absent today ({today_iso}).", kind="absent")
        self.assertEqual(len(pearl.load_notif_history()), 1)

        def fake_get_corr(url, **kwargs):
            if "/students" in url:
                return make_mock_response(students)
            return make_mock_response(prev_att)

        with patch("app.requests.get", side_effect=fake_get_corr), \
             patch("app.requests.post", return_value=make_mock_response([{}])):
            r = self.client.post(
                f"/api/attendance?date={today_iso}",
                json={"records": [{"student_id": "s1", "status": "PRESENT"}], "marked_by": "Admin", "draft": False},
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(pearl.load_notif_history()), 0)


class TestTeacherAuthAndStrictRoomIsolation(PearlAcademyTestBase):
    def setUp(self):
        super().setUp()
        pearl.app.config["ENFORCE_AUTH_IN_TESTS"] = True
        self.teachers_db = {
            "t-mid": {
                "id": "t-mid",
                "name": "Miss Sara",
                "phone": "03001112222",
                "password_hash": generate_password_hash("sara1234"),
                "assigned_rooms": ["Middle"],
                "is_active": True,
            },
            "t-multi": {
                "id": "t-multi",
                "name": "Sir Bilal",
                "phone": "03003334444",
                "password_hash": generate_password_hash("bilal1234"),
                "assigned_rooms": ["Middle", "High"],
                "is_active": True,
            },
            "t-high-1": {
                "id": "t-high-1",
                "name": "Miss Hina",
                "phone": "03005556661",
                "password_hash": generate_password_hash("hina1234"),
                "assigned_rooms": ["High"],
                "is_active": True,
            },
            "t-high-2": {
                "id": "t-high-2",
                "name": "Sir Usman",
                "phone": "03005556662",
                "password_hash": generate_password_hash("usman1234"),
                "assigned_rooms": ["High"],
                "is_active": True,
            },
            "t-high-3": {
                "id": "t-high-3",
                "name": "Miss Zainab",
                "phone": "03005556663",
                "password_hash": generate_password_hash("zainab1234"),
                "assigned_rooms": ["High"],
                "is_active": True,
            },
        }
        self.students_db = [
            {"id": "s-pri", "family_id": "f-pri", "name": "Kid Primary", "class_level": "Class 3", "hall_name": "Primary", "is_active": True, "families": {"guardian_name": "Fam Pri", "guardian_phone": "03001"}},
            {"id": "s-mid", "family_id": "f-mid", "name": "Kid Middle", "class_level": "Class 7", "hall_name": "Middle", "is_active": True, "families": {"guardian_name": "Fam Mid", "guardian_phone": "03002"}},
            {"id": "s-high", "family_id": "f-high", "name": "Kid High", "class_level": "Class 10", "hall_name": "High", "is_active": True, "families": {"guardian_name": "Fam High", "guardian_phone": "03003"}},
        ]
        self.attendance_db = [
            {"student_id": "s-high", "status": "PRESENT", "marked_by": "Miss Hina", "attendance_date": pearl.pkt_today().isoformat()},
        ]

    def _fake_get(self, url, **kwargs):
        params = kwargs.get("params") or {}
        if "/teachers" in url:
            if "phone" in params:
                ph = str(params["phone"]).replace("eq.", "")
                matches = [t for t in self.teachers_db.values() if t["phone"] == ph]
                return make_mock_response(matches)
            if "id" in params:
                tid = str(params["id"]).replace("eq.", "")
                t = self.teachers_db.get(tid)
                return make_mock_response([t] if t else [])
            return make_mock_response(list(self.teachers_db.values()))
        if "/students" in url:
            if "id" in params and str(params["id"]).startswith("in.("):
                ids = set(str(params["id"])[4:-1].split(","))
                return make_mock_response([s for s in self.students_db if s["id"] in ids])
            if "family_id" in params:
                fid = str(params["family_id"]).replace("eq.", "")
                return make_mock_response([s for s in self.students_db if s["family_id"] == fid])
            return make_mock_response(self.students_db)
        if "/attendance" in url:
            return make_mock_response(self.attendance_db)
        return make_mock_response([])

    def test_single_room_teacher_strict_isolation_and_deactivation(self):
        with patch("app.requests.get", side_effect=self._fake_get), \
             patch("app.requests.post", return_value=make_mock_response([{}])), \
             patch("app.requests.patch", return_value=make_mock_response([{}])), \
             patch("app.requests.delete", return_value=make_mock_response([{}])):
            # Login with formatted phone + password
            r_login = self.client.post("/login", data={"role": "teacher", "phone": "0300-111-2222", "password": "sara1234"})
            self.assertEqual(r_login.status_code, 302)
            self.assertIn("/teacher", r_login.headers["Location"])

            # Cannot access Admin API
            self.assertEqual(self.client.get("/api/families").status_code, 401)
            self.assertEqual(self.client.get("/api/teachers").status_code, 401)

            # /api/halls returns ONLY Middle
            self.assertEqual(self.client.get("/api/halls").get_json()["halls"], ["Middle"])

            # /api/students returns ONLY Middle student and strips guardian_phone
            stds = self.client.get("/api/students").get_json()
            self.assertEqual([s["id"] for s in stds], ["s-mid"])
            self.assertNotIn("guardian_phone", stds[0]["families"])

            # Attendance GET/POST blocked for Primary & High, allowed for Middle
            self.assertEqual(self.client.get("/api/attendance?hall=Primary").status_code, 403)
            self.assertEqual(self.client.get("/api/attendance?hall=High").status_code, 403)
            self.assertEqual(self.client.get("/api/attendance?hall=Middle").status_code, 200)
            self.assertEqual(self.client.post("/api/attendance", json={"records": [{"student_id": "s-pri", "status": "ABSENT"}]}).status_code, 403)
            self.assertEqual(self.client.post("/api/attendance", json={"records": [{"student_id": "s-mid", "status": "PRESENT"}], "draft": True}).status_code, 200)

            # History blocked for Primary
            self.assertEqual(self.client.get("/api/attendance/history?hall=Primary").status_code, 403)
            self.assertEqual(self.client.get("/api/attendance/history?hall=Middle").status_code, 200)

            # Quiz scores & edit-names blocked for Primary/High
            self.assertEqual(self.client.post("/api/quizzes/q1/scores", json={"scores": [{"student_id": "s-pri", "marks_obtained": 15}]}).status_code, 403)
            self.assertEqual(self.client.delete("/api/quizzes/q1/scores/s-high").status_code, 403)
            self.assertEqual(self.client.patch("/api/teacher/edit-names", json={"student_id": "s-pri", "student_name": "X"}).status_code, 403)
            self.assertEqual(self.client.patch("/api/teacher/edit-names", json={"student_id": "s-mid", "student_name": "Kid Mid Updated"}).status_code, 200)

            # Immediate deactivation lockout
            self.teachers_db["t-mid"]["is_active"] = False
            self.assertEqual(self.client.get("/api/students").status_code, 401)
            # Re-login while inactive -> 403
            r_re = self.client.post("/login", data={"role": "teacher", "phone": "03001112222", "password": "sara1234"})
            self.assertEqual(r_re.status_code, 403)

    def test_multi_room_teacher_and_three_teachers_sharing_high_room(self):
        with patch("app.requests.get", side_effect=self._fake_get):
            # 1 teacher assigned to Middle + High
            self.client.post("/login", data={"role": "teacher", "phone": "03003334444", "password": "bilal1234"})
            self.assertEqual(self.client.get("/api/halls").get_json()["halls"], ["Middle", "High"])
            self.assertEqual(self.client.get("/api/attendance?hall=Primary").status_code, 403)
            self.assertEqual(self.client.get("/api/attendance?hall=Middle").status_code, 200)
            self.assertEqual(self.client.get("/api/attendance?hall=High").status_code, 200)

            # 3 teachers sharing High room all see High and who marked it (Miss Hina)
            for phone, pw in [("03005556661", "hina1234"), ("03005556662", "usman1234"), ("03005556663", "zainab1234")]:
                c = pearl.app.test_client()
                r_l = c.post("/login", data={"role": "teacher", "phone": phone, "password": pw})
                self.assertEqual(r_l.status_code, 302)
                st = c.get("/api/attendance/hall-status").get_json()["halls"]
                self.assertEqual(len(st), 1)
                self.assertEqual(st[0]["hall_name"], "High")
                self.assertEqual(st[0]["marked_by"], ["Miss Hina"])
                self.assertEqual(c.get("/api/attendance?hall=Primary").status_code, 403)

    def test_admin_teachers_crud_never_leaks_password_hash(self):
        with patch("app.requests.get", side_effect=self._fake_get), \
             patch("app.requests.post", return_value=make_mock_response([{"id": "t-new", "name": "Miss Nadia", "phone": "03112223333", "password_hash": "scrypt:secret", "assigned_rooms": ["Primary"], "is_active": True}])):
            r_adm = self.client.post("/login", data={"role": "admin", "password": "admin-test-password"})
            self.assertEqual(r_adm.status_code, 302)

            r_list = self.client.get("/api/teachers")
            self.assertEqual(r_list.status_code, 200)
            for t in r_list.get_json():
                self.assertNotIn("password_hash", t)

            # Duplicate phone rejected with 409
            r_dup = self.client.post("/api/teachers", json={"name": "Dup", "phone": "03001112222", "password": "abcd", "assigned_rooms": ["Primary"]})
            self.assertEqual(r_dup.status_code, 409)

            # Valid creation succeeds and omits password_hash
            r_ok = self.client.post("/api/teachers", json={"name": "Miss Nadia", "phone": "0311-222-3333", "password": "pass9999", "assigned_rooms": ["Primary"]})
            self.assertEqual(r_ok.status_code, 201)
            self.assertNotIn("password_hash", r_ok.get_json())


class TestFlexiblePaymentMethodsAndFees(PearlAcademyTestBase):
    def test_sibling_billing_rollup_and_per_method_surcharges(self):
        fam = {
            "id": "f1",
            "custom_monthly_fee": 5000,
            "students": [
                {"id": "s1", "name": "A", "class_level": "Class 9", "custom_monthly_fee": 3000, "is_active": True},
                {"id": "s2", "name": "B", "class_level": "Class 6", "custom_monthly_fee": 2000, "is_active": True},
            ],
        }
        s_part = pearl.summarize_family_fee(fam, None, {"s1": {"id": "i1", "status": "PAID", "payment_method": "CASH"}})
        self.assertEqual(s_part["billing_mode"], "STUDENT")
        self.assertEqual(s_part["status"], "PARTIALLY_PAID")
        self.assertEqual(s_part["balance_due"], 2000)

        s_full = pearl.summarize_family_fee(
            fam,
            None,
            {
                "s1": {"id": "i1", "status": "PAID", "payment_method": "CASH"},
                "s2": {"id": "i2", "status": "PAID", "payment_method": "Meezan Bank"},
            },
        )
        self.assertEqual(s_full["status"], "PAID")
        self.assertEqual(s_full["payment_method"], "MIXED")

        settings = {
            "online_extra_fee": 100,
            "payment_methods": [
                {"id": "pm-jc", "label": "JazzCash", "account_title": "Pearl Academy", "account_number": "03001112222", "extra_fee": 200, "enabled": True},
                {"id": "pm-bank", "label": "Meezan Bank", "account_title": "Pearl Academy", "account_number": "PK00MEZN0001", "extra_fee": 0, "enabled": True},
            ],
        }
        self.assertEqual(pearl._resolve_payment_method_surcharge(settings, "CASH"), 0.0)
        self.assertEqual(pearl._resolve_payment_method_surcharge(settings, "JazzCash"), 200.0)
        self.assertEqual(pearl._resolve_payment_method_surcharge(settings, "Meezan Bank"), 0.0)

        # Negative extra fee rejected
        r_bad = self.client.post("/api/settings", json={"online_extra_fee": 0, "payment_methods": [{"label": "JazzCash", "account_number": "0300", "extra_fee": -50}]})
        self.assertEqual(r_bad.status_code, 400)


class TestWhatsAppFeeRemindersAndSecurity(PearlAcademyTestBase):
    def test_whatsapp_token_never_leaked_and_dispatcher_respects_flags(self):
        raw_settings = {
            "id": 1,
            "online_extra_fee": 0,
            "payment_methods": [],
            "whatsapp_enabled": False,
            "whatsapp_phone_number_id": "99887766",
            "whatsapp_access_token": "EAAG-secret-token-9876",
            "whatsapp_template_name": "pearl_fee_utility",
            "whatsapp_query_contact": "Contact Pearl Academy at 0300-0000000",
        }
        with patch("app.requests.get", return_value=make_mock_response([raw_settings])):
            r = self.client.get("/api/settings")
            self.assertEqual(r.status_code, 200)
            data = r.get_json()
            self.assertNotIn("whatsapp_access_token", data)
            self.assertTrue(data["whatsapp_has_token"])
            self.assertEqual(data["whatsapp_token_masked"], "••••••••9876")

        fam_in = {"id": "f1", "guardian_name": "Mr. Tariq", "guardian_phone": "+92 300 123 4567", "whatsapp_opt_in": True}
        fam_out = {"id": "f2", "guardian_name": "Mr. Kashif", "guardian_phone": "0300-765-4321", "whatsapp_opt_in": False}

        with patch("app.send_push_to_family", return_value={"sent": 1, "failed": 0, "no_subscription": 0, "errors": []}), \
             patch("app.requests.post", return_value=make_mock_response({"messages": [{"id": "wamid.xyz"}]})) as mock_post:
            # 1. Disabled -> skipped
            res_off = pearl.send_fee_reminder_notification(fam_in, "Fee", "Body", ["Mr. Tariq"], settings=raw_settings)
            self.assertTrue(res_off["whatsapp"]["skipped"])
            self.assertEqual(mock_post.call_count, 0)

            # 2. Enabled + opted-out -> skipped
            on_settings = {**raw_settings, "whatsapp_enabled": True}
            res_out = pearl.send_fee_reminder_notification(fam_out, "Fee", "Body", ["Mr. Kashif"], settings=on_settings)
            self.assertTrue(res_out["whatsapp"]["skipped"])
            self.assertEqual(res_out["whatsapp"]["reason"], "opted_out")
            self.assertEqual(mock_post.call_count, 0)

            # 3. Enabled + opted-in -> Meta Cloud API called with 923001234567
            res_on = pearl.send_fee_reminder_notification(fam_in, "Fee", "Body", ["Mr. Tariq"], settings=on_settings)
            self.assertEqual(res_on["whatsapp"]["sent"], 1)
            self.assertEqual(mock_post.call_count, 1)
            self.assertIn("graph.facebook.com/v21.0/99887766/messages", mock_post.call_args[0][0])
            self.assertEqual(mock_post.call_args[1]["json"]["to"], "923001234567")

    def test_parent_login_rate_limit_and_push_ownership(self):
        pearl.app.config["ENFORCE_AUTH_IN_TESTS"] = True
        pearl.app.config["ENFORCE_RATE_LIMIT_IN_TESTS"] = True
        with patch("app.requests.get", return_value=make_mock_response([])):
            for _ in range(15):
                r = self.client.post("/api/parent/login", json={"phone": "03009998888", "password": "wrong"})
                self.assertEqual(r.status_code, 404)
            r_16 = self.client.post("/api/parent/login", json={"phone": "03009998888", "password": "wrong"})
            self.assertEqual(r_16.status_code, 429)

        # Unauthenticated push test-self & unsubscribe blocked
        self.assertEqual(self.client.post("/api/parent/push/unsubscribe", json={"endpoint": "https://push.example/1"}).status_code, 401)
        self.assertEqual(self.client.post("/api/parent/push/test-self", json={"subscription": {"endpoint": "https://push.example/1"}}).status_code, 401)


class TestExceptionHandling(PearlAcademyTestBase):
    def test_supabase_invalid_api_key_returns_friendly_message(self):
        raw_sb_error = {
            "message": "Invalid API key",
            "hint": "Double check your Supabase `anon` or `service_role` API key.",
        }
        with patch("app.requests.patch", return_value=make_mock_response(raw_sb_error, status=401)):
            r = self.client.post("/api/settings", json={"online_extra_fee": 0})
        self.assertEqual(r.status_code, 503)
        err = r.get_json()["error"]
        self.assertNotIn("{", err)
        self.assertIn("SUPABASE_KEY", err)

    def test_upstream_connection_error_returns_clean_json(self):
        import requests as _req
        prev_prop = pearl.app.config.get("PROPAGATE_EXCEPTIONS")
        pearl.app.config["PROPAGATE_EXCEPTIONS"] = False
        try:
            with patch("app.requests.patch", side_effect=_req.exceptions.ConnectionError("DNS failed")):
                r = self.client.post("/api/settings", json={"online_extra_fee": 0})
            self.assertEqual(r.status_code, 503)
            self.assertIn("Could not connect to the database server", r.get_json()["error"])
        finally:
            pearl.app.config["PROPAGATE_EXCEPTIONS"] = prev_prop


    def test_teacher_and_admin_can_toggle_sunday_classes(self):
        pearl.app.config["ENFORCE_AUTH_IN_TESTS"] = True
        teacher_rec = {
            "id": "t-sun",
            "name": "Miss Hina",
            "phone": "03001119999",
            "assigned_rooms": ["High"],
            "is_active": True,
        }
        with self.client.session_transaction() as sess:
            sess["role"] = "teacher"
            sess["teacher_id"] = "t-sun"
            sess["teacher_name"] = "Miss Hina"
            sess["assigned_rooms"] = ["High"]

        with patch("app._fetch_teacher_by_id", return_value=teacher_rec):
            # 2026-12-06 is a Sunday
            r_post = self.client.post(
                "/api/sunday-schedule",
                json={"date": "2026-12-06", "classes": ["Class 9", "Class 10"], "note": "Revision"},
            )
            self.assertEqual(r_post.status_code, 201)
            self.assertEqual(r_post.get_json()["classes"], ["Class 10", "Class 9"])

            r_get = self.client.get("/api/sunday-schedule?date=2026-12-06")
            self.assertEqual(r_get.status_code, 200)
            self.assertEqual(len(r_get.get_json()), 1)

            r_del = self.client.delete("/api/sunday-schedule", json={"id": "2026-12-06"})
            self.assertEqual(r_del.status_code, 200)

            # Admin disables teacher Sunday scheduling -> teacher gets 403 & can_manage_sunday=False
            pearl.save_teacher_permissions({"allow_teacher_sunday_schedule": False})
            r_perm = self.client.get("/api/teacher/permissions")
            self.assertEqual(r_perm.status_code, 200)
            self.assertFalse(r_perm.get_json()["can_manage_sunday"])

            r_blocked = self.client.post(
                "/api/sunday-schedule",
                json={"date": "2026-12-06", "classes": ["Class 9"]},
            )
            self.assertEqual(r_blocked.status_code, 403)


class TestZeroPemsLeakAudit(unittest.TestCase):
    def test_no_pems_strings_or_secrets_in_codebase(self):
        root_dir = os.path.dirname(os.path.abspath(__file__))
        # "amina" / "aaminahhkhan" are allowed on purpose: Amina Khan is credited as the builder in the README.
        forbidden = [r"\bpems\b", "khadija", "abdullah", "twilio", "teacher_accounts"]
        excluded_rel = {
            "docs/PEARL_ACADEMY_REQUIREMENTS.md",
            "docs/IMPLEMENTATION_PLAN.md",
            "docs/PEARL_VS_PEMS_REPORT.md",
            "test_app.py",
        }
        hits = []
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", ".venv", "venv")]
            for fname in filenames:
                if fname.endswith((".png", ".jpg", ".jpeg", ".ico", ".pyc")):
                    continue
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, root_dir).replace("\\", "/")
                if rel in excluded_rel:
                    continue
                with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                    text = fh.read().lower()
                for pat in forbidden:
                    if re.search(pat, text):
                        hits.append((rel, pat))
        self.assertEqual(hits, [], f"Forbidden PEMS references found: {hits}")


if __name__ == "__main__":
    unittest.main()
