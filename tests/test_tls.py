"""Regresiones TLS: HTTPS local real, sin servicios ni credenciales corporativas."""
from datetime import datetime, timedelta, timezone
import ipaddress
import os
from pathlib import Path
import ssl
import tempfile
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
        cls.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_context.load_cert_chain(cls.pem, private)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def handshake(self, verify=True):
        """Ejecuta el handshake criptográfico real sin abrir sockets."""
        context = ssl.create_default_context(cafile=None if verify is True else verify)
        client_in, client_out = ssl.MemoryBIO(), ssl.MemoryBIO()
        server_in, server_out = ssl.MemoryBIO(), ssl.MemoryBIO()
        client = context.wrap_bio(client_in, client_out, server_hostname="localhost")
        server = self.server_context.wrap_bio(server_in, server_out, server_side=True)
        done = set()
        for _ in range(20):
            for peer in (client, server):
                if peer not in done:
                    try:
                        peer.do_handshake()
                        done.add(peer)
                    except ssl.SSLWantReadError:
                        pass
            server_in.write(client_out.read())
            client_in.write(server_out.read())
            if len(done) == 2:
                return client.getpeercert()
        self.fail("El handshake TLS no finalizó.")

    def test_untrusted_certificate_rejected(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.handshake()

    def test_explicit_ca_validates_real_https(self):
        with patch.dict(CONFIG,TABLEAU_CA_BUNDLE=str(self.pem)):
            self.assertIn(("DNS", "localhost"), self.handshake(tls.tableau_tls_verify())["subjectAltName"])

    def test_missing_ca_never_falls_back_insecure(self):
        with patch.dict(CONFIG,TABLEAU_CA_BUNDLE=str(self.root/'missing.pem')):
            with self.assertRaises(ValueError):tls.tableau_tls_verify()

    def test_system_trust_is_injected_and_old_bypass_rejected(self):
        with patch("truststore.inject_into_ssl") as inject:
            tls.configure_tls()
            inject.assert_called_once_with()
        with patch.dict(os.environ, FLOW_TABLEAU_INSECURE_ONCE="1"):
            self.assertIs(tls.tableau_tls_verify(), True)
            with self.assertRaises(ssl.SSLCertVerificationError):
                self.handshake(tls.tableau_tls_verify())
        with patch.dict(CONFIG, TABLEAU_CA_BUNDLE=str(self.pem)):
            self.assertEqual(tls.tableau_tls_verify(), str(self.pem))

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
