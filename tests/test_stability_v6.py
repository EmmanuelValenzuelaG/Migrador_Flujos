"""Regresiones de estabilidad con servicios simulados."""
import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from threading import Barrier
import unittest
import tempfile
import logging
from unittest.mock import MagicMock, Mock, patch

from migrador import auth, tableau, graph, tls
from migrador.cache import SharedState
from migrador.instance import InstanceRunning, instance_lock
from migrador.logging_setup import SecretFormatter, remember_secret


class StabilityTests(unittest.TestCase):
    def test_oracle_bind_names_are_valid(self):
        reserved = set("""ACCESS ADD ALL ALTER AND ANY AS ASC AUDIT BETWEEN BY CHAR
            CHECK CLUSTER COLUMN COMMENT COMPRESS CONNECT CREATE CURRENT DATE DECIMAL
            DEFAULT DELETE DESC DISTINCT DROP ELSE EXCLUSIVE EXISTS FILE FLOAT FOR FROM
            GRANT GROUP HAVING IDENTIFIED IMMEDIATE IN INCREMENT INDEX INITIAL INSERT
            INTEGER INTERSECT INTO IS LEVEL LIKE LOCK LONG MAXEXTENTS MINUS MLSLABEL MODE
            MODIFY NOAUDIT NOCOMPRESS NOT NOWAIT NULL NUMBER OF OFFLINE ON ONLINE OPTION
            OR ORDER PCTFREE PRIOR PRIVILEGES PUBLIC RAW RENAME RESOURCE REVOKE ROW ROWID
            ROWNUM ROWS SELECT SESSION SET SHARE SIZE SMALLINT START SUCCESSFUL SYNONYM
            SYSDATE TABLE THEN TO TRIGGER UID UNION UNIQUE UPDATE USER VALIDATE VALUES
            VARCHAR VARCHAR2 VIEW WHENEVER WHERE WITH""".split())
        for path in Path("migrador").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    names = set(re.findall(r":([A-Za-z][A-Za-z_0-9]*)\b", node.value.upper()))
                    self.assertFalse(names & reserved, f"{path}:{node.lineno}: {names & reserved}")

    def test_simultaneous_401s_reauthenticate_once(self):
        workers = 8
        barrier = Barrier(workers, timeout=5)
        initial, renewed = (Mock(version="3.25", auth_token=f"token-fixture-{index}")
                            for index in range(2))
        tableau._tb_reset("source")
        self.addCleanup(tableau._tb_reset, "source")

        def request(server):
            if server is initial:
                barrier.wait()
                raise tableau.TableauContentDownloadError(401, "")
            return server

        settings = {"SOURCE_SERVER": "https://fixture.invalid",
                    "SOURCE_PAT_NAME": "prueba", "SOURCE_PAT_VALUE": "pat-de-prueba"}
        with patch.dict(tableau.CONFIG, settings),                 patch.object(tableau.TSC, "Server", side_effect=[initial, renewed]) as connect:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                result = list(executor.map(lambda _: tableau.tb_call("source", request), range(workers)))
        self.assertEqual(result, [renewed] * workers)
        self.assertEqual(connect.call_count, 2)
        initial.auth.sign_in.assert_called_once()
        renewed.auth.sign_in.assert_called_once()

    def test_oracle_recreates_pool_after_disconnect(self):
        first, second = Mock(), Mock()
        first.acquire.side_effect = RuntimeError("DPY-4011: disconnected")
        connection = second.acquire.return_value = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.description, cursor.fetchall.return_value = [("ID",)], [(1,)]
        with patch.dict(auth.ORA, dsn="fixture"), patch.object(auth, "_ora_pool", None):
            with patch.object(auth.oracledb, "create_pool", side_effect=[first, second]):
                self.assertEqual(auth.ora_query("SELECT 1 FROM DUAL"), [{"id": 1}])
        first.close.assert_called_once()


    def test_cache_entries_expire_and_reconnect_invalidates_them(self):
        cache = SharedState(ttl=2)
        with patch("migrador.cache.monotonic", return_value=0):
            cache["result"] = []
        with patch("migrador.cache.monotonic", return_value=3):
            self.assertIsNone(cache.get("result"))
        tableau.state["dest_ds_full"] = ["fixture"]
        tableau._tb_reset("dest")
        self.assertIsNone(tableau.state.get("dest_ds_full"))

    def test_tls_uses_system_trust(self):
        with patch("truststore.inject_into_ssl") as inject:
            tls.configure_tls()
        inject.assert_called_once_with()
        with patch.dict(tls.CONFIG, TABLEAU_CA_BUNDLE=""):
            with patch.dict("os.environ", FLOW_TABLEAU_INSECURE_ONCE="1"):
                self.assertIs(tls.tableau_tls_verify(), True)

    def test_background_failure_reaches_operation_state(self):
        client = Mock()
        client.acquire_token_by_device_flow.side_effect = RuntimeError("prueba")
        with self.assertLogs("FlowMigrator", level="ERROR"):
            graph.start_device_login(client, {})
            graph.graph_state["thread"].join(5)
        self.assertIn("No se pudo iniciar", graph.graph_state["error"])
        graph.graph_logout()

    def test_unhandled_error_returns_generic_json(self):
        from app_fixture import app
        with patch("migrador.routes.auth.current_user", side_effect=RuntimeError("traza privada")):
            with self.assertLogs("FlowMigrator", level="ERROR") as logs:
                response = app.test_client().get("/api/me")
        self.assertEqual(response.status_code, 500)
        self.assertTrue(response.is_json)
        self.assertNotIn("traza privada", response.get_data(as_text=True))
        self.assertIn("Traceback", logs.output[0])

    def test_instance_lock_reports_current_port(self):
        with tempfile.TemporaryDirectory() as root:
            with instance_lock(root) as publish:
                publish(55480)
                with self.assertRaises(InstanceRunning) as result:
                    with instance_lock(root):
                        self.fail("Se abrió una segunda instancia.")
                self.assertEqual(result.exception.port, 55480)
            with instance_lock(root):
                pass

    def test_formatter_redacts_keyring_and_token_headers(self):
        secret = "fixture-del-almacen-seguro"
        remember_secret(secret)
        record = logging.LogRecord("fixture", logging.ERROR, __file__, 1,
                                   'clave=%s {"X-Tableau-Auth": "token-tableau"} Bearer token-graph',
                                   (secret,), None)
        message = SecretFormatter("%(operation_id)s %(message)s").format(record)
        for value in (secret, "token-tableau", "token-graph"):
            self.assertNotIn(value, message)
        self.assertIn("***", message)

    def test_graph_does_not_follow_untrusted_redirects_or_destinations(self):
        with patch.object(graph.http_requests, "get") as get:
            with self.assertRaises(ValueError):
                graph._graph_get("https://graph.microsoft.com@other.invalid/x", "fixture")
            get.assert_not_called()
            graph._graph_get("/me", "fixture")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(get.call_args.kwargs["timeout"], (15, 60))


    def test_oracle_transaction_recovers_before_dml_and_never_replays_commit(self):
        statements = [("UPDATE FIXTURE SET STATUS=1", {})]
        dead, live = MagicMock(), MagicMock()
        dead.acquire.side_effect = RuntimeError("ORA-03113")
        with patch.dict(auth.ORA, dsn="fixture"), patch.object(auth, "_ora_pool", None),                 patch.object(auth.oracledb, "create_pool", side_effect=[dead, live]) as create:
            auth.ora_transaction(statements)
            self.assertEqual(create.call_count, 2)
            live.acquire.return_value.commit.assert_called_once()

        connection = live.acquire.return_value
        connection.commit.reset_mock()
        connection.commit.side_effect = RuntimeError("ORA-03114")
        with patch.dict(auth.ORA, dsn="fixture"), patch.object(auth, "_ora_pool", live):
            with self.assertRaisesRegex(RuntimeError, "ORA-03114"):
                auth.ora_transaction(statements)
        connection.commit.assert_called_once()

    def test_keepalive_uses_an_authenticated_project_request_after_idle(self):
        server = Mock()
        tableau._tb_reset("dest")
        self.addCleanup(tableau._tb_reset, "dest")
        with patch.object(tableau, "tb_connect", return_value=server),                 patch.dict(tableau.CONFIG, TABLEAU_KEEPALIVE_SECONDS="60"),                 patch.object(tableau, "monotonic", side_effect=[1, 30, 91]):
            for _ in range(3):
                self.assertIs(tableau.tb_call("dest", lambda connected: connected), server)
        self.assertEqual(server.projects.get.call_args.args[0].pagesize, 1)
        server.projects.get.assert_called_once()

    def test_cache_does_not_store_failures_or_inflight_invalidated_data(self):
        cache = SharedState(ttl=120)
        with self.assertRaises(RuntimeError):
            cache.get_or_load("fixture", Mock(side_effect=RuntimeError))
        self.assertIsNone(cache.get("fixture"))

        def expire_and_load():
            cache.invalidate("fixture")
            return "stale"

        self.assertEqual(cache.get_or_load("fixture", expire_and_load), "stale")
        self.assertIsNone(cache.get("fixture"))

    def test_migration_operation_id_correlates_header_and_log(self):
        from migrador.logging_setup import log_operation
        from flask import jsonify
        from app_fixture import app

        @log_operation
        def simulate():
            return jsonify(ok=True, logs=[{"type": "info", "msg": "Paquete validado"}])

        with tempfile.TemporaryDirectory() as directory, app.test_request_context():
            handler = logging.FileHandler(Path(directory) / "fixture.log")
            handler.setFormatter(SecretFormatter("%(operation_id)s %(message)s"))
            logger = logging.getLogger("FlowMigrator")
            level = logger.level
            logger.addHandler(handler)
            logger.setLevel(logging.INFO)
            try:
                response = simulate()
            finally:
                logger.removeHandler(handler)
                logger.setLevel(level)
                handler.close()
            operation = response.headers["X-Operation-ID"]
            lines = (Path(directory) / "fixture.log").read_text().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line.startswith(operation) for line in lines))
        self.assertIn("Paquete validado", lines[1])
