"""Validación sin ventanas nativas, sockets ni llavero real."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from migrador import auth, create_app, desktop, paths
from migrador.config import RuntimeConfig, read_env
from migrador.secret_store import SecretStore, delete_blob, get_blob, set_blob


class MemoryBackend:
    def __init__(self):
        self.entries = {}

    def get_password(self, service, name):
        return self.entries.get((service, name))

    def set_password(self, service, name, value):
        self.entries[service, name] = value

    def delete_password(self, service, name):
        self.entries.pop((service, name), None)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = SecretStore(MemoryBackend())

    def test_windows_and_macos_user_roots(self):
        with patch.dict(os.environ, APPDATA=str(self.root / "Roaming"), FLOW_DATA_DIR=""):
            with patch("platform.system", return_value="Windows"):
                self.assertEqual(paths.user_root(), self.root / "Roaming" / paths.APP_NAME)
            with patch("platform.system", return_value="Darwin"), patch.object(Path, "home", return_value=self.root):
                self.assertEqual(paths.user_root(), self.root / "Library" / "Application Support" / paths.APP_NAME)
        with patch.dict(os.environ, FLOW_DATA_DIR=str(self.root)):
            self.assertEqual(paths.user_root(), self.root.resolve())

    def test_legacy_directories_are_copied_once_without_overwriting(self):
        legacy, target = self.root / "legacy", self.root / "current"
        (legacy / "data").mkdir(parents=True)
        (legacy / "logs").mkdir()
        (legacy / "data" / "preferences.sqlite3").write_text("preferencias", encoding="utf-8")
        log = legacy / "logs" / "flow_app.log"
        log.write_text("Authorization: Bearer token-ficticio-graph", encoding="utf-8")
        (legacy / "data" / "graph_token_cache.bin").write_text("fixture", encoding="utf-8")
        self.assertCountEqual(paths.migrate_directories(legacy, target), ("data", "logs"))
        self.assertEqual((target / "data" / "preferences.sqlite3").read_text(), "preferencias")
        self.assertNotIn("token-ficticio-graph", (target / "logs" / "flow_app.log").read_text())
        self.assertFalse((target / "data" / "graph_token_cache.bin").exists())
        log.write_text("cambio", encoding="utf-8")
        self.assertEqual(paths.migrate_directories(legacy, target), [])
        self.assertIn("***", (target / "logs" / "flow_app.log").read_text())

    def test_import_migrates_secrets_and_preserves_nonsecret_values(self):
        old = self.root / "legacy.fixture"
        old.write_text("export SOURCE_PAT_VALUE='pat-ficticio'\n"
                       "ORACLE_PASSWORD='oracle-ficticio'\nDEST_PROJECT='Prueba'\n", encoding="utf-8")
        config = RuntimeConfig(self.root / "other" / "current.fixture", self.store)
        self.assertEqual(config.load(old)["DEST_PROJECT"], "Prueba")
        self.assertEqual(self.store.get("SOURCE_PAT_VALUE"), "pat-ficticio")
        self.assertEqual(self.store.get("ORA_PASSWORD"), "oracle-ficticio")
        # The new .env never holds secrets; the previous installation's file is left untouched.
        self.assertEqual(read_env(config.path)["SOURCE_PAT_VALUE"], "")
        self.assertEqual(read_env(config.path)["ORACLE_PASSWORD"], "")
        self.assertEqual(read_env(old)["SOURCE_PAT_VALUE"], "pat-ficticio")
        self.assertEqual(RuntimeConfig(config.path, self.store).load(old)["ORA_PASSWORD"], "oracle-ficticio")

    def test_unavailable_keyring_uses_existing_legacy_secret_across_restarts(self):
        old, new = self.root / "legacy.fixture", self.root / "current.fixture"
        old.write_text("DEST_PAT_VALUE=clave-ficticia\n", encoding="utf-8")
        with self.assertLogs("FlowMigrator", level="WARNING"):
            self.assertEqual(RuntimeConfig(new).load(old)["DEST_PAT_VALUE"], "clave-ficticia")
            self.assertEqual(RuntimeConfig(new).load(old)["DEST_PAT_VALUE"], "clave-ficticia")
        self.assertEqual(read_env(new)["DEST_PAT_VALUE"], "")
        with self.assertRaises(RuntimeError):
            RuntimeConfig(new).save({"DEST_PAT_VALUE": "reemplazo"})

    def test_editor_only_reports_secret_status_and_replaces_in_keyring(self):
        config = RuntimeConfig(self.root / "settings.fixture", self.store)
        self.store.set("SOURCE_PAT_VALUE", "pat-anterior-ficticio")
        config.load()
        app = create_app({"FLOW_DATA_DIR": self.root, "RUNTIME_CONFIG": config})
        admin = {"id": 9, "username": "Prueba", "is_admin": True, "perms": []}
        with patch.object(auth, "_load_user_from_oracle", return_value=admin),                 patch("migrador.routes.admin._reload_runtime_config"):
            client = app.test_client()
            with client.session_transaction() as session:
                session["uid"] = 9
            auth.invalidate_user_cache(9)
            self.addCleanup(auth.invalidate_user_cache, 9)
            response = client.get("/api/admin/env")
            self.assertTrue(response.json["configured"]["SOURCE_PAT_VALUE"])
            self.assertNotIn("SOURCE_PAT_VALUE", response.json["values"])
            self.assertNotIn("pat-anterior-ficticio", response.get_data(as_text=True))
            saved = client.post("/api/admin/env/save", json={"vars": {"SOURCE_PAT_VALUE": "pat-nuevo-ficticio"}})
            self.assertTrue(saved.json["ok"])
            self.assertNotIn("pat-nuevo-ficticio", saved.get_data(as_text=True))
            self.assertEqual(self.store.get("SOURCE_PAT_VALUE"), "pat-nuevo-ficticio")
            self.assertEqual(read_env(config.path)["SOURCE_PAT_VALUE"], "")

    def test_graph_cache_fits_windows_vault_and_can_be_deleted(self):
        token_cache = "fixture" * 500
        set_blob(self.store, "graph", token_cache)
        self.assertEqual(get_blob(self.store, "graph"), token_cache)
        self.assertTrue(all(len(value) <= 1000 for value in self.store.backend.entries.values()))
        set_blob(self.store, "graph", "reemplazo")
        self.assertEqual(get_blob(self.store, "graph"), "reemplazo")
        delete_blob(self.store, "graph")
        self.assertEqual(self.store.backend.entries, {})

    def test_desktop_lifecycle_uses_loopback_and_closes_in_order(self):
        events = []
        app = create_app({"FLOW_DATA_DIR": self.root})
        webview = Mock()
        server = Mock(effective_port=61999)
        server.close.side_effect = lambda: events.append("waitress")
        webview.start.side_effect = lambda **_: events.append("ventana")
        with patch.dict(sys.modules, webview=webview),                 patch.object(desktop, "create_server", return_value=server) as serve,                 patch.object(desktop, "_wait_ready") as ready,                 patch.object(desktop, "close_tableau_sessions", side_effect=lambda: events.append("tableau")),                 patch.object(desktop, "close_oracle_pool", side_effect=lambda: events.append("oracle")),                 patch("platform.system", return_value="Windows"):
            publish = Mock()
            desktop.run_desktop(app, self.root, 0, publish)
        listening = serve.call_args.kwargs["sockets"][0]
        self.assertEqual(listening.getsockname()[0], "127.0.0.1")
        self.assertNotIn("port", serve.call_args.kwargs)
        listening.close()
        self.assertEqual(ready.call_args.args[0], "http://127.0.0.1:61999")
        publish.assert_called_once_with(61999)
        self.assertEqual(webview.create_window.call_args.args,
                         ("Migrador de Flujos", "http://127.0.0.1:61999"))
        self.assertEqual(webview.create_window.call_args.kwargs["min_size"], (1100, 700))
        self.assertIsInstance(webview.create_window.call_args.kwargs["js_api"], desktop.NativeBridge)
        webview.start.assert_called_once_with(gui="edgechromium")
        server.task_dispatcher.shutdown.assert_called_once()
        self.assertEqual(events, ["ventana", "waitress", "tableau", "oracle"])

    def test_busy_port_falls_back_to_next_free_port(self):
        busy = desktop._try_bind(0)
        port = busy.getsockname()[1]
        try:
            with self.assertLogs("FlowMigrator", level="WARNING") as logs:
                sock = desktop.bind_local_socket(port)
            try:
                self.assertNotEqual(sock.getsockname()[1], port)
                self.assertEqual(sock.getsockname()[0], "127.0.0.1")
            finally:
                sock.close()
            self.assertIn(f"El puerto {port} está ocupado", "\n".join(logs.output))
        finally:
            busy.close()

    def test_free_requested_port_is_used_and_zero_lets_system_choose(self):
        probe = desktop._try_bind(0)
        port = probe.getsockname()[1]
        probe.close()
        sock = desktop.bind_local_socket(port)
        self.assertEqual(sock.getsockname()[1], port)
        sock.close()
        sock = desktop.bind_local_socket(0)
        self.assertGreater(sock.getsockname()[1], 0)
        sock.close()

    def test_all_candidates_busy_uses_system_port(self):
        real = desktop._try_bind
        calls = []

        def fake(port):
            calls.append(port)
            return None if port else real(0)

        with patch.object(desktop, "_try_bind", side_effect=fake), self.assertLogs("FlowMigrator", level="WARNING"):
            sock = desktop.bind_local_socket(55480)
        try:
            self.assertEqual(calls, list(range(55480, 55490)) + [0])
            self.assertGreater(sock.getsockname()[1], 0)
        finally:
            sock.close()

    def test_local_server_serves_on_fallback_port(self):
        busy = desktop._try_bind(0)
        port = busy.getsockname()[1]
        app = create_app({"FLOW_DATA_DIR": self.root})
        try:
            with patch.object(desktop, "close_tableau_sessions"), patch.object(desktop, "close_oracle_pool"), \
                    patch.object(desktop, "stop_graph"), self.assertLogs("FlowMigrator", level="WARNING"):
                with desktop.local_server(app, port) as (url, _):
                    self.assertNotEqual(int(url.rsplit(":", 1)[1]), port)
        finally:
            busy.close()

    def test_bridge_rejects_outside_paths_and_saves_only_generated_downloads(self):
        downloads, backups = self.root / "downloads", self.root / "data" / "backups"
        downloads.mkdir()
        backups.mkdir(parents=True)
        report, outside = downloads / "report.json", self.root / "outside.txt"
        report.write_text("informe", encoding="utf-8")
        outside.write_text("fuera", encoding="utf-8")
        bridge = desktop.NativeBridge(self.root, SimpleNamespace(SAVE=30, FOLDER=20))
        bridge._window = Mock()
        self.assertFalse(bridge.open_path(str(outside)))
        self.assertIsNone(bridge.save_file(str(outside)))
        self.assertIsNone(bridge.save_file(str(backups)))
        bridge._window.create_file_dialog.assert_not_called()
        with patch("platform.system", return_value="Darwin"), patch.object(desktop.subprocess, "Popen") as show:
            self.assertTrue(bridge.open_path(str(backups)))
            show.assert_called_once_with(["open", str(backups.resolve())])
        save_to = self.root / "save-as.json"
        bridge._window.create_file_dialog.return_value = (str(save_to),)
        self.assertEqual(bridge.save_file(str(report)), str(save_to))
        self.assertEqual(save_to.read_text(), "informe")
        self.assertFalse(report.exists())
        self.assertEqual(bridge.pick_folder(), str(save_to))

    def test_import_and_factory_leave_user_root_empty(self):
        checkout = Path(__file__).resolve().parents[1]
        code = "import sys; from migrador import create_app; create_app(); assert 'webview' not in sys.modules"
        result = subprocess.run([sys.executable, "-B", "-c", code], cwd=checkout,
                                env={**os.environ, "FLOW_DATA_DIR": str(self.root)},
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_pyinstaller_spec_compiles_without_packaging(self):
        recipe = Path("packaging/migrador.spec")
        compile(recipe.read_text(), str(recipe), "exec")
