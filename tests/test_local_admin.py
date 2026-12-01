"""Usuario local «adm»: configura una instalación nueva sin Oracle y no puede migrar."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_legacy_untouched import MemoryStore  # noqa: E402

from migrador import auth, create_app, local_admin  # noqa: E402
from migrador.config import RuntimeConfig  # noqa: E402
from migrador.routes import auth as auth_routes  # noqa: E402


class LocalAdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = MemoryStore()
        config = RuntimeConfig(self.root / ".env", store=self.store)
        self.app = create_app({"FLOW_DATA_DIR": self.root, "RUNTIME_CONFIG": config})
        self.client = self.app.test_client()
        auth_routes._LOGIN_ATTEMPTS.clear()

    def tearDown(self):
        auth_routes._LOGIN_ATTEMPTS.clear()
        self.tmp.cleanup()

    def login(self, password="clave1903", username="adm"):
        return self.client.post("/api/login", json={"username": username, "password": password})

    def test_password_is_not_stored_in_plain_text(self):
        source = Path(local_admin.__file__).read_text(encoding="utf-8")
        self.assertNotIn("clave1903", source)
        self.assertTrue(local_admin.check_password("clave1903"))
        self.assertFalse(local_admin.check_password("clave1904"))
        self.assertFalse(local_admin.check_password(""))

    def test_login_works_without_oracle(self):
        with patch.object(auth_routes, "verify_credentials", side_effect=AssertionError("no debe usar Oracle")):
            response = self.login(username=" ADM ")
        self.assertEqual(response.status_code, 200)
        me = self.client.get("/api/me").get_json()["user"]
        self.assertTrue(me["config_only"])
        self.assertFalse(me["is_admin"])
        self.assertEqual(self.client.get("/").status_code in (200, 503), True)

    def test_wrong_password_is_rejected_and_rate_limited(self):
        with patch.object(auth_routes, "verify_credentials", side_effect=AssertionError("no debe usar Oracle")):
            for _ in range(5):
                self.assertEqual(self.login("mala").status_code, 401)
            self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.client.get("/api/me").status_code, 401)

    def test_can_read_and_save_configuration_with_secrets_in_store(self):
        self.login()
        result = self.client.get("/api/admin/env").get_json()
        self.assertTrue(result["ok"])
        with patch("migrador.routes.admin._reload_runtime_config") as reload:
            saved = self.client.post("/api/admin/env/save", json={"vars": {
                "ORA_USER": "servicio", "ORA_PASSWORD": "clave-ficticia-oracle"}})
        self.assertEqual(saved.status_code, 200, saved.get_json())
        reload.assert_called_once()
        self.assertNotIn("clave-ficticia-oracle", (self.root / ".env").read_text(encoding="utf-8"))
        self.assertIn("clave-ficticia-oracle", self.store.values.values())

    def test_cannot_reach_tableau_migrations_or_user_admin(self):
        self.login()
        for path, body in [("/api/connect", {}), ("/api/migrate", {"flow": "x"}),
                           ("/api/ds/list", {}), ("/api/admin/users", {}),
                           ("/api/admin/user/roles", {}), ("/api/projects", {}),
                           ("/api/desktop/downloads", {"name": "a", "content": "b"})]:
            response = self.client.post(path, json=body)
            self.assertEqual(response.status_code, 403, path)
        self.assertEqual(self.client.get("/api/config").status_code, 403)

    def test_logout_ends_configuration_session(self):
        self.login()
        self.client.post("/api/logout", json={})
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/env").status_code, 401)

    def test_oracle_rejection_message_points_to_adm(self):
        from migrador.oracle_errors import describe_oracle_error
        kind, message = describe_oracle_error(RuntimeError("ORA-01017: invalid username/password"), "alias")
        self.assertEqual(kind, "ORACLE_BAD_SERVICE_CREDENTIALS")
        self.assertIn("«adm»", message)


if __name__ == "__main__":
    unittest.main()
