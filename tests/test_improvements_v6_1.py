"""Mejoras 6.1: paquetes grandes por bloques, PAT rechazado y revisión de conexiones."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch
import zipfile

from migrador import tableau
from migrador.errors import api_error, classify_tableau_error
from migrador.flows import patch_tflx
from migrador.workbooks import (_connection_warnings, _migrate_content, _rewrite_twb,
                                patch_package_hosts, patch_workbook_ids)
from migrador.zipstream import copy_entry

TWB = (b"<?xml version='1.0' encoding='utf-8' ?>"
       b"<workbook xmlns:user='http://www.tableausoftware.com/xml/user'>"
       b"<datasources><datasource caption='Ventas' name='x'>"
       b"<repository-location id='Ventas' /><connection class='sqlproxy' dbname='Ventas' /></datasource>"
       b"</datasources><worksheet user:ui-builder='true' /></workbook>")


class ZipStreamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.extract = os.urandom(3 * 1024 * 1024)  # incomprimible, como un .hyper

    def _package(self, name, entries):
        path = Path(self.tmp.name) / name
        with zipfile.ZipFile(path, "w") as package:
            for entry, data, compression in entries:
                package.writestr(zipfile.ZipInfo(entry, (2024, 1, 2, 3, 4, 6)), data, compress_type=compression)
        return str(path)

    def test_copy_entry_preserves_bytes_compression_and_date(self):
        source = self._package("in.zip", [("Data/x.hyper", self.extract, zipfile.ZIP_STORED)])
        target = Path(self.tmp.name) / "out.zip"
        with zipfile.ZipFile(source) as reader, zipfile.ZipFile(target, "w") as writer:
            copy_entry(reader, reader.getinfo("Data/x.hyper"), writer)
        with zipfile.ZipFile(target) as package:
            info = package.getinfo("Data/x.hyper")
            self.assertEqual(package.read(info), self.extract)
            self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
            self.assertEqual(info.date_time, (2024, 1, 2, 3, 4, 6))

    def test_copy_entry_rejects_corrupted_extract(self):
        source = self._package("bad.zip", [("Data/x.hyper", self.extract, zipfile.ZIP_STORED)])
        raw = bytearray(Path(source).read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        Path(source).write_bytes(bytes(raw))
        with zipfile.ZipFile(source) as reader, zipfile.ZipFile(Path(self.tmp.name) / "o.zip", "w") as writer:
            with self.assertRaises(zipfile.BadZipFile):
                copy_entry(reader, reader.getinfo("Data/x.hyper"), writer)

    def test_datasource_hosts_patched_without_touching_extract(self):
        tds = b"<datasource><connection server='db-test.local' /></datasource>"
        source = self._package("ds.tdsx", [("ds.tds", tds, zipfile.ZIP_DEFLATED),
                                           ("Data/x.hyper", self.extract, zipfile.ZIP_STORED)])
        patched, count = patch_package_hosts(source, [("db-test.local", "db-prod.local")])
        self.assertEqual(count, 1)
        with zipfile.ZipFile(patched) as package:
            self.assertIn(b"db-prod.local", package.read("ds.tds"))
            self.assertEqual(package.read("Data/x.hyper"), self.extract)
            self.assertEqual(package.getinfo("Data/x.hyper").compress_type, zipfile.ZIP_STORED)

    def test_workbook_ids_rewritten_and_extract_kept(self):
        source = self._package("wb.twbx", [("wb.twb", TWB, zipfile.ZIP_DEFLATED),
                                           ("Data/x.hyper", self.extract, zipfile.ZIP_STORED)])
        patched, count = patch_workbook_ids(source, {"Ventas": "Ventas_0"})
        self.assertEqual(count, 2)
        with zipfile.ZipFile(patched) as package:
            self.assertIn(b"id=\"Ventas_0\"", package.read("wb.twb"))
            self.assertEqual(package.read("Data/x.hyper"), self.extract)

    def test_workbook_xml_keeps_tableau_namespace_prefix(self):
        rewritten, count = _rewrite_twb(TWB, {"Ventas": {"to_name": "Ventas Prod"}})
        self.assertEqual(count, 1)
        self.assertIn(b"xmlns:user=", rewritten)
        self.assertIn(b"user:ui-builder", rewritten)
        self.assertNotIn(b"ns0:", rewritten)

    def test_flow_extract_streamed_and_flow_patched(self):
        source = self._package("f.tflx", [("flow", b'{"nodes": {}, "host": "test-host"}', zipfile.ZIP_DEFLATED),
                                          ("Data/abc/x.hyper", self.extract, zipfile.ZIP_STORED)])
        patched, count, *_ = patch_tflx(source, [("test-host", "prod-host")])
        self.assertEqual(count, 1)
        with zipfile.ZipFile(patched) as package:
            self.assertIn(b"prod-host", package.read("flow"))
            self.assertEqual(package.read("Data/abc/x.hyper"), self.extract)


class DownloadTests(unittest.TestCase):
    def _download(self, include_extract):
        response = Mock(status_code=200, headers={})
        response.iter_content.return_value = [b"x" * 200]
        server = Mock(auth_token="token-fixture")
        server.session.get.return_value = response
        with tempfile.TemporaryDirectory() as folder:
            tableau._download_content(server, NS(baseurl="https://fixture.invalid/workbooks"), "id",
                                      folder, ".twbx", include_extract=include_extract)
        return server.session.get.call_args.kwargs["params"]

    def test_include_extract_false_is_sent_explicitly(self):
        self.assertEqual(self._download(False), {"includeExtract": "false"})
        self.assertEqual(self._download(True), {"includeExtract": "true"})


class SignInTests(unittest.TestCase):
    settings = {"DEST_SERVER": "https://fixture.invalid", "DEST_SITE": "",
                "DEST_PAT_NAME": "prueba", "DEST_PAT_VALUE": "pat-de-prueba-secreto"}

    def setUp(self):
        tableau._tb_reset("dest", sign_out=False)
        tableau._SIGNIN_FAILED.clear()
        self.addCleanup(tableau._SIGNIN_FAILED.clear)
        self.addCleanup(tableau._tb_reset, "dest", sign_out=False)

    def test_rejected_pat_gives_clear_message_and_is_not_retried_immediately(self):
        rejected = tableau.TableauContentDownloadError(401, "")
        with patch.dict(tableau.CONFIG, self.settings), \
                patch.object(tableau, "tb_connect", side_effect=rejected) as connect:
            for _ in range(3):
                with self.assertRaises(tableau.TableauSignInError) as caught:
                    tableau.tb_call("dest", lambda server: server)
            self.assertEqual(connect.call_count, 1)
            payload, status = api_error(caught.exception)
        self.assertEqual(status, 401)
        self.assertEqual(payload["error_kind"], "PAT_INVALID")
        self.assertIn("Destino (Producción)", payload["error"])
        self.assertNotIn("pat-de-prueba-secreto", str(payload))

    def test_new_pat_is_tried_right_away(self):
        server = Mock(version="3.25")
        rejected = tableau.TableauContentDownloadError(401, "")
        with patch.dict(tableau.CONFIG, self.settings), \
                patch.object(tableau, "tb_connect", side_effect=[rejected, server]) as connect:
            with self.assertRaises(tableau.TableauSignInError):
                tableau.tb_call("dest", lambda s: s)
            with patch.dict(tableau.CONFIG, {"DEST_PAT_VALUE": "otro-pat-de-prueba"}):
                self.assertIs(tableau.tb_call("dest", lambda s: s), server)
        self.assertEqual(connect.call_count, 2)

    def test_network_errors_are_not_reported_as_bad_pat(self):
        import requests
        with patch.dict(tableau.CONFIG, self.settings), \
                patch.object(tableau, "tb_connect", side_effect=requests.exceptions.ConnectionError("x")):
            with self.assertRaises(requests.exceptions.ConnectionError) as caught:
                tableau.tb_call("dest", lambda s: s)
        self.assertEqual(classify_tableau_error(caught.exception)["kind"], "NETWORK_ERROR")
        self.assertEqual(tableau._SIGNIN_FAILED, {})


class ConnectionCheckTests(unittest.TestCase):
    def test_warns_about_missing_password_and_origin_host(self):
        published = NS(connections=[
            NS(connection_type="oracle", server_address="db-test.local", username="bi", embed_password=False),
            NS(connection_type="oracle", server_address="db-prod.local", username="bi", embed_password=True),
            NS(connection_type="sqlproxy", server_address="localhost", username="", embed_password=False),
            NS(connection_type="excel-direct", server_address="", username=None, embed_password=False),
        ])
        endpoint = Mock()
        with patch.dict(tableau.CONFIG, {"SOURCE_HOST": "tableau-test", "DB_SOURCE_HOST": "db-test.local"}):
            messages = _connection_warnings(endpoint, published)
        endpoint.populate_connections.assert_called_once_with(published)
        texts = [text for _, text in messages]
        self.assertEqual(len(texts), 2)
        self.assertIn("servidor de origen", texts[0])
        self.assertIn("sin contraseña incrustada", texts[1])

    def test_check_failure_is_a_warning_not_an_error(self):
        endpoint = Mock()
        endpoint.populate_connections.side_effect = RuntimeError("x")
        self.assertEqual(_connection_warnings(endpoint, NS())[0][0], "warning")


class DatasourcePublishFailureTests(unittest.TestCase):
    def test_failed_datasource_publish_returns_friendly_error_and_backup(self):
        source = Mock()
        source.datasources.get_by_id.return_value = NS(name="Example")
        dest = Mock()
        dest.datasources.publish.side_effect = tableau.TableauContentDownloadError(500, "")
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / "x.tds"
            package.write_text("<datasource />", encoding="utf-8")
            with patch("migrador.workbooks.ensure_source_connected", return_value=source), \
                    patch("migrador.workbooks.tableau_client", return_value=dest), \
                    patch("migrador.workbooks._download_content", return_value=str(package)), \
                    patch("migrador.workbooks.find_project", return_value=NS(id="p", name="P")), \
                    patch("migrador.workbooks._snapshot_prod_content", return_value={"item_id": "old"}), \
                    patch("migrador.backups.backup_content", return_value="/respaldo/x"):
                result = _migrate_content("ds", "source", "P", False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["state"], "FAILED")
        self.assertEqual(result["error_kind"], "TABLEAU_SERVER_ERROR")
        self.assertEqual(result["backup_path"], "/respaldo/x")


if __name__ == "__main__":
    unittest.main()
