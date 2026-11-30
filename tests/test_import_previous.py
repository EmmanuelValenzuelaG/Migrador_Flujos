"""Importar la 5.1.1 cuando la app ya se abrió antes sin configuración (caso del equipo empresarial)."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from migrador import desktop, runtime
from migrador.config import RuntimeConfig, read_env
from tests.test_legacy_untouched import MemoryStore

LEGACY = ("ORA_TNS_ALIAS=db.fixture.invalid:1521/SERVICIO\nORA_USER=servicio\nORA_PASSWORD=clave-ficticia-ora\n"
          "SOURCE_SERVER=https://origen.fixture.invalid\nSOURCE_PAT_VALUE=pat-ficticio-origen\n"
          "DEST_SERVER=https://legacy-destino.fixture.invalid\n")


class ImportPreviousTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.legacy = base / "Migrador_Flujos_v5.1.1"
        (self.legacy / "data").mkdir(parents=True)
        (self.legacy / ".env").write_text(LEGACY, encoding="utf-8")
        (self.legacy / "data" / "historial.json").write_text("[]", encoding="utf-8")
        self.root = base / "AppData" / "Migrador de Flujos"
        self.root.mkdir(parents=True)
        # Primer arranque sin importar: ya existe una configuración propia, incompleta.
        (self.root / ".env").write_text("DEST_SERVER=https://destino-actual.fixture.invalid\n", encoding="utf-8")
        (self.root / ".archivos-v5-importados").touch()
        self.store = MemoryStore()

    def config(self):
        config = RuntimeConfig(self.root / ".env", self.store)
        config.load(self.root / "no-existe" / ".env")
        return config

    def test_fills_missing_values_without_overwriting_or_touching_legacy(self):
        config = self.config()
        self.assertEqual(config.values.get("ORA_TNS_ALIAS", ""), "")
        fields = config.import_legacy(self.legacy / ".env")
        self.assertIn("ORA_TNS_ALIAS", fields)
        self.assertIn("ORA_PASSWORD", fields)
        self.assertNotIn("DEST_SERVER", fields)
        current = read_env(self.root / ".env")
        self.assertEqual(current["DEST_SERVER"], "https://destino-actual.fixture.invalid")
        self.assertEqual(current["ORA_USER"], "servicio")
        self.assertNotIn("clave-ficticia-ora", (self.root / ".env").read_text(encoding="utf-8"))
        self.assertEqual(self.store.get("ORA_PASSWORD"), "clave-ficticia-ora")
        self.assertEqual(config.values["ORA_PASSWORD"], "clave-ficticia-ora")
        self.assertEqual((self.legacy / ".env").read_text(encoding="utf-8"), LEGACY)
        self.assertEqual(config.import_legacy(self.legacy / ".env"), [])

    def test_existing_secret_is_never_replaced(self):
        self.store.set("ORA_PASSWORD", "clave-actual")
        config = self.config()
        self.assertNotIn("ORA_PASSWORD", config.import_legacy(self.legacy / ".env"))
        self.assertEqual(self.store.get("ORA_PASSWORD"), "clave-actual")

    def test_explicit_import_at_startup_works_after_a_first_empty_run(self):
        with patch.object(runtime, "system_secret_store", return_value=self.store), \
                patch.object(runtime, "configure_logging"), patch.object(runtime, "configure_tls"), \
                patch.object(runtime, "configure_graph_cache"):
            _, values = runtime.prepare_runtime(self.root, self.legacy, explicit_import=True)
        self.assertEqual(values["ORA_TNS_ALIAS"], "db.fixture.invalid:1521/SERVICIO")
        self.assertTrue((self.root / "data" / "historial.json").is_file())

    def test_import_previous_installation_rejects_folder_without_env(self):
        with self.assertRaises(FileNotFoundError) as caught:
            runtime.import_previous_installation(self.config(), self.root, self.root / "otra")
        self.assertIn("versión 5.1.1", str(caught.exception))


class BridgeImportTests(unittest.TestCase):
    def bridge(self, importer, chosen=("C:/Migrador_Flujos_v5.1.1",)):
        bridge = desktop.NativeBridge("/tmp/raiz", SimpleNamespace(SAVE=30, FOLDER=20), importer=importer)
        bridge._window = Mock()
        bridge._window.create_file_dialog.return_value = chosen
        return bridge

    def test_import_reports_success(self):
        importer = Mock(return_value=(["ORA_USER", "ORA_PASSWORD"], ["data"]))
        result = self.bridge(importer).import_previous()
        importer.assert_called_once_with("C:/Migrador_Flujos_v5.1.1")
        self.assertTrue(result["ok"])
        self.assertIn("2 campo(s)", result["message"])

    def test_cancelled_dialog_does_nothing(self):
        importer = Mock()
        self.assertTrue(self.bridge(importer, chosen=None).import_previous()["cancelled"])
        importer.assert_not_called()

    def test_wrong_folder_shows_clear_message(self):
        importer = Mock(side_effect=FileNotFoundError("En esa carpeta no está la configuración"))
        result = self.bridge(importer).import_previous()
        self.assertFalse(result["ok"])
        self.assertIn("no está la configuración", result["error"])

    def test_unexpected_error_hides_details(self):
        importer = Mock(side_effect=RuntimeError("clave-ficticia-ora"))
        result = self.bridge(importer).import_previous()
        self.assertFalse(result["ok"])
        self.assertNotIn("clave-ficticia-ora", result["error"])


class SetupStatusTests(unittest.TestCase):
    def test_reports_only_whether_oracle_is_configured(self):
        from migrador import create_app
        from migrador.auth import ORA
        with tempfile.TemporaryDirectory() as folder:
            client = create_app({"FLOW_DATA_DIR": folder, "TESTING": True}).test_client()
            with patch.dict(ORA, {"dsn": "", "user": "", "password": ""}):
                self.assertEqual(client.get("/api/setup_status").get_json(),
                                 {"ok": True, "oracle_configured": False})
            with patch.dict(ORA, {"dsn": "db:1521/S", "user": "u", "password": "clave-ficticia"}):
                body = client.get("/api/setup_status").get_data(as_text=True)
        self.assertIn('"oracle_configured":true', body.replace(" ", ""))
        self.assertNotIn("clave-ficticia", body)


if __name__ == "__main__":
    unittest.main()
