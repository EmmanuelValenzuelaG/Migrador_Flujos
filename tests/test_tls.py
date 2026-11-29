"""Regresiones TLS: HTTPS local real, sin servicios ni credenciales corporativas."""
from datetime import datetime, timedelta, timezone
import http.server
import ipaddress
import os
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch
import requests
import urllib3
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from migrador import tls
from migrador.core import CONFIG
from migrador.errors import classify_tableau_error, api_error
from migrador.tableau import _boost_session_pool

class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200);self.end_headers();self.wfile.write(b'local TLS OK')
    def log_message(self, *args): pass

class TLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.root=Path(cls.tmp.name)
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
        now=datetime.now(timezone.utc)
        cert=(x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
              .public_key(key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=1))
              .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True)
              .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
              .sign(key,hashes.SHA256()))
        cls.der=cert.public_bytes(serialization.Encoding.DER)
        cls.pem=cls.root/'ca.pem';cls.pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        private=cls.root/'key.pem';private.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        cls.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),_Handler)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(cls.pem,private)
        cls.server.socket=context.wrap_socket(cls.server.socket,server_side=True)
        cls.url=f'https://127.0.0.1:{cls.server.server_port}'
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.tmp.cleanup()

    def setUp(self):
        self.env=patch.dict(os.environ,{'FLOW_TABLEAU_INSECURE_ONCE':'0'})
        self.env.start();self.addCleanup(self.env.stop)
        tls._CACHE.clear()

    def test_untrusted_certificate_rejected(self):
        with self.assertRaises(requests.exceptions.SSLError):requests.get(self.url,timeout=3)

    def test_explicit_ca_validates_real_https(self):
        with patch.dict(CONFIG,TABLEAU_CA_BUNDLE=str(self.pem)):
            self.assertEqual(requests.get(self.url,verify=tls.tableau_tls_verify(),timeout=3).status_code,200)

    def test_missing_ca_never_falls_back_insecure(self):
        with patch.dict(CONFIG,TABLEAU_CA_BUNDLE=str(self.root/'missing.pem')):
            with self.assertRaises(ValueError):tls.tableau_tls_verify()

    def test_windows_ca_export_validates_real_https(self):
        def enum(store):return [(self.der,'x509_asn',True)] if store=='ROOT' else []
        with patch.object(tls.ssl,'enum_certificates',side_effect=enum,create=True),patch.object(tls,'data_dir',return_value=str(self.root)):
            bundle=tls._windows_ca_bundle()
            self.assertEqual(requests.get(self.url,verify=bundle,timeout=3).status_code,200)

    def test_windows_excludes_certificates_for_other_purposes(self):
        with patch.object(tls.ssl,'enum_certificates',return_value=[(self.der,'x509_asn',{'1.2.3'})],create=True):
            with self.assertRaises(ValueError):tls._windows_ca_bundle()

    def test_explicit_bypass_applies_only_for_process_flag(self):
        with patch.dict(os.environ,FLOW_TABLEAU_INSECURE_ONCE='1'):
            self.assertIs(tls.tableau_tls_verify(),False)
            with self.assertWarns(urllib3.exceptions.InsecureRequestWarning):
                self.assertEqual(requests.get(self.url,verify=tls.tableau_tls_verify(),timeout=3).status_code,200)
        with patch.dict(CONFIG,TABLEAU_CA_BUNDLE=str(self.pem)):
            self.assertEqual(tls.tableau_tls_verify(),str(self.pem))

    def test_tls_error_has_specific_actionable_response(self):
        error=requests.exceptions.SSLError('unable to get local issuer certificate')
        self.assertEqual(classify_tableau_error(error)['kind'],'TLS_ERROR')
        response,status=api_error(error)
        self.assertEqual(status,502);self.assertFalse(response['recoverable'])
        self.assertIn('TABLEAU_CA_BUNDLE',response['recommendation'])

    def test_tls_error_not_retried_for_post(self):
        server=type('Server',(),{'session':requests.Session()})()
        _boost_session_pool(server)
        retry=server.session.get_adapter('https://').max_retries
        with self.assertRaises(urllib3.exceptions.MaxRetryError):
            retry.increment(method='POST',error=urllib3.exceptions.SSLError('bad certificate'))

if __name__=='__main__':unittest.main()
