import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import unittest
from datetime import timedelta
from urllib.parse import urlencode

import main


def sample_photo():
    import base64
    from io import BytesIO
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (8, 8)).save(buffer, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


class MvpFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        main.app.config.update(TESTING=True)

    def setUp(self):
        main.db.session.remove()
        main.Model.metadata.drop_all(main.engine)
        main.Model.metadata.create_all(main.engine)
        main.REALTIME_REVISIONS.clear()
        main.REALTIME_EVENTS.clear()
        self.first = main.app.test_client()
        self.second = main.app.test_client()
        self.third = main.app.test_client()

    def login(self, client, number):
        response = client.post("/auth/test", json={"user": str(number)})
        self.assertEqual(response.status_code, 200, response.get_json())






    def test_version_endpoint_matches_visible_build(self):
        response = self.first.get("/api/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["version"], main.APP_VERSION)
        page_response = self.first.get("/")
        page = page_response.get_data(as_text=True)
        page_response.close()
        self.assertIn(f"Версия <span id=\"appVersion\">{main.APP_VERSION}</span>", page)




    def test_anonymous_media_traffic_is_hashed_and_deduplicated(self):
        payload = {
            "visitor_id": "browser-visitor-123",
            "source": "onliner",
            "medium": "editorial",
            "campaign": "public_beta",
            "landing_path": "/",
        }
        first = self.first.post("/api/traffic", json=payload)
        second = self.first.post("/api/traffic", json=payload)
        self.assertEqual(first.status_code, 200, first.get_json())
        self.assertTrue(first.get_json()["counted"])
        self.assertFalse(second.get_json()["counted"])
        visit = main.TrafficVisit.query.one()
        self.assertEqual(visit.source, "onliner")
        self.assertEqual(len(visit.visitor_hash), 64)
        self.assertNotIn(payload["visitor_id"], visit.visitor_hash)
        self.assertEqual(self.first.get("/api/admin/traffic").status_code, 401)
        self.login(self.first, 8)
        self.assertEqual(self.first.get("/api/admin/traffic").status_code, 403)













    def test_telegram_mini_app_signature(self):
        original_token = main.BOT_TOKEN
        main.BOT_TOKEN = "123456:test-token"
        try:
            values = {
                "auth_date": str(int(time.time())),
                "query_id": "AAE-test",
                "user": json.dumps({"id": 777, "first_name": "Юрий", "username": "yuri"}, separators=(",", ":")),
            }
            check_string = "\n".join(f"{key}={values[key]}" for key in sorted(values))
            secret = hmac.new(b"WebAppData", main.BOT_TOKEN.encode(), hashlib.sha256).digest()
            values["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
            response = self.first.post("/auth/telegram-mini-app", json={"init_data": urlencode(values)})
            self.assertEqual(response.status_code, 200, response.get_json())
            self.assertEqual(response.get_json()["user"]["name"], "Юрий")
            values["hash"] = "0" * 64
            response = self.second.post("/auth/telegram-mini-app", json={"init_data": urlencode(values)})
            self.assertEqual(response.status_code, 401)
        finally:
            main.BOT_TOKEN = original_token

    def test_device_token_restores_session_without_telegram_confirmation(self):
        self.login(self.first, 91)
        token_response = self.first.get("/auth/device-token")
        self.assertEqual(token_response.status_code, 200, token_response.get_json())
        token = token_response.get_json()["device_token"]
        self.assertEqual(self.first.post("/auth/logout").status_code, 200)
        self.assertFalse(self.first.get("/api/session").get_json()["authenticated"])

        restore = self.first.post("/auth/device", json={"device_token": token})
        self.assertEqual(restore.status_code, 200, restore.get_json())
        session_data = self.first.get("/api/session").get_json()
        self.assertTrue(session_data["authenticated"])
        self.assertEqual(session_data["user"]["name"], "Тест 91")

        self.assertEqual(
            self.second.post("/auth/device", json={"device_token": token + "broken"}).status_code,
            401,
        )







    def test_private_repository_files_are_not_public(self):
        for path in (
            "/main.py", "/.git/config", "/tests/test_mvp.py", "/sichas.db",
            "/static/../main.py", "/%2e%2e/main.py", "/demo", "/scripts/local_demo.py",
            "/demo-anna.svg", "/demo-user.svg",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.first.get(path).status_code, 404)
        manifest_response = self.first.get("/manifest.webmanifest")
        self.assertEqual(manifest_response.status_code, 200)
        manifest_response.close()



    def test_request_id_is_validated_and_returned(self):
        supplied = "audit-request-1234"
        response = self.first.get("/health", headers={"X-Request-ID": supplied})
        self.assertEqual(response.headers["X-Request-ID"], supplied)
        generated = self.first.get("/health", headers={"X-Request-ID": "bad value"}).headers["X-Request-ID"]
        self.assertRegex(generated, r"^[0-9a-f]{32}$")
        with open("main.py", encoding="utf-8") as source:
            backend = source.read()
        self.assertNotIn('app.logger.warning("Reverse geocoding failed for %s"', backend)
        self.assertNotIn('app.logger.warning("Telegram notification failed for user %s"', backend)

    def test_production_startup_uses_alembic_revision_guard(self):
        with open("main.py", encoding="utf-8") as source:
            backend = source.read()
        self.assertIn('EXPECTED_SCHEMA_REVISION = "0012_task_alerts"', backend)
        self.assertIn("if IS_PRODUCTION:\n        verify_production_schema()", backend)
        self.assertNotIn("if os.getenv(\"ALEMBIC_RUNNING\") != \"1\":\n    with app.app_context():\n        db.create_all()", backend)

















    def test_task_expiry_withdrawal_reapproval_and_optional_alerts(self):
        from unittest.mock import patch

        for client, number in zip((self.first, self.second, self.third), (811, 812, 813)):
            self.login(client, number)
        tasks = "/api/private/tasks"
        with patch.dict(os.environ, {"PRIVATE_TASK_TELEGRAM_IDS": "test-811,test-812"}), patch.object(main, "ADMIN_TELEGRAM_IDS", {"test-813"}), patch.object(main, "BOT_TOKEN", "stub"):
            csrf = self.third.get(tasks).json["csrf_token"]
            headers = {"X-CSRF-Token": csrf}
            worker = main.User.query.filter_by(telegram_id="test-812").one()
            main.db.session.add(main.TelegramPreference(user_id=worker.id, enabled=True, revision=1))
            main.write_release_setting("task_policy", {**main.DEFAULT_TASK_POLICY, "fee_bps": 1000})
            main.db.session.commit()
            alerts = "/api/private/task-alerts"
            self.assertEqual(self.second.get(alerts).json, {"matching": False, "events": False})
            self.assertEqual(self.second.post(alerts, json={"matching": True, "events": True}).status_code, 200)
            self.assertEqual(self.first.post(alerts, json={"matching": False, "events": True}).status_code, 200)
            area = {"city": "Минск", "country": "BY"}
            self.assertEqual(self.second.post("/api/private/task-work-area", json=area).status_code, 200)
            due = main.utcnow() + timedelta(hours=2)
            task = self.first.post(tasks, json={**area, "due_at": due.isoformat(), "title": "Редактура заметки",
                "description": "Исправить опечатки в короткой заметке", "category": "editing", "budget": 35}).json["item"]
            self.assertEqual(task["amounts"], {"reward": "35.00", "fee": "3.50", "total": "38.50"})
            path = f"{tasks}/{task['id']}/action"

            def act(client, action, **values):
                return client.post(path, json={"action": action, **values}, headers=headers if client is self.third else {})

            self.assertEqual(act(self.third, "approve").status_code, 200)
            self.assertEqual(main.UserNotification.query.filter_by(user_id=worker.id, kind="task_match").count(), 1)
            self.assertEqual(main.NotificationOutbox.query.filter_by(kind="user_telegram").count(), 1)
            self.assertEqual(self.second.get(tasks, query_string={"scope": "available", "city": "МИНСК",
                "category": "editing", "deadline": "24h", "budget_min": 30, "budget_max": 40}).json["items"][0]["applicants"], [])
            self.assertEqual(self.second.get(tasks+"?scope=available&budget_min=40").json["items"], [])
            self.assertEqual(act(self.second, "apply").status_code, 200)
            self.assertEqual(act(self.second, "withdraw").status_code, 200)
            self.assertEqual(act(self.first, "assign", user_id=worker.id).status_code, 400)
            self.assertEqual(act(self.second, "apply").status_code, 200)
            self.assertEqual(act(self.first, "assign", user_id=worker.id).status_code, 200)
            self.assertEqual(act(self.second, "start").json["item"]["status"], "in_progress")
            self.assertEqual(act(self.first, "cancel").json["item"]["status"], "cancel_requested")
            self.assertEqual(act(self.second, "confirm_cancel").json["item"]["status"], "cancelled")
            self.assertEqual(act(self.first, "reopen", due_at=due.isoformat()).json["item"]["status"], "pending")
            self.assertEqual(act(self.third, "approve").json["item"]["applicants"], [])
            with patch.object(main, "utcnow", return_value=due+timedelta(seconds=1)):
                self.assertEqual(self.second.get(tasks+"?scope=available").json["items"], [])
                self.assertEqual(act(self.second, "apply").status_code, 409)
                self.assertEqual(self.first.get(tasks+"?scope=mine").json["items"][0]["status"], "expired")
            access = f"/api/admin/users/{worker.id}/task-access"
            self.assertEqual(self.third.post(access, json={"enabled": False}).status_code, 403)
            self.assertEqual(self.third.post(access, json={"enabled": False}, headers=headers).status_code, 200)
            self.assertEqual(self.second.get(tasks).status_code, 403)
            with patch.object(main, "telegram_api") as telegram:
                main.process_user_telegram_outbox()
                telegram.assert_not_called()

    def test_0181_private_tasks_require_moderation_and_separate_reputation(self):
        from unittest.mock import patch

        self.login(self.first, 731)
        self.login(self.second, 732)
        self.login(self.third, 733)
        outsider = main.app.test_client()
        self.login(outsider, 734)
        path = "/api/private/tasks"
        with patch.dict(os.environ, {"PRIVATE_TASK_TELEGRAM_IDS": "test-731,test-732"}), patch.object(main, "ADMIN_TELEGRAM_IDS", {"test-733"}):
            self.assertEqual(outsider.get(path).status_code, 403)
            self.assertEqual(main.app.test_client().get(path).status_code, 401)
            payload = {"category": "editing", "title": "Редактура заметки",
                       "description": "Исправить опечатки в открытой заметке", "budget": 15}
            self.assertEqual(self.first.post(path, json={**payload, "category": "banking"}).status_code, 400)
            task = self.first.post(path, json=payload).json["item"]
            action = f"{path}/{task['id']}/action"
            self.assertEqual(task["status"], "pending")
            self.assertEqual(self.second.get(path).json["items"], [])
            self.assertEqual(self.second.post(action, json={"action": "apply"}).status_code, 404)
            self.assertEqual(self.third.post(action, json={"action": "approve"}).status_code, 403)
            csrf = self.third.get(path).json["csrf_token"]
            headers = {"X-CSRF-Token": csrf}
            self.assertEqual(self.third.post(action, json={"action": "approve"}, headers=headers).json["item"]["status"], "approved")
            self.assertEqual(self.second.post(action, json={"action": "apply"}).status_code, 200)
            applicant = self.first.get(path).json["items"][0]["applicants"][0]
            self.assertEqual(self.first.post(action, json={"action": "assign", "user_id": applicant["id"]}).json["item"]["status"], "assigned")
            self.assertEqual(self.first.post(action, json={"action": "accept"}).status_code, 409)
            self.assertEqual(self.second.post(action, json={"action": "submit", "text": "Редактура завершена"}).json["item"]["status"], "submitted")
            self.assertEqual(self.first.post(action, json={"action": "refuse", "text": "Нужно проверить правки"}).json["item"]["status"], "refused")
            self.assertEqual(self.second.post(action, json={"action": "dispute", "text": "Правки согласованы"}).json["item"]["status"], "disputed")
            self.assertEqual(self.third.post(action, json={"action": "resolve_accept"}, headers=headers).json["item"]["status"], "accepted")
            self.assertEqual(self.second.get(path).json["reputation"], {"completed": 1})
            self.assertEqual(main.MeetingThanks.query.count(), 0)

    def test_0181_acquisition_separates_channels_and_deduplicates_registration(self):
        from unittest.mock import patch

        self.login(self.first, 741)
        self.login(self.second, 742)
        self.login(self.third, 743)
        clients = (self.first, self.second, self.third)
        for client, medium in zip(clients, ("press", "creator", "ads")):
            payload = {"visitor_id": "browser-unique", "source": "same", "campaign": "launch", "medium": medium}
            self.assertTrue(client.post("/api/traffic", json=payload).json["counted"])
            self.assertFalse(client.post("/api/traffic", json=payload).json["counted"])
        self.assertEqual(self.first.get("/api/admin/traffic").status_code, 403)
        with patch.object(main, "ADMIN_TELEGRAM_IDS", {"test-741"}):
            data = self.first.get("/api/admin/traffic").json
        for key in ("press", "creator", "ads"):
            self.assertEqual(data["channels"][key], {"visits": 1, "registrations": 1})



    def test_release_closed_task_material_policy_and_audit(self):
        from io import BytesIO
        import base64
        from unittest.mock import patch
        from PIL import Image

        admin = main.app.test_client()
        company = main.app.test_client()
        self.login(company, 915)
        main.User.query.filter_by(telegram_id="test-915").update({"telegram_id":"915"})
        main.db.session.commit()
        for client, account in ((self.first, 911),(self.second,912),(self.third,913),(admin,914)):
            self.login(client, account)
        path = "/api/private/tasks"
        settings = "/api/admin/release-settings"
        with patch.dict(os.environ, {"PRIVATE_TASK_TELEGRAM_IDS":"test-911,test-912",
                                     "TASK_MODERATOR_TELEGRAM_IDS":"test-913"}), patch.object(main, "ADMIN_TELEGRAM_IDS", {"test-914"}):
            self.assertEqual(self.third.get(settings).status_code, 403)
            policy = {"categories":["public_photo"],"max_budget":100,"fee_bps":750,"enabled":True}
            self.assertEqual(admin.post(settings,json=policy).status_code, 403)
            csrf = admin.get(settings).json["csrf_token"]
            self.assertEqual(company.get(path).status_code,403)
            enrollment = "/api/admin/corporate-customers"
            self.assertEqual(admin.post(enrollment,json={"account":"915","organization":"Example company"},
                                        headers={"X-CSRF-Token":csrf}).status_code,200)
            self.assertEqual(company.get(path).status_code,200)
            self.assertEqual(admin.post(settings,json=policy,headers={"X-CSRF-Token":csrf}).status_code, 200)
            payload = {"title":"Фото витрины", "description":"Фото товара с разрешения магазина",
                       "category":"public_photo", "budget":80, "currency":"EUR", "city":"Warsaw",
                       "country":"PL", "due_at":(main.utcnow()+timedelta(hours=3)).isoformat(),
                       "requirements":"Снять товар крупным планом", "public_site_confirmed":True}
            self.assertEqual(self.first.post(path,json={**payload,"city":""}).status_code, 400)
            self.assertEqual(self.first.post(path,json={**payload,"description":"Нужна слежка за человеком"}).status_code, 400)
            item = self.first.post(path,json=payload).json["item"]
            self.assertEqual(item["estimated_fee"], "6.00")
            self.assertEqual(item["terms"]["city"], "Warsaw")
            self.assertEqual(self.second.get(path).json["items"], [])
            route = f"{path}/{item['id']}/action"
            mod_csrf = self.third.get(path).json["csrf_token"]
            self.assertEqual(self.third.post(route,json={"action":"approve"},headers={"X-CSRF-Token":mod_csrf}).status_code, 200)
            self.assertEqual(len(self.second.get(path+"?city=Warsaw&country=PL").json["items"]),1)
            self.assertEqual(self.second.get(path+"?city=London&country=GB").json["items"],[])
            self.assertEqual(self.second.post(route,json={"action":"apply"}).status_code,409)
            self.assertEqual(self.second.post("/api/private/task-work-area",json={"city":"warsaw","country":"PL"}).status_code,200)
            workers=f"{path}/{item['id']}/workers"
            self.assertEqual(self.first.get(workers).json,{"count":1})
            self.assertEqual(self.second.get(workers).status_code,404)
            self.assertEqual(self.second.post(route,json={"action":"apply"}).status_code,200)
            applicant = self.first.get(path).json["items"][0]["applicants"][0]["id"]
            self.first.post(route,json={"action":"assign","user_id":applicant})
            self.assertEqual(self.second.post(route,json={"action":"submit","text":"Фото готово"}).status_code, 400)
            photo = Image.new("RGB", (8,8))
            metadata = photo.getexif()
            metadata[270] = "private location"
            buffer = BytesIO()
            photo.save(buffer,format="JPEG",exif=metadata)
            encoded = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()
            response = self.second.post(route,json={"action":"submit","text":"Фото готово","photos":[encoded]})
            self.assertEqual(response.status_code,200,response.json)
            url = response.json["item"]["materials"][0]["url"]
            with self.first.get(url) as material:
                self.assertEqual(material.status_code,200)
                self.assertEqual(dict(Image.open(BytesIO(material.data)).getexif()),{})
            self.assertEqual(main.app.test_client().get(url).status_code,401)
            self.assertEqual(company.get(url).status_code,404)
            self.assertEqual(main.TaskMaterial.query.one().image[:4],"enc:")
            self.assertEqual(self.first.post(route,json={"action":"accept"}).status_code,200)
            stats = admin.get("/api/admin/release-metrics").json
            self.assertEqual(stats["actual_revenue"],[])
            self.assertEqual(stats["estimated_commission"],[{"currency":"EUR","amount":"6.0"}])
            self.assertEqual(main.TaskActivity.query.filter_by(task_id=item["id"]).count(),6)




    def test_launch_readiness_reports_a_stalled_worker(self):
        from unittest.mock import patch

        with patch.object(main, "IS_PRODUCTION", True), patch.object(main, "WORKER_STARTED", main.time.monotonic()-300), patch.object(main, "WORKER_PROGRESS", {}):
            stale = self.first.get("/ready")
            self.assertEqual(stale.status_code,503)
            self.assertEqual(set(stale.json["stale_workers"]),{"outbox","maintenance"})
            main.worker_progress("outbox")
            main.worker_progress("maintenance")
            self.assertEqual(self.first.get("/ready").status_code,200)



if __name__ == "__main__":
    unittest.main()
