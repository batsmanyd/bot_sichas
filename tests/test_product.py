import unittest
import main

class ProductTest(unittest.TestCase):
    def test_isolation(self):
        client = main.app.test_client()
        self.assertEqual(client.get("/api/version").json["product"], "porucheniya")
        for path in ['/api/meetings', '/api/feed', '/api/v2/good-deeds', '/api/presence', '/api/company-watch']:
            for method in ["GET", "POST"]:
                with self.subTest(path=path, method=method):
                    self.assertEqual(client.open(path, method=method).status_code, 404 if method == "GET" else 405)
        with client.get("/") as page:
            html = page.get_data(as_text=True)
            self.assertNotIn('openCommunication', html)
            self.assertIn('privateTaskForm', html)
        for key in ['meetings', 'good_deeds']:
            self.assertFalse(client.get("/api/session").json["modules"][key])
