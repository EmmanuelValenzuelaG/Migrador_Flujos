import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from migrador import runtime
from migrador.config import read_env
from migrador.logging_setup import SecretFormatter
from tests.test_legacy_untouched import MemoryStore


class BundledConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "usuario"
        self.root.mkdir()
        self.legacy = base / "anterior"
        self.legacy.mkdir()
        self.bundle = base / "app"
        self.bundle.mkdir()
        self.env = self.root / ".env"
        self.company = self.bundle / "empresa.env"
        self.credentials = self.bundle / "credenciales-iniciales.env"
        self.marker = self.root / ".configuracion-v5-importada"
        self.store = MemoryStore()
        self.enterContext(patch.dict("os.environ", clear=True))
        for name in ("configure_logging", "configure_tls", "configure_graph_cache", "_reload_runtime_config"):
            self.enterContext(patch.object(runtime, name))

    def prepare(self, *, explicit_import=False, use_default=False):
        options = {} if use_default else {"bundle_dir": self.bundle}
        with patch.object(runtime, "system_secret_store", return_value=self.store):
            _, values = runtime.prepare_runtime(self.root, self.legacy, explicit_import=explicit_import, **options)
        return values

    def test_company_defaults_fill_blanks_and_new_keys_at_each_start(self):
        self.env.write_text("SOURCE_SERVER=https://usuario.invalid\nORA_USER='  '\n", encoding="utf-8")
        company = ("SOURCE_SERVER=https://empresa.invalid\nORA_USER=usuario_empresa\n"
                   "ORA_TNS_ALIAS=SERVICIO\nORACLE_PASSWORD=ignorar-alias-ficticio\n"
                   "ORA_PASSWORD=ignorar-ora-ficticia\nSOURCE_PAT_VALUE=ignorar-origen-ficticio\n"
                   "DEST_PAT_VALUE=ignorar-destino-ficticio\n")
        self.company.write_text(company, encoding="utf-8")
        with patch.object(runtime, "exe_dir", return_value=self.bundle):
            values = self.prepare(use_default=True)
        self.assertEqual(values["SOURCE_SERVER"], "https://usuario.invalid")
        self.assertEqual(values["ORA_USER"], "usuario_empresa")
        self.assertEqual(values["ORA_TNS_ALIAS"], "SERVICIO")
        self.assertEqual(read_env(self.env)["ORA_USER"], "usuario_empresa")
        self.assertEqual(self.company.read_text(encoding="utf-8"), company)
        self.assertEqual(self.store.values, {})
        self.assertNotIn("ignorar-", self.env.read_text(encoding="utf-8"))
        self.assertFalse(self.marker.exists())

        self.company.write_text("ORA_USER=usuario_nuevo\nROLE_ADMIN=224\n", encoding="utf-8")
        values = self.prepare()
        self.assertEqual(values["ORA_USER"], "usuario_empresa")
        self.assertEqual(values["ROLE_ADMIN"], "224")

    def test_credentials_preserve_existing_store_values_and_are_removed(self):
        self.store.set("SOURCE_PAT_VALUE", "origen-existente-ficticio")
        self.credentials.write_text(
            "ORACLE_PASSWORD=oracle-inicial-ficticia\nSOURCE_PAT_VALUE=origen-inicial-ficticio\n"
            "DEST_PAT_VALUE=destino-inicial-ficticio\nORA_USER=ignorar_usuario\n", encoding="utf-8")
        self.env.touch()

        values = self.prepare()

        self.assertEqual(self.store.values, {
            "ORA_PASSWORD": "oracle-inicial-ficticia", "SOURCE_PAT_VALUE": "origen-existente-ficticio",
            "DEST_PAT_VALUE": "destino-inicial-ficticio",
        })
        self.assertEqual({key: values[key] for key in self.store.values}, self.store.values)
        self.assertEqual(read_env(self.env), {})
        self.assertNotIn("ORA_USER", values)
        self.assertFalse(self.credentials.exists())
        self.assertFalse(self.marker.exists())
        record = logging.LogRecord("FlowMigrator", logging.INFO, __file__, 0, "Clave %s",
                                   ("origen-inicial-ficticio",), None)
        self.assertEqual(SecretFormatter().format(record), "Clave ***")

    def test_company_defaults_do_not_rewrite_existing_plaintext_credentials(self):
        self.store = None
        original = "ORACLE_PASSWORD=oracle-anterior-ficticia\nORA_USER=\n"
        self.env.write_text(original, encoding="utf-8")
        self.company.write_text("ORA_USER=usuario_empresa\n", encoding="utf-8")

        with self.assertLogs("FlowMigrator", "WARNING"):
            values = self.prepare()

        self.assertEqual(values["ORA_USER"], "usuario_empresa")
        self.assertEqual(self.env.read_text(encoding="utf-8"), original)

    def test_v5_explicit_import_has_priority_over_bundle(self):
        self.env.touch()
        (self.legacy / ".env").write_text("ORA_USER=usuario_legacy\nORA_PASSWORD=oracle-legacy-ficticia\n",
                                         encoding="utf-8")
        self.company.write_text("ORA_USER=usuario_empresa\nROLE_ADMIN=224\n", encoding="utf-8")
        self.credentials.write_text("ORA_PASSWORD=oracle-inicial-ficticia\n", encoding="utf-8")

        values = self.prepare(explicit_import=True)

        self.assertEqual(values["ORA_USER"], "usuario_legacy")
        self.assertEqual(values["ORA_PASSWORD"], "oracle-legacy-ficticia")
        self.assertEqual(values["ROLE_ADMIN"], "224")
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.credentials.exists())

    def test_unavailable_store_keeps_file_and_redacts_memory_credentials(self):
        self.store = None
        self.env.touch()
        secret = "oracle-solo-memoria-ficticia"
        self.credentials.write_text(f"ORACLE_PASSWORD={secret}\n", encoding="utf-8")

        with self.assertLogs("FlowMigrator", "WARNING") as captured:
            values = self.prepare()

        self.assertEqual(values["ORA_PASSWORD"], secret)
        self.assertTrue(self.credentials.is_file())
        self.assertTrue(any("credenciales iniciales" in line for line in captured.output))
        self.assertNotIn(secret, "\n".join(captured.output))
        self.assertNotIn(secret, self.env.read_text(encoding="utf-8"))
        record = logging.LogRecord("FlowMigrator", logging.INFO, __file__, 0, "Clave %s", (secret,), None)
        self.assertEqual(SecretFormatter().format(record), "Clave ***")

    def test_partial_store_failure_retains_file_and_retries_without_overwriting(self):
        self.credentials.write_text("ORA_PASSWORD=original-ora-ficticia\nDEST_PAT_VALUE=destino-ficticio\n",
                                    encoding="utf-8")
        save = self.store.set

        def fail_destination(key, value):
            if key == "DEST_PAT_VALUE":
                raise RuntimeError(value)
            save(key, value)

        with patch.object(self.store, "set", side_effect=fail_destination), \
                self.assertLogs("FlowMigrator", "WARNING") as captured:
            values = self.prepare()
        self.assertNotIn("destino-ficticio", "\n".join(captured.output))
        self.assertEqual(values["DEST_PAT_VALUE"], "destino-ficticio")
        self.assertEqual(self.store.get("ORA_PASSWORD"), "original-ora-ficticia")
        self.assertTrue(self.credentials.is_file())

        self.store.set("ORA_PASSWORD", "nueva-ora-ficticia")
        values = self.prepare()
        self.assertEqual(values["ORA_PASSWORD"], "nueva-ora-ficticia")
        self.assertEqual(self.store.get("DEST_PAT_VALUE"), "destino-ficticio")
        self.assertFalse(self.credentials.exists())

    def test_unlink_failure_logs_without_credentials(self):
        self.credentials.write_text("ORA_PASSWORD=ora-ficticia\n", encoding="utf-8")
        with patch.object(Path, "unlink", side_effect=PermissionError("ora-ficticia")), \
                self.assertLogs("FlowMigrator", "WARNING") as captured:
            values = self.prepare()
        self.assertTrue(self.credentials.is_file())
        self.assertEqual(values["ORA_PASSWORD"], "ora-ficticia")
        self.assertTrue(any("No se pudo borrar" in line for line in captured.output))
        self.assertNotIn("ora-ficticia", "\n".join(captured.output))


class WindowsPayloadTests(unittest.TestCase):
    """Regresión 6.1.1: el instalador debe llevar el manifest de la interfaz."""

    def test_build_script_keeps_vue_manifest_and_checks_payload(self):
        import importlib.util
        script = Path(__file__).resolve().parents[1] / "scripts" / "build_windows_portable.py"
        spec = importlib.util.spec_from_file_location("build_windows_portable", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        source = script.read_text(encoding="utf-8")
        self.assertNotIn('".vite")', source)
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder)
            (app / "templates").mkdir()
            for name in ("login.html", "vue.html"):
                (app / "templates" / name).write_text("x", encoding="utf-8")
            with self.assertRaises(SystemExit):
                module.check_payload(app)
            vue = app / "static" / "vue"
            (vue / ".vite").mkdir(parents=True)
            (vue / "assets").mkdir()
            (vue / ".vite" / "manifest.json").write_text(
                '{"index.html": {"file": "assets/a.js", "css": ["assets/a.css"]}}', encoding="utf-8")
            (vue / "assets" / "a.js").write_text("x", encoding="utf-8")
            with self.assertRaises(SystemExit):
                module.check_payload(app)
            (vue / "assets" / "a.css").write_text("x", encoding="utf-8")
            module.check_payload(app)
