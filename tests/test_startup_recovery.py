"""Arranque en Windows/macOS: puertos, ejecuciones colgadas y cierre acotado."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

from migrador import __main__ as entry, desktop, instance
from migrador.instance import InstanceRunning, instance_lock

ROOT = Path(__file__).resolve().parents[1]
HOLDER = """
import sys, time
from migrador.instance import instance_lock
with instance_lock(sys.argv[1]) as publish:
    publish(None)
    print("listo", flush=True)
    time.sleep(120)
"""


class StartupRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_lock_waits_for_previous_instance_to_finish_closing(self):
        held, release = Event(), Event()

        def previous():
            with instance_lock(self.root):
                held.set()
                release.wait(5)

        worker = Thread(target=previous)
        worker.start()
        held.wait(5)
        Thread(target=lambda: (time.sleep(0.4), release.set())).start()
        with instance_lock(self.root, wait=5):
            pass
        worker.join(5)

    def test_busy_lock_reports_pid_and_port_without_port_in_message(self):
        with instance_lock(self.root) as publish:
            publish(61234)
            with self.assertRaises(InstanceRunning) as result:
                with instance_lock(self.root):
                    pass
        self.assertEqual(result.exception.port, 61234)
        self.assertEqual(result.exception.pid, os.getpid())
        self.assertNotIn("61234", str(result.exception))

    def test_hung_previous_process_is_closed_and_app_starts(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(self.root)], env=env,
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "listo")
            with patch.object(entry, "STARTUP_WAIT", 0.5), ExitStack() as stack:
                publish = entry._acquire_instance(stack, self.root)
                self.assertTrue(callable(publish))
            self.assertIsNotNone(holder.wait(5))
        finally:
            if holder.poll() is None:
                holder.kill()
            holder.stdout.close()

    def test_responsive_instance_is_not_closed(self):
        @contextmanager
        def busy(*_args, **_kwargs):
            raise InstanceRunning(61234, pid=999999)
            yield

        with patch.object(instance, "instance_lock", busy), \
                patch.object(desktop, "responds", return_value=True), \
                patch.object(instance, "terminate") as kill, ExitStack() as stack:
            with self.assertRaises(InstanceRunning):
                entry._acquire_instance(stack, self.root)
        kill.assert_not_called()

    def test_shutdown_does_not_hang_when_network_close_hangs(self):
        stuck = Event()
        with patch.object(desktop, "SHUTDOWN_TIMEOUT", 0.3), \
                patch.object(desktop, "stop_graph"), patch.object(desktop, "close_tableau_sessions"), \
                patch.object(desktop, "close_oracle_pool", side_effect=lambda: stuck.wait(10)), \
                self.assertLogs("FlowMigrator", level="WARNING"):
            started = time.monotonic()
            desktop._close_sessions()
        stuck.set()
        self.assertLess(time.monotonic() - started, 3)

    def test_invalid_flow_port_falls_back_to_free_port(self):
        with self.assertLogs("FlowMigrator", level="WARNING"):
            self.assertEqual(entry._configured_port("abc", False), 0)
        with self.assertLogs("FlowMigrator", level="WARNING"):
            self.assertEqual(entry._configured_port("70000", True), 0)
        self.assertEqual(entry._configured_port("", True), 55480)
        self.assertEqual(entry._configured_port(None, False), 0)
        self.assertEqual(entry._configured_port("55480", False), 55480)

    def test_startup_failure_message_points_to_log_not_port(self):
        with patch("migrador.paths.user_root", return_value=self.root), \
                patch("migrador.runtime.prepare_runtime", side_effect=KeyError("x")), \
                patch.object(desktop, "show_message") as shown, \
                patch.object(entry, "STARTUP_WAIT", 0), self.assertLogs("FlowMigrator", level="ERROR"):
            self.assertEqual(entry.main([]), 1)
        message = shown.call_args.args[0]
        self.assertNotIn("puerto", message)
        self.assertIn("flow_app.log", message)


if __name__ == "__main__":
    unittest.main()
