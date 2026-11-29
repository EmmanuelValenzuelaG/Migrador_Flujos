import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app_fixture import app
from migrador.errors import classify_tableau_error


class FakeTableau500(Exception):
    code = 500
    content = (b'<?xml version="1.0"?><tsResponse><error code="500000">'
               b'<summary>Error interno</summary><detail>Fallo temporal</detail>'
               b'</error></tsResponse>')


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_login_page_is_available(self):
        response = self.client.get("/login")
        self.assertEqual(response.status_code, 200)

    def test_protected_api_rejects_anonymous_user(self):
        response = self.client.post("/api/connect", json={})
        self.assertEqual(response.status_code, 401)

    def test_security_headers_are_present(self):
        response = self.client.get("/login")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")

    def test_tableau_500_is_classified(self):
        result = classify_tableau_error(FakeTableau500())
        self.assertEqual(result["kind"], "TABLEAU_SERVER_ERROR")
        self.assertEqual(result["http"], 500)
        self.assertIn("Fallo temporal", result["detail"])

    def test_vue_manifest_has_entry(self):
        path = os.path.join(ROOT, "static", "vue", ".vite", "manifest.json")
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        self.assertIn("index.html", manifest)


if __name__ == "__main__":
    unittest.main()
