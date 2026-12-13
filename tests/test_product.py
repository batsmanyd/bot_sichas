import unittest
import main

class ProductTest(unittest.TestCase):
    def test_isolation(self):
        client = main.app.test_client()
        self.assertEqual(client.get("/api/version").json["product"], "sichas")
        for path in ['/api/private/tasks', '/api/private/task-alerts', '/api/private/task-work-area', '/api/admin/release-settings', '/api/admin/users/1/task-access']:
            for method in ["GET", "POST"]:
                with self.subTest(path=path, method=method):
                    self.assertEqual(client.open(path, method=method).status_code, 404 if method == "GET" else 405)
        with client.get("/") as page:
            html = page.get_data(as_text=True)
            self.assertNotIn('openPrivateTasks', html)
            self.assertIn('openCommunication', html)
        for key in ['tasks']:
            self.assertFalse(client.get("/api/session").json["modules"][key])
