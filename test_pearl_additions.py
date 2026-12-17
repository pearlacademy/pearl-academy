"""Pearl-specific checks for the fee features: empty defaults, "already notified today",
admin-only alerts, plan-class gating, and online payments with Pearl's own payment methods.
Fake data only: no network, temporary store files, phone pushes replaced by a recorder."""
import json
import subprocess
import sys
import time
import unittest
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch


def response(payload, ok=True, status_code=200):
    return Mock(ok=ok, status_code=status_code, json=lambda: payload, text=json.dumps(payload))


class ShippedDefaultsAreEmpty(unittest.TestCase):
    def test_no_prices_packages_or_choice_groups_ship_with_the_app(self):
        # A fresh interpreter, so the fake prices that other tests seed in conftest.py are not present.
        code = (
            "import sys; sys.path.insert(0, '.'); import fee_plan as f, json;"
            "print(json.dumps({'groups': f.DEFAULT_CHOICE_GROUPS, 'tests': f.DEFAULT_TEST_PRICES,"
            " 'classes': {k: [v['rates'], v['caps']] for k, v in f.DEFAULT_PLAN['classes'].items()}}))"
        )
        out = subprocess.run([sys.executable, "-c", code], cwd=str(Path(__file__).parent),
                             capture_output=True, text=True, check=True).stdout
        data = json.loads(out)
        self.assertEqual(data["groups"], [])
        self.assertEqual(data["tests"], [])
        for name, (rates, caps) in data["classes"].items():
            self.assertEqual((rates, caps), ({}, {}), f"{name} must start without prices")

    def test_subjects_for_the_religion_slot_follow_the_class(self):
        code = "import sys; sys.path.insert(0, '.'); import fee_plan as f;p=f.DEFAULT_PLAN['classes'];print([p[c]['religion'] for c in ('Class 9','Class 10','1st Year','2nd Year')])"
        out = subprocess.run([sys.executable, "-c", code], cwd=str(Path(__file__).parent),
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), "['Islamiat', 'Pak Studies', 'Islamiat', 'Pak Studies']")


class PearlFeeBase(unittest.TestCase):
    TODAY = date(2027, 1, 12)

    def setUp(self):
        import app

        self.app = app
        self.enterContext(patch.dict(app.app.config, {"TESTING": True}))
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app, "FEE_STORE_FILE", str(directory / "store.json")))
        self.enterContext(patch.object(app, "NOTIF_HISTORY_FILE", str(directory / "hist.json")))
        self.enterContext(patch.object(app, "pkt_today", return_value=self.TODAY))
        self.enterContext(patch.object(app, "pkt_now", return_value=datetime(2027, 1, 12, 10, 0)))
        self.enterContext(patch.object(app, "OVERDUE_MODE_ENABLED", True))
        self.client = app.app.test_client()
        with self.client.session_transaction() as s:
            s["role"] = "admin"; s["sid"] = "admin-sid"; s["last_seen_ts"] = int(time.time())
        self.pushes = []
        self.enterContext(patch.object(app, "send_fee_reminder_notification", side_effect=self._push))
        self.families = [
            {"id": "a", "guardian_name": "Family A", "guardian_phone": "0300", "custom_monthly_fee": 3000, "custom_due_day": 1, "students": []},
            {"id": "b", "guardian_name": "Family B", "guardian_phone": "0300", "custom_monthly_fee": 2500, "custom_due_day": 1, "students": []},
            {"id": "c", "guardian_name": "Family C", "guardian_phone": "0300", "custom_monthly_fee": 2000, "custom_due_day": 1, "students": []},
        ]
        self.invoices = []

    def _push(self, family, title, body, **kwargs):
        self.pushes.append((family["id"], title))
        return {"sent": 1, "failed": 0, "no_subscription": 0, "errors": []}

    def _fake_get(self, url, **kwargs):
        return response(self.families if url.endswith("/families") else self.invoices)

    def post(self, path, body=None):
        with patch.object(self.app, "_sb_get", side_effect=self._fake_get), \
             patch.object(self.app, "load_push_subscriptions", return_value=[]), \
             patch.object(self.app, "SUPABASE_URL", "https://fake.invalid"), patch.object(self.app, "SUPABASE_KEY", "key"):
            return self.client.post(path, json=body or {})

    def get(self, path):
        with patch.object(self.app, "_sb_get", side_effect=self._fake_get), \
             patch.object(self.app, "SUPABASE_URL", "https://fake.invalid"), patch.object(self.app, "SUPABASE_KEY", "key"):
            return self.client.get(path)


class NotifiedTodayTests(PearlFeeBase):
    def test_nobody_is_listed_before_any_reminder(self):
        data = self.get("/api/fees/notified-today").get_json()
        self.assertEqual(data["families"], [])

    def test_a_reminder_is_listed_with_time_kind_and_result(self):
        self.assertEqual(self.post("/api/fees/send-reminder", {"family_id": "a"}).status_code, 200)
        rows = self.get("/api/fees/notified-today").get_json()["families"]
        self.assertEqual([r["family_id"] for r in rows], ["a"])
        entry = rows[0]["entries"][0]
        self.assertEqual((entry["kind"], entry["source"], entry["result"]), ("tuition", "admin", "sent"))
        self.assertTrue(entry["at"])

    def test_one_family_is_not_reminded_twice_without_confirmation(self):
        self.post("/api/fees/send-reminder", {"family_id": "a"})
        again = self.post("/api/fees/send-reminder", {"family_id": "a"})
        self.assertEqual(again.status_code, 409)
        self.assertTrue(again.get_json()["already_notified"])
        self.assertEqual(len(self.pushes), 1)
        confirmed = self.post("/api/fees/send-reminder", {"family_id": "a", "send_again": True})
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(len(self.pushes), 2)

    def test_bulk_skips_families_already_notified_and_says_so(self):
        self.post("/api/fees/send-reminder", {"family_id": "a"})
        self.pushes.clear()
        data = self.post("/api/fees/send-reminder", {"send_all": True}).get_json()
        self.assertEqual(data["skipped_already_notified_today"], 1)
        self.assertEqual(sorted(p[0] for p in self.pushes), ["b", "c"])

    def test_preview_names_who_was_already_notified_without_sending(self):
        self.post("/api/fees/send-reminder", {"family_id": "b"})
        self.pushes.clear()
        pv = self.post("/api/fees/send-reminder/preview").get_json()
        self.assertEqual(pv["total_owing"], 3)
        self.assertEqual(pv["would_send"], 2)
        self.assertEqual([r["family_id"] for r in pv["already_notified_today"]], ["b"])
        self.assertEqual(self.pushes, [])

    def test_notifications_from_an_earlier_day_do_not_count(self):
        self.post("/api/fees/send-reminder", {"family_id": "a"})
        with patch.object(self.app, "pkt_today", return_value=date(2027, 1, 13)), \
             patch.object(self.app, "pkt_now", return_value=datetime(2027, 1, 13, 10, 0)):
            self.assertEqual(self.get("/api/fees/notified-today").get_json()["families"], [])
            self.assertEqual(self.post("/api/fees/send-reminder", {"family_id": "a"}).status_code, 200)

    def test_only_the_admin_can_see_or_send(self):
        anon = self.app.app.test_client()
        with patch.dict(self.app.app.config, {"ENFORCE_AUTH_IN_TESTS": True}), patch.object(self.app, "ADMIN_PASSWORD", "secret"):
            self.assertIn(anon.get("/api/fees/notified-today").status_code, (401, 403))
            self.assertIn(anon.post("/api/fees/send-reminder", json={"family_id": "a"}).status_code, (401, 403))


class AdminAlertsAreAdminOnly(PearlFeeBase):
    def test_parents_and_teachers_cannot_register_an_alert_device(self):
        sub = {"subscription": {"endpoint": "https://push.invalid/x", "keys": {"p256dh": "a", "auth": "b"}}}
        parent = self.app.app.test_client()
        with parent.session_transaction() as s:
            s["parent_family_id"] = "a"
        teacher = self.app.app.test_client()
        with teacher.session_transaction() as s:
            s["role"] = "teacher"; s["teacher_name"] = "T"; s["sid"] = "t"; s["last_seen_ts"] = int(time.time())
        with patch.dict(self.app.app.config, {"ENFORCE_AUTH_IN_TESTS": True}), patch.object(self.app, "ADMIN_PASSWORD", "secret"):
            for client in (parent, teacher, self.app.app.test_client()):
                self.assertIn(client.post("/api/admin/push/subscribe", json=sub).status_code, (401, 403))
                self.assertIn(client.get("/api/admin/notifications").status_code, (401, 403))


class TestsAreOnlyForClassesTheAdminChooses(PearlFeeBase):
    def _session(self, classes):
        prices = [{"effective_from": "2026-12-01", "member": {"cap": 0, "rates": {"Maths": 100}}, "walkin": {"cap": 0, "rates": {"Maths": 150}}}]
        self.app._fee_store_set("test_price_lists", prices)
        plan = {"choice_groups": [], "classes": {"Class 9": {"religion": "Islamiat", "rates": {"Maths": 500}, "caps": {}}}}
        self.app._fee_store_set("fee_plan_versions", [{"effective_from": "2026-12", "plan": plan}])
        return self.client.post("/api/test-sessions", json={
            "title": "Mock", "date": "2027-01-20", "classes": classes, "subjects": ["Maths"],
            "package_mode": "PACKAGES", "price_tuition_test": 1000, "price_test_only": 1800, "generate_fees": False})

    def test_a_class_in_the_plan_is_accepted(self):
        self.assertEqual(self._session(["Class 9"]).status_code, 201)

    def test_a_quran_class_or_a_class_outside_the_plan_is_refused(self):
        self.assertGreaterEqual(self._session(["Nazra Quran"]).status_code, 400)
        self.assertGreaterEqual(self._session(["Class 6"]).status_code, 400)


class OnlinePaymentUsesPearlMethods(PearlFeeBase):
    def setUp(self):
        super().setUp()
        self.settings = {"id": 1, "online_extra_fee": 0, "payment_methods": [
            {"id": "JAZZCASH", "label": "JazzCash", "account_title": "T", "account_number": "0311", "extra_fee": 50, "enabled": True},
            {"id": "BANK1", "label": "Bank transfer", "account_title": "T", "account_number": "PK00", "extra_fee": 0, "enabled": True}]}
        self.families = [{"id": "a", "guardian_name": "Family A", "guardian_phone": "0300", "custom_monthly_fee": 3000,
                          "custom_due_day": 10, "students": []}]
        self.saved = []
        parent = self.app.app.test_client()
        with parent.session_transaction() as s:
            s["parent_family_id"] = "a"
        self.parent = parent

    def _get(self, url, **kwargs):
        if "academy_settings" in url:
            return response([self.settings])
        if "fee_invoices" in url:
            return response([])
        return response(self.families)

    def _save(self, family_id, month, student_id, payload, allow_create=False, **kwargs):
        self.saved.append(payload)
        return {**payload, "id": "inv"}, None, 200

    def submit(self, body):
        with patch.object(self.app, "_sb_get", side_effect=self._get), \
             patch.object(self.app, "save_fee_invoice", side_effect=self._save), \
             patch.object(self.app, "find_fee_invoice", return_value=(None, None, 200)), \
             patch.object(self.app, "_notify_admins_async") as notify, \
             patch.object(self.app, "SUPABASE_URL", "https://fake.invalid"), patch.object(self.app, "SUPABASE_KEY", "key"):
            res = self.parent.post("/api/parent/submit-payment", json={"family_id": "a", **body})
            return res, notify

    def test_the_extra_charge_comes_from_the_chosen_method(self):
        res, notify = self.submit({"payment_method": "JazzCash", "transaction_ref": "T1", "request_id": "r1"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual((self.saved[0]["base_fee"], self.saved[0]["online_surcharge"], self.saved[0]["payment_method"]),
                         (3000, 50.0, "JazzCash"))
        notify.assert_called_once()
        self.saved.clear()
        res, _ = self.submit({"payment_method": "Bank transfer", "transaction_ref": "T2", "request_id": "r2"})
        self.assertEqual(self.saved[0]["online_surcharge"], 0.0)

    def test_a_repeated_request_id_does_not_save_twice(self):
        first, _ = self.submit({"payment_method": "JazzCash", "transaction_ref": "T1", "request_id": "same"})
        second, notify = self.submit({"payment_method": "JazzCash", "transaction_ref": "T1", "request_id": "same"})
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(len(self.saved), 1)
        notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
