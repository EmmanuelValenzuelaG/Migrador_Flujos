import socket
import unittest

from migrador.oracle_errors import describe_oracle_error


def chained(outer, inner):
    try:
        try:
            raise inner
        except Exception as exc:
            raise outer from exc
    except Exception as exc:
        return exc


class OracleErrorsTest(unittest.TestCase):
    def test_not_configured(self):
        self.assertEqual(describe_oracle_error(RuntimeError("x"), "")[0], "ORACLE_NOT_CONFIGURED")

    def test_host_not_found_names_host(self):
        exc = chained(RuntimeError("DPY-6005: cannot connect"), socket.gaierror(8, "nodename nor servname provided"))
        kind, message = describe_oracle_error(exc, "pf5010:1533/PFPROD19C")
        self.assertEqual(kind, "ORACLE_HOST_NOT_FOUND")
        self.assertIn("pf5010", message)
        self.assertIn("VPN", message)

    def test_bad_service_credentials(self):
        kind, _ = describe_oracle_error(RuntimeError("ORA-01017: invalid username/password"), "h:1/s")
        self.assertEqual(kind, "ORACLE_BAD_SERVICE_CREDENTIALS")

    def test_unreachable(self):
        kind, _ = describe_oracle_error(RuntimeError("DPY-6005: connection refused"), "h:1/s")
        self.assertEqual(kind, "ORACLE_UNREACHABLE")

    def test_never_leaks_exception_text(self):
        _, message = describe_oracle_error(RuntimeError("secreto-super-123"), "h:1/s")
        self.assertNotIn("secreto-super-123", message)


if __name__ == "__main__":
    unittest.main()
