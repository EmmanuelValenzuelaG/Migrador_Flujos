import os
import tempfile
import unittest

from migrador.core import OperationConflict, operation_guard
from migrador.errors import api_error, classify_tableau_error
from migrador.permission_rules import _caps_list
from migrador.permission_metadata import _prod_note_entry
from migrador.tableau import TableauContentDownloadError, _download_content
from migrador.workbooks import _rewrite_twb_ids


class _Response:
    def __init__(self, status=200, payload=b"x" * 200, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.closed = False

    @property
    def content(self):
        return self._payload

    def iter_content(self, _size):
        yield self._payload[:80]
        yield self._payload[80:]

    def close(self):
        self.closed = True


class _Session:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


class _Endpoint:
    baseurl = "https://tableau.example/api/3.25/sites/site/flows"


class _Server:
    auth_token = "secret-token"

    def __init__(self, response):
        self.session = _Session(response)


class RobustnessTests(unittest.TestCase):
    def test_operation_guard_rejects_duplicate_and_releases_key(self):
        with operation_guard("flow:demo"):
            with self.assertRaises(OperationConflict):
                with operation_guard("flow:demo"):
                    pass
        with operation_guard("flow:demo"):
            pass

    def test_download_without_content_disposition_is_atomic(self):
        response = _Response()
        server = _Server(response)
        with tempfile.TemporaryDirectory() as folder:
            path = _download_content(server, _Endpoint(), "abc", folder, ".tflx")
            self.assertEqual(os.path.basename(path), "abc.tflx")
            self.assertEqual(os.path.getsize(path), 200)
            self.assertFalse(os.path.exists(path + ".part"))
        self.assertTrue(response.closed)

    def test_download_error_is_classified_as_tableau_server_error(self):
        xml = b"<tsResponse><error><summary>Error interno</summary><detail>Fallo</detail></error></tsResponse>"
        server = _Server(_Response(status=500, payload=xml))
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(TableauContentDownloadError) as caught:
                _download_content(server, _Endpoint(), "abc", folder, ".tflx")
        info = classify_tableau_error(caught.exception)
        self.assertEqual(info["kind"], "TABLEAU_SERVER_ERROR")
        payload, status = api_error(caught.exception, "Flujo de prueba")
        self.assertEqual(status, 502)
        self.assertTrue(payload["recoverable"])

    def test_incomplete_download_is_removed(self):
        server = _Server(_Response(payload=b"tiny"))
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                _download_content(server, _Endpoint(), "abc", folder, ".tflx")
            self.assertEqual(os.listdir(folder), [])

    def test_workbook_rebind_updates_repository_and_sqlproxy(self):
        source = (
            b"<workbook><datasource><repository-location id='old'/>"
            b"<connection class='sqlproxy' dbname='old'/></datasource></workbook>"
        )
        result, count = _rewrite_twb_ids(source, {"old": "real-prod-url"})
        self.assertEqual(count, 2)
        self.assertIn(b'id="real-prod-url"', result)
        self.assertIn(b'dbname="real-prod-url"', result)

    def test_permission_labels_and_note_are_spanish_and_traceable(self):
        labels = _caps_list({"Read": "Allow", "Delete": "Deny"})
        self.assertIn("Ver: Permitir", labels)
        self.assertIn("Eliminar: Denegar", labels)
        note = _prod_note_entry("Paso aprobado", "usuario@pfalimentos.cl")
        self.assertIn("usuario@pfalimentos.cl", note)
        self.assertIn("Paso aprobado", note)
        self.assertRegex(note, r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]")


if __name__ == "__main__":
    unittest.main()
