"""Confianza TLS de Tableau, con certificados corporativos instalados en Windows."""
import hashlib
import os
from pathlib import Path
import ssl
import sys
import tempfile
import threading

import certifi
from .core import CONFIG, data_dir, exe_dir, logger

_LOCK = threading.Lock()
_CACHE = {}


def _windows_ca_bundle():
    # Solo certificados habilitados para autenticar servidores. Nunca se lee MY
    # ni se exportan claves privadas. Python documenta los stores ROOT y CA.
    certificates = set()
    for store in ('ROOT', 'CA'):
        for der, encoding, trust in ssl.enum_certificates(store):
            if encoding == 'x509_asn' and (trust is True or ssl.Purpose.SERVER_AUTH.oid in trust):
                certificates.add(der)
    if not certificates:
        raise ValueError('Windows no entregó certificados para autenticación de servidores.')
    public = Path(certifi.where()).read_bytes()
    pem = public + b'\n' + b'\n'.join(ssl.DER_cert_to_PEM_cert(der).encode('ascii') for der in sorted(certificates))
    # Rechazar un bundle malformado antes de usarlo en Requests.
    ssl.create_default_context(cadata=pem.decode('ascii'))
    destination = Path(data_dir()) / ('tableau-ca-windows-' + hashlib.sha256(pem).hexdigest()[:16] + '.pem')
    if not destination.is_file():
        fd, temporary = tempfile.mkstemp(prefix='.ca-', dir=destination.parent)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(pem)
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return str(destination)


def tableau_tls_verify():
    """Devuelve CA PEM, True o False (solo omisión explícita para este proceso)."""
    if os.environ.get('FLOW_TABLEAU_INSECURE_ONCE') == '1':
        logger.warning('TABLEAU: validación de certificado DESACTIVADA para este proceso. Usar solo como excepción temporal autorizada.')
        return False
    configured = (CONFIG.get('TABLEAU_CA_BUNDLE') or '').strip()
    if configured:
        path = Path(os.path.expandvars(os.path.expanduser(configured)))
        if not path.is_absolute():
            path = Path(exe_dir()) / path
        if not path.is_file():
            raise ValueError('No existe el archivo indicado en TABLEAU_CA_BUNDLE.')
        ssl.create_default_context(cafile=str(path))
        return str(path)
    if sys.platform != 'win32':
        return True
    with _LOCK:
        if 'windows' not in _CACHE:
            try:
                _CACHE['windows'] = _windows_ca_bundle()
                logger.info('Tableau usará certificados públicos y certificados de confianza de Windows.')
            except (OSError, ValueError, ssl.SSLError) as exc:
                logger.warning('No se pudo cargar el almacén de certificados de Windows (%s). Se mantiene la validación TLS pública; configurar TABLEAU_CA_BUNDLE si falla.', type(exc).__name__)
                return True
        return _CACHE['windows']
