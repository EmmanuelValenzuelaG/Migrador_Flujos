"""Windows: si la ventana nativa no carga (.NET bloqueado), la app sigue en el navegador."""
from contextlib import ExitStack
import importlib.util
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch

from migrador import __main__ as entry, create_app, desktop
from migrador.instance import InstanceRunning, instance_lock

ROOT = Path(__file__).resolve().parents[1]


class WindowFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = create_app({"FLOW_DATA_DIR": self.root})

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, webview):
        server = Mock(effective_port=61999)
        publish = Mock()
        with patch.dict(sys.modules, webview=webview), \
                patch.object(desktop, "create_server", return_value=server), \
                patch.object(desktop, "_wait_ready"), patch.object(desktop, "_close_sessions"), \
                patch.object(desktop, "unblock_windows_components") as unblock, \
                patch.object(desktop, "run_in_browser") as browser, \
                patch.object(desktop, "show_message") as shown, \
                patch("platform.system", return_value="Windows"):
            desktop.run_desktop(self.app, self.root, 0, publish)
        return publish, browser, shown, unblock

    def test_pythonnet_failure_falls_back_to_browser(self):
        webview = Mock()
        webview.start.side_effect = RuntimeError(
            "Failed to resolve Python.Runtime.Loader.Initialize from Python.Runtime.dll")
        with self.assertLogs("FlowMigrator", level="ERROR"):
            publish, browser, shown, unblock = self._run(webview)
        unblock.assert_called_once()
        browser.assert_called_once()
        self.assertEqual(browser.call_args.args[1], "http://127.0.0.1:61999")
        self.assertEqual(publish.call_args_list[-1].args, (61999, "browser"))
        self.assertFalse(self.app.config["DESKTOP"])
        time.sleep(0.05)
        self.assertIn("navegador", shown.call_args.args[0])

    def test_window_that_opened_normally_does_not_open_browser(self):
        publish, browser, _shown, _unblock = self._run(Mock())
        browser.assert_not_called()
        self.assertTrue(self.app.config["DESKTOP"])
        publish.assert_called_once_with(61999)

    def test_error_after_window_was_shown_is_not_hidden(self):
        webview = Mock()
        window = webview.create_window.return_value
        window.events.shown = Mock()

        def register(callback):
            callback()
            return window.events.shown
        window.events.shown.__iadd__ = Mock(side_effect=register)
        webview.start.side_effect = RuntimeError("fallo al cerrar")
        with self.assertRaises(RuntimeError):
            self._run(webview)

    def test_browser_mode_ends_after_idle_time(self):
        exited = Event()
        self.app.extensions["last_request"] = time.monotonic() - 10
        with patch("webbrowser.open") as opened, self.assertLogs("FlowMigrator", level="INFO"):
            started = time.monotonic()
            desktop.run_in_browser(self.app, "http://127.0.0.1:1", exited, idle_limit=1)
        opened.assert_called_once_with("http://127.0.0.1:1")
        self.assertLess(time.monotonic() - started, 5)

    def test_requests_refresh_idle_clock(self):
        self.app.extensions["last_request"] = 0
        self.assertEqual(self.app.test_client().get("/healthz").status_code, 200)
        self.assertGreater(self.app.extensions["last_request"], 0)

    def test_unblock_removes_download_mark_from_window_dlls(self):
        site = self.root / "Lib" / "site-packages"
        for package in ("pythonnet/runtime", "clr_loader/ffi", "webview/lib", "otro"):
            (site / package).mkdir(parents=True)
        marks = [site / "pythonnet/runtime/Python.Runtime.dll:Zone.Identifier",
                 site / "webview/lib/Microsoft.Web.WebView2.Core.dll:Zone.Identifier"]
        for dll in ("pythonnet/runtime/Python.Runtime.dll", "webview/lib/Microsoft.Web.WebView2.Core.dll",
                    "clr_loader/ffi/ClrLoader.dll", "otro/x.dll"):
            (site / dll).write_bytes(b"MZ")
        untouched = site / "otro/x.dll:Zone.Identifier"
        for mark in [*marks, untouched]:
            mark.write_text("[ZoneTransfer]\nZoneId=3\n")
        self.assertEqual(desktop.unblock_windows_components(self.root), 2)
        self.assertFalse(any(mark.exists() for mark in marks))
        self.assertTrue(untouched.exists())
        self.assertTrue((site / "pythonnet/runtime/Python.Runtime.dll").exists())

    def test_relaunch_reopens_browser_when_running_in_browser_mode(self):
        with instance_lock(self.root) as publish:
            publish(61888, "browser")
            with patch("migrador.paths.user_root", return_value=self.root), \
                    patch.object(entry, "STARTUP_WAIT", 0), \
                    patch.object(desktop, "responds", return_value=True), \
                    patch("webbrowser.open") as opened, patch.object(desktop, "show_message") as shown:
                self.assertEqual(entry.main([]), 0)
        opened.assert_called_once_with("http://127.0.0.1:61888")
        shown.assert_not_called()

    def test_lock_reports_mode(self):
        with instance_lock(self.root) as publish:
            publish(61888, "browser")
            with self.assertRaises(InstanceRunning) as result, ExitStack() as stack:
                stack.enter_context(instance_lock(self.root))
        self.assertEqual(result.exception.mode, "browser")

    def test_installer_ships_dotnet_config_for_both_pythons(self):
        spec = importlib.util.spec_from_file_location("build_windows_portable",
                                                      ROOT / "scripts" / "build_windows_portable.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        python_dir = self.root / "payload" / "python"
        python_dir.mkdir(parents=True)
        build.write_dotnet_config(python_dir)
        for exe in ("python.exe", "pythonw.exe"):
            text = (python_dir / f"{exe}.config").read_text(encoding="utf-8")
            self.assertIn('<loadFromRemoteSources enabled="true"/>', text)
        self.assertIn("Unblock-File", (ROOT / "packaging" / "windows" / "Instalar.cmd").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
